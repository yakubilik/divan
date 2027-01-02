/** A voice call from the panel: the phone's call (`app/modules/talk`), held by
 *  a browser.
 *
 *  The wire is docs/PROTOCOL.md, "The call", and its rules for a client bind
 *  here as they bind the phone: an answer is played by utterance once 40 ms
 *  of it are here or it has ended; `hold` stops it and keeps what is
 *  buffered, `resume` plays on from there, `flush` drops everything up to and
 *  including the utterance it names; `first` and `played` say, on the
 *  microphone's own clock, when the first sample of an answer and the last
 *  one reached the speaker, which is what a spoken yes is judged against; and
 *  a socket that closes without `bye` is dialled again with `resume` while
 *  the microphone stays open. The design and the safety rules are
 *  docs/TALK.md ("The shape", "Echo and interruption", "Nothing by accident").
 *
 *  What is the browser's own: the microphone is `getUserMedia` with the
 *  browser's echo canceller, noise suppression and gain control on, and the
 *  answer is played through Web Audio. Both run in one `AudioContext`, so the
 *  capture clock and the speaker's are one clock and `played.t_ms` is a sum,
 *  not a guess. The audio is `pcm16` both ways: a page has no Opus encoder
 *  every browser shares, and the daemon always speaks it.
 *
 *  `Speaker` and `CallLine` take their clock, their output and their socket
 *  from outside, so `scripts/test-call.mjs` drives them as they are.
 */
import { create } from 'zustand';
import { dictateLang, resampler } from './dictate';
import { FRAME, packFrame, playCue, talkLang } from './talk';

/** What the computer's voice speaks: 24 kHz mono, 20 ms a frame. */
export const DOWN_RATE = 24000;
const UP_RATE = 16000;
/** An utterance starts once this much of it is here (40 ms), or all of it. */
export const PREBUFFER = (DOWN_RATE * 40) / 1000;
/** Played out in pieces of at most this many samples (20 ms). */
const PIECE = (DOWN_RATE * 20) / 1000;
/** How far ahead of the speaker the pieces are scheduled. A main thread that
 *  stalls for less than this is not heard; a `hold` is heard at once anyway,
 *  because what was scheduled is taken back. */
const AHEAD_S = 0.2;
/** Where a piece goes when nothing is playing: just after now. */
const LEAD_S = 0.01;
/** The browser's own estimates of the two latencies, where it gives none. Too
 *  much rather than too little: `played.t_ms` a little late only means a yes
 *  said the instant the read-back ends is asked for again. */
const IN_LATENCY_S = 0.02;
const OUT_LATENCY_S = 0.02;

/* ── the answer, played by utterance ──────────────────────────────────────── */

/** Where the answer is played: a clock in seconds, and a way to play samples
 *  from a moment on it. An `AudioContext` in the page (`openCallAudio`). */
export interface Output {
  now(): number;
  play(samples: Float32Array, at: number): { stop(): void };
}

interface Utt {
  id: number;
  buf: Float32Array;
  length: number;
  /** How far it has been scheduled. Taken back by a hold. */
  read: number;
  ended: boolean;
  started: boolean;
  firstAt: number | null;
  firstTold: boolean;
  /** When its last scheduled sample ends, on the output's clock. */
  lastEnd: number;
}

interface Piece { u: Utt; from: number; n: number; at: number; end: number; handle: { stop(): void } }

/** The answer's audio, by utterance, out to the speaker.
 *
 *  What the phone's `Playout` does on the audio thread is done here a little
 *  ahead of the speaker: each piece is scheduled on the output's clock, so
 *  when it starts and when it ends is known to the sample, and a `hold` or a
 *  `flush` stops what was scheduled and not yet heard. `tell` is called once
 *  the first sample of an utterance is at the speaker (`first`) and once its
 *  last one was (`played`), with that moment on the output's clock. An
 *  utterance that was flushed, or that the computer says it cut, is never
 *  `played`. */
