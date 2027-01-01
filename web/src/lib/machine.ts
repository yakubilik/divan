/** What the eight pages of the Machine drawer say, decided away from the screens
 *  that draw them.
 *
 *  Web15 draws all eight — Machines, Executors, Terminals, Remote screen,
 *  Accounts & sign-ins, Quota thresholds, Admin, Settings — as one column of
 *  rows and one page beside it, and six of those eight are a table: a machine
 *  and what it is doing, an executor and what it is on, a sign-in and when it
 *  stops working, a threshold and what it does when it is crossed. A table is
 *  arithmetic, and arithmetic belongs where `scripts/test-machine.mjs` can run
 *  it without a browser. Nothing in here draws anything and nothing in here
 *  holds a socket.
 *
 *  Two rules, and they are the same two the Dashboard's own decisions
 *  (`lib/overview.ts`) follow:
 *
 *    · **a figure with no source is not drawn.** A machine that has never
 *      answered has no quota, no last contact and no running count — it says so
 *      rather than reading `0%`, which is a measurement nobody made.
 *    · **a state is a word before it is a colour.** Every row carries the
 *      sentence as well as the tone, so the page is readable in grey.
 *
 *  What the panel cannot answer it does not put on screen. Web15's own frames
 *  draw a fleet of connected services — GitHub, Stripe, App Store Connect — and
 *  a cloud with backups in it; this panel talks to daemons on paired computers
 *  and the sign-ins it knows about are the ones its agents work through, so
 *  those are the rows. The shape is the frame's; the facts are the daemon's.
 */
import { create } from 'zustand';
import { outOfQuota, spent, waiting, type DivanView, type HostView, type MergedCard,
  type MergedQuota } from './divan';
import { executorWord } from './overview';
import { executorFace } from './sessions';
import type { Chat, CliAccount, DivanExecutor, LimitWindow, Provider } from './protocol';
import { EXECUTORS, type State, type Tone } from './theme';
import { locale as uiLocale, t as tl } from './i18n';

/** How long ago, in whole words — the panel's own `uptime` where a duration is
 *  said out loud, and `ago` where a moment is. Passed in rather than chosen
 *  here, the way `lib/overview.ts` takes its own. */
export type Ago = (seconds: number | null) => string;
export type Stamp = (at: number | null) => string;

/** A percentage the frames' way: `41%`, and a word where nobody measured — a
 *  dash in a column of numbers is a number you cannot read, not an absence you
 *  can. */
export function pct(share: number | null | undefined): string {
  return share == null || !Number.isFinite(share) ? tl('machineNotMeasured') : `${Math.round(share * 100)}%`;
}

// ── 1 · the machines table (Web15 W12, Web14 W10) ───────────────────────────

/** What a row of that table can offer. The frame draws two or three buttons at
 *  the end of every row and a `···` after them; these are the ones that do
 *  something this panel can do, and the `···` is not drawn as a menu of
 *  nothing. `terminal`, `screen` and `folders` are the three pages that are
 *  about one computer, and pressing one goes there with that computer in hand. */
export type MachineAction = 'terminal' | 'screen' | 'folders' | 'retry' | 'remove';

export const ACTION_LABEL: Record<MachineAction, string> = {
  get terminal() { return tl('shellTerminal'); }, get screen() { return tl('shellScreen'); }, get folders() { return tl('shellFolders'); },
  get retry() { return tl('tryAgain'); }, get remove() { return tl('remove'); },
};

/** One machine, as the table reads it. */
export interface MachineLine {
  /** The key it was paired under, which is what an action names. */
  key: string;
  /** Its own name for itself, in mono. */
  machine: string;
  /** The grey line under it: `Mac Studio M2 Ultra · macOS 15.1`. Empty where the
   *  machine has never said what it is. */
  detail: string;
  state: State;
  /** `reachable`, `unreachable`, `never answered`. */
  says: string;
  tone: Tone;
  /** `12s ago`, or nothing at all where it never has. */
  contact: string;
  /** `3 tasks`, `1 · unknown`, `idle`. */
  running: string;
  /** How much of its plan today is gone — the frame's `quota use today`.
   *  `not measured` on a machine that measures none: a table with nothing to
   *  put in a cell says so in words, it does not draw a dash. */
  quota: string;
  quotaTone: Tone;
  actions: MachineAction[];
  /** The row washed in its state, which is what the frame does to the machine
   *  that cannot be reached. */
  wash: boolean;
}

