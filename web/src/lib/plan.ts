/** Planning on the company board: what kind of card an item is, the sprints, the
 *  backlog's order, the roadmap's days and the meetings, worked out from one
 *  `board.snapshot`. Pure, so the tabs that draw it (`components/BoardPlan.tsx`)
 *  only draw.
 *
 *  A daemon from before planning sends no sprints, no meetings and no kinds: its
 *  items are tasks in the backlog, and every tab says so by being empty. */
import { NO_FILTER, stateOf, underway, type BoardFilter } from './board';
import { locale, t, type Key } from './i18n';
import type { BoardItem, BoardKind, BoardMeeting, BoardSnapshot, BoardSprint } from './protocol';

export type BoardTab = 'summary' | 'backlog' | 'board' | 'sprints' | 'roadmap' | 'meetings';
export const TABS: readonly BoardTab[] = ['summary', 'backlog', 'board', 'sprints', 'roadmap', 'meetings'];
const TAB_NAME: Record<BoardTab, Key> = {
  summary: 'planSummary', backlog: 'boardBacklog', board: 'wordBoard', sprints: 'planSprints',
  roadmap: 'planRoadmap', meetings: 'planMeetings',
};
export const tabName = (tab: BoardTab): string => t(TAB_NAME[tab]);

export const KINDS: readonly BoardKind[] = ['epic', 'story', 'task', 'bug', 'subtask'];
const KIND_NAME: Record<BoardKind, Key> = {
  epic: 'planEpic', story: 'planStory', task: 'planTask', bug: 'planBug', subtask: 'planSubtask',
};
export const kindName = (kind: BoardKind): string => t(KIND_NAME[kind]);
export const kindOf = (item: BoardItem): BoardKind => item.kind ?? 'task';

/** The sprint picked on the Board tab: none stored is the product's active
 *  sprint, `ALL` is every item. */
export const ALL = '*';

export const sprintsOf = (board: BoardSnapshot, projectId: string): BoardSprint[] => (
  (board.sprints ?? []).filter((s) => s.project_id === projectId));
export const activeSprint = (sprints: readonly BoardSprint[]): BoardSprint | null => (
  sprints.find((s) => s.state === 'active') ?? null);
export const meetingsOf = (board: BoardSnapshot, projectId: string): BoardMeeting[] => (
  (board.meetings ?? []).filter((m) => m.project_id === projectId));

/** Which sprint the Board tab shows: the one picked while it is still open,
 *  else the active one; null is every item. */
export function boardSprint(picked: string, sprints: readonly BoardSprint[]): BoardSprint | null {
  if (picked === ALL) return null;
  const chosen = sprints.find((s) => s.id === picked && s.state !== 'closed');
  return chosen ?? activeSprint(sprints);
}

/** What the Board tab and the backlog draw: no epics, which live on the roadmap. */
export const onBoard = (item: BoardItem): boolean => kindOf(item) !== 'epic';

/** Where a type pressed under the Summary's By type leads: the Backlog showing
 *  only that type, and for epics — which the Backlog never draws — the Roadmap. */
export const kindPage = (kind: BoardKind): { tab: BoardTab; filter?: BoardFilter } => (
  kind === 'epic' ? { tab: 'roadmap' } : { tab: 'backlog', filter: { ...NO_FILTER, kind: [kind] } });

/** The daemon's order (`divan.plan_order`): the unplaced first, newest on top,
 *  then the placed by rank. */
export function planOrder(a: BoardItem, b: BoardItem): number {
  const ra = a.rank ?? null;
  const rb = b.rank ?? null;
  if (ra == null || rb == null) return ra == null && rb == null ? b.created_at - a.created_at : ra == null ? -1 : 1;
  return ra - rb;
}

export interface PlanSection { sprint: BoardSprint | null; items: BoardItem[] }

/** The backlog tab, top to bottom: the active sprint, the planned ones from the
 *  soonest, then the backlog. Closed sprints are history, on the Sprints tab. */
export function sections(items: readonly BoardItem[], sprints: readonly BoardSprint[]): PlanSection[] {
  const open = sprints.filter((s) => s.state !== 'closed')
    .sort((a, b) => (a.state === 'active' ? -1 : b.state === 'active' ? 1 : a.seq - b.seq));
  const openIds = new Set(open.map((s) => s.id));
  const cards = items.filter((i) => onBoard(i) && !i.cancelled);
  return [
    ...open.map((sprint) => ({ sprint, items: cards.filter((i) => i.sprint_id === sprint.id).sort(planOrder) })),
    { sprint: null, items: cards.filter((i) => (!i.sprint_id || !openIds.has(i.sprint_id)) && stateOf(i) !== 'done').sort(planOrder) },
  ];
}

/** How a list stands: to do, being worked on, done. */
export function tally(items: readonly BoardItem[]): { todo: number; doing: number; done: number } {
  const out = { todo: 0, doing: 0, done: 0 };
  for (const i of items) {
    const s = stateOf(i);
    if (s === 'done') out.done += 1; else if (underway(s)) out.doing += 1; else out.todo += 1;
  }
  return out;
}

const DAY = 86400;

