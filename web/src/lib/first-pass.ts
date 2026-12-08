/** The panel's first pass: what each region waits for before it is drawn.
 *
 *  A refresh used to draw the panel three or four times over. Each region was
 *  drawn from nothing and then again as every computer's answers came in —
 *  the chat list, the roster, the limits, the board — and whatever was under
 *  or beside it moved each time: the chat list jumped when the roster
 *  arrived, the conversation narrowed when a question's window opened, the
 *  composer's controls slid as their words were filled in (6 Dec 2026).
 *
 *  Now a region drawn from a computer's answers waits for the first of them,
 *  showing one steady loading state meanwhile — nothing, or a frame the size
 *  of what will be in it — and is then drawn once. What a computer still owes
 *  is on its row (`HostSlot.unheard`, lib/fleet.ts): set when the row is
 *  made, cleared part by part as each first answer comes back or fails, and
 *  all at once when the computer cannot be reached, since nothing is coming
 *  from it soon.
 *
 *  Nothing waits for ever: `FIRST_PASS_MS` after the page opened every region
 *  is drawn with what it has. And a region drawn once stays drawn: answers
 *  after that — a reconnect, a poll, something new — change it in place, not
 *  by hiding it again.
 */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useFleet, type FirstAnswer, type HostSlot } from './fleet';

/** How long after the page opened a region waits at most: room for a slow
 *  computer's first answers (the sign-ins shell out to the CLIs), short enough
 *  that one that never answers does not hold the page. */
export const FIRST_PASS_MS = 3000;

/** Milliseconds since this page was opened. */
const sinceOpened = (): number =>
  (typeof performance !== 'undefined' ? performance.now() : Number.POSITIVE_INFINITY);

/** Whether a computer still owes one of these first answers. A row without
 *  the record (one a test fills by hand) owes nothing. */
export function owes(slot: Pick<HostSlot, 'unheard'> | null | undefined, parts: readonly FirstAnswer[]): boolean {
  return !!slot?.unheard && parts.some((p) => slot.unheard![p]);
}

/** Whether this row is a live connection's, rather than one a test filled by
 *  hand: only a live row has anything still to come. */
export function live(slot: Pick<HostSlot, 'unheard'> | null | undefined): boolean {
  return !!slot?.unheard;
}

const never = () => () => {};

/** Whether this is a page drawn to a string (the checks do that, with the
 *  stores filled by hand) rather than in a browser: nothing is on its way to
 *  one of those, and it is drawn whole. */
function useDrawnToString(): boolean {
  return useSyncExternalStore(never, () => false, () => true);
}

/** Whether a region drawn from `parts` may be drawn: every computer in `hosts`
 *  (all of them when it is left out) has given those first answers, or cannot,
 *  and `also` — what the region asks for itself — holds; or the page has
 *  waited long enough. Once true, true for the life of the component. */
export function useAnswered(parts: readonly FirstAnswer[],
                            hosts?: readonly (string | null | undefined)[] | null,
                            also = true): boolean {
  const string = useDrawnToString();
  // Before the fleet has booted there are no rows to owe anything, and nothing
  // is known yet either: the paired computers are read in an effect, after
  // the first render. Nor while the computer picked last time is still on its
  // way from the directory (`pending`): what is focused meanwhile is the one
  // that served the page, and drawing it first was a whole second panel
  // before the right one (7 Dec 2026).
  const owed = useFleet((s) => !s.ready || !!s.pending
    || (hosts ?? s.order).some((k) => !!k && owes(s.hosts[k], parts)));
  const [late, setLate] = useState(() => sinceOpened() >= FIRST_PASS_MS);
  const drawn = useRef(false);
  useEffect(() => {
    if (late || drawn.current) return;
    const timer = setTimeout(() => setLate(true), Math.max(0, FIRST_PASS_MS - sinceOpened()));
    return () => clearTimeout(timer);
  }, [late]);
  if ((!owed && also) || late || string) drawn.current = true;
  return drawn.current;
}
