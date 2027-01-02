#!/usr/bin/env node
/** Meetings in the browser: speaker notes, headset loss, refused uploads,
 *  per-meeting errors, and moving unsent recordings from an unpaired computer.
 *
 *     cd web && npm test
 */
import assert from 'node:assert/strict';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import { host } from './panel-fixture.js';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'meetings');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<div id="root"></div>', { url: 'http://127.0.0.1:8765/', pretendToBeVisual: true });
const w = dom.window;
for (const name of ['document', 'localStorage', 'sessionStorage', 'Event', 'KeyboardEvent', 'HTMLElement',
  'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame']) globalThis[name] = w[name];
globalThis.window = w;
Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
w.HTMLCanvasElement.prototype.getContext = () => null;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

// ── in-memory IndexedDB matching browser transaction auto-commit ────────────
const databases = new Map();
globalThis.indexedDB = {
  open(name) {
    const req = { result: null, error: null, onupgradeneeded: null, onsuccess: null, onerror: null };
    queueMicrotask(() => {
      let entry = databases.get(name);
      const fresh = !entry;
      if (!entry) {
        const stores = new Map();
        const db = {
          onclose: null,
          createObjectStore(storeName, opts = {}) {
            stores.set(storeName, { keyPath: opts.keyPath ?? null, rows: new Map() });
          },
          transaction(storeName) {
            const store = stores.get(storeName);
            assert(store, `missing store ${storeName}`);
            const tx = {
              error: null, oncomplete: null, onerror: null, onabort: null, _pending: 0,
              objectStore() {
                const runReq = (work) => {
                  const r = { result: undefined, error: null, onsuccess: null, onerror: null };
                  tx._pending += 1;
                  queueMicrotask(() => {
                    try {
                      r.result = work();
                      r.onsuccess?.();
                    } catch (err) {
                      r.error = tx.error = err;
                      r.onerror?.();
                      tx.onerror?.();
                      return;
                    }
                    tx._pending -= 1;
                    if (tx._pending === 0) queueMicrotask(() => tx.oncomplete?.());
                  });
                  return r;
                };
                return {
                  get: (k) => runReq(() => {
                    const v = store.rows.get(String(k));
                    return v === undefined ? undefined : structuredClone(v);
                  }),
                  getAll: () => runReq(() => [...store.rows.values()].map((v) => structuredClone(v))),
                  put: (val, k) => runReq(() => {
                    const key = store.keyPath ? val[store.keyPath] : k;
                    store.rows.set(String(key), structuredClone(val));
                    return key;
                  }),
                  delete: (k) => runReq(() => { store.rows.delete(String(k)); }),
                };
              },
            };
            return tx;
          },
        };
        entry = { db, stores };
        databases.set(name, entry);
      }
      req.result = entry.db;
      if (fresh) req.onupgradeneeded?.();
      req.onsuccess?.();
    });
    return req;
  },
};

const idbStore = (name) => databases.get('divan-meetings')?.stores.get(name)?.rows;

// ── microphone & audio context ──────────────────────────────────────────────
let log = [];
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

// ── pretended computers ─────────────────────────────────────────────────────
const serverState = {
  studio: { mode: 'ok', meetings: new Map(), requests: [] },
  laptop: { mode: 'offline', meetings: new Map(), requests: [] },
};

function hostByPort(port) {
  return Number(port) === 8766 ? 'laptop' : 'studio';
}

function makeView(id, patch = {}) {
  return {
    id,
    title: patch.title ?? 'Sync',
    started_at: patch.started_at ?? 1_790_000_000,
    ended_at: patch.ended_at ?? null,
    status: patch.status ?? (patch.ended_at ? 'done' : 'recording'),
    pieces: patch.pieces ?? null,
    received: patch.received ?? 0,
    written: patch.written ?? 0,
    seconds: patch.seconds ?? 0,
    speakers: patch.speakers ?? {},
    summary: patch.summary ?? '',
    decisions: patch.decisions ?? '',
    participants: patch.participants ?? [],
    shared_with: [],
    shared_by: null,
    failed: false,
    chat_id: null,
    lines: patch.lines ?? [],
    notes: patch.notes ?? [],
  };
}

