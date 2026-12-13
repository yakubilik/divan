/** What a product's board says, kept out of the screen that draws it.
 *
 *  Web12 W2 and Web13 W4 are the board on the desktop — four columns abreast,
 *  a ticket in each one carrying who is on it and what that worker last did,
 *  and the question one of them stopped to ask open beside it. The two frames
 *  are the same board in the two themes and differ in nothing else.
 *
 *  Three rules it is written under, and they are the Dashboard's own:
 *
 *   · **the open board is what a merged view carries.** The daemon leaves
 *     `done` out of `snapshot.cards` — that column grows for ever — and sends
 *     the number instead. So every column says how much of itself it is not
 *     carrying, the way the frame's own columns do (`+ 45 more`): on Done that
 *     is all of it, and on the other three it is normally nothing.
 *   · **nothing on a ticket is composed here.** The words under a name are the
 *     design's (`EXECUTORS`), the mark is the state the mirror wrote, and a
 *     card with nothing to say carries no mark rather than an invented one.
 *     There is no progress figure anywhere in the protocol, so the frame's
 *     `Running 3/5` is drawn as `Running` and a fraction nobody measured is not
 *     drawn at all.
 *   · **a card that has been moved stays moved.** A drop is answered by the
 *     machine that holds the board, and the board is re-read on a slow timer;
 *     between the two the card is where the cursor put it, which is what
 *     `moved` is. The daemon's own rule, in its words: a card that springs back
 *     under a thumb is worse than one carrying a line saying why nothing
 *     started.
 *
 *  Held without a browser by `scripts/test-board.mjs`.
 */
import type {
  BoardEvent, BoardItem, BoardItemDetail, BoardPriority, BoardProject, BoardSnapshot, BoardYou, DivanColumn,
} from './protocol';
import type { MergedCard, MergedProject } from './divan';
import { stuck, waiting } from './divan';
import { clock, executorWord, type Ago } from './overview';
import { executorFace, idOf } from './sessions';
import { EXECUTORS, STATE_MARK, STATE_TONE, type State, type Tone } from './theme';
import { short } from './compose';
import { day } from './project';
import { question } from './ticket';
import { locale, t as tl, type Key } from './i18n';

/** Where a card has been put but the machine has not said so yet, by card id. */
export type Moves = Record<string, DivanColumn>;

// ── the mark in a ticket's corner ───────────────────────────────────────────

/** What a ticket says about itself at the top right: `? Asking you`, `■ Stuck
 *  1h 12m`, `● Running`. */
export interface CardMark { state: State; label: string; tone: Tone }

/** Which tone that mark takes. A state's own (`STATE_TONE`), with the one
 *  exception Web12 W2 is explicit about: a card waiting on *you* is quiet on
 *  the board — `○ Waiting on you` in `ink2`, no wash — where in a summary line
 *  it is amber. A column of amber cards would say four things are asking when
 *  one is. */
const QUIET_ON_A_CARD: Partial<Record<State, Tone>> = { yours: 'ink2' };

const faced = (state: State, label: string): CardMark => (
  { state, label, tone: QUIET_ON_A_CARD[state] ?? STATE_TONE[state] });

export function cardMark(card: MergedCard, now: number, ago: Ago): CardMark | null {
  const at = card.agent_status_at;
  const since = at == null ? '' : ` ${ago(Math.max(0, now - at))}`;
  if (card.column === 'done') return faced('done', tl('loginDone'));
  if (stuck(card)) {
    return faced('stuck', `${card.agent_status === 'failed' ? tl('noticeFailed') : tl('overviewStuck')}${since}`);
  }
  if (card.agent_status === 'asking') return faced('asking', tl('boardAskingYou'));
  if (card.agent_status === 'running') return faced('running', `${tl('overviewRunning')}${since}`);
  if (card.agent_status === 'verified') return faced('done', tl('boardPassedReview'));
  if (card.agent_status === 'cancelled') return faced('quiet', tl('boardCancelled'));
  // Dragged into In Progress, and the queue has been told to take it next —
  // but there are only so many slots, so it is still waiting. Without this the
  // card says nothing at all, which is what made dragging one read as a drag
  // that did nothing.
  if (card.column === 'in_progress' && card.ustabasi_id != null
      && (card.agent_status ?? 'queued') === 'queued') {
    return faced('quiet', tl('boardNextUp'));
  }
  // A person's own card, which is the fourth state the board's summary line
  // counts. Queued is the fifth and carries no mark: the frame's Queued column
  // is four plain cards.
  if (waiting(card)) return faced('yours', tl('boardWaitingOnYou'));
  return null;
}

// ── one ticket ──────────────────────────────────────────────────────────────