export function machineLines(view: DivanView, ago: Ago, t: Thresholds): MachineLine[] {
  return view.hosts.map((h) => {
    const never = h.missing && h.age == null;
    const state: State = h.reachable ? 'running' : never ? 'quiet' : 'asking';
    return {
      key: h.key,
      machine: h.machine,
      detail: [[h.os, h.osVersion].filter(Boolean).join(' '), h.error]
        .filter(Boolean).join(' · '),
      state,
      says: h.reachable ? tl('wordReachable') : never ? tl('machineNeverAnswered') : tl('wordUnreachable'),
      tone: h.reachable ? 'run' : never ? 'ink3' : 'amber',
      contact: h.age == null ? '' : tl('agoWords', { ago: ago(h.age) }),
      running: runningWords(h),
      // Spent is not 100% used: a machine with nothing left says so in words.
      quota: outOfQuota(h) ? tl('machineNoneLeft')
        : h.quota?.left == null ? tl('machineNotMeasured') : pct(1 - h.quota.left),
      quotaTone: hostQuotaTone(h, t),
      // Remove on every card: the online one too, which is the one a person
      // most often means to unpair (it used to be a side menu away).
      actions: h.reachable ? ['terminal', 'screen', 'folders', 'remove'] : ['retry', 'remove'],
      wash: !h.reachable && !never,
    };
  });
}

/** What a machine is running, and whether that is still true. A machine that
 *  has gone quiet was running something when it was last heard and nobody can
 *  say what it is doing now, which is the frame's `1 · unknown`. */
function runningWords(h: HostView): string {
  if (h.missing) return tl('wordUnknown');
  if (!h.running) return h.reachable ? tl('wordIdle') : `0 · ${tl('wordUnknown')}`;
  const tasks = h.running === 1 ? tl('oneTask') : tl('nTasks', { n: h.running });
  return h.reachable ? tasks : `${h.running} · ${tl('wordUnknown')}`;
}

/** Which tone one machine's plan is read in — the thresholds applied to one
 *  computer rather than to the fleet, because it is one computer's row. */
function hostQuotaTone(h: HostView, t: Thresholds): Tone {
  if (!h.quota || h.stale || h.quota.unknown) return 'ink3';
  if (h.quota.spent) return 'red';
  if (h.quota.left == null) return 'ink3';
  if (h.quota.left <= t.stop) return 'red';
  if (h.quota.left <= t.warn) return 'amber';
  return 'ink2';
}

// ── 2 · the executors (Web15 W13, Web14 W10) ────────────────────────────────

/** One worker, running or not. The frame's columns are executor · what it's
 *  for · machine · doing now · state, and every one of them is read off the
 *  merge: an agent at work is a row, a reachable machine with no coding agent
 *  on it is the row that says that machine could take a ticket, and the cards
 *  whose executor is a person are one row for the person. */
export interface ExecutorLine {
  key: string;
  /** Which square the design system draws it with (`theme.EXECUTORS`). */
  face: string;
  who: string;
  /** What that kind of worker is for — the vocabulary's own sentence. */
  kind: string;
  /** The machine it is on, or nothing for the row that is you. */
  machine: string;
  /** What it is on right now. */
  doing: string;
  says: string;
  /** What `says` says, as a word the code reads: it orders the rows. */
  status: 'unavailable' | 'paused' | 'busy' | 'idle' | 'waiting';
  tone: Tone;
}

/** The order the table runs in: what is in trouble, then what is at work, then
 *  what is free. `unavailable` first because a worker on a machine that has
 *  gone quiet is the one fact on this page that wants a person. */
const EXEC_RANK: Record<string, number> = { unavailable: 0, waiting: 1, busy: 2, idle: 3 };

const EXEC_SAYS = {
  get unavailable() { return tl('wordUnavailable'); }, get paused() { return tl('wordPaused'); },
  get busy() { return tl('wordBusy'); }, get idle() { return tl('wordIdle'); },
};

