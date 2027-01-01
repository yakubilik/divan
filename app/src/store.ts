import { create } from 'zustand';
import * as SecureStore from 'expo-secure-store';
import * as LocalAuthentication from 'expo-local-authentication';
import { Directory, File, Paths } from 'expo-file-system';
import { useCallback, useSyncExternalStore } from 'react';
import { callOnce, client, httpBase, type ConnStatus } from './ws';
import { addressOf, onSuspendLinks, reach, ready as reachable, sameComputer, suspendLinks, unreach, callHost } from './reach';
import { IMPORT_TIMEOUT_MS } from './signin-cleanup';
import { activeLang, errText, langVersionNow, onLang, setComputerLang, setLangPref, t as tt, type Key, type LangPref } from './i18n';
import { dismissChatNotifications } from './push';
import type { AccountSharing, Agent, AgentLooks, BoardItem, BoardItemDetail, BoardSame, BoardSnapshot, Catalog, Chat, CliAccount, DivanCard, DivanCardDetail, DivanColumn, DivanExecutor, DivanSnapshot, LimitWindow, LimitsEvent, PoolAccount, PoolSettings, UpdateStatus, Provider, Defaults, Group, HostConfig, HostInfo, LoginDone, LoginPrompt, Project, RacEvent, QueueNotice, Resident, RunPage, TicketReport, ToolStatus, UstabasiSnapshot } from './protocol';
import { oldHost } from './tickets';
import { answered, DIVAN_TIMEOUT_MS, Polls, silent, type HostDivan } from './divan';
import { doorOf, NO_BOARD, tookBoard, withItem, type Doors, type HostBoard, type OpenBoardItem } from './board';
import { missed, opening, took, type Open, type Say } from './card';
import { filed, NO_DRAFT, type ComposeDraft, type Filing } from './compose';
import { delivered, Outbox, type OutMsg } from './outbox';
import { OUTBOX_STORAGE } from './outbox-storage';
import { clearExternalFiles } from './open-file';
import { clearRenderCaches } from './render-cache';
import { launchHostId } from './launch';
import { widgetOf } from './widgets';
import { forgetPacks, keepPacksIn, setPackHost, setPacks, type Pack } from './lang';
import { rememberDevice } from './ws';
import { brandVersion, keepBrandIn, setBrand, type BrandAnswer } from './brand';
import { BACK_PAGE, CATCH_UP_PAGES, FIRST_PAGE, History, KEEP, MEMORY_CHATS, WINDOW, LEGACY_TAIL, prepend, snapshot, type HistoryStorage } from './history';

const HOSTS_KEY = 'rac.hosts';
const ACTIVE_KEY = 'rac.activeHost';
const DEFAULTS_KEY = 'rac.defaults';
const PREFS_KEY = 'rac.prefs';
const DOORS_KEY = 'rac.boardDoors';

export { OUTBOX_STORAGE };
/** The language packs, kept beside the outbox (lang.ts). */
const langFile = () => new File(Paths.document, 'lang-packs.json');
void keepPacksIn({
  read: async () => {
    try { const f = langFile(); return f.exists ? await f.text() : null; } catch { return null; }
  },
  write: (text) => {
    try { const f = langFile(); if (!f.exists) f.create(); f.write(text); } catch { /* this launch only */ }
  },
});

/** The brand pack, kept the same way (brand.ts): the next launch is drawn in it. */
const brandFile = () => new File(Paths.document, 'brand-pack.json');
void keepBrandIn({
  read: async () => {
    try { const f = brandFile(); return f.exists ? await f.text() : null; } catch { return null; }
  },
  write: (text) => {
    try { const f = brandFile(); if (!f.exists) f.create(); f.write(text); } catch { /* this launch only */ }
  },
});

/** Where transcripts are kept (history.ts): one file per chat, in the cache
 *  directory — a transcript here is a copy, the computer has the original, and
 *  iOS may empty this when the phone runs short of room. A phone without the
 *  directory (a test harness) keeps nothing, and every chat opens from the
 *  computer as it always did. */
const historyDir = () => new Directory(Paths.cache, 'chats');
const historyFile = (key: string) => new File(historyDir(), `${key}.json`);
export const HISTORY_STORAGE: HistoryStorage = {
  read: async (key) => {
    try { const f = historyFile(key); return f.exists ? await f.text() : null; } catch { return null; }
  },
  write: async (key, text) => {
    const d = historyDir();
    if (!d.exists) d.create({ intermediates: true, idempotent: true });
    const f = historyFile(key);
    if (!f.exists) f.create();
    f.write(text);
  },
  remove: async (key, strict) => {
    try { const f = historyFile(key); if (f.exists) f.delete(); } catch (e) { if (strict) throw e; }
  },
  list: async (strict) => {
    try {
      const d = historyDir();
      if (!d.exists) return [];
      return d.list().filter((x): x is File => x instanceof File && x.name.endsWith('.json'))
        .map((f) => ({ key: f.name.slice(0, -5), at: f.modificationTime ?? 0 }));
    } catch (e) { if (strict) throw e; return []; }
  },
};
/** The transcripts on this phone's disk. Module-level, like the requests in
 *  flight below: nothing a screen draws, and `forgetChat` needs it too. */
export const history = new History({ storage: HISTORY_STORAGE });
/** Write what is waiting, now: the app is leaving the foreground. */
export function saveHistoryNow(): Promise<void> {
  suspendLinks();
  return history.flush();
}

/** How a chat row draws the agent it runs as. */
/** `image` (a data URI) is the agent's own picture, drawn in place of its glyph. */
export type AgentMark = { glyph: string; color: string; label: string; image?: string };
/** How a chat row draws the product it is filed under: its picture, as a data URI. */
export type ProjectMark = { image: string; label: string };

export interface LiveText { segment: number; text: string; final?: boolean }
export interface TurnProgress { output_tokens: number; open_tools: number }
/** How long until a linked computer's local port is asked for again. */
const REDIAL_MS = 5000;
/** How often the account of a sign-in is read while its own events cannot
 *  reach this phone (`watchLogin`). */
export const LOGIN_WATCH_MS = 4000;
/** Longer than the computer gives an installer (`tools.py INSTALL_TIMEOUT`):
 *  its answer comes only once the installation is over. */
export const INSTALL_WAIT_MS = 16 * 60_000;
export interface StoredHost extends HostConfig {
  id: string; historyDenied?: boolean;
  /** The local-network address the LAN shortcut was turned on for. The
   *  consent covers that address only: another one is asked about again. */
  lanAt?: string | null;
}
type RemovedHost = { id: string; removed: true };
/** How the chat list is laid out. `grouped` keeps the project/group sections;
 *  `flat` is one list, newest first. A preference, not a computed thing — the
 *  same list can be read either way and only the person reading it knows which. */
export type ChatView = 'grouped' | 'flat';
export interface Prefs {
  faceIdLaunch: boolean; faceIdBypass: boolean; chatView: ChatView;
  // Set the first time the person moves the launch switch themselves. Until
  // then the lock is the default's to decide, not a stored `false` from a build
  // whose default was off (see `init`).
  faceIdLaunchChosen?: boolean;
  /** Whose chats the list shows, per computer id: a person's name, or `''`
   *  for everyone. Absent means this phone's own person. */
  chatPerson?: Record<string, string>;
  /** The order the chat list's sections were arranged into, per computer id. */
  chatSections?: Record<string, string[]>;
  /** The computer a cold start connects to and opens its empty chat on
   *  (`src/launch.ts`). Absent: the first one paired. */
  launchHost?: string;
  /** The language the app is shown in (Settings › Language): `system`
   *  follows the phone. Absent is `system`. */
  lang?: LangPref;
}
export interface DeviceInfo { id: string; name: string; push_approval: boolean; push_done: boolean; has_push_token: boolean }
/** `path` is the file the message names — what a link opens, and what the text
 *  is matched against. `view` is the copy the computer kept for the bubble to
 *  draw, which outlives the original being deleted (see attachments.py). */
export interface Attachment { path: string; view?: string; name: string; size?: number; kind?: 'image' | 'video' | 'audio' | 'file'; url?: string; transcript?: string; duration?: number; localUri?: string;
  /** The computer has the recording and will fill in its words after receipt. */
  transcribing?: boolean; use_transcript?: boolean;
  /** How loud the sound is across its length, 0-100, measured by the daemon (absent on older messages). */
  peaks?: number[] }

/** What a computer answers a move with. The move itself always happened; this
 *  is about the worker it may also have asked for — empty where nothing was
 *  asked for or where it started, and the queue's own refusal otherwise. */
export interface Moved { error: string }

interface State {
  ready: boolean;
  hosts: StoredHost[];
  activeHostId: string | null;
  host: StoredHost | null;                // derived: the active host
  conn: ConnStatus;
  // Counts the sockets that have come up. A reconnect inside ws.ts's quiet
  // window never lets `conn` leave 'online', so a screen keyed on `conn` alone
  // would not notice it had a new socket — and would not ask for what it
  // missed while there was none. The open chat is keyed on this too.
  linkGen: number;
  // A computer switch is in flight: the outgoing computer's chats are still on
  // screen (inert) so the swap reads as a crossfade instead of a blank list.
  switching: boolean;
  hostInfo: HostInfo | null;
  catalog: Catalog | null;
  device: DeviceInfo | null;
  projects: Project[];
  accounts: CliAccount[];
  /** Present only for the admin of a shared Mac: the sign-ins can be shared
   *  with these people (`account.share`). */
  accountSharing: AccountSharing | null;
  tools: ToolStatus[];
  npmAvailable: boolean;
  /** Homebrew on the computer: what installs Gemini (agy). Unknown from an older daemon. */
  brewAvailable: boolean;
  loginPrompt: LoginPrompt | null;
  loginDone: LoginDone | null;
  // a sign-in is running somewhere: the CLI drives one browser session at a
  // time, so a second one started in parallel puts its code in the wrong pty
  // a list that has not answered yet must not be drawn as an empty list
  agents: Agent[];
  agentsLoaded: boolean;
  loadAgents: (accountId?: string | null, cwd?: string | null, provider?: Provider) => Promise<void>;
  /** The same list, handed back rather than stored: the new-chat sheet asks for
   *  the account and folder it is about without moving the Agents tab's list. */
  listAgents: (accountId?: string | null, cwd?: string | null, provider?: Provider) => Promise<Agent[]>;
  // account id -> the windows that account's plan reports
  limits: Record<string, LimitWindow[]>;
  // Several sign-ins of one tool, driven as one. Null until the computer has
  // been asked — an off pool and an unasked one are not the same thing.
  pool: PoolSettings | null;
  poolAccounts: PoolAccount[];
  loadPool: () => Promise<void>;
  setPool: (patch: Partial<PoolSettings>) => Promise<void>;
  /** The ticket queue on the computer, as it last answered. Null until it has
   *  answered at all — an empty wall and an unasked computer are not the same
   *  thing, and the screen says something different about each. */
  ustabasi: UstabasiSnapshot | null;
  /** The last poll failed, in words. Kept next to the snapshot rather than
   *  replacing it: a queue eight seconds stale beats an error where a wall was. */
  ustabasiError: string | null;
  /** …and the failure was "I have never heard of that request", which is a
   *  computer running a daemon older than this screen, not a broken one. */
  ustabasiOld: boolean;
  loadUstabasi: () => Promise<void>;
  /** The computer's resident agents (`resident.list`), each with what it is
   *  doing, kept current by `agent.presence`; and the looks they are drawn in
   *  (`agent.looks`), null on a daemon from before it. */
  residents: Resident[];
  looks: AgentLooks | null;
  loadResidents: () => Promise<void>;
  /** An agent's home chat, opened on the computer the first time it is asked for. */
  residentHome: (agentId: string) => Promise<string>;
  /** One of the requests the panel's agent sheet makes (`routine.list`,
   *  `routine.run`, `resident.set`, …), as it makes it. What it changes comes
   *  back as `routines.changed`, and the roster is read again from that. */
  agentCall: <R = any>(type: string, data: Record<string, unknown>) => Promise<R>;
  /** One Divan snapshot per **paired** computer, keyed by host id — not by the
   *  active one, and deliberately not part of `perHost()`. Divan's whole subject
   *  is every machine at once: the project is the context and the machine is a
   *  detail of a running task, so switching which computer the phone holds a
   *  socket to must not change what a board or a dashboard shows. It is merged
   *  into one view by `src/divan.ts`, which is also where staleness is read.
   *
   *  An entry is dropped when a machine is unpaired and at no other time: a
   *  computer that has gone quiet keeps the last answer it gave, marked with how
   *  old it is, because dropping it would quietly remove five running agents
   *  from a screen. */
  divan: Record<string, HostDivan>;
  /** Ask every paired computer, or one of them, for its Divan snapshot. Gentle
   *  on purpose — on connect, on foreground, and on a slow timer. */
  loadDivan: (hostId?: string) => Promise<void>;
  /** Where each paired computer said its company board is (`src/board.ts`
   *  `Doors`). Kept on the phone, so the way in is drawn before any of them has
   *  answered, and beside the pairings rather than in them: this is written
   *  whenever a computer speaks, and that list only when somebody pairs. */
  boardDoors: Doors;
  /** The company board as each computer that has one last answered it. */
  boards: Record<string, HostBoard>;
  /** Ask one computer for its board, or for what changed on it. */
  loadBoard: (host: string) => Promise<void>;
  /** The computer and the product the board was last left on, for this run of
   *  the app: the board opens where somebody was, not where it starts. */
  boardAt: { host: string | null; project: string | null };
  setBoardAt: (at: { host: string | null; project: string | null }) => void;
  /** The item that is open on it, and the ask for everything about it. Here
   *  rather than on the screen so a reopened item is drawn at once. */
  boardItem: OpenBoardItem | null;
  loadBoardItem: (host: string, id: string) => Promise<void>;
  /** A write to the board on a computer, by the request's own name. The item it
   *  answers is on the board at once; the rest is read again behind it. Throws
   *  the daemon's refusal. */
  writeBoard: <R = { item?: BoardItem }>(host: string, type: string, data: Record<string, unknown>, timeoutMs?: number) => Promise<R>;
  /** Answer a blocked ticket. The queue's own CLI does the work on the
   *  computer; this is the only write the wall can make. */
  noteTicket: (id: number, text: string) => Promise<string>;
  /** The same answer, to a ticket on whichever computer holds it.
   *
   *  `noteTicket` above goes to the computer this phone has a socket to, which
   *  is the only one the ticket wall can be about. A Divan screen is every
   *  machine at once: the question on it was asked by a worker on the mini, and
   *  answering it has to reach the mini — so the machine is named rather than
   *  assumed, the same way a sign-in is read off a second computer. */
  answerCard: (what: { ticket: number; host: string }, text: string) => Promise<void>;
  /** Hand a card to another executor, or to nobody, on the computer it is on
   *  (`divan.card.executor`). */
  handCard: (what: { card: string; host: string }, executor: DivanExecutor | null) => Promise<void>;
  /** Close a product's Still open item, or add a line to its thread, on the
   *  computer it is written on (`divan.project.open`, the project page's own
   *  call on the panel). */
  openItem: (what: { host: string; project: string; item: string },
             d: { set?: Record<string, unknown>; comment?: string }) => Promise<void>;
  /** Say who the company board tells a product is there, on the computer that
   *  keeps it: everybody, or admins only (`divan.project.update`). */
  setAdminsOnly: (what: { host: string; project: string }, adminsOnly: boolean) => Promise<void>;
  /** Move a card to a column, on whichever computer it is on, and to a place in
   *  that column where one was picked — position is priority on this board.
   *
   *  The one board write this app makes: a card that is a person's own, done, and
   *  a card dragged into In Progress, which is what starts a worker on it.
   *
   *  It answers with what the computer said rather than nothing, because the
   *  interesting case is the half-done one: the move always happens and the
   *  filing may not, and a queue that is not installed leaves the card where the
   *  finger put it with a reason attached (`server.py h_divan_card_move`). A
   *  screen that threw that away would show a card in In Progress with nothing
   *  running on it and no explanation. */
  moveCard: (what: { card: string; host: string; column: DivanColumn; position?: number | null })
    => Promise<Moved>;
  /** Write a card down on one computer's board (Mobile8 S9).
   *
   *  The other board write, and the quiet one: a card filed into Ice Box or
   *  Queued starts nothing. Which machine it goes to and what it carries are
   *  `src/compose.ts`'s; what is here is the pair of requests it takes — the
   *  card, and then that machine's board again, so the board the phone lands on
   *  already has it. Answers with the card as it was written. */
  createCard: (what: { host: string; card: Filing }) => Promise<DivanCard>;
  /** A page of what the agent on a ticket has printed. Nothing of it is kept
   *  here: the log is a river and only the page being read is worth holding,
   *  which is the screen's business and not the store's. */
  readRun: (id: number, cursor: string | null) => Promise<RunPage>;
  /** What a ticket came back with: summary, verdict and the documents it wrote. */
  ticketReport: (id: number) => Promise<TicketReport>;
  /** What the queue sent since `after` (the newest id already held). */
  queueNotices: (after: number) => Promise<{ available: boolean; items: QueueNotice[]; last: number }>;
  /** The card that is open, and everything the machine it is on has said about
   *  it: its two faces, its ticket, the run being written on it and whatever has
   *  been said into that run from here (`src/card.ts`).
   *
   *  One card, because one is open at a time — and here rather than on the
   *  screen because a run arrives a page at a time while somebody is reading it,
   *  and a screen that held it would lose the whole log on the way to another
   *  page and back. */
  openCard: Open | null;
  /** Ask the machine a card is on for it, and fold the answer into the above.
   *
   *  Named rather than assumed, for the reason `answerCard` is: a Divan screen
   *  is every machine at once, and the card being read may be on the mini while
   *  this phone holds a socket to the studio. */
  loadCard: (what: { card: string; host: string }) => Promise<void>;
  /** Say one sentence into the run on the open card. It lands in the log where
   *  it was said and goes to the queue that is running it, which is on that
   *  card's machine and not necessarily this phone's. */
  sayCard: (to: { ticket: number; host: string }, text: string) => Promise<void>;
  // tool call id -> what the background agent it started is doing right now.
  // Live only: a helper's step-by-step is progress, not conversation, and the
  // answer it produces arrives as that tool's result.
  agentActivity: Record<string, { tools: number; tool?: string | null; text?: string }>;
  chatsLoaded: boolean;
  accountsLoaded: boolean;
  projectsLoaded: boolean;
  loginBusy: boolean;
  // set the moment a code goes to the computer, so no screen offers the code
  // field again while the CLI is finishing
  loginSubmitting: boolean;
  installLog: string;
  defaults: Defaults;                     // derived: the active host's entry
  defaultsByHost: DefaultsByHost;
  prefs: Prefs;
  locked: boolean;
  authAvailable: boolean;
  pushToken: string | null;
  chats: Record<string, Chat>;
  groups: Group[];
  /** Who shares this computer, and which of them this phone is. One name or
   *  none is a computer with nobody to tell apart. */
  people: { names: string[]; me: string | null };
  /** Glyph and colour of the agent each listed chat runs as, by agent id. */
  agentMarks: Record<string, AgentMark>;
  /** The picture of the product each listed chat is filed under, by project id. */
  projectMarks: Record<string, ProjectMark>;
  showArchived: boolean;
  /** The archive comes a page at a time (`chat.archived`): whether the
   *  computer has older archived chats than the ones in hand, and whether a
   *  page is on its way. */
  archiveMore: boolean;
  archiveLoading: boolean;
  events: Record<string, RacEvent[]>;
  live: Record<string, LiveText | null>;
  progress: Record<string, TurnProgress | null>;
  thinking: Record<string, string>;
  busy: Record<string, boolean>;
  loadedChats: Record<string, boolean>;
  /** Chats whose computer has history above what is held here (history.ts). */
  truncated: Record<string, boolean>;
  /** Chats with a page of that history on its way. */
  earlier: Record<string, boolean>;

