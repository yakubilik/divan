#!/usr/bin/env node
/** A voice call from the panel, against a computer that speaks
 *  docs/PROTOCOL.md, "The call", in the page.
 *
 *     cd web && npm test
 *
 *  Real: `ChatView`'s head and the Machines page with their call buttons, the
 *  call window (`components/Call.tsx`), `lib/call.ts` (the line, the redial,
 *  the speaker that plays by utterance) and `lib/talk.ts`'s frames. Pretended:
 *  the socket, the microphone and the audio context, each of which writes
 *  down what was done to it. The context's clock is the test's: an answer's
 *  pieces are scheduled on it, and what the speaker played is read back off
 *  them, sample by sample. No daemon and no model.
 */
import assert from 'node:assert/strict';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import { chat, host } from './panel-fixture.js';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'call');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<div id="root"></div>', { url: 'http://127.0.0.1:8765/', pretendToBeVisual: true });
const w = dom.window;
for (const name of ['document', 'localStorage', 'sessionStorage', 'Event', 'KeyboardEvent', 'HTMLElement',
  'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame']) globalThis[name] = w[name];
globalThis.window = w;
Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
class FakeResizeObserver { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = w.ResizeObserver = FakeResizeObserver;
w.HTMLElement.prototype.scrollIntoView = () => {};
// The orbs draw on a canvas jsdom has none of; what they look like is not this test's.
w.HTMLCanvasElement.prototype.getContext = () => null;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

/** Everything done to the microphone, the speaker, the audio and the socket, in order. */
let log = [];

// ── the two sounds ──────────────────────────────────────────────────────────
globalThis.Audio = class {
  constructor(src) { this.src = src; }
  play() { log.push(`cue ${this.src}`); return Promise.resolve(); }
};

// ── the audio context: its clock is `clock`, in seconds ─────────────────────
let clock = 0;
/** Every piece of answer the speaker was given, in the order it was given. */
let sources = [];
const OUT_LATENCY = 0.03;
const IN_LATENCY = 0.01;
globalThis.AudioContext = class {
  sampleRate = 48000;
  outputLatency = OUT_LATENCY;
  baseLatency = 0.005;
  destination = { name: 'speaker' };
  audioWorklet = { addModule: async () => { log.push('worklet'); } };
  get currentTime() { return clock; }
  createMediaStreamSource() { return { connect: (to) => { to.listening = true; } }; }
  createBuffer(channels, length, rate) {
    assert.equal(channels, 1);
    assert.equal(rate, 24000, 'the answer is played at 24 kHz');
    const data = new Float32Array(length);
    return { length, sampleRate: rate, getChannelData: () => data };
  }
  createBufferSource() {
    const s = {
      buffer: null, to: null, at: null, stopped: null,
      connect(to) { s.to = to; },
      start(at) { s.at = at; sources.push(s); },
      stop() { if (s.stopped === null) s.stopped = clock; },
    };
    return s;
  }
  resume() { return Promise.resolve(); }
  close() { log.push('audio closed'); return Promise.resolve(); }
};

// ── the microphone ──────────────────────────────────────────────────────────
let tap = null;
let micAt = 0;                  // 48 kHz samples the microphone has handed over
let denied = false;
/** Set, the browser is still asking the person for the microphone, until it resolves. */
let asking = null;
w.navigator.mediaDevices = { getUserMedia: async (asked) => {
  if (asking) await asking.promise;
  if (denied) { const e = new Error('no'); e.name = 'NotAllowedError'; throw e; }
  log.push('mic open');
  assert.deepEqual(asked, { audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } },
    'the browser\'s echo canceller, noise suppression and gain control, all on');
  const track = { stop() { log.push('mic closed'); }, getSettings: () => ({ latency: IN_LATENCY }) };
  return { getTracks: () => [track], getAudioTracks: () => [track] };
} };
globalThis.AudioWorkletNode = class {
  port = { onmessage: null };
  constructor(ctx, name) { assert.equal(name, 'rac-call-tap'); tap = this; micAt = Math.round(clock * 48000); }
  disconnect() { tap = null; }
};
URL.createObjectURL = () => 'blob:tap';
URL.revokeObjectURL = () => {};

/** Time goes by: the microphone hands over what it heard, 128 samples at a
 *  time with where each block begins (`currentFrame`), and the clock moves on.
 *  Then the line's own 20 ms timer gets to run. */
