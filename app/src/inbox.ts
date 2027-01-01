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
/** One map of computer id -> the newest notice time read there. One key for
 *  all of them: an id can be an address (`100.64.0.1:8790`), and the secure
 *  store takes only letters, digits, `.`, `_` and `-` in a key. */
const SEEN_KEY = 'rac.inbox.seen';
export const POLL_MS = 20_000;

async function readSeenMap(): Promise<Record<string, number>> {
  try {
    const parsed = JSON.parse((await SecureStore.getItemAsync(SEEN_KEY)) || '{}');
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
  } catch { return {}; }
}

/** Where the reader got to on this computer. An earlier app kept it under a
 *  key of its own, which only an id the store accepts could have. */
async function readSeen(host: string): Promise<number> {
  const kept = Number((await readSeenMap())[host]);
  if (kept > 0) return kept;
  if (!/^[\w.-]+$/.test(host)) return 0;
  return Number(await SecureStore.getItemAsync(`${SEEN_KEY}.${host}`).catch(() => null)) || 0;
}

function writeSeen(host: string, top: number): void {
  seenWrite = seenWrite.then(async () => {
    const all = await readSeenMap();
    if ((Number(all[host]) || 0) >= top) return;
    await SecureStore.setItemAsync(SEEN_KEY, JSON.stringify({ ...all, [host]: top }));
  }).catch(() => {});
}

/** Whose inbox the phone may show: the computer in use, unless it refused
 *  this phone. */
function owner(s: { activeHostId: string | null; host: { historyDenied?: boolean } | null }): string | null {
  return s.host?.historyDenied ? null : s.activeHostId;
}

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
      const host = owner(st);
      // What another computer sent is dropped whether or not this one answers.
      if (get().host !== null && get().host !== host) set({ host: null, items: [], last: 0, seen: 0 });
      if (!host || st.conn !== 'online') return;
      // A different computer is a different inbox: start it over.
      if (host !== get().host) {
        const kept = await readSeen(host);
        if (owner(useStore.getState()) !== host) return;
        set({ host, items: [], last: 0, seen: kept });
      }
      try {
        const r = await st.queueNotices(get().last);
        if (!r.available || owner(useStore.getState()) !== host) return;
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
    if (host !== get().host || host !== owner(useStore.getState()) || !get().items.some((n) => n.ts === top)) return;
    if (top <= get().seen) return;
    set({ seen: top });
    writeSeen(host, top);
  },
}));

const NONE: QueueNotice[] = [];

/** The inbox as a screen draws it: the notices of the computer in use, or
 *  none. After a switch, or a computer that refused this phone, what the last
 *  one sent is not shown under this one's name, online or not, until this one
 *  answers: those notices name that computer's chats and ticket numbers. */
export function useShownInbox(): { host: string | null; items: QueueNotice[]; seen: number } {
  const mine = useStore((s) => owner(s));
  const host = useInbox((s) => s.host);
  const items = useInbox((s) => s.items);
  const seen = useInbox((s) => s.seen);
  return host && host === mine ? { host, items, seen } : { host: null, items: NONE, seen: 0 };
}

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

/** A notice's kind as a word. The queue sends more kinds than have words here
 *  (a sign-in that expired, a full disk, a red CI run): those are named as the
 *  queue names them, as the panel does, and never called done. */
export function kindWord(kind: string, T: (key: any) => string): string {
  const key = KIND_KEY[kind];
  return key ? T(key) : kind;
}
