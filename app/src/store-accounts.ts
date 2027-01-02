// Sign-in accounts, quota windows, account pools, and CLI tool installation.
import type { StoreApi } from 'zustand';
import { IMPORT_TIMEOUT_MS } from './signin-cleanup';
import { clearRenderCaches } from './render-cache';
import type {
  AccountSharing, CliAccount, LimitWindow, LimitsEvent, PoolAccount, PoolSettings, RacEvent,
} from './protocol';
import type { State } from './store';

/** How often the account of a sign-in is read while its own events cannot
 *  reach this phone (`watchLogin`). */
export const LOGIN_WATCH_MS = 4000;
/** Longer than the computer gives an installer (`tools.py INSTALL_TIMEOUT`):
 *  its answer comes only once the installation is over. */
export const INSTALL_WAIT_MS = 16 * 60_000;
/** How long a picker opening takes the last answer as it is. */
export const ACCOUNTS_RECENT_MS = 5000;

type ClientCall = { call: <T = any>(type: string, data: Record<string, any>, timeoutMs?: number) => Promise<T> };

export type AccountActionKeys =
  | 'tools' | 'npmAvailable' | 'brewAvailable' | 'installLog'
  | 'loadPool' | 'setPool'
  | 'loadAccounts' | 'importSignIn' | 'createAccount'
  | 'startLogin' | 'submitLoginCode' | 'cancelLogin'
  | 'renameAccount' | 'logoutAccount' | 'deleteAccount'
  | 'shareAccount' | 'unshareAccount'
  | 'loadTools' | 'installTool';