const pass = (ms) => act(async () => {
  const end = clock + ms / 1000;
  while (clock < end - 1e-9) {
    if (tap) {
      tap.port.onmessage?.({ data: { block: new Float32Array(128).fill(0.25), frame: micAt } });
      micAt += 128;
    }
    clock = Math.min(end, clock + 128 / 48000);
  }
  clock = end;
  await new Promise((r) => setTimeout(r, 45));
});
const wait = (ms) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
/** The capture clock of a moment on the output's: the microphone's sample 0
 *  was heard at 0 - IN_LATENCY, and a sound is heard OUT_LATENCY after it is
 *  played. */
const heard = (at) => Math.round((at + OUT_LATENCY + IN_LATENCY) * 1000);

// ── the computer ────────────────────────────────────────────────────────────
let lines = [];
const line = () => lines.at(-1);
globalThis.WebSocket = class {
  readyState = 0;
  binaryType = 'blob';
  control = [];
  frames = [];
  constructor(url) { this.url = url; lines.push(this); log.push('dialled'); }
  open() { return act(async () => { this.readyState = 1; this.onopen?.(); }); }
  send(data) {
    assert.equal(this.readyState, 1, 'nothing is sent on a socket that is not open');
    if (typeof data === 'string') { const m = JSON.parse(data); this.control.push(m); return; }
    // As the daemon reads one (`wire.unpack_up`): u8 1, u32 seq, u32 t_ms, pcm16 little-endian.
    const v = new DataView(data);
    assert.equal(v.getUint8(0), 1);
    assert.equal(data.byteLength, 9 + 640, 'a 20 ms frame of 16 kHz pcm16');
    this.frames.push({ seq: v.getUint32(1), t: v.getUint32(5) });
  }
  say(m) { return act(async () => this.onmessage?.({ data: JSON.stringify(m) })); }
  /** One 20 ms frame of utterance `utt`, its samples `first`, `first + 1`, ... */
  voice(seq, utt, first) {
    const buf = new ArrayBuffer(7 + 480 * 2);
    const v = new DataView(buf);
    v.setUint8(0, 2); v.setUint32(1, seq); v.setUint16(5, utt);
    for (let i = 0; i < 480; i++) v.setInt16(7 + i * 2, first + i, true);
    return act(async () => this.onmessage?.({ data: buf }));
  }
  hang(code = 1006) { return act(async () => { this.readyState = 3; this.onclose?.({ code }); }); }
  close() { if (this.readyState !== 3) log.push('socket closed'); this.readyState = 3; }
  sent(t) { return this.control.filter((m) => m.t === t); }
};

/** Utterance `utt`, `frames` frames of it from frame `from`: its sample i is
 *  `(utt - 1) * SPAN + i`, so what the speaker played can be read back. Each
 *  utterance here is shorter than SPAN samples, and nine of them fit a pcm16. */
const SPAN = 3200;
let downSeq = 0;
async function speak(utt, frames, from = 0) {
  for (let f = from; f < from + frames; f++) await line().voice(++downSeq, utt, (utt - 1) * SPAN + f * 480);
}
/** What the speaker played of `utt`, in order: each piece as far as it got before it was stopped. */
function played(utt) {
  const out = [];
  for (const s of [...sources].sort((a, b) => a.at - b.at)) {
    const data = s.buffer.getChannelData(0);
    const n = s.stopped === null ? data.length
      : Math.max(0, Math.min(data.length, Math.floor((s.stopped - s.at) * 24000)));
    for (let i = 0; i < n; i++) {
      const v = Math.round(data[i] * 32768);
      if (Math.floor(v / SPAN) + 1 === utt) out.push(v % SPAN);
    }
  }
  return out;
}
/** Times on the clock, to the microsecond: sums of seconds are not exact. */
const near = (a, b, what) => assert(Math.abs(a - b) < 1e-6, `${what ?? 'time'}: ${a} is not ${b}`);
const upTo = (n) => Array.from({ length: n }, (_, i) => i);
const ofUtt = (utt) => sources.filter((s) => Math.floor(Math.round(s.buffer.getChannelData(0)[0] * 32768) / SPAN) + 1 === utt);

