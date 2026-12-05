import { useEffect, useState } from 'react';
import { AccessibilityInfo } from 'react-native';

/** Reduce Motion (Settings › Accessibility › Motion), as last heard.
 *
 *  Asked once for the whole app and then kept current by the system's own
 *  notice of a change, so a row mounted later knows the answer on its very
 *  first frame instead of starting to move and then stopping. A platform that
 *  cannot answer leaves it off. */
let reduced = false;
let asked = false;
const listeners = new Set<(on: boolean) => void>();

function set(on: unknown) {
  reduced = !!on;
  listeners.forEach((l) => l(reduced));
}

function ask() {
  if (asked) return;
  asked = true;
  const info: any = AccessibilityInfo;
  Promise.resolve(info?.isReduceMotionEnabled?.())
    .then((v) => { if (typeof v === 'boolean') set(v); })
    .catch(() => {});
  info?.addEventListener?.('reduceMotionChanged', set);
}

/** Whether the phone asks for less motion, and a redraw when that changes. */
export function useReducedMotion(): boolean {
  ask();
  const [on, setOn] = useState(reduced);
  useEffect(() => {
    listeners.add(setOn);
    setOn(reduced);
    return () => { listeners.delete(setOn); };
  }, []);
  return on;
}
