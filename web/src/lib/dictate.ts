/** Talking into the box instead of typing into it.
 *
 *  The phone has had this since there were voice notes: you hold a button, you
 *  talk, the daemon runs whisper over the recording and the words arrive. On a
 *  computer that arrangement is the wrong shape. You are sitting at a keyboard
 *  with a cursor blinking, and what makes dictation feel like typing rather
 *  than like sending a file is that the words land while you are still
 *  talking — and that they are the words you said.
 *
 *  The second half is what decides the order of the engines. Measured on one
 *  sentence of Turkish with the work's own English in it (open a new branch,
 *  commit, deploy): whisper on the computer wrote it down right in a
 *  sixth of the time it took to say. The browser's own recogniser, given the
 *  same recording as a microphone in Chrome 154, heard sound and returned
 *  nothing — on-device and cloud alike, no words and no error. A recogniser
 *  that can fail silently in one browser, answers `network` in Brave and does
 *  not exist in Firefox is not something to build the default on.
 *
 *  So, two engines:
 *
 *  · **computer** — the daemon's whisper. The default wherever the chat's
 *    computer has a transcriber, and nothing leaves the person's own machines.
 *    It hears one of two ways:
 *    – over `/talk` (`lib/talk.ts`), where the computer holds the voice call's
 *      engine (`talk: true` in its `host.status`). The microphone is streamed
 *      as it is heard, words appear while somebody is speaking and a phrase is
 *      final about half a second after it ends. This is the phone's dictation,
 *      with its start and stop sounds (docs/TALK.md, "Dictation").
 *    – over `POST /dictate` everywhere else, and for a dictation whose `/talk`
 *      never opened. The audio is captured as the 16 kHz mono PCM whisper
 *      wants and cut at the pauses (`Phrases`), so a phrase is sent as it ends
 *      and its words land about a second later — the same way, in every
 *      browser.
 *  · **browser** — `SpeechRecognition`. On-device where Chromium has a model
 *    for the language (`available()`, `install()`, `processLocally`), the
 *    browser maker's cloud service otherwise. Its words appear as they are
 *    spoken, which is the one thing whisper cannot do, so it is a choice in
 *    Preferences and the answer for a computer with no transcriber. When it
 *    fails in a way that is permanent for the browser, the engine moves to the
 *    computer and stays there.
 *
 *  Everything above the engines — how a chunk of speech is joined onto what is
 *  already in the box, which words the engine is told to expect, where a
 *  stream of samples is cut into phrases, what an error code means in a
 *  sentence — is plain functions at the top of this file, and
 *  `scripts/test-dictate.mjs` is about those.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { appendSpeech, Reveal, REVEAL_MS } from './dictation';
import { locale as uiLocale, t } from './i18n';
import { Line, loadCues, playCue, talkLang } from './talk';

export { appendSpeech };

export function cloudSpeechAllowed(): boolean {
  try { return localStorage.getItem('rac.cloud-speech') === 'allowed'; } catch { return false; }
}
export function setCloudSpeechAllowed(allowed: boolean) {
  try { localStorage.setItem('rac.cloud-speech', allowed ? 'allowed' : 'denied'); } catch { /* fail closed */ }
}

/** `talk` and `whisper` are the same computer, heard over `/talk` or over
 *  `POST /dictate`. */
export type Engine = 'local' | 'cloud' | 'whisper' | 'talk';

/** `opening` is permission and a microphone starting; `installing` is the
 *  browser's one-time model download; `thinking` is whisper after the stop,
 *  still working on the last phrase. `listening` is the only one of the four
 *  that is the point. */
export type DictateState = 'idle' | 'opening' | 'installing' | 'listening' | 'thinking';

export interface Support {
  /** A microphone needs https or localhost. The panel is served off loopback,
   *  so this is false only behind a tunnel on plain http — worth saying out
   *  loud, because the failure is otherwise a button that does nothing. */
  secure: boolean;
  /** `SpeechRecognition` exists at all. */
  speech: boolean;
  /** …and it has the on-device half of the API (Chromium). */
  onDevice: boolean;
  /** getUserMedia and an AudioWorklet: what the whisper engine needs. */
  capture: boolean;
}

type SRClass = {
  new (): any;
  available?: (o: { langs: string[]; processLocally: boolean }) => Promise<string>;
  install?: (o: { langs: string[]; processLocally: boolean }) => Promise<boolean>;
};

function speechClass(): SRClass | null {
  const w = window as any;
  return (w.SpeechRecognition || w.webkitSpeechRecognition || null) as SRClass | null;
}

/** The page is also drawn where there is no browser at all — the checks render
 *  every screen in Node, and Node before 21 has no `navigator`. */
const nav = (): Navigator | undefined => (typeof navigator === 'undefined' ? undefined : navigator);

export function support(): Support {
  const SR = speechClass();
  return {
    secure: typeof isSecureContext === 'undefined' ? true : isSecureContext,
    speech: !!SR,
    onDevice: !!(SR && SR.available && SR.install),
    capture: !!(nav()?.mediaDevices?.getUserMedia) && typeof AudioWorkletNode !== 'undefined',
  };
}

/* ── the words, before and after ──────────────────────────────────────────── */

/** The words the engine is told to expect.
 *
 *  Both engines take a vocabulary — Chromium as `phrases`, whisper as the text
 *  it should imagine came just before the audio — and both of them use it to
 *  settle a spelling they would otherwise guess at. The useful vocabulary is
 *  not a dictionary: it is the handful of names on this person's own board.
 *  A product called `Quire` is heard as "choir" by every model, and the
 *  machine in the corner of the room is not in any training set; said once in
 *  a prompt, both come back spelled right.
 *
 *  The fixed half is the vocabulary of the work itself, which every engine
 *  mis-hears in the middle of a sentence in another language — "commit" and
 *  "branch" spoken inside Turkish are the example that started this.
 */
