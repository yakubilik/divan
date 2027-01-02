import { create } from 'zustand';
import { t } from './i18n';
import type { RacEvent } from './protocol';
import { clientFor, onAnyEvent, onAnyStatus, useFleet } from './fleet';
import type { ConnStatus } from './ws';

/** One thing drawn in a conversation. Built by folding the daemon's event log,
 *  which is the only description of a chat that exists: there is no message
 *  table, just `events` ordered by seq. */
export type Item =
  | { kind: 'user'; id: string; ts: number; text: string; attachments: any[]; queued: boolean; held?: boolean; legacy?: 'active' | 'pending' | 'blocked' | 'done';
      /** Set on a note another agent's chat sent (`divan chat send`): drawn as one line, not a bubble. */
      from?: { chat: string; name: string } }
  | { kind: 'assistant'; id: string; ts: number; segment: number; text: string; done: boolean; attachments?: any[];
      /** Set on what an agent's routine delivered on its own (docs/RESIDENTS.md). */
      origin?: { kind: string; title?: string; status?: string } }
  | { kind: 'thinking'; id: string; ts: number; text: string }
  | {
      kind: 'tool'; id: string; ts: number; tool: string; input: any;
      output: string | null; isError: boolean; running: boolean;
    }
  | {
      kind: 'approval'; id: string; ts: number; requestId: string; tool: string; input: any;
      structured?: boolean; preview: string; danger: boolean; reason: string | null;
      decision: 'allow' | 'allow_session' | 'deny' | 'expired' | null;
      /** Why an `expired` one expired: 'timeout', or 'restart' when the daemon dropped it. */
      why?: string | null;
    }
  | {
      /** An agent's browser waiting on the person's hands (`divan handover`,
       *  daemon captcha.py): a captcha, a site's sign-in or a code. */
      kind: 'handover'; id: string; ts: number; handoverId: string; reason: string;
      url: string; title: string;
      /** How it ended (`handover.closed`): done, cancelled, timeout or dropped. */
      closed: string | null;
    }
  | {
      kind: 'turn'; id: string; ts: number; costUsd: number | null; usage: any;
      durationMs: number | null; numTurns: number | null; stopReason: string | null;
    }
  | { kind: 'error'; id: string; ts: number; message: string }
  | {
      kind: 'switch'; id: string; ts: number; to: string | null; from?: string | null;
      provider?: string | null; reason?: string | null; window?: string | null; until?: number | null;
    }
  | { kind: 'learned'; id: string; ts: number; actions: string[] };

export interface ChatLog {
  items: Item[];
  /** highest seq folded in, so a reconnect can ask for only what it missed */
  seq: number;
  busy: boolean;
  pending: string[];
  loading: boolean;
  error: string | null;
  /** there is older history above the first item — the chat was opened at its tail */
  truncated: boolean;
  firstSeq?: number;
  loadingOlder?: boolean;
}

const EMPTY: ChatLog = { items: [], seq: 0, busy: false, pending: [], loading: false, error: null, truncated: false };

/** Only mounted readers follow live events. Recently closed readers keep a
 * small tail, never an ever-growing background subscription. */
const CACHE_CHATS = 8;
const CACHE_EVENTS = 500;
interface Reader {
  refs: number;
  events: RacEvent[];
  held: RacEvent[] | null;
  request?: Promise<void>;
  generation: number;
}
const readers = new Map<string, Reader>();

function firstSeq(events: RacEvent[]): number {
  return events.find((e) => e.seq != null)?.seq ?? 0;
}

export function logKey(hostKey: string, chatId: string): string {
  return `${hostKey}/${chatId}`;
}

/** Fold one event in. Returns the same array when nothing changed, so React
 *  can skip the render — a streaming turn fires these several times a second. */