export class Speaker {
  private queue: Utt[] = [];
  private live: Piece[] = [];
  private held = false;
  /** Flushed or cut: not played, and never said to be. */
  private gone = new Set<number>();
  /** Broken off by a lost socket: finishes what arrived, never said to be played whole. */
  private truncated = new Set<number>();
  /** Where the next piece starts, while something is scheduled; 0 when not. */
  private next = 0;
  /** Milliseconds an utterance ran dry mid-sentence, for the call's numbers. */
  dryMs = 0;

  constructor(private out: Output, private tell: (what: 'first' | 'played', utt: number, at: number) => void) {}

  /** Something of an answer has begun and has not been played to its end. */
  get speaking(): boolean {
    return this.queue.some((u) => u.started);
  }

  append(utt: number, samples: Float32Array): void {
    if (this.gone.has(utt) || !samples.length) return;
    let u = this.queue.find((x) => x.id === utt);
    if (!u) {
      u = { id: utt, buf: new Float32Array(Math.max(PREBUFFER * 4, samples.length)), length: 0, read: 0,
        ended: false, started: false, firstAt: null, firstTold: this.truncated.has(utt), lastEnd: 0 };
      this.queue.push(u);
    } else if (u.ended && this.truncated.has(utt)) {
      u.ended = false;
    }
    if (u.ended) return;
    if (u.length + samples.length > u.buf.length) {
      const grown = new Float32Array(Math.max(u.buf.length * 2, u.length + samples.length));
      grown.set(u.buf.subarray(0, u.length));
      u.buf = grown;
    }
    u.buf.set(samples, u.length);
    u.length += samples.length;
    this.pump();
  }

  /** `utt_end`: nothing more of it is coming. */
  end(utt: number, cut = false): void {
    if (cut) this.gone.add(utt);
    const u = this.queue.find((x) => x.id === utt);
    if (u) { u.ended = true; this.pump(); return; }
    // Nothing of it ever arrived, and it was not thrown away: it is over.
    if (!this.gone.has(utt) && !this.truncated.has(utt)) this.tell('played', utt, this.out.now());
  }

  /** `hold` and `resume`: the caller may be speaking over it. */
  hold(on: boolean): void {
    if (on === this.held) return;
    if (on) this.rewind();
    this.held = on;
    this.pump();
  }

  /** `flush`: every buffered frame up to and including `utt` goes, and
   *  everything of an utterance not here at all (it is older than all of
   *  them, or not yet come). */
  flush(utt: number): void {
    this.rewind();
    const i = this.queue.findIndex((u) => u.id === utt);
    const dropped = this.queue.splice(0, i >= 0 ? i + 1 : this.queue.length);
    this.gone.add(utt);
    for (const u of dropped) this.gone.add(u.id);
    if (this.gone.size > 256) this.gone = new Set([...this.gone].slice(-128));
    this.held = false;
    this.pump();
  }

  /** The socket broke or resumed: a held answer whose `resume` or `flush` was
   *  lost is dropped rather than played late, and an open one whose `utt_end`
   *  was lost finishes what arrived without being reported as `played`. */
  sever(): void {
    if (this.held) {
      for (const u of this.queue) this.truncated.add(u.id);
      this.queue = [];
      this.held = false;
    } else {
      for (const u of this.queue) {
        if (!u.ended) {
          u.ended = true;
          this.truncated.add(u.id);
        }
      }
    }
    if (this.truncated.size > 256) this.truncated = new Set([...this.truncated].slice(-128));
    this.pump();
  }

  /** Everything stopped and dropped: the call is over. */
  reset(): void {
    for (const p of this.live) p.handle.stop();
    this.live = [];
    this.queue = [];
    this.held = false;
    this.next = 0;
  }

  /** Scheduled and not yet heard is taken back: stopped, and its utterance
   *  read again from the sample the speaker had got to. */
  private rewind(): void {
    const now = this.out.now();
    for (const p of this.live) {
      if (p.end <= now) continue;
      p.handle.stop();
      const heard = Math.max(0, Math.min(p.n, Math.floor((now - p.at) * DOWN_RATE)));
      p.u.read = Math.min(p.u.read, p.from + heard);
      if (p.u.read === 0) { p.u.started = false; p.u.firstAt = null; }
      else p.u.lastEnd = Math.min(p.u.lastEnd, now);
    }
    this.live = this.live.filter((p) => p.end <= now);
    this.next = 0;
  }