export function executorLines(view: DivanView): ExecutorLine[] {
  const stopped = spent(view);
  const out: ExecutorLine[] = [];

  for (const a of view.agents) {
    const status = a.unknown ? 'unavailable' : stopped.has(a.host) ? 'paused' : 'busy';
    const branch = (a.branch || '').trim();
    out.push({
      key: `${a.host}:${a.card_id}`,
      face: executorFace(a),
      // A branch agent is named by its branch — that is what it is — the same
      // way a card names the worker on it (`lib/board.ts`).
      who: a.executor === 'branch_agent' && branch ? branch : executorWord(a.executor),
      kind: kindOf(a.executor, branch),
      machine: a.machine,
      doing: [a.title, (a.detail || '').trim()].filter(Boolean).join(' · '),
      says: EXEC_SAYS[status],
      status,
      tone: status === 'unavailable' ? 'amber' : status === 'paused' ? 'red' : 'run',
    });
  }

  // A machine with nothing running on it is a machine that could take the next
  // ticket — which is what the frame's idle Coder row says. A machine that
  // cannot be reached cannot, and says that instead.
  const busy = new Set(view.agents.map((a) => a.host));
  for (const h of view.hosts) {
    if (busy.has(h.key) || h.missing) continue;
    const free = h.reachable && !outOfQuota(h);
    out.push({
      key: `${h.key}:free`,
      face: 'coder',
      who: executorWord('coding_agent'),
      kind: kindOf('coding_agent'),
      machine: h.machine,
      doing: free ? tl('machineNothingAssigned') : h.reachable ? tl('machineNoQuotaLeft') : tl('machineMachineSilent'),
      says: free ? EXEC_SAYS.idle : EXEC_SAYS.unavailable,
      status: free ? 'idle' : 'unavailable',
      tone: free ? 'ink3' : 'amber',
    });
  }

  // …and the one worker that is not on any machine. Its work is every card a
  // person has to move, which is the count the Dashboard calls "needs you".
  const mine = view.cards.filter((c) => c.executor === 'human' && waiting(c));
  out.push({
    key: 'you',
    face: 'you',
    who: executorWord('human'),
    kind: kindOf('human'),
    machine: '',
    doing: mine.length ? youDoing(mine) : tl('machineNothingWaiting'),
    says: mine.length ? tl('nWaiting', { n: mine.length }) : EXEC_SAYS.idle,
    status: mine.length ? 'waiting' : 'idle',
    tone: mine.length ? 'amber' : 'ink3',
  });

  return out.sort((a, b) => rank(a) - rank(b));
}

const rank = (l: ExecutorLine) => EXEC_RANK[l.status] ?? 2;

function youDoing(cards: MergedCard[]): string {
  return cards.slice(0, 2).map((c) => c.title).join(' · ')
    + (cards.length > 2 ? ` · +${cards.length - 2}` : '');
}

/** What a kind of worker is for, in the design's own words (`EXECUTORS`) — and
 *  for a branch agent the design has no square for, its branch, which is the
 *  only thing that says what that one is for. */
export function kindOf(e: DivanExecutor | null, branch = ''): string {
  const known = EXECUTORS[executorFace({ executor: e, branch })];
  if (!known && e === 'branch_agent' && branch) return tl('machineBranchAgent', { branch });
  return (known ?? EXECUTORS.unassigned).kind;
}

// ── 3 · accounts and sign-ins (Web15 W16) ───────────────────────────────────

/** A sign-in is expiring when it has less than this left. Two weeks: long
 *  enough that renewing it is a thing you do when it suits you, short enough
 *  that the row is not amber for a month. */
export const EXPIRING_SOON_S = 14 * 24 * 3600;

export type SignInState = 'connected' | 'expiring' | 'expired' | 'signedOut' | 'missing';

/** What one computer has to say about its sign-ins. Built from a `HostSlot`
 *  by the screen; taken as a plain shape here so the arithmetic can be run
 *  without a store. */
export interface SignInSource {
  hostKey: string;
  machine: string;
  online: boolean;
  accounts: CliAccount[];
  /** account id → the plan windows that account last reported */
  limits: Record<string, LimitWindow[]>;
  /** Which CLIs that computer actually has. A sign-in to a tool the machine
   *  has not installed is not a sign-in you can renew — it is a tool to
   *  install — and the computer says which it has (`host.info`). */
  versions?: Partial<Record<Provider, string | null>> | null;
  /** what is open on that computer, for "used by" and "last used" */
  chats: Pick<Chat, 'account_id' | 'updated_at' | 'status'>[];
}

/** One row of Accounts & sign-ins. */
export interface SignIn {
  key: string;
  hostKey: string;
  accountId: string;
  /** Which tool this sign-in is for — what an installer would be asked to
   *  install, and which catalog it belongs to. */
  provider: Provider;
  /** The two letters in the square: `CL`, `CX`. */
  mark: string;
  title: string;
  /** Who it is signed in as, and on which computer. */
  note: string;
  state: SignInState;
  /** `connected`, `expires in 12 days`, `signed out`. */
  says: string;
  tone: Tone;
  /** What works through it: `4 chats · studio`. */
  usedBy: string;
  /** How much of the plan is gone, 0–1, for the ring in its own column. Null
   *  where nothing has ever been measured — which is not the same as a plan
   *  with everything left, so the ring is drawn hollow rather than empty. */
  used: number | null;
  /** A window refused a send and has not reset. */
  spent: boolean;
  /** The only readings are from before the plan refilled. */
  lapsed: boolean;
  /** When it last did. */
  lastUsed: string;
  /** `Renew`, `Sign in`, `Manage` — and pressing it opens the sign-in itself,
   *  which is the only thing that fixes any of the three. */
  action: string;
  /** This row is why the drawer's own count is amber. */
  wants: boolean;
}

