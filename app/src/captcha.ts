// A finger on the captcha screen, turned into what the daemon replays in the
// browser (daemon/divan/captcha.py, `input`). Kept apart from the screen so the
// decisions in it — was that a tap or a drag, what did that key do — can be
// checked on their own.
//
// This file exists twice, byte for byte: `app/src/captcha.ts` and
// `web/src/lib/captcha.ts` (web/scripts/test-handover.mjs holds them equal).

/** x and y in 0..1 across the box, and when, in milliseconds. */
export type CapPoint = [number, number, number];

const clamp = (v: number) => Math.min(1, Math.max(0, v));

/** A tap if the finger stayed within `slop` points of where it landed, else a
 *  drag that keeps its timing. Nothing for an empty gesture. */
export function capPoints(pts: CapPoint[], w: number, h: number, slop = 8): any | null {
  if (!pts.length || !w || !h) return null;
  const [x0, y0] = pts[0];
  const far = pts.some(([x, y]) => Math.hypot((x - x0) * w, (y - y0) * h) > slop);
  if (!far) return { type: 'tap', x: clamp(x0), y: clamp(y0) };
  const t0 = pts[0][2];
  // A long drag is thinned, never cut: the end of it is where the piece lands.
  const step = Math.max(1, Math.ceil(pts.length / 300));
  const kept = pts.filter((_, i) => i % step === 0 || i === pts.length - 1);
  return { type: 'drag', points: kept.map(([x, y, t]) => [clamp(x), clamp(y), t - t0]) };
}

/** A finger swiped over a sign-in or a code page is a scroll there, the
 *  page moving with the finger as in a phone's own browser (`w`, `h`: the
 *  frame's region in CSS pixels). Anything but a drag is left as it is. */
export function swipeToScroll(out: any, w: number, h: number): any {
  if (out?.type !== 'drag') return out;
  const [x0, y0] = out.points[0];
  const [x1, y1] = out.points[out.points.length - 1];
  return { type: 'scroll', x: x0, y: y0, dx: Math.round((x0 - x1) * w), dy: Math.round((y0 - y1) * h) };
}

/** The most the daemon types in one `text` action. */
const TEXT_MAX = 1024;

/** What the keyboard did, as the page is to be told it, key by key.
 *
 *  The keyboard types into a field of our own that nobody sees, and every
 *  change to it is passed on: `before` is what it held, `after` what it holds
 *  now. Its caret is kept at the end, so a change is always some characters
 *  taken off the end (a Backspace each) and then some added (typed). That
 *  covers a key, a paste, a word the keyboard composed or corrected, and a
 *  password or a code the phone filled in. Counted in characters, not UTF-16
 *  halves, so one Backspace takes off one emoji. */
export function typedActions(before: string, after: string): any[] {
  const a = Array.from(before);
  const b = Array.from(after);
  let same = 0;
  while (same < a.length && same < b.length && a[same] === b[same]) same++;
  const out: any[] = [];
  for (let n = a.length - same; n > 0; n--) out.push({ type: 'key', key: 'Backspace' });
  for (let i = same; i < b.length; i += TEXT_MAX) out.push({ type: 'text', text: b.slice(i, i + TEXT_MAX).join('') });
  return out;
}

/** The most actions the daemon replays from one `input` call. */
const BATCH = 20;

/** What lands at a place on the picture, and so belongs to the frame it was
 *  made on. A key or a piece of text goes to whichever field has the focus:
 *  it carries no frame, so it is never refused because newer pictures have
 *  been shown since (the daemon keeps the last few, counted across every
 *  open view), which would leave the page's field short of letters. */
const PLACED = new Set(['tap', 'drag', 'scroll']);

/** Sends input one call at a time, in the order it was made.
 *
 *  The daemon answers calls side by side, so a click and the first key typed
 *  after it, sent at once, could reach the page the other way round and type
 *  into the field that had the focus before. What is made while a call is out
 *  waits and goes in the next one, a few keys together: over a slow link the
 *  typing arrives in fewer calls, never out of order. A tap, a drag or a
 *  scroll keeps the frame it was made on (`PLACED`), a key none. A refused
 *  call drops what was waiting behind it: the
 *  person sees the error and does it again on the fresh picture
 *  (docs/PROTOCOL.md, `stale_frame`). */
export function inputQueue(call: (actions: any[], frame?: number) => Promise<unknown>,
                           failed: (e: any) => void): (actions: any[], frame?: number) => void {
  let queue: { a: any; frame?: number }[] = [];
  let busy = false;
  const pump = async () => {
    busy = true;
    while (queue.length) {
      const frame = queue[0].frame;
      let n = 0;
      while (n < queue.length && n < BATCH && queue[n].frame === frame) n++;
      const batch = queue.splice(0, n).map((q) => q.a);
      try { await call(batch, frame); } catch (e) { queue = []; failed(e); }
    }
    busy = false;
  };
  return (actions, frame) => {
    if (!actions.length) return;
    queue.push(...actions.map((a) => ({ a, frame: PLACED.has(a?.type) ? frame : undefined })));
    if (!busy) void pump();
  };
}

/** What a phone's keyboard does when a frame arrives after a tap or an Enter
 *  on a sign-in or a code page (`asked`: the frame it was made on, and when).
 *  The page decides, as in a phone's own browser: up once a newer frame
 *  shows a field with the focus, away once one a second after still shows
 *  none, and nothing yet before either. */
export function keyboardAfter(asked: { frame: number; at: number },
                              f: { frame: number; focus?: unknown }, now: number): 'open' | 'close' | null {
  if (f.frame <= asked.frame) return null;
  if (f.focus) return 'open';
  return now - asked.at > 1000 ? 'close' : null;
}
