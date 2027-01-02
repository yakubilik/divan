/** What a conversation filed, read off what its agent ran (HANDOVER §4.8).
 *
 *  Hermes files work by running the queue's own command, and the command
 *  answers in one fixed line — `#127 queued: Refund policy page  (worker …)`.
 *  That line is the record that a card came out of this conversation, so it is
 *  read from the tool's own output and nowhere else: no number is guessed and
 *  nothing is filed by the panel. */

import { COLUMN_LABEL } from './board';
import { shown } from './divan';
import { STATUS_KEY } from './tickets';
import type { Key } from './i18n';
import type { DivanColumn, TicketStatus } from './protocol';

/** One ticket a tool call filed: its number and the title it was given. */
export interface Filed { id: number; title: string }

const QUEUED = /^#(\d+) queued: (.+?)(?:\s{2,}\(.*)?$/gm;

/** Every ticket a tool's output says it filed. */
export function filedBy(output: string | null | undefined): Filed[] {
  const out: Filed[] = [];
  for (const m of String(output ?? '').matchAll(QUEUED)) {
    const title = m[2].trim();
    if (title) out.push({ id: Number(m[1]), title });
  }
  return out;
}

/** Where a filed ticket opens on the phone: its card where a board has one,
 *  and the bare ticket where none does. */
export function ticketRoute(
  cards: { id: string; host: string; ustabasi_id: number | null }[],
  id: number,
  host?: string | null,
): string {
  const card = cards.find((c) => c.ustabasi_id === id && (host == null || c.host === host));
  return card ? `/card/${card.id}?host=${card.host}&from=chat` : `/ticket/${id}?from=chat`;
}

/** The word on a filed ticket's chip in the chat.
 *
 *  The board card's column where a board has a card for the ticket: that is
 *  where the work is arranged, and it is what the card opens on. A ticket filed
 *  straight into a computer's own queue has no card, so its own status in the
 *  queue's snapshot is the next best answer. And a ticket that is in neither —
 *  the snapshot not loaded yet, the queue having trimmed it as long closed, a
 *  computer too old to be asked — says only that it is a ticket: calling it
 *  queued was the chip claiming a state nobody had read (ticket #5 stayed
 *  "Queued" long after it was merged). */
export function filedLabel(
  id: number,
  cards: { ustabasi_id: number | null; column: DivanColumn; host?: string }[],
  snapshot: { tickets: { id: number; status: TicketStatus }[] } | null | undefined,
  T: (key: Key, params?: Record<string, string | number>) => string,
  host?: string | null,
): string {
  const card = cards.find((c) => c.ustabasi_id === id && (host == null || c.host === host));
  const column = card ? COLUMN_LABEL[shown(card.column)] : undefined;
  if (column) return T(column);
  const ticket = snapshot?.tickets?.find((t) => t.id === id);
  const status = ticket ? STATUS_KEY[ticket.status] : undefined;
  if (status) return T(status);
  return T('chCardOpen', { n: id });
}