export function createAccountActions({ set, get, client }: {
  set: StoreApi<State>['setState'];
  get: () => State;
  client: ClientCall;
}): {
  endLoginWatch: () => void;
  resumeLoginWatch: () => void;
  handleEvent: (ev: RacEvent) => boolean;
  actions: Pick<State, AccountActionKeys>;
} {
  /** host id -> the `account.list` already in the air for it, and when one last
   *  came back. Every picker asks again as it opens, and overlapping asks each
   *  ran every tool's CLI once more (8 Dec 2026). */
  const accountsInFlight = new Map<string, Promise<void>>();
  const accountsReadAt = new Map<string, number>();

  /** The sign-in open on this phone: its account, the socket it began on
   *  (`linkGen`), and how that account stood when it began. */
  let signingIn: { account: string; host: string | null; link: number; wasIn: boolean; detail: string } | null = null;
  let loginWatch: ReturnType<typeof setTimeout> | null = null;

  function endLoginWatch() {
    signingIn = null;
    if (loginWatch) clearTimeout(loginWatch);
    loginWatch = null;
  }

  /** The computer sends a sign-in's prompts and its result to the socket that
   *  started it. Once that socket is replaced — the app went to the background
   *  for the sign-in page, or the connection dropped — nothing of it arrives
   *  here any more, though the sign-in goes on and may finish. So its account
   *  is read instead, on a slow clock, while the sign-in is open on this screen:
   *  signed in now, where it was not (or as somebody else) when it began, is
   *  the sign-in done. */
  function watchLogin() {
    if (loginWatch || !signingIn) return;
    const step = async () => {
      loginWatch = null;
      const w = signingIn;
      const st = get();
      if (!w || !(st.loginBusy || st.loginSubmitting) || st.activeHostId !== w.host || st.conn !== 'online') return;
      try {
        const r = await client.call<{ accounts: CliAccount[]; sharing?: AccountSharing | null }>('account.list', {});
        if (signingIn !== w || get().activeHostId !== w.host) return;
        const a = r.accounts?.find((x) => x.id === w.account);
        if (a?.logged_in && (!w.wasIn || a.detail !== w.detail)) {
          endLoginWatch();
          set({ accounts: r.accounts, accountSharing: r.sharing ?? null, accountsLoaded: true, loginPrompt: null,
                loginDone: { account_id: a.id, ok: true, detail: a.detail, error: null, retryable: false },
                loginBusy: false, loginSubmitting: false });
          return;
        }
      } catch { /* the next look, or the next socket */ }
      if (signingIn === w && !loginWatch) loginWatch = setTimeout(() => void step(), LOGIN_WATCH_MS);
    };
    void step();
  }

  function resumeLoginWatch() {
    if (signingIn && signingIn.link !== get().linkGen && (get().loginBusy || get().loginSubmitting)) watchLogin();
  }

  function handleEvent(ev: RacEvent): boolean {
    const s = get();
    switch (ev.event) {
      // The computer asked the service and a sign-in's plan moved.
      case 'limits.changed': {
        const accounts = (ev.data as { accounts?: Record<string, LimitWindow[]> } | null)?.accounts;
        if (accounts) set({ limits: accounts });
        return true;
      }
      // What is left of the plan, straight from the tool. Kept per account so a
      // second subscription's numbers never show up under the first.
      case 'limits': {
        const chat = ev.chat_id ? get().chats[ev.chat_id] : null;
        const key = ev.data?.account_id || chat?.account_id || `default-${chat?.provider ?? 'claude'}`;
        const at = Date.now() / 1000;
        // `windows` is the whole plan; the fields beside it describe only the
        // window the tool singled out. Take the list when it is there, and fall
        // back to the single window for a computer that has not been updated.
        const { windows, windows_complete: whole, ...headline } = (ev.data ?? {}) as LimitsEvent;
        const complete = !!whole && !!windows?.length;
        const incoming: LimitWindow[] = (windows?.length ? windows : [headline as LimitWindow])
          .filter((w) => w && w.window)
          .map((w) => ({ ...w, at }));
        if (incoming.length === 0) return true;
        // A complete report replaces; anything else adds. Merging a complete
        // one left windows the plan had stopped having pinned at the last
        // number the tool ever gave them — a spent overage allowance drew a
        // full ring for as long as the app stayed open.
        const fresh = new Set(incoming.map((w) => w.window));
        const rest = complete
          ? []
          : (get().limits[key] ?? []).filter((w) => !fresh.has(w.window));
        set({ limits: { ...get().limits, [key]: [...rest, ...incoming] } });
        return true;
      }
      case 'pool.updated':
        set({ pool: ev.data.settings ?? null, poolAccounts: ev.data.accounts ?? [] });
        return true;
      case 'account.login.prompt':
        // A mail sign-in asks again when a code did not work: the box comes
        // back. One that only adds a captcha is not asking.
        // When its browser gives up, the page comes instead, and is not waited on.
        set((ev.data?.mail && !ev.data?.finishing && !ev.data?.captcha_id) || (s.loginPrompt?.mail && !ev.data?.mail)
          ? { loginPrompt: ev.data, loginSubmitting: false } : { loginPrompt: ev.data });
        return true;
      case 'account.login.done':
        endLoginWatch();
        set({ loginDone: ev.data, loginPrompt: null, loginBusy: false, loginSubmitting: false });
        return true;
      case 'tool.install.output':
        set({ installLog: (s.installLog + ev.data.line).slice(-4000) });
        return true;
      default:
        return false;
    }
  }

  const actions: Pick<State, AccountActionKeys> = {
    tools: [],
    npmAvailable: true,
    brewAvailable: true,
    installLog: '',

    loadPool: async () => {
      try {
        const r = await client.call<{ settings: PoolSettings; accounts: PoolAccount[] }>('pool.get', {});
        set({ pool: r.settings ?? null, poolAccounts: r.accounts ?? [] });
      } catch {
        // A computer that predates the pool answers "unknown request". Nothing
        // is broken; there is simply nothing to show.
        set({ pool: null, poolAccounts: [] });
      }
    },

    setPool: async (patch) => {
      const r = await client.call<{ settings: PoolSettings; accounts: PoolAccount[] }>('pool.set', patch);
      set({ pool: r.settings ?? null, poolAccounts: r.accounts ?? [] });
    },

    loadAccounts: (opts) => {
      const host = get().activeHostId ?? '';
      if (opts?.recent && get().accountsLoaded
          && Date.now() - (accountsReadAt.get(host) ?? 0) < ACCOUNTS_RECENT_MS) return Promise.resolve();
      const going = accountsInFlight.get(host);
      if (going) return going;
      const run = (async () => {
        try {
          const r = await client.call('account.list', {});
          accountsReadAt.set(host, Date.now());
          set({ accounts: r.accounts, accountSharing: r.sharing ?? null, accountsLoaded: true });
        } finally {
          accountsInFlight.delete(host);
        }
      })();
      accountsInFlight.set(host, run);
      return run;
    },

    importSignIn: async (accountId, credentials) => {
      // The blob is a bearer credential: it is passed straight through and
      // never kept in the store or on disk. The computer answers once it has
      // proved the sign-in with a turn of the tool, which it gives 90 seconds:
      // the phone waits longer than that.
      const r = await client.call<CliAccount & { verified: boolean; verify_error: string | null }>(
        'account.import', { account_id: accountId, credentials }, IMPORT_TIMEOUT_MS);
      // The import result owns transfer progress; a list refresh cannot undo it.
      void get().loadAccounts().catch(() => {});
      return r;
    },

    createAccount: async (provider, label) => {
      const a = await client.call<CliAccount>('account.create', { provider, label });
      // Show it straight away; asking every account whether it is signed in
      // means shelling out to the tools, and that is not worth waiting for.
      set({ accounts: [...get().accounts, a] });
      void get().loadAccounts().catch(() => {});
      return a;
    },

    startLogin: async (accountId, opts) => {
      endLoginWatch();
      const before = get().accounts.find((a) => a.id === accountId);
      signingIn = { account: accountId, host: get().activeHostId, link: get().linkGen,
                    wasIn: !!before?.logged_in, detail: before?.detail ?? '' };
      set({ loginPrompt: null, loginDone: null, loginBusy: true, loginSubmitting: false });
      try {
        return await client.call('account.login', {
          account_id: accountId, email: opts?.email ?? null,
          method: opts?.method ?? null, api_key: opts?.api_key ?? null });
      } catch (e) {
        endLoginWatch();
        set({ loginBusy: false });
        throw e;
      }
    },

    submitLoginCode: async (accountId, code) => {
      set({ loginSubmitting: true });
      try {
        await client.call('account.login.submit', { account_id: accountId, code });
      } catch (e) {
        set({ loginSubmitting: false });
        throw e;
      }
    },

    cancelLogin: async (accountId) => {
      if (signingIn?.account === accountId) endLoginWatch();
      await client.call('account.login.cancel', { account_id: accountId }).catch(() => {});
      set({ loginPrompt: null, loginDone: null, loginBusy: false, loginSubmitting: false });
    },

    renameAccount: async (accountId, label) => {
      await client.call('account.rename', { account_id: accountId, label });
      await get().loadAccounts();
    },

    logoutAccount: async (accountId) => {
      await client.call('account.logout', { account_id: accountId });
      clearRenderCaches();
      await get().loadAccounts();
      await get().refresh().catch(() => {});
    },

    deleteAccount: async (accountId) => {
      await client.call('account.delete', { account_id: accountId });
      clearRenderCaches();
      await get().loadAccounts();
      await get().refresh().catch(() => {});
    },

    shareAccount: async (accountId) => {
      const r = await client.call<{ failed?: Record<string, string> }>('account.share', { account_id: accountId });
      await get().loadAccounts().catch(() => {});
      return r?.failed ?? {};
    },

    unshareAccount: async (accountId) => {
      const r = await client.call<{ failed?: Record<string, string> }>('account.unshare', { account_id: accountId });
      await get().loadAccounts().catch(() => {});
      return r?.failed ?? {};
    },

    loadTools: async () => {
      const r = await client.call('tool.status', {});
      set({ tools: r.tools, npmAvailable: r.npm, brewAvailable: r.brew ?? true });
    },

    installTool: async (provider) => {
      set({ installLog: '' });
      try {
        await client.call('tool.install', { provider }, INSTALL_WAIT_MS);
      } finally {
        // Installed, failed or cut off: what is on the computer now is read
        // either way, so the list does not go on saying what it said before.
        await get().loadTools().catch(() => {});
        await get().loadAccounts().catch(() => {});
      }
    },
  };

  return { endLoginWatch, resumeLoginWatch, handleEvent, actions };
}
