#!/usr/bin/env node
/** What the chat list does with a row: the buttons beside it, a drop on a
 *  heading, the older archive, and a change the computer refused.
 *
 *     cd web && node scripts/test-sidebar-actions.mjs
 *
 *  The list in jsdom over one computer filled by hand, with a fake `call`:
 *  - focus moving from a row to its own archive box keeps the box there;
 *  - a chat only its folder put under a product, dropped on that product's
 *    heading, is filed under it;
 *  - older archived chats can be asked for when none of the ones the list
 *    holds is drawn;
 *  - an archive the computer refused says so.
 */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'sidebar-actions');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: 'http://localhost/', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of ['window', 'document', 'localStorage', 'sessionStorage', 'HTMLElement', 'Element', 'Node',
                    'Event', 'KeyboardEvent', 'MouseEvent', 'FocusEvent', 'getComputedStyle', 'requestAnimationFrame',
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
        "export { Sidebar } from './src/components/Sidebar';",
        "export { useFleet, hostKey } from './src/lib/fleet';",
        "export { RacClient } from './src/lib/ws';",
        "export { CHAT_DND } from './src/lib/dnd';",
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

  const now = Date.now() / 1000;
  const chat = (over) => ({
    id: 'c', group_id: null, title: 'A chat', provider: 'claude', model: 'opus', effort: null, perm_mode: 'default',
    cwd: '/x/quire', provider_session_id: null, account_id: null, status: 'idle', last_preview: 'done',
    max_turns: null, max_budget_usd: null, total_cost_usd: 0, pinned: 0, archived: 0,
    created_at: now - 600, updated_at: now - 60, ...over,
  });
  const chats = [
    chat({ id: 'filed', title: 'Mail template', project: 'Quire', project_id: 'p1', project_set: 1, project_by: 'work' }),
    chat({ id: 'guessed', title: 'What is a cron', project: 'Quire', project_id: 'p1', project_by: 'folder' }),
    // The newest archived chat it sent is a job's, which the list does not draw.
    chat({ id: 'job', title: 'Nightly digest', archived: 1, background: 1, updated_at: now - 86400 }),
  ];
  M.useFleet.setState((s) => ({
    ready: true, pending: null, focus: HOST,
    hosts: { ...s.hosts, [HOST]: { ...s.hosts[HOST], status: 'online', unheard: undefined, chats, archiveMore: true } },
  }));

  const wire = [];
  let refuse = null;
  M.useFleet.setState({
    call: async (key, type, data = {}) => {
      wire.push([key, type, data]);
      if (refuse) throw new Error(refuse);
      return {};
    },
  });

  root = createRoot(document.getElementById('root'));
  const tick = (ms = 0) => act(() => new Promise((r) => setTimeout(r, ms)));
  const settle = async () => { for (let i = 0; i < 4; i++) await tick(5); };
  await act(async () => root.render(h(M.Sidebar, { selected: null, selectedHost: null, onSelect() {}, onNewChat() {} })));
  await settle();
  const fire = async (el, ev) => { assert.ok(el, 'nothing to act on'); await act(async () => { el.dispatchEvent(ev); }); await settle(); };
  const row = (id) => document.querySelector(`[data-chat-title="${id}"]`)?.closest('button') ?? null;
  const archiveBox = () => document.querySelector('button[aria-label^="Archive"]');

  // ── focus from a row to its archive box ───────────────────────────────────
  await fire(row('filed'), new w.FocusEvent('focusin', { bubbles: true }));
  const box = archiveBox();
  assert.ok(box, 'a focused row shows its archive box');
  await fire(row('filed'), new w.FocusEvent('focusout', { bubbles: true, relatedTarget: box }));
  assert.ok(archiveBox(), 'the box is still there when focus moves onto it');

  // ── a folder's guess dropped on the product ───────────────────────────────
  const drag = { [M.CHAT_DND]: `${HOST}/guessed`, 'text/plain': 'guessed' };
  const dropped = new w.Event('drop', { bubbles: true, cancelable: true });
  Object.defineProperty(dropped, 'dataTransfer', {
    value: { types: Object.keys(drag), getData: (k) => drag[k] ?? '', dropEffect: 'move' },
  });
  wire.length = 0;
  await fire(document.querySelector('[data-section="project:Quire"]'), dropped);
  assert.deepEqual(wire, [[HOST, 'chat.update', { chat_id: 'guessed', project_id: 'p1' }]],
    'dropped on its heading, the chat is filed under the product');

  // ── older archived chats ──────────────────────────────────────────────────
  assert.ok([...document.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Load older archived chats'),
    'older archived chats can be asked for while none is drawn');

  // ── a refused archive ─────────────────────────────────────────────────────
  refuse = 'the disk is full';
  await fire(row('filed'), new w.FocusEvent('focusin', { bubbles: true }));
  await fire(archiveBox(), new w.MouseEvent('click', { bubbles: true }));
  assert.equal(document.querySelector('[role="alert"][data-sidebar-error]')?.textContent, 'the disk is full',
    'an archive the computer refused says why');

  console.log('Chat list: a row keeps its buttons under focus, a drop files the chat, the older archive is offered, a refusal is said');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
