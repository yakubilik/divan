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
 *     a refused call drops what waited behind it;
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
const { typedActions, inputQueue } = await import(pathToFileURL(join(out, 'src/lib/captcha.js')));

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
  send([text('b')], 7);
  send([text('c')], 8);
  await flush();
  assert.deepEqual(calls, [{ actions: ['tap'], frame: 7 }], 'nothing more goes while a call is out');
  release.shift().done();
  await flush();
  assert.deepEqual(calls[1], { actions: ['a', 'b'], frame: 7 }, 'what waited goes together, on its own frame');
  release.shift().done();
  await flush();
  assert.deepEqual(calls[2], { actions: ['c'], frame: 8 });
  send(Array.from({ length: 25 }, (_, i) => text(String(i))), 9);
  send([text('lost')], 9);
  release.shift().done();
  await flush();
  assert.equal(calls[3].actions.length, 20, 'at most twenty actions a call');
  release.shift().fail({ code: 'stale_frame' });
  await flush();
  assert.deepEqual(calls[4], { failed: 'stale_frame' });
  assert.equal(calls.length, 5, 'a refused call drops what waited behind it');
  send([text('again')], 10);
  await flush();
  assert.deepEqual(calls[5], { actions: ['again'], frame: 10 }, 'and the next one goes');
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

await act(async () => root.unmount());
dom.window.close();
rmSync(out, { recursive: true, force: true });
console.log('Handovers: all good');