  /** What has been heard is told, and what is ready is scheduled. Called on
   *  every frame and message, and every 20 ms. */
  pump(): void {
    const now = this.out.now();
    this.live = this.live.filter((p) => p.end > now);
    for (const u of this.queue) {
      if (u.started && !u.firstTold && u.firstAt !== null && u.firstAt <= now) {
        u.firstTold = true;
        this.tell('first', u.id, u.firstAt);
      }
    }
    while (this.queue.length) {
      const u = this.queue[0];
      if (!u.ended || u.read < u.length || u.lastEnd > now) break;
      this.queue.shift();
      if (!this.gone.has(u.id) && !this.truncated.has(u.id)) this.tell('played', u.id, u.lastEnd);
    }
    if (this.held) return;
    if (this.next <= now) this.next = 0;
    for (;;) {
      // The first utterance not yet scheduled to its end: none after it can
      // go before it has.
      const u = this.queue.find((x) => x.read < x.length || !x.ended);
      if (!u) break;
      const left = u.length - u.read;
      const dry = this.next === 0;
      // Begun once 40 ms of it are here; one that ran dry mid-sentence waits
      // for as much again rather than play a frame at a time.
      if ((!u.started || dry) && left < PREBUFFER && !u.ended) break;
      if (left === 0) break;
      const at = dry ? now + LEAD_S : this.next;
      if (at > now + AHEAD_S) break;
      if (dry && u.started && u.read > 0) this.dryMs += Math.max(0, (at - u.lastEnd) * 1000);
      const n = Math.min(left, PIECE);
      const handle = this.out.play(u.buf.slice(u.read, u.read + n), at);
      const p: Piece = { u, from: u.read, n, at, end: at + n / DOWN_RATE, handle };
      this.live.push(p);
      if (!u.started) { u.started = true; u.firstAt = at; }
      u.read += n;
      u.lastEnd = p.end;
      this.next = p.end;
    }
  }
}

/* ── the microphone and the speaker ───────────────────────────────────────── */

/** The call's audio: the output above, and the microphone's clock. */
export interface CallAudio extends Output {
  /** A moment on the output's clock as the capture clock counts it, ms: where
   *  sample 0 of the microphone was 0, when a sound played then reaches the
   *  ear. Null before the microphone has handed anything over. */
  heard(at: number): number | null;
  close(): void;
}

/** Hands over every block the microphone hears, with where it is on the
 *  context's clock: `currentFrame` is the frame the block begins at. */
const TAP = `
class CallTap extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) this.port.postMessage({ block: new Float32Array(ch), frame: currentFrame });
    return true;
  }
}
registerProcessor('rac-call-tap', CallTap);
`;

/** The microphone open and the speaker ready, in one `AudioContext`: blocks
 *  of 16 kHz samples to `onBlock`, from the first sample the microphone gave. */
export async function openCallAudio(onBlock: (block: Float32Array) => void): Promise<CallAudio> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  let ctx: AudioContext;
  let node: AudioWorkletNode;
  const url = URL.createObjectURL(new Blob([TAP], { type: 'text/javascript' }));
  try {
    // The context runs at the device's own rate: the microphone is brought
    // down to 16 kHz here (`resampler`), and the answer's 24 kHz buffers are
    // brought up by the browser.
    ctx = new AudioContext({ latencyHint: 'interactive' });
    const source = ctx.createMediaStreamSource(stream);
    try {
      await ctx.audioWorklet.addModule(url);
    } catch (e) {
      void ctx.close();
      throw e;
    }
    node = new AudioWorkletNode(ctx, 'rac-call-tap');
    source.connect(node);
  } catch (e) {
    stream.getTracks().forEach((t) => t.stop());
    throw e;
  } finally {
    URL.revokeObjectURL(url);
  }
  void ctx.resume();
  const track = stream.getAudioTracks?.()[0];
  const said = Number((track?.getSettings?.() as { latency?: number } | undefined)?.latency);
  const inLatency = said > 0 ? said : IN_LATENCY_S;
  const down = resampler(ctx.sampleRate, UP_RATE);
  /** The context's time of the microphone's sample 0, as it was heard. */
  let zero: number | null = null;
  node.port.onmessage = (e: MessageEvent) => {
    const { block, frame } = e.data as { block: Float32Array; frame?: number };
    if (zero === null) {
      zero = (typeof frame === 'number' ? frame / ctx.sampleRate : ctx.currentTime - block.length / ctx.sampleRate)
        - inLatency;
    }
    onBlock(down(block));
  };
  const outLatency = () => (ctx as { outputLatency?: number }).outputLatency || ctx.baseLatency || OUT_LATENCY_S;
  return {
    now: () => ctx.currentTime,
    play: (samples, at) => {
      const buf = ctx.createBuffer(1, samples.length, DOWN_RATE);
      buf.getChannelData(0).set(samples);
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(ctx.destination);
      src.start(at);
      return { stop: () => { try { src.stop(); } catch { /* already over */ } } };
    },
    heard: (at) => (zero === null ? null : Math.round((at + outLatency() - zero) * 1000)),
    close: () => {
      node.port.onmessage = null;
      node.disconnect();
      stream.getTracks().forEach((t) => t.stop());
      void ctx.close();
    },
  };
}

