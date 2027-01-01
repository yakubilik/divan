#!/usr/bin/env node
/** An item of the company board opened over it, mounted in jsdom over the
 *  board in `board-fixture.js`; the same window in a real browser is
 *  `test-board-peek-ui.mjs`.
 *
 *     cd web && npm test
 *
 *  Checked here: a person's request is decided only once it has been read, as
 *  it reads now; a day of the plan is sent once it has been typed, and never a
 *  year on its way there; an open item reads itself again when the board moves;
 *  a type pressed under the Summary goes where that type is drawn; and the
 *  roadmap keeps today on the page however early an epic began.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'board-peek');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
const say = (v) => JSON.stringify(v);
const same = (a, b) => say(a) === say(b);

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/components/BoardPeek.tsx', 'src/components/BoardOpenPeek.tsx', 'src/lib/plan.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/import\.meta\.env\.DEV/g, 'false')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── a document ──────────────────────────────────────────────────────────────

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of Object.getOwnPropertyNames(w)) {
  if (name in globalThis) continue;
  try { globalThis[name] = w[name]; } catch { /* not ours */ }
}
for (const name of ['window', 'document', 'location', 'history', 'localStorage', 'sessionStorage',
                    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
                    'Node', 'Element', 'HTMLElement', 'HTMLInputElement', 'Event', 'KeyboardEvent', 'MouseEvent']) {
  try { globalThis[name] = w[name]; } catch { /* as above */ }
}
try { Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true }); } catch { /* node's own */ }
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  if (!globalThis[name]) { globalThis[name] = class { observe() {} unobserve() {} disconnect() {} }; w[name] = globalThis[name]; }
}
if (!w.Element.prototype.scrollIntoView) w.Element.prototype.scrollIntoView = function scrollIntoView() {};

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { BoardPeek } = await load('src/components/BoardPeek.js');
const { BoardOpenPeek } = await load('src/components/BoardOpenPeek.js');
const P = await load('src/lib/plan.js');
const { useFleet } = await load('src/lib/fleet.js');
const { company, OPEN } = await import(pathToFileURL(join(web, 'scripts', 'board-fixture.js')).href);
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const { act } = React;
const h = React.createElement;
const tick = () => new Promise((r) => setTimeout(r, 0));

const now = Date.now() / 1000;
const fixture = company({ at: now, planning: true });
const board = await fixture.answer('board.snapshot', {});
const detailOf = (id) => fixture.answer('board.item.get', { item_id: id });

const updates = [];
const decided = [];
const liveWith = (detail) => ({
  board, opened: detail && { id: detail.item.id, detail, refused: '' }, none: null, unfiled: {}, hold() {},
  move: async () => {}, create: async () => {}, comment: async () => {}, answer: async () => {}, ask: async () => ({}),
  update: async (id, fields) => { updates.push([id, fields]); },
  decide: async (id, decision, note, digest) => { decided.push([id, decision, note, digest]); },
  deciding: [],
});
let root = createRoot(document.getElementById('root'));
const peek = (id, detail) => act(async () => {
  root.render(h(BoardPeek, { hostKey: 'studio', id, board, live: liveWith(detail), covered: false, onClose() {}, onExpand() {} }));
  await tick();
});
const button = (text) => [...document.querySelectorAll('[data-decide] button')].find((b) => b.textContent.trim() === text);

// ── a request, decided as it is read ────────────────────────────────────────

console.log('── a person’s request is decided as it reads now');
{
  await peek('i69', null);
  ok('Approve takes no press while the request has not been read', button('Approve')?.matches(':disabled') === true);
  await act(async () => { button('Approve').click(); await tick(); });
  ok('…and pressing it decides nothing', decided.length === 0, say(decided));

  const detail = await detailOf('i69');
  const digest = 'a'.repeat(64);
  Object.assign(detail.request, { title: 'Dark mode, and a new sign-in page', digest });
  await peek('i69', detail);
  ok('the window says what the request says now, not the title the card was filed with',
    document.querySelector('.dv-cb-peek h1').textContent === 'Dark mode, and a new sign-in page',
    document.querySelector('.dv-cb-peek h1').textContent);
  await act(async () => { button('Approve').click(); await tick(); });
  ok('approving it sends the digest of what was read', same(decided, [['i69', 'approve', '', digest]]), say(decided));
}