/** A card as the board draws it. */
export interface Ticket {
  card: MergedCard;
  /** The square, and the two lines beside it. */
  face: string;
  who: string;
  kind: string;
  mark: CardMark | null;
  /** It needs a person before anything else happens to it — the daemon's own
   *  rule — so pressing it opens that conversation. */
  waiting: boolean;
  /** Nothing runs on it: Web12 W2 draws it as an outline rather than a
   *  surface. */
  hollow: boolean;
  /** The window this card is, where the reader asks for it. */
  session: string;
  /** The `dv-status` word: what is actually happening to it. */
  status: Status | null;
  /** The one sentence under the title, where there is one worth a line: what
   *  the agent asked, or why it stopped. Empty otherwise. */
  line: string;
  /** The mono corner: machine · how long, or the day it was finished. */
  meta: string;
}

// ── the status word ─────────────────────────────────────────────────────────

/** The `dv-status` modifier a word is drawn with (HANDOVER §3). */
export type StatusKind = 'run' | 'ask' | 'stuck' | 'review' | 'idle' | 'done';

export interface Status { kind: StatusKind; word: string }

/** What is actually happening to a card, in one word, and only what the board
 *  knows: no fraction is drawn after `testing`, because nothing on the wire
 *  counts a verifier's checks. A card in Ice Box carries none. */
export function status(card: MergedCard): Status | null {
  if (card.column === 'done') {
    if (card.agent_status === 'cancelled') return { kind: 'idle', word: tl('endedCancelled') };
    return { kind: 'done', word: tl('endedDone') };
  }
  if (card.agent_status === 'failed') return { kind: 'stuck', word: tl('endedFailed') };
  if (card.agent_status === 'blocked') return { kind: 'stuck', word: tl('wordStuck') };
  if (card.agent_status === 'asking') return { kind: 'ask', word: tl('wordAsking') };
  if (card.column === 'review') return { kind: 'review', word: tl('wordTesting') };
  if (card.agent_status === 'running') return { kind: 'run', word: tl('wordRunning') };
  if (card.agent_status === 'verified') return { kind: 'done', word: tl('wordPassed') };
  if (card.agent_status === 'cancelled') return { kind: 'idle', word: tl('endedCancelled') };
  if (card.column === 'in_progress' && card.executor === 'human') return { kind: 'idle', word: tl('chipYours') };
  // Dropped into In Progress and filed with the queue, which has not started it.
  if (card.column === 'in_progress' && card.ustabasi_id != null) return { kind: 'idle', word: tl('boardNextUp2') };
  if (card.column === 'queued') return { kind: 'idle', word: tl('wordWaiting') };
  return null;
}

export function ticket(card: MergedCard, now: number, ago: Ago): Ticket {
  const face = executorFace(card);
  const known = EXECUTORS[face];
  const branch = (card.branch || '').trim();
  const st = status(card);
  const stamp = card.agent_status_at ?? card.moved_at ?? null;
  return {
    card,
    face,
    // A branch agent is named by its branch — that is what it is — and falls
    // back to the word for the kind where the card carries no branch.
    who: card.executor === 'branch_agent' && branch ? branch : executorWord(card.executor),
    kind: card.executor === 'branch_agent' && !known && branch
      ? tl('machineBranchAgent', { branch })
      : (known ?? EXECUTORS.unassigned).kind,
    mark: cardMark(card, now, ago),
    waiting: waiting(card),
    hollow: card.executor === 'human',
    session: idOf(card),
    status: st,
    line: st && (st.kind === 'ask' || st.kind === 'stuck') ? (card.agent_detail || '').trim() : '',
    meta: card.column === 'done'
      ? day(card.moved_at ?? card.updated_at)
      : card.column === 'ice_box' || card.column === 'queued'
        ? [card.column === 'queued' ? executorWord(card.executor) : '', card.created_at ? short(now - card.created_at) : '']
          .filter(Boolean).join(' · ')
        : [card.machine || card.hostName, stamp != null ? short(now - stamp) : ''].filter(Boolean).join(' · '),
  };
}

// ── the four columns ────────────────────────────────────────────────────────

/** The four columns a person sees (HANDOVER §4.3), with the aside each head
 *  carries. Review is the queue's own word for a ticket a second agent is
 *  checking; to a person that card is still In Progress, and its status says
 *  `testing` — the column is the intent and the status is what is true. */
export const BOARD: { key: DivanColumn; label: string; sub: string }[] = [
  { key: 'ice_box', get label() { return tl('overviewIceBox'); }, get sub() { return tl('boardSubSomeday'); } },
  { key: 'queued', get label() { return tl('overviewQueued'); }, get sub() { return tl('boardSubTopNext'); } },
  { key: 'in_progress', get label() { return tl('overviewInProgress'); }, get sub() { return tl('boardSubDropStart'); } },
  { key: 'done', get label() { return tl('loginDone'); }, get sub() { return tl('boardThisMonth'); } },
];

/** The column a card is drawn in: review folds into In Progress. */
export const shown = (column: DivanColumn): DivanColumn => (column === 'review' ? 'in_progress' : column);

