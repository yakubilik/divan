// One product's board, decided away from the screen that draws it. No React, no
// store, no palette — `scripts/test-board.cjs` and `scripts/test-board-item.cjs`
// hold the screens to every judgement in here without a phone.
//
// Two boards are read from here. The first half is the Dashboard's: the cards
// every paired machine holds, which the Overview counts. The second, "the
// company board", is the one a person opens and works on (`app/board.tsx`,
// `app/board-item/[id].tsx`), read from one computer with `board.*`.
//
// The Overview answers "how is this product". The board answers the other
// question: **where is each piece of work, and what is actually happening to
// it.** Those are two facts and not one, and the whole screen turns on keeping
// them apart:
//
//   * **the column follows the ticket.** Ice Box, Queued, In Progress, Done: a
//     card with a coding agent on it is put there by the daemon, from the
//     ticket's own status — picked up means In Progress, verified or cancelled
//     means Done (`daemon/divan/divan.py`, `STATUS_COLUMN`). Nobody
//     drags forty tickets by hand. A card with no ticket is where a person put
//     it, and only a person moves it.
//   * **the status is reality**, and it is the small mark on the card: running,
//     asking, stuck, failed, passed review. A card that failed overnight is
//     still exactly where it was, with a red mark and how long it has been like
//     that — which is the only way a board can be read at seven in the morning
//     without reading it twice.
//
// Two more things come out of there being several computers:
//
//   * **a card says which machine it runs on**, and only where that is a
//     question: one machine and the badge is noise (Mobile8 S7's own rule). When
//     that machine goes quiet the badge turns amber and says when it was last
//     heard from, because the mark beside it is then a memory.
//   * **the card itself stays quiet.** The state lives in a 11 pt mono chip and
//     nowhere else: no red card, no amber wash, no ring. Five cards in a column
//     each shouting their own colour is a column nobody can read, and the frames
//     draw every one of them on the same surface.
//
// And one thing about Done. That column grows for ever, and the phone is given
// the open board rather than the archive: the daemon leaves finished cards out
// of its snapshot altogether, and the count beside the column is what says how
// many there are. So what arrives here is normally nothing, and what this file
// guarantees is the other half — a finished card that *does* arrive is drawn
// only while it is recent, and the column says how many it is not holding.
import { COLUMNS, column, stuck, waiting, type DivanView, type MergedCard,
         type MergedProject } from './divan';
import { executorKey, type Ago, type Said } from './dashboard';
import { executorFace } from './waiting';
import { BOARD_ROUTE } from './shell';
import type { Key } from './i18n';
import type { BoardAssignee, BoardColumn, BoardEvent, BoardItem, BoardItemDetail, BoardKind, BoardPriority,
              BoardProject, BoardSame, BoardSnapshot, BoardSprint, BoardYou, DivanColumn } from './protocol';
import { STATE_MARK, type Tone } from './tokens';

const DAY = 24 * 3600;

/** What each column is called, left to right (Mobile2 V5, Mobile8 S7). */
export const COLUMN_LABEL: Record<DivanColumn, Key> = {
  ice_box: 'bdIceBox', queued: 'bdQueued', in_progress: 'bdInProgress', done: 'bdDone',
};

/** Which column a board opens on. In Progress in both frames, and it is the
 *  right one: a board is opened to see what is happening, not to browse a
 *  someday list. */
export const OPENS_ON: DivanColumn = 'in_progress';

/** How far back the Done column reaches. A month, which is the window the web
 *  board's own column head counts in ("this month 12", Web12 W2).
 *
 *  It is a rule about what is *drawn*, not about what is true: everything
 *  finished is in the count on the tab, and the column says so under it. What it
 *  refuses is a phone scrolling through work finished last March. */
export const DONE_WINDOW_S = 30 * DAY;

/** One of the four tabs: the column, its name and how many cards are in it.
 *
 *  The count is the board's own — `counts` is what the machine counted, all of
 *  Done included — and never the length of the list under it. The two differ on
 *  Done by design and can differ on any column for a moment after a card moves;
 *  a tab that reads `0` over three cards is the one thing worse than a number
 *  that is a little behind, which is why the drawn cards raise it. */
export function tabs(p: MergedProject, now: number): { key: DivanColumn; label: Key; count: number }[] {
  return COLUMNS.map((col) => ({
    key: col,
    label: COLUMN_LABEL[col],
    // Done is this month's: all of Done a machine sends (DONE_WINDOW_S), so a
    // tab never reads a total of work finished last March over this month's.
    count: col === 'done' ? cards(p, col, now).length
      : Math.max(p.counts[col] || 0, cards(p, col, now).length),
  }));
}

/** How many finished cards Done draws before `Show N more`. */
export const DONE_SHOWN = 3;

/** …and the most `In progress now` lists on a product's page. */
export const NOW_MAX = 5;

// ── the status word ─────────────────────────────────────────────────────────

/** The `dv-status` a word is drawn with (HANDOVER §3): the dot's colour, and
 *  the word beside it, which is always there. */
export type StatusKind = 'run' | 'ask' | 'stuck' | 'review' | 'idle' | 'done';

export interface Status { kind: StatusKind; word: Key }

/** What is actually happening to a card, in one word, and only what the board
 *  knows: no fraction follows `testing`, because nothing on the wire counts a
 *  verifier's checks. A card in Ice Box carries none. */
export function status(card: MergedCard): Status | null {
  const col = card.column as string;
  if (col === 'done') {
    return card.agent_status === 'cancelled' ? { kind: 'idle', word: 'stCancelled' } : { kind: 'done', word: 'stDone' };
  }
  if (card.agent_status === 'failed') return { kind: 'stuck', word: 'stFailed' };
  if (card.agent_status === 'blocked') return { kind: 'stuck', word: 'stStuck' };
  if (card.agent_status === 'asking') return { kind: 'ask', word: 'stAsking' };
  if (col === 'review') return { kind: 'review', word: 'stTesting' };
  if (card.agent_status === 'running') return { kind: 'run', word: 'stRunning' };
  if (card.agent_status === 'verified') return { kind: 'done', word: 'stPassed' };
  if (card.agent_status === 'cancelled') return { kind: 'idle', word: 'stCancelled' };
  if (col === 'in_progress' && card.executor === 'human') return { kind: 'idle', word: 'stYours' };
  // Dropped into In Progress and filed with the queue, which has not started it.
  if (col === 'in_progress' && card.ustabasi_id != null) return { kind: 'idle', word: 'stNextUp' };
  if (col === 'queued') return { kind: 'idle', word: 'stWaiting' };
  return null;
}