const PROVIDER_MARK: Record<string, string> = { claude: 'CL', codex: 'CX', gemini: 'GE' };

/** When a sign-in stops working, where the computer says. Null on a sign-in
 *  that has no end — an API key, and a tool that does not report one. */
export function expiresAt(a: CliAccount): number | null {
  const n = Number(a.expires_at);
  return Number.isFinite(n) && n > 0 ? n : null;
}

export function signInState(a: CliAccount, now: number, installed?: boolean): SignInState {
  // The computer's own answer first: a tool that is not on the machine is
  // `missing` whatever the account's own words say, because what that row
  // needs is an installer and not a login.
  if (installed === false) return 'missing';
  if (!a.logged_in) return /not installed/i.test(a.detail) ? 'missing' : 'signedOut';
  const at = expiresAt(a);
  if (at == null) return 'connected';
  if (at <= now) return 'expired';
  return at - now <= EXPIRING_SOON_S ? 'expiring' : 'connected';
}

/** What the row says out loud: the state in whole words and, while it is still
 *  working, how long that is true for. */
export function signInWords(a: CliAccount, now: number, ago: Ago, installed?: boolean): string {
  const state = signInState(a, now, installed);
  if (state === 'missing') return tl('machineTheCliIsNot');
  if (state === 'signedOut') return tl('machineSignedOut');
  if (state === 'expired') return tl('machineExpiredSignInAgain');
  if (state === 'expiring') return tl('machineExpiresIn', { ago: ago(Math.max(0, (expiresAt(a) as number) - now)) });
  return 'connected';
}

const SIGN_IN_TONE: Record<SignInState, Tone> = {
  connected: 'run', expiring: 'amber', expired: 'red', signedOut: 'amber', missing: 'ink3',
};

const SIGN_IN_ACTION: Record<SignInState, string> = {
  get connected() { return tl('machineManage'); }, get expiring() { return tl('machineRenew'); }, get expired() { return tl('machineRenew'); }, get signedOut() { return tl('signIn'); },
  // A tool that is not on the computer is installed, not managed. It is the
  // one row on that page whose button does the job itself.
  get missing() { return tl('install'); },
};

/** Every sign-in on every paired computer, worst first: the ones that have
 *  stopped working, then the ones that are about to, then the rest. A sign-in
 *  that is about to stop is the one thing this page exists to say before it is
 *  too late to say it — so it is above the working ones and carries an amber
 *  count into the drawer, which is how you see it without opening the page. */
export function signIns(sources: SignInSource[], now: number, ago: Ago, stamp: Stamp): SignIn[] {
  const rows: SignIn[] = [];
  for (const s of sources) {
    for (const a of s.accounts) {
      const has = s.versions ? !!s.versions[a.provider] : undefined;
      const state = signInState(a, now, has);
      const used = s.chats.filter((c) => (c.account_id ?? '') === (a.is_default ? '' : a.id));
      // The default sign-in reports its windows under `default-<tool>`, which
      // is what "no account id" is called on the wire.
      const use = planUse(s.limits[a.is_default ? `default-${a.provider}` : a.id], now);
      const last = used.reduce((n, c) => Math.max(n, c.updated_at || 0), 0)
        || windowAt(s.limits[a.id]);
      rows.push({
        key: `${s.hostKey}:${a.id}`,
        hostKey: s.hostKey,
        accountId: a.id,
        provider: a.provider as Provider,
        mark: PROVIDER_MARK[a.provider] ?? a.provider.slice(0, 2).toUpperCase(),
        title: a.label,
        note: [a.detail.trim(), s.machine].filter(Boolean).join(' · '),
        state,
        says: signInWords(a, now, ago, has),
        tone: SIGN_IN_TONE[state],
        usedBy: usedWords(used.length, a.is_default, s.machine),
        used: use.top ? use.top.share : null,
        spent: use.spent,
        lapsed: use.lapsed,
        lastUsed: last ? stamp(last) : '',
        action: SIGN_IN_ACTION[state],
        // Everything that is not working wants something doing: a renewal, a
        // sign-in, or — now that the page can do it — an installer. A tool
        // that is not on the computer used to be the one broken row nobody
        // counted, because nothing here could have fixed it.
        wants: state !== 'connected',
      });
    }
  }
  const order: Record<SignInState, number> = {
    expired: 0, expiring: 1, signedOut: 2, missing: 3, connected: 4,
  };
  return rows.sort((a, b) => order[a.state] - order[b.state] || a.title.localeCompare(b.title));
}