/** How many finished cards Done draws before `Show N more`. */
export const DONE_SHOWN = 3;

export interface BoardColumn {
  key: DivanColumn;
  label: string;
  /** The cards in it, in the order somebody put them in; Done newest first. */
  tickets: Ticket[];
  /** How many there are. Done is this month's cards, which is all of Done a
   *  machine sends (`DONE_WINDOW_S`): the number is never a total of work
   *  finished last March sitting over a list of this month's. The other three
   *  are the machines' own counts, which a machine sends whole. */
  count: number;
  sub: string;
  /** Work is happening in it. */
  live: boolean;
  /** Cards a machine counted and did not send: `+ 3 more`. Empty normally. */
  more: string;
}

export function columns(p: MergedProject, now: number, ago: Ago, moved: Moves = {}): BoardColumn[] {
  const at = (c: MergedCard) => shown(moved[c.id] ?? c.column);
  return BOARD.map(({ key, label, sub }) => {
    const cards = p.cards.filter((c) => at(c) === key)
      .sort((a, b) => key === 'done'
        ? ((b.moved_at ?? 0) - (a.moved_at ?? 0)) || a.title.localeCompare(b.title)
        // Review after the cards still being written, each in its own order.
        : (a.column === 'review' ? 1 : 0) - (b.column === 'review' ? 1 : 0)
          || a.position - b.position || a.title.localeCompare(b.title));
    const said = key === 'done' ? 0
      : (p.counts[key] ?? 0) + (key === 'in_progress' ? p.counts.review ?? 0 : 0);
    const hidden = Math.max(0, said - p.cards.filter((c) => shown(c.column) === key).length);
    return {
      key,
      label,
      tickets: cards.map((c) => ticket(c, now, ago)),
      count: cards.length + hidden,
      sub,
      live: cards.some((c) => c.agent_status === 'running'),
      more: hidden ? tl('plusNMore', { n: hidden }) : '',
    };
  });
}

/** The four numbers of the project page's board summary, off the same columns
 *  the board draws — one reading of the board, not two. */
export function counts(p: MergedProject, now: number, ago: Ago): { key: DivanColumn; label: string; n: number; sub: string }[] {
  const subs: Partial<Record<DivanColumn, string>> = { queued: tl('boardNextUp2'), in_progress: tl('boardAgentsWorking') };
  return columns(p, now, ago).map((c) => ({ key: c.key, label: c.label, n: c.count, sub: subs[c.key] ?? c.sub }));
}

/** `In progress now`: the In Progress column's cards with their real status,
 *  worst first, at most five. */
export const NOW_MAX = 5;

export function inProgress(p: MergedProject, now: number, ago: Ago): Ticket[] {
  const rank = (t: Ticket) => ({ stuck: 0, ask: 1, review: 2, run: 3 } as Record<string, number>)[t.status?.kind ?? ''] ?? 4;
  return columns(p, now, ago)[2].tickets
    .map((t, i) => ({ t, i }))
    .sort((a, b) => rank(a.t) - rank(b.t) || a.i - b.i)
    .slice(0, NOW_MAX)
    .map((x) => x.t);
}

/** Whether this column would take the card in the air. Its own will not: the
 *  daemon reads a move into the column a card is already in as no move at all,
 *  so an outline offering one would be an affordance that cannot land. */
export function takes(column: DivanColumn, from: DivanColumn | null): boolean {
  return from != null && from !== column;
}

/** The moves still waiting on a machine, with the ones it has agreed to — or
 *  has lost the card of — dropped. Kept as a function so that the screen holds
 *  one rule about when an overlay stops being true rather than two. */
export function settled(moved: Moves, cards: MergedCard[]): Moves {
  const out: Moves = {};
  for (const [id, column] of Object.entries(moved)) {
    const card = cards.find((c) => c.id === id);
    if (card && card.column !== column) out[id] = column;
  }
  return out;
}

// ── the company board ───────────────────────────────────────────────────────
//
// What `screens/Board.tsx` draws from `board.snapshot`: one board everybody who
// shares a computer reads, its people's items and the agent's. Everything that
// is a judgement about it is here; the screen only draws.

/** The column an item is drawn in. Two things fold into another: an item the
 *  queue is checking (`review`) is In progress to a person, and a cancelled one
 *  is put away under Done wherever it was. */
export type BoardState = 'ice_box' | 'queued' | 'in_progress' | 'done';

export const BOARD_STATES: readonly BoardState[] = ['ice_box', 'queued', 'in_progress', 'done'];

/** The List's groups, what is being worked on first. */
export const LIST_STATES: readonly BoardState[] = ['in_progress', 'queued', 'ice_box', 'done'];

const STATE_NAME: Record<BoardState, Key> = {
  ice_box: 'boardBacklog', queued: 'boardQueued', in_progress: 'boardInProgress', done: 'boardDone',
};
export const stateName = (state: BoardState): string => tl(STATE_NAME[state]);

