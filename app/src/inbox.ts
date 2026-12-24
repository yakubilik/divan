import { useEffect, useState } from 'react';
import { AppState } from 'react-native';
import { useIsFocused } from '@react-navigation/native';
/** What the queue sent, kept on the phone for reading again (the panel's
 *  `web/src/lib/inbox.ts`, for one computer: the one this phone is on).
 *
 *  The push is still how a result arrives; this is where it is when the push
 *  is gone. When the newest one the reader has seen came to them is kept per
 *  computer, so the count on the dashboard is what came in since. */
import * as SecureStore from 'expo-secure-store';
import { create } from 'zustand';
import { useStore } from './store';
import type { QueueNotice } from './protocol';

let polling: Promise<void> | null = null;
let stopPolling: (() => void) | null = null;
let seenWrite: Promise<void> = Promise.resolve();
const SEEN_KEY = 'rac.inbox.seen';
export const POLL_MS = 20_000;

interface Inbox {
  host: string | null;
  items: QueueNotice[];
  last: number;
  seen: number;
  poll: () => Promise<void>;
  markSeen: (host: string, top: number) => void;
}

export const useInbox = create<Inbox>((set, get) => ({
  host: null,
  items: [],
  last: 0,
  seen: 0,
  poll: () => {
    if (polling) return polling;
    const work = (async () => {
      const st = useStore.getState();
      const host = st.activeHostId;
      if (!host || st.conn !== 'online') return;
      // A different computer is a different inbox: start it over.
      if (host !== get().host) {
        const kept = await SecureStore.getItemAsync(`${SEEN_KEY}.${host}`).catch(() => null);
        if (useStore.getState().activeHostId !== host) return;
        set({ host, items: [], last: 0, seen: Number(kept) || 0 });
      }
      try {
        const r = await st.queueNotices(get().last);
        if (!r.available || useStore.getState().activeHostId !== host) return;
        const known = new Set(get().items.map((n) => n.id));
        const add = r.items.filter((n) => !known.has(n.id));
        set({ items: [...add, ...get().items].sort((a, b) => b.ts - a.ts).slice(0, 120),
              last: Math.max(r.last, get().last) });
      } catch { /* an older daemon: no inbox to show */ }
    })();
    polling = work.finally(() => { polling = null; });
    return polling;
  },
  markSeen: (host, top) => {
    if (host !== get().host || host !== useStore.getState().activeHostId || !get().items.some((n) => n.ts === top)) return;
    if (top <= get().seen) return;
    set({ seen: top });
    seenWrite = seenWrite.then(() => SecureStore.setItemAsync(`${SEEN_KEY}.${host}`, String(top))).catch(() => {});
  },
}));

/** Stack screens stay mounted. Only the focused, unlocked foreground screen
 *  owns a polling interval; a request already in flight is shared. */
export function useInboxPolling(): boolean {
  const focused = useIsFocused();
  const [foreground, setForeground] = useState(AppState.currentState !== 'background' && AppState.currentState !== 'inactive');
  const ready = useStore((s) => s.ready && !s.locked);
  const host = useStore((s) => s.activeHostId);
  const conn = useStore((s) => s.conn);
  useEffect(() => {
    const sub = AppState.addEventListener('change', (state) => setForeground(state === 'active'));
    return () => sub.remove();
  }, []);
  const active = focused && foreground && ready;
  useEffect(() => {
    if (!active || !host || conn !== 'online') return;
    stopPolling?.();
    const poll = () => { void useInbox.getState().poll(); };
    poll();
    const timer = setInterval(poll, POLL_MS);
    const stop = () => { clearInterval(timer); if (stopPolling === stop) stopPolling = null; };
    stopPolling = stop;
    return stop;
  }, [active, host, conn]);
  return active;
}

/** By time and not by id: a question handed over late is older than what was
 *  seen meanwhile. A number too small to be a time is the id an earlier app kept. */
export function unread(items: QueueNotice[], seen: number): number {
  return items.filter((n) => (seen > 0 && seen < 1e9 ? n.id : n.ts) > seen).length;
}

export const KIND_KEY: Record<string, string> = {
  done: 'kindDone', blocked: 'kindBlocked', failed: 'kindFailed', reminder: 'kindReminder',
  limit: 'kindLimit', deadline: 'kindDeadline', deadman: 'kindDeadman',
};
