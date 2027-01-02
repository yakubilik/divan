#!/usr/bin/env node
/** Dictation phrase retries, headset disconnect, and leaving the screen.
 *
 *     cd web && npm test
 *
 *  Real: `ChatComposer`, `Mic`, `lib/dictate`, `lib/talk`, `lib/dictation`.
 *  Pretended: the microphone track, the audio context, `POST /dictate` and `/talk`.
 */
import assert from 'node:assert/strict';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import { chat, host } from './panel-fixture.js';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'dictate-whisper');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<div id="root"></div>', { url: 'http://127.0.0.1:8765/', pretendToBeVisual: true });
const w = dom.window;
for (const name of ['document', 'localStorage', 'sessionStorage', 'Event', 'KeyboardEvent', 'HTMLElement']) globalThis[name] = w[name];
globalThis.window = w;
Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
w.HTMLCanvasElement.prototype.getContext = () => null;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let log = [];
globalThis.Audio = class {
  constructor(src) { this.src = src; }
  play() { log.push(`cue ${this.src}`); return Promise.resolve(); }
};

let node = null;
let currentTrack = null;
let currentCtx = null;

class FakeTrack extends w.EventTarget {
  readyState = 'live';
  stop() {
    this.readyState = 'ended';
    log.push('mic closed');
  }
  unplug() {
    this.readyState = 'ended';
    this.dispatchEvent(new Event('ended'));
  }
}

w.navigator.mediaDevices = {
  getUserMedia: async () => {
    log.push('mic open');
    currentTrack = new FakeTrack();
    return { getTracks: () => [currentTrack], getAudioTracks: () => [currentTrack] };
  },
};

globalThis.AudioContext = class extends w.EventTarget {
  sampleRate = 16000;
  state = 'running';
  audioWorklet = { addModule: async () => {} };
  constructor() { super(); currentCtx = this; }
  createMediaStreamSource() { return { connect() {} }; }
  close() { this.state = 'closed'; return Promise.resolve(); }
  resume() { return Promise.resolve(); }
  suspendHardware() {
    this.state = 'suspended';
    this.dispatchEvent(new Event('statechange'));
  }
};
globalThis.AudioWorkletNode = class { port = {}; constructor() { node = this; } disconnect() {} };
URL.createObjectURL = () => 'blob:tap';
URL.revokeObjectURL = () => {};

let line = null;
globalThis.WebSocket = class {
  readyState = 0;
  control = [];
  frames = [];
  constructor(url) { this.url = url; line = this; log.push('dialled'); }
  open() { this.readyState = 1; this.onopen?.(); }
  send(data) {
    if (typeof data === 'string') { const m = JSON.parse(data); this.control.push(m); log.push(`sent ${m.t}`); return; }
    this.frames.push(data);
  }
  say(m) { return act(async () => this.onmessage?.({ data: JSON.stringify(m) })); }
  close() { this.readyState = 3; }
};

let dictatePlan = [];
let dictateCalls = [];
globalThis.fetch = async (url, options) => {
  if (url.includes('/dictate/warm')) return { ok: true, status: 200, json: async () => ({}) };
  assert(url.includes('/dictate?'), `unexpected fetch: ${url}`);
  dictateCalls.push({ url, bytes: options.body.byteLength });
  const step = dictatePlan.shift() ?? { status: 200, text: 'Fallback text.' };
  if (step.networkError) throw new TypeError('Failed to fetch');
  if (step.status >= 400) {
    return {
      ok: false,
      status: step.status,
      statusText: 'Service Unavailable',
      text: async () => JSON.stringify({ error: step.error ?? 'Transcriber busy.' }),
    };
  }
  return { ok: true, status: 200, json: async () => ({ text: step.text }) };
};

await build({
  stdin: { resolveDir: web, loader: 'tsx', contents: `
    export { ChatComposer } from './src/components/ChatComposer';
    export { useFleet } from './src/lib/fleet';
    export { useDrafts, draftKey, draftText } from './src/lib/drafts';` },
  outfile: join(out, 'bundle.mjs'), bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
  define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
});
const { ChatComposer, useFleet, useDrafts, draftKey, draftText } = await import(pathToFileURL(join(out, 'bundle.mjs')).href);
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

