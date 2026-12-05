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
 *  place a screen belongs to, what the Machine list is made of, what the project
 *  bar says, and how a chosen project is written into the address. No React, no
 *  store, no palette — so `scripts/test-shell.mjs` can hold the shell to it
 *  without a browser.
 */
import type { DivanView, MergedProject } from './divan';
import { stuck } from './divan';
import type { State } from './theme';
import { t as tl } from './i18n';

/** The three. */
export type Place = 'dashboard' | 'chat' | 'machine';

/** Left to right, and the order the top bar draws them in (Web14 W6). */
export const PLACES: Place[] = ['dashboard', 'chat', 'machine'];

/** Every screen the panel can be showing. The first two are places in their own
 *  right; the rest are the pages of the third one, and each of them is a screen
 *  the panel already had. */
export type View =
  | 'overview'
  // the board: Plane, the Dashboard's second face, drawn in the page
  | 'board'
  // the office: every agent on the home computer as a pixel office
  | 'office'
  | 'chats'
  // …and the Chat place's second page: several chats at once, tiled
  | 'panes'
  // the eight rows of the Machine drawer, in the order Web15 draws them
  | 'machines' | 'executors' | 'terminal' | 'screen' | 'accounts' | 'quota' | 'admin' | 'settings'
  // …and the five pages that are one level under one of those rows
  | 'fleet' | 'projects' | 'update' | 'preferences'
  // …and three sections of one computer's preferences, as pages of Settings
  | 'tools' | 'security' | 'about';

/** What each place is drawn with. The frames use Lucide's `layout-grid`,
 *  `message-circle` and `server`; these are the three paths out of the panel's
 *  own icon vocabulary (`ui/kit.tsx`) that draw the same things. */
export const PLACE_ICON: Record<Place, string> = {
  dashboard: 'grid', chat: 'chat', machine: 'server',
};

/** …and the name beside it, which is the frames' own word for each. */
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
];

/** Which row of the drawer is filled while a page is on screen: its own, or —
 *  for a page one level deeper — the row it was opened from. */
export function machineRow(view: View): View {
  return MACHINE_ASIDE.find((a) => a.view === view)?.under ?? view;
}

/** Where a place is entered: the page it opens on. The Machine place opens on
 *  the first row of its list, the way Web15 W12 draws it. */
export const PLACE_VIEW: Record<Place, View> = {
  dashboard: 'overview', chat: 'chats', machine: MACHINE_ROWS[0].view,
};

/** Which place a screen is in. Everything that is not one of the first two is a
 *  page of the Machine place, which is the whole of the move. */
export function placeOf(view: View): Place {
  if (view === 'overview' || view === 'board' || view === 'office') return 'dashboard';
  if (view === 'chats' || view === 'panes') return 'chat';
  return 'machine';
}

/** Every screen the panel had before Divan, under the name the old sidebar gave
 *  it. Written down so that a check can hold the new shell to it: three places
 *  and one list have to reach all eight, or something was dropped in the move. */
export const OLD_PANEL: { view: View; was: string }[] = [
  { view: 'chats', get was() { return tl('chats'); } },
  { view: 'terminal', get was() { return tl('shellTerminal'); } },
  { view: 'screen', get was() { return tl('shellScreen'); } },
  { view: 'fleet', get was() { return tl('shellPanel'); } },
  { view: 'projects', get was() { return tl('shellProjects'); } },
  // The two the drawer took the names of: the frames' Admin and Settings are
  // pages of rows, and what the old panel called Admin and Settings — the pull
  // and the restart, every default a new chat takes — is a page under each.
  { view: 'update', get was() { return tl('shellAdmin'); } },
  { view: 'preferences', get was() { return tl('settings'); } },
];

/** …and whether the shell can get to one: it is a place's own page, or a row of
 *  the Machine list. */