const TRADE = [
  'commit', 'branch', 'merge', 'rebase', 'deploy', 'build', 'repo', 'pull request',
  'ticket', 'backlog', 'board', 'worktree', 'endpoint', 'migration', 'rollback',
];

/** What the computer keeps of a prompt, `POST /dictate` and `/talk` alike
 *  (server.py, talk/dictation.py): the rest is cut off its end. */
export const PROMPT_CHARS = 600;

/** The names first, then `keep` (the chat's own folder), then the work's own
 *  words. The last two are kept whatever the names: the count here gives way
 *  on the names, and `promptFor` drops words off the front. A panel paired
 *  with a few busy computers has hundreds of names, and "branch" said in
 *  Turkish was lost when the work words came last and the cut fell on them. */
export function phrasesFor(names: Iterable<string>, limit = 100, keep: Iterable<string> = []): string[] {
  const seen = new Set<string>();
  const words = (raw: string): string[] => {
    // A name is only worth biasing towards if it is a word. Ids with dashes
    // are split as well as kept whole, because that is how they are said.
    const out: string[] = [];
    for (const w of [raw, ...raw.split(/[-_/\s]+/)]) {
      const t = w.trim();
      if (t.length < 3 || t.length > 40) continue;
      const k = t.toLowerCase();
      if (seen.has(k)) continue;
      seen.add(k);
      out.push(t);
    }
    return out;
  };
  const kept = [...[...keep].flatMap(words), ...TRADE.flatMap(words)];
  const rest = [...names].flatMap(words).slice(0, Math.max(0, limit - kept.length));
  return [...rest, ...kept];
}

/** The same vocabulary as one line of text, which is what whisper takes. Only
 *  as much as the computer keeps, taken from the end: the words there are the
 *  ones `phrasesFor` keeps, and they sit next to the audio, which is the end
 *  whisper keeps of a prompt too long for it. The browser's engine takes the
 *  whole list. */
export function promptFor(phrases: string[], chars = PROMPT_CHARS): string {
  let from = 0;
  while (from < phrases.length && phrases.slice(from).join(', ').length + 1 > chars) from++;
  return from < phrases.length ? `${phrases.slice(from).join(', ')}.` : '';
}

/** What went wrong, as a sentence rather than a code.
 *
 *  The spec's error names are nearly all about the microphone or the service
 *  and not about the speaker, so each of these says what to do next. `aborted`
 *  and `no-speech` are not here on purpose: one is us stopping it and the
 *  other is silence, and neither is worth a line of red. */
export function errorText(code: string): string {
  switch (code) {
    case 'not-allowed':
      return t('dictateThisBrowserIsNot');
    case 'service-not-allowed':
      return t('dictateThisBrowserWillNot');
    case 'audio-capture':
      return t('dictateNoMicrophoneAnswered');
    case 'network':
      return t('dictateTheBrowserCouldNot');
    case 'language-not-supported':
      return t('dictateThisBrowserCannotRecognise');
    case 'bad-grammar':
      return t('dictateTheBrowserRefusedThe');
    default:
      return t('dictateDictationStoppedWorking');
  }
}

/** Whether an error is worth giving up the browser's ear for.
 *
 *  Brave answers `network` to every cloud attempt because it ships no key for
 *  one, and a browser that will not recognise a page's audio says
 *  `service-not-allowed`. Both are permanent for this browser and both are
 *  exactly what the computer is for, so they move the engine rather than show
 *  a line of red. A microphone the person has blocked is not: whisper would
 *  need the same microphone. */
export function fallsBackToWhisper(code: string): boolean {
  return code === 'network' || code === 'service-not-allowed' || code === 'language-not-supported';
}

/* ── what this browser will actually do ───────────────────────────────────── */

export type Availability = 'local' | 'downloadable' | 'cloud' | 'whisper' | 'none';

/** Which of the two engines this browser asks for first. The computer, unless
 *  somebody chose the browser's live words over it. */
export type EnginePref = 'computer' | 'browser';

const ENGINE_KEY = 'rac.dictate.engine';

export function dictateEngine(): EnginePref {
  try { return localStorage.getItem(ENGINE_KEY) === 'browser' ? 'browser' : 'computer'; }
  catch { return 'computer'; }
}

export function setDictateEngine(engine: EnginePref): void {
  try { localStorage.setItem(ENGINE_KEY, engine); } catch { /* private mode */ }
}

/** Which engine a language would get, asked before anybody presses anything.
 *
 *  The computer's whisper when it has one and it is the preference. Otherwise
 *  the browser: `available()` answers `available` when its model is on the
 *  machine, `downloadable` when it can be fetched, `unavailable` when it has
 *  none for that language, and a browser with no on-device half at all falls
 *  to its cloud service. A browser with no speech API gets the computer
 *  whatever the preference says. */
export async function availability(
  lang: string, hostCanWhisper: boolean, pref: EnginePref = dictateEngine(),
): Promise<Availability> {
  const s = support();
  if (!s.secure) return 'none';
  const whisper = hostCanWhisper && s.capture;
  if (whisper && pref === 'computer') return 'whisper';
  if (s.onDevice) {
    const SR = speechClass()!;
    try {
      const a = await SR.available!({ langs: [lang], processLocally: true });
      if (a === 'available') return 'local';
      if (a === 'downloadable' || a === 'downloading') return 'downloadable';
    } catch { /* an older shape of the API; treat it as absent */ }
  }
  if (s.speech) return 'cloud';
  return whisper ? 'whisper' : 'none';
}

/** Whether `availability` will answer anything but `none`, known at once.
 *  Which engine listens may take the browser a moment to say (whether it has
 *  the language's on-device model), but whether one does is plain from what
 *  the browser has — and that is all the button's place needs: drawn from the
 *  first frame, rather than put in beside the box's other buttons a moment
 *  later, sliding them over. */
