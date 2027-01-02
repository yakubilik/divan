// Pure fold from a chat's stored events into the rows its transcript draws.
import type { RacEvent } from './protocol';
import { widgetOf } from './widgets';

export interface TimelineItem {
  key: string;
  kind: 'user' | 'assistant' | 'tool' | 'tools' | 'approval' | 'done' | 'error' | 'switch' | 'learned' | 'handover';
  data: any;
  legacy?: 'active' | 'pending' | 'blocked' | 'done';
  result?: any;
  decision?: string | null;
  /** Why an `expired` approval expired: 'timeout', or 'restart' when the daemon dropped it. */
  why?: string | null;
  /** How a handover ended (`handover.closed`): done, cancelled, timeout or
   *  dropped; null while it is still waiting on the person. */
  closed?: string | null;
  /** When the event was written, in seconds: a shared key's hour runs from it. */
  ts?: number;
}

export function buildTimeline(events: RacEvent[]): TimelineItem[] {
  const items: TimelineItem[] = [];
  const toolIdx = new Map<string, number>();
  const userIdx = new Map<number, number>();
  const apprIdx = new Map<string, number>();
  const handIdx = new Map<string, number>();
  // The legacy messages not done yet, in order. Only these are looked at on
  // each event: going through every item for every event made the work grow
  // with the square of the history held, and a long chat stopped answering.
  let open: TimelineItem[] = [];
  function legacyBoundary(event: string, data: any) {
    if (!open.length) return;
    settleLegacy(event, data);
    open = open.filter((item) => item.legacy !== 'done');
  }
  function settleLegacy(event: string, data: any) {
    if (event === 'pool.exhausted' || event === 'message.user' && data?.delivery_state == null && !data?.queued) {
      for (const item of open) if (event === 'pool.exhausted' || item.legacy !== 'active') {
        item.legacy = 'done';
        item.data = { ...item.data, queued: false, held: false };
      }
    }
    const active = open.some((item) => item.legacy === 'active');
    const terminal = event === 'turn.done' || event === 'turn.error';
    const pending = active ? undefined : open.find((item) => item.legacy === 'pending');
    const starts = !active && (event === 'turn.started' || (event === 'message.assistant' && !data?.origin && !!pending &&
      items.slice(items.indexOf(pending) + 1).some((item) => item.kind === 'done' || item.kind === 'error')));
    if (!terminal && !starts) return;
    let consumed = false;
    for (const item of open) {
      if (item.legacy === 'done') continue;
      // A silent or truncated preceding turn has no active user bubble. Its
      // completion only unblocks the first arrival; it did not process it.
      if (item.legacy === 'blocked' && data?.stop_reason !== 'interrupted') {
        consumed = true;
        if (terminal) item.legacy = 'pending';
        continue;
      }
      if (terminal && data?.stop_reason === 'interrupted' || terminal && item.legacy === 'active' ||
          !active && !consumed && item.legacy === 'pending') {
        consumed = true;
        item.legacy = terminal ? 'done' : 'active';
        item.data = { ...item.data, queued: false, held: false };
      }
    }
  }
  for (const ev of events) {
    if (['message.delivery', 'turn.done', 'turn.error'].includes(ev.event) && Array.isArray(ev.data?.deliveries)) {
      for (const row of ev.data.deliveries) {
        const i = userIdx.get(row.seq);
        if (i == null) continue;
        const item = items[i];
        if (item.legacy) open = open.filter((o) => o !== item);
        items[i] = { ...item, legacy: undefined, data: { ...item.data, delivery_state: row.state,
          queued: row.state === 'pending' || row.state === 'held', held: row.state === 'held' } };
      }
    }
    legacyBoundary(ev.event, ev.data);
    switch (ev.event) {
      case 'message.transcribed': {
        const index = userIdx.get(ev.data.seq);
        if (index != null) {
          const item = items[index];
          // Only a subsequent delivery event can put this note in the agent's queue.
          items[index] = { ...item, data: { ...item.data, text: ev.data.text, attachments: ev.data.attachments, queued: false } };
        }
        break;
      }
      case 'message.user': {
        if (ev.seq != null) userIdx.set(ev.seq, items.length);
        const queued = ev.data?.delivery_state == null ? !!ev.data?.queued :
          ev.data?.queued !== false && (ev.data?.delivery_state === 'pending' || ev.data?.delivery_state === 'held');
        const held = ev.data?.delivery_state == null ? Boolean(ev.data?.held && queued) :
          queued && ev.data?.delivery_state === 'held';
        items.push({ key: `u${ev.seq}`, kind: 'user',
          legacy: ev.data?.delivery_state == null ? (!ev.data?.queued ? 'active' : ev.data?.held ||
            open.length ? 'pending' : 'blocked') : undefined,
          data: { ...ev.data, queued, held } });
        if (items[items.length - 1].legacy) open.push(items[items.length - 1]);
        break;
      }
      case 'message.assistant': items.push({ key: `a${ev.seq}`, kind: 'assistant', data: ev.data, ts: ev.ts }); break;
      case 'tool.use': toolIdx.set(ev.data.id, items.length); items.push({ key: `t${ev.seq}`, kind: 'tool', data: ev.data }); break;
      case 'tool.result': { const i = toolIdx.get(ev.data.id); if (i != null) items[i] = { ...items[i], result: ev.data }; break; }
      case 'approval.request': {
        // The tool card for this call arrives just before its approval; show the decision above it.
        const last = items[items.length - 1];
        const pos = last && last.kind === 'tool' && !last.result && last.data.tool === ev.data.tool ? items.length - 1 : items.length;
        items.splice(pos, 0, { key: `p${ev.seq}`, kind: 'approval', data: ev.data, decision: null });
        apprIdx.set(ev.data.request_id, pos);
        if (pos === items.length - 2) toolIdx.set(last.data.id, items.length - 1);
        break;
      }
      case 'approval.resolved': { const i = apprIdx.get(ev.data.request_id); if (i != null) items[i] = { ...items[i], decision: ev.data.decision, why: ev.data.why ?? null }; break; }
      // An agent waiting on the person's hands in its browser (`divan
      // handover`): a card where it asked, collapsed to a line once it ended.
      case 'handover.open':
        handIdx.set(ev.data?.handover_id, items.length);
        items.push({ key: `ho${ev.seq}`, kind: 'handover', data: ev.data, closed: null, ts: ev.ts });
        break;
      case 'handover.closed': {
        const i = handIdx.get(ev.data?.handover_id);
        if (i != null) items[i] = { ...items[i], closed: ev.data?.state || 'cancelled' };
        break;
      }
      case 'turn.done': items.push({ key: `d${ev.seq}`, kind: 'done', data: ev.data }); break;
      case 'turn.error': items.push({ key: `e${ev.seq}`, kind: 'error', data: ev.data }); break;
      // The pool moved this chat to another sign-in, or found it had nowhere
      // to move it to. Either way the reader is owed a line saying so: the
      // answer that follows comes from a session that was handed a summary.
      case 'account.switched': items.push({ key: `s${ev.seq}`, kind: 'switch', data: ev.data }); break;
      case 'pool.exhausted': items.push({ key: `x${ev.seq}`, kind: 'switch', data: { ...ev.data, to: null } }); break;
      // Hermes's review after a turn, shown only when it changed something.
      case 'hermes.review': if (ev.data?.actions?.length) items.push({ key: `h${ev.seq}`, kind: 'learned', data: ev.data }); break;
    }
    if (ev.data?._clientTurnStarted) legacyBoundary('turn.started', {});
  }
  return groupTools(items);
}

/** Fold every run of tool calls into one line, as the web panel does
 *  (web/src/lib/steps.ts): between two things the agent said, the calls are
 *  one "Ran 5 commands" row, and the cards are behind its chevron. A running
 *  call folds too; the working row under the transcript says the turn is
 *  live. Approvals and handovers break a run, and a widget call is an answer
 *  drawn as its card (src/widgets.ts), so it is never folded. */
function groupTools(items: TimelineItem[]): TimelineItem[] {
  const out: TimelineItem[] = [];
  let run: TimelineItem[] = [];
  const flush = () => {
    if (run.length) out.push({ key: `g${run[0].key}`, kind: 'tools', data: run });
    run = [];
  };
  for (const it of items) {
    if (it.kind === 'tool' && !widgetOf(it.data.tool, it.data.input, !!it.result && !it.result.is_error)) { run.push(it); continue; }
    flush();
    out.push(it);
  }
  flush();
  return out;
}
