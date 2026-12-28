#!/usr/bin/env node
/** The panel dictating over `/talk`: the chat's own box and microphone button,
 *  with a computer on the other end that speaks docs/PROTOCOL.md, "Dictation".
 *
 *     cd web && npm test
 *
 *  Real: `ChatComposer`, `Mic`, `lib/dictate`, `lib/talk`, `lib/dictation`.
 *  Pretended: the socket, the microphone and the speaker, each of which writes
 *  down what was done to it, in one list, so the order is checked too. No
 *  daemon and no model.
 */
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import { chat, host } from './panel-fixture.js';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'dictate-talk');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<div id="root"></div>', { url: 'http://127.0.0.1:8765/', pretendToBeVisual: true });
const w = dom.window;
for (const name of ['document', 'localStorage', 'sessionStorage', 'Event', 'KeyboardEvent', 'HTMLElement']) globalThis[name] = w[name];
globalThis.window = w;
Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

/** Everything done to the microphone, the speaker and the computer, in order. */
let log = [];

// ── the speaker ─────────────────────────────────────────────────────────────
globalThis.Audio = class {
  constructor(src) { this.src = src; }
  play() { log.push(`cue ${this.src}`); return Promise.resolve(); }
};

// ── the microphone ──────────────────────────────────────────────────────────
let node;
w.navigator.mediaDevices = { getUserMedia: async () => {
  log.push('mic open');
  return { getTracks: () => [{ stop() { log.push('mic closed'); } }] };
} };
globalThis.AudioContext = class {
  sampleRate = 16000;
  audioWorklet = { addModule: async () => {} };
  createMediaStreamSource() { return { connect() {} }; }
  close() { return Promise.resolve(); }
  resume() { return Promise.resolve(); }
};
globalThis.AudioWorkletNode = class { port = {}; constructor() { node = this; } disconnect() {} };
URL.createObjectURL = () => 'blob:tap';
URL.revokeObjectURL = () => {};

/** A sample that says which one it is, so a frame lost, doubled or out of
 *  place is a wrong number. Handed over as the worklet does, 128 at a time. */
let said = 0;
const sample = (i) => ((i % 2000) - 1000) * 16;      // loud enough to be speech to `Phrases`
const speak = (blocks) => act(async () => {
  for (let b = 0; b < blocks; b++) {
    const data = Float32Array.from({ length: 128 }, (_, i) => {
      const v = sample(said + i);
      return v < 0 ? v / 0x8000 : (v + 0.25) / 0x7fff;    // the quarter: a float that rounds under v is v - 1
    });
    said += 128;
    node.port.onmessage?.({ data });
  }
});

// ── the computer ────────────────────────────────────────────────────────────
let line;
globalThis.WebSocket = class {
  readyState = 0;
  control = [];
  frames = [];
  constructor(url) { this.url = url; line = this; log.push('dialled'); }
  open() { this.readyState = 1; this.onopen(); }
  send(data) {
    assert.equal(this.readyState, 1, 'nothing is sent on a socket that is not open');
    if (typeof data === 'string') { const m = JSON.parse(data); this.control.push(m); log.push(`sent ${m.t}`); return; }
    // As the daemon reads one (`wire.unpack_up`): u8 1, u32 seq, u32 t_ms, pcm16 little-endian.
    const v = new DataView(data);
    assert.equal(v.getUint8(0), 1);
    const pcm = Array.from({ length: (data.byteLength - 9) / 2 }, (_, i) => v.getInt16(9 + i * 2, true));
    this.frames.push({ seq: v.getUint32(1), t: v.getUint32(5), pcm });
  }
  say(m) { return act(async () => this.onmessage({ data: JSON.stringify(m) })); }
  hang(code = 1000) { return act(async () => { this.readyState = 3; this.onclose?.({ code }); }); }
  close() { this.readyState = 3; }
};
const words = (n, text, final = false) => line.say({ t: 'words', n, text, final });

