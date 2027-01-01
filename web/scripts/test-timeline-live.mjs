#!/usr/bin/env node
/** What a conversation says is still going, and what a failed press says.
 *
 *     cd web && node scripts/test-timeline-live.mjs
 *
 *  The Timeline in jsdom:
 *  - a tool a turn left without a result (the turn was stopped, or ended in an
 *    error) is over once that turn is: its run of steps does not turn, tick or
 *    say it is running, whether or not a later turn is running;
 *  - a queued message's Send now that the computer refused says why beside the
 *    button, and the message is still queued.
 */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'timeline-live');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', { url: 'http://localhost/' });
const w = dom.window;
for (const name of ['window', 'document', 'localStorage', 'HTMLElement', 'Element', 'Node', 'Event', 'MouseEvent']) {
  globalThis[name] = w[name];
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let root;
try {
  await build({
    stdin: { contents: "export { Timeline } from './src/components/Timeline';", resolveDir: web },
    outfile: join(out, 'bundle.mjs'),
    bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
    loader: { '.png': 'dataurl', '.css': 'empty' }, define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
  });
  const { Timeline } = await import(pathToFileURL(join(out, 'bundle.mjs')));
  const { createElement: h, act } = await import('react');
  const { createRoot } = await import('react-dom/client');
  root = createRoot(document.getElementById('root'));
  const show = (items, busy, extra = {}) => act(async () => root.render(h(Timeline, { hostKey: 'studio', items, busy, onRespond() {}, ...extra })));
  const press = (el) => act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); });

  const user = (id, ts, text, queued = false) => ({ kind: 'user', id, ts, text, attachments: [], queued });
  const tool = (id, ts, command, running) => ({ kind: 'tool', id, ts, tool: 'Bash', input: { command }, output: running ? null : 'ok', isError: false, running });
  // The first turn was stopped while its build was still running: no result came.
  const stopped = [
    user('s1', 1, 'Build it'),
    tool('t1', 2, 'npm run build', true),
    { kind: 'error', id: 'e1', ts: 3, message: 'The turn was stopped.' },
  ];
  const runs = () => [...document.querySelectorAll('[data-steps]')];
  const live = (steps) => !!steps.querySelector('.dv-shimmer');

  // ── a finished turn's steps are over ──────────────────────────────────────
  await show(stopped, false);
  assert.equal(runs().length, 1);
  assert.equal(live(runs()[0]), false, 'nothing is running once the turn is over');
  await press(runs()[0].querySelector('button[aria-expanded]'));
  assert.equal(document.querySelector('[data-running]'), null, 'the tool it left open is not drawn as running');

  // …and while the next turn runs, only that turn's steps are live.
  await show([...stopped, user('s2', 4, 'Try again'), tool('t2', 5, 'npm run build', true)], true);
  assert.equal(runs().length, 2);
  assert.equal(live(runs()[0]), false, "the stopped turn's steps stay over");
  assert.equal(live(runs()[1]), true, "the running turn's steps are live");

  // ── a refused Send now says so ────────────────────────────────────────────
  const queued = [user('s42', 6, 'Also update the readme', true)];
  const refusal = Object.assign(new Error('That message is no longer waiting.'), { code: 'not_queued' });
  await show(queued, true, { chatId: 'c1', onSendNow: async () => { throw refusal; } });
  const sendNow = document.querySelector('button[data-send-now]');
  assert.ok(sendNow, 'a queued message offers Send now');
  await press(sendNow);
  await act(() => new Promise((r) => setTimeout(r, 0)));
  const said = document.querySelector('[data-send-now-error]');
  assert.equal(said?.getAttribute('role'), 'alert', 'a refused press says so');
  assert.ok(said.textContent.length > 0, '…in words');
  assert.ok(document.querySelector('button[data-send-now]') && !document.querySelector('button[data-send-now]').disabled,
    '…and the message is still queued, with its button');

  console.log('Timeline: a finished turn is over, and a refused Send now says why');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
