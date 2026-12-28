/** Dictation over `/talk`: the voice call's fast path, as a browser holds it.
 *
 *  The phone dictates this way (`app/modules/talk`, docs/TALK.md "Dictation"),
 *  and this is the same line from a page: a socket of its own to the computer
 *  that listens, 16 kHz mono in 20 ms frames, words back while somebody is
 *  still speaking and each phrase's final text about half a second after it
 *  ends. The wire is "Dictation" in docs/PROTOCOL.md.
 *
 *  The audio is `pcm16`: a page has no Opus encoder every browser agrees on,
 *  and the daemon takes both. The microphone is not here: whoever has one
 *  feeds it in (`lib/dictate.ts`), so it opens, and people talk, without
 *  waiting for this. What is heard before the computer says `ready` is kept
 *  and sent then, in order.
 */
import type { DictationWords } from './dictation';

/** Samples in one frame: 20 ms of what the recogniser hears. */
export const FRAME = 320;
const FRAME_MS = 20;

/** How long a computer has to say `ready`. With its engine warm that is tens
 *  of milliseconds; one that is still loading its models takes ten seconds and
 *  more, and the words are better sent the other way than held that long. */
const READY_MS = 5000;
/** After the stop, how long a silent computer is waited for, counted from the
 *  last thing it said; the phone waits as long (`TalkLine.swift`). A computer
 *  short of memory has its idle engine swapped out, and the first words after
 *  that took 6 to 13 seconds (24 Dec 2026): at four they were thrown away. A
 *  socket that closes or an engine that fails still ends it at once, and Esc
 *  does not wait. */
const END_MS = 30_000;
/** Once a dictation has begun: how often the computer is asked whether it is
 *  there, how long it may say nothing before the line is taken for dead, and
 *  how long a line dialled again has to be ready. */
const PING_MS = 2000;
const QUIET_MS = 8000;
/** Ten minutes of frames: no phrase waits that long for its words, so what is
 *  older is the silence of a microphone left on. */
const KEPT_FRAMES = 30_000;
const READY_AGAIN_MS = 10_000;
/** …and how long when it says it is loading its models. */
const LOADING_MS = 180_000;
/** Kept audio goes up in one go, and on a slow line the ping behind it is
 *  answered late: one goes along with every second of it, so the answers say
 *  how far it has got. Their number is 0. */
const PING_FRAMES = 50;
/** After the stop, however the line does: a line that breaks at the same
 *  place every time is not dialled for ever. */
const STOP_MS = 300_000;

/** One frame as it goes up: `0x01 | u32 seq | u32 t_ms | pcm16 little-endian`.
 *  `seq` counts what this socket carried, `tMs` is when it was heard: after
 *  a line dialled again, or a call's mute, the two part. */
export function packFrame(seq: number, frame: Int16Array, tMs: number): ArrayBuffer {
  const out = new ArrayBuffer(9 + frame.length * 2);
  const v = new DataView(out);
  v.setUint8(0, 1);
  v.setUint32(1, seq);
  v.setUint32(5, tMs);
  for (let i = 0; i < frame.length; i++) v.setInt16(9 + i * 2, frame[i], true);
  return out;
}

/** The languages the recogniser knows, of those the wire can name (two
 *  letters). One that is not here goes over `POST /dictate`, which listens for
 *  the language itself. */
const KNOWN = new Set(('af am ar as az ba be bg bn bo br bs ca cs cy da de el en es et eu fa fi fo fr gl gu ha he hi hr '
  + 'ht hu hy id is it ja ka kk km kn ko la lb ln lo lt lv mg mi mk ml mn mr ms mt my ne nl nn no oc pa pl ps pt ro ru '
  + 'sa sd si sk sl sn so sq sr su sv sw ta te tg th tk tl tr tt uk ur uz vi yi yo zh').split(' '));

/** `tr-TR` as the `tr` the wire takes, or null where the recogniser has no
 *  such language. */
export function talkLang(tag: string): string | null {
  const code = tag.trim().toLowerCase().split(/[-_]/)[0];
  return KNOWN.has(code) ? code : null;
}

export interface LineOptions {
  url: string;
  lang: string;
  /** The names to expect, as `POST /dictate` takes them. */
  prompt: string;
  onWords: (w: DictationWords) => void;
  /** It is over, and said once. `done`: every final has come. `lost`: it
   *  could not be brought back, and what was said last is not written down.
   *  `refused`: it never began (no such route, an
   *  engine that is missing or still loading, a daemon from before dictation),
   *  and what was heard so far is still here to be written down another way. */
  onEnd: (how: 'done' | 'lost' | 'refused') => void;
}