/** The one sentence under a card's title: what the agent asked, or why it
 *  stopped. Empty on every other card. */
export function line(card: MergedCard): string {
  const st = status(card);
  return st && (st.kind === 'ask' || st.kind === 'stuck') ? (card.agent_detail || '').trim() : '';
}

/** The four numbers of a product's board summary, off the tabs. */
export function counts(p: MergedProject, now: number): { key: DivanColumn; label: Key; count: number }[] {
  return tabs(p, now);
}

/** `In progress now`: the In Progress column with its real status, worst first,
 *  at most five. */
export function inProgress(p: MergedProject, now: number): MergedCard[] {
  const rank = (c: MergedCard) => ({ stuck: 0, ask: 1, review: 2, run: 3 } as Record<string, number>)[status(c)?.kind ?? ''] ?? 4;
  return cards(p, 'in_progress', now)
    .map((c, i) => ({ c, i }))
    .sort((a, b) => rank(a.c) - rank(b.c) || a.i - b.i)
    .slice(0, NOW_MAX)
    .map((x) => x.c);
}

/** When a card was finished: the moment somebody moved it into Done, and
 *  otherwise the last time anything was written to it. A card nobody has ever
 *  stamped has no such moment and is not recent — that is the only reading that
 *  cannot put an undated card from 2024 at the top of a column. */
function finishedAt(c: MergedCard): number | null {
  return c.moved_at || c.updated_at || null;
}

/** The cards of one column, in the order they are read in.
 *
 *  Position for the three open columns, which is a person's own arrangement and
 *  is priority in Queued (`divan.ts column`). Done is the exception twice over:
 *  it is the newest first, because the only question about finished work is what
 *  was finished last, and it reaches back one month and no further. */
export function cards(p: MergedProject, col: DivanColumn, now: number): MergedCard[] {
  const list = column(p, col);
  if (col !== 'done') return list;
  return list
    .filter((c) => { const at = finishedAt(c); return at != null && now - at <= DONE_WINDOW_S; })
    .sort((a, b) => (finishedAt(b) ?? 0) - (finishedAt(a) ?? 0));
}

/** Is this a column a person arranges by hand?
 *
 *  Three of the four are: their cards are drawn in the order somebody put them
 *  in, so a place in one is a place worth dragging a card to and `position` means
 *  something. Done is not, and `cards` above is where that is decided — it is
 *  drawn newest-finished-first, whatever any card's position says. Dropping into
 *  it is therefore a move with no place in it to ask for, and the drag must not
 *  offer one: a slot drawn between two finished cards would be a promise that
 *  column cannot keep (`src/drag.ts place`). */
export function arranged(col: DivanColumn): boolean {
  return col !== 'done';
}

/** The grey line under a column that has something to say about itself: an
 *  empty column, and what Done is not holding.
 *
 *  Null for the ordinary case, which is a column with cards in it. The three
 *  sentences it can be are the three states a column can be in that a list of
 *  cards does not show by itself, and none of them claims anything about the
 *  cards that are not here: "finished longer ago than a month" is a thing this
 *  phone cannot know, and what it says instead is which month it holds. */
export function foot(p: MergedProject, col: DivanColumn, now: number): Said | null {
  const drawn = cards(p, col, now).length;
  if (col !== 'done') return drawn === 0 ? { key: 'bdNothing' } : null;
  const all = Math.max(p.counts.done || 0, drawn);
  if (all === 0) return { key: 'bdNothing' };
  if (drawn === 0) return { key: 'bdDoneNone', params: { n: all } };
  return all > drawn ? { key: 'bdDoneNote', params: { n: all } } : null;
}

// ── what the mark on a card says ────────────────────────────────────────────

/** The one character in the board's vocabulary that the design system's five
 *  states do not carry: a run that was turned down rather than one that stopped
 *  and is waiting (Mobile8 S7 draws `■` and `×` side by side, both red, and they
 *  are not the same news). */
export const MARK_FAILED = '×';

/** The mono chip in the corner of a card: what the agent on it is actually
 *  doing. The character carries the state as well as the colour, the way every
 *  mark in this design does. */
export interface Mark {
  mark: string;
  key: Key;
  params?: Record<string, string | number>;
  tone: Tone;
}

/** …and which one a card gets (Mobile2 V5, Mobile8 S7).
 *
 *  Five of these are the frames' own set: running, asking, stuck, failed and
 *  passed review. Two more are states the queue has and the frames never drew —
 *  a card that was cancelled, and a card that is a person's own — and they take
 *  the quietest thing in the vocabulary rather than a colour of their own.
 *
 *  Null where there is nothing to say: a card nobody has picked up yet, and a
 *  ticket waiting its turn in a queue *in the Queued column*, where the column
 *  already says it and a chip repeating it is furniture.
 *
 *  In Progress is the exception and it is Mobile3 D4's own chip. A card dragged
 *  there with the coding executor on it is filed with the queue as it lands, and
 *  a filed ticket that no worker has started yet is `queued` — so between the drop
 *  and the first line of work the card would otherwise carry nothing at all, which
 *  is the one moment a person is actually watching it. The ticket number is what
 *  makes the difference sayable: the queue has this one.
 *
 *  S7 draws a sixth, `◐ Under review` — a second agent checking the work — and
 *  it is deliberately not here. Reviewing is a stage of a run and a card carries
 *  a status; nothing on the wire says a verifier is reading, and a grey chip
 *  guessed off `running` would be the one mark on the board that is not a fact. */