await build({
  stdin: { resolveDir: web, loader: 'tsx', contents: `
    export { ChatView } from './src/components/ChatView';
    export { CallWindow } from './src/components/Call';
    export { Machine } from './src/screens/Machine';
    export { useFleet } from './src/lib/fleet';
    export { useCall } from './src/lib/call';
    export { merge, entries } from './src/lib/divan';
    export { setDictateLang, listener } from './src/lib/dictate';` },
  outfile: join(out, 'bundle.mjs'), bundle: true, platform: 'node', format: 'esm', jsx: 'automatic',
  external: ['react', 'react/*', 'react-dom', 'react-dom/*', 'zustand', 'zustand/*'],
  loader: { '.png': 'dataurl', '.svg': 'dataurl', '.css': 'empty', '.mp3': 'dataurl' },
  define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
});
const { ChatView, CallWindow, Machine, useFleet, useCall, merge, entries, setDictateLang, listener } =
  await import(pathToFileURL(join(out, 'bundle.mjs')).href);
const { act, createElement: h, useState } = await import('react');
const { createRoot } = await import('react-dom/client');

/** A Mac that holds the chats and takes calls; a Windows box beside it that
 *  takes calls too; one whose calls are off, one that never said, and one
 *  reached through the first one's gateway. */
const computer = (name, talk, patch = {}) => {
  const slot = host();
  slot.cfg = { ...slot.cfg, name, ...patch };
  slot.info = { ...slot.info, name, os: 'Darwin', transcription: true };
  if (talk !== undefined) slot.info.talk = talk;
  return slot;
};
const studio = computer('studio', true);
const win = computer('win', true);
win.info.os = 'Windows';
win.chats = [chat({ id: 'w1', title: 'Printer driver' })];
const quiet = computer('quiet', false);
const older = computer('older', undefined);
const far = computer('far', true, { via: 'p1' });
const asleep = { ...computer('asleep', true), status: 'offline' };
const fleet = { studio, win, quiet, older, far, asleep };
const order = Object.keys(fleet);
await act(async () => useFleet.setState({ focus: 'studio', hosts: fleet, order, ready: true }));

/** The panel as far as a call needs it: the chat open in the middle, the
 *  Machines page, and the call window over both. `open` moves the middle. */
let opened = [];
let showChat = null;
function Panel() {
  const [shown, setShown] = useState({ hostKey: 'studio', chatId: 'c1' });
  showChat = setShown;
  const slot = useFleet((s) => s.hosts[shown.hostKey]);
  const c = slot?.chats.find((x) => x.id === shown.chatId) ?? chat();
  const view = merge(entries(fleet, order, {}), 1_790_600_000);
  return h('div', null,
    h('div', { 'data-middle': shown.chatId }, h(ChatView, {
      chat: c, hostKey: shown.hostKey, log: { items: [], busy: false, pending: [], firstSeq: 1 }, sending: false,
      groups: [], groupName: null, accountLabel: null, accountUsage: null, liveTokens: null,
      onSend: async () => {}, onUpload: async () => ({}), onInterrupt() {}, onRespond() {},
      onEdit() {}, onUpdate() {}, onDelete() {}, onPopOut() {},
    })),
    h('div', { 'data-page': 'machines' }, h(Machine, {
      view: 'machines', fleet: view, onView() {}, onOpenChat() {}, onNewChat() {}, onNewChatIn() {}, onPeek() {},
    })),
    h(CallWindow, { onOpenChat: (hostKey, chatId, requestId) => {
      opened.push([hostKey, chatId, requestId]);
      setShown({ hostKey, chatId });
    } }),
  );
}

const root = createRoot(document.getElementById('root'));
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];
const windowText = () => $('[data-call-window]')?.textContent ?? '';
const press = (el) => act(async () => { assert(el, 'a button to press'); el.click(); });
const button = (scope, text) => [...(scope ?? document).querySelectorAll('button')].find((b) => b.textContent.trim() === text);
const phase = () => $('[data-call-window]')?.getAttribute('data-call-phase');
/** Until the microphone, the audio and the socket are up (they are awaited). */
const dialled = async (n) => { for (let i = 0; i < 50 && lines.length < n; i++) await wait(5); assert.equal(lines.length, n); };
const ready = (m = {}) => line().say({ t: 'ready', call: 'k1', codec: 'pcm16', up_rate: 16000, down_rate: 24000,
  frame_ms: 20, lang: 'tr', resumed: false, v: 1, ...m });