export function canListen(hostCanWhisper: boolean): boolean {
  // Asked while drawing, which a check does in Node without a window at all.
  if (typeof window === 'undefined') return false;
  const s = support();
  return s.secure && (s.speech || (hostCanWhisper && s.capture));
}

/** Fetch the on-device model for a language. Resolves true when the browser
 *  has it afterwards. It is hundreds of megabytes and the browser shows no
 *  progress of its own, which is why the panel says what it is doing. */
export async function install(lang: string): Promise<boolean> {
  const SR = speechClass();
  if (!SR?.install) return false;
  try {
    await SR.install({ langs: [lang], processLocally: true });
    return (await SR.available!({ langs: [lang], processLocally: true })) === 'available';
  } catch {
    return false;
  }
}

/* ── which computer listens ───────────────────────────────────────────────── */

/** What `listener` needs to know about a computer. */
export interface Listener {
  status: string; info: { os: string; transcription?: boolean } | null;
  /** Set on a computer reached through another one. */
  cfg?: { via?: string };
}

/** The computer whose whisper writes this box's words: the box's own, unless
 *  that one is not a Mac and a connected Mac can listen instead.
 *
 *  A Mac runs whisper large-v3-turbo on its GPU (`transcribe.py`); Windows and
 *  Linux run the small model on the CPU. On the Windows peer a Turkish phrase
 *  took ten seconds and came back as a mix of five languages, while the Mac
 *  beside it writes the same phrase right in two. The words are only text and
 *  both are the same person's computers, so nothing is lost by asking the
 *  better one. Null when no computer can listen. */
export function listener(hosts: Record<string, Listener>, own: string | null | undefined): string | null {
  const can = (k: string | null | undefined): k is string =>
    !!k && hosts[k]?.status === 'online' && hosts[k]?.info?.transcription === true;
  const mac = (k: string) => hosts[k]?.info?.os === 'Darwin';
  if (can(own) && mac(own)) return own;
  // One this browser talks to directly before one relayed through it: the
  // audio then makes one trip, not two.
  const macs = Object.keys(hosts).filter((k) => can(k) && mac(k));
  const other = macs.find((k) => !hosts[k].cfg?.via) ?? macs[0];
  if (other) return other;
  return can(own) ? own : null;
}

/* ── the language this browser dictates in ────────────────────────────────── */

/** `.v2` because the key used to be filled with the browser's guess (below),
 *  and a guess stored once read as a choice forever after. */
const LANG_KEY = 'rac.dictate.lang.v2';

/** Turkish unless Preferences says otherwise. It was the browser's first
 *  language, and a browser set up in the country you live in is not the
 *  language you talk in: a Turkish speaker's Dutch Chrome sent every phrase to
 *  whisper as `nl`, and whisper told the language does not detect it. */
export function defaultLang(): string {
  return 'tr-TR';
}

export function dictateLang(): string {
  try { return localStorage.getItem(LANG_KEY) || defaultLang(); } catch { return defaultLang(); }
}

export function setDictateLang(lang: string): void {
  try { localStorage.setItem(LANG_KEY, lang); } catch { /* private mode */ }
}

/** `nl-NL` as "Dutch (Netherlands)", in the reader's own language, or back as
 *  itself where the browser cannot name it. */
export function langName(tag: string): string {
  try {
    const dn = new (Intl as any).DisplayNames([uiLocale()], { type: 'language' });
    return dn.of(tag) || tag;
  } catch { return tag; }
}

/** The tags worth offering: the ones this browser says it prefers, plus
 *  whatever has been chosen before. Not a list of the world's languages — a
 *  picker nobody can find their language in is worse than a field. */
export function langChoices(current = dictateLang()): string[] {
  const out: string[] = [];
  for (const raw of [current, defaultLang(), ...(nav()?.languages ?? []), nav()?.language, 'en-US']) {
    if (!raw) continue;
    const tag = raw.includes('-') ? raw : `${raw}-${raw.toUpperCase()}`;
    if (!out.includes(tag)) out.push(tag);
  }
  return out.slice(0, 6);
}

/* ── cutting speech into phrases ──────────────────────────────────────────── */

/** What whisper wants, and so what everything below is counted in. */
export const RATE = 16000;

const PAUSE = 1.0 * RATE;       // silence that ends a phrase
const MIN_VOICED = 0.2 * RATE;  // less speech than this is a click, not a phrase
const LEAD = 0.3 * RATE;        // silence kept in front of the first word
const TAIL = 0.2 * RATE;        // …and behind the last
const LONG = 20 * RATE;         // past this, a breath is pause enough
const MAX = 28 * RATE;          // whisper listens thirty seconds at a time
const LOOK = 400;               // ms between looks at the phrase being spoken

/** A stream of samples in, one phrase out each time the speaker pauses.
 *
 *  This is what stands in for live words. Whisper cannot answer until it has
 *  the audio, so the audio is handed over in the pieces a person already
 *  speaks in: when 0.7 s goes by without a voice, what came before it is a
 *  phrase and is sent while they draw breath for the next one. Shorter and it
 *  cuts in the middle of a thought — and whisper ends every piece with a full
 *  stop; longer and the words are late. It was 0.7 s, and at 0.7 s a Turkish
 *  speaker looking for the next word was cut mid-sentence often enough that
 *  the pieces read as fragments; a second is still under the time the last
 *  piece takes to come back.
 *
 *  Speech is told from silence by loudness against a floor that follows the
 *  room down: a fan is quiet and a voice over it is three times that. Silence
 *  is never sent at all, which matters beyond the bytes — whisper given a
 *  second of nothing does not answer nothing, it answers with a sentence it
 *  remembers from somebody's subtitles.
 */
export class Phrases {
  private blocks: Float32Array[] = [];
  private length = 0;
  private voiced = 0;
  private quiet = 0;
  private floor = 0.004;
  /** How many phrases have been ended so far. A look at the open phrase
   *  (`peek`) is only worth showing while this has not moved on. */
  taken = 0;

