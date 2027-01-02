import { ago } from './format';
import { setComputerLang, t } from './i18n';
import { create } from 'zustand';
import { clearPacks, setPacks } from './lang';
import { brandVersion, clearBrand, setBrand } from './brand';
import { RacClient, dialable, type ConnStatus } from './ws';
import { localCwdToAdopt, usePrefs } from './prefs';
import type {
  AccountList, AccountSharing, AgentLooks, AgentMark, Catalog, Chat, CliAccount, DirectoryPeer, Group, HostConfig, HostInfo, LimitWindow, Project, ProjectMark, RacEvent, Resident,
} from './protocol';
import { refusalText, type Refusal } from './refusal';

/** A computer is identified by where it answers, not by the name it was paired
 *  under: two entries pointing at the same daemon are the same computer. */
export function hostKey(cfg: Pick<HostConfig, 'host' | 'port' | 'via' | 'addr'>): string {
  // A peer reached through a gateway is still the computer at its own address:
  // the same row whether this browser dials it or the gateway does.
  if (cfg.via) return cfg.addr || `${cfg.host}:${cfg.port}/peer/${cfg.via}`;
  return `${cfg.host}:${cfg.port}`;
}

/** Where a computer itself answers — for a peer behind a gateway, its own
 *  address rather than the gateway's. What a screen shows as "address". */
export function hostAddr(cfg: HostConfig): { host: string; port: number } {
  if (cfg.via && cfg.addr) {
    const i = cfg.addr.lastIndexOf(':');
    return { host: cfg.addr.slice(0, i), port: Number(cfg.addr.slice(i + 1)) };
  }
  return { host: cfg.host, port: cfg.port };
}

/** What a computer is called on screen: the name it gives itself, without the
 *  `.local` a Mac's hostname ends in, else the name it was paired under. */
export function hostName(slot: { cfg?: Pick<HostConfig, 'name'>; info?: HostInfo | null }): string {
  return slot.info?.name?.replace(/\.local$/, '') || slot.cfg?.name || '';
}

export type RemoveOutcome = 'revoked' | 'local' | 'directory';

/** What removing a paired computer will do, said before it is confirmed. */
export function removeWords(slot: { cfg?: Pick<HostConfig, 'via'>; status?: ConnStatus } | null | undefined): string {
  return t(slot?.cfg?.via ? 'removeHostDirectory'
    : slot?.status === 'online' ? 'removeHostOnline' : 'removeHostOffline');
}

/** What removing a paired computer did, said once `removeHost` settles. */
export function removedWords(result: RemoveOutcome): string {
  return t(result === 'revoked' ? 'removeHostRevoked'
    : result === 'local' ? 'removeHostLocal' : 'removeHostDirectoryDone');
}

/** One-line connection summary for a paired computer. */
export function hostDetail(slot: Pick<HostSlot, 'status' | 'refusal' | 'lastOnline'>): string {
  if (slot.status === 'online') return t('wordOnline');
  if (slot.status === 'connecting') return `${t('connecting')}…`;
  if (slot.status === 'unauthorized') return refusalText(slot.refusal).short;
  return slot.lastOnline ? `${t('offline')} · ${ago(slot.lastOnline / 1000)}` : t('offline');
}

/** Whether this is the computer that served the page. */
function isHome(cfg: HostConfig): boolean {
  if (cfg.via || typeof location === 'undefined') return false;
  const port = location.port || (location.protocol === 'https:' ? '443' : '80');
  return cfg.host === location.hostname && String(cfg.port) === port;
}

/** The computer whose shared machine directory this panel shows: the one that
 *  served the page, else the first one paired here that this page can dial.
 *  One directory only — two computers listing each other would otherwise be
 *  four rows. */
export function directoryKey(s: Pick<FleetState, 'hosts' | 'order'>): string | null {
  const direct = s.order.map((k) => s.hosts[k]).filter((sl): sl is HostSlot => !!sl && !sl.cfg.via);
  const home = direct.find((sl) => isHome(sl.cfg)) ?? direct.find((sl) => dialable(sl.cfg.host));
  return home ? hostKey(home.cfg) : null;
}

/** The computer a page about one computer shows: the one picked in the
 *  panel, else the one the machine directory is read from. The board and the
 *  office are such pages — another computer picked is another board and
 *  another office, not the serving computer's under a different name. */
export function pickedKey(s: Pick<FleetState, 'hosts' | 'order' | 'focus'>): string | null {
  return s.focus && s.hosts[s.focus] ? s.focus : directoryKey(s);
}

/** The first answers a region of the panel is drawn from, by what asks them:
 *  `info` the greeting, `chats` the chat list, `residents` the roster,
 *  `limits` the plans' windows, `accounts` the sign-ins and `board` the
 *  board's snapshot (lib/divan.ts). See lib/first-pass.ts. */
export type FirstAnswer = 'info' | 'chats' | 'residents' | 'limits' | 'accounts' | 'board';
const FIRST: Record<FirstAnswer, boolean> = {
  info: true, chats: true, residents: true, limits: true, accounts: true, board: true,
};