export function mark(card: MergedCard, now: number, ago: Ago): Mark | null {
  // A card a person owns, waiting for the person: nothing runs on it, and the
  // rule for "waiting" is the merge's own rather than a second spelling of it.
  if (card.executor === 'human') {
    return waiting(card) ? { mark: STATE_MARK.yours, key: 'bdYours', tone: 'ink2' } : null;
  }
  const d = card.agent_status_at == null ? null : ago(Math.max(0, now - card.agent_status_at));
  const since = (key: Key, bare: Key, tone: Tone, glyph: string): Mark =>
    (d ? { mark: glyph, key, params: { d }, tone } : { mark: glyph, key: bare, tone });
  switch (card.agent_status) {
    case 'queued': return card.column === 'in_progress' && card.ustabasi_id != null
      ? { mark: STATE_MARK.running, key: 'bdPickedUp', tone: 'run' } : null;
    case 'asking': return { mark: STATE_MARK.asking, key: 'bdAsking', tone: 'amber' };
    case 'blocked': return since('bdStuck', 'bdStuckBare', 'red', STATE_MARK.stuck);
    case 'failed': return since('bdFailed', 'bdFailedBare', 'red', MARK_FAILED);
    case 'running': return since('bdRunning', 'bdRunningBare', 'run', STATE_MARK.running);
    case 'verified': return { mark: STATE_MARK.done, key: 'bdReviewed', tone: 'run' };
    case 'cancelled': return { mark: STATE_MARK.quiet, key: 'bdCancelled', tone: 'ink3' };
    default: return null;
  }
}

/** The marks of a column, counted — the mono line above the cards (V5's
 *  `? 1 asking · ■ 1 stuck · ● 2 running`, S7's tighter `? 1 · ■ 1 · × 1`).
 *
 *  Worst first, and only the states that are actually in the column: a legend
 *  listing every state a card could be in would be a legend rather than a
 *  reading of this column. */
export function tally(list: MergedCard[], now: number, ago: Ago): { mark: string; n: number; tone: Tone }[] {
  const order = [STATE_MARK.asking, STATE_MARK.stuck, MARK_FAILED, STATE_MARK.running,
                 STATE_MARK.done, STATE_MARK.yours, STATE_MARK.quiet];
  const seen = new Map<string, { mark: string; n: number; tone: Tone }>();
  for (const card of list) {
    const m = mark(card, now, ago);
    if (!m) continue;
    const had = seen.get(m.mark);
    if (had) had.n += 1;
    else seen.set(m.mark, { mark: m.mark, n: 1, tone: m.tone });
  }
  return [...seen.values()].sort((a, b) => order.indexOf(a.mark) - order.indexOf(b.mark));
}

/** …and which machines the column's work is spread over, at the far end of the
 *  same line (S7's `studio 3 · cloud 2 · mini 1`). Empty on a product that lives
 *  on one computer, where naming it on every line would be saying nothing. */
export function spread(p: MergedProject, list: MergedCard[]): { name: string; n: number }[] {
  if (p.machines.length < 2) return [];
  const seen = new Map<string, number>();
  for (const c of list) if (c.machine) seen.set(c.machine, (seen.get(c.machine) || 0) + 1);
  return [...seen.entries()].map(([name, n]) => ({ name, n }))
    .sort((a, b) => b.n - a.n || a.name.localeCompare(b.name));
}

// ── a card ──────────────────────────────────────────────────────────────────

/** One card on the board, as everything the screen draws about it.
 *
 *  There is no ticket number on it. Every card opens its own page (`app/card`),
 *  which reads the machine the card is on by name — so a card on the laptop with
 *  the lid shut is as much a way in as one on the computer this phone holds a
 *  socket to, and what it can show about a quiet machine is that page's
 *  business. */
export interface Item {
  card: MergedCard;
  /** Which face the executor wears (`components/divan` `ExecutorBadge`), and its
   *  name — the same two the Waiting screen reads off a card, so a Coder is a
   *  Coder on every screen in the app. */
  face: string;
  who: Key;
  /** What the agent on it is doing, where anything is. */
  mark: Mark | null;
  /** The computer it runs on, where the product is on more than one. `seen` is
   *  when that computer last answered, and is only there when it has gone quiet:
   *  the mark above is then the last thing it said. */
  machine: { name: string; seen: number | null } | null;
  /** Nothing runs on this one — it is a person's. Drawn as the frames draw it,
   *  with no surface and a dashed outline, and it never carries a machine. */
  mine: boolean;
  /** The card's own two or three sentences, as somebody wrote them. Empty where
   *  nobody did, and the card is then its title alone. */
  summary: string;
}

/** The cards of one column, ready to draw. */
export function items(view: DivanView, p: MergedProject, col: DivanColumn, ago: Ago): Item[] {
  const seenAt = new Map(view.hosts.map((h) => [h.id, h.at]));
  const several = p.machines.length > 1;
  return cards(p, col, view.now).map((card) => ({
    card,
    face: executorFace(card),
    who: executorKey(card.executor),
    mark: mark(card, view.now, ago),
    machine: several && card.executor !== 'human'
      ? { name: card.machine, seen: card.stale ? seenAt.get(card.host) ?? null : null }
      : null,
    mine: card.executor === 'human',
    summary: (card.summary || '').trim(),
  }));
}

// ── the switch between the two faces of a product's page ────────────────────

/** Which of the product's pages is open: the Overview / Board / Chats segment
 *  (ProjectPhone), each at its own address (`?tab=board`, `?tab=chats`). */
export type Face = 'overview' | 'board' | 'chats';

export const FACES: Face[] = ['overview', 'board', 'chats'];

export const FACE_LABEL: Record<Face, Key> = { overview: 'overview', board: 'bdBoard', chats: 'pjChats' };

/** The three segments. No coloured mark rides on them: colour is for state and
 *  always comes with a word, and the word is on the page under them. */
