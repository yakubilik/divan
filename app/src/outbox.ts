/** Messages on their way to the computer (#292).
 *
 *  A message that has left the composer is the phone's to deliver, however the
 *  connection behaves. Each one is given an id of its own here, written to the
 *  phone's disk before anything is sent, and sent — and sent again on every
 *  reconnect — until the computer answers that it has it. The computer knows
 *  the id: a copy of a message it already accepted (the socket died after the
 *  message reached it and before the answer reached us) is answered again and
 *  not run twice (`server.py h_chat_send`).
 *
 *  So a lost connection is not a failed message, it is a late one: the bubble
 *  says "Sending…" for as long as the phone is reconnecting. Only a real
 *  refusal from the computer (the chat was deleted), or two minutes with no
 *  connection at all, turns it into "Not sent · Tap to retry" — and even then
 *  the message is still on the phone, waiting for that tap.
 *
 *  The rules are here, apart from the store, so that they can be driven
 *  without a phone (`scripts/test-outbox.cjs`): the store hands this its
 *  request, its storage and the socket's comings and goings.
 */

/** `sending`: on the phone, or on its way. `sent`: the computer said it has it,
 *  and the timeline's own copy has not arrived yet. `failed`: given up on until
 *  somebody taps it. */
export type OutState = 'sending' | 'sent' | 'failed';

export interface OutAttachment { path: string; name: string; [k: string]: unknown }

export interface OutMsg {
  /** The phone's name for the message; the computer remembers it. */
  client_id: string;
  /** The computer it is for: a message to the Mac is not sent to the mini. */
  host: string;
  chat_id: string;
  text: string;
  attachments: OutAttachment[];
  /** When it was written, or last retried by hand (ms). */
  at: number;
  state: OutState;
  /** Why it failed, in words a person can read. */
  error?: string | null;
  error_code?: string | null;
}

/** How long a message waits on a connection that is not there before it is
 *  shown as not sent. Counted from whichever came later — the message, or the
 *  moment the connection went — so an app that comes back from an hour in the
 *  background is given its reconnect first. Time the app spent suspended is not
 *  counted: a look at the outbox that comes far later than its clock says
 *  starts the count again (`ASLEEP_MS`). */
export const GIVE_UP_MS = 120_000;
/** How often a waiting message is looked at while it waits. */
export const TICK_MS = 5_000;
/** A gap this long between two looks means the app was not running in
 *  between: the phone was locked, or the app was in the background. */
export const ASLEEP_MS = 4 * TICK_MS;

export interface OutboxStorage {
  read(onRecovery?: () => void): Promise<string | null>;
  write(text: string): Promise<void>;
  purgeRecovery?(): Promise<void>;
  dismissRecovery?(): Promise<void>;
}

/** The request, as `client.call` makes it. */
export type Call = (type: string, data: Record<string, any>) => Promise<any>;

/** A name nobody else will give a message: time, then randomness. */
export function newClientId(): string {
  const rand = Math.random().toString(36).slice(2, 10) + Math.random().toString(36).slice(2, 10);
  return `m-${Date.now().toString(36)}-${rand}`;
}

/** Whether a failed send is the connection's fault, and so only late. `offline`
 *  is every way a socket can not answer (ws.ts `connError`): not connected,
 *  dropped, timed out. `restarting` is a computer that said "in a moment". */
export function retryable(e: any): boolean {
  return e?.code === 'offline' || e?.code === 'restarting';
}

/** Whether the timeline already has this message: what hides the waiting
 *  bubble the moment the real one is there, acknowledged or not. */
export function delivered(events: { event: string; data?: any }[] | undefined): Set<string> {
  const ids = new Set<string>();
  for (const e of events ?? []) if (e.event === 'message.user' && e.data?.client_id) ids.add(e.data.client_id);
  return ids;
}

export interface OutboxDeps {
  call: Call;
  storage: OutboxStorage;
  /** The computer the phone is connected to, or trying to be. */
  host: () => string | null;
  /** Whether the socket is up right now (not what the banner shows). */
  online: () => boolean;
  onChange: (items: OutMsg[]) => void;
  onRecovery?: () => void;
  onError?: (error: unknown) => void;
  now?: () => number;
  /** The words for a failure; the store passes its translator. */
  words?: { offline: string };
}

export class Outbox {
  items: OutMsg[] = [];
  private stopped = false;
  private sending = false;
  private again = false;
  private offlineSince: number | null = null;
  /** When the outbox was last looked at on its clock. */
  private lastTick: number | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private changes: Promise<void> = Promise.resolve();
  private removedHosts = new Set<string>();
  private loaded: Promise<void> | null = null;
  /** Every `chat.send` made, for a test to count. */
  attempts = 0;