  push(block: Float32Array): Int16Array | null {
    if (!block.length) return null;
    let sum = 0;
    for (let i = 0; i < block.length; i++) sum += block[i] * block[i];
    const rms = Math.sqrt(sum / block.length);
    const loud = rms > Math.max(0.01, this.floor * 3);
    // Only quiet moves the floor. If speech could, a long sentence would raise
    // it to its own level and be heard as a pause.
    if (!loud) this.floor = Math.min(0.03, this.floor * 0.95 + rms * 0.05);

    this.blocks.push(block);
    this.length += block.length;
    if (loud) { this.voiced += block.length; this.quiet = 0; }
    else this.quiet += block.length;

    if (this.voiced >= MIN_VOICED) {
      if (this.quiet >= PAUSE || this.length >= MAX
          || (this.length >= LONG && this.quiet >= TAIL)) return this.take();
    } else if (this.quiet >= PAUSE || !this.voiced) {
      // Nothing said yet, or a click and then nothing. Keep only what would be
      // the run-up to a first word.
      this.voiced = 0;
      while (this.blocks.length > 1 && this.length - this.blocks[0].length >= LEAD) {
        this.length -= this.blocks.shift()!.length;
      }
    }
    return null;
  }

  /** Whatever is held when the microphone closes — if anybody spoke in it. */
  flush(): Int16Array | null {
    return this.voiced >= MIN_VOICED ? this.take() : null;
  }

  /** The phrase still being spoken, as far as it has got, without ending it —
   *  or null while there is not yet a word in it. */
  peek(): Int16Array | null {
    return this.voiced >= MIN_VOICED ? this.pcm() : null;
  }

  private take(): Int16Array {
    const out = this.pcm();
    this.blocks = [];
    this.length = this.voiced = this.quiet = 0;
    this.taken += 1;
    return out;
  }

  private pcm(): Int16Array {
    const n = this.length - Math.max(0, this.quiet - TAIL);
    const out = new Int16Array(n);
    let i = 0;
    for (const b of this.blocks) {
      for (let k = 0; k < b.length && i < n; k++, i++) {
        const v = Math.max(-1, Math.min(1, b[k]));
        out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
      }
    }
    return out;
  }
}

/** Samples at the microphone's rate, as samples at whisper's.
 *
 *  Only for the browser that will not do it itself — see `capture`. Each
 *  output sample is the mean of the input samples it covers, which is both the
 *  resampling and the low-pass a voice needs before it is thinned. */
export function resampler(from: number, to = RATE): (block: Float32Array) => Float32Array {
  if (from === to) return (block) => block;
  const step = from / to;
  let acc = 0, n = 0, pos = 0;
  return (block) => {
    const out = new Float32Array(Math.ceil(block.length / step) + 1);
    let o = 0;
    for (let i = 0; i < block.length; i++) {
      acc += block[i]; n++; pos++;
      if (pos >= step) { out[o++] = acc / n; acc = 0; n = 0; pos -= step; }
    }
    return out.subarray(0, o);
  };
}

/* ── capture, for the engine that cannot hear by itself ───────────────────── */

/** An AudioWorklet that does nothing but hand every block of samples over.
 *
 *  Inline, as a blob, rather than a file in `public/`: it is fifteen lines, it
 *  belongs to this module, and a separate asset is one more thing that can be
 *  missing from a build. */
const WORKLET = `
class Tap extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) this.port.postMessage(new Float32Array(ch));
    return true;
  }
}
registerProcessor('rac-tap', Tap);
`;

interface Capture {
  /** Close the microphone and hand back the phrase that was still open. */
  stop: () => Int16Array | null;
  cancel: () => void;
  /** The open phrase so far and which phrase it is (see `Phrases.taken`). */
  peek: () => { pcm: Int16Array; phrase: number } | null;
  /** Which phrase is open now. */
  phrase: () => number;
}

/* ── how loud it is, for whatever draws the voice ──────────────────────────── */

let heard = 0;
let heardAt = 0;

/** Says how loud the open microphone is, 0–1. `openMic` calls it with every
 *  block of samples; the browser's own engine, which gives no samples, with
 *  each answer it hears. */
export function hear(level: number) {
  heard = Math.max(0, Math.min(1, level));
  heardAt = performance.now();
}

/** How loud the microphone was last heard, fading to nothing within about
 *  half a second of silence from it. Read every frame by the composer's
 *  waveform and glow (`components/Voice.tsx`), so it is a value, not state. */
export function micLevel(): number {
  if (!heard) return 0;
  return heard * Math.pow(0.5, (performance.now() - heardAt) / 150);
}

/** A block's loudness as a 0–1 level: the root of its RMS, so a quiet voice
 *  still moves the bars, with the room's own hiss gated out. */
export function loudness(block: Float32Array): number {
  let sum = 0;
  for (let i = 0; i < block.length; i++) sum += block[i] * block[i];
  const rms = Math.sqrt(sum / (block.length || 1));
  return Math.max(0, Math.min(1, (Math.sqrt(rms) - 0.06) * 2.6));
}

/** The microphone, open and handing over samples at 16 kHz until it is closed. */
export interface Mic { close: () => void }

/** `room` is a meeting's microphone (`lib/meeting.ts`): the whole room, not one
 *  voice close to it. Echo cancelling and noise suppression are tuned for the
 *  near voice and take the far ones down with the noise, and a call played on
 *  this computer's speakers is half of the meeting, not an echo of it. */