/* ── the line ─────────────────────────────────────────────────────────────── */

export type CallPhase = 'connecting' | 'preparing' | 'listening' | 'hearing' | 'thinking' | 'speaking'
  | 'reconnecting' | 'ended';

export interface Caption { who: 'you' | 'divan'; text: string; final?: boolean; dropped?: string | null }

export interface Proposal { verb: string; title: string; text: string; chatId: string | null; id: string }

export interface CallNumbers {
  turns: number; msMedian: number | null; msP90: number | null; msLast: number | null;
  underrunsMs: number; reconnects: number; rttMs: number | null; codec: string; seconds: number;
}

export interface CallEvents {
  phase(p: CallPhase): void;
  caption(c: Caption): void;
  pending(p: Proposal | null): void;
  open(chatId: string, requestId: string | null): void;
  numbers(n: CallNumbers): void;
  /** Once. `reason` is the computer's (`hangup`, `bye`, `lost`, `engine`,
   *  ...) or this end's (`refused`, `error`, `hangup`). */
  ended(reason: string, message: string | null): void;
}

export interface LineOptions {
  /** The address of `/talk`, asked again for every dial. */
  url: () => string;
  kind: 'general' | 'chat';
  chatId: string | null;
  lang: string;
  events: CallEvents;
}

/** How long a lost line is dialled again, from the moment it was lost; and,
 *  for a call that never opened, from the first dial. The daemon keeps a call
 *  25 s without its socket. */
const REDIAL_FOR_MS = 22000;
const NEVER_OPENED_MS = 12000;

/** One call's socket, and everything said on it. */
export class CallLine {
  private ws: WebSocket | null = null;
  private audio: CallAudio | null = null;
  private speaker: Speaker | null = null;
  private callId: string | null = null;
  private ready = false;
  private over = false;
  private muted = false;
  private phase: CallPhase = 'connecting';
  private serverPhase: CallPhase = 'listening';
  private seq = 0;
  /** Samples at 16 kHz heard since the microphone opened: the capture clock. */
  private captured = 0;
  private partial = new Int16Array(FRAME);
  private filled = 0;
  private eos = new Map<number, number>();
  private latencies: number[] = [];
  private began = Date.now();
  private lostAt: number | null = null;
  private retryAt = 0;
  private reconnects = 0;
  private ticks = 0;
  private pingN = 0;
  private pingAt = new Map<number, number>();
  private rttMs: number | null = null;
  private timer: ReturnType<typeof setInterval> | undefined;

  constructor(private opts: LineOptions) {}

  /** Hung up, ended by the computer, lost or closed: nothing opens it again. */
  get done(): boolean { return this.over; }

  /** The audio, open: answers are played from here on. A line already over
   *  lets it go at once, so a microphone given after a hang-up is not kept. */
  attach(audio: CallAudio): void {
    if (this.over) { audio.close(); return; }
    this.audio = audio;
    this.speaker = new Speaker(audio, (what, utt, at) => this.told(what, utt, at));
  }