export function faces(_p: MergedProject): { key: Face; label: Key }[] {
  return FACES.map((face) => ({ key: face, label: FACE_LABEL[face] }));
}

/** The mark on the Board tab: the worst thing on the board, in one character
 *  (Mobile2 V4 draws a red `■` there over a product with something stuck).
 *
 *  Null where nothing on the board needs saying, which is most products most of
 *  the time — a tab wearing a grey dot on every ordinary morning is a tab with a
 *  dot on it rather than a warning. */
export function boardMark(p: MergedProject): { mark: string; tone: Tone } | null {
  const of = (test: (c: MergedCard) => boolean) => p.cards.some(test);
  if (of(stuck)) return { mark: STATE_MARK.stuck, tone: 'red' };
  if (of((c) => c.agent_status === 'asking')) return { mark: STATE_MARK.asking, tone: 'amber' };
  if (of(waiting)) return { mark: STATE_MARK.yours, tone: 'amber' };
  if (of((c) => c.agent_status === 'running')) return { mark: STATE_MARK.running, tone: 'run' };
  return null;
}

// ── the company board ───────────────────────────────────────────────────────
//
// `board.snapshot` and `board.item.get` (docs/PROTOCOL.md): one board that
// everybody who shares a computer reads, the agent's items and every person's.
// What the daemon allows is the daemon's to say; the rules are said again here
// only so that nobody is handed a control that will be refused.

/** How often an open board is asked what changed. With `since` an unchanged
 *  board answers in a few bytes. */
export const BOARD_POLL_MS = 4000;

/** …and how long a decision on a request may take: the daemon runs the tool
 *  that merges the person's branch before it answers. */
export const DECIDE_TIMEOUT_MS = 130_000;

/** Where each paired computer said its board is (`HostInfo.board`), by its id on
 *  this phone. One that has not said has no way in: its daemon is from before
 *  the board could be asked for from there. */
export type Doors = Record<string, 'home' | 'relay'>;

/** What a computer's status says about its board; null where it says nothing. */
export const doorOf = (info?: { board?: unknown } | null): Doors[string] | null => (
  info?.board === 'home' || info?.board === 'relay' ? info.board : null);

/** Which paired computers have a board to open, in the phone's own order. */
export function withBoard<H extends { id: string }>(hosts: readonly H[], doors: Doors): H[] {
  return hosts.filter((h) => !!doors[h.id]);
}

/** The computer the board is read from: the one that was picked while it still
 *  has a board, and otherwise the first. */
export function boardHost(hosts: readonly { id: string }[], doors: Doors, picked?: string | null): string | null {
  const having = withBoard(hosts, doors);
  return (having.find((h) => h.id === picked) ?? having[0])?.id ?? null;
}

/** …and for one product, the first computer that holds it and its board, since
 *  the first in the order may never have heard of it. */
export function boardHostFor(hosts: readonly { id: string }[], doors: Doors, ids: Record<string, string>): string | null {
  return withBoard(hosts, doors).find((h) => doors[h.id] === 'home' && ids[h.id])?.id ?? boardHost(hosts, doors);
}

/** The board's address, on a product and a column where one is meant. */
export function boardAddress(to: { host?: string | null; project?: string | null; column?: string | null } = {}): string {
  const q = [['host', to.host], ['project', to.project], ['col', to.column]]
    .filter(([, v]) => !!v).map(([k, v]) => `${k}=${encodeURIComponent(v!)}`);
  return `${BOARD_ROUTE}${q.length ? `?${q.join('&')}` : ''}`;
}

/** What the phone has of one computer's board. `error` is why the last ask went
 *  unanswered; the last answer stays under it. */
export interface HostBoard { snap: BoardSnapshot | null; error: string | null }
export const NO_BOARD: HostBoard = { snap: null, error: null };

/** …and of the item that is open on it. `gone` is the board saying there is no
 *  such item any more, which is not a computer that did not answer. */
export interface OpenBoardItem {
  host: string; id: string; detail: BoardItemDetail | null; error: string | null; gone: boolean;
}

/** A poll's answer over the one before it. Whatever did not change is the
 *  object it was, so what is drawn from it is not drawn again. */
export function tookBoard(was: BoardSnapshot | null, now: BoardSnapshot | BoardSame): BoardSnapshot | null {
  if ('same' in now) return was;
  if (!was) return now;
  const keep = <V,>(a: V | undefined, b: V): V => (a !== undefined && JSON.stringify(a) === JSON.stringify(b) ? a : b);
  const before = new Map(was.items.map((i) => [i.id, i]));
  return { ...now, you: keep(was.you, now.you), admin: keep(was.admin, now.admin),
           people: keep(was.people, now.people), projects: keep(was.projects, now.projects),
           items: now.items.map((i) => keep(before.get(i.id), i)) };
}

/** The board with one item as a write just answered it, until the next poll. */
export function withItem(snap: BoardSnapshot, item: BoardItem): BoardSnapshot {
  const had = snap.items.some((i) => i.id === item.id);
  return { ...snap, items: had ? snap.items.map((i) => (i.id === item.id ? item : i)) : [...snap.items, item] };
}

/** The products the switcher offers: the holding place only while something
 *  waits in it, because nobody files work there on purpose. */
export function products(snap: BoardSnapshot): BoardProject[] {
  return snap.projects.filter((p) => !p.hidden || snap.items.some((i) => i.project_id === p.id));
}

/** The product an address or the last visit names, by the board's id or by the
 *  slug (a product has another id on every computer), and otherwise the first. */
export function productOn(snap: BoardSnapshot, wanted?: string | null): BoardProject | null {
  const list = products(snap);
  return (wanted ? list.find((p) => p.id === wanted || p.slug === wanted) : null) ?? list[0] ?? null;
}

// ── columns and cards ───────────────────────────────────────────────────────

export const BOARD_COLUMNS: readonly DivanColumn[] = ['ice_box', 'queued', 'in_progress', 'done'];

export const BOARD_LABEL: Record<DivanColumn, Key> = {
  ice_box: 'boBacklog', queued: 'bdQueued', in_progress: 'boInProgress', done: 'bdDone',
};

