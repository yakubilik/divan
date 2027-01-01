/** What was done on a product today.
 *
 *  The computer writes on every chat a line for each thing that has been done
 *  in it (`recap.py`). A product's day is those lines, off the chats that
 *  moved since midnight here, the latest first — a list of work, not of
 *  chats: a chat nothing has come of yet adds nothing to it, and the chats
 *  themselves are down the left of the page.
 */
import type { Chat } from './protocol';

export interface Did {
  key: string;
  text: string;
}

/** How many are shown before the rest is asked for. */
export const TODAY_SHOWN = 5;

/** Midnight before `now`, where the person is. Seconds, like `updated_at`. */
export function midnight(now: number): number {
  const d = new Date(now * 1000);
  d.setHours(0, 0, 0, 0);
  return d.getTime() / 1000;
}

export function today(chats: Chat[], now: number, since = midnight(now)): Did[] {
  const rows: { key: string; text: string; at: number; order: number }[] = [];
  const active = [...chats]
    .filter((c) => !c.archived)
    .sort((a, b) => b.updated_at - a.updated_at);
  let seq = 0;
  for (const c of active) {
    const lines = (c.done || '').split('\n').map((l) => l.trim()).filter(Boolean);
    if (!lines.length) continue;
    if (Array.isArray(c.done_times)) {
      const timed = lines
        .map((text, idx) => ({ text, idx, at: Number(c.done_times?.[idx] ?? 0) }))
        .filter((x) => x.at >= since)
        .reverse();
      for (const x of timed) {
        rows.push({ key: `${c.id}:${x.idx}`, text: x.text, at: x.at, order: seq++ });
      }
      continue;
    }
    const ended = c.done_at === undefined ? c.updated_at : (c.done_at ?? 0);
    if (ended < since) continue;
    lines.reverse().forEach((text, i) => {
      rows.push({ key: `${c.id}:${i}`, text, at: ended, order: seq++ });
    });
  }
  return rows
    .sort((a, b) => b.at - a.at || a.order - b.order)
    .map(({ key, text }) => ({ key, text }));
}
