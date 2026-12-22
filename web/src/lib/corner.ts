/** Keeping a chat's box clear of the corner.
 *
 *  The windows and the row of tabs at the bottom right (`components/Sessions`)
 *  stand over the page, fixed. On a wide screen the chat's column ends short
 *  of them; on a narrower one they lay over the end of its box, and the send
 *  disc under them could neither be seen nor pressed — it looked as if the
 *  button had gone, typically right after a send opened or woke a window.
 *
 *  So everything the corner draws carries `data-corner`, says so (`CORNER`)
 *  whenever it moves, and a box asks how far its right edge must come in to
 *  stand clear of whatever overlaps it (`clearance`). */
import { useEffect, useLayoutEffect, useState, type RefObject } from 'react';

/** The event the corner sends after it has drawn or moved anything. */
export const CORNER = 'dv-corner';
/** The space left between the box and a window beside it. */
const GAP = 12;
/** A box narrower than this has no room left to type beside its three discs;
 *  below it the box keeps its width and the corner wins, as on a phone. */
const NARROWEST = 180;

type Rect = { left: number; right: number; top: number; bottom: number };

/** How many pixels `box` must give up on its right to clear every one of
 *  `corner`: each that overlaps it pushes its right edge to that one's left,
 *  less the gap. Nothing overlapping, or nothing worth keeping: 0. */
export function clearance(box: Rect, corner: Rect[]): number {
  let edge = box.right;
  for (const c of corner) {
    if (c.right <= c.left || c.bottom <= c.top) continue;
    if (c.top >= box.bottom || c.bottom <= box.top) continue;
    if (c.left >= box.right || c.right <= box.left) continue;
    edge = Math.min(edge, c.left - GAP);
  }
  if (edge - box.left < NARROWEST) return 0;
  return Math.max(0, Math.round(box.right - edge));
}

/** For whatever draws in the corner: tell the boxes under it to measure
 *  again after every draw (it may have opened, closed or moved something),
 *  and once more when it goes. */
export function useCornerMoved(): void {
  useLayoutEffect(moved);
  useEffect(() => moved, []);
}

/** Made with the window's own Event: in the tests' jsdom the global one is
 *  Node's, which that window refuses. */
function moved(): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new window.Event(CORNER));
}

/** The pixels `ref`'s element should take in from its right to clear the
 *  corner, kept up to date as the window resizes and the corner changes. The
 *  element measured is the one the padding goes on, so its own rectangle does
 *  not move with the answer. A box inside the corner (a chat window's own) is
 *  never moved, nor one in a window opened out over the page
 *  (`data-corner-own`), which the corner is not in front of. */
export function useClearOfCorner(ref: RefObject<HTMLElement | null>): number {
  const [inset, setInset] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || el.closest('[data-corner], [data-corner-own]')) return;
    // Pages without frames to wait for (the tests' jsdom) measure on a timer.
    const later = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (f: () => void) => window.setTimeout(f, 16);
    const drop = typeof cancelAnimationFrame === 'function' ? cancelAnimationFrame : (n: number) => window.clearTimeout(n);
    let frame = 0;
    const measure = () => {
      frame = 0;
      const corner = [...document.querySelectorAll<HTMLElement>('[data-corner]')]
        .map((c) => c.getBoundingClientRect());
      setInset(clearance(el.getBoundingClientRect(), corner));
    };
    const soon = () => { if (!frame) frame = later(measure); };
    measure();
    const seen = typeof ResizeObserver === 'function' ? new ResizeObserver(soon) : null;
    seen?.observe(el);
    window.addEventListener('resize', soon);
    window.addEventListener(CORNER, soon);
    return () => {
      if (frame) drop(frame);
      seen?.disconnect();
      window.removeEventListener('resize', soon);
      window.removeEventListener(CORNER, soon);
    };
  }, [ref]);
  return inset;
}