export const stateOf = (item: BoardItem): BoardState => (
  item.cancelled ? 'done' : shown(item.column) as BoardState);

// ── what a card wears ───────────────────────────────────────────────────────

/** The small round icon: the column's own, but for what is true of one item and
 *  not of its column. */
export type StateIcon = 'backlog' | 'queued' | 'progress' | 'review' | 'asking' | 'stuck' | 'done' | 'cancelled';

export const COLUMN_ICON: Record<BoardState, StateIcon> = {
  ice_box: 'backlog', queued: 'queued', in_progress: 'progress', done: 'done',
};

export function stateIcon(item: BoardItem): StateIcon {
  if (item.cancelled) return 'cancelled';
  if (item.column === 'done') return 'done';
  if (item.asking) return 'asking';
  if (stateOf(item) === 'in_progress' && (item.status === 'failed' || item.status === 'blocked')) return 'stuck';
  if (item.column === 'review') return 'review';
  return COLUMN_ICON[stateOf(item)];
}

const ICON_NAME: Record<StateIcon, Key> = {
  backlog: 'boardBacklog', queued: 'boardQueued', progress: 'boardInProgress', review: 'boardInReview',
  asking: 'wordAsking', stuck: 'overviewStuck', done: 'boardDone', cancelled: 'boardCancelled',
};
export const iconName = (icon: StateIcon): string => tl(ICON_NAME[icon]);

/** Somebody has to look: the agent is asking, or a request waits for the admin.
 *  The amber edge and the amber dot, and nothing else. */
export const needsSomebody = (item: BoardItem): boolean => item.asking || item.waiting_approval;

export const PRIORITIES: readonly BoardPriority[] = ['urgent', 'high', 'medium', 'low', 'none'];
const PRIORITY_NAME: Record<BoardPriority, Key> = {
  urgent: 'boardUrgent', high: 'boardHigh', medium: 'boardMedium', low: 'boardLow', none: 'none',
};
export const priorityName = (p: BoardPriority): string => tl(PRIORITY_NAME[p]);

/** How many of the three bars are lit. */
export const bars = (p: BoardPriority): number => ({ urgent: 3, high: 3, medium: 2, low: 1, none: 0 })[p];

/** A person's letter. */
export const initial = (name: string): string => ([...name.trim()][0] ?? '').toUpperCase();

/** The labels a property row has room for, in characters, and how many it left
 *  out: the row is one line, so a fifth label is a number rather than a second
 *  one. The first is always shown; the drawing shortens it. */
export function labelsFor(labels: readonly string[], room: number): { shown: string[]; more: number } {
  const out: string[] = [];
  let used = 0;
  for (const label of labels) {
    used += label.length + 4;
    if (out.length && used > room) break;
    out.push(label);
  }
  return { shown: out, more: labels.length - out.length };
}

/** What a card draws of an item. Two items that say the same here are the same
 *  card: a poll that only renumbers a column redraws nothing in it. */
export const face = (item: BoardItem): string => JSON.stringify([
  item.ref, item.title, stateIcon(item), item.priority, item.labels, item.assignee, needsSomebody(item), item.kind ?? 'task']);

// ── who may ─────────────────────────────────────────────────────────────────

/** Whether this caller may move an item: the daemon's own rule (`may` in
 *  divan.py), said again here only so that a card nobody will let go is not
 *  picked up. The daemon decides; a refusal of its is final. */
export function mayMove(you: BoardYou, item: BoardItem): boolean {
  if (you.admin) return true;
  if (item.assignee?.kind === 'agent' || item.request_state != null) return false;
  return !!you.key && (item.assignee ? item.assignee.key === you.key : item.created_by === you.key);
}

/** …and whether a card can be picked up: a cancelled one is put away under
 *  Done whatever column it is in, so there is nowhere to drop it. */
export const mayLift = (you: BoardYou, item: BoardItem): boolean => !item.cancelled && mayMove(you, item);

/** What an open item offers this caller: the daemon's rules again, so that
 *  nothing is drawn that would only be refused. */
export interface BoardControls {
  /** The state is a choice. */
  move: boolean;
  /** Priority and labels are… */
  edit: boolean;
  /** …and who has it: an item with a ticket in the queue stays the agent's. */
  assign: boolean;
  /** The answers and the reply box. */
  answer: boolean;
  /** Approve and Reject, on a request nobody has decided. */
  decide: boolean;
  /** The ticket's own page, which is the admin's. */
  expand: boolean;
  /** Whose turn it is, for everybody whose turn it is not. */
  waitingFor: string | null;
}