function usedWords(chats: number, isDefault: boolean, machine: string): string {
  if (chats) return `${chats === 1 ? tl('oneChat') : tl('nChats', { n: chats })} · ${machine}`;
  return isDefault ? tl('machineNewChats', { machine }) : tl('machineNothingYet', { machine });
}

/** The newest moment any of an account's plan windows was measured at. The
 *  tool only measures during a turn, so it is the last time that sign-in did
 *  any work — which is exactly the frame's `last used`. */
function windowAt(windows: LimitWindow[] | undefined): number {
  return (windows ?? []).reduce((n, w) => Math.max(n, w.at ?? 0), 0);
}

/** How many sign-ins want a person, for the amber number the drawer puts on the
 *  row (Web15 W16 draws `1`). Nothing rather than a zero. */
export function signInsWanting(rows: SignIn[]): number {
  return rows.filter((r) => r.wants).length;
}

// ── 4 · quota thresholds (Web15 W11) ────────────────────────────────────────

/** Where a thin plan starts to change what happens. Shares of a window rather
 *  than percentages, because that is what the daemon reports and a conversion
 *  in two places is a conversion that drifts.
 *
 *  Two of the frame's three are the panel's to keep: it is the panel that warns
 *  on the system line, and it is the panel that starts work when a card is
 *  dropped into In Progress. The third — pausing an agent that is already
 *  running — belongs to the machine it runs on, which does it at zero on its
 *  own (`DivanQuota.spent`), so it is stated on the page and not offered as a
 *  setting the panel cannot keep. */
export interface Thresholds {
  /** Below this, the fleet's quota is said in amber wherever it is said. */
  warn: number;
  /** Below this, the panel will not start new work on that machine. */
  stop: number;
}

export const DEFAULT_THRESHOLDS: Thresholds = { warn: 0.2, stop: 0.05 };

/** The one the machines keep themselves. */
export const PAUSE_AT = 0;

/** A threshold is a whole percent between nothing and everything, and stopping
 *  new work can never be set above warning about it — a panel that refused to
 *  start a ticket without having said anything first would be a panel that
 *  broke silently. Whichever of the two was moved is the one that wins. */
export function clampThresholds(next: Partial<Thresholds>, was: Thresholds): Thresholds {
  const round = (v: number) => Math.min(1, Math.max(0, Math.round(v * 100) / 100));
  const warn = next.warn == null ? was.warn : round(next.warn);
  const stop = next.stop == null ? was.stop : round(next.stop);
  if (next.stop != null && stop > warn) return { warn: stop, stop };
  if (next.warn != null && warn < stop) return { warn, stop: warn };
  return { warn, stop };
}

const KEY = 'rac.quota';

function loadThresholds(): Thresholds {
  try {
    const raw = localStorage.getItem(KEY);
    const d = raw ? JSON.parse(raw) : null;
    if (!d || typeof d !== 'object') return DEFAULT_THRESHOLDS;
    return clampThresholds({
      warn: Number.isFinite(d.warn) ? d.warn : DEFAULT_THRESHOLDS.warn,
      stop: Number.isFinite(d.stop) ? d.stop : DEFAULT_THRESHOLDS.stop,
    }, DEFAULT_THRESHOLDS);
  } catch { return DEFAULT_THRESHOLDS; }
}

interface ThresholdState {
  thresholds: Thresholds;
  setThreshold: (patch: Partial<Thresholds>) => void;
}

/** Where the two live. They are this browser's, not a computer's: the machines
 *  do not know them and nothing is sent anywhere when they change — what they
 *  govern is what this panel says and what it starts. */
export const useThresholds = create<ThresholdState>((set, get) => ({
  thresholds: loadThresholds(),
  setThreshold: (patch) => {
    const thresholds = clampThresholds(patch, get().thresholds);
    set({ thresholds });
    try { localStorage.setItem(KEY, JSON.stringify(thresholds)); } catch { /* private mode */ }
  },
}));

export type QuotaState = 'unknown' | 'ok' | 'warn' | 'stop' | 'spent';

/** Where the fleet stands against the two thresholds, as a word, a tone and a
 *  sentence. This is the one reading of quota the Machine place has: the
 *  drawer's dot, the machines page's own line and the refusal to start work are
 *  three drawings of it, not three opinions. */
export interface QuotaVerdict {
  state: QuotaState;
  says: string;
  tone: Tone;
  /** What it means, in one line under it. */
  body: string;
}

