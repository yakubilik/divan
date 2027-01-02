import { create } from 'zustand';
import * as SecureStore from 'expo-secure-store';
import * as LocalAuthentication from 'expo-local-authentication';
import { useCallback, useSyncExternalStore } from 'react';
import { callOnce, client, httpBase, type ConnStatus } from './ws';
import { addressOf, onSuspendLinks, reach, ready as reachable, sameComputer, unreach, callHost } from './reach';
import { activeLang, langVersionNow, onLang, setComputerLang, setLangPref, t as tt, type Key, type LangPref } from './i18n';
import { dismissChatNotifications } from './push';
import type { AccountSharing, Agent, AgentLooks, BoardItem, Catalog, Chat, CliAccount, DivanCard, DivanColumn, DivanExecutor, LimitWindow, PoolAccount, PoolSettings, UpdateStatus, Provider, Defaults, Group, HostConfig, HostInfo, LoginDone, LoginPrompt, Project, RacEvent, QueueNotice, Resident, RunPage, TicketReport, ToolStatus, UstabasiSnapshot } from './protocol';
import { DIVAN_TIMEOUT_MS, type HostDivan } from './divan';
import type { Doors, HostBoard, OpenBoardItem } from './board';
import type { Open } from './card';
import type { ComposeDraft, Filing } from './compose';
import { Outbox, type OutMsg } from './outbox';
import { OUTBOX_STORAGE } from './outbox-storage';
import { clearExternalFiles } from './open-file';
import { clearRenderCaches } from './render-cache';
import { launchHostId } from './launch';
import { forgetPacks, setPackHost, setPacks, type Pack } from './lang';
import { rememberDevice } from './ws';
import { brandVersion, setBrand, type BrandAnswer } from './brand';
import { ACTIVE_KEY, createHostDisk, DEFAULTS_KEY, DOORS_KEY, history, HOSTS_KEY, loadJSON, PREFS_KEY } from './store-disk';
import { createBoardActions } from './store-boards';
import { createAccountActions } from './store-accounts';
import { createChatActions } from './store-chats';

/** How a chat row draws the agent it runs as. */
/** `image` (a data URI) is the agent's own picture, drawn in place of its glyph. */
export type AgentMark = { glyph: string; color: string; label: string; image?: string };
/** How a chat row draws the product it is filed under: its picture, as a data URI. */
export type ProjectMark = { image: string; label: string };

export interface LiveText { segment: number; text: string; final?: boolean }
export interface TurnProgress { output_tokens: number; open_tools: number }
/** How long until a linked computer's local port is asked for again. */
const REDIAL_MS = 5000;
export interface StoredHost extends HostConfig {
  id: string; historyDenied?: boolean;
  /** The local-network address the LAN shortcut was turned on for. The
   *  consent covers that address only: another one is asked about again. */
  lanAt?: string | null;
}
export type RemovedHost = { id: string; removed: true };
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