  start(): void {
    if (this.over) return;
    this.dial();
    this.timer = setInterval(() => this.tick(), 20);
  }

  /** Samples at 16 kHz, as the microphone hands them over, from its first. */
  feed(block: Float32Array): void {
    if (this.over) return;
    for (let i = 0; i < block.length; i++) {
      const v = Math.max(-1, Math.min(1, block[i]));
      this.partial[this.filled++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      if (this.filled < FRAME) continue;
      this.filled = 0;
      const tMs = Math.round((this.captured * 1000) / UP_RATE);
      this.captured += FRAME;
      // Sent continuously while the line is up and not muted. What is heard
      // before `ready`, while muted or while redialling is not sent, and the
      // clock goes on: `t_ms` is when each frame was heard.
      if (!this.ready || this.muted || this.ws?.readyState !== 1) continue;
      this.seq += 1;
      this.ws.send(packFrame(this.seq, this.partial, tMs));
    }
  }

  mute(on: boolean): void { this.muted = on; }

  /** A press on what is pending: it names that proposal. */
  confirm(yes: boolean, id: string): void { this.say({ t: 'confirm', yes, id }); }

  /** Hang up: the numbers, `bye`, and the line is over. */
  hangUp(): void {
    if (this.over) return;
    this.say({ t: 'stats', ...this.numbers(), client: 'web' });
    this.say({ t: 'bye' });
    this.finish('hangup', null);
  }

  /** Over without a word to the computer (the page is going away). */
  close(): void { this.finish('closed', null); }

  private dial(): void {
    if (this.over) return;
    let url: string;
    try { url = this.opts.url(); } catch (e: any) { this.finish('error', e?.message ?? null); return; }
    this.ready = false;
    const ws = new WebSocket(url);
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    ws.onopen = () => {
      if (ws !== this.ws) return;
      this.say({
        t: 'hello', v: 1, kind: this.opts.kind,
        ...(this.opts.kind === 'chat' && this.opts.chatId ? { chat_id: this.opts.chatId } : {}),
        lang: this.opts.lang, codecs: ['pcm16'],
        ...(this.callId ? { resume: this.callId } : {}),
      });
    };
    ws.onmessage = (e: MessageEvent) => {
      if (ws !== this.ws || this.over) return;
      if (typeof e.data === 'string') this.heard(e.data);
      else if (e.data instanceof ArrayBuffer) this.voice(e.data);
    };
    ws.onclose = (e: CloseEvent) => {
      if (ws !== this.ws || this.over) return;
      // No longer paired: dialling again would only be refused again.
      if (e.code === 4401) { this.finish('refused', null); return; }
      this.lost();
    };
  }

  /** The socket went and nobody said goodbye: the same call is dialled again,
   *  with the microphone open meanwhile. */
  private lost(): void {
    if (this.over || this.retryAt) return;
    this.ready = false;
    const now = Date.now();
    if (this.lostAt === null) { this.lostAt = now; this.reconnects += 1; }
    if (now - this.lostAt > REDIAL_FOR_MS || (!this.callId && now - this.began > NEVER_OPENED_MS)) {
      this.finish('lost', null);
      return;
    }
    const ws = this.ws;
    this.ws = null;
    try { ws?.close(); } catch { /* already closed */ }
    this.speaker?.sever();
    this.setPhase('reconnecting');
    this.retryAt = now + Math.min(1500, 250 * (1 + this.reconnects));
  }

  private heard(raw: string): void {
    let m: any;
    try { m = JSON.parse(raw); } catch { return; }
    const ev = this.opts.events;
    const utt = Number(m.utt);
    switch (m.t) {
      case 'preparing':
        this.setPhase('preparing');
        break;
      case 'ready':
        // Only `pcm16` is offered, and only it can be played here.
        if (m.codec !== 'pcm16') { this.finish('error', `the computer chose ${m.codec}`); return; }
        this.callId = typeof m.call === 'string' ? m.call : this.callId;
        this.ready = true;
        this.lostAt = null;
        if (m.resumed) this.speaker?.sever();
        this.serverPhase = 'listening';
        this.setPhase(this.speaker?.speaking ? 'speaking' : 'listening');
        break;
      case 'state':
        if (['listening', 'hearing', 'thinking', 'speaking'].includes(m.s)) {
          this.serverPhase = m.s;
          // The computer stops speaking before the speaker does.
          if (m.s === 'listening' && this.speaker?.speaking) break;
          this.setPhase(m.s);
        }
        break;
      case 'caption':
        ev.caption({ who: m.who === 'you' ? 'you' : 'divan', text: String(m.text ?? ''), final: m.final === true,
          dropped: m.dropped ?? null });
        break;
      case 'utt':
        if (typeof m.eos_t === 'number') this.eos.set(utt, m.eos_t);
        break;
      case 'utt_end':
        this.speaker?.end(utt, m.cut === true);
        break;
      case 'hold':
        this.speaker?.hold(true);
        break;
      case 'resume':
        this.speaker?.hold(false);
        if (this.speaker?.speaking) this.setPhase('speaking');
        else if (this.ready) this.setPhase(this.serverPhase === 'speaking' ? 'listening' : this.serverPhase);
        break;
      case 'flush':
        this.eos.delete(utt);
        this.speaker?.flush(utt);
        break;
      case 'pending':
        ev.pending(m.verb ? { verb: String(m.verb), title: String(m.title ?? ''), text: String(m.text ?? ''),
          chatId: m.chat_id ?? null, id: String(m.id ?? '') } : null);
        break;
      case 'open':
        if (m.chat_id) ev.open(String(m.chat_id), m.request_id ?? null);
        break;
      case 'pong': {
        const at = this.pingAt.get(m.n);
        if (at !== undefined) { this.pingAt.delete(m.n); this.rttMs = Date.now() - at; }
        break;
      }
      case 'error':
        this.finish('error', String(m.message ?? '') || null);
        break;
      case 'bye':
        this.finish(String(m.reason ?? 'bye'), null);
        break;
      default:
        break;
    }
  }

  /** `0x02 | u32 seq | u16 utterance | pcm16 little-endian`, 24 kHz. */
  private voice(data: ArrayBuffer): void {
    if (data.byteLength < 9) return;
    const v = new DataView(data);
    if (v.getUint8(0) !== 2) return;
    const utt = v.getUint16(5);
    const n = (data.byteLength - 7) >> 1;
    const samples = new Float32Array(n);
    for (let i = 0; i < n; i++) samples[i] = v.getInt16(7 + i * 2, true) / 0x8000;
    this.speaker?.append(utt, samples);
  }

  /** The speaker's two reports, on the capture clock. */
  private told(what: 'first' | 'played', utt: number, at: number): void {
    const tMs = this.audio?.heard(at) ?? null;
    if (what === 'played') {
      this.say({ t: 'played', utt, ...(tMs !== null ? { t_ms: tMs } : {}) });
      return;
    }
    this.setPhase('speaking');
    const eos = this.eos.get(utt);
    this.eos.delete(utt);
    // A greeting or a read-back answers nothing: there is no last word to count from.
    if (eos === undefined || tMs === null) return;
    const ms = tMs - eos;
    if (ms <= 0 || ms >= 60000) return;
    this.latencies.push(ms);
    this.say({ t: 'first', utt, ms, t_ms: tMs });
    console.info(`[talk] answer ${utt}: ${ms} ms from end of speech to first sound`);
    this.opts.events.numbers(this.numbers());
  }

  private tick(): void {
    if (this.over) return;
    this.ticks += 1;
    const now = Date.now();
    if (this.retryAt && now >= this.retryAt) { this.retryAt = 0; this.dial(); }
    this.speaker?.pump();
    if (this.phase === 'speaking' && !this.speaker?.speaking) {
      this.setPhase(this.serverPhase === 'speaking' ? 'listening' : this.serverPhase);
    }
    // Often at first, so the line is known before the first answer; then every two seconds.
    if (this.ready && this.ticks % (this.ticks < 200 ? 15 : 100) === 0) {
      this.pingN += 1;
      this.pingAt.set(this.pingN, now);
      if (this.pingAt.size > 8) this.pingAt.clear();
      this.say({ t: 'ping', n: this.pingN });
    }
  }

  private setPhase(p: CallPhase): void {
    if (this.over || p === this.phase) return;
    this.phase = p;
    this.opts.events.phase(p);
  }

  numbers(): CallNumbers {
    const s = [...this.latencies].sort((a, b) => a - b);
    return {
      turns: s.length,
      msMedian: s.length ? s[Math.floor(s.length / 2)] : null,
      msP90: s.length ? s[Math.min(s.length - 1, Math.floor(s.length * 0.9))] : null,
      msLast: this.latencies.at(-1) ?? null,
      underrunsMs: Math.round(this.speaker?.dryMs ?? 0),
      reconnects: this.reconnects,
      rttMs: this.rttMs,
      codec: 'pcm16',
      seconds: Math.round((Date.now() - this.began) / 1000),
    };
  }

  private finish(reason: string, message: string | null): void {
    if (this.over) return;
    this.over = true;
    clearInterval(this.timer);
    this.retryAt = 0;
    this.speaker?.reset();
    this.audio?.close();
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onclose = null;
      try { ws.close(1000); } catch { /* already closed */ }
    }
    this.phase = 'ended';
    this.opts.events.phase('ended');
    this.opts.events.ended(reason, message);
  }