export function quotaVerdict(q: MergedQuota, t: Thresholds): QuotaVerdict {
  if (q.unknown || (q.left == null && !q.spent)) {
    return {
      state: 'unknown', says: tl('machineNotMeasured'), tone: 'ink3',
      body: tl('machineNoComputerHasMeasured'),
    };
  }
  if (q.spent) {
    return {
      state: 'spent', says: tl('machineNoQuotaLeft'), tone: 'red',
      body: tl('machineAgentsAreStoppedWhere'),
    };
  }
  const left = q.left ?? 0;
  const says = tl('pctLeft', { pct: pct(left) });
  if (left <= t.stop) {
    return { state: 'stop', says, tone: 'red',
      body: tl('machineUnderTheYouSet', { pct: pct(t.stop) }) };
  }
  if (left <= t.warn) {
    return { state: 'warn', says, tone: 'amber',
      body: tl('machineUnderTheYouSet2', { pct: pct(t.warn) }) };
  }
  return { state: 'ok', says, tone: 'run', body: tl('machineEnoughLeftToStart') };
}

/** Would the panel start a ticket on this machine? The one place the `stop`
 *  threshold is enforced — a card dropped into In Progress is what starts a
 *  worker, so it is where the answer is asked for. Unknown is yes: a machine
 *  that has never measured a window is not a machine that is out. */
export function startsWork(h: HostView | null | undefined, t: Thresholds): boolean {
  if (!h) return true;
  if (outOfQuota(h)) return false;
  if (h.stale || !h.quota || h.quota.unknown || h.quota.left == null) return true;
  return h.quota.left > t.stop;
}

/** …and what the board says when it will not. Names the machine and the
 *  setting, because a refusal whose reason is a number you chose is a refusal
 *  you can undo. */
export function refusedWords(h: HostView, t: Thresholds): string {
  return outOfQuota(h)
    ? tl('machineHasNoQuotaLeft', { machine: h.machine })
    : tl('machineIsAtUnderThe', { machine: h.machine, pct: pct(h.quota?.left ?? 0), pct2: pct(t.stop) });
}

/** Null when new work may start on `h` under `t`, else the refusal sentence. */
export function refusalForWork(h: HostView | null | undefined, t: Thresholds = useThresholds.getState().thresholds): string | null {
  return !h || startsWork(h, t) ? null : refusedWords(h, t);
}

// ── 5 · admin (Web15 W17) ───────────────────────────────────────────────────

/** One row of the Admin page: a thing about this installation, what is true of
 *  it, and the one button that does something about it. The frame's own rows
 *  are backups to a cloud, a log kept ninety days and a monthly budget; this
 *  panel has no cloud and no budget, and what it does have is a computer
 *  running a checkout of this repository, a wall with every step on it, the
 *  sign-ins the agents work through and the folders they may open. Those are
 *  the rows. */
export interface AdminLine {
  key: string;
  title: string;
  note: string;
  says: string;
  tone: Tone;
  /** The button, and the page it opens. */
  action: string;
  goes: string;
  /** The part of that page it opens on, where the page has parts. */
  part?: string;
}

export interface AdminSource {
  machine: string;
  online: boolean;
  /** `host.info.update`, as it arrives on connect. */
  behind: number;
  webStale: boolean;
  update: boolean;
  version: string;
  roots: number;
  /** How many sign-ins every paired computer has between them, and null while
   *  no computer has answered `account.list` yet — which is not zero. A daemon
   *  always reports at least its own two, so an empty list is a question nobody
   *  has asked rather than a computer with nothing signed in. */
  signIns: number | null;
  wantingSignIns: number;
  chats: number;
  spend: number;
  folders: number;
}

