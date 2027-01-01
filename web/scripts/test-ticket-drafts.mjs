#!/usr/bin/env node
/** An answer being typed to a ticket stays with that ticket, and one that did
 *  not go stays where it was typed.
 *
 *     cd web && node scripts/test-ticket-drafts.mjs
 *
 *  The components themselves in jsdom, over a fleet whose `call` is a fake:
 *  - the Dashboard's question windows (`Sessions`): a window typed in and then
 *    pushed into a tab by a question that ranks above it finds its words again
 *    when it comes back;
 *  - the Work board's window (`Work` → `WorkChat`): an answer still on its way
 *    to one card and refused after another card was opened says nothing on the
 *    second, whose own words stay, and the first card's words are still in its
 *    box when it is opened again;
 *  - a ticket's own window (`TicketChat`): a note the queue refuses stays in
 *    the box, and it is that ticket's and no other's;
 *  - a product's Still open list (`StillOpen`): a comment or a new item whose
 *    write fails is still there to send again.
 */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'ticket-drafts');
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
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  globalThis[name] = w[name] = class { observe() {} unobserve() {} disconnect() {} };
}

let root;
try {
  await build({
    stdin: {
      contents: [
        "export { Sessions } from './src/components/Sessions';",
        "export { Work } from './src/screens/Work';",
        "export { TicketChat } from './src/components/TicketChat';",
        "export { StillOpen } from './src/components/StillOpen';",
        "export { useDock } from './src/lib/sessions';",
        "export { useFleet, hostKey } from './src/lib/fleet';",
        "export { useDivanStore } from './src/lib/divan';",
        "export { RacClient } from './src/lib/ws';",
      ].join('\n'),
      resolveDir: web,
    },
    outfile: join(out, 'bundle.mjs'),
    bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
    loader: { '.png': 'dataurl', '.css': 'empty' }, define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
  });
  const M = await import(pathToFileURL(join(out, 'bundle.mjs')));
  const { createElement: h, act } = await import('react');
  const { createRoot } = await import('react-dom/client');

  M.RacClient.prototype.connect = function () {};
  const cfg = { host: 'studio.invalid', port: 9, token: 'dummy', name: 'studio' };
  M.useFleet.getState().addHost(cfg);
  const HOST = M.hostKey(cfg);
  M.useFleet.setState((s) => ({ hosts: { ...s.hosts, [HOST]: { ...s.hosts[HOST], status: 'online' } } }));
  M.useDivanStore.setState({ load: async () => {} });

  /** What went out, and how the next answers go: `hold()` keeps the next one
   *  out until it is settled by hand. */
  const wire = [];
  let refuse = null;
  let held = null;
  let queue = { available: true, tickets: [] };
  const hold = () => { let settle; const p = new Promise((ok, no) => { settle = { ok, no }; }); held = { p, ...settle }; return held; };
  M.useFleet.setState({
    call: async (key, type, data = {}) => {
      if (type === 'ustabasi.list') return queue;
      if (type === 'ustabasi.run') return { available: false, events: [], cursor: null };
      wire.push([key, type, data]);
      if (held) { const g = held; held = null; await g.p; }
      if (refuse) { const why = refuse; refuse = null; throw new Error(why); }
      return { ok: true, message: 'noted' };
    },
  });

  root = createRoot(document.getElementById('root'));
  const tick = (ms = 0) => act(() => new Promise((r) => setTimeout(r, ms)));
  const settle = async () => { for (let i = 0; i < 4; i++) await tick(5); };
  const render = async (el) => { await act(async () => root.render(el)); await settle(); };
  const click = async (el) => { assert.ok(el, 'nothing to press'); await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); }); await settle(); };
  const type = async (el, value) => {
    assert.ok(el, 'no box to type in');
    const proto = el.tagName === 'TEXTAREA' ? w.HTMLTextAreaElement.prototype : w.HTMLInputElement.prototype;
    await act(async () => {
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
      el.dispatchEvent(new w.Event('input', { bubbles: true }));
    });
  };
  const enter = async (el) => {
    await act(async () => { el.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
    await settle();
  };

  // ── the Dashboard's question windows ──────────────────────────────────────
  const now = Date.now() / 1000;
  const card = (id, ticket, executor, said, at) => ({
    id, host: HOST, hostName: 'studio', machine: 'studio', projectKey: '', title: `Card ${id}`, summary: '',
    column: 'in_progress', agent_status: 'asking', agent_detail: said, agent_status_at: at, moved_at: at,
    executor, branch: '', repo: '', stale: false, ustabasi_id: ticket,
  });
  const view = (cards) => ({ hosts: [], projects: [], cards, unfiled: [], agents: [], totals: {}, quota: {}, now });
  const older = card('d1', 11, 'assistant', 'Ship the beta on Monday?', now - 600);
  const typedIn = card('d2', 12, 'assistant', 'Which pricing page goes live?', now - 300);
  const windowOf = (said) => [...document.querySelectorAll('[data-panel]')].find((p) => p.textContent.includes(said)) ?? null;
  const boxOf = (said) => windowOf(said)?.querySelector('input[type="text"]') ?? null;

  await render(h(M.Sessions, { view: view([older, typedIn]) }));
  assert.ok(boxOf('Which pricing page'), 'both decisions have a window');
  await type(boxOf('Which pricing page'), 'The one with three plans');
  // A coding agent asks: questions rank above decisions, so it takes a window
  // and the one being typed in becomes a tab.
  const question = card('q1', 13, 'coding_agent', 'Keep the retry count?', now - 60);
  await render(h(M.Sessions, { view: view([older, typedIn, question]) }));
  assert.equal(windowOf('Which pricing page'), null, 'the window typed in was pushed into a tab');
  await act(async () => M.useDock.getState().minimise(`${HOST}:q1`));
  await settle();
  assert.equal(boxOf('Which pricing page')?.value, 'The one with three plans',
    'the window back from its tab still holds what was typed in it');
  assert.equal(boxOf('Ship the beta')?.value, '', 'the other ticket has a draft of its own');
  await render(h('div'));

  // ── the Work board's window ───────────────────────────────────────────────
  const ticket = (id, ask) => ({
    id, project: 'quire', status: 'blocked', title: `quire ticket ${id}`, repo: '/x/quire', stage: 'worker', round: 1,
    created_at: now - 7200, updated_at: now - id, started_at: now - 3600, round_started_at: now - 600, finished_at: null,
    escalation: '', ask, notes: [], note_count: 0, steps: [], priority: 5,
    last_event: { ts: now - 30, kind: 'escalation', msg: ask },
  });
  queue = { available: true, tickets: [ticket(42, 'The live key or the test one?'), ticket(43, 'Which domain?')] };
  await render(h(M.Work, {}));
  const openCard = (id) => [...document.querySelectorAll('[data-work-open]')].find((b) => b.textContent.includes(`#${id} `)) ?? null;
  const chat = () => document.querySelector('[data-work-chat]');
  const workBox = () => chat()?.querySelector('input[type="text"]') ?? null;
  await click(openCard(42));
  assert.equal(chat()?.getAttribute('data-work-chat'), `${HOST}:42`);
  await type(workBox(), 'Use the live key');
  const gate = hold();
  await enter(workBox());
  // While it is out, the other card is opened and answered in part.
  await click(openCard(43));
  assert.equal(chat()?.getAttribute('data-work-chat'), `${HOST}:43`);
  await type(workBox(), 'example.org');
  refuse = 'the queue is not answering';
  await act(async () => { gate.ok(); });
  await settle();
  assert.equal(workBox()?.value, 'example.org', "the other card's words stay in its box");
  assert.equal(chat()?.querySelector('[data-work-sent]'), null, 'the other card does not say it was answered');
  assert.doesNotMatch(chat()?.textContent ?? '', /not answering/, "the first card's failure is not shown on the second");
  await click(openCard(42));
  assert.equal(workBox()?.value, 'Use the live key', 'the answer that did not go is still in its own box');
  await enter(workBox());
  assert.deepEqual(wire.slice(-1), [[HOST, 'ustabasi.note', { id: 42, text: 'Use the live key' }]]);
  assert.equal(workBox()?.value, '', 'once it has gone it leaves the box');
  await click(openCard(43));
  assert.equal(workBox()?.value, 'example.org', 'and the other card keeps its own');
  await render(h('div'));

  // ── a ticket's own window ─────────────────────────────────────────────────
  const full = (id) => ({ ...ticket(id, 'Which key?'), goal: 'Wire the payments.', done_criteria: [], verify_cmd: 'make test' });
  const tone = { color: '#c00', label: 'blocked', wash: '#fee', edge: '#c00' };
  let notes = [];
  const chatFor = (t) => h(M.TicketChat, {
    t, tone, hostKey: HOST, onClose() {},
    onNote: async (text) => { notes.push(text); if (refuse) { const why = refuse; refuse = null; throw new Error(why); } return 'noted'; },
  });
  await render(chatFor(full(50)));
  const noteBox = () => document.querySelector('textarea[name^="ustabasi-note-"]');
  const long = 'A long answer that took a while to write. '.repeat(60).trim();
  await type(noteBox(), long);
  refuse = 'note too long';
  await enter(noteBox());
  assert.deepEqual(notes, [long]);
  assert.equal(noteBox().value, long, 'a note the queue refused is still in the box');
  assert.match(document.body.textContent, /note too long/, '…beside what the queue said about it');
  await render(chatFor(full(51)));
  assert.equal(noteBox().value, '', 'another ticket opens on a box of its own');
  await render(chatFor(full(50)));
  assert.equal(noteBox().value, long, 'and the first one is still there when it is opened again');
  await render(h('div'));

  // ── a product's Still open list ───────────────────────────────────────────
  const item = { id: 'i1', project_id: 'p-studio', title: 'Make the payment token', body: '', state: 'blocked',
    owner: '', area: '', sort: 1, comments: [], created_at: now - 86400, updated_at: now - 86400, closed_at: null };
  const product = { key: 'quire', name: 'Quire', hosts: [HOST], ids: { [HOST]: 'p-studio' }, open: [item] };
  await render(h(M.StillOpen, { project: product, now }));
  await click(document.querySelector('[data-state="blocked"]'));
  const commentBox = () => document.querySelector('[data-state="blocked"] input[type="text"]');
  await type(commentBox(), 'Sam has the account');
  refuse = 'That did not reach the computer';
  await enter(commentBox());
  assert.equal(commentBox().value, 'Sam has the account', 'a comment whose write failed stays in the box');
  await enter(commentBox());
  assert.deepEqual(wire.slice(-1)[0].slice(1),
    ['divan.project.open', { project_id: 'p-studio', item_id: 'i1', comment: 'Sam has the account', who: 'you' }]);
  assert.equal(commentBox().value, '', '…and leaves it once it is in the thread');
  await click([...document.querySelectorAll('button')].find((b) => b.textContent === '+ Add'));
  const titleBox = () => document.querySelector('input[placeholder="What is it, in one line"]');
  await type(titleBox(), 'Point the domain at the new host');
  refuse = 'That did not reach the computer';
  await click([...document.querySelectorAll('button')].filter((b) => b.textContent === 'Add').pop());
  assert.equal(titleBox()?.value, 'Point the domain at the new host', 'the new item whose write failed is still in its form');

  console.log('Ticket drafts: kept by ticket, kept when a send fails, never shown on another ticket');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
