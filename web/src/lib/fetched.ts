/** A decoration that comes in a file of its own, fetched the first time it is
 *  wanted rather than with the panel.
 *
 *  `null` until it is here. A fetch that fails (the network gone for a moment)
 *  draws nothing and is asked for again the next time it is wanted; React's own
 *  `lazy` would keep the failure until the page is reloaded. */
import { useEffect, useState } from 'react';

const here = new Map<() => Promise<unknown>, unknown>();

export function useFetched<T>(load: () => Promise<T>, wanted: boolean): T | null {
  const [part, setPart] = useState<T | null>(() => (here.get(load) as T | undefined) ?? null);
  useEffect(() => {
    if (!wanted || part) return;
    let on = true;
    load().then(
      (got) => { here.set(load, got); if (on) setPart(() => got); },
      () => { /* asked for again the next time it is wanted */ },
    );
    return () => { on = false; };
  }, [load, wanted, part]);
  return part;
}