const posts = [];
globalThis.fetch = async (url, options) => {
  if (url.includes('/dictate/warm')) return { ok: true };
  assert(url.includes('/dictate?'), `an unexpected request: ${url}`);
  posts.push({ url: new URL(url), pcm: new Int16Array(options.body) });
  return { ok: true, status: 200, json: async () => ({ text: 'Written the other way.' }) };
};

await build({
  stdin: { resolveDir: web, loader: 'tsx', contents: `
    export { ChatComposer } from './src/components/ChatComposer';
    export { useFleet } from './src/lib/fleet';
    export { useDrafts, draftKey, draftText } from './src/lib/drafts';
    export { dictateTalk } from './src/lib/actions';` },
  outfile: join(out, 'bundle.mjs'), bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
  define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
});
const { ChatComposer, useFleet, useDrafts, draftKey, draftText, dictateTalk } = await import(pathToFileURL(join(out, 'bundle.mjs')).href);
const { act, createElement: h } = await import('react');
const { createRoot } = await import('react-dom/client');

const computer = (talk) => {
  const slot = host();
  Object.assign(slot.info, { os: 'Darwin', transcription: true, talk });
  return slot;
};
const paired = (hosts) => act(async () => useFleet.setState({ focus: 'studio', hosts, ready: true }));
const key = draftKey('studio', 'c1');
const draft = () => draftText(useDrafts.getState(), key);
const root = createRoot(document.getElementById('root'));
const field = () => document.querySelector('textarea');
const mic = () => document.querySelector('button[aria-label="Dictate"], button[aria-label="Stop dictating"]');
const tap = () => act(async () => mic().click());
const wait = (ms) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });

/** Everything the box has shown, each time it changed. */
let shown = [];
const value = Object.getOwnPropertyDescriptor(w.HTMLTextAreaElement.prototype, 'value');
Object.defineProperty(w.HTMLTextAreaElement.prototype, 'value', { ...value, set(v) {
  value.set.call(this, v);
  if (shown.at(-1) !== v) shown.push(v);
} });
const until = async (text) => {
  for (let i = 0; i < 100 && field().value !== text; i++) await wait(20);
  assert.equal(field().value, text);
};
const reset = async (typed) => {
  log = []; said = 0; posts.length = 0;
  await act(async () => useDrafts.getState().setText(key, typed));
  shown = [typed];
};

