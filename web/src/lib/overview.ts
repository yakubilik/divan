/** The judgements the Dashboard and Project pages share, kept out of the
 *  screens that draw them so `scripts/test-overview.mjs` can hold them to a
 *  snapshot without a browser: how old the page is, how fresh a product card
 *  is, what git says about its repositories, whether it is dormant, and its
 *  fallback summary line.
 *
 *  The rule every one of them follows: a figure that has no source is not drawn.
 *  Nothing in here invents a number, and where there is nothing to say the answer
 *  is null or an empty list rather than a zero.
 */
import type { DivanExecutor } from './protocol';
import type { DivanView, MergedProject } from './divan';
import { locale as uiLocale, t } from './i18n';

/** How long ago, in whole words. The screen passes the panel's own
 *  (`uptime`); nothing here formats a duration itself. */
export type Ago = (seconds: number | null) => string;

/** `21:02`, the way every frame writes a time of day — 24 hours, because the
 *  frames are. Empty for a moment nobody recorded, which is the one thing this
 *  must not invent. */
export function clock(at: number | null | undefined): string {
  if (at == null || !Number.isFinite(at)) return '';
  return new Date(at * 1000).toLocaleTimeString(uiLocale(),
    { hour: '2-digit', minute: '2-digit', hour12: false });
}

/** A moment on a project card: `clock(at)` on `now`'s own calendar day, and
 *  with the weekday (within a week) or the date when it falls on another day. */
export function freshClock(at: number | null | undefined, now: number = Date.now() / 1000): string {
  if (at == null || !Number.isFinite(at)) return '';
  const d = new Date(at * 1000);
  const ref = Number.isFinite(now) ? new Date(now * 1000) : new Date();
  const loc = uiLocale().startsWith('tr') ? 'tr-TR' : 'en-GB';
  const time = d.toLocaleTimeString(loc, { hour: '2-digit', minute: '2-digit', hour12: false });
  if (d.getFullYear() === ref.getFullYear() && d.getMonth() === ref.getMonth() && d.getDate() === ref.getDate()) {
    return time;
  }
  const day = Math.abs(at - ref.getTime() / 1000) < 6 * 86_400
    ? d.toLocaleDateString(loc, { weekday: 'short' })
    : d.toLocaleDateString(loc, { day: 'numeric', month: 'short' });
  return `${day} ${time}`;
}

// ── how old the page is ─────────────────────────────────────────────────────

/** How old the page is, or null while every machine is answering. `asOf` is the
 *  oldest answer any of it was built out of, which is what "partly as of 21:02"
 *  means, and `machines` is the ones that have gone quiet with how long each has
 *  been quiet for. A machine that has never answered is not in here: there is
 *  nothing of it on the page to be old. */
export interface Staleness {
  asOf: number | null;
  machines: { machine: string; age: number }[];
}

export function staleness(view: DivanView): Staleness | null {
  const quiet = view.hosts.filter((h) => h.stale && h.at != null);
  if (!quiet.length) return null;
  return {
    asOf: view.totals.asOf,
    machines: quiet.map((h) => ({ machine: h.machine, age: Math.max(0, view.now - (h.at as number)) })),
  };
}

/** What a page built partly out of a quiet machine says about itself, in whole
 *  words: which machines have gone quiet, how long each has been quiet for, and
 *  that what is below is what they last said. One machine and several are
 *  different sentences, because "it" and "they" are. */
export function staleWords(old: Staleness, ago: Ago): string {
  const list = old.machines.map((m) => t('overviewMachineQuietFor', { machine: m.machine, ago: ago(m.age) })).join(' · ');
  return old.machines.length === 1
    ? t('overviewHasBeenQuietFor', { machine: old.machines[0].machine, ago: ago(old.machines[0].age) })
      + t('overviewWhatItLastSaid')
    : t('overviewMachinesHaveBeenQuiet', { length: old.machines.length, list })
      + t('overviewWhatTheyLastSaid');
}