export function controls(board: Pick<BoardSnapshot, 'you' | 'admin' | 'projects'>, item: BoardItem): BoardControls {
  const { you, admin, projects } = board;
  const edit = mayMove(you, item);
  const agent = item.assignee?.kind === 'agent';
  return {
    move: mayLift(you, item), edit, assign: edit && item.ticket == null,
    answer: you.admin && item.asking,
    decide: you.admin && item.request_state === 'new',
    // What has no ticket yet is read on its product's page, and the holding
    // place has none.
    expand: you.admin && agent && (item.ticket != null || projects.some((p) => p.id === item.project_id && !p.hidden)),
    waitingFor: !you.admin && needsSomebody(item) ? admin.name : null,
  };
}

/** Where an item this caller writes down lands: the daemon puts anybody's but
 *  the admin's in the Backlog. */
export const landsIn = (you: BoardYou, wanted: BoardState): BoardState => (you.admin ? wanted : 'ice_box');

/** Whether the queue would take this as a ticket's title (`check_title` in the
 *  daemon's ustabasi.py): none of the letters only Turkish uses. Escapes, so
 *  this file carries none of them. */
export const isEnglish = (title: string): boolean => (
  !/[\u00e7\u011f\u0131\u00f6\u015f\u00fc\u00c7\u011e\u0130\u00d6\u015e\u00dc]/.test(title));

// ── an open item ────────────────────────────────────────────────────────────

/** What the agent is asking on an item and the answers its words offer, read as
 *  every other page reads them. Null while it is not asking. */
export function asked(item: BoardItem, detail: BoardItemDetail | null): { text: string; answers: string[] } | null {
  if (!item.asking || !detail?.question) return null;
  return question({ agent_status: 'asking', agent_detail: detail.question.text, title: item.title, ustabasi_id: item.ticket }, null);
}

/** The question that is drawn. One that was answered from somewhere else stays
 *  while there is a reply half written under it: taking it away would take the
 *  words with it. */
export const askedNow = <Q,>(now: Q | null, had: Q | null, reply: string): Q | null => now ?? (reply.trim() ? had : null);

/** A person's words with the https addresses in them apart. Nothing else is
 *  read out of them, and an address is drawn exactly as it is followed. */
export function linked(text: string): { text: string; href?: string }[] {
  const out: { text: string; href?: string }[] = [];
  let at = 0;
  for (const m of text.matchAll(/https:\/\/[^\s<>"'`\p{C}]+/gu)) {
    // What ends a sentence or closes a bracket around it is not the address's.
    const href = m[0].replace(/[.,;:!?)\]}]+$/, '');
    try { new URL(href); } catch { continue; }
    if (m.index > at) out.push({ text: text.slice(at, m.index) });
    out.push({ text: href, href });
    at = m.index + href.length;
  }
  if (at < text.length) out.push({ text: text.slice(at) });
  return out;
}

/** The daemon's own limit: more of a comment is cut. */
export const MAX_COMMENT = 600;

/** One line of what happened. An event is a name and a phrase; a comment and an
 *  answer are somebody's own words. */
export type ActivityRow = { id: string; at: number; who: string } & (
  | { kind: 'event'; what: string; mark: string; tone: Tone; note: string }
  | { kind: 'said'; mine: boolean; text: string });

type Phrase = [key: Key, mark: string, tone: Tone];
const KIND_KEY: Record<string, Key> = {
  epic: 'planEpic', story: 'planStory', task: 'planTask', bug: 'planBug', subtask: 'planSubtask',
};
const PLAIN = STATE_MARK.quiet;

const REQUEST_PHRASE: Record<string, Phrase> = {
  new: ['boardDidRequest', STATE_MARK.asking, 'amber'],
  approved: ['boardDidApprove', STATE_MARK.done, 'run'],
  rejected: ['boardDidReject', STATE_MARK.stuck, 'red'],
  queued: ['boardDidQueue', PLAIN, 'ink3'],
  done: ['boardDidGoLive', STATE_MARK.done, 'run'],
};

/** Account and model label for a step when the queue recorded them. */
const stepTag = (d: Record<string, any>): string => [d.account, d.model].filter((v) => typeof v === 'string' && v.trim()).join(' · ');

/** A step of the agent's ticket, as the Coder or the Verifier is doing or did
 *  it. Running steps show which account and model are working; limit switches
 *  and stopped steps carry the reason recorded by the queue. Internal sorting
 *  (`triage`) stays hidden. */