/** The column an item is drawn in: one the queue is checking is in progress to
 *  a person, and a cancelled one is put away under Done wherever it was. */
export function shownIn(item: BoardItem): DivanColumn {
  if (item.cancelled) return 'done';
  return item.column === 'review' ? 'in_progress' : item.column;
}

/** The round icon: the column's own, but for what is true of one item and not
 *  of its column. */
export type StateIcon = 'backlog' | 'queued' | 'progress' | 'review' | 'asking' | 'stuck' | 'done' | 'cancelled';

export const COLUMN_ICON: Record<DivanColumn, StateIcon> = {
  ice_box: 'backlog', queued: 'queued', in_progress: 'progress', done: 'done',
};

export function stateIcon(item: BoardItem): StateIcon {
  if (item.cancelled) return 'cancelled';
  if (item.column === 'done') return 'done';
  if (item.asking) return 'asking';
  if (shownIn(item) === 'in_progress' && (item.status === 'failed' || item.status === 'blocked')) return 'stuck';
  return item.column === 'review' ? 'review' : COLUMN_ICON[shownIn(item)];
}

/** A ticket somebody in the queue still has in hand. */
export const unfinished = (item?: BoardItem | null): boolean => (
  item?.ticket != null && !item.cancelled && item.column !== 'done');

/** The word on the state pill. */
export const stateWord = (item: BoardItem): Key => (item.cancelled ? 'bdCancelled' : BOARD_LABEL[shownIn(item)]);

/** Somebody has to look at it: the agent is asking, or a request waits for the
 *  admin. The amber edge and the amber dot, and the only colour on a card. */
export const needsSomebody = (item: BoardItem): boolean => item.asking || item.waiting_approval;

export const PRIORITIES: readonly BoardPriority[] = ['urgent', 'high', 'medium', 'low', 'none'];
export const PRIORITY_LABEL: Record<BoardPriority, Key> = {
  urgent: 'boUrgent', high: 'boHigh', medium: 'boMedium', low: 'boLow', none: 'none',
};
/** How many of the three bars are lit. */
export const PRIORITY_BARS: Record<BoardPriority, number> = { urgent: 3, high: 3, medium: 2, low: 1, none: 0 };

/** A person's letter. */
export const initial = (name: string): string => ([...name.trim()][0] ?? '').toLocaleUpperCase();

/** The labels one line has room for, in characters, and how many it left out.
 *  The first is always shown; the drawing shortens it. */
export function labelsFor(labels: readonly string[], room = 22): { shown: string[]; more: number } {
  const shown: string[] = [];
  let used = 0;
  for (const label of labels) {
    used += label.length + 4;
    if (shown.length && used > room) break;
    shown.push(label);
  }
  return { shown, more: labels.length - shown.length };
}

// ── the filter ──────────────────────────────────────────────────────────────

/** The agent and nobody, among the assignees a filter names. A person's key
 *  starts with a letter or a digit, so neither can be one. */
export const AGENT = '@agent';
export const NOBODY = '';

export interface BoardFilter { state: DivanColumn[]; assignee: string[]; priority: BoardPriority[]; labels: string[] }
export type FilterField = keyof BoardFilter;
export const NO_FILTER: BoardFilter = { state: [], assignee: [], priority: [], labels: [] };

export const filtering = (f: BoardFilter): boolean => Object.values(f).some((v) => v.length > 0);

export const assigneeKey = (a: BoardAssignee): string => (a ? (a.kind === 'agent' ? AGENT : a.key) : NOBODY);

/** Any of the values picked in a field, and every field that has one. */
export function passes(item: BoardItem, f: BoardFilter): boolean {
  const among = (wanted: readonly string[], value: string) => !wanted.length || wanted.includes(value);
  return among(f.state, shownIn(item)) && among(f.assignee, assigneeKey(item.assignee))
    && among(f.priority, item.priority) && (!f.labels.length || item.labels.some((l) => f.labels.includes(l)));
}

export function toggled(f: BoardFilter, field: FilterField, value: string): BoardFilter {
  const had = f[field] as string[];
  return { ...f, [field]: had.includes(value) ? had.filter((v) => v !== value) : [...had, value] };
}

/** The labels in use on a product, with the ones already picked: a filter on a
 *  label nothing wears any more can still be taken off. */
export function labelsOn(items: readonly BoardItem[], picked: readonly string[] = []): string[] {
  return [...new Set([...items.flatMap((i) => i.labels), ...picked])].sort((a, b) => a.localeCompare(b));
}

// ── one column at a time ────────────────────────────────────────────────────

const finished = (i: BoardItem): number => i.moved_at ?? i.updated_at ?? 0;
/** The order somebody put them in, what is being checked after what is still
 *  being written; a new item is the first of its place. */
const byHand = (a: BoardItem, b: BoardItem): number => (
  (a.column === 'review' ? 1 : 0) - (b.column === 'review' ? 1 : 0)
  || a.position - b.position || (b.seq ?? 0) - (a.seq ?? 0));
/** …and the finished ones newest first: the only question about finished work
 *  is what was finished last. */
const byEnd = (a: BoardItem, b: BoardItem): number => finished(b) - finished(a) || byHand(a, b);

export interface BoardColumnView {
  /** The chips: every column, or only the ones the filter asks for. */
  chips: { key: DivanColumn; label: Key; count: number }[];
  /** The chosen one, which is a chip that is there. */
  on: DivanColumn;
  items: BoardItem[];
  /** What Done keeps folded away under it; empty on every other column. */
  cancelled: BoardItem[];
}

/** How far the row of chips is scrolled for the chosen one to be whole: as far
 *  as it is now when nothing of it is cut off. */
export function chipInView(offset: number, width: number, chip: { x: number; width: number }): number {
  const EDGE = 16;
  const left = Math.max(0, chip.x - EDGE);
  return left < offset ? left : Math.max(offset, chip.x + chip.width + EDGE - width);
}