export async function openMic(
  onBlock: (block: Float32Array) => void, room = false, onLost?: () => void,
): Promise<Mic> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      channelCount: 1,
      // The three a dictating voice wants and a recording of music would not.
      echoCancellation: !room, noiseSuppression: !room, autoGainControl: true,
    },
  });
  // The resampling is the `AudioContext`'s where it will do it, asked for by
  // opening it at 16 kHz. Firefox opens one and then refuses to connect a
  // microphone running at another rate to it, so there the context is the
  // microphone's and `resampler` does the work.
  let ctx = new AudioContext({ sampleRate: RATE });
  let source: MediaStreamAudioSourceNode;
  try {
    source = ctx.createMediaStreamSource(stream);
  } catch {
    void ctx.close();
    ctx = new AudioContext();
    source = ctx.createMediaStreamSource(stream);
  }
  const close = () => {
    stream.getTracks().forEach((tr) => tr.stop());
    void ctx.close();
  };
  const url = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }));
  try {
    await ctx.audioWorklet.addModule(url);
  } catch (e) {
    close();
    throw e;
  } finally {
    URL.revokeObjectURL(url);
  }
  const tracks = stream.getAudioTracks?.() ?? stream.getTracks();
  let closed = false;
  let lost = false;
  const gone = () => {
    if (closed || lost) return;
    lost = true;
    hear(0);
    onLost?.();
  };
  let running = ctx.state === 'running';
  const onState = () => {
    if (ctx.state === 'running') running = true;
    else if (running) gone();
  };
  for (const tr of tracks) {
    if (tr.addEventListener) tr.addEventListener('ended', gone);
    else (tr as any).onended = gone;
    if (tr.readyState === 'ended') queueMicrotask(gone);
  }
  if (ctx.addEventListener) ctx.addEventListener('statechange', onState);
  else (ctx as any).onstatechange = onState;
  void Promise.resolve(ctx.resume()).then(() => {
    if (ctx.state === 'running') running = true;
    else if (typeof ctx.state === 'string') gone();
  }, () => gone());
  const node = new AudioWorkletNode(ctx, 'rac-tap');
  const down = resampler(ctx.sampleRate);
  node.port.onmessage = (e) => { hear(loudness(e.data)); onBlock(down(e.data)); };
  // Connected to nothing: a node with no output is still pulled in both engines
  // the panel runs in, `process` returning true keeps it alive, and one
  // connected to the speakers is a howl.
  source.connect(node);

  return {
    close: () => {
      closed = true;
      for (const tr of tracks) {
        if (tr.removeEventListener) tr.removeEventListener('ended', gone);
        else if ((tr as any).onended === gone) (tr as any).onended = null;
      }
      if (ctx.removeEventListener) ctx.removeEventListener('statechange', onState);
      else if ((ctx as any).onstatechange === onState) (ctx as any).onstatechange = null;
      node.port.onmessage = null;
      node.disconnect();
      close();
      hear(0);
    },
  };
}

/** Samples cut into phrases: `push` takes them, `from` is the `Capture` of the
 *  microphone they come from. */
function cutter(onPhrase: (pcm: Int16Array) => void) {
  const phrases = new Phrases();
  return {
    push: (block: Float32Array) => {
      const phrase = phrases.push(block);
      if (phrase) onPhrase(phrase);
    },
    from: (mic: Mic): Capture => ({
      cancel: mic.close,
      stop: () => { mic.close(); return phrases.flush(); },
      peek: () => {
        const pcm = phrases.peek();
        return pcm ? { pcm, phrase: phrases.taken } : null;
      },
      phrase: () => phrases.taken,
    }),
  };
}

async function capture(onPhrase: (pcm: Int16Array) => void, onLost?: () => void): Promise<Capture> {
  const cut = cutter(onPhrase);
  return cut.from(await openMic(cut.push, false, onLost));
}

function retryablePhraseError(e: any): boolean {
  const status = e?.status;
  if (typeof status === 'number') return status === 0 || status >= 500;
  const msg = String(e?.message ?? '');
  if (!msg) return true;
  if (msg === t('dictationBusy') || msg === t('errAudioTooLong')) return false;
  const m = /\((\d{3})\)/.exec(msg);
  if (m) return Number(m[1]) >= 500;
  if (/revoked|pair again|access denied/i.test(msg)) return false;
  return true;
}

/* ── the hook the composer uses ───────────────────────────────────────────── */

export interface Dictation {
  state: DictateState;
  /** Which engine is actually in use, once one has been chosen. */
  engine: Engine | null;
  /** Seconds since the microphone opened, for the counter beside it. */
  seconds: number;
  /** Words not committed yet: the live half. The browser's engine gives them
   *  as it hears; with whisper they are the open phrase heard so far, written
   *  over by the phrase's own answer once the speaker pauses. Over `/talk` they
   *  are what `Reveal` has shown and not handed over. */
  interim: string;
  /** The box is the dictation's while it runs over `/talk`, as it is on the
   *  phone: words arrive several times a second, and one typed among them
   *  would be written over or twice. With every engine it is also the
   *  dictation's while words not committed yet are drawn in it: a key typed
   *  then would write those words into the draft, and the phrase's own answer
   *  would add them again. */
  locked: boolean;
  /** The dictation is this box's. False while another chat's last words are
   *  still being waited for: the microphone is taken, the box is not. */
  here: boolean;
  /** The computer has a phrase and is writing it down. The only sign whisper
   *  can give that it heard, for the second its words take. */
  writing: boolean;
  error: string | null;
  /** `none` means there is nothing to press, and the composer draws no
   *  microphone at all rather than one that cannot work. */
  availability: Availability | null;
  /** Whether there is something to press, known from the first render on;
   *  see `canListen`. */
  listens: boolean;
  needsConsent: boolean;
  allowCloud: () => void;
  start: () => void;
  stop: () => void;
  cancel: () => void;
}