function stepPhrase(d: Record<string, any>): { who: Key; phrase: Phrase; note: string } | null {
  const built = d.stage === 'worker';
  const tests = d.stage === 'check';
  const verifier = d.stage === 'verifier';
  if (!built && !tests && !verifier) return null;
  const who: Key = built ? 'overviewCoder' : 'ustabasiVerifier';
  const note = String(d.note ?? '').trim();
  // Currently running step (no ended_at / outcome yet).
  if (!d.outcome && d.ended_at == null) {
    const key: Key = built ? 'boardIsBuilding' : tests ? 'boardIsTesting' : 'boardIsChecking';
    return { who, phrase: [key, STATE_MARK.running, 'run'], note: tests ? '' : stepTag(d) };
  }
  if (!d.outcome || d.ended_at == null) return null;
  // Whichever of them stopped to ask, the question is the Coder's.
  if (d.outcome === 'blocked') return { who: 'overviewCoder', phrase: ['boardDidAsk', STATE_MARK.asking, 'amber'], note: '' };
  if (d.outcome === 'ok') {
    return { who, phrase: built ? ['boardDidBuild', PLAIN, 'ink3'] : [tests ? 'boardDidPassTests' : 'boardDidPass', STATE_MARK.done, 'run'], note: '' };
  }
  if (d.outcome === 'rejected') return { who, phrase: ['boardDidSendBack', STATE_MARK.stuck, 'red'], note: '' };
  if (d.outcome === 'failed' && (built || tests)) {
    return { who, phrase: [built ? 'boardDidNotBuild' : 'boardDidFailTests', STATE_MARK.stuck, 'red'], note: '' };
  }
  if (d.outcome === 'limited' || (d.outcome === 'stopped' && /\blimit\b/i.test(note))) {
    return { who, phrase: ['boardHitLimit', STATE_MARK.asking, 'amber'], note };
  }
  return { who, phrase: ['stopped', PLAIN, 'ink3'], note };
}

/** What happened to an item, oldest first, as lines that are only ever added
 *  to: a step is said once it has ended and at the time it ended, so nothing
 *  that has been read changes its place. */
export function activity(board: Pick<BoardSnapshot, 'you' | 'admin' | 'people'> & Partial<Pick<BoardSnapshot, 'items' | 'sprints'>>,
                         detail: Pick<BoardItemDetail, 'activity' | 'request'>): ActivityRow[] {
  const nameOf = (key: string) => [board.you, board.admin, ...board.people].find((p) => p.key === key)?.name || key;
  const sprintOf = (id: string) => (id ? board.sprints?.find((s) => s.id === id)?.name ?? '' : '');
  const cardOf = (id: string) => {
    const c = id ? board.items?.find((i) => i.id === id) : undefined;
    return c ? `${c.ref} ${c.title}` : '';
  };
  const holder = (a: { kind: string; key?: string } | null) => (a?.kind === 'agent' ? tl('overviewCoder') : a?.key ? nameOf(a.key) : '');
  const line = (e: BoardEvent): Omit<Extract<ActivityRow, { kind: 'event' }>, 'id' | 'at' | 'kind'> | null => {
    const d = e.data ?? {};
    const who = e.who ? nameOf(e.who) : tl('overviewCoder');
    const plain = { who, mark: PLAIN, tone: 'ink3' as Tone, note: '' };
    switch (e.kind) {
      case 'created': return { ...plain, what: tl('boardDidCreate') };
      case 'moved': {
        // Being checked is In progress to a person, so going there is no move.
        const [from, to] = [shown(d.from), shown(d.to)] as BoardState[];
        if (from === to || !STATE_NAME[to]) return null;
        const what = tl('boardDidMove', { column: stateName(to) });
        return to === 'in_progress' ? { ...plain, what, mark: STATE_MARK.running, tone: 'run' } : { ...plain, what };
      }
      case 'assignee': {
        const name = holder(d.to);
        return { ...plain, what: name ? tl('boardDidAssign', { name }) : tl('boardDidUnassign') };
      }
      case 'priority': return { ...plain, what: tl('boardDidPriority', { priority: tl(PRIORITY_NAME[d.to as BoardPriority] ?? 'none') }) };
      case 'labels': return { ...plain, what: d.to?.length ? tl('boardDidLabel', { labels: d.to.join(', ') }) : tl('boardDidUnlabel') };
      case 'kind': return { ...plain, what: tl('planDidKind', { kind: tl(KIND_KEY[d.to as string] ?? 'planTask') }) };
      case 'sprint': {
        const name = sprintOf(String(d.to ?? ''));
        return { ...plain, what: d.to ? (name ? tl('planDidSprint', { name }) : tl('planDidSprintAny')) : tl('planDidBacklog') };
      }
      case 'epic': {
        const name = cardOf(String(d.to ?? ''));
        return { ...plain, what: d.to ? (name ? tl('planDidEpic', { name }) : tl('planDidEpicAny')) : tl('planDidUnepic') };
      }
      case 'parent': {
        const name = cardOf(String(d.to ?? ''));
        return d.to ? { ...plain, what: name ? tl('planDidParent', { name }) : tl('planDidParentAny') } : null;
      }
      case 'request': {
        const phrase = REQUEST_PHRASE[d.state];
        if (!phrase) return null;
        // The requests' own tool does not always say who: asking is the
        // person's who sent it, and deciding is the admin's.
        const by = e.who || (d.state === 'new' ? detail.request?.person : d.state === 'queued' ? '' : board.admin.key);
        return { who: by ? nameOf(by) : tl('overviewCoder'), what: tl(phrase[0]), mark: phrase[1], tone: phrase[2],
                 note: d.state === 'rejected' ? String(d.note ?? '').trim() : '' };
      }
      case 'step': {
        const step = stepPhrase(d);
        return step && { who: tl(step.who), what: tl(step.phrase[0]), mark: step.phrase[1], tone: step.phrase[2], note: step.note };
      }
      // A kind this build has never heard of says nothing it could put in words.
      default: return null;
    }
  };
  const rows: ActivityRow[] = [];
  for (const e of detail.activity) {
    const d = e.data ?? {};
    const id = e.id != null ? `e${e.id}` : `s${d.stage}-${d.round}-${d.at ?? e.at}`;
    const at = (e.kind === 'step' ? d.ended_at : null) ?? e.at ?? 0;
    if (e.kind === 'comment' || e.kind === 'answer') {
      rows.push({ id, at, kind: 'said', who: nameOf(e.who), mine: e.who === board.you.key, text: String(d.text ?? '') });
      continue;
    }
    const said = line(e);
    if (said) rows.push({ id, at, kind: 'event', ...said });
  }
  return rows.sort((a, b) => a.at - b.at);
}