export interface State {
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
  /** Handed back rather than stored: the new-chat sheet asks for the account
   *  and folder it is about without keeping a separate copy in state. */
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

/** The account the Agents tab works in. Unset means "whatever new chats use";
 *  null is a real answer meaning the computer's own account. Listing, opening
 *  and installing all have to agree, or the tab shows agents a chat cannot
 *  find. */
export function agentAccountOf(d: Defaults): string | null {
  return d.agentAccountId !== undefined ? d.agentAccountId : (d.byProvider?.claude?.account_id ?? null);
}
export const NOBODY: { names: string[]; me: string | null } = { names: [], me: null };
const PREFS: Prefs = { faceIdLaunch: true, faceIdBypass: true, chatView: 'grouped' };

export const useStore = create<State>((set, get) => {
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

  const { pendingRemovals, storedHosts, finishRemoval, persistDefaults, carryOver } =
    createHostDisk({ set, get, secure: SecureStore, outbox, defaultsFor });

  // Where every chat in hand stood when the socket went (see resumeFrom).
  let linked = false;
  unsubs.push(client.onLink((s) => {
    // Every socket that comes up is a chance for what is waiting to go, and
    // every one that goes starts the clock on giving up (outbox.ts).
    outbox.link(s === 'online');
    if (s === 'online') { linked = true; return; }
    if (!linked) return;
    linked = false;
    chatState.noteSocketDropped();
  }));

  unsubs.push(client.onStatus((conn) => {
    set({ conn });
    // Answering again is the end of the restart, whatever the last event said.
    // The daemon that announced it is not the one on the other end now.
    if (conn === 'online') { set({ restarting: null, linkGen: get().linkGen + 1 }); void afterConnect(); return; }
    chatState.clearRosterRetry();
    // The new computer answered with a refusal or is unreachable: keeping the
    // previous one's chats on screen would be a lie, so end the switch empty.
    if (get().switching && (conn === 'offline' || conn === 'unauthorized')) settleSwitch({ chats: {}, groups: [], people: NOBODY });
    // A computer that refuses this phone: the list drawn from this phone's
    // copy of it is not this phone's to show any more.
    if (conn === 'unauthorized' && get().host) {
      chatState.bumpHistoryEpoch();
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
      resumeLoginWatch();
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
    chatState.flushBeforeEvent(ev.event);
    const s = get();
    if (s.host?.historyDenied) return;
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
      case 'update.available': set({ updateStatus: { ...(get().updateStatus ?? {} as UpdateStatus), ...ev.data } }); return;
      case 'update.applied': return;   // the socket is about to drop; the reconnect tells the truth
    }
    if (handleAccountEvent(ev)) return;
    chatState.handleEvent(ev);
  }));

  /** Per-computer fields forgotten whenever the phone changes computer. */
  const NO_COMPUTER = {
    hostInfo: null, catalog: null, device: null, projects: [], accounts: [], accountSharing: null,
    chatsLoaded: false, accountsLoaded: false, projectsLoaded: false,
    loginPrompt: null, loginDone: null, loginBusy: false, loginSubmitting: false,
    limits: {}, pool: null, poolAccounts: [], agentActivity: {}, updateStatus: null, restarting: null,
    ustabasi: null, ustabasiError: null, ustabasiOld: false, residents: [], looks: null,
  } satisfies Partial<State>;

  function wipe() {
    // What was waiting to be written is the outgoing computer's: written now,
    // while its chats are still in hand.
    void history.flush();
    chatState.wipe();
  }

  /** Everything that belongs to one computer and must not outlive it. */
  const perHost = () => {
    wipe();
    return {
      ...NO_COMPUTER,
      chats: {}, groups: [], people: NOBODY, agentMarks: {}, projectMarks: {},
      events: {}, live: {}, busy: {}, loadedChats: {}, truncated: {}, earlier: {},
      progress: {}, thinking: {},
    };
  };

  /** Wipe what the outgoing computer left behind and clear the switching flag. */
  function settleSwitch(extra: Partial<State> = {}) {
    wipe();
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

  function connectTo(h: StoredHost | null, keepList = false) {
    chatState.resetForConnect();
    client.disconnect();
    endLoginWatch();
    if (keepList) {
      // Hold on to `chats`/`groups` — they are what is on screen — and drop
      // everything else now, since no screen draws it without a live computer.
      set({ ...NO_COMPUTER, switching: true });
    } else {
      set({ ...perHost(), switching: false });
    }
    if (h) {
      dial(h);
      void chatState.listFromDisk(h.id);
    }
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

  const { learnDoor, askDoors, withoutBoard, actions: boardActions } = createBoardActions({
    set, get, client, onHost, isActive,
    saveDoors: (boardDoors) => { void SecureStore.setItemAsync(DOORS_KEY, JSON.stringify(boardDoors)).catch(() => {}); },
  });
  const { endLoginWatch, resumeLoginWatch, handleEvent: handleAccountEvent, actions: accountActions } =
    createAccountActions({ set, get, client });
  const chatState = createChatActions({
    set, get, client, httpBase, outbox, outboxStorage: OUTBOX_STORAGE,
    dismissChatNotifications, settleSwitch,
  });

  return {
    ...NO_COMPUTER,
    ...boardActions,
    ...accountActions,
    ...chatState.actions,
    ready: false, hosts: [], activeHostId: null, host: null, conn: 'idle', linkGen: 0, switching: false,
    defaults: DEFAULTS, defaultsByHost: {}, prefs: PREFS, locked: false, authAvailable: false, pushToken: null,

    init: async () => {
      try { clearExternalFiles(); } catch (e) { console.warn('external files: cleanup failed', e); }
      void history.prune();
      const saved = await loadJSON<(StoredHost | RemovedHost)[]>(SecureStore, HOSTS_KEY, []);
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
      const prefs = await loadJSON(SecureStore, PREFS_KEY, PREFS);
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
      const stored = await loadJSON<any>(SecureStore, DEFAULTS_KEY, {});
      const byHost: DefaultsByHost = (typeof stored?.provider === 'string'
        ? (active ? { [active]: stored as Defaults } : {})
        : (stored as DefaultsByHost));
      const host = hosts.find((h) => h.id === active) ?? null;
      const boardDoors = await loadJSON<Doors>(SecureStore, DOORS_KEY, {});
      await reachable(host);
      set({ hosts, activeHostId: active, host, defaultsByHost: byHost, boardDoors,
            defaults: defaultsFor(byHost, active), prefs, authAvailable,
            // Before a computer is paired there is nothing behind the lock, and a
            // first launch that opens on a Face ID prompt explains nothing.
            locked: authAvailable && prefs.faceIdLaunch && hosts.length > 0 });
      // The chats as this phone last saw them, on screen while the socket is
      // still being dialled (history.ts).
      if (host) void chatState.listFromDisk(host.id);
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
        if (get().conn === 'online' && chatState.isRosterStale()) void get().loadResidents();
        return;
      }
      // `connect` leaves a live socket to the same port alone, and moves one
      // that knows a port iOS has since taken away.
      void reach(h).then((at) => {
        if (get().host?.id !== h.id) return;
        if (!client.aims(at.host, at.port)) client.connect(at.host, at.port, h.token, null);
        client.poke();
        if (get().conn === 'online' && chatState.isRosterStale()) void get().loadResidents();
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
        const r = await client.call<{ ok: boolean; error?: string }>('update.apply', {}, 45 * 60 * 1000);
        // A successful apply ends with the daemon exiting, so there is no
        // point re-reading status here — the socket is about to drop and the
        // reconnect brings back the new commit by itself.
        if (!r.ok) await get().checkUpdate(true);
        return r;
      } catch (e: any) {
        try {
          const st = await client.call<UpdateStatus>('update.status', { refresh: false });
          set({ updateStatus: st });
        } catch { /* socket closed or older daemon */ }
        return { ok: false, error: String(e?.message ?? e) };
      }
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