  constructor(private deps: OutboxDeps) {}

  private now() { return (this.deps.now ?? Date.now)(); }

  /** What the last run of the app left waiting. Read once; a message added
   *  before it is read is kept, after the ones that were already waiting. */
  load(): Promise<void> {
    if (!this.loaded) {
      this.loaded = (async () => {
        let saved: OutMsg[] = [];
        try {
          const raw = await this.deps.storage.read(this.deps.onRecovery);
          const parsed = raw ? JSON.parse(raw) : [];
          if (Array.isArray(parsed)) saved = parsed.filter((m) => m && m.client_id && m.chat_id && m.host);
        } catch (e) { this.loaded = null; this.deps.onError?.(e); throw e; }
        const mine = new Set(this.items.map((m) => m.client_id));
        // A message the app was killed in the middle of sending is still only
        // sending: the computer may or may not have it, and the id settles it.
        const back = saved.filter((m) => !mine.has(m.client_id))
          .map((m) => ({ ...m, state: m.state === 'failed' ? 'failed' as const : 'sending' as const }));
        this.items = [...back, ...this.items];
        this.publish();
        this.schedule();
      })();
    }
    return this.loaded;
  }

  /** A new message: on disk first, then on its way. */
  async add(host: string, chat_id: string, text: string, attachments: OutAttachment[] = []): Promise<OutMsg> {
    const m: OutMsg = { client_id: newClientId(), host, chat_id, text, attachments, at: this.now(), state: 'sending', error: null };
    await this.load();
    await this.commit((items) => {
      if (this.removedHosts.has(host)) throw new Error('computer was removed');
      return [...items, m];
    });
    this.startFlush();
    return m;
  }

  /** A definitive preparation failure closes its delivery id. Only this
   * manual gesture starts a new delivery; uncertain failures keep their id. */
  async retry(client_id: string): Promise<void> {
    await this.load();
    await this.commit((items) => items.map((m) => (m.client_id === client_id && m.state === 'failed'
      ? { ...m, client_id: m.error_code === 'delivery_failed' ? newClientId() : m.client_id,
        state: 'sending' as const, at: this.now(), error: null, error_code: null } : m)));
    this.startFlush();
  }

  /** Give up on a failed message for good. */
  async discard(client_id: string): Promise<OutMsg | null> {
    await this.load();
    let removed: OutMsg | null = null;
    await this.commit((items) => {
      removed = items.find((x) => x.client_id === client_id) ?? null;
      return items.filter((x) => x.client_id !== client_id);
    });
    await this.deps.storage.purgeRecovery?.();
    return removed;
  }

  /** The timeline has its own copy of these: the waiting bubble can go. One
   *  still unacknowledged stays in the outbox — only the computer's answer
   *  takes it out — but is no longer drawn (see `delivered`). */
  seen(ids: Iterable<string>) {
    const got = new Set(ids);
    // The daemon writes the message into the timeline before it answers, so
    // the copy usually arrives first: kept, for the answer to find.
    for (const id of got) {
      if (!this.items.some((m) => m.client_id === id)) continue;
      this.shown.add(id);
      if (this.shown.size > 200) this.shown.delete(this.shown.values().next().value!);
    }
    const before = this.items.length;
    this.items = this.items.filter((m) => !(m.state === 'sent' && got.has(m.client_id)));
    if (this.items.length !== before) this.publish();
  }
  /** Ids the timeline has shown, of messages not yet acknowledged. */
  private shown = new Set<string>();

  /** The socket came up or went. Up: everything waiting goes now. */
  link(up: boolean) {
    this.schedule();
    if (!up) { this.offlineSince ??= this.now(); return; }
    this.offlineSince = null;
    this.startFlush();
  }

  /** Waiting messages, looked at: the ones that have waited too long on no
   *  connection are given up on, and the rest are sent if the socket is up
   *  (a send that timed out on a socket that never dropped is retried here). */
  tick() {
    const now = this.now();
    const host = this.deps.host();
    const asleep = this.lastTick != null && now - this.lastTick > ASLEEP_MS;
    this.lastTick = now;
    // Back from a suspension: the outage is counted from now, so the reconnect
    // that is on its way is given its chance before anything is given up on.
    if (asleep && this.offlineSince != null) this.offlineSince = now;
    if (!this.deps.online()) {
      const since = this.offlineSince ?? now;
      void this.commit((items) => {
        const next = items.map((m) => {
          if (m.state !== 'sending' || m.host !== host || this.inFlight === m.client_id) return m;
          if (now - Math.max(m.at, since) < GIVE_UP_MS) return m;
          return { ...m, state: 'failed' as const, error: this.deps.words?.offline ?? 'not connected to the computer' };
        });
        return next.some((m, i) => m !== items[i]) ? next : items;
      }).catch((e) => console.warn('outbox: could not save', e));
      return;
    }
    this.startFlush();
  }