/** "7 – 20 Dec", "21 Dec – 3 Jan": the month said once where both ends share it. */
export function span(start: number | null, end: number | null): string {
  if (start == null || end == null) return '';
  const at = (s: number, o: Intl.DateTimeFormatOptions) => new Date(s * 1000).toLocaleDateString(locale(), o);
  const a = new Date(start * 1000);
  const b = new Date(end * 1000);
  const month = a.getMonth() === b.getMonth() && a.getFullYear() === b.getFullYear();
  return `${month ? at(start, { day: 'numeric' }) : at(start, { day: 'numeric', month: 'short' })} – ${at(end, { day: 'numeric', month: 'short' })}`;
}

/** "Mon 15 Dec · 10:00". */
export function moment(at: number | null): string {
  if (at == null) return '';
  const d = new Date(at * 1000);
  return `${d.toLocaleDateString(locale(), { weekday: 'short', day: 'numeric', month: 'short' })} · ${d.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })}`;
}

/** Whole days from `now` to `end`, never below zero. */
export const daysLeft = (end: number | null, now: number): number => (end == null ? 0 : Math.max(0, Math.ceil((end - now) / DAY)));

/** A date as an `<input type=date>` has it, and back. The year has its four
 *  digits whatever it is: a field refuses `2-12-31`. */
export const dayValue = (at: number | null | undefined): string => {
  if (at == null) return '';
  const d = new Date(at * 1000);
  return `${String(d.getFullYear()).padStart(4, '0')}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

/** A day somebody could mean for a plan: within fifty years of now. A year
 *  being typed passes through `0002` and `0202` on its way to `2027`. */
export const plausibleDay = (at: number, now = Date.now() / 1000): boolean => (
  Math.abs(new Date(at * 1000).getFullYear() - new Date(now * 1000).getFullYear()) <= 50);
export const minuteValue = (at: number | null | undefined): string => {
  if (at == null) return '';
  const d = new Date(at * 1000);
  return `${dayValue(at)}T${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};
/** What the person typed, as the moment it means here: the daemon reads a bare
 *  date as midnight UTC, so a local time is sent as a timestamp. */
export const fromValue = (value: string): number | null => {
  if (!value) return null;
  const d = new Date(value.length === 10 ? `${value}T00:00` : value);
  return Number.isNaN(d.getTime()) ? null : Math.round(d.getTime() / 1000);
};

// ── the roadmap ─────────────────────────────────────────────────────────────

export type Zoom = 'weeks' | 'months';

/** How far before today the roadmap may start, in weeks. */
const LOOK_BACK: Record<Zoom, number> = { weeks: 2, months: 4 };

/** The stretch the roadmap draws: from the Monday on or before the earliest of
 *  today and the epics, for six weeks or three months — but never so far back
 *  that today and what is planned after it fall off the end: one epic begun
 *  months ago would otherwise be all the page showed. Its bar starts at the
 *  left edge instead. */
export function roadmapRange(now: number, zoom: Zoom, from: number | null): { start: number; end: number } {
  const first = Math.max(Math.min(now, from ?? now), now - LOOK_BACK[zoom] * 7 * DAY) - 7 * DAY;
  const d = new Date(first * 1000);
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  const start = Math.round(d.getTime() / 1000);
  return { start, end: start + (zoom === 'weeks' ? 6 : 13) * 7 * DAY };
}

/** Where `[a, b]` lies in the window, as percentages of its width; null when
 *  it is wholly outside or has no days. */
export function bar(a: number | null | undefined, b: number | null | undefined, w: { start: number; end: number }):
  { left: number; width: number } | null {
  if (a == null || b == null || b < w.start || a > w.end) return null;
  const whole = w.end - w.start;
  const left = Math.max(0, (a - w.start) / whole) * 100;
  const right = Math.min(1, (b - w.start) / whole) * 100;
  return { left, width: Math.max(0.8, right - left) };
}

/** The weeks of the window, each with where it starts. */
export function weeks(w: { start: number; end: number }): { at: number; left: number }[] {
  const out = [];
  for (let at = w.start; at < w.end; at += 7 * DAY) out.push({ at, left: ((at - w.start) / (w.end - w.start)) * 100 });
  return out;
}

/** Where an item lies on the roadmap: its own days, else its sprint's. */
export function daysOf(item: BoardItem, sprints: readonly BoardSprint[]): [number | null, number | null] {
  if (item.start_at != null || item.due_at != null) {
    return [item.start_at ?? item.due_at ?? null, item.due_at ?? item.start_at ?? null];
  }
  const s = sprints.find((x) => x.id === item.sprint_id);
  return s ? [s.start_at, s.end_at] : [null, null];
}

/** An epic's days: its own, else from the first to the last of its cards'. */
export function epicDays(epic: BoardItem, cards: readonly BoardItem[], sprints: readonly BoardSprint[]): [number | null, number | null] {
  if (epic.start_at != null || epic.due_at != null) return daysOf(epic, sprints);
  const days = cards.map((c) => daysOf(c, sprints)).filter((d): d is [number, number] => d[0] != null && d[1] != null);
  if (!days.length) return [null, null];
  return [Math.min(...days.map((d) => d[0])), Math.max(...days.map((d) => d[1]))];
}

/** The meeting that comes next, from now on. */
export const nextMeeting = (meetings: readonly BoardMeeting[], now: number): BoardMeeting | null => (
  [...meetings].filter((m) => m.at != null && m.at >= now - 3600).sort((a, b) => a.at! - b.at!)[0] ?? null);