  init: () => Promise<void>;
  addHost: (cfg: HostConfig) => Promise<void>;
  /** Back in the foreground: the socket is asked whether it is alive. A linked
   *  computer's local port is asked for first, and dialled again if it is no
   *  longer the one the socket knows. */
  foreground: () => void;
  switchHost: (id: string) => Promise<void>;
  removeHost: (id: string, localOnly?: boolean) => Promise<void>;
  /** `at` is the address the person was shown; the one known now otherwise. */
  setLanTrusted: (id: string, trusted: boolean, at?: string | null) => Promise<void>;
  setDefaults: (d: Partial<Defaults>) => Promise<void>;
  /** The folder new chats open in, on the computer — for the web panel too.
   *  Null goes back to its first root. */
  setDefaultCwd: (cwd: string | null) => Promise<void>;
  setPrefs: (p: Partial<Prefs>) => Promise<void>;
  setDevicePrefs: (p: { push_approval?: boolean; push_done?: boolean }) => Promise<void>;
  setPushToken: (t: string | null) => void;
  authenticate: (reason: string) => Promise<boolean>;
  unlock: () => Promise<boolean>;
  lock: () => void;
  refresh: () => Promise<void>;
  /** The next page of the archive, when it is scrolled to the end. */
  loadMoreArchived: () => Promise<void>;
  refreshHost: () => Promise<void>;
  // Where the active computer stands against origin/main.
  updateStatus: UpdateStatus | null;
  /** Set while the computer is deliberately stopping; cleared once it answers
   *  again. `null` is the normal state, including after a cancelled restart. */
  restarting: { state: string; pending?: unknown[]; forced?: boolean } | null;
  checkUpdate: (refresh?: boolean) => Promise<void>;
  applyUpdate: () => Promise<{ ok: boolean; error?: string }>;
  setShowArchived: (v: boolean) => void;
  /** What is typed into the Dashboard's Composer, and the mode and chips under
   *  it. Here rather than in the screen so that leaving the Dashboard for a
   *  moment does not lose a half-written sentence. */
  compose: ComposeDraft;
  setCompose: (patch: Partial<ComposeDraft>) => void;
  /** …and the Composer at the foot of each product's page, by product: its own
   *  draft, so a sentence about one product is not waiting on the Dashboard. */
  drafts: Record<string, ComposeDraft>;
  setDraft: (project: string, patch: Partial<ComposeDraft>) => void;
  settleLive: (chatId: string) => void;
  loadProjects: () => Promise<void>;
  openChat: (id: string) => Promise<void>;
  /** Draw a chat from this phone's own copy, asking nobody: what a chat screen
   *  shows before the computer answers, and all it shows while there is none. */
  peekChat: (id: string) => Promise<void>;
  /** A chat screen is open on this chat until the answer is called. */
  holdChat: (id: string) => () => void;
  /** Its screen is the one in front: that chat is kept whole, the rest are
   *  cut (WINDOW and KEEP, history.ts). */
  frontChat: (id: string) => void;
  /** Fetch the page of history above what is held, if there is one. */
  loadEarlier: (id: string) => Promise<void>;
  createChat: (d: Partial<Chat> & { provider: string }) => Promise<Chat>;
  updateChat: (id: string, fields: Partial<Chat>) => Promise<void>;
  deleteChat: (id: string) => Promise<void>;
  /** Hand a message to the outbox (#292): it is on the phone's disk when this
   *  resolves, and delivered — once — whenever the computer can be reached.
   *  Never fails for want of a connection; the bubble says how it is going. */
  send: (id: string, text: string, attachments?: Attachment[]) => Promise<void>;
  /** Messages not yet the computer's, every chat and every computer. */
  outbox: OutMsg[];
  outboxRecovered: boolean;
  outboxError: string | null;
  dismissOutboxWarning: () => Promise<void>;
  pendingSends: (host: string) => Promise<number>;
  /** Try a message that was given up on again. */
  retrySend: (clientId: string) => Promise<void>;
  /** Drop a message that was given up on; it is handed back so its words can
   *  go back into the composer. */
  discardSend: (clientId: string) => Promise<OutMsg | null>;
  interrupt: (id: string) => Promise<void>;
  /** Somebody is looking at the chat: its light goes out on every screen. */
  markSeen: (id: string) => Promise<void>;
  respond: (id: string, requestId: string, decision: 'allow' | 'allow_session' | 'deny', response?: Record<string, unknown>) => Promise<void>;
  uploadAttachment: (chatId: string, uri: string, name: string, voice?: boolean) => Promise<Attachment>;
  /** The computer's sign-ins. A call while one is in the air shares it; a
   *  picker asking as it opens passes `recent`, and an answer from the last
   *  few seconds (`ACCOUNTS_RECENT_MS`) stands rather than asking again. */
  loadAccounts: (opts?: { recent?: boolean }) => Promise<void>;
  createAccount: (provider: Provider, label: string) => Promise<CliAccount>;
  importSignIn: (accountId: string, credentials: Record<string, unknown>) =>
    Promise<CliAccount & { verified: boolean; verify_error: string | null }>;
  startLogin: (accountId: string, opts?: { email?: string; method?: string; api_key?: string }) => Promise<{ needs_code: boolean }>;
  submitLoginCode: (accountId: string, code: string) => Promise<void>;
  cancelLogin: (accountId: string) => Promise<void>;
  renameAccount: (accountId: string, label: string) => Promise<void>;
  logoutAccount: (accountId: string) => Promise<void>;
  deleteAccount: (accountId: string) => Promise<void>;
  /** Give a sign-in to everyone on this Mac, or take it back. Answers who it
   *  did not work for, and why. */
  shareAccount: (accountId: string) => Promise<Record<string, string>>;
  unshareAccount: (accountId: string) => Promise<Record<string, string>>;
  loadTools: () => Promise<void>;
  installTool: (provider: Provider) => Promise<void>;
  createGroup: (name: string) => Promise<Group>;
  renameGroup: (id: string, name: string) => Promise<void>;
  deleteGroup: (id: string) => Promise<void>;
}

// `bypass` is the default a new chat opens in: the agent runs without asking.
// Both CLIs have a mode by that name, so it survives switching provider — the
// `perm_modes[0]` fallbacks elsewhere only fire for modes one provider lacks.
export const DEFAULT_PERM = 'bypass';
const DEFAULTS: Defaults = { provider: 'claude', model: 'opus', effort: 'high', perm_mode: DEFAULT_PERM, cwd: null };

/** Defaults are about one computer — its folders, its accounts, the CLIs it has
 *  installed — so they are kept per host. Shared, the other computer's last
 *  folder follows you to this one and the first new chat opens on a path that
 *  is not there. */
export type DefaultsByHost = Record<string, Defaults>;

function defaultsFor(byHost: DefaultsByHost, hostId: string | null): Defaults {
  return { ...DEFAULTS, ...(hostId ? byHost[hostId] : undefined) };
}

/** A folder this computer still has: one of the paths it named, or something
 *  inside one. A remembered path that fails this was renamed, deleted, or
 *  belongs to another computer — either way it is not worth offering again.
 *  The roots count as well as the projects: a chat may sit on a root itself,
 *  and the project list only names what is directly under one. */
function onThisHost(cwd: string | null | undefined, known: string[]): boolean {
  if (!cwd) return false;
  const norm = (p: string) => p.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
  const c = norm(cwd);
  return known.some((k) => { const r = norm(k); return c === r || c.startsWith(r + '/'); });
}

/** The account the Agents tab works in. Unset means "whatever new chats use";
 *  null is a real answer meaning the computer's own account. Listing, opening
 *  and installing all have to agree, or the tab shows agents a chat cannot
 *  find. */
export function agentAccountOf(d: Defaults): string | null {
  return d.agentAccountId !== undefined ? d.agentAccountId : (d.byProvider?.claude?.account_id ?? null);
}
const NOBODY: { names: string[]; me: string | null } = { names: [], me: null };
const PREFS: Prefs = { faceIdLaunch: true, faceIdBypass: true, chatView: 'grouped' };

