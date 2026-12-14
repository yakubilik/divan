/** What a ticket's row in a chat shows, and how it moves.
 *
 *  The panel's half of `app/src/task-row.ts`, rule for rule: the chip under a
 *  call that filed a ticket and the notice that it ended are one capsule row,
 *  and its status slot is drawn from what the board and the queue really say —
 *  never from a timer. `components/TaskRow.tsx` draws it; the movements are in
 *  `styles/divan-app.css` under `.dv-task`. */

import { t, type Key } from './i18n';
import type { NoticeState } from './notice';

/** What the status slot draws. `unknown` is a ticket neither the board nor the
 *  queue has said anything about yet: a still ring, and no word claimed for it. */
export type RowState = 'queued' | 'running' | 'done' | 'failed' | 'blocked' | 'cancelled' | 'unknown';

export interface RowStatus {
  state: RowState;
  /** The round a running ticket is in, written inside its turning ring. */
  round: number | null;
}

const FROM_AGENT: Record<string, RowState> = {
  queued: 'queued', running: 'running', asking: 'blocked', blocked: 'blocked',
  failed: 'failed', verified: 'done', cancelled: 'cancelled',
};
const FROM_COLUMN: Record<string, RowState> = {
  ice_box: 'queued', queued: 'queued', in_progress: 'running', done: 'done',
};
const FROM_TICKET: Record<string, RowState> = {
  queued: 'queued', running: 'running', done: 'done', blocked: 'blocked', failed: 'failed', cancelled: 'cancelled',
};

/** The status of a ticket a chat filed: the board card's agent status, else
 *  its column; with no card, the ticket's own status in the queue; else unknown.
 *  The round is the queue's, and only a running ticket shows one. */
export function filedStatus(
  card: { column: string; agent_status?: string | null } | null | undefined,
  ticket: { status: string; round?: number } | null | undefined,
): RowStatus {
  const state = (card && ((card.agent_status && FROM_AGENT[card.agent_status]) || FROM_COLUMN[card.column]))
    || (ticket && FROM_TICKET[ticket.status]) || 'unknown';
  const round = state === 'running' && ticket && typeof ticket.round === 'number' && ticket.round > 0 ? ticket.round : null;
  return { state, round };
}

/** A notice is a ticket that ended: its state is the notice's own. */
export const NOTICE_ROW: Record<NoticeState, RowState> = {
  done: 'done', blocked: 'blocked', failed: 'failed', ci: 'failed', note: 'unknown',
};

/** The notice's own word for each way a ticket ends, as the row says it: the
 *  keys `NOTICE_WORD` (lib/notice.ts) reads. */
export const NOTICE_KEY: Record<NoticeState, Key> = {
  done: 'loginDone', blocked: 'noticeNeedsAnAnswer', failed: 'noticeFailed', ci: 'noticeCiRed', note: 'noticeFromQueue',
};

/** A notice whose pill is not its row's: a red CI is not a failed ticket. */
export const NOTICE_PILL: Partial<Record<NoticeState, Key>> = { ci: 'noticeCiRed' };

/** The pill: `Completed` for a finished ticket, the notice's word for the
 *  others. A queued or running one has none. */
export const PILL: Partial<Record<RowState, Key>> = {
  done: 'trCompleted', failed: 'noticeFailed', blocked: 'noticeNeedsAnAnswer', cancelled: 'boardCancelled',
};

/** A ticket with no card, by its status in the queue: the phone's words. */
export const STATUS_KEY: Record<string, Key> = {
  queued: 'toneQueued', running: 'toneWorking', done: 'toneDone', blocked: 'terminalWaitingOnYou', failed: 'terminalWaitingOnYou',
  cancelled: 'toneCancelled',
};

/** The dropdown's length, which the closing waits for: `--dv-task-drop`. */
export const DROP_MS = 300;

/** Whether this browser asks for less motion. One with no way to say counts as
 *  asking: a page that cannot be told is not made to wait for an animation. */
export function reducedMotion(): boolean {
  const w = typeof window !== 'undefined' ? window : undefined;
  return !w || typeof w.matchMedia !== 'function' || w.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/** One ticket as the queue's `ustabasi.list` reports it, as far as a row needs. */
export interface QueueTicket { id: number; status: string; round?: number }

/** A row's description with the queue's word added: the status of a ticket the
 *  board has a card for comes from the card, and the queue gives its round; one
 *  with no card is described by its status in the queue alone. */
export function describeWithQueue(
  base: { column: string; title?: string; project?: string | null; detail?: string | null; card?: { column: string; agent_status?: string | null } | null } | null,
  ticket: QueueTicket | undefined,
): { column: string; title?: string; project?: string | null; detail?: string | null; status: RowStatus } | null {
  const status = filedStatus(base?.card ?? null, ticket);
  if (base) return { ...base, status };
  const key = ticket ? STATUS_KEY[ticket.status] : undefined;
  return key ? { column: t(key), status } : null;
}