export interface HostSlot {
  cfg: HostConfig;
  status: ConnStatus;
  info: HostInfo | null;
  catalog: Catalog | null;
  chats: Chat[];
  archiveMore?: boolean;
  archiveCursor?: number | null;
  archiveLoading?: boolean;
  archiveError?: string | null;
  groups: Group[];
  /** Agent id → its mark, from the last chat.list. */
  agentMarks: Record<string, AgentMark>;
  /** Project id → its picture, from the last chat.list. */
  projectMarks: Record<string, ProjectMark>;
  /** Who shares that computer, and which of them this browser is. One name
   *  or none is a computer with nobody to tell apart. */
  people: { names: string[]; me: string | null };
  projects: Project[];
  /** The computer's resident agents (`resident.list`), with what each is doing. */
  residents: Resident[];
  /** Why the last `resident.list` failed, until one succeeds. */
  residentsError?: string | null;
  residentsFailedAt?: number | null;
  /** What they can be drawn as (`agent.looks`); null on a daemon from before it. */
  looks?: AgentLooks | null;
  accounts: CliAccount[];
  /** account id → the windows that account last reported */
  limits: Record<string, LimitWindow[]>;
  /** Why the last `account.list` failed, until one succeeds. An empty list
   *  with this set is "could not read", never "there are none". */
  accountsError?: string | null;
  /** Whom this panel may share a sign-in with, from the last `account.list`;
   *  null or absent where it may not (anybody but the admin of a shared Mac). */
  accountSharing?: AccountSharing | null;
  /** set while a slow refresh (account.list shells out to the CLIs) is in flight */
  loading: Record<string, boolean>;
  lastOnline: number | null;
  /** Why the computer refused this panel's token, while status is unauthorized. */
  refusal?: Refusal | null;
  /** The first answers this computer has not given yet since its row was
   *  made: a region drawn from one of them waits for it (lib/first-pass.ts)
   *  rather than drawing an empty state that the answer then replaces. Each
   *  part is cleared when its answer comes back or fails, and all of them when
   *  the computer cannot be reached. Absent on a row a test fills by hand,
   *  which owes nothing. */
  unheard?: Partial<Record<FirstAnswer, boolean>>;
}

export interface Activity {
  id: number;
  hostKey: string;
  hostName: string;
  chatId: string | null;
  event: string;
  ts: number;
  text: string;
}

const ACTIVITY_MAX = 300;

/** The panel is the only client that talks to every paired computer at once —
 *  that is the whole point of it, and the reason it cannot reuse the phone's
 *  single-socket store. One RacClient per computer, all live, merged here.
 *  Clients are kept outside the store because they are not state: they are the
 *  thing that produces it. */
const clients = new Map<string, RacClient>();
const unsubs = new Map<string, (() => void)[]>();
/** List generations prevent a late refresh from replacing a newer snapshot. */
const refreshes = new Map<string, { listing: boolean }>();
const listEvents = new Map<string, Set<RacEvent[]>>();
const ARCHIVE_PAGE = 50;

/** Each pending list replays changes delivered after its request began. */
function watchList(key: string): { events: RacEvent[]; stop: () => void } {
  const events: RacEvent[] = [];
  const watchers = listEvents.get(key) ?? new Set<RacEvent[]>();
  listEvents.set(key, watchers);
  watchers.add(events);
  return { events, stop: () => {
    watchers.delete(events);
    if (!watchers.size && listEvents.get(key) === watchers) listEvents.delete(key);
  } };
}

/** The `account.list` each computer is answering right now, by key. */
const accountsInFlight = new Map<string, Promise<void>>();
/** `resident.list` in flight, and retries owed after a transient failure. */
const residentsInFlight = new Map<string, Promise<void>>();
const rosterQueued = new Set<string>();
const rosterStale = new Set<string>();
const rosterRetryStep = new Map<string, number>();
const rosterTimers = new Map<string, ReturnType<typeof setTimeout>>();
const ROSTER_RETRY_MS = [1500, 4000, 10000, 15000];

function clearRosterRetry(key: string) {
  const timer = rosterTimers.get(key);
  if (timer) { clearTimeout(timer); rosterTimers.delete(key); }
}

function oldResidentHost(e: any): boolean {
  return !!e && e.code !== 'offline' && /unknown (type|request)|no such type/i.test(String(e?.message ?? ''));
}

function rosterAgent(id: unknown): id is string {
  return typeof id === 'string' && !!id && id !== 'default' && !id.startsWith('chat:') && !id.startsWith('divan:');
}

function sameResidents(a: Resident[], b: Resident[]): boolean {
  return a.length === b.length && JSON.stringify(a) === JSON.stringify(b);
}

let activitySeq = 0;

/** Anything that wants every event from every computer without owning a socket.
 *  timeline.ts registers here; keeping it a plain registry is what stops the
 *  two stores from importing each other in a circle. */
type Tap = (hostKey: string, ev: RacEvent) => void;
const taps = new Set<Tap>();
export function onAnyEvent(tap: Tap): () => void {
  taps.add(tap);
  return () => { taps.delete(tap); };
}

/** Anything that wants to know when a computer's socket comes up or goes.
 *  timeline.ts uses it to catch an open chat up on what it missed meanwhile. */
type StatusTap = (hostKey: string, status: ConnStatus) => void;
const statusTaps = new Set<StatusTap>();
export function onAnyStatus(tap: StatusTap): () => void {
  statusTaps.add(tap);
  return () => { statusTaps.delete(tap); };
}

interface FleetState {
  hosts: Record<string, HostSlot>;
  order: string[];
  activity: Activity[];
  /** which computer the chat/projects/agents screens are looking at */
  focus: string | null;
  /** The computer picked last time that this load has not met yet: one that
   *  comes from the directory arrives after the first replies, not from
   *  storage. It is picked again when it does, and until the directory has
   *  answered a page about one computer waits rather than show another's.
   *  Anything that picks a computer meanwhile ends the wait. */
  pending: string | null;
  /** chats from every paired computer in one list, rather than just `focus`.
   *  `focus` keeps running underneath it — it is still the computer a new chat
   *  would start on, and the one the other screens look at. */
  allHosts: boolean;
  ready: boolean;
  /** Survives removing the last row, which opens onboarding. */
  removalNotice: string | null;
  /** A pairing from the address bar waiting on the person's confirmation. */
  urlPairing: HostConfig | null;

  boot: () => void;
  confirmUrlPairing: () => void;
  dismissUrlPairing: () => void;
  addHost: (cfg: HostConfig) => void;
  /** Register a computer in the shared machine directory from the link its
   *  `divan pair` printed, and show it. Resolves to its row's key. */
  registerPeer: (link: string) => Promise<string>;
  removeHost: (key: string) => Promise<'revoked' | 'local' | 'directory'>;
  setFocus: (key: string | null) => void;
  setAllHosts: (on: boolean) => void;
  refresh: (key: string) => Promise<void>;
  loadArchive: (key: string) => Promise<void>;
  refreshResidents: (key: string) => Promise<void>;
  refreshAccounts: (key: string) => Promise<void>;
  refreshLimits: (key: string) => Promise<void>;
  call: <T = any>(key: string, type: string, data?: Record<string, any>, timeoutMs?: number) => Promise<T>;
}