export interface DictationOptions {
  scopeKey?: string;
  /** A finished phrase, to be put in the box. */
  onCommit: (chunk: string) => void;
  /** The names to bias towards: this person's products and machines. */
  names?: Iterable<string>;
  /** Names never dropped for room: the chat's own folder. */
  keep?: Iterable<string>;
  /** Whether the computer the chat is on can run whisper, and how to ask it.
   *  Absent means the browser is the only engine. */
  whisper?: {
    warm: () => void;
    /** `context` is what this dictation has said so far, so a phrase is
     *  heard as the next part of a sentence rather than on its own. */
    send: (pcm: Int16Array, prompt: string, lang: string, context: string, peek?: boolean) => Promise<string>;
    /** The address of its `/talk`, where it has one (`talk: true`): it is
     *  dictated to over that, and `send` is for when that does not open. */
    talk?: () => string;
  };
}

/** A dictation over `/talk` while it runs. */
interface Live { stop: () => void; cancel: () => void }

export function useDictation({ onCommit, names = [], keep = [], whisper, scopeKey = '' }: DictationOptions): Dictation {
  const [needsConsent, setNeedsConsent] = useState(false);
  const [state, setState] = useState<DictateState>('idle');
  const [engine, setEngine] = useState<Engine | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [interim, setInterim] = useState('');
  const [writing, setWriting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [avail, setAvail] = useState<Availability | null>(null);

  const lang = dictateLang();
  const phrases = phrasesFor(names, 100, keep);
  // The handler reads these on an event, long after the render that made them.
  const latest = useRef({ onCommit, phrases, whisper, scopeKey });
  latest.current = { onCommit, phrases, whisper, scopeKey };
  const active = useRef(latest.current);

  const rec = useRef<any>(null);
  const cap = useRef<Capture | null>(null);
  const live = useRef<Live | null>(null);
  /** Set while the person still means it. An engine that ends on its own —
   *  Chromium's does, after a long enough pause — is restarted rather than
   *  treated as a stop, which is what makes a sentence with a thought in the
   *  middle of it survive. */
  const wanted = useRef(false);
  const restarts = useRef<number[]>([]);
  /** Whisper's phrases, answered one at a time and in the order they were
   *  said. `run` is which dictation they belong to: an answer that comes back
   *  after Esc belongs to none and is dropped. */
  const queue = useRef<Promise<void>>(Promise.resolve());
  /** What whisper has written down in this dictation so far, sent with each
   *  next phrase as its lead-in. */
  const heard = useRef('');
  const waiting = useRef(0);
  const run = useRef(0);
  /** A look at the open phrase is on its way to whisper. One at a time, and
   *  never while a finished phrase is waiting: the finished words matter
   *  more than the preview of the next ones. */
  const peeking = useRef(false);

  useEffect(() => {
    let alive = true;
    availability(lang, !!whisper).then((a) => { if (alive) setAvail(a); });
    return () => { alive = false; };
  }, [lang, !!whisper]);

  useEffect(() => { if (whisper) loadCues(); }, [!!whisper]);

  useEffect(() => {
    if (state !== 'listening') return;
    const t = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [state]);

  const finish = useCallback(() => {
    wanted.current = false;
    rec.current = null;
    cap.current = null;
    live.current = null;
    restarts.current = [];
    run.current += 1;
    heard.current = '';
    waiting.current = 0;
    peeking.current = false;
    queue.current = Promise.resolve();
    setWriting(false);
    setInterim('');
    setSeconds(0);
    setState('idle');
  }, []);

  /** One phrase to the computer, behind the ones already on their way. */
  const sendPhrase = useCallback((pcm: Int16Array) => {
    const target = active.current;
    const w = target.whisper;
    if (!w) return;
    const mine = run.current;
    waiting.current += 1;
    setWriting(true);
    queue.current = queue.current
      // Queued, so by the time a phrase is sent every phrase before it has
      // answered and `heard` holds them all.
      .then(async () => {
        if (mine !== run.current) return;
        let lastErr: any = null;
        for (let attempt = 0; attempt < 3; attempt++) {
          if (mine !== run.current) return;
          try {
            const text = await w.send(pcm, promptFor(target.phrases), lang, heard.current.slice(-300));
            if (mine !== run.current) return;
            // The preview of this phrase goes as its own words arrive, in the same
            // render, so the box never shows both or neither.
            setInterim('');
            if (text) {
              heard.current = appendSpeech(heard.current, text);
              target.onCommit(text);
            }
            lastErr = null;
            break;
          } catch (e: any) {
            lastErr = e;
            if (!retryablePhraseError(e) || attempt === 2 || mine !== run.current) break;
            await new Promise((r) => setTimeout(r, 400 * (attempt + 1)));
          }
        }
        if (mine !== run.current) return;
        waiting.current -= 1;
        if (!waiting.current) setWriting(false);
        if (lastErr) {
          setInterim('');
          setError(lastErr?.message ?? t('dictateTheComputerCouldNot'));
        }
      });
  }, [lang]);

  /** The microphone is closing with phrases still to be written down: the one
   *  they stopped in the middle of goes up like the others, and it is not
   *  `idle` until every one of them has answered. */
  const drain = useCallback((c: Capture) => {
    const rest = c.stop();
    if (rest) sendPhrase(rest);
    if (!waiting.current) { finish(); return; }
    setState('thinking');
    const mine = run.current;
    void queue.current.then(() => { if (mine === run.current) finish(); });
  }, [finish, sendPhrase]);

  /** The computer's engine: a phrase goes up each time the speaker pauses and
   *  its words come back while they are saying the next one. */
  const startWhisper = useCallback(async () => {
    const mine = run.current;
    const w = active.current.whisper;
    if (!wanted.current) return;
    if (!w) { setError(t('dictateNoWayToTurn')); finish(); return; }
    setEngine('whisper');
    w.warm();
    const onMicLost = () => {
      if (mine !== run.current || !wanted.current) return;
      wanted.current = false;
      setError(errorText('audio-capture'));
      const c = cap.current;
      cap.current = null;
      if (c) drain(c);
      else finish();
    };
    try {
      const opened = await capture((pcm) => { if (mine === run.current) sendPhrase(pcm); }, onMicLost);
      if (mine !== run.current || !wanted.current) { opened.cancel(); return; }
      cap.current = { ...opened, stop: () => { playCue('stop'); return opened.stop(); } };
    } catch (e: any) {
      if (mine !== run.current) return;
      setError(e?.name === 'NotAllowedError'
        ? errorText('not-allowed')
        : t('dictateNoMicrophoneAnswered'));
      finish();
      return;
    }
    if (!wanted.current) { cap.current.cancel(); finish(); return; }
    playCue('start');
    setState('listening');
  }, [finish, drain, sendPhrase]);

  /** The computer's engine, over `/talk` where it has one: the line is dialled
   *  and the microphone opened side by side, the start sound plays the moment
   *  the microphone is open, and what is said before the line is up goes once
   *  it is. A line that never opens is not a dictation that failed: the same
   *  microphone, and what it has heard, go the `POST /dictate` way. */
  const startComputer = useCallback(async () => {
    const mine = run.current;
    const target = active.current;
    const w = target.whisper;
    const code = talkLang(lang);
    if (!w?.talk || !code || !wanted.current) return startWhisper();
    let url: string;
    try { url = w.talk(); } catch (e: any) { setError(e?.message ?? errorText('')); finish(); return; }

    const reveal = new Reveal();
    let mic: Mic | null = null;
    let words = false;
    let stopped = false;
    /** Cuts the phrases here, once the line was refused. */
    let cut = null as ReturnType<typeof cutter> | null;
    const closeMic = () => { mic?.close(); mic = null; };
    /** The refused line's microphone, as `startWhisper` would have had it. */
    const adopt = (c: Capture) => {
      cap.current = { ...c, stop: () => { playCue('stop'); return c.stop(); } };
    };
    /** What is final goes into the box and leaves the live half in the same
     *  render, or a frame would show it twice. */
    const put = (keep: string, rest: string) => flushSync(() => {
      if (keep) target.onCommit(keep);
      setInterim(rest);
    });

    let line: Line;
    try {
      line = new Line({
        url, lang: code, prompt: promptFor(target.phrases),
        onWords: (w) => { words ||= !!w.text; reveal.hear(w); },
        onEnd: (how) => {
          clearInterval(tick);
          if (how === 'refused') {
            live.current = null;
            setEngine('whisper');
            w.warm();
            cut = cutter((pcm) => { if (mine === run.current) sendPhrase(pcm); });
            for (const block of line.unsent()) cut.push(block);
            const c = cut.from({ close: closeMic });
            if (stopped) drain(c);
            else if (mic) adopt(c);
            return;
          }
          closeMic();
          // Whatever was heard is in the box, whole, the moment the line ends.
          put(reveal.all(), '');
          // What it could not bring back is missing from the end of the box: a
          // text that stops short looks finished to whoever sends it.
          if (how === 'lost') setError(words ? t('dictateTheLastWordsWere') : errorText(''));
          finish();
        },
      });
    } catch { return startWhisper(); }
    setEngine('talk');
    const tick = setInterval(() => {
      const next = reveal.step();
      if (next) put(next.keep, next.rest);
    }, REVEAL_MS);
    const cancel = () => { clearInterval(tick); closeMic(); line.close(); };
    live.current = {
      cancel,
      stop: () => {
        // Nothing was heard yet, so there is nothing to wait for.
        if (!mic) { cancel(); finish(); return; }
        stopped = true;
        playCue('stop');
        closeMic();
        setState('thinking');
        line.end();
      },
    };

    const onMicLost = () => {
      if (mine !== run.current || !wanted.current) return;
      wanted.current = false;
      setError(errorText('audio-capture'));
      if (live.current) {
        const l = live.current;
        live.current = null;
        if (mic) {
          stopped = true;
          playCue('stop');
          closeMic();
          setState('thinking');
          line.end();
        } else {
          l.cancel();
          finish();
        }
        return;
      }
      const c = cap.current;
      cap.current = null;
      if (c) drain(c);
      else { closeMic(); finish(); }
    };

    try {
      const opened = await openMic((block) => (cut ? cut.push(block) : line.feed(block)), false, onMicLost);
      if (mine !== run.current) { opened.close(); return; }
      mic = opened;
    } catch (e: any) {
      if (mine !== run.current) return;
      cancel();
      setError(e?.name === 'NotAllowedError'
        ? errorText('not-allowed')
        : t('dictateNoMicrophoneAnswered'));
      finish();
      return;
    }
    playCue('start');
    if (cut) adopt(cut.from({ close: closeMic }));
    setState('listening');
  }, [lang, finish, drain, sendPhrase, startWhisper]);

  /** Live words with whisper: every LOOK the phrase being spoken goes up as it
   *  stands and comes back as the grey tail in the box. Whisper on the
   *  computer writes a sentence down in a sixth of the time it took to say,
   *  so a look answers well inside the next one. */
  useEffect(() => {
    if (state !== 'listening' || engine !== 'whisper') return;
    let last = { phrase: -1, length: 0 };
    const t = setInterval(() => {
      const c = cap.current;
      const w = active.current.whisper;
      if (!c || !w || peeking.current || waiting.current) return;
      const look = c.peek();
      if (!look) return;
      // Nothing new said since the last look at this phrase.
      if (look.phrase === last.phrase && look.pcm.length - last.length < RATE * 0.3) return;
      last = { phrase: look.phrase, length: look.pcm.length };
      const mine = run.current;
      peeking.current = true;
      w.send(look.pcm, promptFor(active.current.phrases), lang, heard.current.slice(-300), true)
        .then((text) => {
          if (mine !== run.current) return;
          // The phrase ended while this was out: its own answer is coming.
          if (waiting.current || c.phrase() !== look.phrase) return;
          // Empty is also a computer too busy to look: keep the last preview.
          if (text.trim()) setInterim(text.trim());
        })
        .catch(() => { /* a preview that failed is only a late one */ })
        .finally(() => { if (mine === run.current) peeking.current = false; });
    }, LOOK);
    return () => clearInterval(t);
  }, [state, engine, lang]);

  const startSpeech = useCallback(async (local: boolean) => {
    const mine = run.current;
    const target = active.current;
    if (!wanted.current) return;
    const SR = speechClass();
    if (!SR) return startComputer();
    if (local) {
      const a = await availability(lang, !!target.whisper);
      if (mine !== run.current || !wanted.current) return;
      setAvail(a);
      if (a === 'downloadable') {
        setState('installing');
        const ok = await install(lang);
        if (mine !== run.current || !wanted.current) return;
        setAvail(ok ? 'local' : 'cloud');
        if (!wanted.current) { finish(); return; }
        if (!ok) return startSpeech(false);
      } else if (a !== 'local') {
        // This browser has the on-device half of the API but no model for this
        // language. Asking it to process locally anyway is a refusal.
        return startSpeech(false);
      }
    }
    if (!local && !cloudSpeechAllowed()) {
      finish();
      setNeedsConsent(true);
      return;
    }
    const r = new SR();
    r.lang = lang;
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 1;
    if (local) {
      try { r.processLocally = true; } catch { return startSpeech(false); }
      if (r.processLocally !== true) return startSpeech(false);
    }
    // The phrase list is a Chromium extra and refusing it must not cost us the
    // engine, so it is set on its own and the failure is dropped.
    try {
      const Phrase = (window as any).SpeechRecognitionPhrase;
      if (Phrase && active.current.phrases.length) {
        r.phrases = active.current.phrases.map((p: string) => new Phrase(p, 2.0));
      }
    } catch { /* not supported here */ }

    rec.current = r;
    setEngine(local ? 'local' : 'cloud');

    r.onstart = () => { if (mine === run.current && wanted.current) setState('listening'); };
    r.onresult = (e: any) => {
      if (mine !== run.current) return;
      // No samples reach the panel from this engine, so words arriving are
      // the only sign of a voice: each answer is heard as speech.
      hear(0.55 + Math.random() * 0.25);
      let live = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const text = e.results[i][0]?.transcript ?? '';
        if (e.results[i].isFinal) target.onCommit(text);
        else live += text;
      }
      setInterim(live);
    };
    r.onerror = (e: any) => {
      if (mine !== run.current) return;
      const code = e?.error ?? 'unknown';
      if (code === 'aborted' || code === 'no-speech') return;
      if (fallsBackToWhisper(code) && active.current.whisper) {
        // Permanent for this browser, so remember it: Brave would otherwise
        // spend a second failing at the cloud every single time.
        setDictateEngine('computer');
        rec.current = null;
        void startComputer();
        return;
      }
      setError(errorText(code));
      rec.current = null;
      finish();
    };
    r.onend = () => {
      if (mine !== run.current) return;
      setInterim('');
      if (!wanted.current) { finish(); return; }
      if (rec.current !== r) return;
      // Chromium ends a continuous session by itself after a long pause. Start
      // another — unless it is ending immediately and repeatedly, which is a
      // loop and not a pause.
      const now = Date.now();
      restarts.current = [...restarts.current.filter((t) => now - t < 2000), now];
      if (restarts.current.length > 4) {
        setError(t('dictateTheBrowserKeepsDropping'));
        finish();
        return;
      }
      try { r.start(); } catch { finish(); }
    };
    try {
      r.start();
    } catch {
      rec.current = null;
      void startComputer();
    }
  }, [lang, finish, startComputer]);

  const start = useCallback(() => {
    if (state !== 'idle' || wanted.current) return;
    run.current += 1;
    active.current = latest.current;
    setNeedsConsent(false);
    const s = support();
    setError(null);
    setInterim('');
    setSeconds(0);
    if (!s.secure) {
      setError(t('dictateAMicrophoneNeedsA'));
      return;
    }
    wanted.current = true;
    setState('opening');
    const computer = !!active.current.whisper && s.capture;
    if (computer && (dictateEngine() === 'computer' || !s.speech)) void startComputer();
    else if (s.speech) void startSpeech(s.onDevice);
    else void startComputer();
  }, [state, startSpeech, startComputer]);

  const stop = useCallback(() => {
    if (!wanted.current) return;
    wanted.current = false;
    if (rec.current) {
      // `stop` rather than `abort`: it hands back whatever it had not called
      // final yet, which is the last few words of every sentence.
      setState('thinking');
      try { rec.current.stop(); } catch { finish(); }
      setInterim('');
      setSeconds(0);
      return;
    }
    if (live.current) { live.current.stop(); return; }
    const c = cap.current;
    if (!c) { finish(); return; }
    cap.current = null;
    drain(c);
  }, [finish, drain]);

  const cancel = useCallback(() => {
    setNeedsConsent(false);
    wanted.current = false;
    try { rec.current?.abort(); } catch { /* already gone */ }
    live.current?.cancel();
    cap.current?.cancel();
    finish();
  }, [finish]);

  useEffect(() => {
    if (active.current.scopeKey !== scopeKey) { setNeedsConsent(false); stop(); }
  }, [scopeKey, stop]);
  // Leaving a box closes its microphone but lets its final words reach the
  // captured draft. Escape explicitly discards them through cancel instead.
  useEffect(() => stop, [stop]);

  const allowCloud = () => {
    setCloudSpeechAllowed(true);
    if (!cloudSpeechAllowed()) { setNeedsConsent(false); setError(t('cloudSpeechBlocked')); return; }
    start();
  };
  const here = active.current.scopeKey === scopeKey;
  return { state, engine, seconds, interim: here ? interim : '', here,
    locked: here && ((engine === 'talk' && (state === 'listening' || state === 'thinking')) || !!interim),
    writing, error, availability: avail, listens: canListen(!!whisper), needsConsent, allowCloud, start, stop, cancel };
}
