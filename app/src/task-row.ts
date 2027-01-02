/** What a ticket's row in a chat shows, and how it moves (docs/ticket-notices.md).
 *
 *  Both kinds of in-chat ticket — the chip under the tool call that filed it
 *  and the notice the queue sends when it ends — are drawn as one capsule row:
 *  a status slot, the title, `#n`, a pill and a chevron. This file decides which
 *  status that slot shows, from what the board and the queue really say, and
 *  how long each movement takes; `components/chat.tsx` draws it. The web panel
 *  has the same rules in `web/src/lib/task-row.ts`.
 *
 *  Nothing here is a timer: a row spins because the ticket is running. */

import type { Key } from './i18n';
import type { NoticeState } from './notice';
import type { AgentStatus, DivanColumn, TicketStatus } from './protocol';

/** What the status slot draws. `unknown` is a ticket neither the board nor the
 *  queue has said anything about yet: a still ring, and no word claimed for it. */
export type RowState = 'queued' | 'running' | 'done' | 'failed' | 'blocked' | 'cancelled' | 'unknown';

export interface RowStatus {
  state: RowState;
  /** The round a running ticket is in, shown inside its spinning ring. */
  round: number | null;
}

const FROM_AGENT: Record<AgentStatus, RowState> = {
  queued: 'queued', running: 'running', asking: 'blocked', blocked: 'blocked',
  failed: 'failed', verified: 'done', cancelled: 'cancelled',
};

const FROM_COLUMN: Record<DivanColumn, RowState> = {
  ice_box: 'queued', queued: 'queued', in_progress: 'running', review: 'running', done: 'done',
};

const FROM_TICKET: Record<TicketStatus, RowState> = {
  queued: 'queued', running: 'running', done: 'done', blocked: 'blocked', failed: 'failed', cancelled: 'cancelled',
};

/** The status of a ticket a chat filed.
 *
 *  A board card's agent status where the card has one (the mirror writes it
 *  from the queue), else the card's column; a ticket with no card, its own
 *  status in the queue's snapshot; and neither, `unknown`. The round comes from
 *  the queue's snapshot, which is the only place that counts them. */
export function filedStatus(
  id: number,
  cards: { ustabasi_id: number | null; column: DivanColumn; agent_status?: AgentStatus | null; host?: string }[],
  snapshot: { tickets: { id: number; status: TicketStatus; round?: number }[] } | null | undefined,
  host?: string | null,
): RowStatus {
  const ticket = snapshot?.tickets?.find((t) => t.id === id);
  const card = cards.find((c) => c.ustabasi_id === id && (host == null || c.host === host));
  const state = (card && ((card.agent_status && FROM_AGENT[card.agent_status]) || FROM_COLUMN[card.column]))
    || (ticket && FROM_TICKET[ticket.status]) || 'unknown';
  const round = state === 'running' && ticket && typeof ticket.round === 'number' && ticket.round > 0 ? ticket.round : null;
  return { state, round };
}

/** Everything a filed ticket's row draws from the board, as one string: the
 *  chat redraws its rows when this changes and only then. A row's ring and pill
 *  read the column and agent status; its dropdown, the title and the latest
 *  detail (what the agent last said, else the summary). */
export function cardWords(
  cards: { ustabasi_id: number | null; column: DivanColumn; agent_status?: AgentStatus | null; title?: string; agent_detail?: string; summary?: string }[],
): string {
  return JSON.stringify(cards.filter((c) => c.ustabasi_id != null)
    .map((c) => [c.ustabasi_id, c.column, c.agent_status ?? '', c.title ?? '', c.agent_detail || c.summary || '']));
}

/** A notice is a ticket that ended: its state is the notice's own. */
export const NOTICE_ROW: Record<NoticeState, RowState> = {
  done: 'done', blocked: 'blocked', failed: 'failed', ci: 'failed', note: 'unknown',
};

/** A notice whose pill is not its row's: a red CI is not a failed ticket. */
export const NOTICE_PILL: Partial<Record<NoticeState, Key>> = { ci: 'tnCiRed' };

/** The pill's word: `Completed` for a finished ticket, the notice's own word
 *  for the others (`Failed`, `Needs an answer`). The notice's spoken word for a
 *  finished one stays `Done`. A queued or running ticket has no pill: its ring
 *  says it. */
export const PILL: Partial<Record<RowState, Key>> = {
  done: 'trCompleted', failed: 'tnFailed', blocked: 'tnBlocked', cancelled: 'bdCancelled',
};

/** The movements, in milliseconds, after the reference the owner picked. */
export const MOTION = {
  /** A row fading up as it arrives, and the gap between rows filed together. */
  enter: 450, stagger: 80,
  /** The dropdown opening (height and opacity), the chevron and the corners. */
  drop: 300,
  /** Each detail line after the dropdown starts, one after another. */
  lineDelay: 120, lineStep: 100, line: 300,
  /** One turn of a running ring, and a badge popping in. */
  spin: 1100, pop: 300,
} as const;

/** The curve every movement but the spin uses: cubic-bezier(0.23, 1, 0.32, 1). */
export const EASE = [0.23, 1, 0.32, 1] as const;

/** How a row moves for a person who asked the phone for less motion: not at
 *  all. Nothing spins, nothing waits for the row before it, and the dropdown is
 *  simply open or shut. */
export function motion(reduced: boolean) {
  return {
    spins: !reduced,
    enterDelay: (i: number) => (reduced ? 0 : i * MOTION.stagger),
    lineDelay: (j: number) => (reduced ? 0 : MOTION.lineDelay + j * MOTION.lineStep),
    ms: (n: number) => (reduced ? 0 : n),
  };
}

/** The capsule's corners: round when shut, a card when open. */
export const RADIUS = { closed: 22, open: 14 } as const;
/** The closed row's height, and the square its status sits in. */
export const ROW_HEIGHT = 44;
export const SLOT = 24;
/** Rows filed in one turn stack this far apart. */
export const STACK_GAP = 8;