/** One product's board with one column open. */
export function columnView(snap: BoardSnapshot, project: string, filter: BoardFilter, wanted: DivanColumn): BoardColumnView {
  // The board is the active sprint's, where the product has one, and never an
  // epic's: those are planned on the panel's roadmap.
  const sprint = activeSprint(snap, project);
  const mine = snap.items.filter((i) => i.project_id === project && passes(i, filter) && kindOf(i) !== 'epic'
    && (!sprint || i.sprint_id === sprint.id));
  const shown = BOARD_COLUMNS.filter((c) => !filter.state.length || filter.state.includes(c));
  const on = shown.includes(wanted) ? wanted : shown[0];
  const of = (c: DivanColumn) => mine.filter((i) => !i.cancelled && shownIn(i) === c);
  return {
    chips: shown.map((key) => ({ key, label: BOARD_LABEL[key], count: of(key).length })),
    on,
    items: of(on).sort(on === 'done' ? byEnd : byHand),
    cancelled: on === 'done' ? mine.filter((i) => i.cancelled).sort(byEnd) : [],
  };
}

/** What a column was drawn with, so the next poll does not deal it again: the
 *  cards, and the cancelled ones under the fold. */
export interface Held { key: string; ids: string[]; folded: string[] }

/** A column as it is already on the screen, over what it would be now. `key` is
 *  everything a person chose (product, column, filter, this visit): while it is
 *  the same, a card stays where it is, with its new state on it, even if its
 *  item left the column, and one that came in goes to the end. */
export function holding(was: Held | null, key: string, now: Pick<BoardColumnView, 'items' | 'cancelled'>,
                        all: readonly BoardItem[]): Held {
  const ids = (list: readonly BoardItem[]) => list.map((i) => i.id);
  if (!was || was.key !== key) return { key, ids: ids(now.items), folded: ids(now.cancelled) };
  const there = new Set(ids(all));
  const had = new Set([...was.ids, ...was.folded]);
  const over = (kept: string[], list: readonly BoardItem[]) => (
    [...kept.filter((id) => there.has(id)), ...ids(list).filter((id) => !had.has(id))]);
  return { key, ids: over(was.ids, now.items), folded: over(was.folded, now.cancelled) };
}

/** The items of a held list, as they are now. */
export function heldItems(ids: readonly string[], all: readonly BoardItem[]): BoardItem[] {
  const by = new Map(all.map((i) => [i.id, i]));
  return ids.map((id) => by.get(id)).filter((i): i is BoardItem => !!i);
}

// ── who may ─────────────────────────────────────────────────────────────────

/** The daemon's `may` for moving and editing: the admin anything, and anybody
 *  else a person's item that is theirs, or that they wrote and nobody has. */
export function mayChange(you: BoardYou, item: BoardItem): boolean {
  if (you.admin) return true;
  if (item.assignee?.kind === 'agent' || item.request_state != null) return false;
  return !!you.key && (item.assignee ? item.assignee.key === you.key : item.created_by === you.key);
}

/** Who may be given an item: everybody on the board, the agent, and nobody. An
 *  item with a ticket in the queue stays the agent's. */
export function assignees(snap: BoardSnapshot, item?: Pick<BoardItem, 'ticket'>): BoardAssignee[] {
  if (item?.ticket != null) return [{ kind: 'agent' }];
  return [{ kind: 'agent' }, ...snap.people.map((p) => ({ kind: 'person' as const, ...p })), null];
}

/** What the item screen offers this caller. */
export interface Controls {
  /** The state pill is a control. A cancelled item is put away under Done
   *  whatever column it is in, so there is nowhere to move it. */
  move: boolean;
  /** The details can be changed… */
  change: boolean;
  /** …the assignee among them. */
  assign: boolean;
  /** The answers and the reply. */
  answer: boolean;
  /** Approve and Reject: only on a request nobody has decided. */
  decide: boolean;
  /** Whose turn it is, for everybody whose turn it is not. */
  waitingFor: string | null;
}

export function controls(snap: Pick<BoardSnapshot, 'you' | 'admin'>, item: BoardItem): Controls {
  const change = mayChange(snap.you, item);
  return {
    move: change && !item.cancelled,
    change,
    assign: change && item.ticket == null,
    answer: snap.you.admin && item.asking,
    decide: snap.you.admin && item.request_state === 'new',
    waitingFor: !snap.you.admin && needsSomebody(item) ? snap.admin.name : null,
  };
}

/** The question the item is drawn with. One that somebody answered from
 *  elsewhere stays while there is an unsent reply under it: taking it away
 *  would take the words being typed with it. */
export function questionShown(now: string | null, had: string | null, reply: string): string | null {
  return now ?? (reply.trim() ? had : null);
}

/** The daemon keeps five labels on an item, of at most 24 characters each. */
export const MAX_LABELS = 5;
export const MAX_LABEL = 24;

/** An item's labels with one put on, or taken off again. */
export function labelled(had: readonly string[], label: string): string[] {
  const l = label.trim().replace(/\s+/g, ' ').slice(0, MAX_LABEL);
  if (!l) return [...had];
  if (had.includes(l)) return had.filter((x) => x !== l);
  return had.length < MAX_LABELS ? [...had, l] : [...had];
}

// ── an English title, for the queue ─────────────────────────────────────────

/** Whether the queue would refuse this as a ticket's title (`check_title` in
 *  the daemon's ustabasi.py): the letters only Turkish has. A card's own title
 *  may be written with them; the ticket filed from it may not. */
const TURKISH_ONLY = new RegExp(`[${String.fromCharCode(
  0xe7, 0x11f, 0x131, 0xf6, 0x15f, 0xfc, 0xc7, 0x11e, 0x130, 0xd6, 0x15e, 0xdc)}]`);
export const notEnglish = (title: string): boolean => TURKISH_ONLY.test(title);

/** Whether the details ask for one: the agent has it, the queue does not yet,
 *  and its own title would be refused there. */
