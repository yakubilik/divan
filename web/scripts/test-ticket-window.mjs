#!/usr/bin/env node
/** What a ticket's windows send and show.
 *
 *     cd web && node scripts/test-ticket-window.mjs
 *
 *  The components in jsdom, over a fleet whose `call` is a fake:
 *  - a ticket's own window (`TicketChat`): Save sends only the fields that were
 *    changed, so a ticket filed without a check has its title corrected
 *    without being asked to empty one; Edit and Delete bring their form to
 *    where it can be read; a supervisor's note and the queue's last line are
 *    on the left, not drawn as the person's own bubble;
 *  - the Work board's window (`WorkChat`): a long report opens on its first
 *    lines with the rest under them;
 *  - a product's Still open list (`StillOpen`): the items of the product's
 *    second computer are changed there, and a new item joins them there.
 */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'ticket-window');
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
/** What was brought into view, in order. */
const shown = [];
w.HTMLElement.prototype.scrollIntoView = function () { shown.push(this); };

let root;
try {
  await build({
    stdin: {
      contents: [
        "export { TicketChat } from './src/components/TicketChat';",
        "export { WorkChat } from './src/components/WorkChat';",
        "export { StillOpen } from './src/components/StillOpen';",
        "export { flights } from './src/lib/work';",
        "export { useFleet } from './src/lib/fleet';",
        "export { useDivanStore } from './src/lib/divan';",
        "export { setLangPref } from './src/lib/i18n';",
        "export { clearPacks, setPacks } from './src/lib/lang';",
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

  const wire = [];
  M.useDivanStore.setState({ load: async () => {} });
  let holdPriority = null;
  M.useFleet.setState({
    call: async (key, type, data = {}) => {
      if (type === 'ustabasi.run') return { available: false, events: [], cursor: null };
      wire.push([key, type, data]);
      if (type === 'ustabasi.priority' && holdPriority) await holdPriority;
      return { ok: true, message: 'edited' };
    },
  });

  root = createRoot(document.getElementById('root'));
  const tick = (ms = 0) => act(() => new Promise((r) => setTimeout(r, ms)));
  const settle = async () => { for (let i = 0; i < 4; i++) await tick(5); };
  const render = async (el) => { await act(async () => root.render(el)); await settle(); };
  const button = (label) => [...document.querySelectorAll('button')].find((b) => b.textContent.trim() === label) ?? null;
  const click = async (el) => { assert.ok(el, 'nothing to press'); await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); }); await settle(); };
  const type = async (el, value) => {
    assert.ok(el, 'no box to type in');
    await act(async () => {
      Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set.call(el, value);
      el.dispatchEvent(new w.Event('input', { bubbles: true }));
    });
  };
  /** Whether a text is drawn as the person's own bubble: on the right. */
  const onTheRight = (text) => {
    let el = [...document.querySelectorAll('p, span, div')].find((e) => e.textContent.trim() === text && !e.children.length);
    assert.ok(el, `${text} is drawn`);
    for (; el; el = el.parentElement) if (el.style?.justifyContent === 'flex-end') return true;
    return false;
  };

  const now = Date.now() / 1000;
  const ticket = (over) => ({
    id: 60, project: 'quire', status: 'queued', title: 'Send the reminder mails', repo: '/x/quire', stage: 'worker',
    round: 1, created_at: now - 7200, updated_at: now - 60, started_at: null, round_started_at: null, finished_at: null,
    goal: 'Mail everybody whose trial ends tomorrow.', done_criteria: ['A mail goes out'], escalation: '', ask: '',
    notes: [], note_count: 0, steps: [], priority: 5, last_event: null, ...over,
  });
  const tone = { color: '#888', label: 'queued', wash: '#eee', edge: '#888' };
  const chat = (t) => h(M.TicketChat, { t, tone, hostKey: 'studio', onClose() {}, onNote: async () => 'noted' });

  // ── Save sends what changed ───────────────────────────────────────────────
  await render(chat(ticket({})));   // filed with no check: no verify_cmd at all
  await click(button('Edit'));
  assert.ok(shown.some((el) => el.contains(document.querySelector('input[aria-label="Ticket title"]'))),
    'the editor is brought to where it can be read');
  await type(document.querySelector('input[aria-label="Ticket title"]'), 'Send the reminder mails at nine');
  await click(button('Save'));
  assert.deepEqual(wire.filter((m) => m[1] === 'ustabasi.edit'),
    [['studio', 'ustabasi.edit', { id: 60, title: 'Send the reminder mails at nine' }]],
    'only the title goes: the empty check box is not sent as a new check');
  shown.length = 0;
  await click(button('Delete'));
  assert.ok(shown.some((el) => el.contains(button('Delete it'))), 'the question before a delete is brought into view');

  // ── Run next shows Moving… while in flight even under a language pack ─────
  M.setPacks('tr', { 'web/i18n': { strings: {
    ticketChRunNext: 'Make next',
    ticketChRunNext2: 'make next',
    ticketChMoving: 'Moving now...',
  } } });
  M.setLangPref('tr');
  let releasePriority;
  holdPriority = new Promise((r) => { releasePriority = r; });
  await render(chat(ticket({})));
  const runNextBtn = button('Make next');
  assert.ok(runNextBtn, 'translated Run next button is shown');
  await act(async () => { runNextBtn.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); });
  assert.ok(button('Moving now...'), 'button switches to translated Moving… while priority request is in flight');
  releasePriority();
  holdPriority = null;
  await settle();
  M.setLangPref('en');
  M.clearPacks();

  // ── whose words are on which side ─────────────────────────────────────────
  await render(chat(ticket({
    status: 'running', stage: 'worker', started_at: now - 600,
    notes: [{ ts: now - 300, from: 'supervisor', text: 'Rebased the branch on main.' },
            { ts: now - 200, from: 'user', text: 'Use the new template.' }],
    last_event: { ts: now - 30, kind: 'report', msg: '[worker] writing the mail' },
  })));
  assert.equal(onTheRight('Rebased the branch on main.'), false, "a supervisor's note is not the person's bubble");
  assert.equal(onTheRight('Use the new template.'), true, "the person's own note is");
  assert.ok(document.querySelector('[data-said="worker"]'), "the worker's line where the ticket stands is on the left too");
  await render(h('div'));

  // ── a long report in the Work board's window ──────────────────────────────
  const report = `The check failed on the mail template.\n\n${'The sender address is not verified on the provider yet. '.repeat(12)}The last line of the report.`;
  const [flight] = M.flights('studio', { available: true, tickets: [ticket({
    status: 'blocked', ask: 'Verify the sender?', notes: [{ ts: now - 100, from: 'verifier', text: report }],
  })] }, now);
  await render(h(M.WorkChat, { f: flight, machine: 'studio', onClose() {} }));
  const verifier = document.querySelector('[data-work-line="verifier"]');
  assert.ok(verifier.textContent.startsWith('Verifier') && verifier.textContent.includes('The check failed'), 'the report opens on its first lines');
  const more = verifier.querySelector('details[data-work-more]');
  assert.ok(more && !more.open, '…with the rest under them, shut');
  assert.ok(more.textContent.includes('The last line of the report.'), '…and all of it is there');
  await render(h('div'));

  // ── Still open on a product's second computer ─────────────────────────────
  const item = { id: 'i9', project_id: 'p-mini', title: 'Make the payment token', body: '', state: 'blocked',
    owner: '', area: '', sort: 1, comments: [], created_at: now - 86400, updated_at: now - 86400, closed_at: null };
  // The studio is the product's first computer; the items on the page are the mini's.
  const product = { key: 'quire', name: 'Quire', hosts: ['studio', 'mini'], ids: { studio: 'p-studio', mini: 'p-mini' }, open: [item] };
  await render(h(M.StillOpen, { project: product, now }));
  wire.length = 0;
  await click(button('Done'));
  assert.deepEqual(wire, [['mini', 'divan.project.open', { project_id: 'p-mini', item_id: 'i9', set: { state: 'done' } }]],
    'an item is settled on the computer that holds it');
  wire.length = 0;
  await click(button('+ Add'));
  await type(document.querySelector('input[placeholder="What is it, in one line"]'), 'Point the domain at the new host');
  await click([...document.querySelectorAll('button')].filter((b) => b.textContent === 'Add').pop());
  assert.deepEqual(wire.map((m) => [m[0], m[2].project_id]), [['mini', 'p-mini']], 'a new item joins the ones on the page');

  console.log('Ticket windows: a changed field alone is sent, forms come into view, voices on their side, reports whole, items on their computer');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