/** One dictation's line to the computer.
 *
 *  What was heard is kept until the computer has said the final words of it
 *  (`eos_t` of a final, on this page's own clock). A line that drops, or goes
 *  quiet without dropping, is dialled again and what was kept goes up once
 *  more, so a phrase is late and not lost: a whole minute somebody said into
 *  a line that had stalled used to be thrown away with it (28 Dec 2026). To
 *  the computer that is a new dictation, whose phrases start at 1 again. */
export class Line {
  private ws!: WebSocket;
  private partial = new Int16Array(FRAME);
  private filled = 0;
  /** Frames heard, and frames sent on this socket. */
  private count = 0;
  private seq = 0;
  /** Heard, and not yet written down for good. */
  private kept: { t: number; pcm: Int16Array }[] = [];
  /** Phrases that are final, and how many were when this socket began. */
  private finals = 0;
  private base = 0;
  private ready = false;
  /** It has been ready once: from here on it is never `refused`. */
  private begun = false;
  private ending = false;
  private stoppedAt = 0;
  /** The computer said it is loading its models. */
  private loading = false;
  private over = false;
  private tries = 0;
  /** When the computer was last heard from, and the last ping was sent. */
  private alive = 0;
  private pinged = 0;
  private looked = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private redial: ReturnType<typeof setTimeout> | undefined;
  private beat: ReturnType<typeof setInterval> | undefined;

  constructor(private opts: LineOptions) {
    this.dial();
    this.wait(READY_MS);
  }

  private dial(): void {
    const ws = new WebSocket(this.opts.url);
    this.ws = ws;
    this.ready = this.loading = false;
    this.seq = 0;
    this.base = this.finals;
    this.alive = Date.now();
    ws.onopen = () => {
      if (ws !== this.ws) return;
      this.say({
        t: 'hello', v: 1, mode: 'dictate', lang: this.opts.lang, codecs: ['pcm16'],
        ...(this.opts.prompt ? { prompt: this.opts.prompt } : {}),
      });
    };
    ws.onmessage = (e) => { if (ws === this.ws && typeof e.data === 'string') this.heard(e.data); };
    // Closed in so many words is over: another dictation took its place, or
    // this browser is no longer paired. Anything else is a line that broke.
    ws.onclose = (e) => { if (ws === this.ws) this.dropped(e?.code === 1000 || e?.code === 4401); };
  }

  /** This socket is no use any more: another one, unless it is over. */
  private dropped(forGood = false): void {
    if (this.over) return;
    if (!this.begun) { this.finish('refused'); return; }
    if (forGood) { this.finish('lost'); return; }
    const old = this.ws;
    old.onopen = old.onmessage = old.onclose = null;
    old.close();
    this.ready = false;
    clearTimeout(this.redial);
    this.redial = setTimeout(() => { if (!this.over) this.dial(); }, Math.min(2000, 250 * 2 ** this.tries++));
  }