export function apply(items: Item[], ev: RacEvent): Item[] {
  const d: any = ev.data || {};
  const ts = ev.ts || Date.now() / 1000;
  const id = ev.seq != null ? `s${ev.seq}` : `l${ev.event}-${ts}-${items.length}`;

  if (['message.delivery', 'turn.done', 'turn.error'].includes(ev.event) && Array.isArray(d.deliveries)) {
    const states = new Map<number, string>(d.deliveries.map((row: any) => [row.seq, row.state]));
    items = items.map((item) => {
      if (item.kind !== 'user' || !states.has(Number(item.id.slice(1)))) return item;
      const state = states.get(Number(item.id.slice(1)));
      return { ...item, legacy: undefined, queued: state === 'pending' || state === 'held', held: state === 'held' };
    });
  }
  // Old daemons only report arrival. Consume their FIFO at observed turn
  // boundaries, never when the answer to an earlier message arrives.
  if (ev.event === 'pool.exhausted' || ev.event === 'message.user' && d.delivery_state == null && !d.queued) {
    items = items.map((item) => item.kind === 'user' && item.legacy &&
      (ev.event === 'pool.exhausted' || item.legacy !== 'active')
      ? { ...item, queued: false, held: false, legacy: 'done' } : item);
  }
  const active = items.some((item) => item.kind === 'user' && item.legacy === 'active');
  const terminal = ev.event === 'turn.done' || ev.event === 'turn.error' || ev.event === 'pool.exhausted';
  const pendingAt = items.findIndex((item) => item.kind === 'user' && item.legacy === 'pending');
  const starts = ev.event === 'turn.started' ||
    ((ev.event === 'message.assistant' || ev.event === 'text.delta') && !d.origin && pendingAt >= 0 &&
      items.slice(pendingAt + 1).some((item) => item.kind === 'turn' || item.kind === 'error'));
  if (terminal || (starts && !active)) {
    let consumed = false;
    items = items.map((item) => {
      if (item.kind !== 'user' || !item.legacy || item.legacy === 'done') return item;
      if (item.legacy === 'blocked' && d.stop_reason !== 'interrupted') {
        consumed = true;
        return terminal ? { ...item, legacy: 'pending' } : item;
      }
      if (terminal && d.stop_reason === 'interrupted' || terminal && item.legacy === 'active' ||
          !active && !consumed && item.legacy === 'pending') {
        consumed = true;
        return { ...item, queued: false, held: false, legacy: terminal ? 'done' : 'active' };
      }
      return item;
    });
  }
  switch (ev.event) {
    case 'message.transcribed':
      // Only a subsequent delivery event can put this note in the agent's queue.
      return items.map((item) => item.kind === 'user' && item.id === `s${d.seq}`
        ? { ...item, text: d.text, attachments: d.attachments, queued: false } : item);
    case 'message.user': {
      const queued = d.delivery_state == null ? !!d.queued : d.queued !== false && (d.delivery_state === 'pending' || d.delivery_state === 'held');
      const held = d.delivery_state == null ? Boolean(d.held && queued) : queued && d.delivery_state === 'held';
      return [...items, {
        kind: 'user', id, ts, text: d.text ?? '',
        attachments: d.attachments ?? [],
        legacy: d.delivery_state == null ? (!d.queued ? 'active' : d.held ||
          items.some((item) => item.kind === 'user' && item.legacy && item.legacy !== 'done') ? 'pending' : 'blocked') : undefined,
        queued,
        held,
        ...(d.from_chat ? { from: { chat: String(d.from_chat), name: String(d.from_name || 'another agent') } } : {}),
      }];
    }

    case 'text.delta': {
      const seg = Number(d.segment ?? 0);
      if (d.reset) {
        const cleaned = items.filter((it) => !(it.kind === 'assistant' && !it.done && it.segment === seg));
        const base = cleaned.length === items.length ? items : cleaned;
        if (!d.text) return base;
        const resetId = ev.seq != null ? `s${ev.seq}` : `l${ev.event}-${ts}-${base.length}`;
        return [...base, { kind: 'assistant', id: resetId, ts, segment: seg, text: String(d.text), done: false }];
      }
      const i = lastOpenSegment(items, seg);
      if (i < 0) {
        return [...items, { kind: 'assistant', id, ts, segment: seg, text: d.text ?? '', done: false }];
      }
      const next = items.slice();
      const cur = next[i] as Extract<Item, { kind: 'assistant' }>;
      next[i] = { ...cur, text: cur.text + (d.text ?? '') };
      return next;
    }

    /** The authoritative text for a segment: it replaces whatever streaming
     *  built, rather than adding to it, so a dropped delta cannot leave a hole. */
    case 'message.assistant': {
      const seg = Number(d.segment ?? 0);
      const i = lastOpenSegment(items, seg);
      if (i < 0) {
        return [...items, { kind: 'assistant', id, ts, segment: seg, text: d.text ?? '', done: true, attachments: d.attachments ?? [],
                            ...(d.origin ? { origin: d.origin } : {}) }];
      }
      const next = items.slice();
      next[i] = { ...(next[i] as any), text: d.text ?? '', done: true, id, attachments: d.attachments ?? [] };
      return next;
    }

    case 'thinking.delta': {
      let j = items.length - 1;
      while (j >= 0 && items[j].kind === 'user') j--;
      const last = items[j];
      if (last?.kind === 'thinking') {
        const next = items.slice();
        next[j] = { ...last, text: last.text + (d.text ?? '') };
        return next;
      }
      return [...items, { kind: 'thinking', id, ts, text: d.text ?? '' }];
    }

    case 'tool.use':
      // A tool call ends the answer that was being written before it.
      return [...closeSegments(items), {
        kind: 'tool', id: `t${d.id}`, ts, tool: d.tool ?? '?', input: d.input ?? {},
        output: null, isError: false, running: true,
      }];

    case 'tool.result': {
      const i = items.findIndex((it) => it.kind === 'tool' && it.id === `t${d.id}`);
      if (i < 0) return items;
      const next = items.slice();
      next[i] = {
        ...(next[i] as any),
        output: d.output ?? '', isError: !!d.is_error, running: false,
      };
      return next;
    }

    case 'approval.request':
      return [...closeSegments(items), {
        kind: 'approval', id: `a${d.request_id}`, ts, requestId: d.request_id,
        tool: d.tool ?? '?', input: d.input ?? {}, structured: !!d.structured, preview: d.preview ?? '',
        danger: !!d.danger, reason: d.reason ?? null, decision: null,
      }];

    case 'approval.resolved': {
      const i = items.findIndex((it) => it.kind === 'approval' && it.id === `a${d.request_id}`);
      if (i < 0) return items;
      const next = items.slice();
      next[i] = { ...(next[i] as any), decision: d.decision ?? null, why: d.why ?? null };
      return next;
    }

    case 'handover.open':
      return [...closeSegments(items), {
        kind: 'handover', id: `h${d.handover_id}`, ts, handoverId: String(d.handover_id ?? ''),
        reason: d.reason ?? 'captcha', url: d.url ?? '', title: d.title ?? '', closed: null,
      }];

    case 'handover.closed': {
      const i = items.findIndex((it) => it.kind === 'handover' && it.id === `h${d.handover_id}`);
      if (i < 0) return items;
      const next = items.slice();
      next[i] = { ...(next[i] as any), closed: d.state || 'cancelled' };
      return next;
    }

    case 'turn.done':
      return [...closeSegments(items), {
        kind: 'turn', id, ts, costUsd: num(d.cost_usd), usage: d.usage ?? null,
        durationMs: num(d.duration_ms), numTurns: num(d.num_turns),
        stopReason: d.stop_reason ?? null,
      }];

    case 'turn.error':
      return [...closeSegments(items), { kind: 'error', id, ts, message: String(d.message ?? t('timelineUnknownError')) }];

    case 'account.switched':
      return [...closeSegments(items), {
        kind: 'switch', id, ts, to: d.to ? String(d.to) : null,
        from: d.from ? String(d.from) : null, provider: d.provider ? String(d.provider) : null,
        reason: d.reason ? String(d.reason) : null, window: d.window ? String(d.window) : null,
        until: num(d.until),
      }];

    case 'pool.exhausted':
      return [...closeTurn(items), {
        kind: 'switch', id, ts, to: null,
        from: d.account_id ? String(d.account_id) : null, window: d.window ? String(d.window) : null,
        until: num(d.until),
      }];

    case 'hermes.review': {
      const actions = Array.isArray(d.actions)
        ? d.actions.filter((a: any): a is string => typeof a === 'string' && a.trim() !== '')
        : [];
      return actions.length ? [...items, { kind: 'learned', id, ts, actions }] : items;
    }

    default:
      return items;
  }
}