try {
  await paired({ studio: computer(true) });
  const sent = [];
  const show = (c) => act(async () => root.render(h(ChatComposer, {
    chat: c, hostKey: 'studio', busy: false, sending: false, onSend: async (text) => { sent.push(text); }, onInterrupt() {},
  })));
  await show(chat());

  console.log('── a tap: the microphone, its sound, and the line');
  await reset('Please');
  await tap();
  assert.deepEqual(log, ['dialled', 'mic open', 'cue /sounds/enter_voice_mode.mp3'],
    'the start sound plays as the microphone opens, with the socket still on its way');
  assert.equal(mic().getAttribute('aria-pressed'), 'true');
  for (const f of ['enter_voice_mode.mp3', 'exit_voice_mode.mp3']) {
    assert(readFileSync(join(web, 'public/sounds', f)).equals(readFileSync(join(web, '../app/assets/sounds', f))), `${f} is the phone's`);
  }
  assert.equal(line.url, `ws://127.0.0.1:8765/talk?token=${'x'.repeat(32)}`);
  await act(async () => line.open());
  const { prompt, ...hello } = line.control[0];
  assert.deepEqual(hello, { t: 'hello', v: 1, mode: 'dictate', lang: 'tr', codecs: ['pcm16'] });
  assert.match(prompt, /^studio, hush, quire, commit, /, 'the names it expects are the ones POST /dictate is given');

  console.log('── what is heard before `ready` is sent once it comes, in order');
  await speak(13);                                    // 1664 samples: five frames, and 64 over
  assert.equal(line.frames.length, 0, 'no audio before the computer is ready for it');
  await line.say({ t: 'ready', mode: 'dictate', codec: 'pcm16', up_rate: 16000, frame_ms: 20, lang: 'tr', v: 1 });
  assert.equal(line.frames.length, 5);
  await speak(12);                                    // 3200 samples in all: ten frames
  assert.deepEqual(line.frames.map((f) => [f.seq, f.t]), Array.from({ length: 10 }, (_, i) => [i + 1, i * 20]),
    'numbered from 1, each 20 ms after the one before on the capture clock');
  assert.deepEqual(line.frames.flatMap((f) => f.pcm), Array.from({ length: 3200 }, (_, i) => sample(i)),
    'every sample once, in the order it was heard');

  console.log('── words while speaking; a final replaces the preview and stays');
  await words(1, 'fix the payment');
  await until('Please fix the payment');
  assert.deepEqual(shown, ['Please', 'Please fix', 'Please fix the', 'Please fix the payment'], 'a word at a time, after what was typed');
  assert.equal(draft(), 'Please', 'a preview is drawn, not written');
  assert.equal(field().readOnly, true, 'and the box is the dictation\'s meanwhile');
  await words(1, 'fix the payments page');
  await until('Please fix the payments page');
  await words(1, 'Fix the payment page.', true);
  await until('Please Fix the payment page.');
  assert.equal(draft(), 'Please Fix the payment page.', 'a final is the box\'s own text');
  const settled = shown.length - 1;
  await words(2, 'open a ranch');
  await until('Please Fix the payment page. open a ranch');
  await words(1, 'something else entirely', true);    // said twice: the first stands
  await words(1, 'something else');
  await words(2, 'Open a branch');
  await until('Please Fix the payment page. Open a branch');

  console.log('── a second tap: `end`, its sound, and the last words');
  log = [];
  await tap();
  assert.deepEqual(log, ['cue /sounds/exit_voice_mode.mp3', 'mic closed', 'sent end']);
  const framesSent = line.frames.length;
  await speak(5);
  assert.equal(line.frames.length, framesSent, 'nothing is heard after the stop');
  await words(2, 'Open a branch and run the tests.', true);
  await line.say({ t: 'done', phrases: 2 });
  const whole = 'Please Fix the payment page. Open a branch and run the tests.';
  assert.equal(field().value, whole, 'the last final is in the box the moment the computer is done');
  assert.equal(draft(), whole);
  for (const v of shown.slice(settled)) assert(v.startsWith('Please Fix the payment page.'), `a final was rewritten: ${v}`);
  assert(!shown.some((v) => v.split('payment page.').length > 2), 'nor ever shown twice');
  assert.equal(mic().getAttribute('aria-label'), 'Dictate');
  assert.equal(field().readOnly, false);
  assert.equal(posts.length, 0);

  // Twenty times as fast, the page's clock with its timers: a second is 50 ms.
  const real = { setTimeout: globalThis.setTimeout, setInterval: globalThis.setInterval, now: Date.now };
  const fast = () => {
    const from = real.now();
    globalThis.setTimeout = (f, ms, ...a) => real.setTimeout(f, ms / 20, ...a);
    globalThis.setInterval = (f, ms, ...a) => real.setInterval(f, ms / 20, ...a);
    Date.now = () => from + (real.now() - from) * 20;
  };
  const slow = () => { Object.assign(globalThis, { setTimeout: real.setTimeout, setInterval: real.setInterval }); Date.now = real.now; };
  const later = (s) => act(async () => { await new Promise((r) => real.setTimeout(r, s * 50)); });
  const ready = (l) => l.say({ t: 'ready', mode: 'dictate', codec: 'pcm16' });
  const all = (l) => l.frames.flatMap((f) => f.pcm);
  const asked = (l) => l.control.filter((m) => m.t !== 'ping').at(-1).t;
  const samples = (from, to) => Array.from({ length: to - from }, (_, i) => sample(from + i));

  for (const how of ['drops', 'goes quiet and never closes']) {
    console.log(`── a line that ${how} in the middle: it is dialled again, and no word is missing`);
    await reset('');
    fast();
    try {
      await tap();
      const first = line;
      await act(async () => first.open());
      await ready(first);
      await speak(50);                                  // 6400 samples: twenty frames, 400 ms
      await first.say({ t: 'words', n: 1, text: 'Open the page.', final: true, eos_t: 200 });
      await first.say({ t: 'words', n: 2, text: 'and then', final: false });
      if (how === 'drops') {
        await first.hang(1006);
        await later(1);
      } else {
        await later(6);
        assert.equal(line, first, 'a slow answer is not a dead line');
        assert(first.control.some((m) => m.t === 'ping'), 'the computer is asked whether it is there');
        await later(6);
      }
      assert.notEqual(line, first, 'dialled again');
      assert.equal(mic().getAttribute('aria-label'), 'Stop dictating', 'and the microphone stays open meanwhile');
      await speak(25);                                  // said while there was no line at all
      await act(async () => line.open());
      assert.equal(line.control[0].t, 'hello');
      await ready(line);
      assert.deepEqual(all(line), samples(10 * 320, 9600), 'all that was not final goes up again, and what came since');
      assert.deepEqual([line.frames[0].seq, line.frames[0].t], [1, 200], 'on the clock it was heard on');
      await line.say({ t: 'words', n: 1, text: 'And then run the tests.', final: true, eos_t: 590 });
      await tap();
      assert.equal(asked(line), 'end');
      await line.say({ t: 'done', phrases: 1 });
      assert.equal(draft(), 'Open the page. And then run the tests.', 'its first phrase is the second here');
      assert.doesNotMatch(document.body.textContent, /stopped working|connection dropped/);
    } finally { slow(); }
  }

  console.log('── a line that breaks after the stop: the last words are still fetched');
  await reset('');
  fast();
  try {
    await tap();
    const first = line;
    await act(async () => first.open());
    await ready(first);
    await speak(25);
    await tap();
    await first.hang(1006);
    await later(1);
    await act(async () => line.open());
    await ready(line);
    assert.deepEqual([all(line).length, asked(line)], [3200, 'end'], 'the audio, then the end of it');
    await line.say({ t: 'words', n: 1, text: 'Ship it.', final: true, eos_t: 150 });
    await line.say({ t: 'done', phrases: 1 });
    assert.equal(draft(), 'Ship it.');

    console.log('── a slow line with a lot to catch up on is not taken for a dead one');
    await reset('');
    await tap();
    const cut = line;
    await act(async () => cut.open());
    await ready(cut);
    await speak(400);                                 // 51 200 samples: 160 frames
    await cut.hang(1006);
    await later(1);
    const again = line;
    await act(async () => again.open());
    await again.say({ t: 'preparing' });
    await later(14);
    assert.equal(line, again, 'nor one whose computer is loading its models');
    await ready(again);
    assert.equal(again.control.filter((m) => m.t === 'ping' && m.n === 0).length, 3, 'a ping with every second of what was kept');
    await tap();
    for (let i = 0; i < 8; i++) { await later(5); await again.say({ t: 'pong', n: 0 }); }
    assert.equal(line, again, 'forty seconds after the stop it is still getting through');
    await again.say({ t: 'words', n: 1, text: 'All of it.', final: true, eos_t: 3000 });
    await again.say({ t: 'done', phrases: 1 });
    assert.equal(draft(), 'All of it.');

    console.log('── one that never comes back: what is missing is said');
    await reset('');
    await tap();
    await act(async () => line.open());
    await ready(line);
    await speak(25);
    await line.say({ t: 'words', n: 1, text: 'Ship it.', final: true, eos_t: 100 });
    await line.hang(1006);
    await later(2);
    await tap();
    for (let i = 0; i < 40 && !/connection dropped/.test(document.body.textContent); i++) {
      if (line.readyState === 0) await line.hang(1006);
      await later(1);
    }
    assert.equal(draft(), 'Ship it.');
    assert.match(document.body.textContent, /The connection dropped before the last words were written down/);
  } finally { slow(); }

  console.log('── a dictation another one took the place of keeps what it heard, says so, and does not fight for the line');
  await reset('');
  await tap();
  await act(async () => line.open());
  await line.say({ t: 'ready', mode: 'dictate', codec: 'pcm16' });
  await words(1, 'half a sentence');
  await line.hang();
  assert.equal(draft(), 'half a sentence');
  assert.match(document.body.textContent, /The connection dropped before the last words/);
  const taken = line;
  await wait(400);
  assert.equal(line, taken, 'not dialled again');
  assert(log.includes('mic closed'));

  console.log('── a slow computer: its words are waited for after the stop, and a silent one is given up on');
  // From the stop on, the page's timers run twenty times as fast: a second is 50 ms.
  const clock = globalThis.setTimeout;
  const seconds = (n) => act(async () => { await new Promise((r) => clock(r, n * 50)); });
  const stopAndWait = async () => {
    await reset('');
    await tap();
    await act(async () => line.open());
    await line.say({ t: 'ready', mode: 'dictate', codec: 'pcm16' });
    globalThis.setTimeout = (f, ms, ...a) => clock(f, ms / 20, ...a);
    await tap();
    await seconds(14);
    assert.equal(line.readyState, 1, 'still waited for 14 s after the stop');
    assert.doesNotMatch(document.body.textContent, /Dictation stopped working\./);
  };
  try {
    await stopAndWait();
    await words(1, 'Late but whole.', true);
    await line.say({ t: 'done', phrases: 1 });
    assert.equal(draft(), 'Late but whole.');
    globalThis.setTimeout = clock;

    // Another chat meanwhile: its box is its own, and the words go to the first.
    await stopAndWait();
    const other = draftKey('studio', 'c2');
    await act(async () => useDrafts.getState().setText(other, 'Ship it'));
    await show(chat({ id: 'c2' }));
    await act(async () => field().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })));
    assert.deepEqual(sent, ['Ship it'], 'the other chat sends while the first is waited for');
    await words(1, 'Late but whole.', true);
    await line.say({ t: 'done', phrases: 1 });
    assert.equal(draft(), 'Late but whole.');
    assert.equal(draftText(useDrafts.getState(), other), '');
    await show(chat());
    globalThis.setTimeout = clock;

    await stopAndWait();
    await seconds(20);
    assert.match(document.body.textContent, /Dictation stopped working\./);
    assert.equal(mic().getAttribute('aria-label'), 'Dictate');
    assert.equal(field().readOnly, false);
  } finally { globalThis.setTimeout = clock; }

  console.log('── a line that never opens: the same words, over POST /dictate');
  await reset('');
  await tap();
  await act(async () => line.open());
  await speak(100);
  await line.say({ t: 'error', message: 'the talk engine is not installed' });
  await speak(25);
  await tap();
  await until('Written the other way.');
  const last = posts.at(-1);
  assert.equal(last.url.searchParams.get('lang'), 'tr-TR');
  assert.equal(last.pcm.length, 125 * 128, 'with what was heard before it was refused');
  assert.equal(log.at(-1) === 'mic closed' && log.at(-2), 'cue /sounds/exit_voice_mode.mp3');

  console.log('── `talk` false: POST /dictate, no socket, the same two sounds');
  await paired({ studio: computer(false) });
  await reset('');
  await tap();
  await speak(100);
  await tap();
  await until('Written the other way.');
  assert.deepEqual(log, ['mic open', 'cue /sounds/enter_voice_mode.mp3', 'cue /sounds/exit_voice_mode.mp3', 'mic closed']);
  assert.equal(posts.length, 1);
  assert.equal(posts[0].pcm.length, 100 * 128);
  assert.match(posts[0].url.searchParams.get('prompt'), /^studio, hush, quire, commit, /);

  console.log('── the computer that listens is the one that is dialled, through its gateway');
  const far = computer(true);
  far.cfg = { ...far.cfg, via: 'p1', name: 'mini' };
  const windows = computer(false);
  windows.info.os = 'Windows';
  await paired({ studio: windows, far });
  assert.equal(dictateTalk('far'), `ws://127.0.0.1:8765/peer/p1/talk?token=${'x'.repeat(32)}`);
  await reset('');
  await tap();
  assert.equal(line.url, dictateTalk('far'));
  await act(async () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
  assert.equal(mic().getAttribute('aria-label'), 'Dictate');
  assert.equal(draft(), '');

  console.log('\nall good');
} finally {
  await act(async () => root.unmount());
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