const blocks = (seconds, level) => {
  const list = [];
  for (let left = Math.round(seconds * 16000); left > 0; left -= 128) {
    const b = new Float32Array(Math.min(128, left));
    for (let i = 0; i < b.length; i++) b[i] = ((i % 2 ? 1 : -1) * level);
    list.push(b);
  }
  return list;
};
const feed = (take) => act(async () => {
  for (const data of take) node.port.onmessage?.({ data });
});
const speakPhrase = async () => {
  await feed([...blocks(0.2, 0.002), ...blocks(1.4, 0.22), ...blocks(1.15, 0.002)]);
};

const untilDraft = async (want) => {
  for (let i = 0; i < 80 && draft() !== want; i++) await wait(30);
  assert.equal(draft(), want);
};

const reset = async () => {
  log = [];
  dictatePlan = [];
  dictateCalls = [];
  await act(async () => useDrafts.getState().setText(key, ''));
};

const show = (c) => act(async () => root.render(h(ChatComposer, {
  chat: c, hostKey: 'studio', busy: false, sending: false, onSend: async () => {}, onInterrupt() {},
})));

try {
  await paired({ studio: computer(false) });
  await show(chat());

  console.log('── POST /dictate retries a transient phrase failure without dropping queued phrases or the mic');
  await reset();
  dictatePlan = [
    { networkError: true },
    { status: 502 },
    { status: 200, text: 'First sentence.' },
    { status: 200, text: 'Second sentence.' },
  ];
  await tap();
  assert.equal(mic().getAttribute('aria-label'), 'Stop dictating');
  await speakPhrase();
  await speakPhrase();
  await untilDraft('First sentence. Second sentence.');
  assert.equal(dictateCalls.length, 4, 'two retries on the first phrase, then the second phrase');
  assert.equal(mic().getAttribute('aria-label'), 'Stop dictating', 'microphone stayed open across transient retries');
  assert(!log.includes('mic closed'));
  await tap();
  assert(log.includes('mic closed'));

  console.log('── a phrase that exhausts retries reports its error while later queued phrases still commit');
  await reset();
  dictatePlan = [
    { status: 502 },
    { status: 502 },
    { status: 502 },
    { status: 200, text: 'Still heard afterwards.' },
  ];
  await tap();
  await speakPhrase();
  await speakPhrase();
  await untilDraft('Still heard afterwards.');
  assert.equal(dictateCalls.length, 4, 'three attempts on the first phrase, plus the second phrase');
  assert.match(document.body.textContent, /Dictation failed \(502\)/);
  await tap();

  console.log('── unplugging the headset during POST /dictate shows the loss at once and keeps spoken words');
  await reset();
  dictatePlan = [{ status: 200, text: 'Before the cord came out.' }];
  await tap();
  await feed([...blocks(0.2, 0.002), ...blocks(1.4, 0.22)]);
  await act(async () => currentTrack.unplug());
  assert.match(document.body.textContent, /No microphone answered\./, 'shown at once when the track ends');
  assert(log.includes('mic closed'), 'microphone closed immediately');
  await untilDraft('Before the cord came out.');
  assert.equal(mic().getAttribute('aria-label'), 'Dictate');
  assert.equal(field().readOnly, false);

  console.log('── headset loss on /talk (AudioContext suspended) shows at once, closes mic, and commits words');
  await paired({ studio: computer(true) });
  await reset();
  await tap();
  await act(async () => line.open());
  await line.say({ t: 'ready', mode: 'dictate', codec: 'pcm16' });
  await feed(blocks(0.6, 0.22));
  await line.say({ t: 'words', n: 1, text: 'Halfway through', final: false });
  await act(async () => currentCtx.suspendHardware());
  assert.match(document.body.textContent, /No microphone answered\./);
  assert(log.includes('mic closed'));
  assert(line.control.some((m) => m.t === 'end'), 'asks the computer to finish what was already sent');
  await line.say({ t: 'words', n: 1, text: 'Halfway through the thought.', final: true });
  await line.say({ t: 'done', phrases: 1 });
  assert.equal(draft(), 'Halfway through the thought.');
  assert.equal(mic().getAttribute('aria-label'), 'Dictate');

  console.log('── leaving the screen ends dictation and frees the microphone');
  await reset();
  await tap();
  await act(async () => line.open());
  await line.say({ t: 'ready', mode: 'dictate', codec: 'pcm16' });
  assert.equal(currentTrack.readyState, 'live');
  await act(async () => root.render(h('div', null, 'Elsewhere')));
  assert.equal(currentTrack.readyState, 'ended');
  assert(log.includes('mic closed'));

  console.log('\nall good');
} finally {
  await act(async () => root.unmount());
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
process.exit(0);