function emptySlot(cfg: HostConfig): HostSlot {
  return {
    cfg, status: 'idle', info: null, catalog: null,
    chats: [], groups: [], agentMarks: {}, projectMarks: {}, people: { names: [], me: null }, projects: [], residents: [], accounts: [], limits: {},
    loading: {}, lastOnline: null, unheard: { ...FIRST },
  };
}

function loadHosts(): HostConfig[] {
  try {
    const raw = localStorage.getItem('rac.hosts');
    if (!raw) return [];
    const list = JSON.parse(raw);
    return Array.isArray(list) ? list.filter((h) => h && h.host && h.port && h.token) : [];
  } catch { return []; }
}

function saveHosts(hosts: HostConfig[]) {
  localStorage.setItem('rac.hosts', JSON.stringify(hosts));
}

/** The computer picked last time, by where it answers. Kept because a page
 *  about one computer (the Board, the Office) has no computer in its address:
 *  without this a reload, or the same page in a second tab, was the first
 *  computer's again, with nothing on it saying whose it was. */
function loadFocus(): string | null {
  try { return localStorage.getItem('rac.focus') || null; } catch { return null; }
}

function saveFocus(key: string | null) {
  try {
    if (key) localStorage.setItem('rac.focus', key);
    else localStorage.removeItem('rac.focus');
  } catch { /* a browser with no storage picks again next time */ }
}

/** Which way the chat list was left last time. Remembered because it is a way
 *  of working, not a filter you re-pick every morning. */
function loadAllHosts(): boolean {
  try { return localStorage.getItem('rac.allHosts') === '1'; } catch { return false; }
}

/** A pairing handed over in the address bar: the `web` command opens the panel
 *  at …/#t=<token>&d=<device>, and the computer is the one that served the
 *  page (`h`, `p` and `n` say otherwise, for a link from before). Consumed
 *  once, then wiped from the URL so the token does not sit in the address bar
 *  or in history. */