try {
  await act(async () => root.render(h(Panel)));

  console.log('── a call button only where host.status says talk: true');
  for (const [hostKey, want] of [
    ['studio', ['Call studio']],
    ['win', ['Call win']],
    ['far', ['Call far']],
    ['quiet', []],
    ['older', []],
    ['asleep', []],
  ]) {
    await act(async () => useFleet.setState({ focus: hostKey }));
    const generals = $$('[data-page="machines"] [data-call-button="general"]');
    assert.deepEqual(generals.map((b) => b.getAttribute('aria-label')), want,
      `focused computer ${hostKey} shows general call button only when connected and talk is true`);
  }
  await act(async () => useFleet.setState({ focus: 'studio' }));
  assert.equal($$('[data-middle] [data-call-button="chat"]').length, 1, 'a chat on a computer that takes calls has one');
  for (const [hostKey, talk] of [['quiet', false], ['older', undefined]]) {
    await act(async () => useFleet.setState((s) => ({ hosts: { ...s.hosts, [hostKey]: { ...s.hosts[hostKey], chats: [chat()] } } })));
    await act(async () => showChat({ hostKey, chatId: 'c1' }));
    assert.equal($$('[data-middle] [data-call-button]').length, 0, `no button in a chat on a computer whose talk is ${talk}`);
  }

  console.log('── a chat\'s call: kind chat, that chat, dialled to its own computer');
  // The dictation would be heard on the Mac (`listener`); the call is the chat's own computer's.
  assert.equal(listener(fleet, 'win'), 'studio');
  await act(async () => showChat({ hostKey: 'win', chatId: 'w1' }));
  await press($('[data-middle] [data-call-button="chat"]'));
  await dialled(1);
  assert.deepEqual(log, ['mic open', 'worklet', 'cue /sounds/enter_voice_mode.mp3', 'dialled'],
    'the microphone first, the start sound once it is open, then the line');
  assert.equal(line().url, `ws://127.0.0.1:8765/talk?token=${'x'.repeat(32)}`);
  assert.equal(line().binaryType, 'arraybuffer');
  assert.equal(phase(), 'connecting');
  await line().open();
  assert.deepEqual(line().control, [{ t: 'hello', v: 1, kind: 'chat', chat_id: 'w1', lang: 'tr', codecs: ['pcm16'] }],
    'kind chat with the chat\'s id; the dictation language (Turkish unless Preferences says otherwise); pcm16');
  assert.match(windowText(), /Call about Printer driver/);
  assert.match(windowText(), /win · 0:0\d/);

  console.log('── the microphone goes up after `ready`, numbered and on the capture clock');
  await pass(100);
  assert.equal(line().frames.length, 0, 'nothing before the computer is ready for it');
  await line().say({ t: 'preparing' });
  assert.equal(phase(), 'preparing');
  assert.match(windowText(), /Waking the voice on the computer/);
  await ready();
  assert.equal(phase(), 'listening');
  await pass(200);
  let f = line().frames;
  assert(f.length >= 9, `about ten frames in 200 ms, got ${f.length}`);
  assert.deepEqual(f.map((x) => x.seq), upTo(f.length).map((i) => i + 1), 'numbered from 1 with no gap');
  for (let i = 1; i < f.length; i++) assert.equal(f[i].t - f[i - 1].t, 20, 'each 20 ms after the one before');
  assert(f[0].t >= 100, `the clock ran from the microphone's first sample, not from ready: ${f[0].t}`);

  console.log('── mute: nothing goes up; the clock goes on');
  await press(button($('[data-call-window]'), 'Mute'));
  const before = line().frames.length;
  await pass(100);
  assert.equal(line().frames.length, before, 'not a frame while muted');
  await press(button($('[data-call-window]'), 'Unmute'));
  await pass(60);
  f = line().frames;
  assert.equal(f[before].seq, f[before - 1].seq + 1, 'the numbers go on');
  assert(f[before].t - f[before - 1].t >= 100, 'and the clock shows the muted time');

  console.log('── state and captions, both sides');
  await line().say({ t: 'state', s: 'hearing' });
  assert.equal(phase(), 'hearing');
  assert.match(windowText(), /Hearing you/);
  await line().say({ t: 'caption', who: 'you', text: 'what is the printer' });
  await line().say({ t: 'caption', who: 'you', text: 'What is the printer chat doing?', final: true });
  await line().say({ t: 'state', s: 'thinking' });
  assert.match(windowText(), /Thinking/);
  await line().say({ t: 'caption', who: 'divan', text: 'It is still installing.' });
  const said = $$('[data-call-lines] [data-who]').map((d) => [d.getAttribute('data-who'), d.textContent]);
  assert.deepEqual(said, [['you', 'What is the printer chat doing?'], ['divan', 'It is still installing.']],
    'a caption still being heard is replaced by the next; each side on its own line');

  console.log('── an answer starts once 40 ms of it are here');
  const eos = f.at(-1).t;
  await line().say({ t: 'utt', utt: 1, eos_t: eos });
  await line().say({ t: 'state', s: 'speaking' });
  await speak(1, 1);
  assert.equal(sources.length, 0, '20 ms is not enough to start on');
  const t1 = clock;
  await speak(1, 1, 1);
  assert.equal(sources.length, 2, '40 ms is: two pieces');
  near(sources[0].at, t1 + 0.01);
  near(sources[1].at, t1 + 0.03, 'back to back');
  assert.equal(sources[0].to.name, 'speaker');
  assert.equal(line().sent('first').length, 0, 'the first sound is told when it is heard, not when it is scheduled');
  await pass(20);
  assert.deepEqual(line().sent('first'), [{ t: 'first', utt: 1, ms: heard(t1 + 0.01) - eos, t_ms: heard(t1 + 0.01) }],
    'first: the utterance, and the time from the caller\'s last word to the sound, on the capture clock');
  await speak(1, 2, 2);
  await line().say({ t: 'utt_end', utt: 1, cut: false });
  await line().say({ t: 'state', s: 'listening' });
  assert.equal(phase(), 'speaking', 'the computer is done before the speaker is');
  assert.equal(line().sent('played').length, 0);
  await pass(200);
  assert.deepEqual(played(1), upTo(4 * 480), 'every sample, once, in order');
  assert.deepEqual(line().sent('played'), [{ t: 'played', utt: 1, t_ms: heard(t1 + 0.01 + 0.08) }],
    'played: when its last sample reached the speaker, on the capture clock');
  assert.equal(phase(), 'listening');
  assert.equal(line().sent('first').length, 1);

  console.log('── an utterance shorter than 40 ms starts once utt_end has come');
  await line().say({ t: 'utt', utt: 2, eos_t: null });
  await speak(2, 1);
  assert.equal(ofUtt(2).length, 0);
  const t2 = clock;
  await line().say({ t: 'utt_end', utt: 2, cut: false });
  assert.equal(ofUtt(2).length, 1);
  near(ofUtt(2)[0].at, t2 + 0.01);
  await pass(60);
  assert.deepEqual(played(2), upTo(480));
  assert.equal(line().sent('first').length, 1, 'no first for one that answers nothing (eos_t null)');
  assert.deepEqual(line().sent('played').at(-1), { t: 'played', utt: 2, t_ms: heard(t2 + 0.01 + 0.02) });

  console.log('── hold stops it and keeps it; resume plays on from there');
  await line().say({ t: 'utt', utt: 3, eos_t: null });
  const t3 = clock;
  await speak(3, 6);
  assert.equal(ofUtt(3).length, 6, 'scheduled ahead of the speaker');
  await pass(65);
  await line().say({ t: 'hold', utt: 3 });
  const stopped = ofUtt(3).filter((s) => s.stopped !== null);
  assert.equal(stopped.length, 4, 'what had not been heard is taken back from the speaker');
  assert.deepEqual(played(3), upTo(Math.floor((clock - (t3 + 0.05)) * 24000) + 960), 'played up to the hold, and no further');
  const atHold = played(3).length;
  await pass(300);
  assert.equal(played(3).length, atHold, 'nothing more while held');
  assert.equal(line().sent('played').filter((m) => m.utt === 3).length, 0);
  const t3b = clock;
  await line().say({ t: 'resume', utt: 3 });
  const again = ofUtt(3).filter((s) => s.at >= t3b);
  near(again[0].at, t3b + 0.01);
  assert.equal(Math.round(again[0].buffer.getChannelData(0)[0] * 32768) % SPAN, atHold, 'from the very sample it stopped at');
  await line().say({ t: 'utt_end', utt: 3, cut: false });
  await pass(300);
  assert.deepEqual(played(3), upTo(6 * 480), 'the whole utterance once, nothing twice, nothing lost');
  assert.equal(line().sent('played').filter((m) => m.utt === 3).length, 1);

  console.log('── flush drops everything up to and including its utterance, and it is never played');
  await line().say({ t: 'utt', utt: 4, eos_t: null });
  await speak(4, 5);
  await line().say({ t: 'utt', utt: 5, eos_t: null });
  await speak(5, 3);
  await line().say({ t: 'utt_end', utt: 5, cut: false });
  assert.equal(ofUtt(5).length, 0, 'the next waits for the one before it to end');
  await pass(30);
  await line().say({ t: 'hold', utt: 4 });
  await pass(100);
  const t4 = clock;
  const given = sources.length;
  const heard4 = played(4).length;
  assert(heard4 > 0 && heard4 < 5 * 480, 'some of it was heard before the hold');
  await line().say({ t: 'flush', utt: 4 });
  near(ofUtt(5)[0].at, t4 + 0.01, 'the one after it is not dropped, and plays now');
  await speak(4, 1, 5);
  await line().say({ t: 'utt_end', utt: 4, cut: true });
  await pass(200);
  assert.equal(ofUtt(4).filter((s) => sources.indexOf(s) >= given).length, 0,
    'none of it is played after the flush, nor frames of it that come late');
  assert.equal(played(4).length, heard4);
  assert.deepEqual(played(5), upTo(3 * 480));
  assert.deepEqual(line().sent('played').map((m) => m.utt), [1, 2, 3, 5], 'played is never sent for a flushed utterance');

  // Held, two buffered, the first flushed: the second plays. A flush of one
  // not here (older than everything, or not yet come) drops everything.
  await line().say({ t: 'hold', utt: 5 });
  await line().say({ t: 'utt', utt: 6, eos_t: null });
  await speak(6, 3);
  await line().say({ t: 'utt_end', utt: 6, cut: false });
  await line().say({ t: 'utt', utt: 7, eos_t: null });
  await speak(7, 3);
  await pass(40);
  assert.equal(ofUtt(6).length + ofUtt(7).length, 0, 'nothing plays while held');
  await line().say({ t: 'flush', utt: 6 });
  assert.equal(ofUtt(7).length, 3, 'the hold is over with the flush, and the next one plays');
  await line().say({ t: 'flush', utt: 9 });
  await line().say({ t: 'utt_end', utt: 7, cut: true });
  await pass(200);
  assert(played(7).length < 3 * 480, 'all of it dropped');
  // One the computer says it cut, with no flush before it: what came of it is
  // not reported as played to its end.
  await line().say({ t: 'utt', utt: 8, eos_t: null });
  await speak(8, 3);
  await line().say({ t: 'utt_end', utt: 8, cut: true });
  await pass(200);
  assert.deepEqual(line().sent('played').map((m) => m.utt), [1, 2, 3, 5]);

  console.log('── pending: the whole proposal, and yes and no that name it');
  const command = 'git push origin main && rm -rf ./dist/old-builds && npm run deploy -- --prod --region eu-central-1 '
    + '--no-cache --notify release-channel && echo done';
  await line().say({ t: 'pending', verb: 'approve', title: 'Printer driver', text: command, chat_id: 'w1', id: 'p1' });
  const card = $('[data-call-pending="p1"]');
  assert(card, 'drawn');
  assert.equal($('[data-call-pending-text]').textContent, command, 'in full, as it was read out');
  assert.match(card.textContent, /Allow in Printer driver/);
  assert.match(card.textContent, /Say yes or no, or press\./);
  await press(button(card, 'Yes, do it'));
  await press(button(card, 'No'));
  assert.deepEqual(line().sent('confirm'), [{ t: 'confirm', yes: true, id: 'p1' }, { t: 'confirm', yes: false, id: 'p1' }]);
  await line().say({ t: 'pending', verb: 'stop', title: 'Printer driver', text: '', chat_id: 'w1', id: 'p2' });
  assert.match($('[data-call-pending="p2"]').textContent, /Stop Printer driver/);
  await line().say({ t: 'pending', verb: null });
  assert.equal($('[data-call-pending]'), null, 'verb null: nothing is pending any more');

  console.log('── open: to that chat, and its approval; the call goes on');
  await act(async () => useFleet.setState((s) => ({ hosts: { ...s.hosts, win: { ...s.hosts.win,
    chats: [...s.hosts.win.chats, chat({ id: 'w2', title: 'Disk cleanup' })] } } })));
  await line().say({ t: 'open', chat_id: 'w2', request_id: 'r9' });
  assert.deepEqual(opened, [['win', 'w2', 'r9']]);
  assert.equal($('[data-middle]').getAttribute('data-middle'), 'w2');
  assert.match($('[data-middle]').textContent, /Disk cleanup/);
  assert.match(windowText(), /cannot be answered by voice/);
  assert.notEqual(phase(), 'ended');

  console.log('── a socket that closes without bye is dialled again with resume; the microphone stays open');
  const sent = line().frames.length;
  const lastSeq = line().frames.at(-1).seq;
  const lastT = line().frames.at(-1).t;
  log = [];
  await line().hang(1006);
  assert.equal(phase(), 'reconnecting');
  assert.match(windowText(), /Reconnecting/);
  await pass(100);
  assert.equal(lines.length, 1, 'not at once');
  await wait(600);
  assert.equal(lines.length, 2, 'dialled again');
  assert(!log.includes('mic closed') && !log.includes('audio closed'), 'the microphone was never closed');
  assert.equal(line().url, lines[0].url);
  await line().open();
  assert.deepEqual(line().control[0], { t: 'hello', v: 1, kind: 'chat', chat_id: 'w1', lang: 'tr', codecs: ['pcm16'], resume: 'k1' });
  await pass(60);
  assert.equal(line().frames.length, 0, 'nothing before the computer is ready again');
  assert.equal(lines[0].frames.length, sent);
  await ready({ resumed: true });
  await pass(100);
  assert.equal(line().frames[0].seq, lastSeq + 1, 'the numbers go on');
  assert(line().frames[0].t > lastT + 100, 'and the clock went on meanwhile');

  console.log('── hang up: bye, and everything closed');
  log = [];
  await press(button($('[data-call-window]'), 'Hang up'));
  assert.deepEqual(line().control.slice(-2).map((m) => m.t), ['stats', 'bye']);
  assert.equal(line().sent('stats')[0].turns, 1);
  assert.deepEqual(log, ['mic closed', 'audio closed', 'socket closed', 'cue /sounds/exit_voice_mode.mp3']);
  assert.equal(phase(), 'ended');
  assert.match(windowText(), /Call ended/);
  assert.match(windowText(), /end of speech to first sound: \d+ ms median over 1 answers/);
  await wait(700);
  assert.equal(lines.length, 2, 'a call hung up is not dialled again');
  await press(button($('[data-call-window]'), 'Close'));
  assert.equal($('[data-call-window]'), null);

  console.log('── a computer\'s call from the Machines page: kind general, the dictation language');
  await act(async () => setDictateLang('en-GB'));
  await act(async () => useFleet.setState({ focus: 'studio', hosts: { ...fleet } }));
  await press($$('[data-page="machines"] [data-call-button="general"]')[0]);
  await dialled(3);
  await line().open();
  assert.deepEqual(line().control[0], { t: 'hello', v: 1, kind: 'general', lang: 'en', codecs: ['pcm16'] });
  assert.match(windowText(), /^Call/);
  assert($$('[data-call-button]').every((b) => b.disabled), 'one call at a time');
  await ready();
  await line().say({ t: 'bye', reason: 'bye' });
  assert.equal(phase(), 'ended', 'the caller said goodbye: over');
  await wait(600);
  assert.equal(lines.length, 3, 'and not dialled again');
  await press(button($('[data-call-window]'), 'Call again'));
  await dialled(4);
  await line().open();
  assert.equal(line().control[0].kind, 'general');
  assert.equal(line().control[0].resume, undefined, 'a new call, not the old one taken up');
  await line().hang(4401);
  assert.equal(phase(), 'ended', 'a browser no longer paired is not dialled again');
  assert.match(windowText(), /no longer paired/);
  await press(button($('[data-call-window]'), 'Close'));

  console.log('── through the gateway, to the computer behind it');
  await act(async () => useFleet.setState({ focus: 'far' }));
  await press($$('[data-page="machines"] [data-call-button="general"]')[0]);
  await dialled(5);
  assert.equal(line().url, `ws://127.0.0.1:8765/peer/p1/talk?token=${'x'.repeat(32)}`);
  await line().open();
  await line().say({ t: 'error', message: 'calls are switched off on this computer' });
  assert.equal(phase(), 'ended');
  assert.match(windowText(), /calls are switched off on this computer/);
  await press(button($('[data-call-window]'), 'Close'));

  for (const how of ['Hang up', 'Close']) {
    console.log(`── ${how} while the browser still asks for the microphone: let go once given, no sound, no call`);
    log = [];
    asking = Promise.withResolvers();
    await press($$('[data-page="machines"] [data-call-button="general"]')[0]);
    await wait(20);
    assert.equal(phase(), 'connecting');
    if (how === 'Hang up') {
      await press(button($('[data-call-window]'), 'Hang up'));
      assert.equal(phase(), 'ended');
    } else {
      await press(button($('[data-call-window]'), 'Hang up'));
      await press(button($('[data-call-window]'), 'Close'));
      assert.equal($('[data-call-window]'), null);
    }
    await act(async () => { asking.resolve(); asking = null; });
    await pass(100);
    assert.deepEqual(log, ['mic open', 'worklet', 'mic closed', 'audio closed'],
      'the microphone, given after the hang-up, is closed at once: no start sound, no stop sound, no socket');
    assert.equal(lines.length, 5, 'not dialled');
    assert.equal(tap, null, 'nothing listens to the microphone');
    if (how === 'Hang up') await press(button($('[data-call-window]'), 'Close'));
    assert.equal(useCall.getState().call, null);
  }

  console.log('── a microphone that is not allowed places no call');
  denied = true;
  await press($$('[data-page="machines"] [data-call-button="general"]')[0]);
  await wait(20);
  assert.equal(lines.length, 5, 'not dialled');
  assert.match(windowText(), /The microphone is not allowed/);
  await press(button($('[data-call-window]'), 'Close'));
  assert.equal(useCall.getState().call, null);

  console.log('── a false barge-in returns to speaking on resume, and to listening once finished');
  denied = false;
  sources = [];
  await act(async () => useFleet.setState({ focus: 'studio' }));
  await press($$('[data-page="machines"] [data-call-button="general"]')[0]);
  await dialled(6);
  await line().open();
  await ready();
  await line().say({ t: 'utt', utt: 1, eos_t: null });
  await line().say({ t: 'state', s: 'speaking' });
  await speak(1, 5);
  assert.equal(phase(), 'speaking');
  await pass(30);
  await line().say({ t: 'state', s: 'hearing' });
  await line().say({ t: 'hold', utt: 1 });
  assert.equal(phase(), 'hearing');
  await line().say({ t: 'state', s: 'thinking' });
  assert.equal(phase(), 'thinking');
  await line().say({ t: 'state', s: 'listening' });
  await line().say({ t: 'resume', utt: 1 });
  assert.equal(phase(), 'speaking', 'resumed playback shows speaking again');
  await line().say({ t: 'utt_end', utt: 1, cut: false });
  await pass(200);
  assert.equal(phase(), 'listening', 'returns to the server state once audio ends');

  console.log('── after a line breaks during an answer (playing or held), later answers play in full');
  await line().say({ t: 'utt', utt: 2, eos_t: 200 });
  await line().say({ t: 'state', s: 'speaking' });
  await speak(2, 3);
  await line().hang(1006);
  assert.equal(phase(), 'reconnecting');
  await wait(600);
  assert.equal(lines.length, 7);
  await line().open();
  await ready({ resumed: true });
  await pass(200);
  assert.equal(line().sent('played').length, 0, 'truncated utterance is not reported played');
  assert.equal(phase(), 'listening');
  await line().say({ t: 'utt', utt: 3, eos_t: 400 });
  await speak(3, 3);
  await line().say({ t: 'utt_end', utt: 3, cut: false });
  await pass(200);
  assert.deepEqual(played(3), upTo(3 * 480), 'later answer plays in full after mid-answer break');
  assert.equal(line().sent('first').at(-1)?.utt, 3);
  assert.deepEqual(line().sent('played').map((m) => m.utt), [3]);

  await line().say({ t: 'utt', utt: 4, eos_t: null });
  await speak(4, 4);
  await pass(25);
  await line().say({ t: 'hold', utt: 4 });
  const heardBeforeDrop = played(4).length;
  await line().hang(1006);
  await wait(950);
  assert.equal(lines.length, 8);
  await line().open();
  await ready({ resumed: true });
  await pass(100);
  assert.equal(played(4).length, heardBeforeDrop, 'held utterance from broken socket is not replayed');
  await line().say({ t: 'utt', utt: 5, eos_t: 600 });
  await speak(5, 2);
  await line().say({ t: 'utt_end', utt: 5, cut: false });
  await pass(200);
  assert.deepEqual(played(5), upTo(2 * 480), 'later answer plays after held break without waiting for resume');
  assert.deepEqual(line().sent('played').map((m) => m.utt), [5]);
  await press(button($('[data-call-window]'), 'Hang up'));
  await press(button($('[data-call-window]'), 'Close'));

  console.log('\nall good');
} finally {
  await act(async () => root.unmount());
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
process.exit(0);
