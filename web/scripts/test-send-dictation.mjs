#!/usr/bin/env node
/** Dummy transports, speech engines and files only. No daemon or provider. */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
import { host, chat } from './panel-fixture.js';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build/send-dictation');
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/ChatComposer.tsx', 'src/components/Composer.tsx', 'src/components/DraftHead.tsx', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => spec.endsWith('.js') ? m : `${a}${spec}.js${z}`));
}

// A picture is a URL to the bundler; to node it is a module that says which.
// The model pickers draw each tool's icon (components/ModelGroups.tsx).
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}
const dom = new JSDOM('<div id="root"></div>', { url: 'https://panel.invalid/' });
const w = dom.window;
for (const name of ['window', 'document', 'localStorage', 'Event', 'MouseEvent', 'KeyboardEvent', 'HTMLElement']) {
  globalThis[name] = name === 'window' ? w : w[name];
}
Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.fetch = async () => { throw new Error('Unexpected HTTP request'); };
globalThis.WebSocket = class { constructor() { throw new Error('Unexpected socket'); } };
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const { act, createElement: h } = React;
const root = createRoot(document.getElementById('root'));
const load = (p) => import(pathToFileURL(join(out, `src/${p}.js`)).href);
const { ChatComposer, held, Tray } = await load('components/ChatComposer');
const { Composer } = await load('components/Composer');
const { MicButton } = await load('components/Mic');
const { useDrafts, draftKey } = await load('lib/drafts');
const { useFleet } = await load('lib/fleet');
const { useLogs } = await load('lib/timeline');
const { send } = await load('lib/actions');
const { tell } = await load('lib/tell');
const D = await load('lib/delivery');
const speech = await load('lib/dictate');
const doc = document;
const render = (element) => act(async () => root.render(element));
const tick = () => act(async () => { await Promise.resolve(); });
const click = (el) => act(async () => el.click());
const type = (el, text) => act(async () => {
  Object.getOwnPropertyDescriptor(w.HTMLTextAreaElement.prototype, 'value').set.call(el, text);
  el.dispatchEvent(new Event('input', { bubbles: true }));
});
const key = (el, init) => act(async () => el.dispatchEvent(new KeyboardEvent('keydown', {
  bubbles: true, cancelable: true, key: 'Enter', ...init,
})));
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const fixtureHost = host();
fixtureHost.status = 'offline'; // Effects never poll; explicit calls use the fake below.
useFleet.setState({ focus: 'studio', hosts: { studio: fixtureHost }, ready: true });
useLogs.setState({ open: async () => {} });
let transport = async () => ({ accepted: true, queued: false });
useFleet.setState({ call: async (...args) => transport(...args) });
const base = { chat: chat(), hostKey: 'studio', busy: false, sending: false, onInterrupt() {} };
const draft = draftKey('studio', 'c1');
const setDraft = (text, files = []) => act(async () => {
  useDrafts.getState().setText(draft, text);
  useDrafts.getState().setAttached(draft, files);
});
const field = () => doc.querySelector('textarea');
const sendButton = () => doc.querySelector('button[aria-label="Send"]');
let made = [], revoked = [];
const createURL = URL.createObjectURL, revokeURL = URL.revokeObjectURL;
URL.createObjectURL = () => { const url = `blob:dummy-${made.length}`; made.push(url); return url; };
URL.revokeObjectURL = (url) => revoked.push(url);
let generation = 0;
async function reloadPanel() {
  await render(null);
  // Reload the whole dependency graph, including both stores and the actual
  // composers. Only localStorage crosses the boundary; no files are re-injected.
  const dir = join(out, `reload-${++generation}`, 'src');
  cpSync(join(out, 'src'), dir, { recursive: true });
  const fresh = (p) => import(pathToFileURL(join(dir, `${p}.js`)).href);
  const drafts = await fresh('lib/drafts');
  const deliveries = await fresh('lib/delivery');
  const fleet = (await fresh('lib/fleet')).useFleet;
  fleet.setState({ focus: 'studio', hosts: { studio: fixtureHost }, ready: true,
    call: async (...args) => transport(...args) });
  (await fresh('lib/timeline')).useLogs.setState({ open: async () => {} });
  return { ...drafts, ...deliveries, ...(await fresh('lib/actions')), ...(await fresh('lib/tell')),
    ...(await fresh('components/ChatComposer')), ...(await fresh('components/Composer')),
    ...(await fresh('components/DraftHead')), fleet };
}
try {
  console.log('private-network HTTP panels can still name a send');
  const originalCrypto = globalThis.crypto;
  try {
    Object.defineProperty(globalThis, 'crypto', { configurable: true,
      value: { getRandomValues: originalCrypto.getRandomValues.bind(originalCrypto) } });
    assert.match(D.newDeliveryId(), /^[0-9a-f]{32}$/);
  } finally { Object.defineProperty(globalThis, 'crypto', { configurable: true, value: originalCrypto }); }
  console.log('both composers retain the draft when a new identity cannot be persisted');
  for (const kind of ['chat', 'home']) {
    let sends = 0;
    await render(kind === 'chat'
      ? h(ChatComposer, { ...base, onSend: async () => { sends++; } })
      : h(Composer, { view: { projects: [] }, onAsk: async () => { sends++; } }));
    await type(field(), `Persist before sending from ${kind}`);
    const setItem = w.Storage.prototype.setItem;
    try {
      w.Storage.prototype.setItem = () => { throw new Error('Storage unavailable'); };
      await click(sendButton());
      await click(sendButton());
      assert.equal(sends, 0, 'neither submit may send an unpersisted identity');
      assert.equal(field().value, `Persist before sending from ${kind}`);
      assert.match(doc.body.textContent, /Storage unavailable/);
    } finally { w.Storage.prototype.setItem = setItem; }
    await click(sendButton());
    assert.equal(sends, 1, 'a storage failure must not leave the submit guard stuck');
    assert.equal(field().value, '');
    await render(null);
  }
  console.log('failed acknowledgement checkpoints stay visible and retry the durable ID');
  for (const kind of ['chat', 'home']) {
    const requests = [], executed = new Set();
    const setItem = w.Storage.prototype.setItem;
    let failCheckpoint = true;
    transport = async (_host, method, data) => {
      assert.equal(method, 'chat.send');
      requests.push(data.client_id);
      executed.add(data.client_id); // The daemon deduplicates accepted client IDs.
      if (failCheckpoint) w.Storage.prototype.setItem = function (key, value) {
        if (key.startsWith('rac.delivery.')) throw new DOMException('Storage quota exceeded', 'QuotaExceededError');
        return setItem.call(this, key, value);
      };
      return { accepted: true, client_id: data.client_id };
    };
    const submit = (text, files, id) => send('studio', 'c1', text, files, id);
    await render(kind === 'chat'
      ? h(ChatComposer, { ...base, onSend: submit })
      : h(Composer, { view: { projects: [] }, onAsk: (text, _scope, _picks, files, id) => submit(text, files, id) }));
    await type(field(), `Checkpoint from ${kind}`);
    try {
      await click(sendButton());
      assert.equal(field().value, `Checkpoint from ${kind}`);
      assert.match(doc.body.textContent, /Storage quota exceeded/);
    } finally { w.Storage.prototype.setItem = setItem; }
    failCheckpoint = false;
    const panel = await reloadPanel();
    const retry = (text, files, id) => panel.send('studio', 'c1', text, files, id);
    await render(kind === 'chat'
      ? h(panel.ChatComposer, { ...base, onSend: retry })
      : h(panel.Composer, { view: { projects: [] }, onAsk: (text, _scope, _picks, files, id) => retry(text, files, id) }));
    await click(sendButton());
    assert.equal(requests.length, 2);
    assert.equal(requests[0], requests[1]);
    assert.equal(executed.size, 1, 'checkpoint failure cannot create a duplicate message after reload');
    assert.equal(field().value, '');
    await render(null);
  }
  console.log('send failure, stable retry and durable acknowledgement');
  const attached = { path: '/dummy/note.txt', name: 'note.txt', kind: 'file' };
  const sent = [];
  transport = async (_host, _type, data) => {
    sent.push(data);
    if (sent.length === 1) throw new Error('Timed out');
    return { accepted: true, queued: false, client_id: data.client_id };
  };
  await setDraft('Keep this draft', [attached]);
  await render(h(ChatComposer, { ...base, onSend: (text, files, id) => send('studio', 'c1', text, files, id) }));
  await click(sendButton());
  assert.equal(field().value, 'Keep this draft');
  assert.equal(useDrafts.getState().attached[draft][0], attached);
  assert.match(doc.body.textContent, /Timed out/);
  const reloaded = await reloadPanel();
  assert.deepEqual(reloaded.useDrafts.getState().attached[draft], [attached]);
  await render(h(reloaded.ChatComposer, { ...base,
    onSend: (text, files, id) => reloaded.send('studio', 'c1', text, files, id) }));
  assert.equal(field().value, 'Keep this draft');
  await click(sendButton());
  assert.equal(sent[1].client_id, sent[0].client_id);
  assert.deepEqual(sent[1].attachments, sent[0].attachments);
  assert.equal(field().value, '');
  assert.equal(reloaded.useDrafts.getState().attached[draft], undefined);
  const acceptedId = D.beginDelivery('ack', 'acknowledged', []);
  await send('studio', 'c1', 'acknowledged', [], acceptedId);
  const afterAck = await reloadPanel();
  assert.equal(afterAck.delivery(acceptedId).ack.accepted, true);
  const count = sent.length;
  await afterAck.send('studio', 'c1', 'acknowledged', [], acceptedId);
  assert.equal(sent.length, count);
  transport = async () => ({ accepted: false });
  await assert.rejects(send('studio', 'c1', 'refused'), /did not confirm/);
  transport = async () => ({ accepted: true, client_id: 'another-message' });
  await assert.rejects(send('studio', 'c1', 'mismatched'), /did not confirm/);
  transport = async () => ({ accepted: true, queued: false });
  assert.equal((await send('studio', 'c1', 'legacy acknowledgement')).accepted, true);

  console.log('identical text is new intent after success or a deliberate draft edit');
  const repeated = [];
  let loseReply = false;
  transport = async (_host, method, data) => {
    assert.equal(method, 'chat.send');
    repeated.push(data);
    if (loseReply) throw new Error('Lost reply');
    return { accepted: true, client_id: data.client_id };
  };
  const sameComposer = (chatId = 'c1') => h(ChatComposer, { ...base, chat: chat({ id: chatId }),
    onSend: (text, files, id) => send('studio', chatId, text, files, id) });
  await setDraft('yes');
  await render(sameComposer());
  await click(sendButton());
  assert.equal(field().value, '');
  await type(field(), 'yes');
  await click(sendButton());
  assert.equal(repeated.length, 2);
  assert.notEqual(repeated[0].client_id, repeated[1].client_id, 'successive successful submits are distinct');
  // The other chat tab owns its own unresolved request.
  loseReply = true;
  await render(sameComposer('c2'));
  await type(field(), 'yes'); await click(sendButton());
  const otherChatId = repeated.at(-1).client_id;
  await render(sameComposer());
  await type(field(), 'yes'); await click(sendButton());
  const lostId = repeated.at(-1).client_id;
  assert.notEqual(lostId, otherChatId);
  await click(sendButton());
  assert.equal(repeated.at(-1).client_id, lostId, 'unchanged lost-ACK retry retains identity');
  await type(field(), '');
  await type(field(), 'yes');
  await click(sendButton());
  const freshId = repeated.at(-1).client_id;
  assert.notEqual(freshId, lostId, 'clearing and retyping starts a new intent');
  await type(field(), 'another request'); await click(sendButton());
  await type(field(), 'yes'); await click(sendButton());
  assert.notEqual(repeated.at(-1).client_id, freshId, 'returning to older text does not revive its request');
  loseReply = false;
  await click(sendButton());
  await render(sameComposer('c2'));
  assert.equal(field().value, 'yes');
  await click(sendButton());
  assert.equal(repeated.at(-1).client_id, otherChatId, 'another chat keeps its own lost-ACK retry');

  console.log('a durable refusal gets a new identity only on the next submit');
  const refused = [];
  transport = async (_host, method, data) => {
    assert.equal(method, 'chat.send');
    refused.push(data);
    if (refused.length <= 2) throw Object.assign(new Error('Preparation failed'), { code: 'delivery_failed' });
    return { accepted: true, client_id: data.client_id };
  };
  await setDraft('Retry the refused request', [attached]);
  await render(h(ChatComposer, { ...base, onSend: (text, files, id) => send('studio', 'c1', text, files, id) }));
  await click(sendButton());
  const refusedId = refused[0].client_id;
  assert.equal(D.delivery(refusedId).failed, true);
  await assert.rejects(send('studio', 'c1', 'Retry the refused request', [attached], refusedId),
    (error) => error.code === 'delivery_failed');
  assert.equal(refused[1].client_id, refusedId, 'ordinary retransmission keeps the refused id');
  const refusalReload = await reloadPanel();
  await render(h(refusalReload.ChatComposer, { ...base,
    onSend: (text, files, id) => refusalReload.send('studio', 'c1', text, files, id) }));
  assert.equal(refused.length, 2, 'loading the draft does not retry');
  await click(sendButton());
  assert.notEqual(refused[2].client_id, refusedId);
  assert.deepEqual(refused[2].attachments, refused[0].attachments);
  assert.equal(field().value, '');

  console.log('edits and added files survive an earlier send; IME does not send');
  const wait = deferred(); let calls = 0;
  await setDraft('First', [attached]);
  await render(h(ChatComposer, { ...base, onSend: () => { calls++; return wait.promise; } }));
  await key(field(), { isComposing: true });
  await key(field(), { keyCode: 229 });
  await key(field(), { shiftKey: true });
  assert.equal(calls, 0);
  await key(field(), {});
  await key(field(), {});
  assert.equal(calls, 1);
  await type(field(), 'Next thought');
  const next = held(new File(['dummy'], 'next.txt'));
  await act(async () => useDrafts.getState().setAttached(draft, (was) => [...was, next]));
  await act(async () => wait.resolve());
  assert.equal(field().value, 'Next thought');
  assert.deepEqual(useDrafts.getState().attached[draft], [next]);

  console.log('keys pressed while a send is on its way leave only the words that were not sent');
  // The box stays editable during the flight. The acknowledgement used to
  // clear only an exactly unchanged draft, so one keystroke kept the sent words
  // in the box and the next Enter sent them twice. Both composers clear
  // through the shared useDrafts.acknowledge.
  const SENT = 'Sent words';
  const noTextKeys = async (el) => {
    for (const init of [{ key: 'Shift', shiftKey: true }, { key: 'ArrowLeft' }, { key: 'ArrowRight' },
      { key: 'Meta', metaKey: true }]) await key(el, init);
  };
  const flights = [
    ['characters typed after Enter', (el) => type(el, `${SENT} and the next`), 'and the next'],
    ['a character typed right after the sent words', (el) => type(el, `${SENT}!`), '!'],
    ['a new line and more typed after Enter', (el) => type(el, `${SENT}\n\nNext line`), 'Next line'],
    ['Backspace on the sent words', (el) => type(el, SENT.slice(0, -1)), ''],
    ['Backspace several times', (el) => type(el, SENT.slice(0, 3)), ''],
    ['keys that do not change the text', noTextKeys, ''],
    ['the draft rewritten into something else', (el) => type(el, 'Something else entirely'),
      'Something else entirely'],
  ];
  const homeKey = draftKey('studio', 'compose:home');
  const boxes = [
    ['chat box', draft, async () => setDraft(''),
      (flight, said) => h(ChatComposer, { ...base, onSend: (text) => { said.push(text); return flight.promise; } })],
    ['Dashboard box', homeKey, async () => act(async () => useDrafts.getState().clear(homeKey)),
      (flight, said) => h(Composer, { view: { projects: [] }, onAsk: (words) => { said.push(words); return flight.promise; } })],
  ];
  for (const [box, boxKey, empty, composer] of boxes) {
    for (const [what, during, left] of flights) {
      const flight = deferred(); const said = [];
      await empty();
      await render(composer(flight, said));
      await type(field(), SENT);
      await key(field(), {});
      assert.deepEqual(said, [SENT], `${box}, ${what}: Enter sends once`);
      await during(field());
      await act(async () => flight.resolve());
      assert.equal(field().value, left, `${box}, ${what}: what the box holds after the acknowledgement`);
      assert.equal(useDrafts.getState().text[boxKey] ?? '', left, `${box}, ${what}: the stored draft`);
      // The next Enter sends what was typed during the flight, never the sent words again.
      await key(field(), {});
      assert.deepEqual(said, left ? [SENT, left] : [SENT], `${box}, ${what}: no duplicate send`);
      assert.equal(field().value, '', `${box}, ${what}: the second send clears the box`);
    }
  }
  await render(null);

  console.log('a failed upload keeps the original file for retry');
  await setDraft('Upload');
  let uploads = 0;
  await render(h(ChatComposer, { ...base,
    onUpload: async () => { if (++uploads === 1) throw new Error('Upload unavailable'); return attached; },
    onSend: async (_text, files) => assert.deepEqual(files, [attached]),
  }));
  const input = doc.querySelector('input[type="file"]');
  const file = new File(['dummy'], 'retry.txt');
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  await act(async () => input.dispatchEvent(new Event('change', { bubbles: true })));
  assert.equal(useDrafts.getState().attached[draft][0].file, file);
  await click(sendButton());
  assert.equal(uploads, 2);
  assert.equal(field().value, '');

  console.log('new-chat retries reuse the chat, partial uploads and client id');
  let creates = 0, requests = [], uploadCount = 0, failUpload = true, failSend = true;
  transport = async (target, method, data) => {
    if (method === 'agent.list') return { agents: [] };
    if (method === 'chat.create') { creates++; return chat({ id: 'created' }); }
    if (method === 'chat.send') {
      requests.push({ target, ...data });
      if (failSend) throw new Error('Lost acknowledgement');
      return { accepted: true, queued: true, client_id: data.client_id };
    }
    throw new Error(`Unexpected method ${method}`);
  };
  globalThis.fetch = async () => {
    uploadCount++;
    if (failUpload && uploadCount === 2) throw new Error('Upload failed');
    return { ok: true, json: async () => ({ path: `/dummy/file-${uploadCount}` }) };
  };
  const files = [new File(['one'], 'one.txt'), new File(['two'], 'two.txt')];
  const id = D.beginDelivery('new-chat', 'Start', files);
  await assert.rejects(tell('Start', null, { agent: null }, files, id), /Upload failed/);
  failUpload = false;
  await assert.rejects(tell('Start', null, { agent: null }, files, id), /Lost acknowledgement/);
  useFleet.setState({ focus: null }); // Retry remains on the original machine.
  failSend = false;
  await tell('Start', null, { agent: null }, files, id);
  assert.equal(creates, 1);
  assert.equal(uploadCount, 3);
  assert.equal(requests[0].client_id, requests[1].client_id);
  assert.equal(requests[1].target, 'studio');
  assert.deepEqual(requests[0].attachments, requests[1].attachments);
  useFleet.setState({ focus: 'studio' });

  console.log('retiring from another tab preserves an ongoing partial-upload callback');
  const uploading = deferred(), continueUpload = deferred();
  let concurrentUploads = 0;
  const concurrentSends = [];
  transport = async (_host, method, data) => {
    if (method === 'chat.create') return chat({ id: 'ongoing' });
    assert.equal(method, 'chat.send');
    concurrentSends.push(data);
    return { accepted: true, client_id: data.client_id };
  };
  globalThis.fetch = async () => {
    const index = ++concurrentUploads;
    if (index === 2) { uploading.resolve(); await continueUpload.promise; }
    return { ok: true, json: async () => ({ path: `/dummy/ongoing-${index}` }) };
  };
  const ongoing = D.beginDelivery('ongoing-key', 'Both files', files);
  const inFlight = tell('Both files', null, { agent: null }, files, ongoing);
  await uploading.promise;
  const editingTab = await reloadPanel();
  editingTab.supersedeDeliveries('ongoing-key');
  continueUpload.resolve();
  await inFlight;
  D.releaseDelivery(ongoing);
  assert.equal(concurrentUploads, 2);
  assert.deepEqual(concurrentSends[0].attachments, [{ path: '/dummy/ongoing-1' }, { path: '/dummy/ongoing-2' }]);
  assert.equal(concurrentSends[0].chat_id, 'ongoing');
  assert.equal(concurrentSends[0].client_id, ongoing);
  assert.equal((await reloadPanel()).delivery(ongoing), undefined);

  console.log('a repository-less product hint survives initial delivery and reload retry');
  let scopedCreates = 0;
  const scopedRequests = [];
  transport = async (target, method, data) => {
    if (method === 'chat.create') { scopedCreates++; return chat({ id: 'scoped' }); }
    assert.equal(method, 'chat.send');
    scopedRequests.push({ target, ...data });
    if (scopedRequests.length === 1) throw new Error('Acknowledgement lost');
    return { accepted: true, client_id: data.client_id };
  };
  const scopedId = D.beginDelivery('scoped-chat', 'Plan the launch', []);
  await assert.rejects(tell('Plan the launch', { name: 'Quire', repos: [], hosts: ['studio'] },
    { agent: null }, [], scopedId), /Acknowledgement lost/);
  assert.deepEqual(scopedRequests[0], { target: 'studio', chat_id: 'scoped',
    text: 'Plan the launch\n\n(This is about Quire.)', client_id: scopedId });
  const scopedReload = await reloadPanel();
  await scopedReload.tell('Plan the launch', null, { agent: null }, [], scopedId);
  assert.equal(scopedCreates, 1);
  assert.equal(scopedRequests.length, 2);
  assert.deepEqual(scopedRequests[1], scopedRequests[0]);

  console.log('files sent with nothing typed are captioned in the panel language, never a fixed English line');
  // The agent answers in the language its message is in, so the words the panel
  // writes for the person follow the panel's language. The pack's values here
  // are placeholders: the repository holds English only.
  const I18N = await load('lib/i18n');
  const LANG = await load('lib/lang');
  const captionSends = [];
  transport = async (_target, method, data) => {
    if (method === 'chat.create') return chat({ id: `caption-${captionSends.length}` });
    assert.equal(method, 'chat.send');
    captionSends.push(data);
    return { accepted: true, client_id: data.client_id };
  };
  globalThis.fetch = async () => ({ ok: true, json: async () => ({ path: '/dummy/photo.png' }) });
  const photo = [new File(['png'], 'photo.png')];
  const product = { name: 'Quire', repos: [], hosts: ['studio'] };
  const composerSends = [];
  const composerPhoto = { name: 'photo.png', path: '/dummy/photo.png', size: 3 };
  const composerSend = async () => {
    await setDraft('', [composerPhoto]);
    await render(h(ChatComposer, { ...base, onSend: async (text) => { composerSends.push(text); } }));
    await click(sendButton());
  };
  try {
    I18N.setLangPref('en');
    await tell('', null, { agent: null }, photo, D.newDeliveryId());
    await tell('', product, { agent: null }, photo, D.newDeliveryId());
    await composerSend();
    assert.equal(captionSends[0].text, 'Look at the attached file.');
    assert.equal(captionSends[1].text, 'Look at the attached file.\n\n(This is about Quire.)');
    assert.equal(composerSends[0], 'Look at the attached file.');

    I18N.setLangPref('tr');
    LANG.resetPacks({ tr: { 'web/i18n': { strings: { lookAtFile: 'PACK look', aboutProject: 'PACK about {project}' } } } });
    await tell('', null, { agent: null }, photo, D.newDeliveryId());
    await tell('', product, { agent: null }, photo, D.newDeliveryId());
    await composerSend();
    assert.equal(captionSends[2].text, 'PACK look');
    assert.equal(captionSends[3].text, 'PACK look\n\nPACK about Quire');
    assert.equal(composerSends[1], 'PACK look');

    // A pack without the product line: the name alone, not an English sentence.
    LANG.resetPacks({ tr: { 'web/i18n': { strings: { lookAtFile: 'PACK look' } } } });
    await tell('Plan', product, { agent: null }, [], D.newDeliveryId());
    assert.equal(captionSends[4].text, 'Plan\n\n(Quire)');
    for (const said of [...captionSends.slice(2).map((d) => d.text), composerSends[1]]) {
      assert.doesNotMatch(said, /Look at|Have a look|This is about/);
    }
  } finally {
    LANG.resetPacks();
    I18N.setLangPref('system');
  }

  console.log('dashboard edits, files and chips survive an in-flight send');
  const dashboardWait = deferred(); let asks = 0;
  await render(h(Composer, { view: { projects: [] }, onAsk: () => { asks++; return dashboardWait.promise; } }));
  await type(field(), 'Dashboard first');
  await key(field(), { isComposing: true });
  await key(field(), { keyCode: 229 });
  assert.equal(asks, 0);
  await key(field(), {});
  await type(field(), 'Dashboard next');
  await click(doc.querySelector('[aria-label^="Agent:"]'));
  await click([...doc.querySelectorAll('[role="menuitemradio"]')].find((b) => b.textContent === 'No agent'));
  const composeKey = draftKey('studio', 'compose:home');
  await act(async () => useDrafts.getState().setAttached(composeKey, [file]));
  await act(async () => dashboardWait.resolve());
  assert.equal(field().value, 'Dashboard next');
  assert.deepEqual(useDrafts.getState().attached[composeKey], [file]);
  assert.ok(doc.querySelector('[aria-label="Agent: No agent"]'));

  console.log('dashboard chip changes, resets and reloads keep only unchanged retry identities');
  const routingView = { projects: [
    { key: 'quire', name: 'Quire', repos: ['/Users/x/projects/quire'], hosts: ['studio'] },
    { key: 'hush', name: 'Hush', repos: ['/Users/x/projects/hush'], hosts: ['studio'] },
  ] };
  const choose = async (selector, label) => {
    // New chat's settings sit in the list its one model button opens.
    if (!doc.querySelector(selector)) await click(doc.querySelector('[data-draft-head] [data-chat-setting="model"]'));
    await click(doc.querySelector(selector));
    const option = [...doc.querySelectorAll('[role="menuitemradio"]')].find((b) => b.textContent.includes(label));
    assert.ok(option, `missing option ${label}`);
    await click(option);
  };
  for (const [chip, option, expected] of [
    ['Account', 'yakup', { account_id: 'a2' }],
    ['Model', 'Sonnet', { model: 'claude-sonnet-5' }],
    ['Agent', 'No agent', { agent_id: undefined }],
    ['Project', 'Quire', { cwd: '/Users/x/projects/quire' }],
  ]) {
    let panel = await reloadPanel();
    const composeKey = draftKey('studio', 'compose:home');
    panel.useDrafts.getState().clear(composeKey);
    const creates = [], requests = [];
    transport = async (target, method, data) => {
      if (method === 'agent.list') return { agents: [{ id: 'hermes', name: 'hermes', installed: true }] };
      if (method === 'chat.create') { creates.push({ target, ...data }); return chat({ id: `choice-${creates.length}` }); }
      assert.equal(method, 'chat.send');
      requests.push({ target, ...data });
      throw new Error('Acknowledgement lost');
    };
    const mount = async () => {
      const current = panel;
      await render(h(current.Composer, { view: routingView,
        onAsk: (text, project, picks, files, id) => current.tell(text,
          routingView.projects.find((p) => p.key === project), picks, files, id) }));
    };
    await mount();
    await type(field(), `Routing ${chip}`);
    await click(sendButton());
    await click(sendButton());
    assert.equal(creates.length, 1, `${chip}: unchanged retry keeps the chat`);
    assert.equal(requests[0].client_id, requests[1].client_id);
    await choose(`[aria-label^="${chip}:"]`, option);
    await click(sendButton());
    assert.equal(creates.length, 2, `${chip}: changed choice creates a new chat`);
    for (const [key, value] of Object.entries(expected)) assert.equal(creates[1][key], value);
    assert.notEqual(requests[2].client_id, requests[0].client_id);
    assert.equal(panel.delivery(requests[0].client_id), undefined, 'retire the old journal');
    const chosenId = requests[2].client_id;
    panel = await reloadPanel();
    await mount();
    assert.ok(doc.querySelector(`[aria-label="${chip} back to the default"]`), 'restore the selected chip');
    await click(sendButton());
    assert.equal(creates.length, 2, `${chip}: unchanged reload keeps the chat`);
    assert.equal(requests.at(-1).client_id, chosenId);
    await click(doc.querySelector(`[aria-label="${chip} back to the default"]`));
    await click(sendButton());
    assert.equal(creates.length, 3, `${chip}: reset creates a new request`);
    assert.notEqual(requests.at(-1).client_id, chosenId);
    const resetId = requests.at(-1).client_id;
    await choose(`[aria-label^="${chip}:"]`, option);
    await click(doc.querySelector(`[aria-label="${chip} back to the default"]`));
    await click(sendButton());
    assert.equal(creates.length, 4, `${chip}: A to B to A without sending still retires A`);
    assert.notEqual(requests.at(-1).client_id, resetId);
    await choose(`[aria-label^="${chip}:"]`, option);
    transport = async (_target, method, data) => method === 'chat.create' ? chat({ id: 'accepted-choice' })
      : method === 'agent.list' ? { agents: [] } : { accepted: true, client_id: data.client_id };
    await click(sendButton());
    assert.equal(field().value, '');
    assert.deepEqual(panel.draftChoices(panel.useDrafts.getState(), composeKey), {});
    await render(null);
  }

  console.log('a project mention completed on submit clears its acknowledged draft');
  const mentionPanel = await reloadPanel();
  const mentionKey = draftKey('studio', 'compose:home');
  mentionPanel.useDrafts.getState().clear(mentionKey);
  transport = async (_target, method, data) => method === 'chat.create' ? chat({ id: 'mention' })
    : method === 'agent.list' ? { agents: [] } : { accepted: true, client_id: data.client_id };
  await render(h(mentionPanel.Composer, { view: routingView,
    onAsk: (text, project, picks, files, id) => mentionPanel.tell(text,
      routingView.projects.find((p) => p.key === project), picks, files, id) }));
  await type(field(), 'Check this @quire');
  await click(sendButton());
  assert.equal(field().value, '');
  assert.deepEqual(mentionPanel.draftChoices(mentionPanel.useDrafts.getState(), mentionKey), {});
  await render(null);

  console.log('a changed project target cannot resume the previous machine');
  let routingPanel = await reloadPanel();
  routingPanel.useDrafts.getState().clear(draftKey('studio', 'compose:home'));
  const targetCreates = [], targetSends = [];
  transport = async (target, method, data) => {
    if (method === 'agent.list') return { agents: [] };
    if (method === 'chat.create') { targetCreates.push(target); return chat({ id: `target-${targetCreates.length}` }); }
    assert.equal(method, 'chat.send');
    targetSends.push({ target, ...data });
    throw new Error('Acknowledgement lost');
  };
  let targetView = routingView;
  const mountTarget = () => render(h(routingPanel.Composer, { view: targetView,
    onAsk: (text, project, picks, files, id) => routingPanel.tell(text,
      targetView.projects.find((p) => p.key === project), picks, files, id) }));
  await mountTarget();
  await type(field(), 'Follow this project');
  await choose('[aria-label^="Project:"]', 'Quire');
  await click(sendButton());
  await act(async () => routingPanel.fleet.setState({ hosts: { studio: fixtureHost, mini: fixtureHost } }));
  targetView = { projects: [{ ...routingView.projects[0], hosts: ['mini'] }] };
  await mountTarget();
  await click(sendButton());
  assert.deepEqual(targetCreates, ['studio', 'mini']);
  assert.deepEqual(targetSends.map((r) => r.target), ['studio', 'mini']);
  assert.notEqual(targetSends[0].client_id, targetSends[1].client_id);
  await render(null);

  console.log('new-chat effort, folder and permission choices survive reload and route fresh sends');
  for (const [selector, option, expected] of [
    ['[title="Effort"]', 'low', { effort: 'low' }],
    ['[title="Permission mode"]', 'accept-edits', { perm_mode: 'accept-edits' }],
    ['[title="/Users/x/projects"]', 'hush', { cwd: '/Users/x/projects/hush' }],
  ]) {
    let panel = await reloadPanel();
    const newKey = draftKey('studio', 'new');
    panel.useDrafts.getState().clear(newKey);
    const creates = [], requests = [];
    transport = async (target, method, data) => {
      if (method === 'agent.list') return { agents: [] };
      if (method === 'chat.create') { creates.push(data); return chat({ id: `head-${creates.length}` }); }
      assert.equal(method, 'chat.send');
      requests.push(data);
      throw new Error('Acknowledgement lost');
    };
    const mount = async () => {
      const current = panel;
      function FreshChat() {
        const picks = current.useDrafts((s) => current.draftChoices(s, newKey));
        return h(React.Fragment, null,
          h(current.DraftHead, { hostKey: 'studio', picks,
            onPicks: (next) => current.useDrafts.getState().setChoices(newKey, next) }),
          h(current.ChatComposer, { ...base, chat: null, intent: picks,
            onSend: (text, files, id) => current.tell(text, null, picks, files, id) }));
      }
      await render(h(FreshChat));
    };
    await mount();
    await type(field(), `Fresh chat ${option}`);
    await click(sendButton());
    await choose(selector, option);
    await click(sendButton());
    assert.equal(creates.length, 2, 'changed head choices create a fresh chat');
    for (const [key, value] of Object.entries(expected)) assert.equal(creates[1][key], value);
    assert.notEqual(requests[0].client_id, requests[1].client_id);
    panel = await reloadPanel();
    await mount();
    await click(sendButton());
    assert.equal(creates.length, 2);
    assert.deepEqual(requests[2], requests[1], 'unchanged head retry after reload retains its ID');
    await click([...doc.querySelectorAll('button')].find((b) => b.textContent === 'back to defaults'));
    await click(sendButton());
    assert.equal(creates.length, 3, 'resetting the head starts another request');
    await choose(selector, option);
    transport = async (_target, method, data) => method === 'chat.create' ? chat({ id: 'accepted-head' })
      : method === 'agent.list' ? { agents: [] } : { accepted: true, client_id: data.client_id };
    await click(sendButton());
    assert.equal(field().value, '');
    assert.deepEqual(panel.draftChoices(panel.useDrafts.getState(), newKey), {});
    await render(null);
  }

  console.log('upgrading a pending send preserves its ACK identity or blocks an unknown target');
  for (const kind of ['dashboard', 'new-chat']) {
    for (const savedTarget of ['same', 'other-machine', 'unknown-project']) {
      let panel = await reloadPanel();
      const key = draftKey('studio', kind === 'dashboard' ? 'compose:home' : 'new');
      panel.useDrafts.getState().clear(key);
      panel.useDrafts.getState().setText(key, 'Pending before the upgrade');
      const oldId = panel.newDeliveryId();
      const old = { id: oldId, key, signature: JSON.stringify(['Pending before the upgrade', []]),
        told: { host: savedTarget === 'other-machine' ? 'mini' : 'studio', chatId: 'old-chat', title: 'Old chat', at: 1 },
        project: savedTarget === 'unknown-project' ? 'Old project' : null };
      localStorage.setItem('rac.deliveries.v1', JSON.stringify({ [oldId]: old }));
      // An older build had no tab-local recovery fence.
      w.sessionStorage.removeItem('rac.delivery.recovery.v1/' + key);
      const creates = [], requests = [];
      transport = async (target, method, data) => {
        if (method === 'agent.list') return { agents: [] };
        if (method === 'chat.create') { creates.push(data); return chat({ id: 'new-choice' }); }
        assert.equal(method, 'chat.send');
        requests.push({ target, ...data });
        throw new Error('Acknowledgement lost');
      };
      const mount = async () => {
        const current = panel;
        function UpgradedChat() {
          const picks = current.useDrafts((s) => current.draftChoices(s, key));
          return h(React.Fragment, null,
            h(current.DraftHead, { hostKey: 'studio', picks,
              onPicks: (next) => current.useDrafts.getState().setChoices(key, next) }),
            h(current.ChatComposer, { ...base, chat: null, intent: picks,
              onSend: (text, files, id) => current.tell(text, null, picks, files, id) }));
        }
        await render(kind === 'dashboard'
          ? h(current.Composer, { view: { projects: [] },
            onAsk: (text, _project, picks, files, id) => current.tell(text, null, picks, files, id) })
          : h(UpgradedChat));
      };
      await mount();
      await click(sendButton());
      assert.equal(creates.length, 0, 'refreshing never creates a second command');
      if (savedTarget === 'same') {
        assert.equal(requests[0].client_id, oldId);
        assert.equal(requests[0].chat_id, 'old-chat');
        panel = await reloadPanel();
        await mount();
        await click(sendButton());
        assert.deepEqual(requests[1], requests[0], 'another reload after lost ACK still reuses the upgrade ID');
      } else {
        assert.equal(requests.length, 0, 'an unknown target sends nothing');
        assert.match(doc.body.textContent, /unconfirmed target.*Edit its text or choose a setting/);
        assert.equal(panel.delivery(oldId).told.chatId, 'old-chat', 'keep the uncertain journal');
      }
      const accountSelector = kind === 'dashboard' ? '[aria-label^="Account:"]' : '[title="Account this chat will spend"]';
      const setItem = w.Storage.prototype.setItem;
      const uncaught = [];
      const onError = (event) => uncaught.push(event.error);
      w.addEventListener('error', onError);
      const sentBefore = requests.length;
      try {
        w.Storage.prototype.setItem = function (key, value) {
          if (key.startsWith('rac.draft-choices.v1/')) throw new Error('Choice storage unavailable');
          return setItem.call(this, key, value);
        };
        await choose(accountSelector, 'yakup');
        assert.deepEqual(uncaught, [], 'storage errors must stay in the composer');
        assert.match(doc.body.textContent, /Choice storage unavailable/);
        assert.deepEqual(panel.draftChoices(panel.useDrafts.getState(), key), {});
        assert.equal(panel.delivery(oldId).told.chatId, 'old-chat', 'a failed choice preserves the retry ID');
        await click(sendButton());
        assert.equal(requests.length, sentBefore, 'a failed choice cannot send the old settings');
      } finally {
        w.Storage.prototype.setItem = setItem;
        w.removeEventListener('error', onError);
      }
      await choose(accountSelector, 'yakup');
      await click(sendButton());
      assert.equal(creates.length, 1, 'a deliberate saved choice starts a new command');
      assert.equal(creates[0].account_id, 'a2');
      assert.notEqual(requests.at(-1).client_id, oldId);
      assert.equal(panel.delivery(oldId).told.chatId, 'old-chat', 'pre-upgrade tabs can still recover their uncertain send');
      await render(null);
    }
  }

  console.log('a late ACK cannot clear choices or words edited away and back');
  const latePanel = await reloadPanel();
  const lateKey = draftKey('studio', 'new');
  latePanel.useDrafts.getState().clear(lateKey);
  const lateAck = deferred();
  function LateHead() {
    const picks = latePanel.useDrafts((s) => latePanel.draftChoices(s, lateKey));
    return h(React.Fragment, null,
      h(latePanel.DraftHead, { hostKey: 'studio', picks,
        onPicks: (next) => latePanel.useDrafts.getState().setChoices(lateKey, next) }),
      h(latePanel.ChatComposer, { ...base, chat: null, intent: picks, onSend: () => lateAck.promise }));
  }
  await render(h(LateHead));
  await type(field(), 'New choices while sending');
  await click(sendButton());
  await choose('[title="Effort"]', 'low');
  await click([...doc.querySelectorAll('button')].find((b) => b.textContent === 'back to defaults'));
  await act(async () => lateAck.resolve());
  assert.equal(field().value, 'New choices while sending');
  await render(null);

  console.log('existing-chat retry keeps completed uploads through repeated reloads');
  let existing = await reloadPanel();
  const existingFiles = [existing.held(new File(['one'], 'upload-one.txt')),
    existing.held(new File(['two'], 'upload-two.txt'))];
  existing.useDrafts.getState().setText(draft, 'Keep uploads');
  existing.useDrafts.getState().setAttached(draft, existingFiles);
  let existingUploads = 0;
  const existingRequests = [];
  transport = async (_host, method, data) => {
    assert.equal(method, 'chat.send');
    existingRequests.push(data);
    if (existingRequests.length === 1) throw new Error('Acknowledgement lost');
    return { accepted: true, client_id: data.client_id };
  };
  const mountExisting = async () => {
    const current = existing;
    await render(h(current.ChatComposer, { ...base,
      onUpload: async () => {
        if (++existingUploads === 2) throw new Error('Upload interrupted');
        return { path: `/dummy/existing-${existingUploads}`, name: 'dummy.txt' };
      },
      onSend: (text, files, id) => current.send('studio', 'c1', text, files, id),
    }));
  };
  await mountExisting();
  await click(sendButton());
  assert.match(doc.body.textContent, /Upload interrupted/);
  assert.equal(existingRequests.length, 0);
  existing = await reloadPanel();
  await mountExisting();
  await click(sendButton());
  assert.match(doc.body.textContent, /Select upload-two.txt again/);
  const existingInput = doc.querySelector('input[type="file"]');
  Object.defineProperty(existingInput, 'files', { value: [existingFiles[1].file], configurable: true });
  await act(async () => existingInput.dispatchEvent(new Event('change', { bubbles: true })));
  assert.equal(existingUploads, 2, 'reselection keeps the pending signature until submit');
  assert.equal(existing.useDrafts.getState().attached[draft].length, 2);
  await click(sendButton());
  assert.match(doc.body.textContent, /Acknowledgement lost/);
  assert.equal(existingUploads, 3);
  existing = await reloadPanel();
  // Persist the restored list once more, as editing or adding an attachment
  // does. The tray ids and metadata must survive a second reload as well.
  const restoredFiles = existing.useDrafts.getState().attached[draft];
  existing.useDrafts.getState().setAttached(draft, [...restoredFiles]);
  existing = await reloadPanel();
  assert.equal(existing.useDrafts.getState().attached[draft][0].path, existingFiles[0].path);
  await mountExisting();
  assert.equal(field().value, 'Keep uploads');
  await click(sendButton());
  assert.equal(existingUploads, 3);
  assert.deepEqual(existingRequests[1], existingRequests[0]);
  assert.equal(field().value, '');
  assert.equal(existing.useDrafts.getState().attached[draft], undefined);

  console.log('reload retries both new-chat composers with the same chat, files and id');
  for (const kind of ['dashboard', 'new-chat']) {
    let panel = await reloadPanel();
    const key = draftKey('studio', kind === 'dashboard' ? 'compose:home' : 'new');
    const original = new File(['dummy bytes'], `${kind}.png`, { type: 'image/png', lastModified: 101 });
    const initialFiles = kind === 'dashboard' ? [original] : [panel.held(original)];
    panel.useDrafts.getState().setText(key, ''); // Attachment-only drafts must also recover.
    panel.useDrafts.getState().setAttached(key, initialFiles);
    let creates = 0, uploads = 0;
    const requests = [], jobs = new Set();
    transport = async (target, method, data) => {
      if (method === 'agent.list') return { agents: [] };
      if (method === 'chat.create') { creates++; return chat({ id: `${kind}-created` }); }
      if (method === 'chat.send') {
        requests.push({ target, ...data });
        jobs.add(data.client_id);
        if (requests.length === 1) throw new Error('Acknowledgement lost');
        return { accepted: true, queued: true, client_id: data.client_id };
      }
      throw new Error(`Unexpected method ${method}`);
    };
    globalThis.fetch = async () => {
      uploads++;
      return { ok: true, json: async () => ({ path: `/dummy/${kind}.png`, name: original.name, kind: 'image' }) };
    };
    const mount = async () => {
      const current = panel;
      await render(kind === 'dashboard'
        ? h(current.Composer, { view: { projects: [] },
          onAsk: (text, _project, picks, files, id) => current.tell(text, null, picks, files, id) })
        : h(current.ChatComposer, { ...base, chat: null,
          onSend: (text, held, id) => current.tell(text, null, { agent: null }, held.map((a) => a.file ?? a), id) }));
    };
    await mount();
    await click(sendButton());
    assert.match(doc.body.textContent, /Acknowledgement lost/);
    panel = await reloadPanel();
    assert.equal(panel.useDrafts.getState().attached[key][0].missingFile, true);
    assert.equal(panel.delivery(requests[0].client_id).uploaded[0].path, `/dummy/${kind}.png`);
    await mount();
    assert.equal(sendButton().disabled, false);
    await click(sendButton());
    assert.equal(creates, 1, `${kind}: reuse the created chat`);
    assert.equal(uploads, 1, `${kind}: reuse the completed upload`);
    assert.equal(jobs.size, 1, `${kind}: one logical message`);
    assert.deepEqual(requests[1], requests[0]);
    assert.equal(panel.useDrafts.getState().attached[key], undefined);
    assert.equal(panel.delivery(requests[0].client_id), undefined);
  }

  console.log('partial uploads survive reload without sending an incomplete message');
  let panel = await reloadPanel();
  const partialKey = draftKey('studio', 'compose:home');
  const partialFiles = [new File(['one'], 'first.txt', { lastModified: 102 }),
    new File(['two'], 'second.txt', { lastModified: 103 })];
  panel.useDrafts.getState().setText(partialKey, 'Both files');
  panel.useDrafts.getState().setAttached(partialKey, partialFiles);
  let partialCreates = 0, partialUploads = 0, partialId;
  const partialSends = [];
  transport = async (_host, method, data) => {
    if (method === 'agent.list') return { agents: [] };
    if (method === 'chat.create') { partialCreates++; return chat({ id: 'partial' }); }
    if (method === 'chat.send') { partialSends.push(data); return { accepted: true }; }
    throw new Error(`Unexpected method ${method}`);
  };
  globalThis.fetch = async () => {
    if (++partialUploads === 2) throw new Error('Upload interrupted');
    return { ok: true, json: async () => ({ path: `/dummy/partial-${partialUploads}`, name: 'dummy.txt' }) };
  };
  const mountPartial = async () => {
    const current = panel;
    await render(h(current.Composer, { view: { projects: [] },
      onAsk: (text, _project, picks, files, id) => { partialId = id; return current.tell(text, null, picks, files, id); } }));
  };
  await mountPartial();
  await click(sendButton());
  assert.match(doc.body.textContent, /Upload interrupted/);
  assert.equal(panel.delivery(partialId).told.chatId, 'partial');
  panel = await reloadPanel();
  await mountPartial();
  await click(sendButton());
  assert.match(doc.body.textContent, /Select second.txt again/);
  assert.equal(partialCreates, 1);
  assert.equal(partialUploads, 2);
  assert.equal(partialSends.length, 0);
  assert.equal(field().value, 'Both files');
  // Reselect only the missing file through the composer. It replaces its
  // placeholder in place, keeping the first upload and the original id.
  const partialInput = doc.querySelector('input[type="file"]');
  Object.defineProperty(partialInput, 'files', { value: [partialFiles[1]], configurable: true });
  await act(async () => partialInput.dispatchEvent(new Event('change', { bubbles: true })));
  assert.equal(panel.useDrafts.getState().attached[partialKey].length, 2);
  await click(sendButton());
  assert.equal(partialCreates, 1);
  assert.equal(partialUploads, 3);
  assert.equal(partialSends[0].client_id, partialId);
  assert.deepEqual(partialSends[0].attachments.map((a) => a.path), ['/dummy/partial-1', '/dummy/partial-3']);

  console.log('held image URLs belong to mounted previews');
  const image = held(new File(['dummy'], 'picture.png', { type: 'image/png' }));
  const before = made.length;
  await render(h(Tray, { items: [image], hostKey: 'studio', busy: false, onRemove() {} }));
  assert.equal(made.length, before + 1);
  await render(h(Tray, { items: [], hostKey: 'studio', busy: false, onRemove() {} }));
  assert.ok(revoked.includes(made.at(-1)));
  await render(h(Tray, { items: [image], hostKey: 'studio', busy: false, onRemove() {} }));
  await render(null);
  assert.ok(revoked.includes(made.at(-1)));

  console.log('cloud consent, local fallback and scoped late speech');
  w.isSecureContext = true;
  const recognizers = [];
  class Recognizer {
    start() { this.starts = (this.starts ?? 0) + 1; this.onstart?.(); }
    stop() { this.stopped = true; }
    abort() { this.aborted = true; }
    constructor() { recognizers.push(this); }
    result(text) { const result = [{ transcript: text }]; result.isFinal = true; this.onresult?.({ resultIndex: 0, results: [result] }); }
  }
  w.SpeechRecognition = Recognizer;
  let mic;
  const commits = [];
  function Probe({ scope, whisper }) {
    mic = speech.useDictation({ scopeKey: scope, whisper, onCommit: (text) => commits.push([scope, text]) });
    return h(MicButton, { mic });
  }
  speech.setCloudSpeechAllowed(false);
  await render(h(Probe, { scope: 'A' }));
  await act(async () => mic.start());
  assert.equal(recognizers.length, 0);
  assert.ok(doc.querySelector('[role="dialog"]'));
  await act(async () => mic.cancel());
  assert.equal(recognizers.length, 0);
  await act(async () => mic.start());
  await click([...doc.querySelectorAll('button')].find((b) => b.textContent === 'Allow cloud speech'));
  assert.equal(recognizers.length, 1);
  const a = recognizers[0];
  await render(h(Probe, { scope: 'B' }));
  assert.equal(a.stopped, true);
  await act(async () => a.result('Late phrase'));
  assert.deepEqual(commits, [['A', 'Late phrase']]);
  await act(async () => a.onend());
  await act(async () => mic.start());
  await act(async () => a.result('Obsolete phrase'));
  assert.equal(commits.length, 1);
  await act(async () => mic.cancel());
  speech.setCloudSpeechAllowed(false);
  Recognizer.available = async () => 'available';
  Recognizer.install = async () => true;
  await act(async () => mic.start());
  assert.equal(mic.engine, 'local');
  assert.equal(recognizers.at(-1).processLocally, true);
  await act(async () => mic.cancel());
  Recognizer.available = async () => 'downloadable';
  Recognizer.install = async () => { throw new Error('Dummy install failed'); };
  const localCount = recognizers.length;
  await act(async () => mic.start());
  assert.equal(recognizers.length, localCount);
  assert.equal(mic.needsConsent, true);
  await act(async () => mic.cancel());
  const pendingAvailability = deferred();
  Recognizer.available = () => pendingAvailability.promise;
  await act(async () => mic.start());
  await render(h(Probe, { scope: 'C' }));
  await act(async () => pendingAvailability.resolve('available'));
  assert.equal(recognizers.length, localCount);

  console.log('unmount stops speech and finishes in the original draft');
  delete Recognizer.available;
  delete Recognizer.install;
  speech.setCloudSpeechAllowed(true);
  await act(async () => mic.start());
  const leaving = recognizers.at(-1);
  await render(null);
  assert.equal(leaving.stopped, true);
  await act(async () => { leaving.result('Last words'); leaving.onend(); });
  assert.deepEqual(commits.at(-1), ['C', 'Last words']);

  console.log('queued computer phrases keep their original engine and draft');
  speech.setDictateEngine('computer');
  let trackStops = 0, audioNode;
  navigator.mediaDevices = { getUserMedia: async () => ({ getTracks: () => [{ stop() { trackStops++; } }] }) };
  globalThis.AudioContext = class {
    sampleRate = speech.RATE;
    audioWorklet = { addModule: async () => {} };
    createMediaStreamSource() { return { connect() {} }; }
    close() { return Promise.resolve(); }
    resume() { return Promise.resolve(); }
  };
  globalThis.AudioWorkletNode = class {
    port = {};
    constructor() { audioNode = this; }
    disconnect() {}
  };
  const firstPhrase = deferred();
  const computerCalls = [];
  const computerA = { warm() {}, send: async () => {
    computerCalls.push('A');
    return computerCalls.length === 1 ? firstPhrase.promise : 'Second phrase';
  } };
  const computerB = { warm() {}, send: async () => { computerCalls.push('B'); return 'Wrong target'; } };
  await render(h(Probe, { scope: 'computer-A', whisper: computerA }));
  await act(async () => mic.start());
  assert.equal(mic.engine, 'whisper');
  const samples = (level, count) => {
    for (let i = 0; i < count; i++) audioNode.port.onmessage({ data: new Float32Array(128).fill(level) });
  };
  await act(async () => { samples(0.2, 100); samples(0, 130); samples(0.2, 100); });
  await render(h(Probe, { scope: 'computer-B', whisper: computerB }));
  assert.ok(trackStops > 0);
  assert.equal(mic.interim, '');
  await act(async () => firstPhrase.resolve('First phrase'));
  await tick();
  assert.deepEqual(computerCalls, ['A', 'A']);
  assert.deepEqual(commits.slice(-2), [['computer-A', 'First phrase'], ['computer-A', 'Second phrase']]);

  console.log('cancelled microphone permission cannot open a later recording');
  const permission = deferred();
  navigator.mediaDevices.getUserMedia = () => permission.promise;
  await act(async () => mic.start());
  await render(h(Probe, { scope: 'computer-C', whisper: computerB }));
  const beforeStop = trackStops;
  await act(async () => permission.resolve({ getTracks: () => [{ stop() { trackStops++; } }] }));
  assert.ok(trackStops > beforeStop);
  assert.equal(mic.state, 'idle');

  console.log('the box is the dictation’s while words not committed yet are drawn in it');
  delete Recognizer.available;
  delete Recognizer.install;
  speech.setDictateEngine('browser');
  speech.setCloudSpeechAllowed(true);
  await render(h(Probe, { scope: 'interim' }));
  await act(async () => mic.start());
  const hearing = recognizers.at(-1);
  assert.equal(mic.locked, false);
  const interim = Object.assign([{ transcript: 'open the' }], { isFinal: false });
  await act(async () => hearing.onresult({ resultIndex: 0, results: [interim] }));
  assert.equal(mic.interim, 'open the');
  assert.equal(mic.locked, true, 'a key typed now would write the interim words into the draft');
  await act(async () => hearing.result('open the branch'));
  assert.equal(mic.interim, '');
  assert.equal(mic.locked, false);
  await act(async () => mic.cancel());

  console.log('two uploads at once: Send waits for both, and each lands in its own slot');
  transport = async () => ({ accepted: true, queued: false });
  await setDraft('');
  const ups = [];
  const uploadSends = [];
  await render(h(ChatComposer, { ...base,
    onUpload: (file) => { const d = deferred(); ups.push({ file, d }); return d.promise; },
    onSend: async (text, files) => { uploadSends.push(files.map((f) => f.path)); } }));
  const picker = doc.querySelector('input[name="attachments"]');
  const pick = async (name) => {
    Object.defineProperty(picker, 'files', { value: [new File(['dummy'], name, { type: 'text/plain' })], configurable: true });
    await act(async () => picker.dispatchEvent(new Event('change', { bubbles: true })));
  };
  await pick('small.txt');
  await pick('large.txt');
  assert.equal(ups.length, 2);
  await act(async () => ups[0].d.resolve({ path: '/dummy/small.txt', name: 'small.txt' }));
  assert.equal(sendButton().disabled, true, 'the second upload is still on its way');
  await click(sendButton());
  assert.equal(ups.length, 2, 'nothing is uploaded a second time');
  await act(async () => ups[1].d.resolve({ path: '/dummy/large.txt', name: 'large.txt' }));
  assert.equal(sendButton().disabled, false);
  await click(sendButton());
  assert.deepEqual(uploadSends, [['/dummy/small.txt', '/dummy/large.txt']]);
  assert.deepEqual(useDrafts.getState().attached[draft] ?? [], [], 'both left the tray with the message');

  console.log('a stop that did not reach the computer says so under the box');
  await render(h(ChatComposer, { ...base, busy: true, onSend: async () => {},
    onInterrupt: () => Promise.reject(Object.assign(new Error('offline'), { code: 'offline' })) }));
  await click(doc.querySelector('button[aria-label="Stop"]'));
  await tick();
  assert.match(doc.body.textContent, /Could not send/);

  console.log('all send and dictation regressions passed');
} finally {
  await act(async () => root.unmount());
  dom.window.close();
  URL.createObjectURL = createURL;
  URL.revokeObjectURL = revokeURL;
  rmSync(out, { recursive: true, force: true });
}