  private inFlight: string | null = null;

  /** Send what is waiting for the connected computer, oldest first, one at a
   *  time: a message is never overtaken by the one typed after it. A send that
   *  fails for want of a connection stops the run; the next reconnect, or the
   *  next tick, starts it again. */
  async flush(): Promise<void> {
    if (this.sending) { this.again = true; return; }
    this.sending = true;
    try {
      await this.load();
      await this.changes;
      do {
        this.again = false;
        for (;;) {
          if (this.stopped) break;
          const host = this.deps.host();
          const m = this.items.find((x) => x.state === 'sending' && x.host === host && !this.removedHosts.has(x.host));
          if (!m) break;
          this.inFlight = m.client_id;
          let ack: any;
          try {
            this.attempts++;
            ack = await this.deps.call('chat.send', {
              chat_id: m.chat_id, text: m.text, attachments: m.attachments, client_id: m.client_id });
          } catch (e: any) {
            if (retryable(e)) break;
            await this.commit((items) => items.map((x) => (x.client_id === m.client_id
              ? { ...x, state: 'failed' as const, error: e?.message ?? null, error_code: e?.code ?? null } : x)));
            continue;
          } finally {
            this.inFlight = null;
          }
          // The computer has it. One that did not name the message back is an
          // older daemon, whose timeline will not carry the id either: nothing
          // would ever hide the bubble, so it goes now — as it does when the
          // timeline's copy has already arrived.
          await this.commit((items) => ack?.client_id === m.client_id && !this.shown.delete(m.client_id)
            ? items.map((x) => (x.client_id === m.client_id ? { ...x, state: 'sent' as const } : x))
            : items.filter((x) => x.client_id !== m.client_id));
        }
      } while (this.again);
    } finally {
      this.sending = false;
      this.schedule();
    }
  }

  /** The timer runs only while something is waiting. */
  private schedule() {
    const waiting = !this.stopped && this.items.some((m) => m.state === 'sending' && m.host === this.deps.host() && !this.removedHosts.has(m.host));
    if (waiting && !this.timer) {
      this.lastTick = this.now();
      this.timer = setInterval(() => this.tick(), TICK_MS);
    } else if (!waiting && this.timer) { clearInterval(this.timer); this.timer = null; }
  }

  /** Serialize changes and publish only after the durable commit succeeds. */
  private commit(change: (items: OutMsg[]) => OutMsg[]): Promise<void> {
    const work = this.changes.then(async () => {
      const next = change(this.items);
      if (next === this.items) return;
      await this.deps.storage.write(JSON.stringify(next.filter((m) => m.state !== 'sent')));
      // A timeline event may have arrived while storage was writing.
      this.items = next.filter((m) => !(m.state === 'sent' && this.shown.has(m.client_id)));
      this.publish();
    });
    this.changes = work.catch((e) => { this.deps.onError?.(e); });
    return work;
  }

  private publish() {
    this.deps.onChange(this.items);
    this.schedule();
  }

  private startFlush() {
    if (this.stopped) return;
    void this.flush().catch((e) => console.warn('outbox: could not save', e));
  }

  /** The removal confirmation includes every pending message for this host.
   *  Block new sends immediately, including while its disk write is pending. */
  blockHost(host: string) { this.removedHosts.add(host); this.schedule(); }

  async forgetHost(host: string) {
    this.blockHost(host);
    try {
      await this.load();
      await this.commit((items) => items.filter((m) => m.host !== host));
      await this.deps.storage.purgeRecovery?.();
    } catch (e) {
      this.removedHosts.delete(host);
      this.schedule();
      throw e;
    }
  }

  allowHost(host: string) { this.removedHosts.delete(host); this.schedule(); }

  /** The same computer, paired again under a new id: what was waiting for it,
   *  sent or given up on, is now for the new pairing, and goes when it is up. */
  async rehost(from: string, to: string): Promise<void> {
    if (from === to) return;
    await this.load();
    await this.commit((items) => (items.some((m) => m.host === from)
      ? items.map((m) => (m.host === from ? { ...m, host: to } : m)) : items));
    this.schedule();
    this.startFlush();
  }

  stop() { this.stopped = true; if (this.timer) clearInterval(this.timer); this.timer = null; }
}
