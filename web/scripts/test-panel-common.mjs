#!/usr/bin/env node
/** Shared panel judgements, search, pairing confirmation and multi-computer state.
 *
 *     cd web && node scripts/test-panel-common.mjs
 */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';

const require = createRequire(import.meta.url);
const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
mkdirSync(join(web, '.test-build'), { recursive: true });
const out = mkdtempSync(join(web, '.test-build', 'panel-common-'));
const windows = [];

const dom = new JSDOM('<!doctype html><html><head><title>Divan</title></head><body><div id="root"></div></body></html>', {
  url: 'http://panel.invalid:8790/chats',
  pretendToBeVisual: true,
});
windows.push(dom.window);

const tick = (ms = 25) => new Promise((r) => setTimeout(r, ms));
let exitCode = 0;

try {
  for (const name of Object.getOwnPropertyNames(dom.window)) {
    if (name in globalThis) continue;
    try { globalThis[name] = dom.window[name]; } catch { /* skip */ }
  }
  for (const name of [
    'window', 'document', 'location', 'history', 'localStorage', 'sessionStorage',
    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
    'Node', 'Element', 'HTMLElement', 'Event', 'CustomEvent',
    'KeyboardEvent', 'MouseEvent', 'PopStateEvent', 'MutationObserver',
  ]) {
    try { globalThis[name] = dom.window[name]; } catch { /* skip */ }
  }
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  dom.window.ResizeObserver = globalThis.ResizeObserver;
  globalThis.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} };
  dom.window.IntersectionObserver = globalThis.IntersectionObserver;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true });
  Object.defineProperty(dom.window.document, 'hidden', { value: false, configurable: true });
  dom.window.scrollTo = () => {};
  dom.window.Element.prototype.scrollIntoView = () => {};
  dom.window.HTMLCanvasElement.prototype.getContext = () => null;
  dom.window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.matchMedia = dom.window.matchMedia;

  await build({
    stdin: {
      contents: `
        export { App } from './src/App';
        export * as actions from './src/lib/actions';
        export * as blocksMod from './src/lib/blocks';
        export * as boardLive from './src/lib/board-live';
        export * as brandMod from './src/lib/brand';
        export * as chatList from './src/lib/chat-list';
        export * as divanMod from './src/lib/divan';
        export * as fieldsMod from './src/lib/fields';
        export * as filedMod from './src/lib/filed';
        export * as filedQueue from './src/lib/filed-queue';
        export * as fleetMod from './src/lib/fleet';
        export * as havuzMod from './src/lib/havuz';
        export * as i18nMod from './src/lib/i18n';
        export * as langMod from './src/lib/lang';
        export * as machineMod from './src/lib/machine';
        export * as modelSettings from './src/lib/model-settings';
        export * as overviewMod from './src/lib/overview';
        export * as panesMod from './src/lib/panes';
        export * as projectMod from './src/lib/project';
        export { ChatMenu, DeleteChatDialog } from './src/components/ChatMenu';
        export { Palette } from './src/components/Palette';
        export { StillOpen } from './src/components/StillOpen';
        export { Timeline } from './src/components/Timeline';
        export { PlaneFrame } from './src/screens/Plane';
        export { Projects } from './src/screens/Projects';
        export { Waiting } from './src/screens/Waiting';
      `,
      resolveDir: web,
      loader: 'tsx',
    },
    bundle: true,
    platform: 'node',
    format: 'cjs',
    packages: 'external',
    define: { 'import.meta.env.DEV': 'false' },
    outfile: join(out, 'bundle.cjs'),
    loader: { '.png': 'dataurl', '.css': 'empty' },
  });

  await build({
    stdin: {
      contents: `export * from './src/lib/drafts';`,
      resolveDir: web,
    },
    bundle: true,
    platform: 'browser',
    format: 'esm',
    outfile: join(out, 'drafts-tab.mjs'),
  });

  await build({
    stdin: {
      contents: `export * from './src/lib/fleet'; export * from './src/lib/lang'; export * from './src/lib/brand';`,
      resolveDir: web,
    },
    bundle: true,
    platform: 'browser',
    format: 'esm',
    define: { 'import.meta.env.DEV': 'false' },
    outfile: join(out, 'fleet-tab.mjs'),
  });

  const React = require('react');
  const { createRoot } = require('react-dom/client');
  const B = require(join(out, 'bundle.cjs'));
  const realFleetCall = B.fleetMod.useFleet.getState().call;

  // ── 1 · budget limits accept decimal commas and reject invalid text ───────
  assert.deepEqual(B.modelSettings.chatLimits('claude', '', '2,50'), { max_turns: null, max_budget_usd: 2.5 });
  assert.deepEqual(B.modelSettings.chatLimits('claude', '4', '$2,50'), { max_turns: 4, max_budget_usd: 2.5 });
  assert.throws(() => B.modelSettings.chatLimits('claude', '', '.'), /positive finite/);

  // ── 2 · indented fences inside a fenced code block stay inside the block ──
  {
    const sample = [
      'Intro',
      '```python',
      'def demo():',
      '    ```',
      '    nested',
      '    ```',
      '```',
      'Afterword',
    ].join('\n');
    const parsed = B.blocksMod.blocks(sample);
    assert.deepEqual(parsed.map((b) => b.kind), ['text', 'code', 'text']);
    assert.equal(parsed[1].closed, true);
    assert.ok(parsed[1].code.includes('    ```\n    nested\n    ```'));
    assert.equal(parsed[2].text, 'Afterword');

    const tildes = B.blocksMod.blocks('~~~\n    ~~~\nstill code\n  ~~~\nOutside');
    assert.deepEqual(tildes.map((b) => b.kind), ['code', 'text']);
    assert.equal(tildes[0].closed, true);
    assert.equal(tildes[1].text, 'Outside');
  }

  // ── 3 · search folds all forms of I/i across lists and pickers ────────────
  {
    const { fold, needle, matches, projectSections } = B.chatList;
    const capDot = String.fromCodePoint(0x0130);
    const dotless = String.fromCodePoint(0x0131);
    assert.equal(fold(`Invoice ${capDot}ndex ${dotless}tem`), 'invoice index item');
    const now = 1_800_000_000;
    const baseChat = {
      id: 'c1', title: 'Invoice export', group_id: null, owner: null, provider: 'claude',
      model: 'opus', effort: 'high', perm_mode: 'default', cwd: '/Users/x/Inbox',
      provider_session_id: null, account_id: null, status: 'idle', last_preview: 'Improve issue',
      max_turns: null, max_budget_usd: null, total_cost_usd: 0, pinned: 0, archived: 0,
      created_at: now - 50, updated_at: now - 50, project_id: 'p1', project: 'Quire', project_set: 1,
    };
    assert.equal(matches(baseChat, needle('invoice')), true);
    assert.equal(matches(baseChat, needle('inbox')), true);
    assert.equal(matches({ ...baseChat, title: `${capDot}ndex release` }, needle('index')), true);
    assert.equal(matches({ ...baseChat, title: 'Index release' }, needle(`${dotless}ndex`)), true);

    const folderRows = B.fieldsMod.fieldRows('cwd', {
      chat: baseChat,
      catalog: null,
      projects: [{ name: 'Inbox', path: '/Users/x/Inbox', is_git: true }],
      query: 'inbox',
    });
    assert.equal(folderRows.length, 1);
    assert.equal(folderRows[0].label, 'Inbox');

    // projectSections excludes folder-only guesses and archived background jobs,
    // and translates multi-host archive headings.
    const folderOnly = { ...baseChat, id: 'c-folder', project_by: 'folder', project_set: 0 };
    const bgJob = { ...baseChat, id: 'c-job', archived: 1, background: 1, updated_at: now - 90_000 };
    const quietChat = { ...baseChat, id: 'c-old', updated_at: now - 90_000 };
    B.langMod.resetPacks({ tr: { 'web/i18n': { strings: { archive: 'ARCH-TR' } } } });
    B.i18nMod.setLangPref('tr');
    const secs = projectSections(
      {
        h1: { cfg: { name: 'Studio' }, chats: [baseChat, folderOnly, bgJob, quietChat] },
        h2: { cfg: { name: 'Mini' }, chats: [{ ...quietChat, id: 'c-old-2', project_id: 'p2' }] },
      },
      { h1: 'p1', h2: 'p2' },
      '',
      now,
    );
    assert.deepEqual(secs.map((s) => [s.key, s.title, s.chats.map((c) => c.id)]), [
      ['chats:h1', 'Studio', ['c1']],
      ['__archive:h1', 'ARCH-TR \u00b7 Studio', ['c-old']],
      ['__archive:h2', 'ARCH-TR \u00b7 Mini', ['c-old-2']],
    ]);
    B.i18nMod.setLangPref('en');
    B.langMod.resetPacks({});

    // Palette and Projects screen search with capital-I names.
    B.fleetMod.useFleet.setState({
      hosts: {
        h1: {
          cfg: { host: 'panel.invalid', port: 8790, token: 'tk', name: 'Studio' },
          status: 'online', info: { name: 'Studio' }, catalog: null,
          chats: [baseChat], groups: [], agentMarks: {}, projectMarks: {},
          people: { names: [], me: null },
          projects: [{ name: 'Inbox', path: '/Users/x/Inbox', is_git: false }],
          residents: [], accounts: [], limits: {}, loading: {}, lastOnline: now, unheard: {},
        },
      },
      order: ['h1'], focus: 'h1', ready: true,
    });
    const hostEl = document.getElementById('root');
    const r = createRoot(hostEl);
    try {
      await React.act(async () => {
        r.render(React.createElement(B.Palette, {
          commands: [{ id: 'cmd', label: 'Install tool', run() {} }],
          onOpenChat() {}, onNewChatIn() {}, onClose() {},
        }));
      });
      const input = hostEl.querySelector('input');
      const setVal = Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, 'value').set;
      await React.act(async () => {
        setVal.call(input, 'invoice');
        input.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
      });
      assert.ok(hostEl.textContent.includes('Invoice export'));

      await React.act(async () => {
        r.render(React.createElement(B.Projects, { onNewChatIn() {}, onOpenChat() {} }));
      });
      const pInput = hostEl.querySelector('input');
      await React.act(async () => {
        setVal.call(pInput, 'inbox');
        pInput.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
      });
      assert.ok(hostEl.textContent.includes('Inbox'));
    } finally {
      await React.act(async () => r.unmount());
    }
  }

  // ── 4 · installTool timeout & planePass / PlaneFrame URL validation ───────
  {
    const calls = [];
    B.fleetMod.useFleet.setState({
      hosts: {
        'studio.example.test:8790': {
          cfg: { host: 'studio.example.test', port: 8790, token: 'tok', name: 'Studio' },
          status: 'online',
        },
      },
      order: ['studio.example.test:8790'],
      focus: 'studio.example.test:8790',
      call: async (key, type, data, timeoutMs) => {
        calls.push({ key, type, data, timeoutMs });
        return { provider: 'claude', version: '1.0.0', ok: true };
      },
    });
    await B.actions.installTool('studio.example.test:8790', 'claude');
    assert.equal(calls.at(-1).type, 'tool.install');
    assert.equal(calls.at(-1).timeoutMs, 16 * 60_000);

    let passBody = { base: 'http://studio.example.test:8791', upstream: 'http://plane.internal' };
    globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => passBody });
    let gate = await B.actions.planePass('studio.example.test:8790');
    assert.equal(gate.base, 'http://studio.example.test:8791');

    passBody = { base: 'https://plane.example.test', upstream: 'http://plane.internal' };
    gate = await B.actions.planePass('studio.example.test:8790');
    assert.equal(gate.base, 'https://plane.example.test');

    passBody = { base: 'javascript:void(0)', upstream: 'http://plane.internal' };
    gate = await B.actions.planePass('studio.example.test:8790');
    assert.equal(gate.base, '');

    passBody = { base: 'https://unrelated.other.test:8791', upstream: 'http://plane.internal' };
    gate = await B.actions.planePass('studio.example.test:8790');
    assert.equal(gate.base, '');

    const badSnap = B.divanMod.answered({
      machine: 'Studio',
      plane: 'javascript:void(0)',
      projects: [{ id: 'p1', name: 'Quire', slug: 'quire', plane: 'data:text/html,board' }],
    }, 100);
    assert.equal(badSnap.snapshot.plane, '');
    assert.equal(badSnap.snapshot.projects[0].plane, '');
    assert.equal(B.divanMod.planeOf({ k: badSnap }, 'k').link, '');

    const hostEl = document.getElementById('root');
    const r = createRoot(hostEl);
    try {
      B.divanMod.useDivanStore.setState({ snaps: { 'studio.example.test:8790': badSnap } });
      await React.act(async () => {
        r.render(React.createElement(B.PlaneFrame, { hostKey: 'studio.example.test:8790', url: 'javascript:void(0)' }));
      });
      assert.equal(hostEl.querySelector('iframe'), null);
    } finally {
      await React.act(async () => r.unmount());
    }
  }

  // ── 5 · done cards are not stuck; second computer's open items are shown and edited there
  {
    assert.equal(B.divanMod.stuck({ column: 'done', agent_status: 'failed' }), false);
    assert.equal(B.divanMod.stuck({ column: 'done', agent_status: 'blocked' }), false);
    assert.equal(B.divanMod.stuck({ column: 'in_progress', agent_status: 'failed' }), true);

    const now = 1_800_000_000;
    const s1 = B.divanMod.answered({
      machine: 'Studio',
      projects: [{
        id: 'proj-studio', name: 'Quire', slug: 'quire', updated_at: now - 10,
        open_items: [{
          id: 'open-1', project_id: 'proj-studio', title: 'Done on studio', body: '',
          state: 'done', owner: '', area: '', sort: 1, comments: [],
          created_at: now - 500, updated_at: now - 100, closed_at: now - 100,
        }],
      }],
      cards: [{
        id: 'done-failed', project_id: 'proj-studio', branch_id: 'b', branch: 'Engineering',
        column: 'done', position: 0, title: 'Settled manually', summary: '',
        executor: 'coding_agent', machine: null, repo: null, ustabasi_id: 1,
        agent_status: 'failed', agent_status_at: now - 50, agent_detail: '',
        created_at: now - 200, updated_at: now - 20, moved_at: now - 20,
      }],
    }, now);
    const s2 = B.divanMod.answered({
      machine: 'Mini',
      projects: [{
        id: 'proj-mini', name: 'Quire', slug: 'quire', updated_at: now - 900,
        open_items: [{
          id: 'open-2', project_id: 'proj-mini', title: 'Domain transfer on mini', body: 'Need registrar key',
          state: 'todo', owner: '', area: 'dns', sort: 1, comments: [],
          created_at: now - 300, updated_at: now - 300, closed_at: null,
        }],
      }],
      cards: [],
    }, now);
    const merged = B.divanMod.merge([
      { key: 'h-studio', name: 'Studio', state: s1 },
      { key: 'h-mini', name: 'Mini', state: s2 },
    ], now);
    assert.equal(merged.totals.stuck, 0);
    const quire = merged.projects[0];
    assert.equal(quire.stuck, 0);
    assert.deepEqual(quire.open.map((o) => [o.id, o.host]), [
      ['open-1', 'h-studio'],
      ['open-2', 'h-mini'],
    ]);

    const sent = [];
    B.fleetMod.useFleet.setState({
      hosts: {
        'h-studio': { cfg: { host: 's', port: 8790, token: 't1', name: 'Studio' }, status: 'online', chats: [], projects: [], groups: [], residents: [], accounts: [], limits: {}, loading: {}, people: { names: [], me: null }, agentMarks: {}, projectMarks: {} },
        'h-mini': { cfg: { host: 'm', port: 8790, token: 't2', name: 'Mini' }, status: 'online', chats: [], projects: [], groups: [], residents: [], accounts: [], limits: {}, loading: {}, people: { names: [], me: null }, agentMarks: {}, projectMarks: {} },
      },
      order: ['h-studio', 'h-mini'],
      focus: 'h-studio',
      call: async (key, type, data) => {
        sent.push({ key, type, data });
        if (type === 'divan.snapshot') return { projects: [], cards: [], agents: [] };
        return { project_id: data.project_id, open_items: [] };
      },
    });

    const hostEl = document.getElementById('root');
    const r = createRoot(hostEl);
    try {
      await React.act(async () => {
        r.render(React.createElement(B.StillOpen, { project: quire, now }));
      });
      assert.ok(hostEl.textContent.includes('Domain transfer on mini'));
      assert.ok(hostEl.textContent.includes('Done on studio'));
      const doneBtn = [...hostEl.querySelectorAll('button')].find((b) => b.textContent === 'Done');
      await React.act(async () => { doneBtn.click(); });
      const openWrite = sent.find((c) => c.type === 'divan.project.open');
      assert.equal(openWrite.key, 'h-mini');
      assert.equal(openWrite.data.project_id, 'proj-mini');
      assert.equal(openWrite.data.item_id, 'open-2');
      assert.deepEqual(openWrite.data.set, { state: 'done' });

      sent.length = 0;
      await React.act(async () => {
        r.render(React.createElement(B.Waiting, { view: merged, onCard() {} }));
      });
      assert.ok(hostEl.textContent.includes('Domain transfer on mini'));
      const markDone = [...hostEl.querySelectorAll('button')].find((b) => b.textContent === 'Mark done');
      await React.act(async () => { markDone.click(); });
      const plateWrite = sent.find((c) => c.type === 'divan.project.open');
      assert.equal(plateWrite.key, 'h-mini');
      assert.equal(plateWrite.data.project_id, 'proj-mini');
      assert.equal(plateWrite.data.item_id, 'open-2');
    } finally {
      await React.act(async () => r.unmount());
    }
  }

  // ── 6 · two open panels preserve each other's drafts and cleared sends ────
  {
    dom.window.localStorage.clear();
    let seq = 0;
    const openDraftTab = async () => {
      const w = new JSDOM('', { url: 'http://panel.invalid:8790/' }).window;
      windows.push(w);
      globalThis.window = w;
      return import(`${pathToFileURL(join(out, 'drafts-tab.mjs')).href}?t=${++seq}`);
    };
    const tabA = await openDraftTab();
    const tabB = await openDraftTab();
    tabB.useDrafts.getState().setText('h1/chat-1', 'Long draft in B');
    tabB.useDrafts.getState().setAttached('h1/chat-1', [{ name: 'spec.pdf', size: 10, type: 'application/pdf', lastModified: 1 }]);
    tabA.useDrafts.getState().setText('h1/chat-2', 'x');

    const tabC = await openDraftTab();
    assert.equal(tabC.draftText(tabC.useDrafts.getState(), 'h1/chat-1'), 'Long draft in B');
    assert.equal(tabC.draftAttached(tabC.useDrafts.getState(), 'h1/chat-1').length, 1);
    assert.equal(tabC.draftText(tabC.useDrafts.getState(), 'h1/chat-2'), 'x');

    // Tab D opens while chat-1 has a draft; Tab B sends/clears chat-1; Tab D edits chat-3;
    // a new Tab E must not see chat-1 resurrected.
    const tabD = await openDraftTab();
    assert.equal(tabD.draftText(tabD.useDrafts.getState(), 'h1/chat-1'), 'Long draft in B');
    tabB.useDrafts.getState().acknowledge('h1/chat-1', 'Long draft in B', tabB.draftAttached(tabB.useDrafts.getState(), 'h1/chat-1'));
    tabD.useDrafts.getState().setText('h1/chat-3', 'another thought');
    const tabE = await openDraftTab();
    assert.equal(tabE.draftText(tabE.useDrafts.getState(), 'h1/chat-1'), '');
    assert.equal(tabE.draftAttached(tabE.useDrafts.getState(), 'h1/chat-1').length, 0);
    assert.equal(tabE.draftText(tabE.useDrafts.getState(), 'h1/chat-3'), 'another thought');
    globalThis.window = dom.window;
  }

  // ── 7 · multiple filed tickets in one tool result all appear in Timeline ──
  {
    const output = '#41 queued: First piece  (worker claude)\n#42 queued: Second piece  (worker claude)';
    assert.deepEqual(B.filedMod.filedBy(output), [
      { id: 41, title: 'First piece' },
      { id: 42, title: 'Second piece' },
    ]);
    const items = [{
      kind: 'tool', id: 'tu1', tool: 'Bash', input: { command: 'ustabasi add' },
      output, isError: false, ts: 100,
    }];
    assert.equal(B.filedQueue.filesTickets(items), true);
    const described = [];
    const hostEl = document.getElementById('root');
    const r = createRoot(hostEl);
    try {
      await React.act(async () => {
        r.render(React.createElement(B.Timeline, {
          items, busy: false, pending: [], onRespond() {},
          tickets: {
            open() {},
            describe(id) { described.push(id); return null; },
          },
        }));
      });
      assert.ok(hostEl.querySelector('.dv-cardlink[data-ticket="41"]'));
      assert.ok(hostEl.querySelector('.dv-cardlink[data-ticket="42"]'));
      assert.ok(described.includes(41) && described.includes(42));
    } finally {
      await React.act(async () => r.unmount());
    }
  }

  // ── 8 · URL pairing requires confirmation, and only directoryKey sets packs/brand
  {
    const socks = [];
    class MockWS {
      static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
      constructor(url) {
        this.url = url;
        this.readyState = 0;
        socks.push(this);
        setTimeout(() => { if (this.readyState === 0) { this.readyState = 1; this.onopen?.(); } }, 0);
      }
      send(raw) {
        const req = JSON.parse(raw);
        const isHome = this.url.startsWith('ws://panel.invalid:8790/');
        let data = {};
        if (req.type === 'hello') data = { host: { name: isHome ? 'HomeMac' : 'OtherBox' }, catalog: null };
        else if (req.type === 'lang.get') {
          data = { packs: { 'web/i18n': { strings: { decisionAllow: isHome ? 'ALLOW-HOME' : 'ALLOW-OTHER' } } } };
        } else if (req.type === 'brand.get') {
          data = { version: isHome ? 'v-home' : 'v-other', brand: { name: isHome ? 'HomeBrand' : 'OtherBrand' }, assets: {} };
        } else if (req.type === 'chat.list') data = { chats: [], groups: [] };
        else if (req.type === 'host.projects') data = { projects: [] };
        else if (req.type === 'limits.get') data = { accounts: {} };
        setTimeout(() => this.onmessage?.({ data: JSON.stringify({ id: req.id, type: 'ok', data }) }), 0);
      }
      close() { this.readyState = 3; }
    }
    const prevWS = globalThis.WebSocket;
    globalThis.WebSocket = MockWS;
    try {
      let fseq = 0;
      const loadFleet = () => import(`${pathToFileURL(join(out, 'fleet-tab.mjs')).href}?f=${++fseq}`);

      // Foreign host in fragment on an empty browser: held for confirmation, not added.
      dom.window.localStorage.clear();
      dom.window.history.replaceState(null, '', '/#t=foreign-tok&h=other.invalid&p=8790&n=Other');
      const F1 = await loadFleet();
      F1.useFleet.getState().boot();
      assert.deepEqual(F1.useFleet.getState().order, []);
      assert.equal(dom.window.localStorage.getItem('rac.hosts'), null);
      assert.equal(F1.useFleet.getState().urlPairing?.host, 'other.invalid');
      F1.useFleet.getState().dismissUrlPairing();
      assert.equal(F1.useFleet.getState().urlPairing, null);
      assert.deepEqual(F1.useFleet.getState().order, []);

      // Existing pairing on serving computer: fragment with another token or another host
      // asks first and only adds/replaces once confirmed.
      dom.window.localStorage.setItem('rac.hosts', JSON.stringify([
        { host: 'panel.invalid', port: 8790, token: 'kept-token', name: 'HomeMac' },
      ]));
      dom.window.history.replaceState(null, '', '/#t=added-tok&h=second.invalid&p=8790&n=Second');
      const F2 = await loadFleet();
      F2.useFleet.getState().boot();
      assert.deepEqual(F2.useFleet.getState().order, ['panel.invalid:8790']);
      assert.equal(JSON.parse(dom.window.localStorage.getItem('rac.hosts')).length, 1);
      assert.equal(F2.useFleet.getState().urlPairing?.host, 'second.invalid');

      await tick(40);
      assert.equal(F2.pack('tr', 'web/i18n')?.strings?.decisionAllow, 'ALLOW-HOME');
      assert.equal(F2.brandName(), 'HomeBrand');

      // User presses yes: now the second computer is added, and its lang/brand do NOT overwrite HomeMac's.
      F2.useFleet.getState().confirmUrlPairing();
      assert.deepEqual(F2.useFleet.getState().order, ['panel.invalid:8790', 'second.invalid:8790']);
      await tick(40);
      assert.equal(F2.pack('tr', 'web/i18n')?.strings?.decisionAllow, 'ALLOW-HOME');
      assert.equal(F2.brandName(), 'HomeBrand');

      // Same-origin token replacement link while paired also waits for confirmation.
      dom.window.history.replaceState(null, '', '/#t=replacement-tok');
      const F3 = await loadFleet();
      F3.useFleet.getState().boot();
      assert.equal(F3.useFleet.getState().hosts['panel.invalid:8790'].cfg.token, 'kept-token');
      assert.equal(F3.useFleet.getState().urlPairing?.token, 'replacement-tok');
      F3.useFleet.getState().dismissUrlPairing();
      assert.equal(JSON.parse(dom.window.localStorage.getItem('rac.hosts'))[0].token, 'kept-token');

      for (const s of socks) s.close();
    } finally {
      globalThis.WebSocket = prevWS;
    }
  }

  // ── 9 · Havuz survives removal of the computer that supplied its cached pool
  {
    const sampleTool = {
      id: 't1', name: ' Tool', group: 'testing', status: 'verified',
      thumb: '~/projects/.havuz/t1.png', gallery: [{ path: '~/projects/.havuz/g1.png', from: 'readme' }],
    };
    B.fleetMod.useFleet.setState({
      ready: true,
      order: ['gone:8790'],
      focus: 'gone:8790',
      hosts: {
        'gone:8790': { cfg: { host: 'gone', port: 8790, token: 'tk', name: 'Gone' }, status: 'online' },
      },
    });
    globalThis.fetch = async () => ({
      ok: true, status: 200,
      json: async () => ({ generated_at: 1, tools: [sampleTool] }),
    });
    let latestPool = null;
    function PoolProbe() {
      latestPool = B.havuzMod.usePool();
      if (latestPool.state === 'ok') {
        B.havuzMod.thumbUrl(latestPool.host, sampleTool);
        B.havuzMod.shotsOf(latestPool.host, sampleTool);
      }
      return React.createElement('div', null, latestPool.state);
    }
    const hostEl = document.getElementById('root');
    const r = createRoot(hostEl);
    try {
      await React.act(async () => { r.render(React.createElement(PoolProbe)); });
      await tick(20);
      await React.act(async () => { r.render(React.createElement(PoolProbe)); });
      assert.equal(latestPool.state, 'ok');

      // Remove the computer and re-render: neither thumbUrl/shotsOf nor usePool throws.
      assert.equal(B.havuzMod.thumbUrl('missing:8790', sampleTool), '');
      assert.deepEqual(B.havuzMod.shotsOf('missing:8790', sampleTool), []);
      await React.act(async () => {
        B.fleetMod.useFleet.setState({ hosts: {}, order: [], focus: null, ready: true });
      });
      assert.equal(latestPool.state, 'missing');
    } finally {
      await React.act(async () => r.unmount());
    }
  }

  // ── 10 · bad_key and busy keep the daemon's specific English reason ───────
  {
    B.i18nMod.setLangPref('en');
    assert.equal(
      B.i18nMod.errText('bad_key', 'the codex CLI is not installed'),
      'the codex CLI is not installed',
    );
    assert.equal(
      B.i18nMod.errText('busy', "Finish or stop this account's active chats before replacing its sign-in."),
      "Finish or stop this account's active chats before replacing its sign-in.",
    );
    assert.equal(B.i18nMod.errText('busy', ''), 'The computer is busy with that. Try again shortly.');
    B.langMod.resetPacks({ tr: { 'web/i18n': { strings: { errBadKey: 'KEY-TR', errBusy: 'BUSY-TR' } } } });
    B.i18nMod.setLangPref('tr');
    assert.equal(B.i18nMod.errText('bad_key', 'the codex CLI is not installed'), 'KEY-TR');
    assert.equal(B.i18nMod.errText('busy', 'queue is full'), 'BUSY-TR');
    B.i18nMod.setLangPref('en');
    B.langMod.resetPacks({});
  }

  // ── 11 · stop threshold blocks starting new agent work on the board ───────
  {
    const now = Math.floor(Date.now() / 1000);
    B.machineMod.useThresholds.getState().setThreshold({ warn: 0.5, stop: 0.3 });
    const calls = [];
    B.fleetMod.useFleet.setState({
      ready: true,
      order: ['h-low'],
      focus: 'h-low',
      hosts: {
        'h-low': {
          cfg: { host: 'low', port: 8790, token: 'tk', name: 'Studio' },
          status: 'online', info: { name: 'Studio' },
        },
      },
      call: async (_k, type, data) => {
        calls.push({ type, data });
        if (type === 'board.snapshot') {
          return {
            rev: 1,
            you: { key: 'me', name: 'Me', admin: true },
            admin: { key: 'me', name: 'Me' },
            people: [{ key: 'me', name: 'Me', admin: true }],
            projects: [{ id: 'p1', key: 'QUI', name: 'Quire', slug: 'quire' }],
            sprints: [],
            meetings: [],
            items: [{
              id: 'it-1', ref: 'QUI-1', project_id: 'p1', title: 'Agent work',
              column: 'queued', position: 0, priority: 'medium', labels: [], kind: 'task',
              assignee: { kind: 'agent' }, status: 'idle', cancelled: false,
            }],
          };
        }
        return {};
      },
    });
    B.divanMod.useDivanStore.setState({
      snaps: {
        'h-low': B.divanMod.answered({
          machine: 'Studio',
          quota: { enabled: true, accounts: 1, blocked: 0, spent: false, left: 0.2, resets_at: now + 3600, unknown: false },
        }, now),
      },
    });

    let liveApi = null;
    function LiveProbe() {
      liveApi = B.boardLive.useBoardLive('h-low', null);
      return null;
    }
    const hostEl = document.getElementById('root');
    const r = createRoot(hostEl);
    try {
      await React.act(async () => { r.render(React.createElement(LiveProbe)); });
      await tick(20);
      calls.length = 0;

      await assert.rejects(
        () => liveApi.create({ project_id: 'p1', title: 'New agent item', assignee: { kind: 'agent' }, column: 'queued' }, { column: 'in_progress', position: 0 }),
        /under the 30% you set/,
      );
      assert.equal(calls.some((c) => c.type === 'board.item.create' || c.type === 'board.item.move'), false);

      await React.act(async () => {
        await liveApi.move({ id: 'it-1', column: 'in_progress', position: 0 });
      });
      assert.equal(calls.some((c) => c.type === 'board.item.move'), false);
      assert.match(liveApi.unfiled['it-1'] ?? '', /under the 30% you set/);
      assert.match(liveApi.refused ?? '', /under the 30% you set/);
    } finally {
      B.fleetMod.useFleet.setState({ call: realFleetCall });
      B.machineMod.useThresholds.getState().setThreshold({ warn: 0.2, stop: 0.05 });
      await React.act(async () => r.unmount());
    }
  }

  // ── 12 · multi-day freshness clock & summaryOf open card count ────────────
  {
    const thursday = new Date(2027, 0, 7, 10, 0, 0).getTime() / 1000;
    const sameDay = new Date(2027, 0, 7, 14, 0, 0).getTime() / 1000;
    const monday = new Date(2027, 0, 11, 14, 0, 0).getTime() / 1000;
    const threeDaysAgo = new Date(2027, 0, 4, 21, 2, 0).getTime() / 1000;

    const baseProj = {
      key: 'quire', name: 'Quire', slug: 'quire', summary: '', kind: 'SaaS',
      stage: '', started_at: null, milestones: [], open: [], repos: [], plane: '',
      hosts: ['h1'], machines: ['Studio'], ids: { h1: 'p1' }, audience: {}, branches: [],
      cards: [
        { id: 'd1', column: 'done' },
        { id: 'd2', column: 'done' },
        { id: 'd3', column: 'done' },
      ],
      counts: { done: 3 }, running: 0, waiting: 0, stuck: 0, unknown: 0,
      paused: 1, pausedUntil: sameDay, activity: null, updated_at: thursday,
      stale: false, staleMachines: [], lastSeen: null,
    };
    assert.equal(B.overviewMod.freshness(baseProj, thursday), 'resume 14:00');
    assert.match(B.overviewMod.freshness({ ...baseProj, pausedUntil: monday }, thursday), /^resume Mon.*14:00$/);
    assert.match(B.overviewMod.freshness({ ...baseProj, stale: true, lastSeen: threeDaysAgo }, thursday), /^last seen Mon.*21:02$/);

    assert.equal(B.overviewMod.summaryOf(baseProj), 'SaaS \u00b7 nothing open');
    assert.equal(
      B.overviewMod.summaryOf({
        ...baseProj,
        cards: [...baseProj.cards, { id: 'o1', column: 'queued' }, { id: 'o2', column: 'in_progress' }],
      }),
      'SaaS \u00b7 2 open cards',
    );
  }

  // ── 13 · pressing an already-open pane leaves another pane's maximised view
  {
    dom.window.localStorage.removeItem('divan.panes.v1');
    B.panesMod.usePanes.setState({ root: null, max: null });
    B.panesMod.usePanes.getState().open('studio', 'a');
    B.panesMod.usePanes.getState().open('studio', 'b');
    B.panesMod.usePanes.getState().maximise('studio:a');
    assert.equal(B.panesMod.usePanes.getState().max, 'studio:a');
    B.panesMod.usePanes.getState().open('studio', 'b');
    assert.equal(B.panesMod.usePanes.getState().max, null);
  }

  // ── 14 · ChatMenu error reporting & deleting the open chat in App ─────────
  {
    const alerts = [];
    dom.window.alert = (msg) => { alerts.push(String(msg)); };
    const nowSec = Math.floor(Date.now() / 1000);
    const chatNew = {
      id: 'c-new', title: 'Newest chat', group_id: null, owner: null, provider: 'claude',
      model: 'opus', effort: 'high', perm_mode: 'default', cwd: '/w',
      provider_session_id: null, account_id: null, status: 'idle', last_preview: 'latest',
      max_turns: null, max_budget_usd: null, total_cost_usd: 0, pinned: 0, archived: 0,
      created_at: nowSec - 100, updated_at: nowSec - 10, project_id: null, project: null, project_set: 0,
    };
    const chatOlder = { ...chatNew, id: 'c-older', title: 'Older chat', updated_at: nowSec - 20 };

    const hostEl = document.getElementById('root');
    let r = createRoot(hostEl);
    try {
      // Failed delete keeps DeleteChatDialog open and shows the error.
      let closed = false;
      await React.act(async () => {
        r.render(React.createElement(B.DeleteChatDialog, {
          onDelete: () => Promise.reject(new Error('Socket offline')),
          onClose: () => { closed = true; },
        }));
      });
      const delBtn = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Delete');
      await React.act(async () => { delBtn.click(); });
      assert.equal(closed, false);
      assert.equal(document.querySelector('[role="alert"]')?.textContent, 'Socket offline');

      // Failed pin from ChatMenu alerts the error, and failed rename keeps the dialog open.
      let menuClosed = false;
      await React.act(async () => {
        r.render(React.createElement(B.ChatMenu, {
          chat: chatNew, groups: [],
          onUpdate: () => Promise.reject(new Error('Pin refused')),
          onNewGroup: async () => {},
          onDelete: async () => {},
          onClose: () => { menuClosed = true; },
        }));
      });
      const pinBtn = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Pin');
      await React.act(async () => { pinBtn.click(); await tick(10); });
      assert.ok(alerts.includes('Pin refused'));

      menuClosed = false;
      await React.act(async () => {
        r.render(React.createElement(B.ChatMenu, {
          chat: chatNew, groups: [],
          onUpdate: () => Promise.reject(new Error('Rename refused')),
          onNewGroup: async () => {},
          onDelete: async () => {},
          onClose: () => { menuClosed = true; },
        }));
      });
      const renBtn = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Rename');
      await React.act(async () => { renBtn.click(); });
      const saveBtn = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Save');
      await React.act(async () => { saveBtn.click(); await tick(10); });
      assert.equal(menuClosed, false);
      assert.equal(document.querySelector('[role="alert"]')?.textContent, 'Rename refused');

      // Full App in /chats: opening a deleted chat's URL falls back to the newest chat;
      // deleting the open newest chat skips it while chat.deleted is still on its way,
      // opens the next newest chat, and replaces the URL.
      const chatOldest = { ...chatNew, id: 'c-oldest', title: 'Oldest chat', group_id: 'g-work', updated_at: nowSec - 30 };
      dom.window.history.replaceState(null, '', '/chats/missing-chat-id');
      let failDelete = true;
      let updateError = '';
      let interruptError = '';
      let appSock = null;
      const prevWS = globalThis.WebSocket;
      class AppWS {
        static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
        constructor(url) {
          this.url = url;
          this.readyState = 0;
          appSock = this;
          setTimeout(() => { if (this.readyState === 0) { this.readyState = 1; this.onopen?.(); } }, 0);
        }
        send(raw) {
          const req = JSON.parse(raw);
          const chatId = req.data?.chat_id;
          const reply = (data) => setTimeout(() => {
            if (this.readyState === 1) this.onmessage?.({ data: JSON.stringify({ id: req.id, type: 'ok', data }) });
          }, 0);
          const fail = (message) => setTimeout(() => {
            if (this.readyState === 1) {
              this.onmessage?.({
                data: JSON.stringify({ id: req.id, type: 'error', data: { code: 'error', message } }),
              });
            }
          }, 0);
          if (req.type === 'hello') return reply({ host: { name: 'Studio' }, catalog: null });
          if (req.type === 'chat.list') {
            return reply({ chats: [chatNew, chatOlder, chatOldest], groups: [{ id: 'g-work', name: 'Work' }] });
          }
          if (req.type === 'host.projects') return reply({ projects: [] });
          if (req.type === 'resident.list') return reply({ residents: [] });
          if (req.type === 'limits.get') return reply({ accounts: {} });
          if (req.type === 'fleet.list') return reply({ peers: [] });
          if (req.type === 'lang.get') return reply({ packs: {} });
          if (req.type === 'brand.get') return reply({ version: '', brand: {}, assets: {} });
          if (req.type === 'chat.update' && updateError) return fail(updateError);
          if (req.type === 'chat.interrupt' && interruptError) return fail(interruptError);
          if (req.type === 'chat.delete') {
            if (failDelete) return fail('Delete timed out');
            // Resolve before chat.deleted arrives, reproducing the in-flight window.
            setTimeout(() => {
              if (this.readyState === 1) {
                this.onmessage?.({
                  data: JSON.stringify({ type: 'event', event: 'chat.deleted', chat_id: chatId, ts: 210, data: { id: chatId } }),
                });
              }
            }, 25);
            return reply({ ok: true });
          }
          if (req.type === 'chat.get') {
            const c = chatId === 'c-new' ? chatNew : chatId === 'c-older' ? chatOlder : chatOldest;
            return reply({ chat: c, events: [], has_more: false });
          }
          if (req.type === 'divan.snapshot') return reply({ projects: [], cards: [], agents: [] });
          if (req.type === 'ustabasi.notifications') return reply({ available: false, items: [], last: 0 });
          if (req.type === 'handover.list') return reply({ handovers: [] });
          if (req.type === 'account.list') return reply({ accounts: [] });
          return reply({});
        }
        close() { this.readyState = 3; }
      }
      globalThis.WebSocket = AppWS;
      try {
        B.fleetMod.useFleet.setState({
          ready: true,
          urlPairing: null,
          order: [],
          focus: null,
          hosts: {},
          call: realFleetCall,
        });
        B.fleetMod.useFleet.getState().addHost({ host: 'panel.invalid', port: 8790, token: 'tk', name: 'Studio' });

        await React.act(async () => { r.render(React.createElement(B.App)); });
        await tick(60);
        assert.equal(dom.window.location.pathname, '/chats/c-new');

        // Reloading on an existing older chat honours that chat instead of jumping to c-new.
        await React.act(async () => { r.unmount(); });
        dom.window.history.replaceState(null, '', '/chats/c-older');
        const rOlder = createRoot(hostEl);
        await React.act(async () => { rOlder.render(React.createElement(B.App)); });
        await tick(30);
        assert.equal(dom.window.location.pathname, '/chats/c-older');
        await React.act(async () => { rOlder.unmount(); });

        dom.window.history.replaceState(null, '', '/chats/c-new');
        r = createRoot(hostEl);
        await React.act(async () => { r.render(React.createElement(B.App)); });
        await tick(30);
        assert.equal(dom.window.location.pathname, '/chats/c-new');

        // Sidebar row actions: failed delete keeps DeleteChatDialog open with error;
        // failed archive and drag-and-drop move show the sidebar error banner.
        const olderRowBtn = document.querySelector('[data-chat-title="c-older"]')?.closest('button');
        assert.ok(olderRowBtn);
        await React.act(async () => { olderRowBtn.focus(); });

        const sidebarDelBtn = olderRowBtn.parentElement.querySelector('button[title="Delete chat"]');
        assert.ok(sidebarDelBtn);
        await React.act(async () => { sidebarDelBtn.click(); });
        const confirmSidebarDel = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Delete');
        await React.act(async () => { confirmSidebarDel.click(); await tick(20); });
        assert.equal(document.querySelector('[role="alert"]')?.textContent, 'Delete timed out');
        const cancelSidebarDel = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Cancel');
        await React.act(async () => { cancelSidebarDel.click(); });
        assert.equal(document.querySelector('[role="alert"]'), null);

        updateError = 'Archive refused';
        await React.act(async () => { olderRowBtn.focus(); });
        const sidebarArchBtn = olderRowBtn.parentElement.querySelector('button[title="Archive chat"]');
        assert.ok(sidebarArchBtn);
        await React.act(async () => { sidebarArchBtn.click(); await tick(20); });
        assert.equal(document.querySelector('[role="alert"][data-sidebar-error]')?.textContent, 'Archive refused');

        updateError = 'Move refused';
        const groupSection = document.querySelector('[data-section="g-work"]');
        assert.ok(groupSection);
        const dropEv = new dom.window.Event('drop', { bubbles: true, cancelable: true });
        Object.defineProperty(dropEv, 'dataTransfer', {
          value: {
            types: ['application/x-rac-chat'],
            getData: (t) => (t === 'application/x-rac-chat' ? 'panel.invalid:8790/c-older' : ''),
          },
        });
        await React.act(async () => { groupSection.dispatchEvent(dropEv); await tick(20); });
        assert.equal(document.querySelector('[role="alert"][data-sidebar-error]')?.textContent, 'Move refused');
        updateError = '';

        // Open menu -> Delete chat -> fails first: dialog stays open with error, address stays /chats/c-new.
        const menuBtn = document.querySelector('button[aria-label="Chat menu"]');
        await React.act(async () => { menuBtn.click(); });
        const openDel = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Delete chat');
        await React.act(async () => { openDel.click(); });
        const confirmDel = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Delete');
        await React.act(async () => { confirmDel.click(); await tick(20); });
        assert.equal(dom.window.location.pathname, '/chats/c-new');
        assert.equal(document.querySelector('[role="alert"]:not([data-sidebar-error])')?.textContent, 'Delete timed out');

        // Retry delete -> succeeds: skips c-new immediately while chat.deleted is still in flight, selects c-older.
        failDelete = false;
        const retryDel = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Delete');
        await React.act(async () => { retryDel.click(); await tick(15); });
        assert.equal(dom.window.location.pathname, '/chats/c-older');
        await tick(30);
        assert.equal(dom.window.location.pathname, '/chats/c-older');

        // External / sidebar chat.deleted broadcast clears the open chat and moves to the remaining one.
        await React.act(async () => {
          appSock.onmessage?.({
            data: JSON.stringify({ type: 'event', event: 'chat.deleted', chat_id: 'c-older', ts: 220, data: { id: 'c-older' } }),
          });
          await tick(30);
        });
        assert.equal(dom.window.location.pathname, '/chats/c-oldest');

        // Failed Stop (onInterrupt) in ChatComposer renders the error visibly above the composer.
        interruptError = 'Stop refused';
        await React.act(async () => {
          const cur = B.fleetMod.useFleet.getState().hosts['panel.invalid:8790'];
          B.fleetMod.useFleet.setState({
            hosts: {
              'panel.invalid:8790': {
                ...cur,
                chats: cur.chats.map((c) => (c.id === 'c-oldest' ? { ...c, status: 'running' } : c)),
              },
            },
          });
        });
        const stopBtn = document.querySelector('button[aria-label="Stop"]');
        assert.ok(stopBtn);
        await React.act(async () => { stopBtn.click(); await tick(20); });
        assert.ok(document.body.textContent.includes('Stop refused'));
        interruptError = '';

        // A pending URL pairing renders the confirmation dialog in App: Cancel dismisses it,
        // and Pair adds the computer only after confirmation.
        await React.act(async () => {
          B.fleetMod.useFleet.setState({
            urlPairing: { host: 'pending.invalid', port: 8790, token: 'p-tok', name: 'PendingBox' },
          });
        });
        assert.ok(document.body.textContent.includes('pending.invalid:8790'));
        const cancelPair = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Cancel');
        await React.act(async () => { cancelPair.click(); });
        assert.equal(B.fleetMod.useFleet.getState().urlPairing, null);
        assert.equal(B.fleetMod.useFleet.getState().order.includes('pending.invalid:8790'), false);

        await React.act(async () => {
          B.fleetMod.useFleet.setState({
            urlPairing: { host: 'confirmed.invalid', port: 8790, token: 'c-tok', name: 'ConfirmedBox' },
          });
        });
        const confirmPair = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Pair');
        await React.act(async () => { confirmPair.click(); });
        assert.equal(B.fleetMod.useFleet.getState().urlPairing, null);
        assert.equal(B.fleetMod.useFleet.getState().order.includes('confirmed.invalid:8790'), true);
      } finally {
        appSock?.close();
        globalThis.WebSocket = prevWS;
      }
    } finally {
      await React.act(async () => r.unmount());
    }
  }

  console.log('panel common checks passed');
} catch (err) {
  console.error(err);
  exitCode = 1;
} finally {
  for (const w of windows) {
    try { w.close(); } catch { /* already closed */ }
  }
  rmSync(out, { recursive: true, force: true });
}
process.exit(exitCode);
