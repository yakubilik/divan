#!/usr/bin/env node
/** Agent work is a pulsing avatar, not step rows (ticket 732).
 *
 *  While a turn runs, the agent's face beside the pending reply pulses and no
 *  tool or step row is drawn; when the turn ends the pulse is gone and only
 *  what the agent said is left. Approvals, errors and attachments still show,
 *  and an old chat full of tool events draws none of them. The events
 *  themselves are untouched: this is only what the timeline draws.
 *
 *     cd web && npm test */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'working-avatar');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), ['src/components/Timeline.tsx', 'src/lib/timeline.ts', 'src/vite-env.d.ts', '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck'], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => spec.endsWith('.js') ? m : `${a}${spec}.js${z}`));
}
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement, localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });
const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const { Timeline } = await import(pathToFileURL(join(out, 'src/components/Timeline.js')));
const { apply } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')));
const root = createRoot(document.getElementById('root'));
const now = Date.now() / 1000;
const ev = (event, data, seq) => ({ seq, chat_id: 'c', event, data, ts: now - 60 + seq });
const fold = (evs) => evs.reduce(apply, []);
const face = h('img', { src: '/hermes.png', alt: 'Hermes', 'data-face': '' });
const show = (items, busy) => act(async () => root.render(h(Timeline, { hostKey: 'test', items, busy, face, onRespond: async () => {} })));
const text = () => document.getElementById('root').textContent;
// Anything a tool or a thought used to be drawn as: the run's summary line,
// its rows, the spinner and the "Thinking…" line.
const stepRows = () => document.querySelectorAll('[data-steps], [data-step], .dv-step, .dv-steps, .dv-loader').length;
const pulsing = () => document.querySelectorAll('.dv-avatar--working').length;

const turn = [
  ev('message.user', { text: 'how big is the repo?' }, 1),
  ev('thinking.delta', { text: 'I should count the files' }, 2),
  ev('tool.use', { id: 'a', tool: 'Bash', input: { command: 'du -sh .' } }, 3),
];

// 1. While the turn runs: a pulsing face, the agent's own, and no step row.
await show(fold(turn), true);
assert.equal(stepRows(), 0, 'no tool or step row while the tool runs');
assert.equal(pulsing(), 1, 'the agent avatar pulses while the turn runs');
assert.ok(document.querySelector('.dv-avatar--working [data-face]'), 'the pulse is on the face the chat passed in');
assert.ok(!/du -sh|Bash|Thinking|count the files/.test(text()), `no trace of the tool or the thought: ${text()}`);

const answered = [...turn, ev('tool.result', { id: 'a', output: '42M\t.' }, 4), ev('text.delta', { text: 'It is 42 MB.' }, 5)];
await show(fold(answered), true);
assert.equal(stepRows(), 0, 'no step row once the tool is done');
assert.equal(pulsing(), 1, 'still one pulsing face while the reply streams');
const rows = [...document.getElementById('root').firstChild.children];
const reply = rows.findIndex((r) => r.textContent.includes('It is 42 MB.'));
assert.ok(reply >= 0 && rows[reply + 1]?.querySelector('.dv-avatar--working'), 'the face sits right by the pending reply');

// A message queued behind the turn stays under the face, not over it.
await show(fold([...answered, ev('message.user', { text: 'and the tests?', queued: true }, 6)]), true);
const last = document.getElementById('root').firstChild.lastElementChild;
assert.ok(last.textContent.includes('and the tests?') && !last.querySelector('.dv-avatar--working'), 'a queued message waits under the face');

// After turn.done: the pulse is gone and the reply is what is left.
const done = [...answered, ev('message.assistant', { text: 'It is 42 MB.' }, 6), ev('turn.done', { duration_ms: 3000 }, 7)];
await show(fold(done), false);
assert.equal(pulsing(), 0, 'the animation stops when the turn ends');
assert.equal(document.querySelectorAll('[data-waiting]').length, 0, 'no working row after the turn');
assert.equal(stepRows(), 0, 'no step row after the turn');
assert.ok(text().includes('It is 42 MB.'), 'the reply text is shown');
assert.ok(!/du -sh|Bash|42M\t|count the files/.test(text()), 'nothing of the tool is left');

// A steered message mid-tool: still exactly one working face.
await show(fold([...turn, ev('message.user', { text: 'wait, stop' }, 4)]), true);
assert.equal(pulsing(), 1, 'one working face with a steered message');

// No face passed (a panel without an agent mark): a plain glyph still pulses.
await act(async () => root.render(h(Timeline, { hostKey: 'test', items: fold(turn), busy: true, onRespond: async () => {} })));
assert.equal(pulsing(), 1, 'the fallback glyph pulses');

// 3. An approval request and a turn error still appear.
const asking = [...turn, ev('approval.request', { request_id: 'r1', tool: 'Bash', input: { command: 'rm -rf build' }, preview: 'rm -rf build' }, 4)];
await show(fold(asking), true);
assert.ok(text().includes('Permission needed') && text().includes('rm -rf build'), 'the approval request is drawn');
assert.ok([...document.querySelectorAll('button')].some((b) => b.textContent === 'Allow'), 'it can be answered');
assert.equal(pulsing(), 0, 'a turn waiting on the owner is not shown as working');
assert.equal(stepRows(), 0, 'no step row beside the approval');
await show(fold([...turn, ev('turn.error', { message: 'The model is overloaded' }, 4)]), false);
assert.ok(text().includes('The model is overloaded'), 'the turn error is drawn');
assert.equal(pulsing(), 0, 'no pulse after an error');
assert.equal(stepRows(), 0, 'no step row beside the error');

// Attachments the agent produces still show.
await show(fold([...turn, ev('tool.result', { id: 'a', output: 'ok' }, 4),
  ev('message.assistant', { text: 'Here is the report.', attachments: [{ name: 'report.pdf', path: '/tmp/report.pdf', mime: 'application/pdf', size: 1200 }] }, 5),
  ev('turn.done', {}, 6)]), false);
assert.ok(text().includes('report.pdf'), 'the attachment is drawn');

// 4. An old chat with many tool runs: no step rows, every answer.
const old = [];
let seq = 1;
for (let t = 0; t < 5; t++) {
  old.push(ev('message.user', { text: `question ${t}` }, seq++));
  for (let k = 0; k < 4; k++) {
    old.push(ev('tool.use', { id: `${t}-${k}`, tool: k % 2 ? 'Read' : 'Edit', input: { file_path: `/src/f${k}.ts`, old_string: 'a', new_string: 'b' } }, seq++));
    old.push(ev('tool.result', { id: `${t}-${k}`, output: 'done', is_error: k === 3 }, seq++));
  }
  old.push(ev('message.assistant', { text: `answer ${t}` }, seq++));
  old.push(ev('turn.done', {}, seq++));
}
const items = fold(old);
assert.equal(items.filter((i) => i.kind === 'tool').length, 20, 'the tool events are still in the folded data');
await show(items, false);
assert.equal(stepRows(), 0, 'an old chat draws no step rows');
for (let t = 0; t < 5; t++) assert.ok(text().includes(`answer ${t}`), `answer ${t} is shown`);
assert.ok(!/f0\.ts|f1\.ts|Edit|Read/.test(text()), 'no tool names or files from the old runs');

await act(async () => root.unmount());
rmSync(out, { recursive: true, force: true });
console.log('ok: agent work is a pulsing avatar, never step rows');