export function adminLines(s: AdminSource, cost: (n: number) => string): AdminLine[] {
  return [
    {
      key: 'update',
      title: tl('shellUpdate'),
      note: tl('machineTheDaemonOnThis'),
      says: !s.online ? tl('offline')
        : s.update ? (s.behind > 0 ? tl('nBehind', { n: s.behind }) : tl('machinePanelBehindTheDaemon'))
        : s.version || tl('machineUpToDate'),
      tone: s.update ? 'amber' : 'ink3',
      action: tl('machineOpen'),
      goes: 'update',
    },
    {
      key: 'logs',
      title: tl('machineAgentLogs'),
      note: tl('machineEveryStepEveryAgent'),
      says: s.chats === 1 ? tl('oneSession') : tl('nSessions', { n: s.chats }),
      tone: 'ink3',
      action: tl('machineOpen'),
      goes: 'terminal',
    },
    {
      key: 'keys',
      title: tl('machineSignInsAndKeys'),
      note: tl('shellWhatTheAgentsWork'),
      says: s.signIns == null ? tl('machineNotReadYet')
        : s.wantingSignIns ? tl('machineWantYou', { wantingSignIns: s.wantingSignIns })
        : tl('nConnected', { n: s.signIns }),
      tone: s.wantingSignIns ? 'amber' : 'ink3',
      action: tl('machineManage'),
      goes: 'accounts',
    },
    {
      key: 'folders',
      title: tl('shellFolders'),
      note: tl('machineTheRepositoriesOnThis'),
      says: s.folders === 1 ? tl('oneFolder') : tl('nFolders', { n: s.folders }),
      tone: 'ink3',
      action: tl('machineOpen'),
      goes: 'projects',
    },
    {
      key: 'roots',
      title: tl('machineWhatAnAgentMay'),
      note: tl('machineTheFoldersOutsideWhich'),
      says: s.roots ? (s.roots === 1 ? tl('oneRoot') : tl('nRoots', { n: s.roots })) : tl('machineNotReported'),
      tone: s.roots ? 'ink3' : 'amber',
      action: tl('machineChange'),
      goes: 'preferences',
      part: 'computers',
    },
    {
      key: 'spend',
      title: tl('machineWhatThisHasCost'),
      note: tl('machineEverySessionThisComputer'),
      says: cost(s.spend),
      tone: 'ink3',
      action: tl('machineOpen'),
      goes: 'terminal',
    },
  ];
}

// ── 6 · what is left of a plan (the ring on the chat head) ──────────────────

/** A plan's windows, in the order the plan names them rather than by how full
 *  they are. A reader looking for the weekly figure looks in the same place
 *  every time; sorting by fullness moves it. */
const WINDOW_ORDER = ['five_hour', 'seven_day', 'seven_day_opus', 'seven_day_sonnet', 'overage'];

/** …and what each is called. The phone's words (`app/src/i18n.ts`), because a
 *  window that reads `5-hour` on the phone and `Session` here is two things to
 *  anybody holding both. */
export const WINDOW_NAME: Record<string, string> = {
  five_hour: '5-hour', get seven_day() { return tl('machineWeekly'); }, get seven_day_opus() { return tl('limWeekOpus'); },
  get seven_day_sonnet() { return tl('limWeekSonnet'); }, get overage() { return tl('limOverage'); },
  get seven_day_overage_included() { return tl('machineWeeklyWithExtraUsage'); },
};

/** Amber from 60 %, red from 90 %, and the plain colour under that — the same
 *  three the phone's ring uses. */
export type LimitTone = 'plain' | 'warn' | 'danger';

export function limitTone(share: number): LimitTone {
  if (share >= 0.9) return 'danger';
  if (share >= 0.6) return 'warn';
  return 'plain';
}

/** One window, ready to draw. */
export interface PlanWindow {
  key: string;
  label: string;
  /** 0–1, clamped: a reading over its own limit is still a full ring. */
  share: number;
  tone: LimitTone;
  /** When it refills, in words. Empty where the tool did not say. */
  resets: string;
  /** How old this reading is, in words. */
  measured: string;
  /** A newer report has stopped mentioning this window, so it is a leftover
   *  rather than a current reading. */
  stale: boolean;
}

/** Everything the ring and the card under it need from one account's report. */
export interface PlanUse {
  windows: PlanWindow[];
  /** The fullest window — what the ring draws, and the only number on the
   *  head. Null where nothing has been measured. */
  top: PlanWindow | null;
  /** The newest reading's age, in words, for the head of the card. */
  measured: string;
  /** Nobody has measured anything yet. Different from "nothing is used": the
   *  tool only reports during a turn, so a fresh sign-in has no reading at
   *  all, and a ring drawn at zero would be a claim nobody made. */
  unknown: boolean;
  /** A window refused a send and has not reset. The plan is spent. */
  spent: boolean;
  /** There were readings, and every one of them is from before its window
   *  refilled. Not the same as never measured: this sign-in has been used, and
   *  what it has left now is simply not known until it is used again. */
  lapsed: boolean;
}