export const owesEnglish = (item: BoardItem): boolean => (
  item.assignee?.kind === 'agent' && item.ticket == null && !item.cancelled && notEnglish(item.title));

// ── a new one ───────────────────────────────────────────────────────────────

/** What quick create holds while it is being written. */
export interface NewItem {
  project: string; title: string; summary: string;
  /** Whose it is: a person's, or the agent's. */
  agent: boolean;
  /** The person, `NOBODY` where it is nobody's yet. */
  person: string;
  /** The English title, for an agent's item whose own is not. */
  english: string;
  priority: BoardPriority; labels: string[];
  /** Where it lands; null is the place its kind goes to. */
  column: DivanColumn | null;
}

export const newItem = (snap: BoardSnapshot, project: string): NewItem => ({
  project, title: '', summary: '', agent: false, person: snap.you.key, english: '',
  priority: 'medium', labels: [], column: null,
});

/** The columns a new item may land in, the first its own. Only the admin has a
 *  choice. The agent's starts at Queued and never in progress or finished:
 *  writing one down files no ticket, so it would say work that nobody does. */
export function landings(snap: Pick<BoardSnapshot, 'you'>, agent: boolean): DivanColumn[] {
  if (!snap.you.admin) return ['ice_box'];
  return agent ? ['queued', 'ice_box'] : ['ice_box', 'queued', 'in_progress', 'done'];
}

export const landing = (snap: Pick<BoardSnapshot, 'you'>, d: NewItem): DivanColumn => {
  const may = landings(snap, d.agent);
  return d.column && may.includes(d.column) ? d.column : may[0];
};

/** Whether the one extra field is asked for. */
export const asksEnglish = (d: Pick<NewItem, 'agent' | 'title'>): boolean => d.agent && notEnglish(d.title);

/** `board.item.create`, or null while there is nothing to send. The English
 *  title may wait: an item is filed with the queue when it is started, and the
 *  daemon asks for it then (`needs_english_title`). */
export function createOf(snap: Pick<BoardSnapshot, 'you'>, d: NewItem): Record<string, unknown> | null {
  const title = d.title.trim().replace(/\s+/g, ' ');
  const english = d.english.trim();
  if (!title || !d.project) return null;
  const asks = asksEnglish(d);
  if (asks && notEnglish(english)) return null;
  return {
    project_id: d.project, title, summary: d.summary.trim(), priority: d.priority, labels: d.labels,
    column: landing(snap, d),
    assignee: d.agent ? { kind: 'agent' } : { kind: 'person', ...(d.person ? { key: d.person } : {}) },
    ...(asks && english ? { ticket_title: english } : {}),
  };
}

// ── what happened to an item ────────────────────────────────────────────────

/** One line of the activity. An event is somebody's name and a phrase; a
 *  comment is somebody's own words. */
export type ActivityRow =
  | { id: string; at: number; kind: 'event'; who: Said | string; what: Said; tone: Tone; mark: string; note: string }
  | { id: string; at: number; kind: 'comment'; who: string; mine: boolean; text: string };

const REQUEST_PHRASE: Record<string, [Key, Tone, string]> = {
  new: ['boReqNew', 'amber', STATE_MARK.asking],
  approved: ['boReqApproved', 'run', STATE_MARK.done],
  rejected: ['boReqRejected', 'red', STATE_MARK.stuck],
  queued: ['boReqQueued', 'ink3', '·'],
  done: ['boReqDone', 'run', STATE_MARK.done],
};

/** What a finished step of a ticket's run is called, and whose it is. The daemon
 *  sends `{stage, outcome}` and no sentence. Null is a step nobody reads about:
 *  one still going (it would move when it ends), and the queue's own sorting. */
function stepPhrase(d: Record<string, any>): { who: Key; key: Key; tone: Tone; mark: string } | null {
  if (!d.outcome || d.ended_at == null) return null;
  // Whoever of them stopped to ask, the question is put by the agent on it.
  if (d.outcome === 'blocked') return { who: 'exCoder', key: 'boAsked', tone: 'amber', mark: STATE_MARK.asking };
  if (d.stage !== 'worker' && d.stage !== 'check' && d.stage !== 'verifier') return null;
  const who: Key = d.stage === 'worker' ? 'exCoder' : 'voiceVerifier';
  if (d.outcome === 'ok') {
    return d.stage === 'worker' ? { who, key: 'boBuilt', tone: 'ink3', mark: '·' }
      : { who, key: d.stage === 'check' ? 'boTestsPassed' : 'boChecked', tone: 'run', mark: STATE_MARK.done };
  }
  if (d.outcome === 'rejected') return { who, key: 'boSentBack', tone: 'red', mark: STATE_MARK.stuck };
  if (d.outcome === 'failed' && d.stage !== 'verifier') {
    return { who, key: d.stage === 'check' ? 'boTestsFailed' : 'boBuildFailed', tone: 'red', mark: STATE_MARK.stuck };
  }
  return { who, key: 'stopped', tone: 'ink3', mark: STATE_MARK.quiet };
}

type Names = Pick<BoardSnapshot, 'you' | 'admin' | 'people'>;

/** What a person is called; the key where nobody here has a name for it. */
export function nameOf(snap: Names, key: string): string {
  return [snap.you, snap.admin, ...snap.people].find((p) => p.key === key)?.name || key;
}

/** An item's activity, oldest first, as lines that only ever get longer: a step
 *  is said once it has ended, at the time it ended, so nothing already read
 *  changes place. `say` writes a key in the reader's language, for the words
 *  that go inside a phrase. */