/** When a line happened, in as few characters as still say which day: the clock
 *  today, the weekday this week, the date before that. */
export function when(at: number, now: number): string {
  const d = new Date(at * 1000);
  if (d.toDateString() === new Date(now * 1000).toDateString()) return clock(at);
  return d.toLocaleDateString(locale(), now - at < 6 * 86400 ? { weekday: 'short' } : { day: 'numeric', month: 'short' });
}

/** Whether the list goes to its newest line: when it is first drawn, and when
 *  the newest is what this person has just said. What a poll brings from
 *  anybody else goes under the last line and moves nobody. */
export function toNewest(had: string | null, rows: readonly ActivityRow[], sent: boolean): boolean {
  const last = rows.at(-1);
  if (!last) return false;
  return had == null || (sent && last.id !== had && last.kind === 'said' && last.mine);
}

/** An assignee as a filter or a chip names one, as the daemon takes it. */
export const assignTo = (value: string): { kind: 'agent' } | { kind: 'person'; key?: string } => (
  value === AGENT ? { kind: 'agent' } : { kind: 'person', ...(value === NOBODY ? {} : { key: value }) });

// ── filters, order, groups ──────────────────────────────────────────────────

/** The agent, and nobody, among the assignees a filter names. A person's key
 *  starts with a letter or a digit, so neither can be one. */
export const AGENT = '@agent';
export const NOBODY = '';

export interface BoardFilter {
  state: BoardState[];
  assignee: string[];
  priority: BoardPriority[];
  labels: string[];
}
export type FilterField = keyof BoardFilter;
export const FILTER_FIELDS: readonly FilterField[] = ['state', 'assignee', 'priority', 'labels'];

export type BoardOrder = 'manual' | 'priority' | 'updated';
export const ORDERS: readonly BoardOrder[] = ['manual', 'priority', 'updated'];

export type BoardProperty = 'priority' | 'labels' | 'assignee';
export const PROPERTIES: readonly BoardProperty[] = ['priority', 'labels', 'assignee'];

export const assigneeOf = (item: BoardItem): string => (
  item.assignee ? (item.assignee.kind === 'agent' ? AGENT : item.assignee.key) : NOBODY);

/** An empty field asks for nothing. */
export function passes(item: BoardItem, f: BoardFilter): boolean {
  const among = (wanted: readonly string[], value: string) => !wanted.length || wanted.includes(value);
  return among(f.state, stateOf(item)) && among(f.assignee, assigneeOf(item))
    && among(f.priority, item.priority)
    && (!f.labels.length || item.labels.some((l) => f.labels.includes(l)));
}

/** A filter with one value put in, or taken out again. */
export function toggled(f: BoardFilter, field: FilterField, value: string): BoardFilter {
  const had = f[field] as string[];
  return { ...f, [field]: had.includes(value) ? had.filter((v) => v !== value) : [...had, value] };
}

/** The labels a board uses, with the ones already picked: a filter on a label
 *  nothing wears any more can still be taken off. */
export function labelsOn(items: readonly BoardItem[], picked: readonly string[] = []): string[] {
  return [...new Set([...items.flatMap((i) => i.labels), ...picked])].sort((a, b) => a.localeCompare(b));
}

/** The order somebody put them in. In In progress, what the queue is checking
 *  comes first: an item it starts arrives at the end and pushes nothing down, and
 *  the one that has been worked on longest is checked where it stands. */
const byHand = (a: BoardItem, b: BoardItem): number => (
  (a.column === 'review' ? 0 : 1) - (b.column === 'review' ? 0 : 1) || a.position - b.position || b.seq - a.seq);

const BY: Record<BoardOrder, (a: BoardItem, b: BoardItem) => number> = {
  manual: byHand,
  priority: (a, b) => PRIORITIES.indexOf(a.priority) - PRIORITIES.indexOf(b.priority) || byHand(a, b),
  updated: (a, b) => b.updated_at - a.updated_at || byHand(a, b),
};

