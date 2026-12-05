#!/usr/bin/env node
/** A widget tool call is drawn in the panel as its card (`components/Widget.tsx`).
 *
 *  Every card renders through the real Timeline from the phone's fixtures; a
 *  call whose input cannot be drawn, or that the server refused, stays a step;
 *  an option clicked is sent as the person's message, its label as the text. */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'widgets');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), ['src/components/Timeline.tsx', 'src/components/Widget.tsx', 'src/lib/timeline.ts', 'src/vite-env.d.ts', '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck'], { cwd: web, stdio: 'inherit' });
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
const { Widget } = await import(pathToFileURL(join(out, 'src/components/Widget.js')));
const { apply } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')));
const root = createRoot(document.getElementById('root'));
const F = JSON.parse(readFileSync(join(web, '..', 'app', 'scripts', 'fixtures', 'widgets.json'), 'utf8'));

let seq = 0;
const ev = (event, data) => ({ event, seq: ++seq, ts: seq, chat_id: 'c', data });
const call = (tool, input, bad = false) => {
  const id = `x${seq}`;
  return [ev('tool.use', { id, tool, input }), ev('tool.result', { id, output: bad ? 'Not shown' : 'Shown', is_error: bad })];
};
const P = 'mcp__widgets__';
const keys = Object.keys(F);
const events = keys.flatMap((k) => call(P + (k.startsWith('chart_') ? 'chart_display_v0' : k), F[k]));
let items = events.reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {} })));
const cards = document.querySelectorAll('[data-widget]').length;
const text = document.getElementById('root').textContent;
// Links and images are drawn without a frame of their own; the rest each have one.
assert.equal(cards, keys.length - 2, `cards drawn: ${cards}`);
for (const word of ['Shakshuka', 'Capitals of Europe', 'Monthly visitors', 'Moving Thursday', 'Lisbon', 'PostgreSQL',
                    'Pair the phone', 'Download Python', 'Which plan', 'Porto', 'Coffee nearby', 'Onde fica', 'A placeholder from a url']) {
  assert.ok(text.includes(word), word);
}
assert.ok(document.querySelectorAll('svg path').length >= 4, 'the donut is drawn');

// Not drawable, or refused: a step like any other tool call.
items = [...call(P + 'recipe_display_v0', { title: 'x', ingredients: [], steps: [] }),
         ...call(P + 'message_compose_v1', { body: 'Refused draft' }, true)].reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {} })));
assert.equal(document.querySelectorAll('[data-widget]').length, 0);
assert.ok(!document.getElementById('root').textContent.includes('Refused draft'));

// An option clicked is the person's next message.
const sent = [];
await act(async () => root.render(h(Widget, { tool: P + 'options_card_display_v0', input: F.options_card_display_v0, hostKey: 'h', onSend: (t) => sent.push(t) })));
await act(async () => document.querySelector('[data-option="1"]').click());
assert.deepEqual(sent, ['SQLite']);
assert.ok(document.querySelector('[data-option="0"]').disabled, 'one choice only');

// The quiz is checked here.
await act(async () => root.render(h(Widget, { tool: P + 'quiz_display_v0', input: F.quiz_display_v0, hostKey: 'h' })));
await act(async () => document.querySelector('[data-option="1"]').click());
assert.ok(document.getElementById('root').textContent.includes('Lisbon has been the capital'), 'explanation after an answer');

await act(async () => root.unmount());
rmSync(out, { recursive: true, force: true });
console.log('widget cards: ok');
process.exit(0);
