// The phone's reading of a computer's resident agents (docs/RESIDENTS.md): the
// order the roster stands in, the line under each name, the picture for what
// each is doing, and where a tap on one lands in its home chat. The panel's
// `web/src/components/Roster.tsx` reads them the same way; `test-agents.cjs`
// holds the two to one order.
import type { Key } from './i18n';
import type { AgentLook, Chat, Presence, PresenceState, Resident, Routine, RoutineRun } from './protocol';
import type { TimelineItem } from './timeline';

type T = (key: Key, params?: Record<string, string | number>) => string;

/** Worst news first: the order the roster stands in (the panel's `RANK`). */
export const RANK: Record<PresenceState, number> = {
  needs_you: 0, failed: 1, news: 2, thinking: 3, working: 3, idle: 4, resting: 5, paused: 6,
};

export function stateOf(r: Resident): PresenceState {
  return (r.presence?.state ?? 'idle') as PresenceState;
}

/** The descriptions this app wrote itself (`about_id`), by key: shown in the
 *  reader's language. One the owner changed has no id and is shown as written. */
const ABOUT: Record<string, Key> = { hermes: 'agentAboutHermes', creator: 'agentAboutCreator' };

export function aboutOf(a: { description?: string | null; about_id?: string | null }, T: (key: Key) => string): string {
  const key = a.about_id ? ABOUT[a.about_id] : undefined;
  return key ? T(key) : (a.description || '');
}

export function nameOf(r: Resident): string {
  return r.label || r.agent_id;
}

/** The roster as the panel stands it: worst news first, then by name. */
export function rosterOrder(residents: Resident[]): Resident[] {
  return [...residents].sort((a, b) =>
    RANK[stateOf(a)] - RANK[stateOf(b)] || (a.label || '').localeCompare(b.label || ''));
}

/** The chats the list leaves out: each agent's home is on the roster, as the
 *  agent, and is not listed twice (the panel's Sidebar does the same). */
export function homeChats(residents: Resident[]): Set<string> {
  return new Set(residents.map((r) => r.home_chat_id).filter((x): x is string => !!x));
}

const SAYS: Record<PresenceState, Key> = {
  paused: 'agPaused', needs_you: 'agNeedsYou', thinking: 'agThinking', working: 'agWorking',
  failed: 'agFailed', news: 'agNews', resting: 'agResting', idle: 'agIdle',
};

export function sayState(st: PresenceState, T: T): string {
  return T(SAYS[st]);
}

/** The one line under an agent's name: what it is on, what it wants, or the
 *  last thing it said. */
export function lineOf(r: Resident, T: T): string {
  const p: Presence | undefined = r.presence;
  const st = stateOf(r);
  if (st === 'thinking') return p?.step || T('agThinking');
  if (st === 'working' && p?.detail) return p.step ? `${p.detail} · ${p.step}` : T('agWorkingOn', { what: p.detail });
  if (st === 'needs_you' && p?.detail) return T('agNeedsYouOn', { what: p.detail });
  if (st === 'failed' && p?.detail) return T('agFailedOn', { what: p.detail });
  if (st === 'news' && r.last) return T('agNewLine', { what: r.last });
  if (st === 'idle' && r.last) return r.last;
  return T(SAYS[st]);
}

/** Whether the line is drawn with a spinner in front of it. */
export const busy = (st: PresenceState) => st === 'working' || st === 'thinking';

// ── the pictures ────────────────────────────────────────────────────────────

/** The pose a state is drawn in, where a look has one for it: facing you at
 *  rest, writing while it thinks, back turned while a routine runs, walking
 *  over with news. */
export function poseFor(state: PresenceState): string {
  return state === 'thinking' ? 'front' : state === 'working' ? 'back' : state === 'news' ? 'walk-front' : 'face';
}

/** A character's look; one the computer no longer has is drawn as the first. */
export function lookOf(looks: AgentLook[] | undefined, character: string | null | undefined): AgentLook | undefined {
  return looks?.find((l) => l.id === character) ?? looks?.[0];
}

/** The file for a look in a state: its pose, or its face where it has none. */
export function spriteFile(look: AgentLook | undefined, state: PresenceState): string | undefined {
  return look && (look.poses[poseFor(state)] ?? look.poses.face);
}

// ── where a tap lands ───────────────────────────────────────────────────────

/** What a tap on an agent opens its home chat at: the question it is waiting
 *  on, or the first thing it said since the chat was last looked at. Nothing
 *  for an agent with neither, whose home opens at the bottom. `since` is taken
 *  now, because opening the chat is what moves `seen_at` past it. */
export function opensAt(r: Resident, home: Chat | undefined): { at: 'approval' } | { at: 'news'; since: string } | null {
  const st = stateOf(r);
  if (st === 'needs_you') return { at: 'approval' };
  if (st === 'news' || st === 'failed') {
    // Never looked at on any screen: everything it said is news, so the chat
    // opens at the first thing it said.
    return { at: 'news', since: String(home?.seen_at ?? 0) };
  }
  return null;
}

/** The item a chat opened `at` something is scrolled to, by key, out of its
 *  timeline in the order it was said: the newest question nobody has answered,
 *  or the oldest message the agent sent after `since`. Null when the loaded
 *  history has no such thing, and the chat stays at the bottom. */
