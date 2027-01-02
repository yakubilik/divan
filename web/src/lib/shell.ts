/** Divan's three places on the desktop, decided away from the screens that draw
 *  them.
 *
 *  The panel used to be shaped like the computers it held sockets to. A sidebar
 *  listed eight screens — Chats, Terminal, Screen, Panel, Projects, Agents,
 *  Admin, Settings — and seven of those eight were about a machine: its
 *  sessions, its folders, its agents, its update, its sign-ins. The work itself
 *  had no screen.
 *
 *  Divan has three places. The **Dashboard** is every product on every machine,
 *  the **Chat** is the conversation, and **Machine** is the infrastructure —
 *  "findable, forgettable", as the phone's own frame puts it. Everything that
 *  was about a computer rather than about work lives under the third one, and
 *  nothing but those three is at the top level. It is the same shape the phone
 *  took in `app/src/shell.ts`, for the same reason and with the same names.
 *
 *  What is in here is everything about that shell with one right answer: which
 *  place a screen belongs to and what the Machine list is made of. No React, no
 *  store, no palette — so `scripts/test-shell.mjs` can hold the shell to it
 *  without a browser.
 */
import { t as tl } from './i18n';

/** The three. */
export type Place = 'dashboard' | 'chat' | 'machine';

/** Every screen the panel can be showing. The first two are places in their own
 *  right; the rest are the pages of the third one, and each of them is a screen
 *  the panel already had. */
export type View =
  | 'overview'
  // the board: Plane, the Dashboard's second face, drawn in the page
  | 'board'
  // the office: every agent on the home computer as a pixel office
  | 'office'
  // meetings recorded here and written down on that computer
  | 'meetings'
  | 'chats'
  // …and the Chat place's second page: several chats at once, tiled
  | 'panes'
  // the eight rows of the Machine drawer, in the order Web15 draws them
  | 'machines' | 'executors' | 'terminal' | 'screen' | 'accounts' | 'quota' | 'admin' | 'settings'
  // …and the five pages that are one level under one of those rows
  | 'fleet' | 'projects' | 'update' | 'preferences'
  // …and three sections of one computer's preferences, as pages of Settings
  | 'tools' | 'security' | 'about'
  // …and the passwords in the vault that computer signs in to, the first of
  // the pages at Settings' foot
  | 'passwords';

/** The name for each place. */
export const PLACE_LABEL: Record<Place, string> = {
  get dashboard() { return tl('shellDashboard'); }, get chat() { return tl('chatMenu'); }, get machine() { return tl('shellMachine'); },
};

/** A page of the Machine place: the row in the side panel, and the screen it
 *  opens. Every one of these is a screen that already existed and moved here
 *  unchanged. */
export interface MachineRow {
  view: View;
  label: string;
  /** The grey line under it, saying what is on that page. */
  note: string;
  /** A path out of `P`. */
  icon: string;
  /** The key that opens it, where it has one. Never a digit: ⌘/Ctrl with a
   *  number is the browser's way between its own tabs. */
  shortcut?: string;
}

/** The Machine list, in the order Web15's own side panel runs in: Machines,
 *  Executors, Terminals, Remote screen, Accounts & sign-ins, Quota thresholds,
 *  Admin, Settings. All eight of the frame's rows, and nothing beside them —
 *  the drawer is the one list of what is about a computer rather than about
 *  work, and a ninth row would be a ninth thing to forget.
 *
 *  Each row's note is the sentence under it: what that page is for, which is
 *  the half of "findable, forgettable" a list of bare words is missing. */
export const MACHINE_ROWS: MachineRow[] = [
  {
    view: 'machines', get label() { return tl('shellMachines'); }, icon: 'cpu',
    get note() { return tl('shellEveryPairedComputerWhat'); },
  },
  {
    view: 'executors', get label() { return tl('shellExecutors'); }, icon: 'users',
    get note() { return tl('shellWhoCanDoWork'); },
  },
  {
    view: 'terminal', get label() { return tl('shellTerminal'); }, icon: 'terminal',
    get note() { return tl('shellEveryChatAtOnce'); },
  },
  {
    view: 'screen', get label() { return tl('shellRemoteScreen'); }, icon: 'monitor',
    get note() { return tl('shellThisComputerSOwn'); },
  },
  {
    view: 'accounts', get label() { return tl('shellAccountsSignIns'); }, icon: 'key',
    get note() { return tl('shellWhatTheAgentsWork'); },
  },
  {
    view: 'quota', get label() { return tl('shellQuotaThresholds'); }, icon: 'gauge',
    get note() { return tl('shellWhenAThinPlan'); },
  },
  {
    view: 'admin', get label() { return tl('shellAdmin'); }, icon: 'shield',
    get note() { return tl('shellTheUpdateTheLogs'); },
  },
  {
    view: 'settings', get label() { return tl('settings'); }, icon: 'gear', shortcut: '⌘,',
    get note() { return tl('shellAppearanceWhatANew'); },
  },
];