function num(v: any): number | null {
  if (v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** Index of the still-growing bubble for a segment, or -1. Trailing user
 *  messages sent while the turn streams do not end the open reply. */
function lastOpenSegment(items: Item[], segment: number): number {
  for (let i = items.length - 1; i >= 0; i--) {
    const it = items[i];
    if (it.kind === 'user') continue;
    if (it.kind !== 'assistant') return -1;
    if (it.segment === segment && !it.done) return i;
  }
  return -1;
}

function closeSegments(items: Item[]): Item[] {
  let next: Item[] | null = null;
  for (let i = items.length - 1; i >= 0; i--) {
    const it = items[i];
    if (it.kind === 'user') continue;
    if (it.kind !== 'assistant') break;
    if (!it.done) {
      next ??= items.slice();
      next[i] = { ...it, done: true };
    }
  }
  return next ?? items;
}

function closeTurn(items: Item[]): Item[] {
  const base = closeSegments(items);
  if (!base.some((it) => it.kind === 'tool' && it.running)) return base;
  return base.map((it) => (it.kind === 'tool' && it.running ? { ...it, running: false } : it));
}

interface LogState {
  logs: Record<string, ChatLog>;
  retain: (hostKey: string, chatId: string) => () => void;
  open: (hostKey: string, chatId: string) => Promise<void>;
  older: (hostKey: string, chatId: string) => Promise<void>;
  feed: (hostKey: string, ev: RacEvent) => void;
  forget: (hostKey: string, chatId: string) => void;
  hostStatus: (hostKey: string, status: ConnStatus) => void;
}

function reader(k: string): Reader {
  let r = readers.get(k);
  if (!r) {
    r = { refs: 0, events: [], held: null, generation: 0 };
    readers.set(k, r);
  }
  return r;
}

function cache(): void {
  const idle = [...readers].filter(([, r]) => !r.refs && !r.request);
  for (const [k, r] of idle) {
    if (r.events.length <= CACHE_EVENTS) continue;
    const tail = r.events.slice(-CACHE_EVENTS);
    const first = tail.findIndex((ev) => ev.seq != null);
    if (first < 0) {
      // A tail made entirely of transient tokens has no durable boundary from
      // which older pages could be read. Reopen it from the server instead.
      const split = k.lastIndexOf('/');
      useLogs.getState().forget(k.slice(0, split), k.slice(split + 1));
      continue;
    }
    r.events = tail.slice(first);
    useLogs.setState((s) => ({ logs: { ...s.logs, [k]: {
      ...s.logs[k], items: r.events.reduce(apply, [] as Item[]),
      firstSeq: firstSeq(r.events), truncated: true,
    } } }));
  }
  for (const [k] of idle.slice(0, Math.max(0, idle.length - CACHE_CHATS))) {
    const split = k.lastIndexOf('/');
    useLogs.getState().forget(k.slice(0, split), k.slice(split + 1));
  }
}

async function load(hostKey: string, chatId: string, older = false): Promise<void> {
  const k = logKey(hostKey, chatId);
  const r = reader(k);
  if (r.request) return r.request;
  if (older && r.held) {
    await load(hostKey, chatId);
    if (r.held || readers.get(k) !== r) return;
  }
  const c = clientFor(hostKey);
  if (!c) { cache(); return; }
  const have = useLogs.getState().logs[k] ?? EMPTY;
  if (older && (!have.truncated || !have.firstSeq)) return;
  const generation = ++r.generation;
  const current = () => readers.get(k) === r && r.generation === generation;
  const publish = (log: ChatLog) => {
    if (current()) useLogs.setState((s) => ({ logs: { ...s.logs, [k]: log } }));
  };
  publish({ ...have, loading: !older, loadingOlder: older, error: null });
  r.held ??= [];
  // Defer until request ownership is installed, even for an immediate mock response.
  const run = Promise.resolve().then(async () => {
    try {
      let seq = have.seq;
      let events = [...r.events];
      let items = have.items;
      let truncated = have.truncated;
      let last: any;
      if (older) {
        last = await c.call('chat.get', { chat_id: chatId, before_seq: have.firstSeq });
        if (!current()) return;
        const page = (last.events ?? []).filter((e: RacEvent) => e.seq != null && e.seq < have.firstSeq!);
        if (last.truncated && !page.length) throw new Error(t('historyNoProgress'));
        events = [...page, ...events];
        // Re-fold across the page boundary: a tool result in the newer page
        // may belong to a tool use in the page we just fetched.
        items = events.reduce(apply, [] as Item[]);
        truncated = !!last.truncated;
      } else {
        let since = seq;
        do {
          last = await c.call('chat.get', { chat_id: chatId, since_seq: since });
          if (!current()) return;
          for (const ev of (last.events ?? []) as RacEvent[]) {
            if (ev.seq != null && ev.seq <= seq) continue;
            events.push(ev);
            items = apply(items, ev);
            if (ev.seq != null) seq = ev.seq;
          }
          if (last.truncated) truncated = true;
          if (last.more && seq <= since) throw new Error(t('historyNoProgress'));
          since = seq;
        } while (last.more);
      }
      let busy = older ? have.busy : !!last.busy;
      const buffered = r.held ?? [];
      // A completed message in the snapshot already includes the deltas that
      // preceded its broadcast. Replaying those deltas would draw it twice.
      let covered = -1;
      for (let i = 0; i < buffered.length; i++) {
        if (buffered[i].seq != null && buffered[i].seq! <= seq) covered = i;
      }
      for (const ev of buffered.slice(covered + 1)) {
        if (ev.seq != null && ev.seq <= seq) continue;
        if (ev.event === 'turn.started') busy = true;
        else if (ev.event === 'turn.done' || ev.event === 'turn.error' || ev.event === 'pool.exhausted') busy = false;
        events.push(ev);
        items = apply(items, ev);
        if (ev.seq != null) seq = ev.seq;
      }
      r.events = events;
      r.held = null;
      publish({ items, seq, firstSeq: firstSeq(events), truncated, busy,
        pending: older ? have.pending : last.pending_approvals ?? [],
        loading: false, loadingOlder: false, error: null });
    } catch (e: any) {
      if (!current()) return;
      if (e?.code === 'no_chat') { useLogs.getState().forget(hostKey, chatId); return; }
      // Only a failed forward catch-up leaves a gap after the durable cursor.
      // Backward pagination must release live events even when the page fails.
      const buffered = older ? r.held ?? [] : [];
      r.held = older ? null : [];
      publish({ ...have, loading: false, loadingOlder: false, error: e?.message ?? t('couldNotLoadHistory') });
      for (const ev of buffered) useLogs.getState().feed(hostKey, ev);
    } finally {
      if (current()) { r.request = undefined; cache(); }
    }
  });
  r.request = run;
  return run;
}

export const useLogs = create<LogState>((set, get) => ({
  logs: {},
  retain: (hostKey, chatId) => {
    const k = logKey(hostKey, chatId);
    const r = reader(k);
    r.refs++;
    readers.delete(k);
    readers.set(k, r);
    void get().open(hostKey, chatId);
    let released = false;
    return () => {
      if (released || readers.get(k) !== r) return;
      released = true;
      r.refs--;
      if (!r.refs) {
        // A closed window must not be resurrected by a late network response.
        r.generation++;
        r.request = undefined;
        r.held = null;
        set((s) => s.logs[k] ? { logs: { ...s.logs, [k]: { ...s.logs[k], loading: false, loadingOlder: false } } } : s);
        cache();
      }
    };
  },
  open: (hostKey, chatId) => load(hostKey, chatId),
  older: (hostKey, chatId) => load(hostKey, chatId, true),
  feed: (hostKey, ev) => {
    if (ev.event === 'chat.deleted') { get().forget(hostKey, ev.data.id); return; }
    if (!ev.chat_id) return;
    const k = logKey(hostKey, ev.chat_id);
    const r = readers.get(k);
    if (!r || (!r.refs && !r.request)) return;
    if (r.held) { r.held.push(ev); return; }
    const cur = get().logs[k];
    if (!cur || (ev.seq != null && ev.seq <= cur.seq)) return;
    const items = apply(cur.items, ev);
    const seq = ev.seq ?? cur.seq;
    const busy = ev.event === 'turn.started' ? true
      : ev.event === 'turn.done' || ev.event === 'turn.error' || ev.event === 'pool.exhausted' ? false : cur.busy;
    if (items === cur.items && seq === cur.seq && busy === cur.busy) return;
    r.events.push(ev);
    set((s) => ({ logs: { ...s.logs, [k]: { ...cur, items, seq, busy, firstSeq: cur.firstSeq || ev.seq || 0 } } }));
  },
  forget: (hostKey, chatId) => {
    const k = logKey(hostKey, chatId);
    readers.delete(k);
    set((s) => {
      if (!s.logs[k]) return s;
      const logs = { ...s.logs };
      delete logs[k];
      return { logs };
    });
  },
  hostStatus: (hostKey, status) => {
    for (const [k, r] of readers) {
      if (!k.startsWith(`${hostKey}/`) || !r.refs) continue;
      if (status !== 'online') {
        r.generation++;
        r.request = undefined;
        r.held = [];
      } else void get().open(hostKey, k.slice(hostKey.length + 1));
    }
  },
}));

export function emptyLog(): ChatLog { return EMPTY; }
onAnyEvent((hostKey, ev) => useLogs.getState().feed(hostKey, ev));
onAnyStatus((hostKey, status) => useLogs.getState().hostStatus(hostKey, status));
useFleet.subscribe((state, previous) => {
  for (const host of Object.keys(previous.hosts)) {
    const old = previous.hosts[host].cfg;
    const now = state.hosts[host]?.cfg;
    if (now && now.token === old.token && now.via === old.via) continue;
    for (const k of [...readers.keys()]) {
      if (k.startsWith(`${host}/`)) useLogs.getState().forget(host, k.slice(host.length + 1));
    }
  }
});