  /** Samples at 16 kHz, in whatever lengths the microphone hands them over. */
  feed(block: Float32Array): void {
    if (this.ending || this.over) return;
    for (let i = 0; i < block.length; i++) {
      const v = Math.max(-1, Math.min(1, block[i]));
      this.partial[this.filled++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      if (this.filled < FRAME) continue;
      this.filled = 0;
      const frame = { t: this.count++ * FRAME_MS, pcm: this.partial.slice() };
      this.kept.push(frame);
      if (this.kept.length > KEPT_FRAMES) this.kept.splice(0, KEPT_FRAMES / 60);
      if (this.ready) this.send(frame);
    }
  }

  /** What was heard and never written down: all of it, on a line that was refused. */
  unsent(): Float32Array[] {
    return this.kept.map((f) => Float32Array.from(f.pcm, (v) => v / 0x8000));
  }

  /** The microphone was tapped off: the phrase being said is finished, its
   *  final words come, and `onEnd` after them. Before `ready` the frames go
   *  first. */
  end(): void {
    if (this.ending || this.over) return;
    this.ending = true;
    this.stoppedAt = Date.now();
    if (!this.begun) return;
    if (this.ready) this.say({ t: 'end' });
    this.wait(END_MS);
  }

  /** Over now, without the last words and without `onEnd`. */
  close(): void {
    if (this.over) return;
    this.over = true;
    clearTimeout(this.timer);
    clearTimeout(this.redial);
    clearInterval(this.beat);
    this.say({ t: 'bye' });
    this.ws.close();
  }

  private heard(raw: string): void {
    if (this.over) return;
    let m: any;
    try { m = JSON.parse(raw); } catch { return; }
    this.alive = Date.now();
    // A pong says the computer is there, not that the words are coming; one
    // from among the kept audio says that this much of it has arrived.
    if (this.ending && this.begun && (m.t === 'words' || m.t === 'state' || (m.t === 'pong' && m.n === 0))) this.wait(END_MS);
    if (m.t === 'preparing') this.loading = true;
    if (m.t === 'ready') {
      // A daemon from before dictation opens a call for this `hello`, and
      // would speak: it is hung up on, not listened to.
      if (m.mode !== 'dictate' || m.codec !== 'pcm16') { this.finish(this.begun ? 'lost' : 'refused'); return; }
      if (!this.begun) {
        clearTimeout(this.timer);
        this.beat = setInterval(() => this.check(), 1000);
        if (this.ending) this.wait(END_MS);
      }
      this.ready = this.begun = true;
      this.tries = 0;
      this.kept.forEach((f, i) => {
        this.send(f);
        if (i % PING_FRAMES === PING_FRAMES - 1) this.say({ t: 'ping', n: 0 });
      });
      if (this.ending) this.say({ t: 'end' });
    } else if (m.t === 'words') {
      const n = this.base + Number(m.n), final = m.final === true;
      if (final && n > this.finals) {
        this.finals = n;
        // Without a time nothing says which of it was written down: all of it is taken to be.
        const upto = typeof m.eos_t === 'number' ? m.eos_t : Infinity;
        this.kept = this.kept.filter((f) => f.t >= upto);
      }
      this.opts.onWords({ n, text: String(m.text ?? ''), final });
    } else if (m.t === 'done') {
      this.finish('done');
    } else if (m.t === 'error') {
      this.dropped();
    }
  }

  /** Once a second: is the computer still there? A line can stop carrying
   *  anything for minutes and never close. */
  private check(): void {
    const now = Date.now(), since = now - this.looked;
    this.looked = now;
    if (this.over || !this.begun) return;
    // A tab in the background is looked at once a minute: its silence is ours.
    if (since > 3000) this.alive = now;
    if (now - this.alive > (this.ready ? QUIET_MS : this.loading ? LOADING_MS : READY_AGAIN_MS)) {
      this.alive = now;
      this.dropped();
    } else if (this.ready && now - this.pinged >= PING_MS) {
      this.pinged = now;
      this.say({ t: 'ping', n: now });
    }
  }

  private finish(how: 'done' | 'lost' | 'refused'): void {
    if (this.over) return;
    this.close();
    this.opts.onEnd(how);
  }

  private wait(ms: number): void {
    clearTimeout(this.timer);
    const left = this.stoppedAt ? this.stoppedAt + STOP_MS - Date.now() : ms;
    this.timer = setTimeout(() => this.finish(this.begun ? 'lost' : 'refused'), Math.min(ms, left));
  }

  private send(f: { t: number; pcm: Int16Array }): void {
    this.seq += 1;
    if (this.ws.readyState === 1) this.ws.send(packFrame(this.seq, f.pcm, f.t));
  }

  private say(m: object): void {
    if (this.ws.readyState === 1) this.ws.send(JSON.stringify(m));
  }
}

/* ── the two sounds ───────────────────────────────────────────────────────── */

/** Claude Desktop's own dictation cues, the phone's files (NOTICE.md), in
 *  `public/` and so in the build at these addresses. */
const CUES = { start: '/sounds/enter_voice_mode.mp3', stop: '/sounds/exit_voice_mode.mp3' };
export type Cue = keyof typeof CUES;
const loaded: Partial<Record<Cue, HTMLAudioElement>> = {};

/** Fetched ahead of the tap: a sound that arrives after it is not a cue. */
export function loadCues(): void {
  if (typeof Audio === 'undefined') return;
  for (const name of Object.keys(CUES) as Cue[]) {
    if (loaded[name]) continue;
    const a = new Audio(CUES[name]);
    a.preload = 'auto';
    loaded[name] = a;
  }
}

/** Played from the page, so the microphone's echo canceller takes it out of
 *  what is heard. A browser that will not play it loses a sound, never the
 *  dictation. */
export function playCue(name: Cue): void {
  loadCues();
  const a = loaded[name];
  if (!a) return;
  try {
    a.currentTime = 0;
    void a.play()?.catch(() => { /* muted, or not allowed here */ });
  } catch { /* the same */ }
}