/** A page of the Machine place that the frames give no row of its own: it is
 *  opened from the page above it and is drawn with that row still selected,
 *  because it is one level deeper and not somewhere else.
 *
 *  Five of them, and each is a screen the panel already had. The fleet's live
 *  detail — what is running on every computer right now, and the plan windows
 *  each sign-in reports — is one level under the machines table it belongs to;
 *  folders and the agents installed on a computer are what the eight have no
 *  row for;
 *  the update and this computer's preferences are the two the frames draw as
 *  rows of Admin and of Settings rather than as pages — and they are pages
 *  here, because what they hold (a pull, a restart, every default a new chat
 *  takes) does not fit in a row with a button at the end. */
export interface MachineAside { view: View; under: View; label: string }

export const MACHINE_ASIDE: MachineAside[] = [
  { view: 'fleet', under: 'machines', get label() { return tl('shellSessionsAndPlanLimits'); } },
  { view: 'projects', under: 'machines', get label() { return tl('shellFolders'); } },
  { view: 'update', under: 'admin', get label() { return tl('shellUpdate'); } },
  { view: 'preferences', under: 'settings', get label() { return tl('shellThisComputer'); } },
  { view: 'tools', under: 'settings', get label() { return tl('shellTools'); } },
  { view: 'security', under: 'settings', get label() { return tl('shellSecurity'); } },
  { view: 'about', under: 'settings', get label() { return tl('shellAbout'); } },
  { view: 'passwords', under: 'settings', get label() { return tl('shellPasswords'); } },
];

/** Where a place is entered: the page it opens on. The Machine place opens on
 *  the first row of its list, the way Web15 W12 draws it. */
export const PLACE_VIEW: Record<Place, View> = {
  dashboard: 'overview', chat: 'chats', machine: MACHINE_ROWS[0].view,
};

/** Which place a screen is in. Everything that is not one of the first two is a
 *  page of the Machine place, which is the whole of the move. */
export function placeOf(view: View): Place {
  if (view === 'overview' || view === 'board' || view === 'office' || view === 'meetings') return 'dashboard';
  if (view === 'chats' || view === 'panes') return 'chat';
  return 'machine';
}

// ── the two lights the old sidebar carried ──────────────────────────────────

/** The old sidebar put an amber dot on two of its rows: one where a chat was
 *  waiting to be allowed to do something, and one where the computer had an
 *  update in hand. Both are still true of a panel with three places in it, and
 *  both belong to a place rather than to a screen now — so the rules are here,
 *  the bar draws the dot on the place, and the Machine list draws it again on
 *  the page it is actually about.
 *
 *  Neither is Divan's "needs you", which is a board's count and belongs to the
 *  Dashboard: this is a chat that cannot go on, and a computer that is running
 *  something older than what is in hand. */
export function chatNeedsYou(chats: { status: string }[]): boolean {
  return chats.some((c) => c.status === 'awaiting_approval');
}

/** Straight off `host.info`, which every computer sends on connect: no extra
 *  round trip to light this up, and it is true before anyone has opened Admin.
 *  `web.stale !== false` because a daemon that cannot answer the question is
 *  not the same as one answering no. */
export function updateWaiting(update: {
  behind: number; web?: { npm?: boolean; stale?: boolean | null } | null;
} | null | undefined): boolean {
  return !!update && (update.behind > 0 || (!!update.web?.npm && update.web?.stale !== false));
}

// ── the three tabs (HANDOVER §4.9) ──────────────────────────────────────────

/** One tab of the Machine place, and every page that sits under it. The first
 *  page is the tab's own and the one it opens on; the rest have no link of
 *  their own in the strip. They are opened from the tab's page, or by address,
 *  and keep their tab lit and its marks. */
export interface MachineTab {
  key: 'accounts' | 'terminal' | 'settings';
  label: string;
  pages: View[];
}

/** Accounts · Terminal · Settings — the three tabs under the focused computer
 *  title picker. Accounts holds the fleet quota and executors summary over the
 *  focused computer's sign-ins (with Quota, Plan limits and Executors opened
 *  from it). Terminal holds the wall and shell. Settings holds the focused
 *  computer's own card (with Screen and Folders), any waiting update, General
 *  defaults, and More (Passwords and Update). Old addresses still open their
 *  pages and light up the tab they belong to. */
export const MACHINE_TABS: MachineTab[] = [
  { key: 'accounts', get label() { return tl('accounts'); }, pages: ['accounts', 'quota', 'fleet', 'executors'] },
  { key: 'terminal', get label() { return tl('shellTerminal'); }, pages: ['terminal'] },
  { key: 'settings', get label() { return tl('settings'); }, pages: ['settings', 'screen', 'projects', 'preferences', 'about', 'tools', 'security', 'update', 'passwords'] },
];

/** Which tab a page is under. A view no tab names is the first tab's, which is
 *  also where the place opens. */
export function machineTab(view: View): MachineTab {
  return MACHINE_TABS.find((t) => t.pages.includes(view)) ?? MACHINE_TABS[0];
}