// ── a project card ──────────────────────────────────────────────────────────

/** Who does the work, in one word — the same table the phone names an executor
 *  by, so one product speaks one vocabulary. */
export function executorWord(executor: DivanExecutor | null): string {
  return executor === 'coding_agent' ? t('overviewCoder')
    : executor === 'branch_agent' ? t('overviewBranch')
    : executor === 'assistant' ? t('overviewResearch')
    : executor === 'human' ? t('ustabasiYou')
    : t('overviewNobody');
}

/** How long the quiet machine under a product has been quiet — measured from
 *  this end's clock, which is the only one that can be. Null where it has never
 *  answered at all, and the line then says so without inventing a duration. */
export function staleFor(p: MergedProject, now: number): number | null {
  if (p.lastSeen == null) return null;
  return Math.max(0, now - p.lastSeen);
}

/** The small mono line under a project card's corner, where there is one: when
 *  the machine its numbers came from last answered, or when its own stopped
 *  agents pick up again.
 *
 *  Null while everything about the product is current — the frames draw `live`
 *  there and this does not, because a line that says so on every card on every
 *  ordinary morning is a line nobody reads. */
export function freshness(p: MergedProject, now: number = Date.now() / 1000): string | null {
  if (p.stale) return p.lastSeen == null ? null : t('overviewLastSeen', { clock: freshClock(p.lastSeen, now) });
  // The product's own clock and not the fleet's: on a fleet where one computer
  // is spent and another still has room, the fleet's figure belongs to the
  // machine that never stopped.
  if (p.paused > 0 && p.pausedUntil != null) return t('overviewResumeAt', { clock: freshClock(p.pausedUntil, now) });
  return null;
}

/** What git says about a product: how much landed in seven days, and when it
 *  last moved. Null where no repository of it could be read — absent rather than
 *  zero, because nobody measured it. (Web12 W1 draws a sparkline beside this
 *  figure; nothing carries a day-by-day history, so the panel draws the two
 *  numbers that exist and no chart of numbers that do not.) */
export function figure(p: MergedProject, now: number, ago: Ago):
  { value: number; label: string; moved: string } | null {
  if (!p.activity) return null;
  return {
    value: p.activity.week,
    label: t('overviewFinished7d'),
    moved: p.activity.at == null ? t('overviewNoCommitsYet')
      : t('overviewMovedAgo', { ago: ago(Math.max(0, now - p.activity.at)) }),
  };
}

/** Nothing running, and nothing committed for a fortnight. A product with no
 *  repository to read is never called dormant: not knowing is not the same as
 *  knowing nothing happened. */
export const DORMANT_AFTER_S = 14 * 24 * 3600;

export function dormant(p: MergedProject, now: number): boolean {
  const since = age(p, now);
  return p.running === 0 && p.waiting === 0 && since != null && since > DORMANT_AFTER_S;
}

/** How long since this product's newest commit, in seconds. Null where no
 *  repository of it could be read. */
export function age(p: MergedProject, now: number): number | null {
  const at = p.activity?.at;
  return at == null ? null : Math.max(0, now - at);
}

/** The one grey line under a product's name on the scoped page. Its own
 *  description where somebody wrote one; otherwise what can be said without
 *  inventing anything — what sort of thing it is, and how much work is on it. */
export function summaryOf(p: MergedProject): string {
  if (p.summary.trim()) return p.summary.trim();
  const bits: string[] = [];
  if (p.kind.trim()) bits.push(p.kind.trim());
  // Only open cards count here; recently finished ones also travel in `cards`.
  const open = p.cards.filter((c) => c.column !== 'done').length;
  if (open) bits.push(t('overviewOpenCard', { open, v1: open === 1 ? '' : 's' }));
  else if (p.counts.done) bits.push(t('overviewNothingOpen'));
  return bits.length ? bits.join(' · ') : t('overviewNoDescriptionYet');
}