export function reachable(view: View): boolean {
  return PLACES.some((p) => PLACE_VIEW[p] === view)
    || MACHINE_ROWS.some((r) => r.view === view)
    || MACHINE_ASIDE.some((a) => a.view === view);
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

// ── the project bar ─────────────────────────────────────────────────────────

/** One chip in the bar across the top of the Dashboard (Web12 W1): a product, or
 *  the "All" that stands for every one of them. `key` is the key the merge
 *  folded the product under, and null on the All chip. */
export interface Chip {
  key: string | null;
  label: string;
  /** The 7 pt dot in front of the name. */
  state: State;
  selected: boolean;
}


/** How a product's chip is coloured. Red where an agent stopped or was turned
 *  down, amber where something is waiting for a person, grey where the numbers
 *  are stale, green while work is running. The order is the order the question
 *  is asked in, worst first — the same one the merge sorts the list by. */
export function projectState(p: MergedProject): State {
  if (p.cards.some(stuck) || p.stuck > 0) return 'stuck';
  if (p.waiting > 0) return 'asking';
  if (p.stale) return 'quiet';
  if (p.running > 0) return 'running';
  return 'quiet';
}

/** …and how the All chip is. It is amber the moment anything needs a person —
 *  the frame draws it amber beside two red products, because "two of these need
 *  you" is what the chip is for, not "one of them fell over". */
export function allState(view: DivanView): State {
  if (view.totals.needsYou > 0) return 'asking';
  if (view.totals.running > 0) return 'running';
  return 'quiet';
}

/** The bar itself: All, then every product, in the order the merge put them in.
 *  `selected` is the key of the product being read, or null for all of them. A
 *  key that is no longer in the view — a product on a machine that has been
 *  unpaired — leaves the All chip selected rather than nothing. */
export function chips(view: DivanView, selected: string | null,
                      allLabel: string = tl('shellAll')): Chip[] {
  const known = selected != null && view.projects.some((p) => p.key === selected);
  return [
    { key: null, label: allLabel, state: allState(view), selected: !known },
    ...view.projects.map((p) => ({
      key: p.key, label: p.name, state: projectState(p), selected: p.key === selected,
    })),
  ];
}

// ── the chosen product, in the address ──────────────────────────────────────

/** Which product is being read lives in the address and not in a `useState`,
 *  the way the phone puts it in the route's parameters: it survives a redraw and
 *  a reload, and a scoped page can be sent to somebody. */
export const PROJECT_PARAM = 'project';

/** …read back out of it. An empty value is "all of them", which is what the
 *  parameter says rather than being absent, because "no product" has to be
 *  sayable. */
export function projectFromSearch(search: string): string | null {
  const q = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  const key = (q.get(PROJECT_PARAM) || '').trim();
  return key || null;
}

/** …and written into it, leaving every other parameter exactly as it was: the
 *  panel puts the chat a popped-out window is holding in there too, and
 *  choosing a product must not close it. */
export function searchWithProject(search: string, key: string | null): string {
  const q = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  if (key) q.set(PROJECT_PARAM, key);
  else q.delete(PROJECT_PARAM);
  const out = q.toString();
  return out ? `?${out}` : '';
}

// ── the four tabs (HANDOVER §4.9) ───────────────────────────────────────────

/** One tab of the Machine place, and every page that sits under it. The first
 *  page is the tab's own and the one it opens on; the rest are drawn as a
 *  second, quieter row of links under the tabs. */
export interface MachineTab {
  key: 'machines' | 'accounts' | 'terminal' | 'settings';
  label: string;
  pages: View[];
}

/** Computers · Accounts · Terminal · Settings — the phone's four tabs, the four
 *  things a person comes here for (Yakup, 7 Nov 2026: "I can't find anything").
 *  Everything about a computer is under Computers: its screen, its folders,
 *  what it is running, its update. The sign-ins and the plan they spend are
 *  Accounts — managed right there: add, sign in, rename, sign out. Settings
 *  is what a new chat opens with and how this browser looks (General), the
 *  tools, which folders an agent may open, what the computer is, and the pages
 *  nobody opens daily (who is working, the agents). Each was a section of a
 *  side menu inside a page inside a tab; now each is a page under the tab.
 *
 *  Admin left the tabs: every row of it was a link to one of these pages. Its
 *  address still opens it.
 *
 *  Tools and Security left the row under Settings on 26 Nov 2026 ("too
 *  complicated, I cannot find the thing I came for"): both were a card of facts
 *  nobody changes, and they are now two cards of This computer. Their addresses
 *  still open that page. */
export const MACHINE_TABS: MachineTab[] = [
  { key: 'machines', get label() { return tl('shellComputers'); }, pages: ['machines', 'screen', 'projects', 'fleet', 'update'] },
  { key: 'accounts', get label() { return tl('accounts'); }, pages: ['accounts', 'quota'] },
  { key: 'terminal', get label() { return tl('shellTerminal'); }, pages: ['terminal'] },
  { key: 'settings', get label() { return tl('settings'); }, pages: ['settings', 'about', 'executors'] },
];

/** What a page is called in the row under its tab, where that differs from
 *  its row in the old drawer. */
const SUB_LABEL: Partial<Record<View, string>> = {
  get machines() { return tl('shellComputers'); }, get fleet() { return tl('shellSessions'); }, get accounts() { return tl('subSignIns'); }, get screen() { return tl('shellRemoteScreen'); },
  get settings() { return tl('shellGeneral'); }, get about() { return tl('shellThisComputer'); },
};

/** Which tab a page is under. A view no tab names is the first tab's, which is
 *  also where the place opens. */
export function machineTab(view: View): MachineTab {
  // The two pages folded into This computer are still under Settings.
  const page = view === 'tools' || view === 'security' ? 'about' : view;
  return MACHINE_TABS.find((t) => t.pages.includes(page)) ?? MACHINE_TABS[0];
}

/** What a page is called in the row under its tab. */
export function machinePageLabel(view: View): string {
  return SUB_LABEL[view] ?? MACHINE_ROWS.find((r) => r.view === view)?.label
    ?? MACHINE_ASIDE.find((a) => a.view === view)?.label
    ?? view;
}
