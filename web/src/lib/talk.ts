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

/** One frame as it goes up: `0x01 | u32 seq | u32 t_ms | pcm16 little-endian`.
 *  A dictation sends every frame it cuts, so by default frame 1 began at 0
 *  and the number of one is also the time of it; a call skips the frames
 *  heard while it is muted or redialling, and says when each was heard. */
export function packFrame(seq: number, frame: Int16Array, tMs = (seq - 1) * FRAME_MS): ArrayBuffer {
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
   *  stopped after it had begun. `refused`: it never began (no such route, an
   *  engine that is missing or still loading, a daemon from before dictation),
   *  and what was heard so far is still here to be written down another way. */
  onEnd: (how: 'done' | 'lost' | 'refused') => void;
}

/** One dictation's line to the computer. */
export class Line {
  private ws: WebSocket;
  private partial = new Int16Array(FRAME);
  private filled = 0;
  private seq = 0;
  /** Heard before `ready`. */
  private early: Int16Array[] = [];
  private ready = false;
  private ending = false;
  private over = false;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor(private opts: LineOptions) {
    this.ws = new WebSocket(opts.url);
    this.ws.onopen = () => this.say({
      t: 'hello', v: 1, mode: 'dictate', lang: opts.lang, codecs: ['pcm16'],
      ...(opts.prompt ? { prompt: opts.prompt } : {}),
    });
    this.ws.onmessage = (e) => { if (typeof e.data === 'string') this.heard(e.data); };
    this.ws.onclose = () => this.finish(this.ready ? 'lost' : 'refused');
    this.wait(READY_MS);
  }

  /** Samples at 16 kHz, in whatever lengths the microphone hands them over. */
  feed(block: Float32Array): void {
    if (this.ending || this.over) return;
    for (let i = 0; i < block.length; i++) {
      const v = Math.max(-1, Math.min(1, block[i]));
      this.partial[this.filled++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      if (this.filled < FRAME) continue;
      this.filled = 0;
      if (this.ready) this.send(this.partial);
      else this.early.push(this.partial.slice());
    }
  }

  /** What was heard and never sent: all of it, on a line that was refused. */
  unsent(): Float32Array[] {
    return this.early.map((f) => Float32Array.from(f, (v) => v / 0x8000));
  }

  /** The microphone was tapped off: the phrase being said is finished, its
   *  final words come, and `onEnd` after them. Before `ready` the frames go
   *  first. */
  end(): void {
    if (this.ending || this.over) return;
    this.ending = true;
    if (!this.ready) return;
    this.say({ t: 'end' });
    this.wait(END_MS);
  }

  /** Over now, without the last words and without `onEnd`. */
  close(): void {
    if (this.over) return;
    this.over = true;
    clearTimeout(this.timer);
    this.say({ t: 'bye' });
    this.ws.close();
  }

  private heard(raw: string): void {
    if (this.over) return;
    let m: any;
    try { m = JSON.parse(raw); } catch { return; }
    if (this.ending && this.ready) this.wait(END_MS);
    if (m.t === 'ready') {
      // A daemon from before dictation opens a call for this `hello`, and
      // would speak: it is hung up on, not listened to.
      if (m.mode !== 'dictate' || m.codec !== 'pcm16') { this.finish('refused'); return; }
      clearTimeout(this.timer);
      this.ready = true;
      for (const f of this.early) this.send(f);
      this.early = [];
      if (this.ending) { this.say({ t: 'end' }); this.wait(END_MS); }
    } else if (m.t === 'words') {
      this.opts.onWords({ n: Number(m.n), text: String(m.text ?? ''), final: m.final === true });
    } else if (m.t === 'done') {
      this.finish('done');
    } else if (m.t === 'error') {
      this.finish(this.ready ? 'lost' : 'refused');
    }
  }

  private finish(how: 'done' | 'lost' | 'refused'): void {
    if (this.over) return;
    this.close();
    this.opts.onEnd(how);
  }

  private wait(ms: number): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.finish(this.ready ? 'lost' : 'refused'), ms);
  }

  private send(frame: Int16Array): void {
    this.seq += 1;
    if (this.ws.readyState === 1) this.ws.send(packFrame(this.seq, frame));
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