// ── a day of the plan ───────────────────────────────────────────────────────

console.log('── a day of the plan is sent once it has been typed');
{
  await peek('e1', await detailOf('e1'));
  const field = () => document.querySelector('input[type="date"][aria-label="Start"]');
  const stored = field().value;
  const year = new Date().getFullYear();
  const setValue = Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set;
  const type = async (value) => {
    await act(async () => {
      field().focus();
      setValue.call(field(), value);
      field().dispatchEvent(new w.Event('input', { bubbles: true }));
      field().dispatchEvent(new w.Event('change', { bubbles: true }));
      await tick();
    });
  };
  const leave = async () => { await act(async () => { field().blur(); await tick(); }); };

  await type(`0002-03-04`);
  ok('a year on its way to being typed is not sent as it is typed', updates.length === 0, say(updates));
  await leave();
  ok('…nor when the field is left, and the stored day is put back',
    updates.length === 0 && field().value === stored, `${say(updates)} ${field().value}`);

  await type(`${year}-03-04`);
  ok('a whole day is not sent while it is still being typed', updates.length === 0, say(updates));
  await leave();
  ok('…and is sent once when the field is left', same(updates, [['e1', { start_at: P.fromValue(`${year}-03-04`) }]]), say(updates));

  updates.length = 0;
  await type('');
  await leave();
  ok('a field emptied whole clears the day', same(updates, [['e1', { start_at: null }]]), say(updates));

  updates.length = 0;
  await type(`${year}-05-06`);
  await act(async () => { root.unmount(); });
  ok('a day typed and not yet sent when the window closes is sent', same(updates, [['e1', { start_at: P.fromValue(`${year}-05-06`) }]]), say(updates));
  root = createRoot(document.getElementById('root'));
}

// ── an open item ────────────────────────────────────────────────────────────

console.log('── an open item reads itself again when the board moves');
{
  let comments = [{ at: 1, who: 'you', text: 'Asked for access.' }];
  const reads = [];
  useFleet.setState({ call: async (key, type, data) => {
    reads.push(type);
    if (type !== 'divan.project.open') return {};
    return { project_id: data.project_id, open_items: OPEN.map((o) => (o.id === 'o1' ? { ...o, comments } : o)) };
  } });
  const open = (rev) => act(async () => {
    root.render(h(BoardOpenPeek, { hostKey: 'studio', id: 'o1', board: { ...board, rev }, covered: false, onClose() {} }));
    await tick();
  });
  await open(1);
  ok('it is read when it opens', reads.length === 1 && document.body.textContent.includes('Asked for access.'), say(reads));
  comments = [...comments, { at: 2, who: 'you', text: 'Access granted, key made.' }];
  await open(2);
  ok('a comment written somewhere else is drawn once the board has moved',
    reads.length === 2 && document.body.textContent.includes('Access granted, key made.'), say(reads));
  await act(async () => { root.unmount(); });
}

// ── the plan's pages ────────────────────────────────────────────────────────

console.log('── where a type leads, and what the roadmap shows');
{
  ok('epics, which the Backlog never draws, lead to the Roadmap', same(P.kindPage('epic'), { tab: 'roadmap' }));
  ok('any other type leads to the Backlog showing only that type',
    same(P.kindPage('bug'), { tab: 'backlog', filter: { state: [], assignee: [], priority: [], labels: [], kind: ['bug'] } }));
  const DAY = 86400;
  for (const zoom of ['weeks', 'months']) {
    const w_ = P.roadmapRange(now, zoom, now - 200 * DAY);
    ok(`an epic begun months ago leaves today on the ${zoom} roadmap`, w_.start <= now && now < w_.end,
      `${new Date(w_.start * 1000).toISOString()} .. ${new Date(w_.end * 1000).toISOString()}`);
  }
  const soon = P.roadmapRange(now, 'weeks', now - 3 * DAY);
  ok('one begun this week still starts the roadmap before it', soon.start <= now - 3 * DAY);
}

dom.window.close();
console.log(failures ? `\n${failures} check(s) failed` : '\nBoard peek: all checks passed');
process.exit(failures ? 1 : 0);
