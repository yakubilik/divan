#!/usr/bin/env node
/** A handover in the panel (daemon captcha.py, `divan handover`): an agent's
 *  browser waiting on the person's hands, done in a card in the chat.
 *
 *   - the card comes from the chat's `handover.open` / `handover.closed`
 *     events, and once over it is one line saying how it ended;
 *   - what the keyboard did reaches the page key by key: a character typed, a
 *     Backspace, a word the keyboard corrected, a paste longer than one
 *     action carries, an emoji taken off whole;
 *   - input goes one call at a time, in the order it was made, a few actions
 *     together while a call is out, never across two frames in one call, and
 *     a refused call drops what waited behind it; only a tap, a drag or a
 *     scroll names a frame, so typing is never refused for an old picture;
 *   - after a tap or an Enter a phone's keyboard follows the page;
 *   - the reading of the keys and fingers is one file, kept byte for byte in
 *     the phone app and here.
 *
 *  Run: node scripts/test-handover.mjs
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'handover');

assert.equal(readFileSync(join(web, 'src/lib/captcha.ts'), 'utf8'),
  readFileSync(join(web, '..', 'app/src/captcha.ts'), 'utf8'), 'web/src/lib/captcha.ts and app/src/captcha.ts differ');

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), ['src/components/Timeline.tsx', 'src/lib/timeline.ts', 'src/lib/captcha.ts',
  'src/vite-env.d.ts', '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck'], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => spec.endsWith('.js') ? m : `${a}${spec}.js${z}`));
}
const { typedActions, inputQueue, keyboardAfter, swipeToScroll } = await import(pathToFileURL(join(out, 'src/lib/captcha.js')));

// ── the keys ────────────────────────────────────────────────────────────────
const text = (s) => ({ type: 'text', text: s });
const bs = { type: 'key', key: 'Backspace' };
assert.deepEqual(typedActions('', 'a'), [text('a')]);
assert.deepEqual(typedActions('ab', 'a'), [bs]);
assert.deepEqual(typedActions('teh', 'the '), [bs, bs, text('he ')], 'a corrected word is taken back and typed again');
const long = 'x'.repeat(2500);
assert.deepEqual(typedActions('', long).map((a) => a.text.length), [1024, 1024, 452], 'a long paste is split, never cut');
assert.deepEqual(typedActions('ok\u{1F600}', 'ok'), [bs], 'one Backspace takes off one emoji');
assert.deepEqual(typedActions('same', 'same'), []);

// ── the order ───────────────────────────────────────────────────────────────
{
  const calls = [];
  let release = [];
  const send = inputQueue((actions, frame) => {
    calls.push({ actions: actions.map((a) => a.text ?? a.type), frame });
    return new Promise((done, fail) => release.push({ done, fail }));
  }, (e) => calls.push({ failed: e.code }));
  const flush = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)); };
  send([{ type: 'tap' }], 7);
  send([text('a')], 7);
  send([text('b')], 8);
  send([{ type: 'scroll' }], 8);
  await flush();
  assert.deepEqual(calls, [{ actions: ['tap'], frame: 7 }], 'nothing more goes while a call is out');
  release.shift().done();
  await flush();
  assert.deepEqual(calls[1], { actions: ['a', 'b'], frame: undefined },
    'what waited goes together, and keys name no frame, whatever picture they were typed over');
  release.shift().done();
  await flush();
  assert.deepEqual(calls[2], { actions: ['scroll'], frame: 8 }, 'a scroll keeps the frame it was made on');
  send(Array.from({ length: 25 }, (_, i) => text(String(i))), 9);
  send([text('lost')], 9);
  release.shift().done();
  await flush();
  assert.equal(calls[3].actions.length, 20, 'at most twenty actions a call');
  release.shift().fail({ code: 'closed' });
  await flush();
  assert.deepEqual(calls[4], { failed: 'closed' });
  assert.equal(calls.length, 5, 'a refused call drops what waited behind it');
  send([{ type: 'tap' }], 10);
  await flush();
  assert.deepEqual(calls[5], { actions: ['tap'], frame: 10 }, 'and the next one goes');
}

// ── a phone's keyboard after a tap ──────────────────────────────────────────
{
  const asked = { frame: 7, at: 1000 };
  assert.equal(keyboardAfter(asked, { frame: 7, focus: {} }, 1100), null, 'the picture the tap was made on says nothing');
  assert.equal(keyboardAfter(asked, { frame: 8, focus: { x: 0.2 } }, 1100), 'open', 'a field the tap focused brings it up');
  assert.equal(keyboardAfter(asked, { frame: 8, focus: null }, 1500), null, 'no field yet, a moment after, is no answer');
  assert.equal(keyboardAfter(asked, { frame: 9, focus: null }, 2100), 'close', 'still none a second after puts it away');
  assert.deepEqual(swipeToScroll({ type: 'drag', points: [[0.5, 0.6, 0], [0.5, 0.55, 40], [0.52, 0.4, 90]] }, 400, 800),
    { type: 'scroll', x: 0.5, y: 0.6, dx: -8, dy: 160 }, 'a finger swiped up scrolls the page down by as far as it went');
  assert.deepEqual(swipeToScroll({ type: 'tap', x: 0.1, y: 0.2 }, 400, 800), { type: 'tap', x: 0.1, y: 0.2 }, 'a tap stays a tap');
}

// ── the card ────────────────────────────────────────────────────────────────
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
  localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });
const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const { Timeline } = await import(pathToFileURL(join(out, 'src/components/Timeline.js')));
const { apply } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')));
const ev = (event, data, seq) => ({ seq, chat_id: 'c', event, data, ts: 1_790_000_000 + seq });
const opened = ev('handover.open', { handover_id: 'h1', reason: 'login', url: 'https://accounts.google.com/v3/signin',
  title: 'Sign in', deadline: 0 }, 1);
let items = apply([], opened);
assert.equal(items[0].kind, 'handover');
assert.equal(items[0].closed, null);

const root = createRoot(document.getElementById('root'));
const said = () => document.getElementById('root').textContent;
await act(async () => root.render(h(Timeline, { hostKey: 'test', items, onRespond: async () => {} })));
assert.ok(document.querySelector('[data-handover-card="h1"]'), 'an open handover is a card');
assert.match(said(), /A sign-in for you/);
assert.match(said(), /accounts\.google\.com/);
assert.match(said(), /Give up/);

assert.equal(apply(items, ev('handover.closed', { handover_id: 'other', state: 'done' }, 2)), items, 'another one changes nothing');
for (const [state, line] of [['done', /Signed in/], ['timeout', /Nobody came in time/], ['dropped', /Ended when the computer restarted/]]) {
  const closed = apply(items, ev('handover.closed', { handover_id: 'h1', reason: 'login', state }, 2));
  await act(async () => root.render(h(Timeline, { hostKey: 'test', items: closed, onRespond: async () => {} })));
  assert.ok(!document.querySelector('[data-handover-card]'), 'a closed one is no longer the page');
  assert.match(said(), line);
}

// ── where the page is ───────────────────────────────────────────────────────
const { where } = await import(pathToFileURL(join(out, 'src/components/Handover.js')));
assert.equal(where('blob:https://bank.example/9f1c2e'), 'bank.example', 'a blob page is where it was made');
assert.equal(where('https://accounts.google.com.evil.example/x'), 'accounts.google.com.evil.example');
const untitled = apply([], ev('handover.open', { handover_id: 'h2', reason: 'login', url: 'data:text/html,<p>hi</p>',
  title: 'accounts.google.com', deadline: 0 }, 1));
await act(async () => root.render(h(Timeline, { hostKey: 'test', items: untitled, onRespond: async () => {} })));
assert.ok(!said().includes('accounts.google.com'), 'the page’s own title is never said where its host goes');
assert.match(said(), /unknown/);

// ── done, once the computer has it ──────────────────────────────────────────
const { useFleet } = await import(pathToFileURL(join(out, 'src/lib/fleet.js')));
const finished = [];
let reach = false;
useFleet.setState({ call: async (key, type, data) => {
  if (type !== 'handover.finish') throw new Error(`not asked for here: ${type}`);
  finished.push(data);
  if (!reach) throw Object.assign(new Error('That computer did not answer'), { code: 'timeout' });
  return {};
} });
await act(async () => root.render(h(Timeline, { hostKey: 'test', items, onRespond: async () => {} })));
const doneButton = () => [...document.querySelectorAll('[data-handover-card="h1"] button')].find((b) => b.textContent.trim() === 'Done');
await act(async () => { doneButton().click(); await new Promise((r) => setTimeout(r, 0)); });
assert.equal(finished.length, 1);
assert.ok(document.querySelector('[data-handover-card="h1"]'), 'a Done that did not reach the computer leaves the card open');
assert.ok(document.querySelector('[data-handover-card="h1"] [role="alert"]'), '…says so');
assert.equal(doneButton().disabled, false, '…and can be pressed again');
reach = true;
await act(async () => { doneButton().click(); await new Promise((r) => setTimeout(r, 0)); });
assert.ok(!document.querySelector('[data-handover-card]'), 'one that reached it closes the card');
assert.match(said(), /Signed in/);

await act(async () => root.unmount());
dom.window.close();
rmSync(out, { recursive: true, force: true });
console.log('Handovers: all good');