export interface BoardGroup { state: BoardState; items: BoardItem[] }

/** One product's items as both faces draw them: by column, filtered and in
 *  order, the cancelled ones apart. The counts are the lengths. */
export function groupsOf(
  items: readonly BoardItem[], projectId: string, filter: BoardFilter, order: BoardOrder,
): { groups: BoardGroup[]; cancelled: BoardItem[] } {
  const mine = items.filter((i) => i.project_id === projectId && passes(i, filter)).sort(BY[order]);
  return {
    groups: BOARD_STATES.map((state) => ({ state, items: mine.filter((i) => !i.cancelled && stateOf(i) === state) })),
    cancelled: mine.filter((i) => i.cancelled),
  };
}

/** The products the sidebar lists: the holding place only while something waits
 *  in it. */
export const listed = (projects: readonly BoardProject[], items: readonly BoardItem[]): BoardProject[] => (
  projects.filter((p) => !p.hidden || items.some((i) => i.project_id === p.id)));

// ── moving one ──────────────────────────────────────────────────────────────

/** A move as `board.item.move` takes it: `position` is a place in the real
 *  column once the item has left it, and none is the bottom. */
export interface BoardMove { id: string; column: DivanColumn; position?: number }

/** What a drop is: `item` let go in `state`, in front of `before` (null is the
 *  end of the column), where `drawn` is what that column shows. Null is a drop
 *  that moves nothing.
 *
 *  A place is worked out from the neighbour's own position and never from its
 *  row: a column holds items this board does not show — filtered out, finished
 *  more than a month ago, cancelled — and the daemon counts every one. */
export function landing(
  item: BoardItem, state: BoardState, drawn: readonly BoardItem[], before: string | null, order: BoardOrder,
): BoardMove | null {
  // Being checked is In progress to a person, so a drop there on an item the
  // queue is checking only puts it in order among the others being checked.
  const column: DivanColumn = state === 'in_progress' && item.column === 'review' ? 'review' : state;
  const same = column === item.column;
  // An order nobody made by hand has no places to drop into, only columns.
  if (order !== 'manual') return same ? null : { id: item.id, column };
  const list = drawn.filter((i) => i.id !== item.id);
  const found = before == null ? -1 : list.findIndex((i) => i.id === before);
  const at = found < 0 ? list.length : found;
  const next = list.slice(at).find((i) => i.column === column);
  const prev = list.slice(0, at).reverse().find((i) => i.column === column);
  const slot = next ? next.position : prev ? prev.position + 1 : 0;
  // Counted once the item has left: one above the place closes up by one.
  const position = same && item.position < slot ? slot - 1 : slot;
  return same && (position === item.position || (!next && !prev)) ? null : { id: item.id, column, position };
}

/** The items as the daemon will have them once it has made `move`: the gap the
 *  item leaves closed, and one opened where it goes. */
export function afterMove(items: readonly BoardItem[], move: BoardMove): BoardItem[] {
  const item = items.find((i) => i.id === move.id);
  if (!item) return [...items];
  const others = items.filter((i) => i.id !== item.id && i.project_id === item.project_id && i.column === move.column);
  const closed = (i: BoardItem) => (i.column === item.column && i.position > item.position ? i.position - 1 : i.position);
  const at = move.position ?? Math.max(-1, ...others.map(closed)) + 1;
  return items.map((i) => {
    if (i.id === item.id) return { ...i, column: move.column, position: at };
    if (i.project_id !== item.project_id) return i;
    let position = closed(i);
    if (i.column === move.column && position >= at) position += 1;
    return position === i.position ? i : { ...i, position };
  });
}

/** …and with one just written down, at the place the daemon gave it. */
export function withItem(items: readonly BoardItem[], item: BoardItem): BoardItem[] {
  const rest = items.filter((i) => i.id !== item.id);
  return [...rest.map((i) => (i.project_id === item.project_id && i.column === item.column
    && i.position >= item.position ? { ...i, position: i.position + 1 } : i)), item];
}

/** What was there, where the new one says the same. */
export const keep = <V,>(was: V | null, now: V): V => (was != null && JSON.stringify(was) === JSON.stringify(now) ? was : now);

/** A poll's answer over the one before it: whatever did not change is the same
 *  object it was, so what is drawn from it is not drawn again. */
export function fold(was: BoardSnapshot | null, now: BoardSnapshot): BoardSnapshot {
  if (!was) return now;
  const before = new Map(was.items.map((i) => [i.id, i]));
  return {
    ...now,
    you: keep(was.you, now.you), admin: keep(was.admin, now.admin),
    people: keep(was.people, now.people), projects: keep(was.projects, now.projects),
    items: now.items.map((i) => keep(before.get(i.id) ?? i, i)),
  };
}
