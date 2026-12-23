/** What the queue told the owner, kept where the panel can show it again.
 *
 *  ustabasi sends every "done", "asks", "failed" to Telegram and as a push to
 *  the phone, and until now that was the only place it was: a push dismissed
 *  was a result lost. The daemon hands the same messages out as a list
 *  (`ustabasi.notifications`); this polls every paired computer for what is new
 *  since the last answer, remembers which ones the reader has seen, and raises
 *  a browser notification for anything that arrives while the panel is open.
 */
import { create } from 'zustand';
import { queueNotices, type QueueNotice } from './actions';
import { useFleet } from './fleet';
import { t } from './i18n';

export interface Notice extends QueueNotice { host: string }

const polling = new Set<string>();

const SEEN_KEY = 'rac.inbox.seen';
/** A poll is a database read on each computer; a ticket takes minutes. */
export const POLL_MS = 20_000;

function readSeen(): Record<string, number> {
  try { return JSON.parse(localStorage.getItem(SEEN_KEY) || '{}'); } catch { return {}; }
}

interface Inbox {
  items: Notice[];
  /** The newest id each computer has already answered with. */
  last: Record<string, number>;
  /** The newest id the reader has seen, per computer. */
  seen: Record<string, number>;
  /** Fetches what is new; returns only what arrived after a computer's first
   *  answer, which is what is worth a browser notification. */
  poll: () => Promise<Notice[]>;
  markSeen: () => void;
}

export const useInbox = create<Inbox>((set, get) => ({
  items: [],
  last: {},
  seen: readSeen(),
  poll: async () => {
    const fleet = useFleet.getState();
    const news: Notice[] = [];
    await Promise.all(fleet.order.map(async (host) => {
      if (fleet.hosts[host]?.status !== 'online' || polling.has(host)) return;
      polling.add(host);
      const cfg = fleet.hosts[host].cfg;
      try {
        const primed = host in get().last;
        const after = get().last[host] ?? 0;
        const r = await queueNotices(host, after);
        if (!r.available || useFleet.getState().hosts[host]?.cfg !== cfg) return;
        set((s) => {
          const cursor = s.last[host] ?? 0;
          const known = new Set(s.items.filter((n) => n.host === host).map((n) => n.id));
          const add = r.items.filter((n) => {
            if (n.id <= cursor || known.has(n.id)) return false;
            known.add(n.id);
            return true;
          }).map((n) => ({ ...n, host }));
          if (primed) news.push(...add);
          return {
            last: { ...s.last, [host]: Math.max(cursor, r.last, ...add.map((n) => n.id)) },
            items: [...add, ...s.items].sort((a, b) => b.ts - a.ts).slice(0, 120),
          };
        });
      } catch { /* an older daemon, or one that went quiet: nothing to add */ }
      finally { polling.delete(host); }
    }));
    return news;
  },
  markSeen: () => {
    const seen = { ...get().seen };
    for (const n of get().items) seen[n.host] = Math.max(seen[n.host] ?? 0, n.id);
    try { localStorage.setItem(SEEN_KEY, JSON.stringify(seen)); } catch { /* private mode */ }
    set({ seen });
  },
}));

/** How many the reader has not seen. A question Hermes has (`held`) is not
 *  counted: the owner, 23 Dec 2026, "if I am not really needed, I do not want
 *  to see it". */
export function unread(items: Notice[], seen: Record<string, number>): number {
  return items.filter((n) => n.id > (seen[n.host] ?? 0) && !quiet(n)).length;
}

/** A question that is not asked of the owner (`held`): kept in the list for
 *  whoever opens it, never announced or counted. */
const quiet = (n: Notice): boolean => n.kind === 'blocked' && !!n.held;

/** The chat a ticket's notifications were put in, on that computer: the newest
 *  notice that names one. Null when none of what the inbox holds does. */
export function chatOfTicket(items: Notice[], host: string, ticket: number | null | undefined): string | null {
  if (ticket == null) return null;
  return items.find((n) => n.host === host && n.ticket === ticket && !!n.chat)?.chat ?? null;
}

/** What a notice says, said for a list: the ticket's title, and the kind as a
 *  word. The queue's own headline ("#111 ✅ … — done") repeats both. */
export const KIND_WORD: Record<string, string> = {
  done: 'done', get blocked() { return t('chatPaneAsksYou'); }, failed: 'failed', get reminder() { return t('inboxStillWaiting'); },
  get limit() { return t('inboxUsageLimit'); }, get deadline() { return t('inboxPastItsDeadline'); }, get deadman() { return t('inboxQueueStopped'); },
};

/** A browser notification, when the reader allowed them. A click brings the
 *  panel forward and opens the chat the notice was put in (the ticket, where
 *  there is none). */
/** The kinds worth a browser notification: the queue needs the reader, or
 *  stopped. Everything else (done, ci, a limit pause, a digest) stays in the
 *  inbox list, unannounced; a banner for each of them was noise that taught
 *  the reader to ignore the ones that mattered. */
export const ANNOUNCED = new Set(['blocked', 'failed', 'deadman', 'auth']);

export function announce(n: Notice, open: (n: Notice) => void): void {
  if (!ANNOUNCED.has(n.kind) || quiet(n)) return;
  if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return;
  const title = n.ticket ? `#${n.ticket} ${KIND_WORD[n.kind] ?? n.kind}` : (KIND_WORD[n.kind] ?? n.kind);
  const shown = new Notification(title, {
    body: n.title || n.headline, tag: `ustabasi-${n.host}-${n.id}`,
  });
  shown.onclick = () => { window.focus(); open(n); shown.close(); };
}