export function anchorKey(items: TimelineItem[], at: string | undefined, since?: string | number): string | null {
  if (at === 'approval') {
    for (let i = items.length - 1; i >= 0; i--) {
      if (items[i].kind === 'approval' && !items[i].decision) return items[i].key;
    }
    return null;
  }
  // A handover push (`tap.ts`): the card of that handover, by its id.
  if (at?.startsWith('handover:')) {
    const id = at.slice('handover:'.length);
    return items.find((it) => it.kind === 'handover' && it.data?.handover_id === id)?.key ?? null;
  }
  if (at === 'news') {
    const after = Number(since);
    if (!Number.isFinite(after)) return null;
    const hit = items.find((it) => it.kind === 'assistant' && (it.ts ?? 0) > after && !it.data?.thinking);
    return hit?.key ?? null;
  }
  return null;
}

/** The label over a message an agent sent without being asked: which routine
 *  it came from, so a message that arrived at three in the morning explains
 *  itself. Null for an ordinary answer. */
export function originLabel(origin: { kind?: string; title?: string; status?: string } | null | undefined, T: T): string | null {
  if (origin?.kind !== 'routine') return null;
  const failed = origin.status === 'failed';
  if (!origin.title) return T(failed ? 'agDidNotRunBare' : 'agOnItsOwnBare');
  return T(failed ? 'agDidNotRun' : 'agOnItsOwn', { title: origin.title });
}

// ── the agent page ──────────────────────────────────────────────────────────

const LOCALE = 'en-GB';

/** A moment as the page says it: `today 07:02`, else `Mon 7 Dec 09:00`. */
export function when(t: number | null | undefined, T: T, now = Date.now()): string {
  if (!t) return '–';
  const d = new Date(t * 1000);
  const time = d.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit', hour12: false });
  if (d.toDateString() === new Date(now).toDateString()) return T('agToday', { time });
  return `${d.toLocaleDateString(LOCALE, { weekday: 'short', day: 'numeric', month: 'short' })} ${time}`;
}

/** A schedule as a person says it (the panel's `sayAt`). */
export function sayAt(schedule: string, T: T): string {
  const s = schedule.trim();
  let m = /^every\s+(\d+(?:\.\d+)?)\s*(m|min|h|d)$/i.exec(s);
  if (m) {
    const n = Number(m[1]); const u = m[2].toLowerCase();
    const unit = u === 'h' ? 'Hour' : u === 'd' ? 'Day' : 'Minute';
    return n === 1 ? T(`agEvery${unit}` as Key) : T(`agEvery${unit}s` as Key, { n });
  }
  m = /^(daily|weekdays|weekends)\s+(\d{1,2}:\d{2})$/i.exec(s);
  if (m) {
    const key = ({ daily: 'agDailyAt', weekdays: 'agWeekdaysAt', weekends: 'agWeekendsAt' } as const)[m[1].toLowerCase() as 'daily'];
    return T(key, { time: m[2] });
  }
  m = /^at\s+(\d{4}-\d{2}-\d{2})[ t](\d{1,2}:\d{2})$/i.exec(s);
  if (m) {
    const day = new Date(`${m[1]}T${m[2].padStart(5, '0')}`).toLocaleDateString(LOCALE, { day: 'numeric', month: 'short' });
    return T('agOnceAt', { day, time: m[2] });
  }
  m = /^([a-z]{3}(?:,[a-z]{3})*)\s+(\d{1,2}:\d{2})$/i.exec(s);
  if (m) return T('agDaysAt', { days: m[1].split(',').map((x) => x[0].toUpperCase() + x.slice(1)).join(', '), time: m[2] });
  return s;
}

/** A routine's second line: when, what holds it, and whether it speaks every
 *  time — the panel's sheet, in the phone's words. */
export function routineLine(x: Routine, running: boolean, name: string, T: T, now = Date.now()): string {
  const state = running ? T('agRunningNow')
    : !x.enabled ? T('agRoutinePaused')
    : x.held === 'quiet_hours' ? (x.next_effective ? T('agNextAfterQuiet', { when: when(x.next_effective, T, now) }) : T('agHeldQuiet'))
    : x.held === 'proactivity_off' ? T('agHeldOff')
    : x.held === 'paused' ? T('agHeldPaused', { name })
    : T('agNext', { when: when(x.next_run_at, T, now) });
  const parts = [sayAt(x.schedule, T), state, T(x.kind === 'check' ? 'agCheckKind' : 'agTaskKind')];
  if (x.fail_streak > 0) parts.push(T(x.fail_streak === 1 ? 'agFailure' : 'agFailures', { n: x.fail_streak }));
  return parts.join(' · ');
}

/** The routines a run is going for right now. */
export function runningRoutines(runs: RoutineRun[]): Set<string> {
  return new Set(runs.filter((r) => r.status === 'running').map((r) => r.routine_id));
}

export const PROACTIVITY = ['off', 'low', 'normal', 'high'] as const;
export const SPEAKS: Record<Resident['proactivity'], { label: Key; note: Key }> = {
  off: { label: 'agSpeaksOff', note: 'agSpeaksOffNote' },
  low: { label: 'agSpeaksLow', note: 'agSpeaksLowNote' },
  normal: { label: 'agSpeaksNormal', note: 'agSpeaksNormalNote' },
  high: { label: 'agSpeaksHigh', note: 'agSpeaksHighNote' },
};

/** `22:00-08:00` as the daemon takes it, or null for anything else. */
export function parseQuiet(q: string | null | undefined): [string, string] | null {
  const m = /^\s*(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})\s*$/.exec(q ?? '');
  if (!m || Number(m[1]) > 23 || Number(m[3]) > 23 || Number(m[2]) > 59 || Number(m[4]) > 59) return null;
  return [`${m[1].padStart(2, '0')}:${m[2]}`, `${m[3].padStart(2, '0')}:${m[4]}`];
}