export function activity(snap: Names, detail: Pick<BoardItemDetail, 'activity' | 'request'>,
                         say: (key: Key) => string): ActivityRow[] {
  const assignee = (a: any): string => (!a ? '' : a.kind === 'agent' ? say('exCoder') : a.key ? nameOf(snap, a.key) : '');
  const columnName = (c: BoardColumn): string => say(BOARD_LABEL[c === 'review' ? 'in_progress' : c] ?? 'boBacklog');
  const rows: ActivityRow[] = [];
  detail.activity.forEach((e: BoardEvent, n: number) => {
    const d = e.data ?? {};
    const id = e.id != null ? `e${e.id}` : `s${d.stage}:${d.round}:${d.at ?? e.at ?? n}`;
    const at = (e.kind === 'step' ? d.ended_at : null) ?? e.at ?? 0;
    if (e.kind === 'comment' || e.kind === 'answer') {
      rows.push({ id, at, kind: 'comment', who: nameOf(snap, e.who), mine: e.who === snap.you.key, text: String(d.text ?? '') });
      return;
    }
    const put = (what: Said, tone: Tone = 'ink3', mark = '·', who: Said | string = e.who ? nameOf(snap, e.who) : { key: 'exCoder' }, note = '') => {
      rows.push({ id, at, kind: 'event', who, what, tone, mark, note });
    };
    switch (e.kind) {
      case 'created': put({ key: 'boCreated' }); return;
      case 'moved': {
        // Being checked is in progress to a person, so going there is no move.
        const to = columnName(d.to);
        if (columnName(d.from) === to) return;
        const started = d.to === 'in_progress';
        put({ key: 'boMoved', params: { column: to } }, started ? 'run' : 'ink3', started ? STATE_MARK.running : '·');
        return;
      }
      case 'assignee': {
        const name = assignee(d.to);
        put(name ? { key: 'boAssigned', params: { name } } : { key: 'boUnassigned' });
        return;
      }
      case 'priority':
        put({ key: 'boPrioritySet', params: { priority: say(PRIORITY_LABEL[d.to as BoardPriority] ?? 'none') } });
        return;
      case 'labels':
        put(d.to?.length ? { key: 'boLabelsSet', params: { labels: d.to.join(', ') } } : { key: 'boLabelsNone' });
        return;
      case 'request': {
        const [key, tone, mark] = REQUEST_PHRASE[d.state] ?? [];
        if (!key) return;
        // The tool that keeps the requests does not always say who: asking is
        // the person's who sent it, and deciding is the admin's.
        const by = e.who || (d.state === 'new' ? detail.request?.person : d.state === 'queued' ? '' : snap.admin.key) || '';
        put({ key }, tone, mark, by ? nameOf(snap, by) : { key: 'exCoder' }, d.state === 'rejected' ? String(d.note ?? '').trim() : '');
        return;
      }
      case 'step': {
        const p = stepPhrase(d);
        if (p) put({ key: p.key }, p.tone, p.mark, { key: p.who });
        return;
      }
      // A kind this build has never heard of: what it means is not guessable.
    }
  });
  return rows.map((r, i) => ({ r, i })).sort((a, b) => a.r.at - b.r.at || a.i - b.i).map((x) => x.r);
}

/** When a line happened, in as few characters as still say which day: the
 *  clock today, the weekday this week, the date before that. */
export function when(at: number, now: number, loc: string): string {
  const d = new Date(at * 1000), n = new Date(now * 1000);
  if (d.toDateString() === n.toDateString()) {
    return d.toLocaleTimeString(loc, { hour: '2-digit', minute: '2-digit', hour12: false });
  }
  return now - at < 6 * DAY ? d.toLocaleDateString(loc, { weekday: 'short' })
    : d.toLocaleDateString(loc, { day: 'numeric', month: 'short' });
}

// ── what the item screen keeps still ────────────────────────────────────────

/** How tall the activity is at the least. It takes what the screen has left and
 *  scrolls inside itself, so the number of entries never changes its height. */
export const ACTIVITY_MIN = 160;

/** Whether a change to the activity goes to the newest line: the first time it
 *  is drawn, and when the last line is something this person just said. A poll
 *  that brought somebody else's line leaves the reader where they are. */
export function toNewest(had: string | null, rows: readonly ActivityRow[], sent: boolean): boolean {
  const last = rows[rows.length - 1];
  if (!last) return false;
  return had == null || (sent && last.id !== had && last.kind === 'comment' && last.mine);
}

// ── planning ────────────────────────────────────────────────────────────────

export const KINDS: readonly BoardKind[] = ['epic', 'story', 'task', 'bug', 'subtask'];
export const KIND_LABEL: Record<BoardKind, Key> = {
  epic: 'plEpic', story: 'plStory', task: 'plTask', bug: 'plBug', subtask: 'plSubtask',
};
export const kindOf = (item: BoardItem): BoardKind => item.kind ?? 'task';

export const sprintsOf = (snap: BoardSnapshot, project: string): BoardSprint[] => (
  (snap.sprints ?? []).filter((s) => s.project_id === project));
export const activeSprint = (snap: BoardSnapshot, project: string): BoardSprint | null => (
  sprintsOf(snap, project).find((s) => s.state === 'active') ?? null);

/** The daemon's order in a sprint or the backlog (`divan.plan_order`): the
 *  unplaced first, newest on top, then the placed by rank. */
export function planOrder(a: BoardItem, b: BoardItem): number {
  const ra = a.rank ?? null;
  const rb = b.rank ?? null;
  if (ra == null || rb == null) return ra == null && rb == null ? b.created_at - a.created_at : ra == null ? -1 : 1;
  return ra - rb;
}

/** The backlog, top to bottom: the active sprint, the planned ones from the
 *  soonest, then what is in none and not done. */
export function backlogSections(snap: BoardSnapshot, project: string): { sprint: BoardSprint | null; items: BoardItem[] }[] {
  const open = sprintsOf(snap, project).filter((s) => s.state !== 'closed')
    .sort((a, b) => (a.state === 'active' ? -1 : b.state === 'active' ? 1 : a.seq - b.seq));
  const cards = snap.items.filter((i) => i.project_id === project && kindOf(i) !== 'epic' && !i.cancelled);
  return [
    ...open.map((sprint) => ({ sprint, items: cards.filter((i) => i.sprint_id === sprint.id).sort(planOrder) })),
    { sprint: null, items: cards.filter((i) => !i.sprint_id && shownIn(i) !== 'done').sort(planOrder) },
  ];
}