  private say(m: object): void {
    if (this.ws?.readyState === 1) this.ws.send(JSON.stringify(m));
  }
}

/* ── the conversation, as the window shows it ─────────────────────────────── */

export interface CallLineOfText {
  who: 'you' | 'divan';
  text: string;
  /** Still being said or heard: the next caption from the same side replaces it. */
  open: boolean;
  /** Heard, and not taken as speech meant for the computer (noise, an echo). */
  dropped?: boolean;
}

/** How many lines of the conversation the window keeps. */
export const CALL_LINES = 6;

/** The conversation after one more caption, by the phone's rules
 *  (`app/src/talk.ts`): a side's unfinished line is replaced by its next
 *  caption, a finished one stays and a new line begins, and something heard
 *  and dropped is shown only if it had words in it. */
export function withCaption(lines: CallLineOfText[], c: Caption): CallLineOfText[] {
  const text = (c.text || '').trim();
  if (!text || (c.dropped && !/\p{L}{2}/u.test(text))) return lines;
  const next = lines.slice();
  const last = next[next.length - 1];
  const line: CallLineOfText = { who: c.who, text, open: !c.final && !c.dropped, dropped: !!c.dropped };
  if (last && last.who === c.who && (last.open || last.dropped || (c.final && last.text === text))) {
    next[next.length - 1] = line;
  } else {
    next.push(line);
  }
  return next.slice(-CALL_LINES);
}

