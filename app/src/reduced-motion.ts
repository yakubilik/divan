import { useEffect, useState } from 'react';
import { AccessibilityInfo } from 'react-native';

/** Whether the phone is set to Reduce Motion (Settings › Accessibility ›
 *  Motion), and kept current while the screen is up.
 *
 *  Starts at false and asks once: the first frame of a screen may still move,
 *  which is what every app reading this setting does. A platform that cannot
 *  answer leaves it at false. */
export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    let live = true;
    const info: any = AccessibilityInfo;
    Promise.resolve(info?.isReduceMotionEnabled?.())
      .then((v) => { if (live && typeof v === 'boolean') setReduced(v); })
      .catch(() => {});
    const sub = info?.addEventListener?.('reduceMotionChanged', (v: boolean) => setReduced(!!v));
    return () => { live = false; sub?.remove?.(); };
  }, []);
  return reduced;
}