globalThis.fetch = async (rawUrl, options = {}) => {
  const u = new URL(rawUrl);
  const who = hostByPort(u.port);
  const srv = serverState[who];
  const route = u.pathname.replace(/^\/meeting\//, '');
  const id = u.searchParams.get('id');
  srv.requests.push({ route, id, seq: u.searchParams.get('seq'), pieces: u.searchParams.get('pieces'),
    bytes: options.body instanceof ArrayBuffer ? options.body.byteLength : null });

  if (srv.mode === 'offline') throw new TypeError('Failed to fetch');
  if (route === 'people') return { ok: true, status: 200, json: async () => ({ you: 'owner', people: [] }) };
  if (route === 'list') {
    return { ok: true, status: 200, json: async () => ({ meetings: [...srv.meetings.values()] }) };
  }
  if (route === 'get') {
    const m = srv.meetings.get(id) ?? makeView(id);
    return { ok: true, status: 200, json: async () => m };
  }
  if (srv.mode === '503') {
    return { ok: false, status: 503, text: async () => '{"detail":"no transcriber"}' };
  }
  if (srv.mode === '404') {
    return { ok: false, status: 404, text: async () => '{"detail":"not found"}' };
  }
  if (route === 'start') {
    const body = options.body ? JSON.parse(options.body) : {};
    const cur = srv.meetings.get(id) ?? makeView(id, body);
    const updated = { ...cur, ...body };
    srv.meetings.set(id, updated);
    return { ok: true, status: 200, json: async () => updated };
  }
  if (route === 'chunk') {
    const cur = srv.meetings.get(id) ?? makeView(id);
    cur.received = Math.max(cur.received, Number(u.searchParams.get('seq')) + 1);
    srv.meetings.set(id, cur);
    return { ok: true, status: 200, json: async () => cur };
  }
  if (route === 'end') {
    const body = options.body ? JSON.parse(options.body) : {};
    const cur = srv.meetings.get(id) ?? makeView(id);
    cur.ended_at = body.ended_at ?? 1_790_000_060;
    cur.pieces = Number(u.searchParams.get('pieces') ?? cur.received);
    cur.status = 'done';
    srv.meetings.set(id, cur);
    return { ok: true, status: 200, json: async () => cur };
  }
  throw new Error(`unexpected route ${u.pathname}`);
};

await build({
  stdin: { resolveDir: web, loader: 'tsx', contents: `
    export { MeetingsScreen } from './src/screens/Meetings';
    export { useFleet } from './src/lib/fleet';
    export {
      bootMeetings, clearRetryableRefusals, moveLocalMeeting, retryLocalMeeting,
      startMeeting, stopMeeting, useMeetings, withNames,
    } from './src/lib/meeting';` },
  outfile: join(out, 'bundle.mjs'), bundle: true, platform: 'node', format: 'esm', jsx: 'automatic',
  external: ['react', 'react/*', 'react-dom', 'react-dom/*', 'zustand', 'zustand/*'],
  loader: { '.png': 'dataurl', '.svg': 'dataurl', '.css': 'empty', '.mp3': 'dataurl' },
  define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
});
const {
  MeetingsScreen, useFleet, bootMeetings, stopMeeting, useMeetings, withNames,
} = await import(pathToFileURL(join(out, 'bundle.mjs')).href);
const { act, createElement: h } = await import('react');
const { createRoot } = await import('react-dom/client');

const makeHost = (name, port, status = 'online', transcription = true) => {
  const slot = host();
  slot.status = status;
  slot.cfg = { ...slot.cfg, name, port, token: `${name}-`.padEnd(32, 'x') };
  slot.info = { ...slot.info, name, os: 'Darwin', transcription, version: '0.2.0' };
  return slot;
};

const root = createRoot(document.getElementById('root'));
const wait = (ms) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const button = (label) => [...document.querySelectorAll('button')].find((b) => b.textContent.trim() === label);
const press = (label) => act(async () => {
  const b = button(label);
  assert(b, `missing button "${label}" in:\n${document.body.textContent}`);
  b.click();
});
const feedSpeech = (seconds) => act(async () => {
  for (let left = Math.round(seconds * 16000); left > 0; left -= 128) {
    const b = new Float32Array(Math.min(128, left));
    for (let i = 0; i < b.length; i++) b[i] = (i % 2 ? 0.24 : -0.24);
    node.port.onmessage?.({ data: b });
  }
});

try {
  console.log('── withNames replaces only speakers in the meeting, leaving AWS S3, S24 and S0 untouched');
  const twoSpeakers = { '0': { name: 'Maya', by: 'person' }, '1': { name: '', by: 'auto' } };
  assert.equal(
    withNames('S1 and S2 (Guess) discussed AWS S3, Galaxy S24 (128GB), and S0.', twoSpeakers),
    'Maya and Speaker 2 discussed AWS S3, Galaxy S24 (128GB), and S0.',
  );
  assert.equal(
    withNames('Moved backups to AWS S3 and checked S1 notes.', {}),
    'Moved backups to AWS S3 and checked S1 notes.',
    'shared minutes with empty speakers map keep technical tokens intact',
  );

  console.log('── bootMeetings clears 404/503 refused meetings kept in IndexedDB and sends them on startup');
  await new Promise((resolve) => {
    const r = indexedDB.open('divan-meetings', 1);
    r.onupgradeneeded = () => {
      r.result.createObjectStore('meetings', { keyPath: 'id' });
      r.result.createObjectStore('pieces');
    };
    r.onsuccess = () => resolve();
  });
  idbStore('meetings').set('m-boot-503', {
    id: 'm-boot-503', host: 'studio', title: 'Boot retry 503', started_at: 1_790_000_010, ended_at: 1_790_000_040,
    cut: 1, sent: 0, open: false, opened: false, beat: Date.now(),
    refused: 'That computer has no transcriber installed.', refused_status: 503,
  });
  idbStore('pieces').set('m-boot-503:0', new Int16Array(8000).buffer);
  idbStore('meetings').set('m-boot-404', {
    id: 'm-boot-404', host: 'studio', title: 'Boot retry 404', started_at: 1_790_000_050, ended_at: 1_790_000_080,
    cut: 1, sent: 0, open: false, opened: false, beat: Date.now(),
    refused: 'Meeting refused (404)', refused_status: 404,
  });
  idbStore('pieces').set('m-boot-404:0', new Int16Array(8000).buffer);

  await act(async () => {
    useFleet.setState({
      focus: 'studio',
      hosts: {
        studio: makeHost('studio', 8765, 'online', true),
        laptop: makeHost('laptop', 8766, 'offline', true),
      },
      order: ['studio', 'laptop'],
      ready: true,
    });
    bootMeetings();
  });
  for (let i = 0; i < 40 && (idbStore('meetings').has('m-boot-503') || idbStore('meetings').has('m-boot-404')); i++) {
    await wait(25);
  }
  assert(!idbStore('meetings').has('m-boot-503') && !idbStore('meetings').has('m-boot-404'),
    'pre-existing 503 and 404 refused meetings were cleared and uploaded on boot');
  assert(serverState.studio.requests.some((r) => r.route === 'end' && r.id === 'm-boot-503'));
  assert(serverState.studio.requests.some((r) => r.route === 'end' && r.id === 'm-boot-404'));
  serverState.studio.meetings.clear();
  await act(async () => root.render(h(MeetingsScreen, { hostKey: 'studio', onOpenChat() {} })));
  await wait(40);

  console.log('── a headset that goes away during a meeting is shown at once and saves the open audio');
  serverState.studio.requests = [];
  await press('New meeting');
  await wait(30);
  assert(useMeetings.getState().rec !== null, 'recording started');
  assert.match(document.body.textContent, /Recording/);
  await feedSpeech(1.2);
  await act(async () => currentTrack.unplug());
  assert.equal(useMeetings.getState().rec, null, 'leaves recording state immediately');
  assert.match(document.body.textContent, /No microphone answered\./, 'loss shown at once on the list view');
  assert(log.includes('mic closed'));
  for (let i = 0; i < 40 && !serverState.studio.requests.some((r) => r.route === 'end'); i++) await wait(25);
  const chunkReq = serverState.studio.requests.find((r) => r.route === 'chunk');
  assert(chunkReq && chunkReq.bytes > 30000, 'audio recorded before unplug was cut and uploaded');
  assert(serverState.studio.requests.some((r) => r.route === 'end' && r.pieces === '1'));

  console.log('── headset loss while viewing a meeting detail screen also shows the notice at once');
  await act(async () => root.render(h(MeetingsScreen, { hostKey: 'studio', onOpenChat() {} })));
  await wait(40);
  await press('New meeting');
  await wait(30);
  await feedSpeech(0.8);
  // Open the finished meeting's detail view while recording continues, then suspend audio hardware.
  const firstRow = document.querySelector('.dv-meet-row');
  assert(firstRow, 'a finished meeting row is listed');
  await act(async () => firstRow.click());
  await wait(30);
  await act(async () => currentCtx.suspendHardware());
  assert.equal(useMeetings.getState().rec, null);
  assert.match(document.body.textContent, /No microphone answered\./, 'loss shown at once on detail view too');
  await press('Meetings');
  await wait(40);

  console.log('── a 503/404 refusal offers Try again, and clears automatically when the computer updates');
  serverState.studio.mode = '503';
  await press('New meeting');
  await wait(30);
  await feedSpeech(1.0);
  await act(async () => { await stopMeeting(); });
  for (let i = 0; i < 30 && !useMeetings.getState().local[0]?.refused; i++) await wait(25);
  assert.equal(useMeetings.getState().local[0]?.refused_status, 503);
  assert.match(document.body.textContent, /That computer has no transcriber installed\./);
  assert(button('Try again'), 'Try again button rendered on refused meeting');

  serverState.studio.mode = 'ok';
  await press('Try again');
  for (let i = 0; i < 40 && useMeetings.getState().local.length > 0; i++) await wait(25);
  assert.equal(useMeetings.getState().local.length, 0, 'Try again cleared refusal and uploaded the meeting');

  // Automatic clearing when a host transitions online with transcription available.
  await act(async () => useFleet.setState((s) => ({
    hosts: { ...s.hosts, studio: makeHost('studio', 8765, 'online', false) },
  })));
  serverState.studio.mode = '404';
  await press('New meeting');
  await wait(30);
  await feedSpeech(0.9);
  await act(async () => { await stopMeeting(); });
  for (let i = 0; i < 30 && !useMeetings.getState().local[0]?.refused; i++) await wait(25);
  assert.equal(useMeetings.getState().local[0]?.refused_status, 404);
  serverState.studio.mode = 'ok';
  await act(async () => useFleet.setState((s) => ({
    hosts: { ...s.hosts, studio: makeHost('studio', 8765, 'online', true) },
  })));
  for (let i = 0; i < 40 && useMeetings.getState().local.length > 0; i++) await wait(25);
  assert.equal(useMeetings.getState().local.length, 0, 'fleet update cleared 404 refusal and drained automatically');

  console.log('── an offline computer\'s unsent meeting does not turn an active computer\'s live card amber');
  const meetingsRows = idbStore('meetings');
  const piecesRows = idbStore('pieces');
  meetingsRows.set('m-laptop', {
    id: 'm-laptop', host: 'laptop', title: 'Offline sync', started_at: 1_790_000_100, ended_at: 1_790_000_200,
    cut: 1, sent: 0, open: false, opened: false, beat: Date.now(),
  });
  piecesRows.set('m-laptop:0', new Int16Array(16000).buffer);

  await press('New meeting');
  await wait(60);
  const liveId = useMeetings.getState().rec?.id;
  assert(liveId, 'live meeting active on studio');
  assert(useMeetings.getState().problems['m-laptop'], 'offline laptop meeting recorded its own problem');
  assert.equal(useMeetings.getState().problems[liveId], undefined, 'studio live meeting has no problem');
  assert.doesNotMatch(document.body.textContent, /No answer from the computer|Waiting for the computer/,
    'studio live card is not blamed for laptop\'s offline upload');
  await act(async () => { await stopMeeting(); });
  for (let i = 0; i < 30 && useMeetings.getState().local.some((m) => m.id === liveId); i++) await wait(25);
  meetingsRows.delete('m-laptop');
  piecesRows.delete('m-laptop:0');

  console.log('── a kept meeting whose computer was unpaired (even if refused and with kept first piece) moves cleanly');
  meetingsRows.set('m-unpaired', {
    id: 'm-unpaired', host: 'retired-mac', title: 'Board review', started_at: 1_790_000_300, ended_at: 1_790_000_420,
    cut: 2, sent: 1, open: false, opened: true, beat: Date.now(),
    refused: 'That computer has no transcriber installed.', refused_status: 503,
  });
  piecesRows.set('m-unpaired:0', new Int16Array(16000).buffer);
  piecesRows.set('m-unpaired:1', new Int16Array(12000).buffer);
  serverState.studio.requests = [];
  await press('New meeting');
  await wait(30);
  await act(async () => { await stopMeeting(); });
  await wait(60);
  assert.match(document.body.textContent, /Board review/);
  assert.match(document.body.textContent, /retired-mac · This browser is no longer paired with that computer\./);
  assert(button('Move to this computer'), 'Move button shown directly even when previously refused on unpaired host');

  await press('Move to this computer');
  for (let i = 0; i < 40 && useMeetings.getState().local.some((m) => m.id === 'm-unpaired'); i++) await wait(25);
  assert(!useMeetings.getState().local.some((m) => m.id === 'm-unpaired'), 'moved meeting uploaded and cleared');
  assert(serverState.studio.requests.some((r) => r.route === 'start' && r.id === 'm-unpaired'));
  assert(serverState.studio.requests.some((r) => r.route === 'chunk' && r.id === 'm-unpaired' && r.seq === '0' && r.bytes === 32000),
    'kept first piece (seq 0) rewound from sent=1 and uploaded in full');
  assert(serverState.studio.requests.some((r) => r.route === 'chunk' && r.id === 'm-unpaired' && r.seq === '1' && r.bytes === 24000));
  assert(serverState.studio.requests.some((r) => r.route === 'end' && r.id === 'm-unpaired' && r.pieces === '2'));

  console.log('\nall good');
} finally {
  await act(async () => root.unmount());
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
process.exit(0);
