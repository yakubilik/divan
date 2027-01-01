/** Render the actual web Timeline through live and replayed delivery changes. */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'queue-lifecycle');
mkdirSync(out, { recursive: true });
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, localStorage: dom.window.localStorage,
  HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true });
let root;
try {
  await build({ stdin: { contents: "export { apply, useLogs, logKey } from './src/lib/timeline'; export { Timeline } from './src/components/Timeline'; export { useFleet, clientFor, hostKey } from './src/lib/fleet'; export { RacClient } from './src/lib/ws';", resolveDir: web },
    outfile: join(out, 'bundle.mjs'), bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
    loader: { '.png': 'dataurl' }, define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent' });
  const { apply, Timeline, useLogs, logKey, useFleet, clientFor, hostKey, RacClient } = await import(pathToFileURL(join(out, 'bundle.mjs')));
  const { createElement: h, act } = await import('react');
  const { createRoot } = await import('react-dom/client');
  root = createRoot(document.getElementById('root'));
  const notice = '🔔 ustabasi #157 is done: Dummy task\n\nDummy result.\n\nYou filed this ticket from this chat and `ustabasi show 157` has the details.';
  const event = (seq, event, data) => ({ seq, chat_id: 'dummy', event, data, ts: 1 });
  const user = (seq, text, state) => event(seq, 'message.user', { text, queued: true, ...(state ? { delivery_state: state } : {}) });
  const change = (seq, target, state) => event(seq, 'message.delivery', { deliveries: [{ seq: target, state }] });
  let items = [];
  const feed = (e) => { items = apply(items, e); };
  const note = { kind: 'audio', path: '/dummy/note.m4a', name: 'note.m4a' };
  feed(event(1, 'message.user', { text: 'Voice message', queued: true, delivery_state: 'pending',
    attachments: [{ ...note, transcribing: true }] }));
  feed(user(2, 'After the recording', 'pending'));
  await act(async () => root.render(h(Timeline, { items, hostKey: 'dummy', chatId: 'dummy', onRespond() {} })));
  assert(document.body.textContent.includes('Transcribing…'));
  assert.equal(document.querySelectorAll('button[data-send-now]').length, 0);
  feed(event(3, 'message.transcribed', { seq: 1, text: 'Spoken once', attachments: [{ ...note, transcript: 'Spoken once' }] }));
  await badges([false, true]);
  feed(change(4, 1, 'pending'));
  await badges([true, true]);
  feed(change(5, 1, 'running'));
  await badges([false, true]);
  assert.equal(document.body.textContent.split('Spoken once').length, 2);
  assert(!document.body.textContent.includes('Transcribing'));
  items = [];
  async function badges(expected) {
    assert.deepEqual(items.filter((i) => i.kind === 'user').map((i) => i.queued), expected);
    await act(async () => root.render(h(Timeline, { items, hostKey: 'dummy', onRespond() {} })));
    const labels = [...document.querySelectorAll('span,div')].filter((el) => el.childNodes.length === 1 && el.textContent === 'queued');
    assert.equal(labels.length, expected.filter(Boolean).length, 'actual ordinary and notice queue labels');
  }
  feed(event(9, 'message.user', { text: 'Idle dummy', delivery_state: 'pending', queued: false }));
  await badges([false]);
  items = [];
  [user(1, 'First dummy', 'running'), user(2, 'Second dummy', 'pending'), user(3, notice, 'held')].forEach(feed);
  await badges([false, true, true]);
  feed(event(4, 'message.assistant', { text: 'First answer', deliveries: [{ seq: 2, state: 'done' }] }));
  feed(event(5, 'turn.done', { deliveries: [{ seq: 1, state: 'done' }] }));
  await badges([false, true, true]);
  feed(change(6, 2, 'running'));
  await badges([false, false, true]);
  feed(event(7, 'turn.error', { message: 'Dummy error', deliveries: [{ seq: 2, state: 'done' }] }));
  await badges([false, false, true]);
  feed(change(8, 3, 'running'));
  await badges([false, false, false]);
  for (const state of ['cancelled', 'failed', 'done', 'unknown']) {
    items = []; feed(user(1, notice, 'held')); feed(change(2, 1, state)); await badges([false]);
  }
  items = [];
  [event(1, 'message.user', { text: 'First legacy' }), user(2, 'Legacy dummy'), user(3, notice)].forEach(feed);
  await badges([false, true, true]);
  feed(event(4, 'message.assistant', { text: 'First answer' })); await badges([false, true, true]);
  feed(event(5, 'turn.done', {})); await badges([false, true, true]);
  const cold = items;
  feed(event(null, 'turn.started', {})); await badges([false, false, true]);
  feed(event(6, 'message.assistant', { text: 'Second answer' })); await badges([false, false, true]);
  feed(event(7, 'turn.done', {})); await badges([false, false, true]);
  feed(event(8, 'turn.done', {})); await badges([false, false, false]);
  items = cold; feed(event(6, 'message.assistant', { text: 'Second answer' })); await badges([false, false, true]);
  feed(event(7, 'turn.done', {})); feed(event(8, 'turn.done', {})); await badges([false, false, false]);
  items = []; feed(event(1, 'message.user', { text: 'Held dummy', queued: true, held: true }));
  await act(async () => root.render(h(Timeline, { items, hostKey: 'dummy', chatId: 'dummy', onRespond() {} })));
  assert(document.body.textContent.includes('on hold during brief maintenance'), 'legacy held bubble renders maintenance notice');
  assert.equal(document.querySelectorAll('button[data-send-now]').length, 0, 'legacy held bubble hides Send now');
  feed(event(null, 'turn.started', {})); await badges([false]);
  // Modern held message shows maintenance notice with no Send now; releasing into a busy queue switches to queued + Send now.
  items = []; feed(event(1, 'message.user', { text: 'Held during restart', queued: true, held: true, delivery_state: 'held' }));
  await act(async () => root.render(h(Timeline, { items, hostKey: 'dummy', chatId: 'dummy', onRespond() {} })));
  assert(document.body.textContent.includes('on hold during brief maintenance'), 'held bubble renders maintenance notice');
  assert.equal(document.querySelectorAll('button[data-send-now]').length, 0, 'held bubble hides Send now');
  feed(change(2, 1, 'pending'));
  await act(async () => root.render(h(Timeline, { items, hostKey: 'dummy', chatId: 'dummy', onRespond() {} })));
  assert(!document.body.textContent.includes('on hold during brief maintenance'), 'released pending bubble leaves maintenance notice');
  assert.equal(document.querySelectorAll('button[data-send-now]').length, 1, 'released pending bubble shows Send now');
  feed(change(3, 1, 'running')); await badges([false]);
  items = []; feed(user(1, 'Cancelled dummy')); feed(event(2, 'turn.done', { stop_reason: 'interrupted' })); await badges([false]);
  items = []; [user(1, 'Completed dummy', 'done'), user(2, notice, 'done')].forEach(feed); await badges([false, false]);
  const cutoff = [user(20, 'First waiter'), user(21, 'Second waiter')];
  items = []; cutoff.forEach(feed); feed(event(22, 'turn.done', {})); await badges([true, true]);
  feed(event(null, 'turn.started', {})); await badges([false, true]);
  items = []; cutoff.forEach(feed); feed(event(22, 'pool.exhausted', {})); await badges([false, false]);
  for (const prior of [[], [event(22, 'turn.error', { message: 'Resume failed' })]]) {
    items = []; [...cutoff, ...prior, event(23, 'message.user', { text: 'Fresh turn' }), user(24, 'New waiter'),
      event(25, 'message.assistant', { text: 'Fresh answer' })].forEach(feed);
    await badges([false, false, false, true]);
  }
  // Exercise the real log store's reconnect paging and buffered live dispatch.
  RacClient.prototype.connect = function () {};
  const cfg = { host: 'fixture.invalid', port: 9, token: 'dummy', name: 'Fixture' };
  useFleet.getState().addHost(cfg);
  const host = hostKey(cfg);
  const key = logKey(host, 'dummy');
  let responses = [
    { events: [user(10, 'Reconnect dummy', 'pending'), user(11, notice, 'held')], more: false },
    { events: [change(12, 10, 'running')], more: true },
    { events: [event(13, 'turn.done', { deliveries: [{ seq: 10, state: 'done' }] })], more: false },
  ];
  const requests = [];
  clientFor(host).call = async (_type, data) => { requests.push(data.since_seq); return responses.shift(); };
  const release = useLogs.getState().retain(host, 'dummy');
  await useLogs.getState().open(host, 'dummy');
  items = useLogs.getState().logs[key].items; await badges([true, true]);
  await useLogs.getState().open(host, 'dummy');
  items = useLogs.getState().logs[key].items; await badges([false, true]);
  assert.deepEqual(requests, [0, 11, 12]);
  useLogs.getState().feed(host, change(14, 11, 'running'));
  items = useLogs.getState().logs[key].items; await badges([false, false]);
  // Backward pagination refolds newer transitions over the old page, and a
  // lifecycle event arriving during that fetch is applied after the snapshot.
  useLogs.setState((s) => ({ logs: { ...s.logs, [key]: { ...s.logs[key], truncated: true } } }));
  clientFor(host).call = async (_type, data) => {
    assert.equal(data.before_seq, 10);
    useLogs.getState().feed(host, change(15, 11, 'cancelled'));
    return { events: [user(9, 'Historic dummy', 'done')], truncated: false };
  };
  await useLogs.getState().older(host, 'dummy');
  items = useLogs.getState().logs[key].items; await badges([false, false, false]);
  release();
  console.log('Queue lifecycle: rendered web Timeline, notices, cold history and reconnect passed');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