function hostFromHash(): HostConfig | null {
  const hash = location.hash.replace(/^#/, '');
  if (!hash) return null;
  const q = new URLSearchParams(hash);
  const token = q.get('t');
  if (!token) return null;
  const host = q.get('h') || location.hostname || '127.0.0.1';
  const cfg: HostConfig = {
    token,
    host,
    port: Number(q.get('p') || location.port || (location.protocol === 'https:' ? 443 : 80)),
    // Its address, until it has said what it is called (see the greeting).
    name: q.get('n') || host,
    device_id: q.get('d') || undefined,
  };
  history.replaceState(null, '', location.pathname + location.search);
  return Number.isFinite(cfg.port) && cfg.port > 0 ? cfg : null;
}

/** A pairing the tunnel's Cloudflare Access sign-in stands for: the daemon
 *  answers `POST /tunnel/pair` only for a mail on its `tunnel_access_emails`,
 *  with the device it keeps for that mail and this hostname (see
 *  `tunnel_pair` in daemon/divan/server.py). The `web --at` link's fragment
 *  does not survive the Access login, so without this the person who just
 *  signed in met the setup screen. Anything but a token is no pairing, and the
 *  setup screen is shown as before. Only on https: the tunnel is the only door
 *  served over it. Given up after ten seconds, since nothing is drawn meanwhile. */
async function hostFromSignIn(): Promise<HostConfig | null> {
  if (typeof location === 'undefined' || location.protocol !== 'https:') return null;
  try {
    const r = await fetch('/tunnel/pair', { method: 'POST', cache: 'no-store', signal: AbortSignal.timeout(10_000) });
    const j = r.ok ? await r.json() : null;
    if (typeof j?.t !== 'string' || !j.t) return null;
    return {
      token: j.t, host: location.hostname, name: location.hostname,
      port: Number(location.port || 443), device_id: typeof j.d === 'string' ? j.d : undefined,
    };
  } catch { return null; }
}

/** Set while `boot` waits on `hostFromSignIn`, so a second call does not ask again. */
let booting = false;

export const useFleet = create<FleetState>((set, get) => ({
  hosts: {},
  order: [],
  activity: [],
  focus: null,
  pending: null,
  allHosts: loadAllHosts(),
  ready: false, removalNotice: null, urlPairing: null,

  boot: () => {
    if (get().ready || booting) return;
    const stored = loadHosts();
    const fromUrl = hostFromHash();
    if (!stored.length && !fromUrl) {
      // Nothing paired: behind the tunnel, the Access sign-in may be enough.
      booting = true;
      void hostFromSignIn().then((cfg) => {
        booting = false;
        if (cfg) saveHosts([cfg]);
        start(cfg ? [cfg] : [], set, get);
      });
      return;
    }
    const all = [...stored];
    if (fromUrl) {
      const i = all.findIndex((h) => hostKey(h) === hostKey(fromUrl));
      const sameToken = i >= 0 && all[i].token === fromUrl.token;
      const auto = !sameToken && isHome(fromUrl) && i < 0 && !stored.some((h) => dialable(h.host));
      if (auto) {
        all.push(fromUrl);
        saveHosts(all);
      } else if (!sameToken) {
        set({ urlPairing: fromUrl });
      }
    }
    start(all, set, get);
  },
  confirmUrlPairing: () => {
    const cfg = get().urlPairing;
    if (!cfg) return;
    set({ urlPairing: null });
    get().addHost(cfg);
  },
  dismissUrlPairing: () => {
    set({ urlPairing: null });
  },
  addHost: (cfg) => {
    set({ removalNotice: null });
    const key = hostKey(cfg);
    const all = loadHosts().filter((h) => hostKey(h) !== key);
    all.push(cfg);
    saveHosts(all);
    set((s) => ({
      hosts: { ...s.hosts, [key]: emptySlot(cfg) },
      order: s.order.includes(key) ? s.order : [...s.order, key],
      focus: s.pending === key ? key : (s.focus ?? key),
      pending: s.pending === key ? null : s.pending,
    }));
    detach(key);
    attach(cfg, set, get);
  },

  registerPeer: async (link) => {
    const home = directoryKey(get());
    if (!home) throw new Error(t('errNoMachineDirectory'));
    const peer = await get().call<DirectoryPeer>(home, 'fleet.add', { link });
    await loadDirectory(home, set, get);
    return peer.addr;
  },

  removeHost: async (key) => {
    const slot = get().hosts[key];
    if (slot?.cfg.via) {
      // A computer from the shared directory is unpaired there, for every
      // browser at once: the gateway forgets it and tells it to forget the
      // gateway's credential. Nothing is revoked from this browser's token,
      // which is the gateway's own computer's and still in use.
      const home = hostKey({ host: slot.cfg.host, port: slot.cfg.port });
      await get().call(home, 'fleet.remove', { id: slot.cfg.via });
      saveHosts(loadHosts().filter((h) => hostKey(h) !== key));
      dropSlot(key, set);
      return 'directory';
    }
    // Keep the credential and its socket until the server acknowledges revocation.
    // An online failure is retryable; an offline removal only forgets this panel.
    const online = slot?.status === 'online';
    if (online) await get().call(key, 'device.revoke_self', {});
    // Pairing may have changed while the server was answering.
    if (get().hosts[key]?.cfg.token !== slot?.cfg.token) throw new Error(t('removeHostChanged'));
    detach(key);
    saveHosts(loadHosts().filter((h) => hostKey(h) !== key));
    if (loadFocus() === key) saveFocus(null);
    set((s) => {
      const hosts = { ...s.hosts };
      delete hosts[key];
      const order = s.order.filter((k) => k !== key);
      return { hosts, order, focus: s.focus === key ? (order[0] ?? null) : s.focus,
        removalNotice: t(online ? 'removeHostRevoked' : 'removeHostLocal') };
    });
    return online ? 'revoked' : 'local';
  },

  setFocus: (key) => {
    // The same computer again is still a decision: it ends a wait for another.
    if (get().focus === key && !get().pending) return;
    saveFocus(key);
    set({ focus: key, pending: null });
  },

  setAllHosts: (on) => {
    localStorage.setItem('rac.allHosts', on ? '1' : '0');
    set({ allHosts: on });
  },

  call: async (key, type, data = {}, timeoutMs) => {
    const c = clients.get(key);
    if (!c) throw new Error(t('errComputerNotConnected'));
    return c.call(type, data, timeoutMs);
  },

  refresh: async (key) => {
    const c = clients.get(key);
    if (!c) return;
    const request = { listing: true };
    patch(set, key, (slot) => slot.archiveLoading ? { ...slot, archiveLoading: false } : slot);
    refreshes.set(key, request);
    const current = () => clients.get(key) === c && refreshes.get(key) === request;
    const watched = watchList(key);
    await Promise.allSettled([
      c.call('chat.list', { include_archived: true, archived_limit: ARCHIVE_PAGE }).then((list) => {
        if (!current()) return;
        const archived = (list.chats as Chat[]).filter((chat) => chat.archived);
        patch(set, key, (slot) => watched.events.reduce(reduce, {
          ...slot, chats: list.chats, groups: list.groups,
          agentMarks: list.agent_marks ?? {}, projectMarks: list.project_marks ?? {},
          people: list.people ?? slot.people,
          archiveMore: archived.length >= ARCHIVE_PAGE,
          archiveCursor: archived.length ? Math.min(...archived.map((chat) => chat.updated_at)) : null,
          archiveLoading: false, archiveError: null,
        }));
      }).finally(() => { request.listing = false; watched.stop(); heard(key, 'chats'); }),
      c.call('host.projects', {}).then((projects) => {
        if (current()) patch(set, key, (slot) => ({ ...slot, projects: projects.projects }));
      }),
      c.call('host.info', {}).then(async (info) => {
        if (!current()) return;
        patch(set, key, (slot) => ({ ...slot, info }));
        await adoptLocalCwd(key, info);
      }),
      loadResidents(key, c, set, true),
      c.call('limits.get', {}).then((lim) => {
        if (current()) patch(set, key, (slot) => ({ ...slot, limits: lim?.accounts ?? {} }));
      }).finally(() => heard(key, 'limits')),
    ]);
  },

  loadArchive: async (key) => {
    const slot = get().hosts[key];
    const c = clients.get(key);
    if (!c || !slot?.archiveMore || slot.archiveLoading || slot.status !== 'online' || refreshes.get(key)?.listing) return;
    const version = refreshes.get(key);
    const current = () => clients.get(key) === c && refreshes.get(key) === version;
    const watched = watchList(key);
    patch(set, key, (s) => ({ ...s, archiveLoading: true, archiveError: null }));
    try {
      const page = await c.call('chat.archived', { before: slot.archiveCursor, limit: ARCHIVE_PAGE });
      if (!current()) return;
      patch(set, key, (s) => {
        const known = new Set(s.chats.map((chat) => chat.id));
        const chats: Chat[] = page.chats ?? [];
        return watched.events.reduce(reduce, { ...s,
          chats: [...s.chats, ...chats.filter((chat) => {
            if (known.has(chat.id)) return false;
            known.add(chat.id);
            return true;
          })],
          agentMarks: { ...s.agentMarks, ...page.agent_marks },
          projectMarks: { ...s.projectMarks, ...page.project_marks },
          archiveMore: !!page.more,
          archiveCursor: chats.length ? Math.min(...chats.map((chat) => chat.updated_at)) : s.archiveCursor,
        });
      });
    } catch (e: any) {
      if (current()) patch(set, key, (s) => ({ ...s, archiveError: e?.message ?? t('loadArchiveFailed') }));
    } finally {
      watched.stop();
      if (current()) patch(set, key, (s) => ({ ...s, archiveLoading: false }));
    }
  },

  /** account.list shells out to both CLIs and can take seconds, so it is never
   *  part of the connect path — whoever needs it asks for it, and the Machine
   *  place asks on the way in because the sign-in that is expiring is counted
   *  on a row of its drawer.
   *
   *  Asked through this store's own `call` rather than by reaching into the
   *  client map, like every other request the panel makes: a caller that wants
   *  to say why it failed (Settings › Accounts does) still gets the rejection. */
  refreshAccounts: (key) => {
    // Several screens ask on the way in (the chat's Account sheet, Settings ›
    // Accounts and › New chats); one shell-out answers all of them.
    const going = accountsInFlight.get(key);
    if (going) return going;
    const run = (async () => {
      patch(set, key, (s) => ({ ...s, loading: { ...s.loading, accounts: true } }));
      try {
        const r = await get().call<AccountList>(key, 'account.list', {});
        patch(set, key, (s) => ({
          ...s, accounts: r.accounts ?? [], accountsError: null, accountSharing: r.sharing ?? null,
        }));
      } catch (e: any) {
        // Kept on the slot, so whoever draws the list says why it is empty
        // rather than that the computer has no accounts.
        const why = e?.message || String(e) || t('fleetTheAccountsCouldNot');
        patch(set, key, (s) => ({ ...s, accountsError: why }));
        throw e;
      } finally {
        accountsInFlight.delete(key);
        patch(set, key, (s) => ({ ...s, loading: { ...s.loading, accounts: false } }));
        heard(key, 'accounts');
      }
    })();
    accountsInFlight.set(key, run);
    return run;
  },

  refreshResidents: async (key) => {
    const c = clients.get(key);
    const caller = c ?? (get().hosts[key]
      ? { call: <T = any>(type: string, data?: Record<string, any>) => get().call<T>(key, type, data) }
      : null);
    if (!caller) return;
    await loadResidents(key, caller, set, true);
  },

  /** Every sign-in's plan, asked of the service rather than remembered: what
   *  is on record is only as new as the last turn each one ran, which for a
   *  sign-in nobody used since yesterday is yesterday's figure. */
  refreshLimits: async (key) => {
    const lim = await get().call<{ accounts?: Record<string, LimitWindow[]> }>(
      key, 'limits.get', { fresh: true });
    patch(set, key, (s) => ({ ...s, limits: lim?.accounts ?? s.limits }));
  },
}));

/** Hand the folder this browser used to remember for new chats to the
 *  computer, once, where nobody has set one there yet (`localCwdToAdopt`), and
 *  forget it here either way: from now on the computer's answer is the only
 *  one. A folder it refuses — gone, or outside its roots — is simply dropped. */
async function adoptLocalCwd(key: string, info: any): Promise<void> {
  const prefs = usePrefs.getState();
  const local = prefs.defaults[key]?.cwd;
  const cwd = localCwdToAdopt(info, local);
  if (!cwd) return;
  const c = clients.get(key);
  if (!c) return;
  try { await c.call('host.default_cwd', { cwd }); } catch { /* refused: nothing to keep */ }
  usePrefs.getState().setDefaults(key, { cwd: null });
}

type Setter = (fn: (s: FleetState) => Partial<FleetState>) => void;

function patch(set: Setter, key: string, fn: (slot: HostSlot) => HostSlot) {
  set((s) => {
    const slot = s.hosts[key];
    if (!slot) return s;
    const next = fn(slot);
    return next === slot ? s : { hosts: { ...s.hosts, [key]: next } };
  });
}

function pushActivity(set: Setter, key: string, name: string, ev: RacEvent, text: string) {
  const item: Activity = {
    id: ++activitySeq, hostKey: key, hostName: name,
    chatId: ev.chat_id, event: ev.event, ts: ev.ts || Date.now() / 1000, text,
  };
  set((s) => ({ activity: [item, ...s.activity].slice(0, ACTIVITY_MAX) }));
}

/** One line for the live feed, or null for the events that are only noise at
 *  fleet level (every token of a streaming answer, for one). */
function activityText(ev: RacEvent): string | null {
  const d = ev.data || {};
  switch (ev.event) {
    case 'tool.use': return `${d.tool} ${firstArg(d.input)}`.trim();
    case 'tool.result': return d.is_error ? t('fleetTheToolErrored') : null;
    case 'approval.request': return t('fleetAwaitingApproval', { tool: d.tool });
    case 'approval.resolved': return t('fleetApprovalResolved', { decision: d.decision === 'allow' ? t('decisionAllow') : d.decision === 'deny' ? t('decisionDeny') : String(d.decision ?? '') });
    case 'turn.started': return t('fleetTurnStarted');
    case 'turn.done': { const c = fmtCost(d.cost_usd); return c ? t('fleetTurnDone', { c }) : t('fleetTurnDone2'); }
    case 'turn.error': return t('fleetTurnError', { message: String(d.message ?? '').slice(0, 120) });
    case 'message.user': return d.queued ? t('fleetMessageQueued') : t('fleetMessageSent');
    default: return null;
  }
}

function firstArg(input: any): string {
  if (!input || typeof input !== 'object') return '';
  const v = input.command ?? input.file_path ?? input.path ?? input.pattern ?? input.prompt ?? '';
  return String(v).replace(/\s+/g, ' ').slice(0, 90);
}

/** Empty where the turn reported no cost, so that the line says `turn done`
 *  rather than `turn done · —`: a dash is not a figure. */
function fmtCost(v: any): string {
  const n = Number(v);
  return Number.isFinite(n) ? `$${n.toFixed(3)}` : '';
}

/** Show what is paired, and connect to it. */
function start(all: HostConfig[], set: Setter, get: () => FleetState) {
  const hosts: Record<string, HostSlot> = {};
  for (const cfg of all) hosts[hostKey(cfg)] = emptySlot(cfg);
  const order = all.map(hostKey);
  const kept = loadFocus();
  set(() => ({ hosts, order, ready: true, focus: kept && hosts[kept] ? kept : (order[0] ?? null) }));
  // Only a directory can bring a computer that is not in storage.
  if (kept && !hosts[kept] && directoryKey(get())) set(() => ({ pending: kept }));
  for (const cfg of all) attach(cfg, set, get);

  // Dev server only: `npm run dev` runs on its own origin with no pairing in
  // the URL, so a gitignored public/dev-host.json stands in for one. Vite
  // strips this whole block from a production build.
  if (import.meta.env.DEV && !all.length) {
    fetch('/dev-host.json')
      .then((r) => (r.ok ? r.json() : null))
      .then((cfg) => { if (cfg?.token && cfg?.host) get().addHost(cfg); })
      .catch(() => {});
  }
}

function attach(cfg: HostConfig, set: Setter, get: () => FleetState) {
  const key = hostKey(cfg);
  const c = new RacClient();
  clients.set(key, c);

  const offStatus = c.onStatus((status: ConnStatus) => {
    patch(set, key, (slot) => ({
      ...slot, status, refusal: c.refusal,
      lastOnline: status === 'online' ? Date.now() : slot.lastOnline,
      // Not reached: nothing is coming from it soon, and nothing waits for it.
      ...(status === 'offline' || status === 'unauthorized' ? { unheard: {} } : null),
    }));
    for (const tap of statusTaps) tap(key, status);
    if (status === 'offline' || status === 'unauthorized') clearRosterRetry(key);
    // The directory's own computer cannot be reached: nothing is coming from it.
    if ((status === 'offline' || status === 'unauthorized') && get().pending && directoryKey(get()) === key) {
      set(() => ({ pending: null }));
    }
    if (status === 'online') {
      // No `device_name`: `cfg.name` is the computer's, and sending it renamed
      // this browser's device there, over the name it was paired under.
      c.call('hello', {})
        .then((r: any) => {
          // Paired from a link that named nothing: the computer's own name is
          // kept from here on, so a page address with that name in it resolves
          // before the next greeting. A name somebody gave is left alone.
          const now = get().hosts[key]?.cfg;
          const named = now && !now.via && now.name === now.host && r.host?.name ? String(r.host.name) : null;
          // Only a computer still kept is renamed: a greeting that lands after
          // the pairings were cleared must not write an empty list back.
          const kept = named ? loadHosts() : [];
          if (kept.some((h) => hostKey(h) === key)) {
            saveHosts(kept.map((h) => (hostKey(h) === key ? { ...h, name: named! } : h)));
          }
          patch(set, key, (slot) => ({
            ...slot, cfg: named ? { ...slot.cfg, name: named } : slot.cfg,
            info: r.host ?? slot.info, catalog: r.catalog ?? slot.catalog,
            unheard: slot.unheard && { ...slot.unheard, info: false },
          }));
        })
        // The directory beside the lists, not after them: the computer picked
        // last time may be in it, and the panel waits for that one.
        .then(() => Promise.all([get().refresh(key), loadDirectory(key, set, get)]))
        .catch((e) => {
          console.warn('rac: greeting', key, 'failed', e);
          // Whatever the greeting was to bring is not coming on this socket.
          patch(set, key, (slot) => (slot.unheard ? { ...slot, unheard: {} } : slot));
          // The directory is asked after the greeting: it was not.
          if (get().pending && directoryKey(get()) === key) set(() => ({ pending: null }));
        });
      // Language packs and brand come only from the serving/directory computer.
      pullTrustedPacks(key, get);
    }
  });

  const offEvent = c.on((ev: RacEvent) => {
    const name = get().hosts[key]?.info?.name || cfg.name;
    recordListEvent(key, ev);
    patch(set, key, (slot) => reduce(slot, ev));
    for (const tap of taps) tap(key, ev);
    if (ev.event === 'fleet.changed') void loadDirectory(key, set, get);
    // A routine added, run or finished, or an agent made: read the roster again.
    // Presence alone is folded in by `reduce`, without asking — unless the last
    // `resident.list` failed or an agent this slot does not hold yet spoke up.
    if (ev.event === 'routines.changed') void loadResidents(key, c, set, true);
    if (ev.event === 'agent.presence') {
      const slot = get().hosts[key];
      const aid = ev.data?.agent_id;
      const stale = rosterStale.has(key) || !!slot?.residentsError;
      if (slot && (stale || (rosterAgent(aid) && !(slot.residents ?? []).some((r) => r.agent_id === aid)))) {
        void loadResidents(key, c, set, !stale);
      }
    }
    const line = activityText(ev);
    if (line) pushActivity(set, key, name, ev, line);
    // The computer asked the service and a sign-in's plan moved.
    if (ev.event === 'limits.changed' && ev.data?.accounts) {
      patch(set, key, (slot) => ({ ...slot, limits: ev.data.accounts }));
    }
    // A finished turn is when spend and plan usage actually moved.
    if (ev.event === 'turn.done') {
      c.call('limits.get', {})
        .then((lim: any) => patch(set, key, (slot) => ({ ...slot, limits: lim?.accounts ?? slot.limits })))
        .catch(() => {});
    }
  });

  unsubs.set(key, [offStatus, offEvent]);
  // An HTTPS page may not open a plain socket, and the browser says so in red
  // on every retry. A computer this page cannot dial is left offline here;
  // if the directory has it, loadDirectory replaces this row with one that
  // goes through the gateway.
  if (!cfg.via && !dialable(cfg.host)) {
    patch(set, key, (slot) => ({ ...slot, status: 'offline', unheard: {} }));
    return;
  }
  c.connect(cfg.host, cfg.port, cfg.token, cfg.via);
}

/** Forget a row in this tab only: its socket and its slot. */
function dropSlot(key: string, set: Setter) {
  detach(key);
  if (loadFocus() === key) saveFocus(null);
  set((s) => {
    if (!s.hosts[key]) return {};
    const hosts = { ...s.hosts };
    delete hosts[key];
    const order = s.order.filter((k) => k !== key);
    return { hosts, order, focus: s.focus === key ? (order[0] ?? null) : s.focus };
  });
}

/** Show every computer in the shared directory of `key`, reached through it.
 *
 *  The directory is the computer's, not this browser's: nothing of it is put
 *  in localStorage, so a reload, or a browser that has never seen the peer,
 *  asks again and finds the same rows. A computer this browser paired on its
 *  own and can still dial keeps that pairing; one it cannot dial from this
 *  page — any tailnet address, from the HTTPS panel — is reached through the
 *  gateway instead. A daemon too old to know `fleet.list` simply has no
 *  directory. */
async function loadDirectory(key: string, set: Setter, get: () => FleetState): Promise<void> {
  const home = get().hosts[key];
  if (!home || home.cfg.via || directoryKey(get()) !== key) return;
  let peers: DirectoryPeer[];
  try {
    peers = (await get().call<{ peers?: DirectoryPeer[] }>(key, 'fleet.list', {})).peers ?? [];
  } catch {
    // No directory to wait for: the computer picked last time is not coming.
    if (get().pending) set(() => ({ pending: null }));
    return;
  }
  const wanted = new Map<string, HostConfig>();
  for (const p of peers) {
    if (p.addr === key) continue;
    wanted.set(p.addr, {
      host: home.cfg.host, port: home.cfg.port, token: home.cfg.token,
      name: p.name, via: p.id, addr: p.addr,
    });
  }
  for (const k of get().order) {
    const sl = get().hosts[k];
    if (sl?.cfg.via && !wanted.has(k)) dropSlot(k, set);
  }
  for (const [k, cfg] of wanted) {
    const sl = get().hosts[k];
    if (sl && !sl.cfg.via && dialable(sl.cfg.host)) continue;
    if (sl && sl.cfg.via === cfg.via && sl.cfg.host === cfg.host && sl.cfg.port === cfg.port
        && sl.cfg.token === cfg.token) {
      if (sl.cfg.name !== cfg.name) patch(set, k, (x) => ({ ...x, cfg: { ...x.cfg, name: cfg.name } }));
      continue;
    }
    detach(k);
    set((s) => ({
      hosts: { ...s.hosts, [k]: emptySlot(cfg) },
      order: s.order.includes(k) ? s.order : [...s.order, k],
      focus: s.pending === k ? k : (s.focus ?? k),
      pending: s.pending === k ? null : s.pending,
    }));
    attach(cfg, set, get);
  }
  // The directory has answered: a computer it did not bring is not waited
  // for, now or on the next load.
  if (get().pending) {
    saveFocus(null);
    set(() => ({ pending: null }));
  }
}

function detach(key: string) {
  clearRosterRetry(key);
  rosterRetryStep.delete(key);
  rosterStale.delete(key);
  rosterQueued.delete(key);
  residentsInFlight.delete(key);
  refreshes.delete(key);
  listEvents.delete(key);
  for (const off of unsubs.get(key) ?? []) off();
  unsubs.delete(key);
  clients.get(key)?.disconnect();
  clients.delete(key);
}

/** The roster, asked again, and the looks it is drawn in: a pack changed on
 *  that computer is a new version, and the pictures are fetched again by it.
 *  A daemon from before either says no, and that part stays empty. */
async function loadResidents(key: string, c: RacClient | Pick<RacClient, 'call'>, set: Setter, fresh = false): Promise<void> {
  const isClient = c instanceof RacClient;
  const active = () => (isClient ? clients.get(key) === c : !clients.has(key) && !!useFleet.getState().hosts[key]);
  if (!active()) return;
  const inflight = residentsInFlight.get(key);
  if (inflight) {
    if (fresh) rosterQueued.add(key);
    return inflight;
  }
  if (fresh) rosterRetryStep.delete(key);
  clearRosterRetry(key);
  let run: Promise<void> | null = null;
  run = (async () => {
    try {
      const [list, looks] = await Promise.allSettled([
        c.call('resident.list', {}),
        c.call('agent.looks', {}),
      ]);
      if (!active()) return;
      if (looks.status === 'fulfilled') {
        const next = looks.value;
        patch(set, key, (slot) => (slot.looks?.version === next?.version ? slot : { ...slot, looks: next }));
      } else if (oldResidentHost(looks.reason)) {
        patch(set, key, (slot) => ({ ...slot, looks: null }));
      } else {
        patch(set, key, (slot) => (slot.looks === undefined ? { ...slot, looks: null } : slot));
      }
      if (list.status === 'fulfilled') {
        const next: Resident[] = list.value?.residents ?? [];
        rosterStale.delete(key);
        rosterRetryStep.delete(key);
        clearRosterRetry(key);
        patch(set, key, (slot) => (slot.residentsError === null && slot.residentsFailedAt === null && sameResidents(slot.residents, next)
          ? slot
          : { ...slot, residents: next, residentsError: null, residentsFailedAt: null }));
      } else if (oldResidentHost(list.reason)) {
        rosterStale.delete(key);
        rosterRetryStep.delete(key);
        clearRosterRetry(key);
        patch(set, key, (slot) => (slot.residentsError === null && slot.residentsFailedAt === null
          ? slot
          : { ...slot, residentsError: null, residentsFailedAt: null }));
      } else {
        const err = list.reason;
        const message = err?.message || String(err) || 'resident.list failed';
        rosterStale.add(key);
        patch(set, key, (slot) => {
          const why = slot.residents.length ? null : message;
          const failedAt = why ? (slot.residentsFailedAt ?? Date.now()) : null;
          return slot.residentsError === why && slot.residentsFailedAt === failedAt
            ? slot
            : { ...slot, residentsError: why, residentsFailedAt: failedAt };
        });
        if (isClient && c.status === 'online' && !rosterTimers.has(key)) {
          const step = rosterRetryStep.get(key) ?? 0;
          const delay = ROSTER_RETRY_MS[Math.min(step, ROSTER_RETRY_MS.length - 1)];
          rosterRetryStep.set(key, step + 1);
          const timer = setTimeout(() => {
            rosterTimers.delete(key);
            if (clients.get(key) === c && c.status === 'online') void loadResidents(key, c, set);
          }, delay);
          (timer as any).unref?.();
          rosterTimers.set(key, timer);
        }
      }
      heard(key, 'residents');
    } finally {
      if (residentsInFlight.get(key) === run) residentsInFlight.delete(key);
      if (rosterQueued.delete(key) && isClient && clients.get(key) === c && c.status === 'online') {
        void loadResidents(key, c, set, true);
      }
    }
  })();
  residentsInFlight.set(key, run);
  return run;
}

/** A first answer in, or given up on: whatever waited for it is drawn. */
export function heard(key: string, part: FirstAnswer): void {
  patch(useFleet.setState, key, (slot) => (slot.unheard?.[part]
    ? { ...slot, unheard: { ...slot.unheard, [part]: false } } : slot));
}

/** Fold one event into a computer's slot. Chat timelines are built elsewhere
 *  (timeline.ts); this only keeps the fleet-level lists true. */
function reduce(slot: HostSlot, ev: RacEvent): HostSlot {
  const d: any = ev.data || {};
  switch (ev.event) {
    case 'host.status':
      return { ...slot, info: d };
    case 'chats.changed':
      return { ...slot, chats: d.chats ?? slot.chats };
    case 'groups.changed':
      return { ...slot, groups: d.groups ?? slot.groups };
    case 'chat.created':
      return { ...slot, chats: [d, ...slot.chats.filter((c) => c.id !== d.id)] };
    case 'chat.updated':
      return { ...slot, chats: slot.chats.some((c) => c.id === d.id)
        ? slot.chats.map((c) => (c.id === d.id ? d : c)) : [d, ...slot.chats] };
    case 'chat.deleted':
      return { ...slot, chats: slot.chats.filter((c) => c.id !== d.id) };
    case 'agent.presence':
      return { ...slot, residents: (slot.residents ?? []).map((r) => (r.agent_id === d.agent_id ? { ...r, presence: d } : r)) };
    default:
      return slot;
  }
}

function recordListEvent(key: string, ev: RacEvent): void {
  if (!['chat.created', 'chat.updated', 'chat.deleted', 'chats.changed', 'groups.changed'].includes(ev.event)) return;
  for (const events of listEvents.get(key) ?? []) events.push(ev);
}

/** A chat as a computer just answered with it, put in that computer's list
 *  the way its `chat.updated` broadcast would put it: the list says what was
 *  done without waiting on the event behind the answer. */
export function putChat(key: string, chat: Chat): void {
  recordListEvent(key, { event: 'chat.updated', data: chat } as RacEvent);
  patch(useFleet.setState, key, (slot) => reduce(slot, { event: 'chat.updated', data: chat } as RacEvent));
}

export function clientFor(key: string): RacClient | undefined {
  return clients.get(key);
}

/** Check every computer now, rather than at the next heartbeat. What the tab
 *  was doing while it was in the background is exactly what kills a socket
 *  quietly, so coming back to the front is the moment to ask. */
export function pokeAll(): void {
  for (const [key, c] of clients) {
    c.poke();
    const slot = useFleet.getState().hosts[key];
    if ((c.status === 'online' || slot?.status === 'online') && (rosterStale.has(key) || slot?.residentsError)) {
      void loadResidents(key, c, useFleet.setState);
    }
  }
}

/** Everything that is running, anywhere, newest first — the one question the
 *  panel exists to answer. */
export interface Running { hostKey: string; hostName: string; chat: Chat }

export function selectRunning(s: FleetState): Running[] {
  const out: Running[] = [];
  for (const key of s.order) {
    const slot = s.hosts[key];
    if (!slot) continue;
    const name = slot.info?.name || slot.cfg.name;
    for (const chat of slot.chats) {
      if (chat.status !== 'idle') out.push({ hostKey: key, hostName: name, chat });
    }
  }
  return out.sort((a, b) => {
    const rank = (c: Chat) => (c.status === 'awaiting_approval' ? 0 : 1);
    return rank(a.chat) - rank(b.chat) || b.chat.updated_at - a.chat.updated_at;
  });
}

function pullTrustedPacks(key: string, get: () => FleetState): void {
  if (directoryKey(get()) !== key) return;
  const c = clients.get(key);
  if (!c || get().hosts[key]?.status !== 'online') return;
  c.call('lang.get', { lang: 'tr' })
    .then((r: any) => { if (directoryKey(get()) === key) setPacks('tr', r?.packs); })
    .catch(() => {});
  c.call('brand.get', { have: brandVersion() || undefined })
    .then((r: any) => { if (directoryKey(get()) === key) setBrand(r); })
    .catch(() => {});
}

// The language a person who picked none opens in is the serving computer's to
// set (config.toml `default_lang`), not any other's; read again whenever that
// computer, or what it said, changes. Before it has answered, the stored one holds.
useFleet.subscribe((s, prev) => {
  if (s.hosts === prev.hosts && s.order === prev.order) return;
  // Every slot the panel makes has a cfg; a test may fill the store with less.
  if (!s.order.every((k) => s.hosts[k]?.cfg)) return;
  const prevHome = prev.order.every((k) => prev.hosts[k]?.cfg) ? directoryKey(prev) : null;
  const k = directoryKey(s);
  if (prevHome && prevHome !== k && !s.hosts[prevHome]) {
    clearPacks();
    clearBrand();
  }
  if (k && k !== prevHome && s.hosts[k]?.status === 'online') {
    pullTrustedPacks(k, useFleet.getState);
  }
  const info = k ? s.hosts[k]?.info : null;
  if (info) setComputerLang(info.default_lang);
});
