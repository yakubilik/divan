#!/usr/bin/env node
/** A ticket in a chat as a capsule task row, in the panel.
 *
 *     cd web && npm test
 *
 *  The chip under a call that filed a ticket and the notice that it ended are
 *  one row (`components/TaskRow.tsx`). Checked here, in jsdom: the state each
 *  row draws, read from what the board and the queue say (`lib/task-row.ts`);
 *  the badge, ring, round, pill and retry glyph of each state; tickets filed
 *  in one turn stacked and numbered for their stagger; the row a real button
 *  whose aria-expanded follows the dropdown, and Go details asking for its own
 *  ticket. How it moves — and that it stops under reduced motion — needs a
 *  browser's computed styles: `scripts/test-task-rows-ui.mjs`.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
import { DONE_157, BLOCKED_139, FAILED } from './notice-fixture.js';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'task-rows');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/Timeline.tsx', 'src/lib/timeline.ts', 'src/lib/task-row.ts', 'src/vite-env.d.ts',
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
const S = await import(pathToFileURL(join(out, 'src/lib/task-row.js')));

// ── the state, from what the board and the queue say ──
{
  const st = (card, ticket) => S.filedStatus(card, ticket);
  assert.equal(st({ column: 'in_progress', agent_status: 'asking' }, { status: 'running', round: 2 }).state, 'blocked',
    "a card's agent status wins over the queue");
  assert.equal(st({ column: 'in_progress', agent_status: 'verified' }, null).state, 'done');
  assert.equal(st({ column: 'in_progress', agent_status: 'failed' }, null).state, 'failed');
  assert.equal(st({ column: 'done', agent_status: null }, null).state, 'done', 'no agent status: the column');
  assert.equal(st({ column: 'ice_box' }, null).state, 'queued');
  for (const s of ['queued', 'running', 'done', 'blocked', 'failed', 'cancelled']) {
    assert.equal(st(null, { status: s }).state, s, `no card: the queue's ${s}`);
  }
  assert.equal(st(null, null).state, 'unknown', 'neither: unknown, never a queued nobody read');
  assert.deepEqual(st(null, { status: 'running', round: 3 }), { state: 'running', round: 3 });
  assert.equal(st(null, { status: 'done', round: 3 }).round, null, 'a round only on a running ticket');

  const q = S.describeWithQueue(null, { id: 9, status: 'running', round: 2 });
  assert.deepEqual(q, { column: 'working', status: { state: 'running', round: 2 } }, 'no card: the queue\'s word and state');
  assert.equal(S.describeWithQueue(null, undefined), null, 'in neither: nothing to say');
  const c = S.describeWithQueue({ column: 'In Progress', title: 'T', card: { column: 'in_progress', agent_status: 'running' } },
    { id: 9, status: 'running', round: 4 });
  assert.deepEqual([c.column, c.status.state, c.status.round], ['In Progress', 'running', 4], 'a card keeps its word, the queue adds the round');
  const d = S.describeWithQueue({ column: 'In Progress', detail: 'Writing the tests', card: { column: 'in_progress' } }, undefined);
  assert.equal(d.detail, 'Writing the tests', "the card's latest detail is passed on");
}

// ── each state, drawn ──
let seq = 0;
const now = 1000;
const ev = (event, data) => ({ event, data, seq: ++seq, ts: now + seq });
const filed = (n, id) => [
  ev('tool.use', { id: `u${n}`, tool: 'Bash', input: { command: 'ustabasi add x.json' } }),
  ev('tool.result', { id: `u${n}`, output: `#${id} queued: Ticket number ${id}  (worker opus, verifier opus)` }),
];
const events = [
  ev('message.user', { text: 'File these.', attachments: [] }),
  ...filed(1, 201), ...filed(2, 202), ...filed(3, 203), ...filed(4, 204), ...filed(5, 205), ...filed(6, 206),
  ev('message.assistant', { segment: 1, text: 'Filed six.' }),
  ev('message.user', { text: DONE_157, attachments: [] }),
  ev('message.user', { text: BLOCKED_139, attachments: [] }),
  ev('message.user', { text: FAILED, attachments: [] }),
];
const items = events.reduce((acc, e) => apply(acc, e), []);
const STATES = { 201: ['queued', null], 202: ['running', 2], 203: ['done', null], 204: ['failed', null], 205: ['blocked', null], 206: ['unknown', null] };
const opened = [];
// What the board card of #203 last said; the screen above rebuilds `tickets` on each render.
let detail203 = 'Writing the tests';
const ticketsNow = () => ({
  open: (id) => opened.push(id),
  describe: (id) => (STATES[id][0] === 'unknown' ? null
    : { column: `word ${id}`, ...(id === 203 ? { detail: detail203 } : {}), status: { state: STATES[id][0], round: STATES[id][1] } }),
});
const root = createRoot(document.getElementById('root'));
const draw = () => act(async () => root.render(h(Timeline, { items, hostKey: 'test', onRespond: () => {}, tickets: ticketsNow() })));
await draw();
const row = (id) => document.querySelector(`[data-filed="${id}"]`);
const head = (id) => row(id).querySelector('button[aria-expanded]');

for (const [id, [state, round]] of Object.entries(STATES)) {
  const r = row(id);
  assert.ok(r, `#${id} is drawn`);
  assert.equal(r.dataset.state, state, `#${id} is ${state}`);
  const badge = r.querySelector('[data-badge]');
  const ring = r.querySelector('.dv-task-ring');
  const pill = r.querySelector('[data-pill]');
  if (['done', 'failed', 'blocked'].includes(state)) {
    assert.equal(badge?.dataset.badge, state, `#${id}: a ${state} badge`);
    assert.ok(!ring, `#${id}: no ring`);
    assert.equal(pill?.dataset.pill, state, `#${id}: a ${state} pill`);
  } else {
    assert.ok(ring && !badge && !pill, `#${id}: a ring, no badge, no pill`);
    assert.equal(ring.classList.contains('is-running'), state === 'running', `#${id}: the ring turns only when running`);
  }
  if (round) assert.equal(r.querySelector('.dv-task-round')?.textContent, String(round), `#${id}: round ${round} in the ring`);
}
assert.equal(row(203).querySelector('[data-pill]').textContent, 'Completed');
assert.equal(row(205).querySelector('[data-pill]').textContent, 'Needs an answer');
assert.equal(row(204).querySelector('[data-pill]').textContent, 'Failed');
assert.ok(row(204).querySelector('[data-pill] svg path[d*="2.64-6.36"]'), 'the failed pill carries a retry glyph');
assert.match(head(206).textContent, /^Ticket #206#206Ticket number 206/, 'unknown: says only which ticket it is');
assert.match(head(201).textContent, /^word 201#201Ticket number 201/, 'the state in words, the number, the title — in that order');
const title = row(201).querySelector('.dv-task-title');
assert.equal(title.style.whiteSpace, 'nowrap');
assert.equal(title.style.textOverflow, 'ellipsis');

// ── filed in one turn: stacked, and numbered for the stagger ──
const stack = row(201).parentElement;
assert.ok(stack.classList.contains('dv-task-stack'), 'the six sit in one stack');
assert.deepEqual([...stack.children].map((n) => n.style.getPropertyValue('--i')), ['0', '1', '2', '3', '4', '5']);

// ── notices: the same row ──
const notices = [...document.querySelectorAll('[data-notice]')];
assert.deepEqual(notices.map((n) => [n.dataset.notice, n.dataset.state, n.querySelector('[data-badge]')?.dataset.badge]),
  [['157', 'done', 'done'], ['139', 'blocked', 'blocked'], ['161', 'failed', 'failed']]);

// ── open and shut: a real button, aria-expanded, the dropdown, Go details ──
{
  const b = head(202);
  assert.equal(b.tagName, 'BUTTON');
  assert.equal(b.getAttribute('type'), 'button');
  assert.equal(b.getAttribute('aria-expanded'), 'false');
  assert.equal(row(202).dataset.open, 'false');
  await act(async () => b.click());
  assert.equal(b.getAttribute('aria-expanded'), 'true');
  assert.equal(row(202).dataset.open, 'true', 'open: the corners and the chevron follow');
  const region = document.getElementById(b.getAttribute('aria-controls'));
  assert.ok(region && row(202).contains(region) && region.getAttribute('role') === 'region');
  assert.ok(region.querySelector('.dv-task-rail'), 'a thin rail down the left');
  const lines = [...region.querySelectorAll('.dv-task-line')];
  assert.deepEqual(lines.map((l) => l.style.getPropertyValue('--j')), ['0', '1', '2'], 'lines numbered for their stagger');
  assert.match(lines[0].textContent, /word 202\s*#202/, 'label left, mono meta right');
  await act(async () => region.querySelector('button[data-go-details="202"]').click());
  assert.deepEqual(opened, [202], 'Go details asks for its own ticket');
  await act(async () => b.click());
  assert.equal(b.getAttribute('aria-expanded'), 'false');
  assert.ok(!document.getElementById(b.getAttribute('aria-controls')), 'where nothing can move, shut is gone at once');
}

// ── the card's latest detail, in the dropdown, and kept current ──
{
  const b = head(203);
  await act(async () => b.click());
  const region = () => document.getElementById(b.getAttribute('aria-controls'));
  const said = () => region().querySelector('[data-filed-detail="203"]')?.textContent;
  assert.equal(said(), 'Writing the tests', "open: the card's latest detail is a line of its own");
  const lines = [...region().querySelectorAll('.dv-task-line')];
  assert.equal(lines.length, 4, 'where, the title, the latest detail, Go details');
  assert.ok(lines[2].querySelector('[data-filed-detail]') && lines[3].querySelector('[data-go-details]'), 'the detail sits above Go details');
  detail203 = 'Running the browser checks';
  await draw();
  assert.equal(b.getAttribute('aria-expanded'), 'true', 'still open');
  assert.equal(said(), 'Running the browser checks', 'only the detail changed, and the open row says the new one');
  assert.ok(!region202Detail(), 'a card that said nothing has no detail line');
  await act(async () => b.click());
}
function region202Detail() { return document.querySelector('[data-filed-detail="202"]'); }

await act(async () => root.unmount());
dom.window.close();
console.log('Task rows: all good');