/** `812 ms`, `1.4 s`, or a dash. */
export function callMs(ms: number | null | undefined): string {
  if (ms == null || !isFinite(ms)) return '–';
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/** `0:07`, `12:40`. */
export function callClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** Whether a computer takes calls: it is connected, and its `host.status`
 *  says `talk: true`. No button anywhere else. */
export function callable(slot: { status?: string; info?: { talk?: boolean } | null } | undefined | null): boolean {
  return !!slot && slot.status === 'online' && slot.info?.talk === true;
}

/** The one call this panel holds, as the window draws it. */
export interface CallState {
  /** Which computer, and which of its chats for a chat's call. */
  hostKey: string;
  hostName: string;
  chatId: string | null;
  title: string | null;
  phase: CallPhase;
  lines: CallLineOfText[];
  pending: Proposal | null;
  /** The last `open`, numbered so the same chat asked for twice moves twice. */
  opened: { chatId: string; requestId: string | null; n: number } | null;
  muted: boolean;
  numbers: CallNumbers | null;
  /** A key of the panel's strings, or the computer's own words. */
  problem: string | null;
  began: number;
}

export interface CallTarget {
  hostKey: string;
  hostName: string;
  chatId?: string | null;
  title?: string | null;
  /** The address of the computer's `/talk` (`actions.dictateTalk`). */
  url: () => string;
}

interface CallStore {
  call: CallState | null;
  line: CallLine | null;
  target: CallTarget | null;
}

export const useCall = create<CallStore>(() => ({ call: null, line: null, target: null }));

/** Changes the call the window shows, if it is still the one `line` is for. */
function update(line: CallLine | null, change: (c: CallState) => Partial<CallState>): void {
  useCall.setState((s) => (s.call && s.line === line ? { call: { ...s.call, ...change(s.call) } } : s));
}

/** What a reason to end says to the person, if anything. */
function problemOf(reason: string, message: string | null): string | null {
  if (reason === 'lost') return 'callLost';
  if (reason === 'refused' || reason === 'revoked') return 'callRefused';
  if (reason === 'error' || reason === 'engine') return message || 'callFailed';
  return null;
}

/** Calls a computer: the microphone first (the person is asked for it once),
 *  the start sound, then the line. One call at a time; a second asked for
 *  while one is on is not placed. */
export async function startCall(target: CallTarget): Promise<void> {
  const had = useCall.getState();
  if (had.call && had.call.phase !== 'ended') return;
  had.line?.close();
  const chatId = target.chatId ?? null;
  /** The start sound was played: the stop sound marks the end of that call
   *  only, not of one hung up before it opened. */
  let cued = false;
  const line = new CallLine({
    url: target.url,
    kind: chatId ? 'chat' : 'general',
    chatId,
    lang: talkLang(dictateLang()) ?? 'en',
    events: {
      phase: (phase) => update(line, () => ({ phase })),
      caption: (c) => update(line, (s) => ({ lines: withCaption(s.lines, c) })),
      pending: (pending) => update(line, () => ({ pending })),
      open: (chatId, requestId) => update(line, (s) => ({ opened: { chatId, requestId, n: (s.opened?.n ?? 0) + 1 } })),
      numbers: (numbers) => update(line, () => ({ numbers })),
      ended: (reason, message) => {
        if (cued) playCue('stop');
        update(line, () => ({ pending: null, numbers: line.numbers(), problem: problemOf(reason, message) }));
      },
    },
  });
  useCall.setState({
    line, target,
    call: {
      hostKey: target.hostKey, hostName: target.hostName, chatId, title: target.title ?? null, phase: 'connecting',
      lines: [], pending: null, opened: null, muted: false, numbers: null, problem: null, began: Date.now(),
    },
  });
  let audio: CallAudio;
  try {
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioWorkletNode === 'undefined') throw new Error('no capture');
    audio = await openCallAudio((block) => line.feed(block));
  } catch (e: any) {
    update(line, () => ({
      phase: 'ended',
      problem: e?.name === 'NotAllowedError' ? 'callNoMic'
        : typeof isSecureContext !== 'undefined' && !isSecureContext ? 'callNeedsSecure' : 'callNoAudio',
    }));
    return;
  }
  // Hung up, put away or replaced while the browser asked for the microphone:
  // it is let go at once, with no sound and no call.
  if (useCall.getState().line !== line || line.done) { audio.close(); return; }
  line.attach(audio);
  cued = true;
  playCue('start');
  line.start();
}

export function hangUp(): void {
  const { line, call } = useCall.getState();
  if (!call || call.phase === 'ended') return;
  line?.hangUp();
  update(line, () => ({ phase: 'ended' }));
}

export function setCallMuted(on: boolean): void {
  const { line } = useCall.getState();
  line?.mute(on);
  update(line, () => ({ muted: on }));
}

/** Yes or no to what is pending, as a press: it names the proposal it was
 *  made on, and the card goes until the computer says what waits now. */
export function confirmCall(yes: boolean): void {
  const { line, call } = useCall.getState();
  if (!line || !call?.pending) return;
  line.confirm(yes, call.pending.id);
}

/** The window put away, the call with it: hung up, if it was still on. */
export function closeCall(): void {
  const { line, call } = useCall.getState();
  if (call && call.phase !== 'ended') line?.hangUp();
  else line?.close();
  useCall.setState({ call: null, line: null, target: null });
}

/** The same computer, and the same chat, called again from the ended window. */
export function callAgain(): void {
  const { target, call } = useCall.getState();
  if (!target || (call && call.phase !== 'ended')) return;
  void startCall(target);
}
