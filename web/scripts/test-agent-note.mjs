#!/usr/bin/env node
/** A note another agent sent into a chat is one line until opened.
 *
 *     cd web && npm test
 *
 *  The daemon stores a `divan chat send --from-chat` message as a
 *  `message.user` with `from_chat` and `from_name`. Folded the way a reconnect
 *  and a live event are, it is drawn as one collapsed line naming the sending
 *  agent, not as the person's bubble; a click opens the full text. A message
 *  without the mark keeps its bubble, and the reply below it is drawn as usual.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'agent-note');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/Timeline.tsx', 'src/lib/timeline.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
Object.assign(globalThis, {
  window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
  localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true,
});
const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const { Timeline } = await import(pathToFileURL(join(out, 'src/components/Timeline.js')));
const { apply } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')));
const { setLangPref } = await import(pathToFileURL(join(out, 'src/lib/i18n.js')));
const { clearPacks, setPacks } = await import(pathToFileURL(join(out, 'src/lib/lang.js')));

const NOTE = 'Planner here. Please review PR 12 before the release.\nThe failing test is in web/scripts.';
const MINE = 'What is left on the release?';
let seq = 0;
const fold = (events) => events.reduce((items, e) => apply(items, { seq: ++seq, ts: 1000 + seq, ...e }), []);
const user = (text, more = {}) => ({ event: 'message.user', data: { text, attachments: [], ...more } });
const reply = (text) => ({ event: 'message.assistant', data: { text, segment: 0 } });

const root = createRoot(document.getElementById('root'));
const show = (items) => act(async () => root.render(h(Timeline, { items, hostKey: 'test', onRespond: () => {} })));
const notes = () => [...document.querySelectorAll('[data-agent-note]')];

const items = fold([user(MINE), user(NOTE, { from_chat: 'c-planner', from_name: 'Planner' }), reply('Reviewed PR 12.')]);
assert.deepEqual(items[1].from, { chat: 'c-planner', name: 'Planner' });
assert.equal(items[0].from, undefined, 'the person\'s own message carries no mark');
await show(items);
{
  const [n] = notes();
  assert.ok(n, 'the marked message is drawn as a note');
  assert.equal(notes().length, 1, 'the person\'s message is not');
  assert.equal(n.dataset.agentNote, 'c-planner');
  const row = n.querySelector('button[aria-expanded]');
  assert.equal(row.type, 'button');
  assert.equal(row.getAttribute('aria-expanded'), 'false');
  assert.equal(row.textContent, 'Note from Planner', 'one line naming the sending agent');
  const title = n.querySelector('[data-agent-note-title]');
  assert.equal(title.style.whiteSpace, 'nowrap');
  assert.equal(title.style.textOverflow, 'ellipsis');
  assert.equal(n.textContent, row.textContent, 'closed, nothing but the line is drawn');
  assert.ok(!document.body.textContent.includes('Please review PR 12'));
  assert.ok(document.body.textContent.includes(MINE), 'the person\'s bubble is still drawn');
  assert.ok(document.body.textContent.includes('Reviewed PR 12.'), 'the reply is drawn normally');

  await act(async () => row.click());
  assert.equal(row.getAttribute('aria-expanded'), 'true');
  const detail = document.getElementById(row.getAttribute('aria-controls'));
  assert.ok(detail && n.contains(detail), 'the text opens inline, under its line');
  assert.equal(detail.textContent, NOTE, 'the full text');

  await act(async () => row.click());
  assert.equal(row.getAttribute('aria-expanded'), 'false');
  assert.equal(n.textContent, row.textContent);
}

// Queued behind a running turn, it says so on the same line.
await show(fold([user(NOTE, { from_chat: 'c2', from_name: 'Builder', queued: true })]));
assert.match(notes()[0].querySelector('button').textContent, /Note from Builder\s*queued/);

// And both strings follow an installed language pack.
setPacks('tr', { 'web/i18n': { strings: { anNote: 'Message from {name}', timelineQueued: 'waiting' } } });
setLangPref('tr');
await show(fold([user(NOTE, { from_chat: 'c2', from_name: 'Builder', queued: true })]));
assert.match(notes()[0].querySelector('button').textContent, /Message from Builder\s*waiting/);
setLangPref('en');
clearPacks();

await act(async () => root.unmount());
dom.window.close();
console.log('Agent notes: all good');
