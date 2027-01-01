#!/usr/bin/env node
/** The Terminal tab says why a shell did not open, and drawing a shell again
 *  types nothing into it.
 *
 *     cd web && node scripts/test-shell-pane.mjs
 *
 *  `Shells` in jsdom over a fleet whose `call` is a fake, drawn by a view that
 *  stands in for xterm.js the way it behaves: what is written is read a moment
 *  later, and a device-attributes query in it is answered as keyboard input.
 *  - a computer that refuses the shell (too many open, or no terminal on that
 *    system) has its sentence shown over the pane, as an alert;
 *  - leaving the tab and coming back draws what the shell printed again, and
 *    the view's answers to the old queries in it are not sent to the shell;
 *    what is typed after that is.
 */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'shell-pane');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: 'http://localhost/', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of ['window', 'document', 'localStorage', 'sessionStorage', 'HTMLElement', 'Element', 'Node',
                    'Event', 'KeyboardEvent', 'MouseEvent', 'getComputedStyle', 'requestAnimationFrame',
                    'cancelAnimationFrame', 'location', 'history']) {
  globalThis[name] = w[name];
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let root;
try {
  await build({
    stdin: {
      contents: [
        "export { Shells } from './src/components/Shells';",
        "export { setViewFactory, onTermEvent, useShells } from './src/lib/term';",
        "export { useFleet, hostKey } from './src/lib/fleet';",
        "export { RacClient } from './src/lib/ws';",
      ].join('\n'),
      resolveDir: web,
    },
    outfile: join(out, 'bundle.mjs'),
    bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
    loader: { '.png': 'dataurl' }, define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
    // xterm.js itself is not loaded: the view below stands in for it.
    plugins: [{ name: 'no-xterm', setup(b) {
      b.onResolve({ filter: /xterm-view$/ }, (a) => ({ path: a.path, namespace: 'no-xterm' }));
      b.onLoad({ filter: /.*/, namespace: 'no-xterm' }, () => ({ contents: 'export function createView() { throw new Error("no xterm here"); }', loader: 'js' }));
    } }],
  });
  const M = await import(pathToFileURL(join(out, 'bundle.mjs')));
  const { createElement: h, act } = await import('react');
  const { createRoot } = await import('react-dom/client');

  /** A device-attributes query, and what a terminal answers to it. */
  const QUERY = '\x1b[c';
  const ANSWER = '\x1b[?1;2c';
  const views = [];
  M.setViewFactory(async (el) => {
    const v = {
      el, text: '', data: [], cols: 80, rows: 24,
      write(d, done) {
        // Read a moment later, as xterm.js reads what it is given.
        setTimeout(() => {
          v.text += d;
          if (d.includes(QUERY)) for (const fn of v.data) fn(ANSWER);
          done?.();
        }, 5);
      },
      onData(fn) { v.data.push(fn); },
      onResize() {}, fit() {}, focus() {}, dispose() {},
      type(d) { for (const fn of v.data) fn(d); },
    };
    views.push(v);
    return v;
  });

  M.RacClient.prototype.connect = function () {};
  const cfg = { host: 'studio.invalid', port: 9, token: 'dummy', name: 'studio' };
  M.useFleet.getState().addHost(cfg);
  const HOST = M.hostKey(cfg);
  M.useFleet.setState((s) => ({ hosts: { ...s.hosts, [HOST]: { ...s.hosts[HOST], status: 'online' } }, focus: HOST }));
  const wire = [];
  let refuse = null;
  M.useFleet.setState({
    call: async (key, type, data = {}) => {
      wire.push([type, data]);
      if (type === 'term.open') {
        if (refuse) { const e = refuse; refuse = null; throw e; }
        return { term_id: 't1', shell: '/bin/zsh', cols: 80, rows: 24 };
      }
      return { ok: true };
    },
  });

  root = createRoot(document.getElementById('root'));
  const tick = (ms = 0) => act(() => new Promise((r) => setTimeout(r, ms)));
  const settle = async () => { for (let i = 0; i < 5; i++) await tick(10); };
  const page = async () => { await act(async () => root.render(h(M.Shells, { header: null }))); await settle(); };
  const away = async () => { await act(async () => root.render(h('div'))); await settle(); };

  // ── a shell the computer would not open ───────────────────────────────────
  refuse = Object.assign(new Error('at most 8 terminals can be open at once'), { code: 'too_many_terms' });
  await page();
  const said = document.querySelector('[data-shell-error]');
  assert.equal(said?.getAttribute('role'), 'alert', 'the refusal is said over the pane');
  assert.equal(said.textContent, 'at most 8 terminals can be open at once', "…in the computer's own words");
  await act(async () => { for (const s of M.useShells.getState().shells) M.useShells.getState().close(s.id); });
  await away();

  // ── drawn again, it types nothing into the shell ──────────────────────────
  await page();
  assert.equal(M.useShells.getState().shells[0]?.state, 'live', 'a shell opens');
  await act(async () => { M.onTermEvent(HOST, { event: 'term.output', data: { term_id: 't1', data: `studio $ ${QUERY}` } }); });
  await settle();
  const typed = () => wire.filter(([type]) => type === 'term.write').map(([, d]) => d.data);
  assert.deepEqual(typed(), [ANSWER], 'a query the shell prints live is answered, as it asked');
  wire.length = 0;
  await away();
  await page();
  const again = views[views.length - 1];
  assert.ok(again.text.includes('studio $ '), 'what the shell printed is drawn again');
  assert.deepEqual(typed(), [], 'the answer to the old query is not sent to the shell');
  await act(async () => { again.type('ls\r'); });
  await settle();
  assert.deepEqual(typed(), ['ls\r'], 'what is typed once it is drawn goes to the shell');

  console.log('Shell pane: a refusal is said, and drawing a shell again types nothing into it');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