async function loadJSON<T>(key: string, fallback: T): Promise<T> {
  try {
    const raw = await SecureStore.getItemAsync(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    if (Array.isArray(fallback)) return (Array.isArray(parsed) ? parsed : fallback) as T;
    return { ...(fallback as any), ...parsed } as T;
  } catch { return fallback; }
}

/** If the chat screen is not mounted to type it out, drop the finished segment
 *  anyway — the persisted message renders it in full. */
function scheduleSettle(chatId: string) {
  setTimeout(() => {
    const st = useStore.getState();
    if (st.live[chatId]?.final) st.settleLive(chatId);
  }, 4000);
}

/** Deletion/eviction invalidates only this chat's outstanding history reads. */
const historyLives = new Map<string, object>();
function historyLife(id: string): object {
  let life = historyLives.get(id);
  if (!life) { life = {}; historyLives.set(id, life); }
  return life;
}
/** chat id -> the chat.get already in the air for it. */
const inFlightOpen = new Map<string, Promise<void>>();
/** host id -> the `account.list` already in the air for it, and when one last
 *  came back. Every picker asks again as it opens, and overlapping asks each
 *  ran every tool's CLI once more (8 Dec 2026). */
const accountsInFlight = new Map<string, Promise<void>>();
const accountsReadAt = new Map<string, number>();
/** How long a picker opening takes the last answer as it is. */
export const ACCOUNTS_RECENT_MS = 5000;
/** Chats on screen from this phone's own copy that the computer has not yet
 *  been asked about: how far behind the copy is, is not known. */
const fromCopy = new Set<string>();

/** How many archived chats come at a time: the first page with the list, the
 *  next ones as the archive is scrolled to its end. */
export const ARCHIVE_PAGE = 10;
/** The oldest `updated_at` of the archived chats in hand: the next page is
 *  older than this. */
let archiveCursor: number | null = null;

/** chat id -> the last sequence number it held when the socket went. A
 *  reconnect is caught up from here, not from the newest event in hand: the
 *  new socket starts delivering live events the moment it is up, before the
 *  open chat has asked for what it missed, and asking forward from the newest
 *  of those skipped everything that happened while there was no socket. The
 *  soak (scripts/soak-ws.cjs) lost exactly the events a restarting daemon
 *  wrote while it shut down, every time, until this. */
const resumeFrom = new Map<string, number>();

/** Take a chat out of every per-chat table at once. Forgetting it in `chats`
 *  alone left its transcript, its live text and its "loaded" flag behind, so a
 *  chat that came back under the same id started half-remembered. */
function forgetChat(get: () => State, set: (p: Partial<State>) => void, id: string) {
  historyLives.delete(id);
  inFlightOpen.delete(id);
  void dismissChatNotifications(id);
  const drop = <T,>(m: Record<string, T>) => { const n = { ...m }; delete n[id]; return n; };
  const st = get();
  set({
    chats: drop(st.chats), events: drop(st.events), live: drop(st.live),
    progress: drop(st.progress), thinking: drop(st.thinking), busy: drop(st.busy),
    loadedChats: drop(st.loadedChats), truncated: drop(st.truncated), earlier: drop(st.earlier),
  });
  resumeFrom.delete(id);
  fromCopy.delete(id);
  // Its copy on this phone goes with it, or the chat would open again from
  // disk the next time something asked for it.
  if (st.activeHostId) void history.forget(st.activeHostId, id);
}

/** Tokens arrive from the tool one or two characters at a time - sixty-odd
 *  events a second on a fast model. Writing each one to the store re-rendered
 *  the open chat that many times a second, on top of the typewriter's own tick.
 *  Collect them and write on a frame the eye can actually see; the chat screen
 *  still types out whatever has landed. */
const pendingDeltas = new Map<string, { segment: number; text: string; reset?: boolean }>();
let deltaTimer: ReturnType<typeof setTimeout> | null = null;
const DELTA_FLUSH_MS = 80;

function flushDeltas() {
  if (deltaTimer) { clearTimeout(deltaTimer); deltaTimer = null; }
  if (pendingDeltas.size === 0) return;
  const live = { ...useStore.getState().live };
  for (const [cid, d] of pendingDeltas) {
    if (d.reset) {
      live[cid] = d.text ? { segment: d.segment, text: d.text } : null;
      continue;
    }
    const cur = live[cid];
    live[cid] = cur && cur.segment === d.segment ? { ...cur, text: cur.text + d.text } : { segment: d.segment, text: d.text };
  }
  pendingDeltas.clear();
  useStore.setState({ live });
}

function bufferDelta(cid: string, segment: number, text: string, reset?: boolean) {
  const cur = pendingDeltas.get(cid);
  if (reset) {
    if (cur && cur.segment !== segment) flushDeltas();
    pendingDeltas.set(cid, { segment, text, reset: true });
  } else if (cur && cur.segment === segment) cur.text += text;
  else {
    // A new segment cannot wait behind the previous one's tail.
    if (cur) flushDeltas();
    pendingDeltas.set(cid, { segment, text });
  }
  if (!deltaTimer) deltaTimer = setTimeout(flushDeltas, DELTA_FLUSH_MS);
}

/** Which machines have a Divan poll out right now, and whose answer is still
 *  worth keeping. Module-level rather than in the store: it is about requests
 *  in flight, not about anything a screen draws, and a re-render has no
 *  business being triggered by it. The rules themselves are `Polls`
 *  (`src/divan.ts`), where they can be driven without a phone. */
const polls = new Polls();

/** …and which card has one out. Module-level for the same reason, and one value
 *  rather than a set because one card is open at a time — but the card itself
 *  rather than a flag: a read still out for the card somebody has just left must
 *  not be the reason the card they opened waits a minute for its first page. */
let cardPoll: string | null = null;

/** The same two for the company board and its open item. */
const boardPolls = new Polls();
const itemPolls = new Polls();

export const useStore = create<State>((set, get) => {
  // Saved with the host list itself: a removed pairing cannot outlive its
  // cleanup intent, even if the app stops between the two disk writes.
  const pendingRemovals = new Set<string>();
  const removals = new Map<string, Promise<void>>();
  // Fast Refresh can re-evaluate this module; make sure only the newest store listens.
  const anyClient = client as any;
  if (anyClient.__unbind) anyClient.__unbind();
  const unsubs: (() => void)[] = [];
  anyClient.__unbind = () => { for (const u of unsubs) u(); };

  const outbox = new Outbox({
    call: (type, data) => client.call(type, data),
    storage: OUTBOX_STORAGE,
    host: () => get()?.activeHostId ?? null,
    online: () => client.status === 'online',
    onChange: (items) => set({ outbox: items, outboxError: null }),
    onRecovery: () => set({ outboxRecovered: true }),
    onError: (e) => set({ outboxError: e instanceof Error ? e.message : String(e) }),
    words: { offline: tt('wsNotConnected') },
  });
  anyClient.__outbox = outbox;
  unsubs.push(() => outbox.stop());

  // Where every chat in hand stood when the socket went (see resumeFrom).
  let linked = false;
  unsubs.push(client.onLink((s) => {
    // Every socket that comes up is a chance for what is waiting to go, and
    // every one that goes starts the clock on giving up (outbox.ts).
    outbox.link(s === 'online');
    if (s === 'online') { linked = true; return; }
    if (!linked) return;
    linked = false;
    const st = get();
    for (const id of Object.keys(st.loadedChats)) {
      const evs = st.events[id];
      const last = evs?.length ? evs[evs.length - 1].seq : null;
      if (last != null && !resumeFrom.has(id)) resumeFrom.set(id, last);
    }
  }));

  unsubs.push(client.onStatus((conn) => {
    set({ conn });
    // Answering again is the end of the restart, whatever the last event said.
    // The daemon that announced it is not the one on the other end now.
    if (conn === 'online') { set({ restarting: null, linkGen: get().linkGen + 1 }); void afterConnect(); return; }
    clearRosterRetry();
    // The new computer answered with a refusal or is unreachable: keeping the
    // previous one's chats on screen would be a lie, so end the switch empty.
    if (get().switching && (conn === 'offline' || conn === 'unauthorized')) settleSwitch({ chats: {}, groups: [], people: NOBODY });
    // A computer that refuses this phone: the list drawn from this phone's
    // copy of it is not this phone's to show any more.
    if (conn === 'unauthorized' && get().host) {
      historyEpoch++;
      const id = get().host!.id;
      const hosts = get().hosts.map((h) => h.id === id ? { ...h, historyDenied: true } : h);
      const divan = { ...get().divan }; delete divan[id];
      forgetPacks(id);
      set({ hosts, host: hosts.find((h) => h.id === id)!, ...perHost(), switching: false, divan, ...withoutBoard(id) });
      void SecureStore.setItemAsync(HOSTS_KEY, storedHosts(hosts)).catch(() => {});
      void history.forgetHost(id);
    }
  }));

  // Leaving the foreground drops cached loopback ports (`reach.ts`); stop a
  // linked computer's socket retries too so nothing dials the old port before
  // `foreground` opens and proves a new listener.
  unsubs.push(onSuspendLinks(() => {
    if (redial) { clearTimeout(redial); redial = null; }
    if (get().host?.link) client.disconnect();
  }));

  async function afterConnect(attempt = 0): Promise<void> {
    const host = get().activeHostId;
    try {
      // Why the last socket went, so the daemon's log can say (see ws.ts).
      const reconnect = client.takeReconnect() ?? undefined;
      const hello = await client.call('hello', { device_name: 'iPhone', push_token: get().pushToken ?? undefined, reconnect, lang: activeLang() });
      if (get().activeHostId !== host || get().host?.historyDenied) return;
      set({ hostInfo: hello.host, catalog: hello.catalog, device: hello.device ?? null });
      const active = get().host;
      if (active && !active.link && hello.device?.id) rememberDevice?.(active.token, hello.device.id);
      if (host) learnDoor(host, hello.host);
      // A sign-in that began on an earlier socket is read off its account.
      if (signingIn && signingIn.link !== get().linkGen && (get().loginBusy || get().loginSubmitting)) watchLogin();
      // Turkish is the one other language the phone speaks; its words are the
      // computer's (lang.ts). A daemon from before lang.get just says no.
      client.call<{ packs: Record<string, Pack> }>('lang.get', { lang: 'tr' })
        .then((r) => { if (host && get().hosts.some((h) => h.id === host)) setPacks('tr', r?.packs, host); })
        .catch(() => {});
      // The computer's brand pack, if it has one (brand.ts). `have` spares
      // the fonts a second trip; an empty answer keeps the brand the phone has.
      client.call<BrandAnswer>('brand.get', { have: brandVersion() || undefined })
        .then((r) => setBrand(r))
        .catch(() => {});
      // What the computer already knows about the plan, so the ring is filled
      // in before the first turn rather than after it.
      client.call<{ accounts: Record<string, LimitWindow[]> }>('limits.get', {})
        .then((r) => set({ limits: r.accounts ?? {} }))
        .catch(() => {});
      // An older computer has no pool at all; that is not an error, it just
      // means the settings screen has nothing to offer.
      void get().loadPool();
      // The red count on the chats screen: the queue is asked once on connect
      // so a ticket waiting since last night is visible before anybody goes
      // looking for it. Costs one existence check on a computer with no queue.
      void get().loadUstabasi();
      // The roster over the chat list, and what its agents look like.
      void get().loadResidents();
      // Every paired machine, not just this one: a dashboard is every computer
      // at once, and a connection is the moment its numbers are most likely to
      // be hours old. One request each, and a machine that is asleep costs one
      // timeout rather than a blank screen.
      void get().loadDivan();
      // …and which of the others has a company board, which each of them says in
      // its own status and this phone only hears from the one it is on.
      void askDoors();
      await get().refresh();
      // Nothing else is caught up here on purpose. Every chat ever opened used
      // to be re-fetched, one await after another, on every single reconnect —
      // and coming back from the background is a reconnect. Twenty chats meant
      // twenty round trips of up to five hundred events each, twenty store
      // writes and twenty full re-renders before the phone would answer a tap.
      // That is the freeze, and the backlog landing all at once is what it
      // looked like from the outside.
      //
      // The chat on screen already re-fetches itself the moment the connection
      // comes back (see the chat screen's effect on `conn`), and any other chat
      // re-fetches when it is opened. The loop was racing that effect too: both
      // read the same since_seq, so whichever answer landed last won and the
      // events only the other one had seen were dropped.
    } catch (e) {
      // Another computer was chosen: what is on screen is its switch, not ours.
      if (get().activeHostId !== host || get().host?.historyDenied) return;
      console.warn('hello failed', e);
      // The daemon answers slowly right after a restart; try once more before giving up.
      if (attempt < 2 && get().conn === 'online') { setTimeout(() => void afterConnect(attempt + 1), 3000); return; }
      // Out of retries. A switch still holding the previous computer's chats has
      // to let go of them, or the list stays dimmed and inert for good.
      if (get().switching) settleSwitch({ chats: {}, groups: [], people: NOBODY });
    }
  }

  unsubs.push(client.on((ev) => {
    // Buffered tokens have to land before anything that reads or replaces the
    // live text, or a flush lands after `message.assistant` and appends a tail
    // the authoritative message already contains.
    if (ev.event !== 'text.delta' && pendingDeltas.size) flushDeltas();
    const s = get();
    if (s.host?.historyDenied) return;
    const cid = ev.chat_id;
    switch (ev.event) {
      case 'host.status': {
        set({ hostInfo: ev.data });
        learnLan(ev.data);
        if (s.activeHostId) learnDoor(s.activeHostId, ev.data);
        return;
      }
      // The computer is stopping on purpose. Worth knowing, because a socket
      // that closes for a reason is a gap and a socket that closes for no
      // reason is a fault, and they deserve different faces. The poke is what
      // makes it a blink: the reconnect backoff would otherwise sit out the
      // first second of a restart that is already over.
      case 'daemon.restarting': {
        const st = ev.data?.state;
        set({ restarting: st === 'cancelled' ? null : ev.data });
        if (st === 'stopping') setTimeout(() => client.poke('restart'), 1500);
        return;
      }
      // The computer asked the service and a sign-in's plan moved.
      case 'limits.changed': {
        const accounts = (ev.data as { accounts?: Record<string, LimitWindow[]> } | null)?.accounts;
        if (accounts) set({ limits: accounts });
        return;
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
        if (incoming.length === 0) return;
        // A complete report replaces; anything else adds. Merging a complete
        // one left windows the plan had stopped having pinned at the last
        // number the tool ever gave them — a spent overage allowance drew a
        // full ring for as long as the app stayed open.
        const fresh = new Set(incoming.map((w) => w.window));
        const rest = complete
          ? []
          : (get().limits[key] ?? []).filter((w) => !fresh.has(w.window));
        set({ limits: { ...get().limits, [key]: [...rest, ...incoming] } });
        return;
      }
      case 'pool.updated':
        set({ pool: ev.data.settings ?? null, poolAccounts: ev.data.accounts ?? [] });
        return;
      case 'update.available': set({ updateStatus: { ...(get().updateStatus ?? {} as UpdateStatus), ...ev.data } }); return;
      case 'update.applied': return;   // the socket is about to drop; the reconnect tells the truth
      case 'agent.activity': {
        const id = ev.data?.id;
        if (!id) return;
        set({ agentActivity: { ...get().agentActivity, [id]: {
          tools: ev.data.tools ?? 0, tool: ev.data.tool, text: ev.data.text } } });
        return;
      }
      case 'account.login.prompt':
        // A mail sign-in asks again when a code did not work: the box comes
        // back. One that only adds a captcha is not asking.
        // When its browser gives up, the page comes instead, and is not waited on.
        set((ev.data?.mail && !ev.data?.finishing && !ev.data?.captcha_id) || (s.loginPrompt?.mail && !ev.data?.mail)
          ? { loginPrompt: ev.data, loginSubmitting: false } : { loginPrompt: ev.data });
        return;
      case 'account.login.done': endLoginWatch(); set({ loginDone: ev.data, loginPrompt: null, loginBusy: false, loginSubmitting: false }); return;
      case 'tool.install.output': set({ installLog: (s.installLog + ev.data.line).slice(-4000) }); return;
      case 'groups.changed': set({ groups: ev.data.groups }); saveListSoon(); return;
      case 'chats.changed': { const chats: Record<string, Chat> = {}; for (const c of ev.data.chats as Chat[]) chats[c.id] = c; set({ chats }); saveListSoon(); return; }
      case 'chat.created':
      case 'chat.updated': set({ chats: { ...s.chats, [ev.data.id]: ev.data } }); saveListSoon(); return;
      case 'chat.deleted': { forgetChat(get, set, ev.data.id); saveListSoon(); return; }
      // What an agent is doing moved: folded in without asking. Its envelope
      // names the home chat, which has nothing of its own to do with it.
      case 'agent.presence': {
        const d = ev.data;
        set({ residents: s.residents.map((r) => (r.agent_id === d?.agent_id ? { ...r, presence: d } : r)) });
        const aid = d?.agent_id;
        const onRoster = typeof aid === 'string' && !!aid && aid !== 'default' && !aid.startsWith('chat:') && !aid.startsWith('divan:');
        if (rosterStale || (rosterFrom === s.activeHostId && onRoster && !s.residents.some((r) => r.agent_id === aid))) {
          void get().loadResidents();
        }
        return;
      }
      // A routine added, run or finished, or an agent made or taken off.
      case 'routines.changed': void get().loadResidents(); return;
    }
    if (!cid) return;
    // The timeline's own copy of a message the outbox sent: its waiting
    // bubble is done, whether or not this chat's events are kept here.
    if (ev.event === 'message.user' && ev.data?.client_id) outbox.seen([ev.data.client_id]);
    switch (ev.event) {
      case 'turn.started': {
        // Keep live start evidence beside its durable predecessor. A synthetic
        // sequence would corrupt pagination; old daemons do not persist starts.
        const list = s.events[cid];
        if (s.loadedChats[cid] && list?.length &&
            list.some((event) => event.event === 'message.user' && event.data?.delivery_state == null && event.data?.queued)) {
          const last = list[list.length - 1];
          set({ events: { ...s.events, [cid]: [...list.slice(0, -1),
            { ...last, data: { ...last.data, _clientTurnStarted: true } }] } });
          saveSoon(cid);
        }
        set({ busy: { ...s.busy, [cid]: true }, live: { ...s.live, [cid]: null },
              progress: { ...s.progress, [cid]: null }, thinking: { ...s.thinking, [cid]: '' } });
        return;
      }
      case 'text.delta':
        bufferDelta(cid, ev.data.segment as number, (ev.data.text ?? '') as string, Boolean(ev.data.reset));
        return;
      case 'turn.progress':
        set({ progress: { ...s.progress, [cid]: ev.data } });
        return;
      case 'thinking.delta':
        set({ thinking: { ...s.thinking, [cid]: ((s.thinking[cid] || '') + ev.data.text).slice(-600) } });
        return;
    }
    if (ev.seq != null) {
      // Only a chat this phone has actually loaded keeps its events. A chat
      // nobody has opened has no history here, just whatever happened to
      // stream past while it was on another screen — and appending to that
      // builds a timeline that starts in the middle. openChat then asks for
      // everything *after* that fragment, so the chat opens as a fragment for
      // good, which is the phone showing an afternoon-old conversation while
      // the panel shows the real one. chat.get is what fills a chat in.
      const known = s.loadedChats[cid] || inFlightOpen.has(cid);
      const patch: Partial<State> = {};
      if (known) {
        const list = s.events[cid] || [];
        const last = list.length ? list[list.length - 1].seq! : 0;
        if (ev.seq <= last) return;
        const limit = recentChats.keys().next().value === cid ? roomFor(cid) : KEEP;
        const next = [...list, ev];
        patch.events = { ...s.events, [cid]: next.slice(-limit) };
        if (next.length > limit) patch.truncated = { ...s.truncated, [cid]: true };
        if (s.loadedChats[cid]) saveSoon(cid);
      }
      if (ev.event === 'message.assistant') {
        const cur = s.live[cid];
        // Hand the authoritative text to the live item and mark it final; the chat
        // screen keeps typing it out and calls settleLive() when it catches up.
        if (cur && cur.segment === ev.data.segment) {
          patch.live = { ...s.live, [cid]: { segment: cur.segment, text: ev.data.text, final: true } };
          scheduleSettle(cid);
        }
        patch.thinking = { ...s.thinking, [cid]: '' };
      }
      if (ev.event === 'turn.done' || ev.event === 'turn.error') {
        patch.busy = { ...s.busy, [cid]: false };
        const cur = s.live[cid];
        if (!cur?.final) patch.live = { ...s.live, [cid]: null };
        patch.thinking = { ...s.thinking, [cid]: '' };
        // No agent is still working once the turn is over, and a stale "running
        // 12 tools" under a finished card would be a lie.
        patch.agentActivity = {};
      }
      set(patch);
    }
  }));

  /** A loaded chat changed: its copy on this phone is written soon
   *  (history.ts). What is written is read at the moment of writing, and
   *  nothing is if the chat or its computer is no longer the one in hand. */
  function saveSoon(id: string) {
    const host = get().activeHostId;
    if (!host) return;
    history.touch(host, id, () => {
      const st = get();
      if (st.activeHostId !== host || !st.loadedChats[id]) return null;
      // While a catch-up is still owed, what is held past the point it is
      // owed from may sit after a gap. The copy records only where it ends,
      // so writing that down would lose the gap for good: write only the
      // part that is known to be whole.
      const owed = resumeFrom.get(id);
      const list = st.events[id] || [];
      const whole = owed == null ? list : list.filter((e) => (e.seq ?? 0) <= owed);
      return snapshot(st.chats[id] ?? null, whole, !!st.truncated[id], Date.now());
    });
  }

  /** The chat list changed: its copy on this phone is written soon. Only a
   *  list the computer has answered with — a copy drawn from disk is not
   *  written back as if it were news. */
  function saveListSoon() {
    const host = get().activeHostId;
    if (!host) return;
    history.touchList(host, () => {
      const st = get();
      if (st.activeHostId !== host || !st.chatsLoaded) return null;
      return { v: 1, chats: Object.values(st.chats), groups: st.groups, people: st.people,
               agentMarks: st.agentMarks, projectMarks: st.projectMarks, at: Date.now(),
               // What an agent is doing is news only while it is live: the copy keeps who they are.
               residents: st.residents.map(({ presence, ...r }) => r), looks: st.looks };
    });
  }

  const recentChats = new Map<string, true>();
  /** The chat on the screen in front. It stays first in `recentChats` even
   *  when a chat under it on the stack finishes a catch-up of its own. */
  let inHand: string | null = null;
  /** The chats with a screen open: the same one can be on the stack twice. */
  const screens: string[] = [];
  function rememberChat(id: string) {
    const ids = [inHand ?? id, id, ...recentChats.keys()].filter((x, i, all) => all.indexOf(x) === i && get().loadedChats[x]);
    recentChats.clear();
    for (const key of ids) recentChats.set(key, true);
    trimChats();
  }
  /** Chats the person has read back in since opening them. Nothing goes from
   *  the top of those: that is where they are, and a page is only put above
   *  the event it was asked for. Over once another chat is in front,
   *  its screen is gone, or a catch-up leaves a hole. */
  const readBack = new Set<string>();
  /** How many events the chat in hand may hold. */
  const roomFor = (id: string) => (readBack.has(id) ? Number.POSITIVE_INFINITY : WINDOW);

  function trimChats() {
    const st = get();
    const events = { ...st.events }, loadedChats = { ...st.loadedChats };
    const truncated = { ...st.truncated }, earlier = { ...st.earlier };
    // Capture pending disk snapshots before releasing their RAM windows.
    void history.flush();
    for (const [index, id] of [...recentChats.keys()].entries()) {
      if (index >= MEMORY_CHATS && !inFlightOpen.has(id)) {
        delete events[id]; delete loadedChats[id]; delete truncated[id];
        // The invalidated request cannot release this flag in its finally;
        // a reopened chat owns a different lifetime and its own paging lock.
        delete earlier[id];
        resumeFrom.delete(id); fromCopy.delete(id); recentChats.delete(id); historyLives.delete(id);
      } else if (index > 0 && events[id]?.length > KEEP) {
        events[id] = events[id].slice(-KEEP); truncated[id] = true;
      }
      if (index > 0) readBack.delete(id);
    }
    set({ events, loadedChats, truncated, earlier });
  }

  /** Replayed completion must settle the same live state as a live answer.
   *  The tail can be read separately while the user stays in older history. */
  function reconciledTurn(id: string, busy: boolean, events: RacEvent[]): Partial<State> {
    const st = get(), live = st.live[id];
    let stale = !!live && !busy;
    if (live && busy) {
      // The live segment was finished while the socket was away if its final
      // form is anywhere in this turn, not only last: a tool closes a segment,
      // and the next ones may have been written after it.
      const lastAsked = events.map((e) => e.event).lastIndexOf('message.user');
      stale = events.some((e, i) => i > lastAsked && e.event === 'message.assistant'
        && e.data?.segment === live.segment);
    }
    return {
      busy: { ...st.busy, [id]: busy },
      ...(stale ? { live: { ...st.live, [id]: null } } : {}),
      ...(busy ? {} : { thinking: { ...st.thinking, [id]: '' }, progress: { ...st.progress, [id]: null } }),
    };
  }

  let historyEpoch = 0;
  /** The computer whose roster has answered: its answer, even an empty one,
   *  is never replaced by the phone's older copy. */
  let rosterFrom: string | null = null;
  let rosterStale = false;
  let rosterRetryStep = 0;
  let rosterTimer: ReturnType<typeof setTimeout> | null = null;
  let rosterInFlight: Promise<void> | null = null;
  let rosterQueued = false;
  const ROSTER_RETRY_MS = [1500, 4000, 10000, 15000];
  function clearRosterRetry() {
    if (rosterTimer) { clearTimeout(rosterTimer); rosterTimer = null; }
  }

  /** Draw a computer's chat list from this phone's copy of it, until the
   *  computer answers with the real one: the chats are on screen the moment
   *  the app opens, and stay readable when the computer cannot be reached. */
  async function listFromDisk(hostId: string) {
    if (get().host?.historyDenied) return;
    const epoch = historyEpoch;
    const saved = await history.loadList(hostId);
    const st = get();
    if (!saved || epoch !== historyEpoch || st.host?.historyDenied || st.activeHostId !== hostId || st.chatsLoaded) return;
    const chats: Record<string, Chat> = {};
    for (const c of saved.chats as Chat[]) chats[c.id] = c;
    const list = { chats, groups: saved.groups as Group[], people: saved.people ?? NOBODY,
                   agentMarks: saved.agentMarks, projectMarks: saved.projectMarks,
                   // The roster may have answered already; a copy never replaces it.
                   ...(rosterFrom === hostId ? {} : { residents: saved.residents as Resident[] }),
                   ...(st.looks ? {} : { looks: saved.looks as AgentLooks | null }) };
    // Mid-switch this is the new computer's list arriving, from disk rather
    // than from the socket: the outgoing one's goes, as it would on refresh.
    if (st.switching) settleSwitch(list); else set(list);
  }

  /** Put a chat on screen from this phone's own copy, if it is not in hand
   *  and there is one. True when it did. The copy ends where the phone last
   *  saw the chat, so that is where the computer is asked from (`resumeFrom`)
   *  — not from whatever has streamed in since, which would skip everything
   *  written while this phone was not looking. */
  async function fromDisk(id: string): Promise<boolean> {
    const host = get().activeHostId;
    if (!host || get().host?.historyDenied || get().loadedChats[id]) return false;
    const epoch = historyEpoch;
    const life = historyLife(id);
    const saved = await history.load(host, id);
    const st = get();
    if (!saved || life !== historyLives.get(id) || epoch !== historyEpoch || st.host?.historyDenied || st.activeHostId !== host || st.loadedChats[id]) {
      if (life === historyLives.get(id) && !st.loadedChats[id] && !inFlightOpen.has(id)) historyLives.delete(id);
      return false;
    }
    const last = saved.events[saved.events.length - 1].seq!;
    const since = (st.events[id] || []).filter((e) => (e.seq ?? 0) > last);
    if (!resumeFrom.has(id)) resumeFrom.set(id, last);
    fromCopy.add(id);
    set({
      events: { ...st.events, [id]: [...saved.events, ...since] },
      loadedChats: { ...st.loadedChats, [id]: true },
      truncated: { ...st.truncated, [id]: saved.truncated },
      // The list's own row is newer where there is one.
      ...(st.chats[id] || !saved.chat ? {} : { chats: { ...st.chats, [id]: saved.chat } }),
    });
    rememberChat(id);
    return true;
  }

  /** Everything that belongs to one computer and must not outlive it. */
  const perHost = () => {
    // What was waiting to be written is the outgoing computer's: written now,
    // while its chats are still in hand.
    void history.flush();
    pendingDeltas.clear();
    resumeFrom.clear();
    fromCopy.clear();
    recentChats.clear();
    readBack.clear();
    historyLives.clear();
    return {
      chats: {}, groups: [], people: NOBODY, agentMarks: {}, projectMarks: {}, events: {}, live: {}, busy: {}, loadedChats: {}, truncated: {}, earlier: {}, hostInfo: null, catalog: null, device: null, projects: [],
      chatsLoaded: false, accountsLoaded: false, projectsLoaded: false, accounts: [], accountSharing: null,
      progress: {}, thinking: {}, loginPrompt: null, loginDone: null, loginBusy: false, loginSubmitting: false,
      agents: [], agentsLoaded: false, limits: {}, pool: null, poolAccounts: [], agentActivity: {}, updateStatus: null, restarting: null,
      ustabasi: null, ustabasiError: null, ustabasiOld: false, residents: [], looks: null,
    };
  };

  /** Wipe what the outgoing computer left behind and clear the switching flag. */
  function settleSwitch(extra: Partial<State> = {}) {
    void history.flush();
    pendingDeltas.clear();
    resumeFrom.clear();
    fromCopy.clear();
    recentChats.clear();
    readBack.clear();
    historyLives.clear();
    set({ events: {}, live: {}, busy: {}, loadedChats: {}, truncated: {}, earlier: {}, switching: false, ...extra } as any);
  }

  /** The address a LAN consent covers. A pairing that agreed before the
   *  address was kept with the consent covers the address it had then. */
  function lanConsented(h: StoredHost): string | null {
    if (h.lanTrusted !== true) return null;
    return (h.lanAt !== undefined ? h.lanAt : h.lan) ?? null;
  }

  /** The LAN door of a stored computer, when it has told us one and the
   *  person agreed to that address. */
  function lanOf(h: StoredHost): { host: string; deviceId: string } | null {
    const at = lanConsented(h);
    return at && h.lan === at && h.device_id ? { host: at, deviceId: h.device_id } : null;
  }

  /** A linked computer whose local port could not be opened, tried again. */
  let redial: ReturnType<typeof setTimeout> | null = null;
  let switchTurn = 0;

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

  /** The stored computers have been read (`init`). */
  function loaded(): Promise<void> {
    if (get().ready) return Promise.resolve();
    return new Promise((done) => {
      const off = useStore.subscribe((s) => { if (s.ready) { off(); done(); } });
    });
  }

  /** Dial a stored computer. A linked one (src/reach.ts) at the local port
   *  that leads to it, which is opened first; it has no LAN door of its own,
   *  the link module tries the computer's addresses itself. */
  function dial(h: StoredHost) {
    if (redial) clearTimeout(redial);
    redial = null;
    if (!h.link) {
      rememberDevice?.(h.token, h.device_id);
      client.connect(h.host, h.port, h.token, lanOf(h));
      return;
    }
    const mine = () => get().host?.id === h.id;
    void reach(h).then((at) => {
      if (mine()) client.connect(at.host, at.port, h.token, null);
    }).catch(() => {
      // No local port to be had, so there is no socket to say so: this does.
      if (!mine()) return;
      client.disconnect();       // its port is gone, and so is whatever it held
      set({ conn: 'offline' });
      if (redial) clearTimeout(redial);
      if (get().switching) settleSwitch({ chats: {}, groups: [], people: NOBODY });
      redial = setTimeout(() => { redial = null; if (mine()) dial(h); }, REDIAL_MS);
    });
  }

  /** The computer said which local-network address it listens on, if any:
   *  hand it to the socket for the next dial, and keep it for a cold start. */
  function learnLan(info: any) {
    const h = get().host;
    if (!h || !h.device_id || h.link) return;
    const lan: string | null = Array.isArray(info?.lan) && typeof info.lan[0] === 'string' ? info.lan[0] : null;
    const covered = lanConsented(h);
    // Another network, or another address on it: the consent was for the one
    // the person saw. It is not used, and the question is asked again.
    const moved = h.lanTrusted === true && !!lan && lan !== covered;
    client.setLan(!moved && lan && lan === covered ? { host: lan, deviceId: h.device_id } : null);
    if ((h.lan ?? null) === lan && !moved) return;
    const hosts = get().hosts.map((x) => (x.id === h.id
      ? { ...x, lan, ...(moved ? { lanTrusted: undefined, lanAt: undefined } : {}) } : x));
    void persistHosts(hosts, get().activeHostId).catch(() => {});
  }

  /** A computer said where its company board is, or that it has none. */
  function learnDoor(id: string, info: any) {
    const door = doorOf(info);
    if ((get().boardDoors[id] ?? null) === door || !get().hosts.some((h) => h.id === id)) return;
    const boardDoors = { ...get().boardDoors };
    if (door) boardDoors[id] = door; else delete boardDoors[id];
    set({ boardDoors });
    void SecureStore.setItemAsync(DOORS_KEY, JSON.stringify(boardDoors)).catch(() => {});
  }

  /** Ask every paired computer but the one on the socket. One that does not
   *  answer keeps what it said last: asleep is not "has no board". */
  async function askDoors() {
    await Promise.all(get().hosts.filter((h) => !isActive(h)).map(async (h) => {
      try { learnDoor(h.id, await onHost(h.id, 'host.info', {})); } catch { /* asleep, or away */ }
    }));
  }

  /** Nothing of a computer's board is kept once it is not this phone's to read. */
  function withoutBoard(id: string) {
    const boards = { ...get().boards }; delete boards[id];
    const boardDoors = { ...get().boardDoors }; delete boardDoors[id];
    void SecureStore.setItemAsync(DOORS_KEY, JSON.stringify(boardDoors)).catch(() => {});
    return { boards, boardDoors, ...(get().boardItem?.host === id ? { boardItem: null } : {}) };
  }

  function connectTo(h: StoredHost | null, keepList = false) {
    historyEpoch++;
    rosterFrom = null;
    rosterStale = false;
    rosterRetryStep = 0;
    rosterQueued = false;
    clearRosterRetry();
    inFlightOpen.clear();
    client.disconnect();
    endLoginWatch();
    set({ loginPrompt: null, loginDone: null, loginBusy: false, loginSubmitting: false });
    if (keepList) {
      // Hold on to `chats`/`groups` — they are what is on screen — and drop
      // everything else now, since no screen draws it without a live computer.
      set({ hostInfo: null, catalog: null, device: null, projects: [], accounts: [], accountSharing: null,
            agents: [], agentsLoaded: false, limits: {}, pool: null, poolAccounts: [], agentActivity: {}, updateStatus: null, restarting: null,
            ustabasi: null, ustabasiError: null, ustabasiOld: false, residents: [], looks: null,
            chatsLoaded: false, accountsLoaded: false, projectsLoaded: false, switching: true });
    } else {
      set({ ...perHost(), switching: false });
    }
    if (h) {
      dial(h);
      void listFromDisk(h.id);
    }
  }

  function storedHosts(hosts: StoredHost[], completed?: string): string {
    const removed: RemovedHost[] = [...pendingRemovals]
      .filter((id) => id !== completed && !hosts.some((h) => h.id === id))
      .map((id) => ({ id, removed: true }));
    return JSON.stringify([...hosts, ...removed]);
  }

  function finishRemoval(id: string): Promise<void> {
    if (!pendingRemovals.has(id)) return Promise.resolve();
    const running = removals.get(id);
    if (running) return running;
    const work = (async () => {
      try {
        try { clearExternalFiles(id); } catch (e) { console.warn('external files: cleanup failed', e); }
        forgetPacks(id);
        await outbox.forgetHost(id);
        await history.forgetHost(id, true);
        await SecureStore.setItemAsync(HOSTS_KEY, storedHosts(get().hosts, id));
        pendingRemovals.delete(id);
      } catch (e) {
        outbox.blockHost(id);
        throw e;
      } finally { removals.delete(id); }
    })();
    removals.set(id, work);
    return work;
  }

  async function persistHosts(hosts: StoredHost[], active: string | null) {
    await SecureStore.setItemAsync(HOSTS_KEY, storedHosts(hosts));
    // The host list owns the pairing. A failed last-selection write must not
    // turn a completed revocation or pairing into a reported failure.
    await SecureStore.setItemAsync(ACTIVE_KEY, active ?? '').catch(() => {});
    set({ hosts, activeHostId: active, host: hosts.find((h) => h.id === active) ?? null,
          defaults: defaultsFor(get().defaultsByHost, active) });
  }

  /** One request to a named computer, whichever one it is.
   *
   *  Every Divan surface reads all the paired machines at once, so a write that
   *  comes out of one of them is about a machine that may not be the one this
   *  phone is holding a socket to. The live socket is used where it is that
   *  computer — a second socket to it would be a second session for no reason —
   *  and a socket of its own is opened for every other, the same way a sign-in
   *  is read off a second machine (`callOnce`).
   *
   *  It throws where the computer cannot be reached, which is the honest answer
   *  and the one the screen draws: an answer that silently did not arrive is
   *  worse than one that says it did not. */
  async function onHost<T>(hostId: string, type: string, data: Record<string, any>,
                           timeoutMs: number = DIVAN_TIMEOUT_MS): Promise<T> {
    const h = get().hosts.find((x) => x.id === hostId);
    if (!h) throw new Error(tt('wsNotConnected'));
    if (isActive(h)) {
      if (get().conn !== 'online') throw new Error(tt('wsNotConnected'));
      return await client.call<T>(type, data, timeoutMs);
    }
    const at = await reach(h);
    return await callOnce<T>(at.host, at.port, h.token, type, data, timeoutMs);
  }

  /** Whether a paired computer is the one the live socket is on. By pairing
   *  as well as by id: the same pairing kept twice (one entry by name, one by
   *  address) is still one computer, and a one-shot socket to it would be a
   *  second session beside the live one. */
  function isActive(h: StoredHost): boolean {
    const on = get().host;
    return h.id === get().activeHostId || (!!on && on.token === h.token && on.port === h.port);
  }

  /** Move what is kept under a computer's old id to the id it was paired
   *  again under. Each part on its own: one that cannot be saved is logged
   *  and does not undo the pairing, which is already stored. */
  async function carryOver(from: string, to: string) {
    await outbox.rehost(from, to).catch((e) => console.warn('outbox: could not move to the new pairing', e));
    const byHost = get().defaultsByHost;
    if (byHost[from]) {
      const moved = { ...byHost, [to]: byHost[to] ?? byHost[from] };
      delete moved[from];
      await persistDefaults(moved).catch((e) => console.warn('defaults: could not move to the new pairing', e));
    }
    if (get().prefs.launchHost === from) {
      await get().setPrefs({ launchHost: to }).catch((e) => console.warn('prefs: could not move to the new pairing', e));
    }
  }

  async function persistDefaults(byHost: DefaultsByHost) {
    set({ defaultsByHost: byHost, defaults: defaultsFor(byHost, get().activeHostId) });
    await SecureStore.setItemAsync(DEFAULTS_KEY, JSON.stringify(byHost));
  }

  return {
    ready: false, hosts: [], activeHostId: null, host: null, conn: 'idle', linkGen: 0, switching: false, hostInfo: null, catalog: null, device: null,
    projects: [], accounts: [], accountSharing: null, tools: [], npmAvailable: true, brewAvailable: true, loginPrompt: null, loginDone: null,
    loginBusy: false, loginSubmitting: false, installLog: '',
    defaults: DEFAULTS, defaultsByHost: {}, prefs: PREFS, locked: false, authAvailable: false, pushToken: null,
    compose: NO_DRAFT, drafts: {},
    chats: {}, groups: [], people: NOBODY, agentMarks: {}, projectMarks: {}, showArchived: false, archiveMore: false, archiveLoading: false, events: {}, live: {}, progress: {}, thinking: {}, busy: {}, loadedChats: {}, truncated: {}, earlier: {},
    agents: [], agentsLoaded: false, limits: {}, pool: null, poolAccounts: [], agentActivity: {}, updateStatus: null, restarting: null,
    ustabasi: null, ustabasiError: null, ustabasiOld: false, residents: [], looks: null, divan: {}, openCard: null,
    boardDoors: {}, boards: {}, boardAt: { host: null, project: null }, boardItem: null,
    chatsLoaded: false, accountsLoaded: false, projectsLoaded: false,

    init: async () => {
      try { clearExternalFiles(); } catch (e) { console.warn('external files: cleanup failed', e); }
      void history.prune();
      const saved = await loadJSON<(StoredHost | RemovedHost)[]>(HOSTS_KEY, []);
      let hosts = Array.isArray(saved) ? saved.filter((h): h is StoredHost => !('removed' in h)) : [];
      if (Array.isArray(saved)) for (const h of saved) {
        if ('removed' in h && h.removed && !hosts.some((paired) => paired.id === h.id)) pendingRemovals.add(h.id);
      }
      // migrate the single-host key from the first build
      try {
        const legacy = await SecureStore.getItemAsync('rac.host');
        if (legacy && hosts.length === 0 && !pendingRemovals.size) {
          const h = JSON.parse(legacy);
          hosts = [{ ...h, id: h.device_id || `${h.host}:${h.port}` }];
          await SecureStore.setItemAsync(HOSTS_KEY, JSON.stringify(hosts));
          await SecureStore.deleteItemAsync('rac.host');
        }
      } catch {}
      const authAvailable = await LocalAuthentication.getEnrolledLevelAsync().then((level) => level > 0).catch(() => true);
      const prefs = await loadJSON(PREFS_KEY, PREFS);
      // The app locks by default. Any change to a preference writes all of them,
      // so a phone that set its chat view under the old default holds a `false`
      // nobody chose; only a switch the person moved themselves outlives this.
      if (!prefs.faceIdLaunchChosen) prefs.faceIdLaunch = true;
      setLangPref(prefs.lang);
      const last = (await SecureStore.getItemAsync(ACTIVE_KEY).catch(() => null)) || null;
      // A cold start always opens on the launch computer, not on whichever one
      // was in use when the app was last killed (src/launch.ts).
      const active = launchHostId(hosts, prefs.launchHost, last);
      if (active && active !== last) await SecureStore.setItemAsync(ACTIVE_KEY, active).catch(() => {});
      // Builds before per-host defaults kept one flat blob: it was whatever the
      // last computer used, so it becomes that computer's entry and no other's.
      const stored = await loadJSON<any>(DEFAULTS_KEY, {});
      const byHost: DefaultsByHost = (typeof stored?.provider === 'string'
        ? (active ? { [active]: stored as Defaults } : {})
        : (stored as DefaultsByHost));
      const host = hosts.find((h) => h.id === active) ?? null;
      const boardDoors = await loadJSON<Doors>(DOORS_KEY, {});
      await reachable(host);
      set({ hosts, activeHostId: active, host, defaultsByHost: byHost, boardDoors,
            defaults: defaultsFor(byHost, active), prefs, authAvailable,
            // Before a computer is paired there is nothing behind the lock, and a
            // first launch that opens on a Face ID prompt explains nothing.
            locked: authAvailable && prefs.faceIdLaunch && hosts.length > 0 });
      // The chats as this phone last saw them, on screen while the socket is
      // still being dialled (history.ts).
      if (host) void listFromDisk(host.id);
      // What the last run left unsent, before the socket that will send it.
      await outbox.load().catch((e) => console.warn('outbox: could not read', e));
      for (const id of pendingRemovals) {
        await finishRemoval(id).catch((e) => console.warn('host cleanup: could not finish', e));
      }
      for (const h of get().hosts) outbox.allowHost(h.id);
      set({ ready: true });
      // A pairing link may have put another computer in its place meanwhile.
      if (host && get().host?.id === host.id) dial(host);
    },

    foreground: () => {
      void LocalAuthentication.getEnrolledLevelAsync().then((level) => {
        const authAvailable = level > 0;
        set({ authAvailable, ...(authAvailable ? {} : { locked: false }) });
      }).catch(() => {});
      const h = get().host;
      if (!h?.link) {
        client.poke();
        if (get().conn === 'online' && rosterStale) void get().loadResidents();
        return;
      }
      // `connect` leaves a live socket to the same port alone, and moves one
      // that knows a port iOS has since taken away.
      void reach(h).then((at) => {
        if (get().host?.id !== h.id) return;
        if (!client.aims(at.host, at.port)) client.connect(at.host, at.port, h.token, null);
        client.poke();
        if (get().conn === 'online' && rosterStale) void get().loadResidents();
      }).catch(() => { if (get().host?.id === h.id) dial(h); });
    },

    addHost: async (cfg) => {
      // A link can arrive before the stored computers have: added to a list
      // not read yet, it would be written over all of them.
      await loaded();
      if (get().locked) throw new Error(tt('pairUnlockFirst'));
      switchTurn++;
      await reachable(cfg);
      if (get().locked) throw new Error(tt('pairUnlockFirst'));
      const id = cfg.device_id || `${cfg.host}:${cfg.port}`;
      await finishRemoval(id);
      for (const old of get().hosts) {
        if ((old.id === id || sameComputer(old, cfg)) && old.historyDenied) await history.forgetHost(old.id);
      }
      // one entry per computer — re-pairing the same one replaces its token
      const replaced = get().hosts.filter((h) => h.id !== id && sameComputer(h, cfg)).map((h) => h.id);
      const hosts = [...get().hosts.filter((h) => h.id !== id && !sameComputer(h, cfg)), { ...cfg, id, lanTrusted: cfg.lanTrusted ?? false }];
      outbox.allowHost(id);
      await persistHosts(hosts, id);
      // A new pairing of the same computer has a new id. What the phone keeps
      // under the old one is about that computer, and moves to the new id:
      // messages still waiting to go, its defaults, the launch choice.
      for (const old of replaced) await carryOver(old, id);
      connectTo(hosts.find((h) => h.id === id)!);
    },

    switchHost: async (id) => {
      // Asked for another while this one's port was opening, or removed: that wins.
      const turn = ++switchTurn;
      const h = get().hosts.find((x) => x.id === id);
      if (!h || id === get().activeHostId) return;
      await reachable(h);
      if (turn !== switchTurn || !get().hosts.some((x) => x.id === id)) return;
      await persistHosts(get().hosts, id);
      connectTo(h, true);
    },

    setLanTrusted: async (id, trusted, at) => {
      const hosts = get().hosts.map((h) => h.id === id
        ? { ...h, lanTrusted: trusted, lanAt: trusted ? (at !== undefined ? at : h.lan ?? null) : undefined } : h);
      await persistHosts(hosts, get().activeHostId);
      if (get().host?.id === id) { client.disconnect(); dial(get().host!); }
    },

    removeHost: async (id, localOnly = false) => {
      const gone = get().hosts.find((h) => h.id === id);
      if (!gone) return finishRemoval(id);
      if (!localOnly) {
        try {
          // The live socket may be using the confirmed LAN shortcut while the
          // original VPN address is unavailable. Reuse it only for this pairing;
          // call() also guards against a target change while waiting to send.
          const at = addressOf(gone);
          if (get().activeHostId === id && client.status === 'online' && client.peer() === gone.token &&
              at && client.aims(at.host, at.port)) {
            await client.call('device.revoke_self', {});
          } else {
            await callHost(gone, 'device.revoke_self', {});
          }
        }
        catch (e: any) { if (e?.code !== 'unauthorized') throw e; }
      }
      // The selected computer may have changed while revocation was pending.
      if (get().hosts.find((h) => h.id === id)?.token !== gone.token) return;
      // Stop new sends while saving the removal, but retain pending work until
      // the pairing write succeeds. A storage error must leave it retryable.
      outbox.blockHost(id);
      const wasActive = get().activeHostId === id;
      const hosts = get().hosts.filter((h) => h.id !== id);
      const active = wasActive ? (hosts[0]?.id ?? null) : get().activeHostId;
      const byHost = { ...get().defaultsByHost };
      delete byHost[id];                  // its folders and accounts go with it
      // …and so does its board. This is the one thing that drops a machine out
      // of the merged view: unreachable keeps its last answer, unpaired is gone.
      const divan = { ...get().divan };
      delete divan[id];
      try {
        await persistDefaults(byHost);
        pendingRemovals.add(id);
        await persistHosts(hosts, active);
      } catch (e) { pendingRemovals.delete(id); outbox.allowHost(id); throw e; }
      set({ divan, ...withoutBoard(id) });
      forgetPacks(id);
      rememberDevice?.(gone.token, null);
      clearRenderCaches();
      unreach(gone, hosts);
      if (wasActive) connectTo(hosts.find((h) => h.id === active) ?? null);
      await finishRemoval(id);           // after the old connection can no longer write copies
    },

    setDefaults: async (d) => {
      const id = get().activeHostId;
      const defaults = { ...get().defaults, ...d };
      set({ defaults });
      if (!id) return;                    // nothing paired yet: nowhere to file it
      await persistDefaults({ ...get().defaultsByHost, [id]: defaults });
    },

    setPrefs: async (p) => {
      const prefs = { ...get().prefs, ...p };
      const was = activeLang();
      if ('lang' in p) setLangPref(prefs.lang);
      set({ prefs });
      // The computer words its notifications in the language the phone is
      // shown in (`device.prefs`, docs/PROTOCOL.md); an older one ignores it.
      if (activeLang() !== was && get().conn === 'online') {
        void client.call('device.prefs', { lang: activeLang() }).catch(() => {});
      }
      await SecureStore.setItemAsync(PREFS_KEY, JSON.stringify(prefs));
    },

    setDevicePrefs: async (p) => {
      const r = await client.call('device.prefs', p);
      set({ device: { ...(get().device as DeviceInfo), ...r } });
    },

    setPushToken: (t) => {
      set({ pushToken: t });
      if (t && get().conn === 'online') void client.call('device.prefs', { push_token: t }).catch(() => {});
    },

    authenticate: async (reason) => {
      try {
        const available = (await LocalAuthentication.getEnrolledLevelAsync()) > 0;
        set({ authAvailable: available });
        if (!available) return true; // The settings show that this device has no lock configured.
        const r = await LocalAuthentication.authenticateAsync({ promptMessage: reason, cancelLabel: tt('cancel'), disableDeviceFallback: false });
        return r.success;
      } catch { return false; }
    },

    unlock: async () => {
      const ok = await get().authenticate(tt('unlockReason'));
      if (ok) set({ locked: false });
      return ok;
    },

    lock: () => { if (get().authAvailable && get().prefs.faceIdLaunch && get().hosts.length > 0) set({ locked: true }); },

    refreshHost: async () => {
      const info = await client.call('host.info', {});
      set({ hostInfo: info });
    },

    setDefaultCwd: async (cwd) => {
      // The computer keeps it and tells every client (`host.status`), the web
      // panel included; asking again here is for a reply that beats the event.
      await client.call('host.default_cwd', { cwd });
      await get().refreshHost();
    },

    checkUpdate: async (refresh = false) => {
      try {
        const st = await client.call<UpdateStatus>('update.status', { refresh });
        set({ updateStatus: st });
      } catch {
        // An older daemon has no update.status. Saying nothing is right: the
        // screen falls back to showing no version row at all.
      }
    },

    applyUpdate: async () => {
      try {
        const r = await client.call<{ ok: boolean; error?: string }>('update.apply', {});
        // A successful apply ends with the daemon exiting, so there is no
        // point re-reading status here — the socket is about to drop and the
        // reconnect brings back the new commit by itself.
        if (!r.ok) await get().checkUpdate(true);
        return r;
      } catch (e: any) {
        return { ok: false, error: String(e?.message ?? e) };
      }
    },

    refresh: async () => {
      const owner = get().host;
      if (owner?.historyDenied) return;
      if (rosterStale) void get().loadResidents();
      // Every chat in the list, but only the newest page of the archive: sent
      // whole it was 1.4 MB at 1001 archived chats (29 Nov 2026), and the
      // phone stopped reading it part way. The rest comes as it is scrolled.
      const r = await client.call('chat.list', { include_archived: true, archived_limit: ARCHIVE_PAGE });
      if (get().host?.historyDenied || get().host?.token !== owner?.token) return;
      const chats: Record<string, Chat> = {};
      for (const c of r.chats as Chat[]) chats[c.id] = c;
      // A chat open on a screen stays, though the answer holds only the newest
      // page of the archive: an older archived one being read is not gone. One
      // the computer really deleted is dropped when its screen asks for it.
      if (!get().switching) {
        for (const id of screens) if (!chats[id] && get().chats[id]) chats[id] = get().chats[id];
      }
      const archived = (r.chats as Chat[]).filter((c) => c.archived);
      archiveCursor = archived.length ? Math.min(...archived.map((c) => c.updated_at)) : null;
      set({ archiveMore: archived.length >= ARCHIVE_PAGE });
      // Swapping the list and dropping the old computer's per-chat state in one
      // set() is what makes the switch a single frame instead of a flicker.
      const people = r.people ?? NOBODY;
      const agentMarks = r.agent_marks ?? {};
      const projectMarks = r.project_marks ?? {};
      if (get().switching) settleSwitch({ chats, groups: r.groups, people, agentMarks, projectMarks, chatsLoaded: true });
      else set({ chats, groups: r.groups, people, agentMarks, projectMarks, chatsLoaded: true });
      saveListSoon();
    },

    loadMoreArchived: async () => {
      const st = get();
      if (!st.archiveMore || st.archiveLoading || st.conn !== 'online') return;
      const host = st.activeHostId;
      set({ archiveLoading: true });
      try {
        const r = await client.call('chat.archived', { before: archiveCursor, limit: ARCHIVE_PAGE });
        if (get().activeHostId !== host || get().host?.historyDenied) return;
        const page = (r.chats ?? []) as Chat[];
        if (page.length) archiveCursor = Math.min(...page.map((c) => c.updated_at));
        const chats = { ...get().chats };
        // A chat already in hand is the newer copy of it.
        for (const c of page) if (!chats[c.id]) chats[c.id] = c;
        set({ chats, archiveMore: !!r.more && page.length > 0,
              agentMarks: { ...get().agentMarks, ...(r.agent_marks ?? {}) },
              projectMarks: { ...get().projectMarks, ...(r.project_marks ?? {}) } });
      } catch {
        // A computer from before chat.archived sent its whole archive already.
        set({ archiveMore: false });
      } finally {
        set({ archiveLoading: false });
      }
    },

    setShowArchived: (v) => { set({ showArchived: v }); },
    setCompose: (patch) => { set({ compose: { ...get().compose, ...patch } }); },
    setDraft: (project, patch) => {
      set({ drafts: { ...get().drafts, [project]: { ...(get().drafts[project] ?? NO_DRAFT), ...patch } } });
    },

    /** Drop a finished live segment once the chat screen has typed it out. */
    settleLive: (chatId) => {
      const cur = get().live[chatId];
      if (cur?.final) set({ live: { ...get().live, [chatId]: null } });
    },

    loadProjects: async () => {
      const r = await client.call('host.projects', {});
      set({ projects: r.projects, projectsLoaded: true });
      // The computer just listed what it has. A remembered folder that is not
      // on that list is gone — renamed, deleted, or another computer's — and
      // keeping it only means the next chat fails on a path nobody can open.
      const { defaults, hostInfo } = get();
      const known = [...r.projects.map((p: Project) => p.path), ...(hostInfo?.roots ?? [])];
      if (defaults.cwd && known.length && !onThisHost(defaults.cwd, known)) {
        await get().setDefaults({ cwd: null });
      }
    },

    openChat: async (id) => {
      if (get().host?.historyDenied) return;
      const owner = get().host, host = get().activeHostId;
      const epoch = historyEpoch, life = historyLife(id);
      const valid = () => life === historyLives.get(id) && host === get().activeHostId && epoch === historyEpoch && !get().host?.historyDenied && get().host?.token === owner?.token;
      if (!valid()) return;
      // Two callers asking for the same chat at once both read the same
      // since_seq, and the slower answer overwrites the fuller one. Sharing the
      // in-flight request means they cannot disagree about where the chat ends.
      const running = inFlightOpen.get(id);
      if (running) return running;
      const run = (async () => {
        // This phone's own copy first (history.ts): the chat is on screen
        // before the computer has been asked anything, and what is asked is
        // only what was written since.
        await fromDisk(id);
        if (!valid()) return;
        const kept = fromCopy.has(id);
        const list = get().loadedChats[id] ? (get().events[id] || []) : [];
        const from = list.length ? resumeFrom.get(id) : undefined;
        const since = list.length ? (from ?? list[list.length - 1].seq!) : 0;
        if (since && !resumeFrom.has(id)) resumeFrom.set(id, since);
        const owed = resumeFrom.get(id);
        // A cold open is answered from the end of the chat, a screenful of it
        // (the pages above come when they are scrolled to, `loadEarlier`); a
        // reconnect asks forward from where this phone left off, and keeps
        // asking while the computer says there is more. Stopping at the first
        // page would leave a hole that every later event is appended after,
        // and nothing ever goes back for it.
        const ask = async (start: number, pages: number) => {
          const cold = start === 0;
          let at = start;
          let chat: any = null;
          let busy = false;
          let events: RacEvent[] = [];
          let cut = false;
          let more = false;
          for (let page = 0; page < pages; page++) {
            const r = await client.call('chat.get', { chat_id: id, since_seq: at, ...(cold ? { limit: FIRST_PAGE } : {}) });
            if (!valid()) break;
            chat = r.chat;
            busy = !!r.busy;
            const page_events = (r.events as RacEvent[]).filter((e) => (e.seq ?? 0) > at);
            outbox.seen(delivered(page_events));
            if (events.length + page_events.length > WINDOW) cut = true;
            events = [...events, ...page_events].slice(-WINDOW);
            if (cold) cut = !!r.truncated;
            more = !!r.more && page_events.length > 0;
            if (!more) break;
            at = page_events[page_events.length - 1].seq!;
          }
          return { chat, busy, events, cut, more };
        };
        let fresh = since === 0;
        let a = await ask(since, fresh ? 1 : kept ? CATCH_UP_PAGES : Number.POSITIVE_INFINITY);
        // A copy from disk that is pages behind is not walked through to reach
        // today: the chat opens on its tail, as one never seen here would.
        if (kept && a.more) { a = await ask(0, 1); fresh = true; }
        if (!valid()) return;
        const { chat, busy, events } = a;
        // Re-read rather than close over `list`: events that streamed in while
        // the request was in the air are already in the store, and dropping
        // back to the old array would throw them away. On a cold open only
        // the ones past the answer are kept — anything earlier would be a
        // fragment sitting in front of the history that was just fetched.
        const answered = events.length ? (events[events.length - 1].seq ?? 0) : 0;
        const now = get().events[id] || [];
        const keep = fresh ? now.filter((e) => (e.seq ?? 0) > answered) : now;
        const seen = new Set(keep.map((e) => e.seq));
        const joined = [...keep, ...events.filter((e) => !seen.has(e.seq))]
          .sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0));
        // A catch-up that was itself cut leaves a hole above it: only the
        // part after the hole is kept, wherever the reader was.
        if (a.cut) readBack.delete(id);
        const limit = roomFor(id);
        const merged = joined.slice(-limit);
        set({
          chats: { ...get().chats, [id]: chat },
          events: { ...get().events, [id]: merged },
          ...reconciledTurn(id, busy, merged),
          loadedChats: { ...get().loadedChats, [id]: true },
          truncated: { ...get().truncated, [id]: a.cut || joined.length > limit || (!fresh && !!get().truncated[id]) },
        });
        // A message whose live copy went down with a socket is in this page.
        outbox.seen(delivered(events));
        // Caught up — unless the socket went again while this was out.
        if (resumeFrom.get(id) === owed) resumeFrom.delete(id);
        fromCopy.delete(id);
        saveSoon(id);
        rememberChat(id);
      })();
      inFlightOpen.set(id, run);
      try {
        await run;
      } catch (e: any) {
        // The computer does not have this chat any more — deleted here, or on
        // another device, or by this app itself on the way out. Nothing will
        // ever answer for it, so drop it instead of leaving a row in the list
        // and a screen waiting for a transcript. The caller still gets the
        // error; it is the one that knows whether to go back.
        if (valid() && e?.code === 'no_chat') forgetChat(get, set, id);
        throw e;
      } finally {
        if (inFlightOpen.get(id) === run) inFlightOpen.delete(id);
        if (life === historyLives.get(id) && !get().loadedChats[id]) historyLives.delete(id);
        trimChats();
      }
    },

    peekChat: async (id) => { await fromDisk(id).catch(() => false); rememberChat(id); },
    holdChat: (id) => {
      screens.push(id);
      return () => {
        screens.splice(screens.indexOf(id), 1);
        if (screens.includes(id)) return;
        if (inHand === id) inHand = null;
        readBack.delete(id);
      };
    },
    frontChat: (id) => { inHand = id; rememberChat(id); },

    loadEarlier: async (id) => {
      const st = get();
      const held = st.events[id] || [];
      if (!st.truncated[id] || st.earlier[id] || !st.loadedChats[id] || !held.length) return;
      const host = st.activeHostId, life = historyLife(id), epoch = historyEpoch;
      const first = held[0].seq!;
      readBack.add(id);
      set({ earlier: { ...st.earlier, [id]: true } });
      try {
        let r = await client.call('chat.get', { chat_id: id, before_seq: first, limit: BACK_PAGE });
        let above = !!r.truncated;
        // A computer from before `before_seq` ignores it and answers with the
        // tail again. A longer tail is all it can give: ask for the one a cold
        // open always got, and that is as far up as this phone can reach.
        if ((r.events as RacEvent[]).some((e) => (e.seq ?? 0) >= first)) {
          r = await client.call('chat.get', { chat_id: id, since_seq: 0, limit: LEGACY_TAIL });
          above = false;
        }
        if (life !== historyLives.get(id) || epoch !== historyEpoch || get().activeHostId !== host || !get().loadedChats[id]) return;
        // The chat reopened on its tail while this was out: the page belongs
        // above a list that is no longer the one on screen.
        if ((get().events[id] || [])[0]?.seq !== first) return;
        const { events, older } = prepend(get().events[id] || [], r.events as RacEvent[]);
        set({
          // Nothing is let go to make room (WINDOW, history.ts).
          events: { ...get().events, [id]: events },
          // Nothing above came back: that was the top.
          truncated: { ...get().truncated, [id]: above && older > 0 },
        });
        if (older) saveSoon(id);
      } finally {
        if (epoch === historyEpoch && life === historyLives.get(id) && get().earlier[id]) { const earlier = { ...get().earlier }; delete earlier[id]; set({ earlier }); }
      }
    },

    createChat: async (d) => {
      const chat = await client.call<Chat>('chat.create', d);
      // A chat just made has no history, so its screen has nothing to wait
      // for: drawn empty at once rather than on the skeleton until a chat.get
      // that can only say so (29 Nov 2026: two to three seconds after a
      // reconnect). The screen still asks, and anything live is kept.
      const st = get();
      set({
        chats: { ...st.chats, [chat.id]: chat },
        ...(st.loadedChats[chat.id] ? {} : {
          events: { ...st.events, [chat.id]: st.events[chat.id] ?? [] },
          loadedChats: { ...st.loadedChats, [chat.id]: true },
        }),
      });
      rememberChat(chat.id);
      return chat;
    },

    updateChat: async (id, fields) => {
      const chat = await client.call<Chat>('chat.update', { chat_id: id, ...fields });
      set({ chats: { ...get().chats, [id]: chat } });
    },

    deleteChat: async (id) => {
      await client.call('chat.delete', { chat_id: id });
      forgetChat(get, set, id);
    },

    send: async (id, text, attachments) => {
      const host = get().activeHostId;
      if (!host) throw new Error(tt('wsNotConnected'));
      await outbox.add(host, id, text, (attachments ?? []) as any);
    },

    outbox: [],
    outboxRecovered: false,
    outboxError: null,
    dismissOutboxWarning: async () => {
      await OUTBOX_STORAGE.dismissRecovery?.();
      set({ outboxRecovered: false, outboxError: null });
    },
    pendingSends: async (host) => {
      await outbox.load();
      return outbox.items.filter((m) => m.host === host && m.state !== 'sent').length;
    },
    retrySend: (clientId) => outbox.retry(clientId),
    discardSend: (clientId) => outbox.discard(clientId),

    interrupt: async (id) => { await client.call('chat.interrupt', { chat_id: id }); },

    markSeen: async (id) => { await client.call('chat.seen', { chat_id: id }); },

    respond: async (id, requestId, decision, response) => {
      await client.call('approval.respond', { chat_id: id, request_id: requestId, decision, ...(decision === 'allow' && response ? { response } : {}) });
    },

    uploadAttachment: async (chatId, uri, name, voice = false) => {
      const h = get().host;
      if (!h) throw new Error(tt('wsNotConnected'));
      const form = new FormData();
      form.append('chat_id', chatId);
      form.append('file', { uri, name, type: guessMime(name) } as any);
      const at = await reach(h);
      const res = await fetch(`${httpBase(at.host, at.port)}/upload${voice ? '?voice=1' : ''}`, {
        method: 'POST', headers: { Authorization: `Bearer ${h.token}` }, body: form,
      });
      if (!res.ok) throw new Error((await res.json().catch(() => ({})))?.detail || `${tt('uploadFailed')} (${res.status})`);
      const att = (await res.json()) as Attachment;
      return { ...att, localUri: uri };
    },

    listAgents: async (accountId, cwd, provider) => {
      const r = await client.call<{ agents: Agent[] }>('agent.list',
        { account_id: accountId ?? null, cwd: cwd ?? null, ...(provider ? { provider } : {}) });
      return r.agents ?? [];
    },

    loadAgents: async (accountId, cwd, provider) => {
      const r = await client.call<{ agents: Agent[] }>('agent.list',
        { account_id: accountId ?? null, cwd: cwd ?? null, ...(provider ? { provider } : {}) });
      set({ agents: r.agents, agentsLoaded: true });
    },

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

    loadUstabasi: async () => {
      const host = get().activeHostId;
      try {
        const snap = await client.call<UstabasiSnapshot>('ustabasi.list', {});
        set({ ustabasi: { available: !!snap?.available, tickets: snap?.tickets ?? [], queue: snap?.queue ?? {} },
              ustabasiError: null, ustabasiOld: false });
      } catch (e: any) {
        if (get().activeHostId !== host) return;   // the computer chosen since has its own answer
        // Three different silences, and the wall says which: a daemon that
        // predates the two requests, a queue that would not open, and a
        // connection that went away mid-poll (which is already on screen).
        set({ ustabasiError: e?.message ?? null, ustabasiOld: oldHost(e) });
      }
    },

    loadResidents: async () => {
      if (rosterInFlight) { rosterQueued = true; return rosterInFlight; }
      clearRosterRetry();
      const run = (async () => {
        const host = get().activeHostId;
        // A daemon from before resident agents, or before looks, says no to
        // that one request; the roster or its pictures stay empty, nothing else.
        const [list, looks] = await Promise.allSettled([
          client.call<{ residents: Resident[] }>('resident.list', {}),
          client.call<AgentLooks>('agent.looks', {}),
        ]);
        if (get().activeHostId !== host) return;
        if (list.status === 'fulfilled') {
          rosterFrom = host;
          rosterStale = false;
          rosterRetryStep = 0;
          clearRosterRetry();
        } else if (oldHost(list.reason)) {
          rosterStale = false;
          rosterRetryStep = 0;
          clearRosterRetry();
        } else {
          rosterStale = true;
          if (get().conn === 'online' && !rosterTimer) {
            const delay = ROSTER_RETRY_MS[Math.min(rosterRetryStep++, ROSTER_RETRY_MS.length - 1)];
            rosterTimer = setTimeout(() => {
              rosterTimer = null;
              if (get().activeHostId === host && get().conn === 'online') void get().loadResidents();
            }, delay);
            (rosterTimer as any).unref?.();
          }
        }
        set({
          ...(list.status === 'fulfilled' ? { residents: list.value?.residents ?? [] } : {}),
          // The same version is the same pictures: keep the object, so nothing
          // that draws them is asked to again.
          looks: looks.status === 'fulfilled'
            ? (get().looks?.version === looks.value?.version ? get().looks : looks.value ?? null)
            : (oldHost(looks.reason) ? null : get().looks),
        });
        saveListSoon();
      })().finally(() => {
        rosterInFlight = null;
        if (rosterQueued) {
          rosterQueued = false;
          if (get().conn === 'online') void get().loadResidents();
        }
      });
      rosterInFlight = run;
      return run;
    },

    residentHome: async (agentId) => {
      const known = get().residents.find((r) => r.agent_id === agentId)?.home_chat_id;
      if (known) return known;
      const r = await client.call<{ chat_id: string }>('resident.home', { agent_id: agentId });
      void get().loadResidents();
      return r.chat_id;
    },

    agentCall: (type, data) => client.call(type, data),

    loadDivan: async (only) => {
      const targets = get().hosts.filter((h) => !only || h.id === only);
      // Every machine at once, and each on its own clock: one that is asleep
      // must not hold up the view, so nothing here awaits another host's turn.
      await Promise.all(targets.map(async (h) => {
        // A poll that is still out is the answer to this one. Without this, a
        // foreground while a timer's requests are in flight is two requests per
        // machine, and a machine that always times out never stops being asked.
        const era = polls.start(h.id);
        if (era == null) return;
        // …and an answer from before something was written to this board is not
        // an answer about now: it comes back without the card that was just
        // filed on it, and drawing it would take that card off the board again.
        const put = (d: HostDivan) => {
          if (!polls.keep(h.id, era)) return;
          set((st) => ({ divan: { ...st.divan, [h.id]: d } }));
        };
        try {
          const active = isActive(h);
          // The live socket for the computer the phone is on, and a socket of
          // its own for each of the others — the same way a sign-in is read off
          // a second machine (`callOnce`). A second socket to the computer that
          // already has one would be a second session for no reason.
          if (active && get().conn !== 'online') throw new Error(tt('wsNotConnected'));
          const snap = active
            ? await client.call<DivanSnapshot>('divan.snapshot', {}, DIVAN_TIMEOUT_MS)
            : await reach(h).then((at) => callOnce<DivanSnapshot>(at.host, at.port, h.token, 'divan.snapshot', {}, DIVAN_TIMEOUT_MS));
          put(answered(snap, Date.now() / 1000));
        } catch (e: any) {
          // The last answer stays, and `silent` is where that rule lives — the
          // one the merged view is built on, so it is checked where the merge is
          // rather than written out again here.
          put(silent(get().divan[h.id], e?.message ?? null, oldHost(e)));
        } finally {
          polls.done(h.id);
        }
      }));
    },

    loadBoard: async (host) => {
      const era = boardPolls.start(host);
      if (era == null) return;              // the one that is out is the answer
      const put = (next: (had: HostBoard) => HostBoard) => {
        if (!boardPolls.keep(host, era)) return;      // from before something written since
        set((st) => {
          const had = st.boards[host] ?? NO_BOARD;
          const now = next(had);
          // An unchanged board is asked about every four seconds and draws nothing.
          return now.snap === had.snap && now.error === had.error ? {} : { boards: { ...st.boards, [host]: now } };
        });
      };
      try {
        const rev = get().boards[host]?.snap?.rev;
        const got = await onHost<BoardSnapshot | BoardSame>(host, 'board.snapshot', rev == null ? {} : { since: rev });
        put((had) => ({ snap: tookBoard(had.snap, got), error: null }));
      } catch (e: any) {
        put((had) => ({ ...had, error: errText(e?.code, e?.message) }));
      } finally { boardPolls.done(host); }
    },

    setBoardAt: (boardAt) => set({ boardAt }),

    loadBoardItem: async (host, id) => {
      const mine = (o: OpenBoardItem | null): o is OpenBoardItem => !!o && o.id === id && o.host === host;
      if (!mine(get().boardItem)) set({ boardItem: { host, id, detail: null, error: null, gone: false } });
      const key = `${host}:${id}`;
      const era = itemPolls.start(key);
      if (era == null) return;
      const put = (patch: Partial<OpenBoardItem>) => {
        if (!itemPolls.keep(key, era)) return;
        set((st) => {
          const had = st.boardItem;
          if (!mine(had) || (Object.keys(patch) as (keyof OpenBoardItem)[]).every((k) => patch[k] === had[k])) return {};
          return { boardItem: { ...had, ...patch } };
        });
      };
      try {
        const got = await onHost<BoardItemDetail>(host, 'board.item.get', { item_id: id });
        // The same answer is the same object, so it is not drawn again.
        const had = get().boardItem?.detail;
        put({ detail: JSON.stringify(had) === JSON.stringify(got) ? had : got, error: null, gone: false });
      } catch (e: any) {
        put({ error: errText(e?.code, e?.message), gone: e?.code === 'no_such_item' });
      } finally { itemPolls.done(key); }
    },

    writeBoard: async (host, type, data, timeoutMs) => {
      const got = await onHost<any>(host, type, data, timeoutMs);
      // Whatever was asked before this write is about a board that is gone.
      boardPolls.wrote(host);
      const item: BoardItem | undefined = got?.item;
      const id = item?.id ?? String(data.item_id ?? '');
      itemPolls.wrote(`${host}:${id}`);
      if (item) set((st) => {
        const had = st.boards[host];
        const open = st.boardItem;
        return {
          ...(had?.snap ? { boards: { ...st.boards, [host]: { ...had, snap: withItem(had.snap, item) } } } : {}),
          ...(open?.detail && open.host === host && open.id === item.id
            ? { boardItem: { ...open, detail: { ...open.detail, item } } } : {}),
        };
      });
      const open = get().boardItem;
      await Promise.all([get().loadBoard(host), open?.host === host && open.id === id ? get().loadBoardItem(host, id) : null]);
      return got;
    },

    readRun: async (id, cursor) => {
      return await client.call<RunPage>('ustabasi.run', { id, ...(cursor ? { cursor } : {}) });
    },

    ticketReport: async (id) => client.call<TicketReport>('ustabasi.report', { id }),

    queueNotices: async (after) => client.call('ustabasi.notifications', { after }),

    loadCard: async ({ card, host }) => {
      const had = get().openCard;
      const mine = (o: Open | null) => !!o && o.id === card && o.host === host;
      // Another card than the one that was open is a different run and a
      // different brief; nothing of the last one is carried over.
      if (!mine(had)) set({ openCard: opening(card, host) });
      // A read that is still out for this card is the answer to this one.
      // Without it, a foreground while a request is in flight is two requests
      // for one page, and a machine that always times out never stops being
      // asked.
      const key = `${host}:${card}`;
      if (cardPoll === key) return;
      cardPoll = key;
      try {
        const open = get().openCard!;
        const got = await onHost<DivanCardDetail>(host, 'divan.card.get',
          { card_id: card, ...(open.cursor ? { cursor: open.cursor } : {}) });
        set((st) => (mine(st.openCard) ? { openCard: took(st.openCard!, got, Date.now() / 1000) } : {}));
      } catch (e: any) {
        set((st) => (mine(st.openCard)
          ? { openCard: missed(st.openCard!, e?.message ?? null, oldHost(e)) } : {}));
      } finally {
        if (cardPoll === key) cardPoll = null;
      }
    },

    sayCard: async (to, text) => {
      const open = get().openCard;
      if (!open) return;
      // Where in the log it was said. The run's own file has no clock in it, so
      // a sentence's place among its steps is not something that can be worked
      // out later — it is what the screen knows at the moment it is sent.
      const mine: Say = { id: `say-${Date.now()}`, at: Date.now() / 1000, text,
                          after: open.turns.length };
      const put = (list: (said: Say[]) => Say[]) =>
        set((st) => (st.openCard ? { openCard: { ...st.openCard, said: list(st.openCard.said) } } : {}));
      put((said) => [...said, mine]);
      try {
        await get().answerCard(to, text);
      } catch (e) {
        // A sentence the machine never took is not in the log, whatever the
        // screen said for a second.
        put((said) => said.filter((s) => s.id !== mine.id));
        throw e;
      }
    },

    answerCard: async (what, text) => {
      await onHost(what.host, 'ustabasi.note', { id: what.ticket, text });
      // The note re-opens the ticket on that computer, so its board is stale the
      // moment this returns — and the whole point of the screen the answer came
      // from is that the card stops waiting once it has been answered. Only the
      // machine that was written to: asking the other three would be three
      // requests about a thing that did not change. A poll already out is
      // about the board before the note (`wrote`): its answer is not drawn,
      // and the read after the write goes out beside it.
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    handCard: async (what, executor) => {
      await onHost(what.host, 'divan.card.executor', { card_id: what.card, executor });
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    openItem: async (what, d) => {
      await onHost(what.host, 'divan.project.open', {
        project_id: what.project, item_id: what.item,
        ...(d.set ? { set: d.set } : {}),
        ...(d.comment != null ? { comment: d.comment, who: 'you' } : {}),
      });
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    setAdminsOnly: async (what, adminsOnly) => {
      await onHost(what.host, 'divan.project.update', { project_id: what.project, admins_only: adminsOnly });
      polls.wrote(what.host);
      await get().loadDivan(what.host);
    },

    moveCard: async (what) => {
      // Position omitted rather than sent as null: no position means the bottom
      // of the column it is arriving in, which is what the daemon's own `move`
      // reads an absent one as.
      const at = what.position == null ? {} : { position: what.position };
      const r = await onHost(what.host, 'divan.card.move',
                             { card_id: what.card, column: what.column, ...at }) as Moved;
      polls.wrote(what.host);
      await get().loadDivan(what.host);
      return { error: r?.error || '' };
    },

    createCard: async ({ host, card }) => {
      const made = await onHost<DivanCard>(host, 'divan.card.create', card);
      // The second half of filing, and the whole of "it appears on the board
      // without a refresh". The board is merged out of the last answer each
      // machine gave and the next one is a minute away, so it is told rather
      // than asked: the row that came back is the row that snapshot will carry
      // (`compose.filed`), and `wrote` is what stops a poll that went out
      // before the card from taking it off the board again.
      polls.wrote(host);
      set((st) => ({ divan: filed(st.divan, host, made) }));
      // …and the ordinary read after it, for whatever else that machine has
      // done. Best effort and only that machine: the board is already right
      // without it, and a quiet one's read runs to the timeout.
      void get().loadDivan(host);
      return made;
    },

    noteTicket: async (id, text) => {
      const r = await client.call<{ ok?: boolean; message?: string }>('ustabasi.note', { id, text });
      // The note re-queues the ticket on the computer, so the wall is stale the
      // moment this returns — and the whole point of the screen is that the red
      // goes away when it has been answered.
      await get().loadUstabasi();
      return r?.message || '';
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

    createGroup: async (name) => {
      const g = await client.call<Group>('group.create', { name });
      // The computer tells every socket about the new list (`groups.changed`)
      // before it answers, so the group is usually in hand already.
      set({ groups: get().groups.some((x) => x.id === g.id) ? get().groups : [...get().groups, g] });
      return g;
    },

    renameGroup: async (id, name) => {
      await client.call('group.rename', { group_id: id, name });
      set({ groups: get().groups.map((g) => (g.id === id ? { ...g, name } : g)) });
    },

    deleteGroup: async (id) => {
      await client.call('group.delete', { group_id: id });
      set({ groups: get().groups.filter((g) => g.id !== id) });
      await get().refresh();
    },
  };
});

// The language the computer in use names for a phone whose person picked none
// follows the computer: another computer, or none, and it goes with it.
// The push text follows what the phone then shows.
useStore.subscribe((s, prev) => {
  if (s.activeHostId !== prev.activeHostId) setPackHost(s.activeHostId);
  if (s.hosts !== prev.hosts) {
    for (const old of prev.hosts) if (!s.hosts.some((h) => h.token === old.token)) rememberDevice?.(old.token, null);
    for (const h of s.hosts) if (!h.link) rememberDevice?.(h.token, h.device_id);
  }
  if (s.hostInfo === prev.hostInfo) return;
  const shown = activeLang();
  setComputerLang(s.hostInfo?.default_lang);
  if (activeLang() !== shown && client.status === 'online') void client.call('device.prefs', { lang: activeLang() }).catch(() => {});
});

function guessMime(name: string) {
  const ext = name.split('.').pop()?.toLowerCase();
  return ({ png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', heic: 'image/heic', pdf: 'application/pdf' } as Record<string, string>)[ext ?? ''] || 'application/octet-stream';
}

export interface TimelineItem {
  key: string;
  kind: 'user' | 'assistant' | 'tool' | 'tools' | 'approval' | 'done' | 'error' | 'switch' | 'learned' | 'handover';
  data: any;
  legacy?: 'active' | 'pending' | 'blocked' | 'done';
  result?: any;
  decision?: string | null;
  /** Why an `expired` approval expired: 'timeout', or 'restart' when the daemon dropped it. */
  why?: string | null;
  /** How a handover ended (`handover.closed`): done, cancelled, timeout or
   *  dropped; null while it is still waiting on the person. */
  closed?: string | null;
  /** When the event was written, in seconds: a shared key's hour runs from it. */
  ts?: number;
}

export function buildTimeline(events: RacEvent[]): TimelineItem[] {
  const items: TimelineItem[] = [];
  const toolIdx = new Map<string, number>();
  const userIdx = new Map<number, number>();
  const apprIdx = new Map<string, number>();
  const handIdx = new Map<string, number>();
  // The legacy messages not done yet, in order. Only these are looked at on
  // each event: going through every item for every event made the work grow
  // with the square of the history held, and a long chat stopped answering.
  let open: TimelineItem[] = [];
  function legacyBoundary(event: string, data: any) {
    if (!open.length) return;
    settleLegacy(event, data);
    open = open.filter((item) => item.legacy !== 'done');
  }
  function settleLegacy(event: string, data: any) {
    if (event === 'pool.exhausted' || event === 'message.user' && data?.delivery_state == null && !data?.queued) {
      for (const item of open) if (event === 'pool.exhausted' || item.legacy !== 'active') {
        item.legacy = 'done';
        item.data = { ...item.data, queued: false, held: false };
      }
    }
    const active = open.some((item) => item.legacy === 'active');
    const terminal = event === 'turn.done' || event === 'turn.error';
    const pending = active ? undefined : open.find((item) => item.legacy === 'pending');
    const starts = !active && (event === 'turn.started' || (event === 'message.assistant' && !data?.origin && !!pending &&
      items.slice(items.indexOf(pending) + 1).some((item) => item.kind === 'done' || item.kind === 'error')));
    if (!terminal && !starts) return;
    let consumed = false;
    for (const item of open) {
      if (item.legacy === 'done') continue;
      // A silent or truncated preceding turn has no active user bubble. Its
      // completion only unblocks the first arrival; it did not process it.
      if (item.legacy === 'blocked' && data?.stop_reason !== 'interrupted') {
        consumed = true;
        if (terminal) item.legacy = 'pending';
        continue;
      }
      if (terminal && data?.stop_reason === 'interrupted' || terminal && item.legacy === 'active' ||
          !active && !consumed && item.legacy === 'pending') {
        consumed = true;
        item.legacy = terminal ? 'done' : 'active';
        item.data = { ...item.data, queued: false, held: false };
      }
    }
  }
  for (const ev of events) {
    if (['message.delivery', 'turn.done', 'turn.error'].includes(ev.event) && Array.isArray(ev.data?.deliveries)) {
      for (const row of ev.data.deliveries) {
        const i = userIdx.get(row.seq);
        if (i == null) continue;
        const item = items[i];
        if (item.legacy) open = open.filter((o) => o !== item);
        items[i] = { ...item, legacy: undefined, data: { ...item.data, delivery_state: row.state,
          queued: row.state === 'pending' || row.state === 'held', held: row.state === 'held' } };
      }
    }
    legacyBoundary(ev.event, ev.data);
    switch (ev.event) {
      case 'message.transcribed': {
        const index = userIdx.get(ev.data.seq);
        if (index != null) {
          const item = items[index];
          // Only a subsequent delivery event can put this note in the agent's queue.
          items[index] = { ...item, data: { ...item.data, text: ev.data.text, attachments: ev.data.attachments, queued: false } };
        }
        break;
      }
      case 'message.user': {
        if (ev.seq != null) userIdx.set(ev.seq, items.length);
        const queued = ev.data?.delivery_state == null ? !!ev.data?.queued :
          ev.data?.queued !== false && (ev.data?.delivery_state === 'pending' || ev.data?.delivery_state === 'held');
        const held = ev.data?.delivery_state == null ? Boolean(ev.data?.held && queued) :
          queued && ev.data?.delivery_state === 'held';
        items.push({ key: `u${ev.seq}`, kind: 'user',
          legacy: ev.data?.delivery_state == null ? (!ev.data?.queued ? 'active' : ev.data?.held ||
            open.length ? 'pending' : 'blocked') : undefined,
          data: { ...ev.data, queued, held } });
        if (items[items.length - 1].legacy) open.push(items[items.length - 1]);
        break;
      }
      case 'message.assistant': items.push({ key: `a${ev.seq}`, kind: 'assistant', data: ev.data, ts: ev.ts }); break;
      case 'tool.use': toolIdx.set(ev.data.id, items.length); items.push({ key: `t${ev.seq}`, kind: 'tool', data: ev.data }); break;
      case 'tool.result': { const i = toolIdx.get(ev.data.id); if (i != null) items[i] = { ...items[i], result: ev.data }; break; }
      case 'approval.request': {
        // The tool card for this call arrives just before its approval; show the decision above it.
        const last = items[items.length - 1];
        const pos = last && last.kind === 'tool' && !last.result && last.data.tool === ev.data.tool ? items.length - 1 : items.length;
        items.splice(pos, 0, { key: `p${ev.seq}`, kind: 'approval', data: ev.data, decision: null });
        apprIdx.set(ev.data.request_id, pos);
        if (pos === items.length - 2) toolIdx.set(last.data.id, items.length - 1);
        break;
      }
      case 'approval.resolved': { const i = apprIdx.get(ev.data.request_id); if (i != null) items[i] = { ...items[i], decision: ev.data.decision, why: ev.data.why ?? null }; break; }
      // An agent waiting on the person's hands in its browser (`divan
      // handover`): a card where it asked, collapsed to a line once it ended.
      case 'handover.open':
        handIdx.set(ev.data?.handover_id, items.length);
        items.push({ key: `ho${ev.seq}`, kind: 'handover', data: ev.data, closed: null, ts: ev.ts });
        break;
      case 'handover.closed': {
        const i = handIdx.get(ev.data?.handover_id);
        if (i != null) items[i] = { ...items[i], closed: ev.data?.state || 'cancelled' };
        break;
      }
      case 'turn.done': items.push({ key: `d${ev.seq}`, kind: 'done', data: ev.data }); break;
      case 'turn.error': items.push({ key: `e${ev.seq}`, kind: 'error', data: ev.data }); break;
      // The pool moved this chat to another sign-in, or found it had nowhere
      // to move it to. Either way the reader is owed a line saying so: the
      // answer that follows comes from a session that was handed a summary.
      case 'account.switched': items.push({ key: `s${ev.seq}`, kind: 'switch', data: ev.data }); break;
      case 'pool.exhausted': items.push({ key: `x${ev.seq}`, kind: 'switch', data: { ...ev.data, to: null } }); break;
      // Hermes's review after a turn, shown only when it changed something.
      case 'hermes.review': if (ev.data?.actions?.length) items.push({ key: `h${ev.seq}`, kind: 'learned', data: ev.data }); break;
    }
    if (ev.data?._clientTurnStarted) legacyBoundary('turn.started', {});
  }
  return groupTools(items);
}

/** Fold every run of tool calls into one line, as the web panel does
 *  (web/src/lib/steps.ts): between two things the agent said, the calls are
 *  one "Ran 5 commands" row, and the cards are behind its chevron. A running
 *  call folds too; the working row under the transcript says the turn is
 *  live. Approvals and handovers break a run, and a widget call is an answer
 *  drawn as its card (src/widgets.ts), so it is never folded. */
function groupTools(items: TimelineItem[]): TimelineItem[] {
  const out: TimelineItem[] = [];
  let run: TimelineItem[] = [];
  const flush = () => {
    if (run.length) out.push({ key: `g${run[0].key}`, kind: 'tools', data: run });
    run = [];
  };
  for (const it of items) {
    if (it.kind === 'tool' && !widgetOf(it.data.tool, it.data.input, !!it.result && !it.result.is_error)) { run.push(it); continue; }
    flush();
    out.push(it);
  }
  flush();
  return out;
}

/** Translation hook: re-renders when the language setting, the phone's
 *  language or a language pack changes (i18n.ts). */
export function useT() {
  const v = useSyncExternalStore(onLang, langVersionNow, langVersionNow);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useCallback((key: Key, params?: Record<string, string | number>) => tt(key, params), [v]);
}

/** One picture of an agent's look on the active computer, as an <Image>
 *  source: the token rides in a header, never in the address (PROTOCOL.md,
 *  HTTP: agent art), and the list's version is in the address, so a pack
 *  changed on the computer is a new address for the image cache. */
export function agentArt(name: string | undefined): { uri: string; headers: Record<string, string> } | null {
  const st = useStore.getState();
  const h = st.host;
  const at = h && addressOf(h);
  if (!h || !at || !name || !st.looks) return null;
  const q = `name=${encodeURIComponent(name)}&v=${encodeURIComponent(st.looks.version)}`;
  return { uri: `${httpBase(at.host, at.port)}/agent-art?${q}`, headers: { Authorization: `Bearer ${h.token}` } };
}

/** Absolute, authenticated URL for a file that lives on the active computer. */
export function fileUrl(path: string): string | null {
  const h = useStore.getState().host;
  const at = h && addressOf(h);
  if (!h || !at) return null;
  return `${httpBase(at.host, at.port)}/files?path=${encodeURIComponent(path)}&token=${encodeURIComponent(h.token)}`;
}