export function planUse(windows: LimitWindow[] | undefined, now: number): PlanUse {
  const measured = (windows ?? []).filter((w) => typeof w.utilization === 'number');
  // A window whose reset time has passed has refilled, and the number written
  // down for it describes a window that no longer exists. The tool only
  // reports during a turn, so a sign-in nobody has used for a week still held
  // the last figure anybody saw — `35% used` on a plan that reset ten days ago,
  // and `100%` on one that came back yesterday. Those are dropped rather than
  // drawn: the truthful thing to say about them is that nobody knows.
  const all = measured.filter((w) => w.resets_at == null || w.resets_at > now);
  // Every window of one report is measured at the same instant, so a window
  // behind the newest reading is one the tool has stopped reporting.
  const newest = all.reduce((n, w) => Math.max(n, w.at ?? 0), 0);
  const drawn: PlanWindow[] = all
    .slice()
    .sort((a, b) => (WINDOW_ORDER.indexOf(a.window) + 1 || 99)
      - (WINDOW_ORDER.indexOf(b.window) + 1 || 99))
    .map((w) => {
      const share = Math.max(0, Math.min(1, w.utilization ?? 0));
      return {
        key: w.window,
        label: WINDOW_NAME[w.window] ?? w.window,
        share,
        tone: limitTone(share),
        resets: resetsWords(w.resets_at, now),
        measured: measuredWords(w.at, now),
        stale: newest - (w.at ?? 0) > 60,
      };
    });
  const top = drawn.reduce<PlanWindow | null>(
    (best, w) => (best && best.share >= w.share ? best : w), null);
  return {
    windows: drawn,
    top,
    measured: measuredWords(newest || undefined, now),
    unknown: drawn.length === 0,
    spent: (windows ?? []).some((w) => w.status === 'rejected'
      && (w.resets_at == null || w.resets_at > now)),
    lapsed: drawn.length === 0 && measured.length > 0,
  };
}

/** When a window refills. */
export function resetsWords(at: number | null | undefined, now: number): string {
  if (!at) return '';
  const left = at - now;
  if (left <= 0) return tl('machineResettingNow');
  const h = Math.floor(left / 3600);
  if (h < 24) return tl('machineResetsInHM', { h, floor: Math.floor((left % 3600) / 60) });
  const d = new Date(at * 1000);
  return tl('machineResets', { v1: d.toLocaleDateString(uiLocale(), { weekday: 'short' }) })
    + `${d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit', hour12: false })}`;
}

/** How old a reading is. Said out loud because these numbers only move while a
 *  turn runs: after an idle hour the ring is a memory, not a measurement. */
export function measuredWords(at: number | null | undefined, now: number): string {
  if (!at) return '';
  const m = Math.floor((now - at) / 60);
  if (m < 2) return tl('machineMeasuredJustNow');
  if (m < 60) return tl('machineMeasuredMinAgo', { m });
  return tl('machineMeasuredHAgo', { floor: Math.floor(m / 60) });
}

// ── 7 · how full the conversation is ────────────────────────────────────────

/** How much of the model's window this chat has filled.
 *
 *  A different question from the plan's windows above, and it is on the same
 *  card because it is asked at the same moment: "can I keep going". The plan
 *  says whether the *account* can; this says whether the *conversation* can
 *  before it is compacted. */
export interface ContextUse {
  tokens: number;
  /** What the model can hold. Null until a turn has finished on a computer new
   *  enough to report it — the size of the window is the tool's to say, and a
   *  number assumed here would be right for one model and wrong for the next. */
  window: number | null;
  /** 0–1, or null where the window is not known. */
  share: number | null;
  tone: LimitTone;
  /** `181K of 1M`, or `181K` alone. */
  says: string;
}

/** Thousands and millions the way the model list says them: `200K`, `1M`. */
export function tokenWords(n: number): string {
  if (n >= 1_000_000) {
    const m = n / 1_000_000;
    return `${Number.isInteger(m) ? m : m.toFixed(1)}M`;
  }
  return n >= 1000 ? `${Math.round(n / 1000)}K` : String(n);
}

/** Read off the turns: the newest one that says how full it left the window.
 *  `live` is the request in flight, which is newer than any finished turn and
 *  wins while there is one. Null where nothing has been measured. */
export function contextUse(
  turns: { usage?: any }[], live: number | null | undefined,
): ContextUse | null {
  let tokens = 0;
  let window: number | null = null;
  for (let i = turns.length - 1; i >= 0; i--) {
    const u = turns[i]?.usage;
    if (!u) continue;
    if (!tokens && Number(u.context_tokens) > 0) tokens = Number(u.context_tokens);
    if (!window && Number(u.context_window) > 0) window = Number(u.context_window);
    if (tokens && window) break;
  }
  if (live && live > 0) tokens = live;
  if (!tokens) return null;
  const share = window ? Math.max(0, Math.min(1, tokens / window)) : null;
  return {
    tokens,
    window,
    share,
    tone: share == null ? 'plain' : limitTone(share),
    says: window ? `${tokenWords(tokens)} of ${tokenWords(window)}` : tokenWords(tokens),
  };
}
