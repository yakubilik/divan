// Divan's three places, decided away from the screens that draw them.
//
// The app used to be shaped like the computer it was holding a socket to: a
// picker at the top said which machine you were looking at, the two tabs under
// it were that machine's chats and that machine's agents, and its ticket wall
// was a button in the corner. Seven entry points, all of them about a computer.
//
// Divan has three: the **Dashboard** is every project on every machine, the
// **Chat** is this computer's conversations — the list, and the one you opened
// off it — and **Machine** is the infrastructure — "findable, forgettable", as
// Mobile11 S16 puts it. Everything that was about a computer rather than about
// work lives under the third one, and nothing but those three is at the top
// level.
//
// What is in here is everything about that shell that has one right answer:
// which place a route belongs to, what the project bar says, and what the
// Machine list is made of. No React, no store, no palette — so
// `scripts/test-shell.cjs` can hold the shell to it without a phone.
import { stuck, type MergedProject } from './divan';
import type { Key } from './i18n';
import type { State } from './tokens';

/** The three. */
export type Place = 'dashboard' | 'chat' | 'machine';

/** Left to right, and the order the tab bar draws them in (Mobile1 V1). */
export const PLACES: Place[] = ['dashboard', 'chat', 'machine'];

/** Where each of them lives. A place is a route and not a tab in a navigator:
 *  the app is one stack, and the three swap each other out at its root — which
 *  is the same thing the two old home screens did to each other. */
export const PLACE_ROUTE: Record<Place, string> = {
  dashboard: '/dashboard',
  chat: '/chat',
  machine: '/machine',
};

/** The place the app opens on, and the one a notification pops the stack back
 *  to before opening what it is about. It was the Dashboard for a while; since
 *  27 Nov 2026 the phone opens on the chat list again (Yakup: take the
 *  Dashboard off the phone). `/dashboard` stays only for a project's own page,
 *  which a ticket or a link can still land on. */
export const HOME_PLACE: Place = 'chat';
export const HOME = PLACE_ROUTE[HOME_PLACE];

/** What each place is drawn with. The frames use Lucide's `layout-grid`,
 *  `message-circle` and `server`; these are the Material Symbols the app
 *  generates that draw the same three things (`src/icons.gen.ts`). */
export const PLACE_ICON: Record<Place, string> = {
  dashboard: 'grid_view', chat: 'chat_bubble', machine: 'dns',
};

/** …and the name under it. */
export const PLACE_LABEL: Record<Place, Key> = {
  dashboard: 'tabDashboard', chat: 'tabChat', machine: 'tabMachine',
};

/** The company board is not a fourth place: it is one press from the line over
 *  any of them, on a phone that is paired with a computer that has one
 *  (`board.ts boardHost`), and Back leads to where it was pressed. */
export const BOARD_ROUTE = '/board';
export const BOARD_ICON = 'grid_view';

/** Which place a route is in, or null for a screen that is not one of the three
 *  — a pushed page like the ticket wall or Settings, which draws no tab bar.
 *
 *  `/chat/<id>` is the Chat place: a notification opens one conversation by
 *  name, and that is the conversation a row of the tab's own list opens. */
export function placeOf(pathname: string | null | undefined): Place | null {
  const path = (pathname || '').split('?')[0].replace(/\/+$/, '') || '/';
  for (const place of PLACES) {
    const route = PLACE_ROUTE[place];
    if (path === route || path.startsWith(`${route}/`)) return place;
  }
  return null;
}

// ── project state ───────────────────────────────────────────────────────────

/** How a project's chip is coloured. Red where an agent stopped or was turned
 *  down, amber where something is waiting for a person, grey where the numbers
 *  are stale or nothing has happened in weeks, green while work is running.
 *  The order is the order the question is asked in, worst first — the same one
 *  the merge sorts the list by. */
export function projectState(p: MergedProject): State {
  if (p.cards.some(stuck)) return 'stuck';
  if (p.waiting > 0) return 'asking';
  if (p.stale) return 'quiet';
  if (p.running > 0) return 'running';
  return 'quiet';
}

// ── the four tabs (HANDOVER §4.9) ───────────────────────────────────────────

/** A page that sits under a tab of the Machine place: the row or the tile that opens it. */
export interface MachinePage { key: string; route: string; icon: string; title: Key }

/** One tab of the Machine place, at its own route, and the pages under it. */
export interface MachineTab { key: 'machines' | 'accounts' | 'terminal' | 'settings'; label: Key; route: string; pages: MachinePage[] }

/** Computers · Accounts · Terminal · Settings — the four things a person comes
 *  here for, each a tab of its own (Yakup, 7 Nov 2026: "I can't find what I'm
 *  looking for"). Each computer's screen is a button on its card, and its own
 *  settings sit inside its card. The tools of the computer — passwords, the
 *  ticket queue, who is working, what the queue sent, the office, the call —
 *  are a grid at the foot of Computers; the pool and moving a sign-in over are
 *  the `more` rows at the foot of Accounts. Settings is only what a new chat
 *  starts as and this phone, so it has none (approved mockups, 8 Dec 2026). */
export const MACHINE_TABS: MachineTab[] = [
  { key: 'machines', label: 'tabComputers', route: '/machine', pages: [
    { key: 'passwords', route: '/passwords', icon: 'key', title: 'pwTitle' },
    { key: 'queue', route: '/ustabasi', icon: 'terminal', title: 'mTickets' },
    { key: 'executors', route: '/executors', icon: 'group', title: 'mExecutors' },
    { key: 'inbox', route: '/inbox', icon: 'view_agenda', title: 'inboxTitle' },
    { key: 'office', route: '/office', icon: 'grid_view', title: 'office' },
    { key: 'call', route: '/talk', icon: 'call', title: 'mCall' },
  ] },
  { key: 'accounts', label: 'tabAccounts', route: '/accounts', pages: [
    { key: 'pool', route: '/pool', icon: 'swap_horiz', title: 'mPool' },
    { key: 'move', route: '/move-signin', icon: 'move_down', title: 'moveSignIn' },
  ] },
  { key: 'terminal', label: 'mTerminal', route: '/terminal', pages: [] },
  { key: 'settings', label: 'mSettings', route: '/settings', pages: [] },
];

/** Every route the four tabs reach, the tabs' own first. */
export const MACHINE_TAB_ROUTES: string[] = MACHINE_TABS.flatMap((t) => [t.route, ...t.pages.map((p) => p.route)]);

