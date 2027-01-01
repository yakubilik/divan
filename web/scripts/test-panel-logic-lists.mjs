#!/usr/bin/env node
/** Shared logic, lists, shells, cards and timeline behavior across the panel.
 *
 *     cd web && node scripts/test-panel-logic-lists.mjs
 */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, readFileSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'panel-logic-lists');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div><div id="term"></div></body></html>', {
  url: 'http://10.0.0.1:8790/', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of ['window', 'document', 'localStorage', 'sessionStorage', 'HTMLElement', 'Element', 'Node',
                    'Event', 'CustomEvent', 'KeyboardEvent', 'MouseEvent', 'getComputedStyle',
                    'requestAnimationFrame', 'cancelAnimationFrame', 'location', 'history']) {
  globalThis[name] = w[name];
}
try {
  Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
} catch { /* keep node's own */ }
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  if (!globalThis[name]) {
    globalThis[name] = class { observe() {} unobserve() {} disconnect() {} };
    w[name] = globalThis[name];
  }
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
if (w.HTMLCanvasElement) w.HTMLCanvasElement.prototype.getContext = () => null;
if (!w.Element.prototype.scrollIntoView) w.Element.prototype.scrollIntoView = function () {};
if (!w.matchMedia) {
  w.matchMedia = (media) => ({
    matches: false, media, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  });
  globalThis.matchMedia = w.matchMedia;
}

await build({
  stdin: {
    contents: [
      "export * as Plan from './src/lib/plan';",
      "export * as Project from './src/lib/project';",
      "export * as Run from './src/lib/run';",
      "export * as Screen from './src/lib/screen';",
      "export * as SessionsLib from './src/lib/sessions';",
      "export { Sessions } from './src/components/Sessions';",
      "export * as StepFace from './src/lib/step-face';",
      "export * as Tell from './src/lib/tell';",
      "export * as Divan from './src/lib/divan';",
      "export * as Term from './src/lib/term';",
      "export * as XtermView from './src/lib/xterm-view';",
      "export { Shells } from './src/components/Shells';",
      "export * as TicketLib from './src/lib/ticket';",
      "export * as TimelineLib from './src/lib/timeline';",
      "export { Timeline } from './src/components/Timeline';",
      "export * as TodayLib from './src/lib/today';",
      "export * as WaitingLib from './src/lib/waiting';",
      "export * as WidgetsLib from './src/lib/widgets';",
      "export { Widget } from './src/components/Widget';",
      "export * as Work from './src/lib/work';",
      "export { useFleet, hostKey, clientFor } from './src/lib/fleet';",
      "export { RacClient } from './src/lib/ws';",
    ].join('\n'),
    resolveDir: web,
  },
  outfile: join(out, 'bundle.mjs'),
  bundle: true,
  external: ['react', 'react-dom', 'react-dom/client', 'react/jsx-runtime', 'zustand'],
  platform: 'browser',
  format: 'esm',
  jsx: 'automatic',
  plugins: [{
    name: 'no-css',
    setup(b) {
      b.onResolve({ filter: /\.css$/ }, (a) => ({ path: a.path, namespace: 'css' }));
      b.onLoad({ filter: /.*/, namespace: 'css' }, () => ({ contents: '' }));
    },
  }],
  loader: { '.png': 'dataurl', '.css': 'empty' },
  define: { 'import.meta.env.DEV': 'false' },
  logLevel: 'silent',
});

const M = await import(pathToFileURL(join(out, 'bundle.mjs')).href);
const React = await import('react');
const { createElement: h, act } = React;
const { createRoot } = await import('react-dom/client');

M.RacClient.prototype.connect = function () {};
const cfgA = { host: '10.0.0.1', port: 8790, token: 'tok-a', name: 'studio' };
const cfgB = { host: '10.0.0.2', port: 8790, token: 'tok-b', name: 'mini' };
M.useFleet.getState().addHost(cfgA);
M.useFleet.getState().addHost(cfgB);
const HOST_A = M.hostKey(cfgA);
const HOST_B = M.hostKey(cfgB);
M.useFleet.setState((s) => ({
  hosts: {
    ...s.hosts,
    [HOST_A]: { ...s.hosts[HOST_A], status: 'online' },
    [HOST_B]: { ...s.hosts[HOST_B], status: 'online' },
  },
}));

const root = createRoot(document.getElementById('root'));

try {
  // ── 1. Plan: reopened cards from a closed sprint return to the backlog; roadmap keeps today in view
  {
    const sprints = [
      { id: 's-closed', project_id: 'p1', name: 'Sprint 1', goal: '', state: 'closed', seq: 1, start_at: null, end_at: null },
      { id: 's-active', project_id: 'p1', name: 'Sprint 2', goal: '', state: 'active', seq: 2, start_at: null, end_at: null },
    ];
    const item = (id, column, sprint_id) => ({
      id, project_id: 'p1', seq: 1, title: id, summary: '', kind: 'task', column, position: 0,
      sprint_id, parent_id: null, rank: null, cancelled: false, created_at: 100, updated_at: 100,
    });
    const secs = M.Plan.sections([
      item('reopened', 'in_progress', 's-closed'),
      item('finished', 'done', 's-closed'),
      item('active-card', 'queued', 's-active'),
    ], sprints);
    const backlog = secs.find((s) => s.sprint === null);
    assert.deepEqual(backlog.items.map((i) => i.id), ['reopened']);

    const now = new Date(2026, 11, 31, 10, 0, 0).getTime() / 1000;
    const months = M.Plan.roadmapRange(now, 'months', now - 120 * 86400);
    const weeks = M.Plan.roadmapRange(now, 'weeks', now - 60 * 86400);
    assert.ok(M.Plan.bar(now, now, months) !== null, 'months scale keeps today inside the window');
    assert.ok(M.Plan.bar(now, now, weeks) !== null, 'weeks scale keeps today inside the window');
  }
  console.log('ok - plan sections and roadmap window');

  // ── 2. Project: future live milestones and calendar-day milestone countdowns
  {
    const now = new Date(2026, 11, 31, 10, 0, 0).getTime() / 1000;
    const todayMidnight = new Date(2026, 11, 31, 0, 0, 0).getTime() / 1000;
    const tomorrowMidnight = new Date(2027, 0, 1, 0, 0, 0).getTime() / 1000;
    const twoDaysMidnight = new Date(2027, 0, 2, 0, 0, 0).getTime() / 1000;
    const futureLaunch = new Date(2027, 2, 1, 0, 0, 0).getTime() / 1000;
    const baseProj = {
      key: 'quire', name: 'Quire', slug: 'quire', summary: '', kind: '', stage: 'live',
      started_at: null, milestones: [], open: [], repos: [], plane: '',
      hosts: [HOST_A], machines: ['studio'], ids: { [HOST_A]: 'p1' }, audience: {},
      branches: [], cards: [], counts: {}, running: 0, waiting: 0, stuck: 0,
      unknown: 0, paused: 0, pausedUntil: null, activity: null, updated_at: now,
      stale: false, staleMachines: [], lastSeen: null,
    };

    const planned = {
      ...baseProj,
      stage: 'build',
      milestones: [{ id: 'm-live', project_id: 'p1', kind: 'live', title: 'Public launch', note: '', at: futureLaunch }],
    };
    const plannedFacts = M.Project.facts(planned, now);
    assert.equal(plannedFacts.find((f) => f.key === 'live'), undefined, 'future live milestone is not Live since');
    assert.equal(plannedFacts.find((f) => f.key === 'next')?.note.startsWith('Public launch · in '), true);
    assert.equal(
      M.Project.metaLine({ ...baseProj, stage: 'live', milestones: planned.milestones }, now),
      'live · runs on studio',
      'metaLine ignores future stage milestones',
    );

    const tomorrowFacts = M.Project.facts({
      ...baseProj,
      milestones: [{ id: 'm1', project_id: 'p1', kind: 'target', title: 'Release', note: '', at: tomorrowMidnight }],
    }, now);
    assert.equal(tomorrowFacts.find((f) => f.key === 'next')?.note, 'Release · in 1 day');

    const twoDayFacts = M.Project.facts({
      ...baseProj,
      milestones: [{ id: 'm2', project_id: 'p1', kind: 'target', title: 'Audit', note: '', at: twoDaysMidnight }],
    }, now);
    assert.equal(twoDayFacts.find((f) => f.key === 'next')?.note, 'Audit · in 2 days');

    const todayFacts = M.Project.facts({
      ...baseProj,
      milestones: [{ id: 'm0', project_id: 'p1', kind: 'target', title: 'Freeze', note: '', at: todayMidnight }],
    }, now);
    assert.equal(todayFacts.find((f) => f.key === 'next')?.note, 'Freeze · today');
  }
  console.log('ok - project milestone dates and countdowns');

  // ── 3. Run: polling resumes when a ticket moves or after the idle interval, without setting jumped
  {
    const client = M.clientFor(HOST_A);
    let reply = { available: true, reason: 'never_run', events: [], cursor: null, live: false, caught_up: true, shots: [] };
    let calls = 0;
    client.call = async (type) => {
      assert.equal(type, 'ustabasi.run');
      calls++;
      return reply;
    };
    let state;
    function Watch({ ticket }) { state = M.Run.useRun(HOST_A, 77, ticket); return null; }

    await act(async () => root.render(h(Watch, { ticket: { status: 'queued', stage: 'worker', round: 1 } })));
    assert.equal(state.silence, 'neverRun');
    assert.equal(state.live, false);
    const afterOpen = calls;

    reply = {
      available: true, reason: '', run: 'r1-worker-100', reset: true, cursor: 'r1-worker-100:40',
      live: true, caught_up: true, shots: [],
      events: [{ k: 'text', text: 'Started work.' }],
    };
    await act(async () => root.render(h(Watch, { ticket: { status: 'running', stage: 'worker', round: 1, started_at: 100 } })));
    assert.ok(calls > afterOpen, 'moving the ticket triggers an immediate poll');
    assert.equal(state.live, true);
    assert.equal(state.jumped, false, 'a new run is not marked as jumped');
    assert.equal(state.turns.length, 1);

    // Finish r1, then let r1-verifier begin without changing the ticket prop, advancing Date.now past RUN_IDLE_POLL_MS.
    reply = { available: true, reason: '', run: 'r1-worker-100', reset: false, cursor: 'r1-worker-100:40', live: false, caught_up: true, events: [], shots: [] };
    await act(async () => { await new Promise((r) => setTimeout(r, M.Run.RUN_POLL_MS + 150)); });
    assert.equal(state.live, false);

    const realNow = Date.now;
    Date.now = () => realNow() + M.Run.RUN_IDLE_POLL_MS + 1000;
    try {
      reply = {
        available: true, reason: '', run: 'r1-verifier-200', reset: true, cursor: 'r1-verifier-200:30',
        live: true, caught_up: true, shots: [],
        events: [{ k: 'text', text: 'Verifying criteria.' }],
      };
      await act(async () => { await new Promise((r) => setTimeout(r, M.Run.RUN_POLL_MS + 150)); });
      assert.equal(state.live, true, 'idle polling discovers a later run even before the card refreshes');
      assert.equal(state.jumped, false, 'switching from worker run to verifier run does not set jumped');
      assert.equal(state.turns[0].text, 'Verifying criteria.');
    } finally {
      Date.now = realNow;
    }
    await act(async () => root.render(null));
  }
  console.log('ok - live run view picks up subsequent runs');

  // ── 4. Screen: localIsMac recognizes Chromium userAgentData.platform === "macOS"
  {
    const prev = Object.getOwnPropertyDescriptor(w.navigator, 'userAgentData');
    Object.defineProperty(w.navigator, 'userAgentData', {
      value: { platform: 'macOS' }, configurable: true,
    });
    try {
      assert.equal(M.Screen.localIsMac(), true);
      assert.equal(M.Screen.clipboardChord({ key: 'c', code: 'KeyC', metaKey: true, ctrlKey: false, altKey: false, shiftKey: false }), 'copy');
      assert.equal(M.Screen.clipboardChord({ key: 'c', code: 'KeyC', metaKey: false, ctrlKey: true, altKey: false, shiftKey: false }), null);
    } finally {
      if (prev) Object.defineProperty(w.navigator, 'userAgentData', prev);
      else delete w.navigator.userAgentData;
    }
  }
  console.log('ok - macOS detection on Chromium userAgentData');

  // ── 5. Sessions dock: clicking an unminimised 3rd question tab opens it, and yields a chat slot when full
  {
    M.SessionsLib.useDock.setState({ minimised: [], closed: {}, raised: [] });
    M.Tell.useTold.setState({ chats: [], minimised: [], places: {} });
    const card = (n) => ({
      id: `c${n}`, host: HOST_A, machine: 'studio', project_id: 'p1', projectKey: 'quire', project: 'Quire',
      title: `Question ${n}`, summary: '', column: 'in_progress', position: n, executor: 'coding_agent',
      agent_status: 'asking', agent_detail: `Pick option for ${n}?`, agent_status_at: 100 + n,
      ustabasi_id: n, created_at: 50, updated_at: 100 + n, moved_at: 90, stale: false,
    });
    const view = {
      now: 500, hosts: [], projects: [], cards: [card(1), card(2), card(3)],
      agents: [], totals: { running: 0, waiting: 3, stuck: 0, unknown: 0, paused: 0, doneToday: 0 },
    };
    await act(async () => root.render(h(M.Sessions, { view })));
    const tabFor = (label) => [...document.querySelectorAll('[data-corner] button')]
      .find((b) => b.getAttribute('title')?.includes(label));
    const tab3 = tabFor('Question 3');
    assert.ok(tab3, 'third question is drawn as a tab');
    assert.ok(!document.body.textContent.includes('Pick option for 3?'), 'third question starts closed');
    await act(async () => { tab3.click(); });
    assert.ok(document.body.textContent.includes('Pick option for 3?'), 'clicking the third question tab opens its window');

    // Fill both corner slots with two started chats and press a closed question tab.
    M.useFleet.setState((s) => ({
      hosts: {
        ...s.hosts,
        [HOST_A]: {
          ...s.hosts[HOST_A],
          chats: [
            { id: 'ch1', title: 'Chat one', status: 'idle', cwd: '/workspace', provider: 'claude', model: 'opus', perm_mode: 'default', effort: 'high', updated_at: 10, created_at: 10 },
            { id: 'ch2', title: 'Chat two', status: 'idle', cwd: '/workspace', provider: 'claude', model: 'opus', perm_mode: 'default', effort: 'high', updated_at: 20, created_at: 20 },
            { id: 'ch3', title: 'Chat three', status: 'idle', cwd: '/workspace', provider: 'claude', model: 'opus', perm_mode: 'default', effort: 'high', updated_at: 30, created_at: 30 },
          ],
        },
      },
    }));
    M.Tell.useTold.getState().start({ host: HOST_A, chatId: 'ch1', title: 'Chat one', at: 10 });
    M.Tell.useTold.getState().start({ host: HOST_A, chatId: 'ch2', title: 'Chat two', at: 20 });
    await act(async () => root.render(h(M.Sessions, { view })));
    assert.ok(!document.body.textContent.includes('Pick option for 1?'), 'two chat windows take both slots');
    const q1Tab = tabFor('Question 1');
    assert.ok(q1Tab);
    await act(async () => { q1Tab.click(); });
    assert.ok(document.body.textContent.includes('Pick option for 1?'), 'pressing a question tab yields one chat slot and opens the question');

    // Also verify useTold.restore promotes a 3rd unminimised chat tab into the open panels.
    M.Tell.useTold.setState({
      chats: [
        { host: HOST_A, chatId: 'ch3', title: 'Chat three', at: 30 },
        { host: HOST_A, chatId: 'ch2', title: 'Chat two', at: 20 },
        { host: HOST_A, chatId: 'ch1', title: 'Chat one', at: 10 },
      ],
      minimised: [],
      places: {},
    });
    M.Tell.useTold.getState().restore(`${HOST_A}:ch1`);
    const arranged = M.Tell.arrangeTold(M.Tell.useTold.getState().chats, M.Tell.useTold.getState().minimised);
    assert.ok(arranged.panels.some((c) => c.chatId === 'ch1'), 'restoring an unminimised 3rd chat tab brings it into open panels');
    await act(async () => root.render(null));
  }
  console.log('ok - sessions dock raises closed tabs');

  // ── 6. StepFace: truncated Write/Edit inputs omit line counts while still listing changed files
  {
    const cutWrite = { file_path: '/workspace/big.ts', content: `${'line\n'.repeat(80)}… (+11200)` };
    const cutEdit = { file_path: '/workspace/mod.ts', old_string: `${'a\n'.repeat(80)}… (+4000)`, new_string: `${'a\n'.repeat(80)}… (+4010)` };
    assert.equal(M.StepFace.countsOf('Write', cutWrite), null);
    assert.equal(M.StepFace.countsOf('Edit', cutEdit), null);
    const files = M.StepFace.changedFiles([
      { kind: 'tool', id: 'r1', ts: 1, tool: 'Read', input: { file_path: '/workspace/read.ts' }, output: '', isError: false, running: false },
      { kind: 'tool', id: 'w1', ts: 2, tool: 'Write', input: cutWrite, output: 'ok', isError: false, running: false },
      { kind: 'tool', id: 'e1', ts: 3, tool: 'Edit', input: cutEdit, output: 'ok', isError: false, running: false },
    ]);
    assert.deepEqual(files.map((f) => ({ name: f.name, add: f.add, del: f.del })), [
      { name: 'big.ts', add: null, del: null },
      { name: 'mod.ts', add: null, del: null },
    ]);
  }
  console.log('ok - truncated tool inputs omit partial line counts');

  // ── 7. Tell: whereFor picks only from the target computer's own repositories
  {
    const snapA = M.Divan.answered({
      machine: 'studio', os: 'Darwin', at: 100,
      projects: [{ id: 'pa', name: 'Quire', slug: 'quire', repos: ['/Users/you/projects/quire'], counts: {} }],
      cards: [], agents: [],
    }, 100);
    const snapB = M.Divan.answered({
      machine: 'mini', os: 'Darwin', at: 100,
      projects: [
        { id: 'pb', name: 'Quire', slug: 'quire', repos: ['/Users/test/work/nested/quire'], counts: {} },
        { id: 'pb2', name: 'NoRepoHere', slug: 'norepohere', repos: [], counts: {} },
      ],
      cards: [], agents: [],
    }, 100);
    const snapA2 = M.Divan.answered({
      machine: 'studio', os: 'Darwin', at: 100,
      projects: [
        ...snapA.snapshot.projects,
        { id: 'pa2', name: 'NoRepoHere', slug: 'norepohere', repos: ['/Users/you/projects/norepohere'], counts: {} },
      ],
      cards: [], agents: [],
    }, 100);
    const merged = M.Divan.merge([
      { key: HOST_A, name: 'studio', status: 'online', state: snapA2 },
      { key: HOST_B, name: 'mini', status: 'online', state: snapB },
    ], 100);
    const quire = merged.projects.find((p) => p.slug === 'quire');
    const noRepoOnB = merged.projects.find((p) => p.slug === 'norepohere');
    const hosts = {
      [HOST_A]: { status: 'online', projects: [{ path: '/Users/you/projects/quire' }, { path: '/Users/you/projects/norepohere' }] },
      [HOST_B]: { status: 'online', projects: [] }, // nested repo is not a direct child in projects
    };
    assert.deepEqual(M.Tell.whereFor(quire, hosts, HOST_B), {
      host: HOST_B, cwd: '/Users/test/work/nested/quire', project: 'Quire',
    });
    assert.deepEqual(M.Tell.whereFor(noRepoOnB, hosts, HOST_B), {
      host: HOST_B, cwd: null, project: 'NoRepoHere',
    });
  }
  console.log('ok - scoped chats use only the target host repositories');

  // ── 8. Term & XtermView: async scrollback replay drops query answers; Option, Ctrl+Shift+V and paste sanitization
  {
    const written = [];
    const client = M.clientFor(HOST_A);
    client.call = async (type, data) => {
      if (type === 'term.open') return { term_id: 'sh1', cols: 80, rows: 24, cwd: '/workspace', shell: 'zsh' };
      if (type === 'term.write') { written.push(data.data); return { written: data.data.length }; }
      if (type === 'term.resize') return {};
      return {};
    };
    let finishReplay;
    let emitFromTerm;
    M.Term.setViewFactory(async () => ({
      cols: 80, rows: 24,
      write(_data, done) {
        if (done) finishReplay = done;
      },
      onData(fn) { emitFromTerm = fn; },
      onResize() {}, fit() {}, focus() {}, dispose() {},
    }));
    M.Term.useShells.setState({ shells: [], active: {}, refused: {} });
    M.useFleet.setState({ focus: HOST_A });
    const sh = await M.Term.useShells.getState().open(HOST_A);
    // Simulate scrollback already holding a terminal query before Shells mounts.
    M.Term.onTermEvent(HOST_A, { event: 'term.output', data: { term_id: sh.termId, data: 'prompt$ \x1b[c' } });
    await act(async () => root.render(h(M.Shells, { header: null })));
    await act(async () => { await Promise.resolve(); });
    assert.ok(emitFromTerm && finishReplay, 'scrollback write registered completion callback');
    emitFromTerm('\x1b[?1;2c');
    assert.deepEqual(written, [], 'terminal response emitted before scrollback replay completes is ignored');
    finishReplay();
    emitFromTerm('ls\n');
    assert.deepEqual(written, ['ls\n'], 'keystrokes after scrollback replay reach the shell');
    await act(async () => root.render(null));

    // Verify cleanPaste and XtermView key/paste handling.
    assert.equal(M.XtermView.cleanPaste('echo ok\x1b[201~\x07\x9b201~\tend\r\n'), 'echo ok[201~201~\tend\r\n');
    const xtermSrc = readFileSync(join(web, 'src/lib/xterm-view.ts'), 'utf8');
    assert.ok(!/macOptionIsMeta\s*:\s*true/.test(xtermSrc), 'macOptionIsMeta is not forced on');

    const box = document.getElementById('term');
    box.innerHTML = '';
    const realView = await M.XtermView.createView(box);
    const gotData = [];
    realView.onData((d) => gotData.push(d));
    const ta = box.querySelector('textarea');
    assert.ok(ta, 'xterm mounted its textarea');
    const keyEv = new w.KeyboardEvent('keydown', { key: 'V', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true });
    ta.dispatchEvent(keyEv);
    assert.equal(keyEv.defaultPrevented, false, 'Ctrl+Shift+V does not cancel native browser paste');

    const pasteEv = new w.Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(pasteEv, 'clipboardData', {
      value: { getData: (t) => (t === 'text/plain' ? 'first\x1b[201~second\nline' : '') },
    });
    ta.dispatchEvent(pasteEv);
    assert.equal(pasteEv.defaultPrevented, true, 'capture paste handler handles clipboard text');
    assert.ok(gotData.length === 1 && !gotData[0].includes('\x1b[201~second'), 'control bytes are stripped before paste');
    assert.ok(gotData[0].includes('first[201~second'), 'printable characters remain intact');
    realView.dispose();
  }
  console.log('ok - terminal scrollback replay, keyboard shortcuts and paste filtering');

  // ── 9. Ticket: backlog-held ticket with old ask is not shown as an active Hermes question
  {
    const card = { agent_status: 'queued', agent_detail: '', title: 'Refactor list', ustabasi_id: 12 };
    const parked = { id: 12, status: 'queued', held: true, ask: 'Which bucket?', escalation: '- Which bucket?' };
    assert.equal(M.TicketLib.question(card, parked), null);
    const hermesHeld = { id: 12, status: 'running', held: true, ask: 'Which bucket?', escalation: '' };
    assert.equal(M.TicketLib.question({ ...card, agent_status: 'running' }, hermesHeld)?.held, true);
  }
  console.log('ok - backlog-held ticket question classification');

  // ── 10. Timeline: mid-stream user message does not split or duplicate assistant reply; pool.exhausted clears busy and renders
  {
    let items = [];
    for (const ev of [
      { seq: 1, ts: 10, event: 'text.delta', data: { segment: 0, text: 'First half ' } },
      { seq: 2, ts: 11, event: 'message.user', data: { text: 'Also check edge case', queued: true, delivery_state: 'pending' } },
      { ts: 12, event: 'text.delta', data: { segment: 0, text: 'and second half.' } },
      { seq: 3, ts: 13, event: 'message.assistant', data: { segment: 0, text: 'First half and second half.' } },
    ]) {
      items = M.TimelineLib.apply(items, ev);
    }
    const replies = items.filter((it) => it.kind === 'assistant');
    assert.equal(replies.length, 1, 'mid-stream user message leaves a single assistant bubble');
    assert.equal(replies[0].text, 'First half and second half.');
    assert.equal(replies[0].done, true);

    // An interrupted turn closes the open assistant bubble across a trailing user message.
    let stopped = [];
    for (const ev of [
      { ts: 20, event: 'text.delta', data: { segment: 0, text: 'Partial' } },
      { seq: 4, ts: 21, event: 'message.user', data: { text: 'Next question', queued: true } },
      { seq: 5, ts: 22, event: 'turn.error', data: { message: 'stopped' } },
      { ts: 23, event: 'text.delta', data: { segment: 0, text: 'Fresh turn' } },
    ]) {
      stopped = M.TimelineLib.apply(stopped, ev);
    }
    const stoppedReplies = stopped.filter((it) => it.kind === 'assistant');
    assert.equal(stoppedReplies.length, 2);
    assert.equal(stoppedReplies[0].done, true);
    assert.equal(stoppedReplies[0].text, 'Partial');
    assert.equal(stoppedReplies[1].text, 'Fresh turn');

    // Live feed and buffered open: pool.exhausted clears busy, stops running tools, and renders reason + switch + learned lines.
    const client = M.clientFor(HOST_A);
    client.call = async (type) => {
      assert.equal(type, 'chat.get');
      return { events: [], busy: false, truncated: false, more: false };
    };
    M.useFleet.setState((s) => ({
      hosts: {
        ...s.hosts,
        [HOST_A]: {
          ...s.hosts[HOST_A],
          accounts: [
            { id: 'acc-1', provider: 'claude', label: 'Primary', detail: '', logged_in: true, is_default: true },
            { id: 'acc-2', provider: 'claude', label: 'Backup', detail: '', logged_in: true, is_default: false },
          ],
        },
      },
    }));
    const release = M.TimelineLib.useLogs.getState().retain(HOST_A, 'chat-pool');
    await M.TimelineLib.useLogs.getState().open(HOST_A, 'chat-pool');
    M.TimelineLib.useLogs.getState().feed(HOST_A, { chat_id: 'chat-pool', ts: 30, event: 'turn.started', data: {} });
    M.TimelineLib.useLogs.getState().feed(HOST_A, { chat_id: 'chat-pool', seq: 10, ts: 31, event: 'tool.use', data: { id: 'tu1', tool: 'Bash', input: { command: 'ls' } } });
    assert.equal(M.TimelineLib.useLogs.getState().logs[`${HOST_A}/chat-pool`].busy, true);

    M.TimelineLib.useLogs.getState().feed(HOST_A, {
      chat_id: 'chat-pool', seq: 11, ts: 32, event: 'account.switched',
      data: { from: 'acc-1', to: 'acc-2', provider: 'claude', reason: 'limit', window: '5h' },
    });
    M.TimelineLib.useLogs.getState().feed(HOST_A, {
      chat_id: 'chat-pool', seq: 12, ts: 33, event: 'hermes.review',
      data: { actions: [] },
    });
    M.TimelineLib.useLogs.getState().feed(HOST_A, {
      chat_id: 'chat-pool', seq: 13, ts: 34, event: 'hermes.review',
      data: { actions: ['Saved build rule'] },
    });
    M.TimelineLib.useLogs.getState().feed(HOST_A, {
      chat_id: 'chat-pool', seq: 14, ts: 35, event: 'pool.exhausted',
      data: { account_id: 'acc-2', window: null, until: null },
    });
    const log = M.TimelineLib.useLogs.getState().logs[`${HOST_A}/chat-pool`];
    assert.equal(log.busy, false, 'pool.exhausted clears log.busy');
    assert.equal(log.items.find((it) => it.kind === 'tool')?.running, false, 'pool.exhausted settles open tool calls');
    assert.equal(log.items.filter((it) => it.kind === 'learned').length, 1, 'empty hermes.review adds no item');

    await act(async () => root.render(h(M.Timeline, {
      items: log.items, hostKey: HOST_A, chatId: 'chat-pool', busy: log.busy, onRespond: () => {},
    })));
    assert.ok(document.querySelector('[data-pool-switch="moved"]')?.textContent?.includes('Claude · Backup'));
    assert.ok(document.querySelector('[data-pool-switch="exhausted"]')?.textContent?.includes('Every sign-in is out of plan.'));
    assert.ok(document.querySelector('[data-hermes-learned]')?.textContent?.includes('Hermes learned: Saved build rule'));
    assert.equal(document.querySelector('[data-waiting]'), null, 'chat is no longer drawn as working');
    release();

    // Buffered replay while chat.get is still in flight also clears busy on pool.exhausted.
    let resolveChatGet;
    client.call = (type) => {
      assert.equal(type, 'chat.get');
      return new Promise((res) => { resolveChatGet = res; });
    };
    const releaseBuf = M.TimelineLib.useLogs.getState().retain(HOST_A, 'chat-buffered');
    const opening = M.TimelineLib.useLogs.getState().open(HOST_A, 'chat-buffered');
    await Promise.resolve();
    M.TimelineLib.useLogs.getState().feed(HOST_A, { chat_id: 'chat-buffered', ts: 40, event: 'turn.started', data: {} });
    M.TimelineLib.useLogs.getState().feed(HOST_A, {
      chat_id: 'chat-buffered', seq: 21, ts: 41, event: 'pool.exhausted',
      data: { account_id: 'acc-2', window: null, until: null },
    });
    resolveChatGet({ events: [], busy: true, truncated: false, more: false });
    await opening;
    const bufLog = M.TimelineLib.useLogs.getState().logs[`${HOST_A}/chat-buffered`];
    assert.equal(bufLog.busy, false, 'buffered pool.exhausted clears busy when chat.get resolves');
    assert.ok(bufLog.items.some((it) => it.kind === 'switch' && !it.to), 'buffered pool.exhausted appends switch notice');
    releaseBuf();
    await act(async () => root.render(null));
  }
  console.log('ok - timeline streaming segments and pool exhaustion notice');

  // ── 11. Today: only lines finished today appear under Today
  {
    const now = new Date(2027, 0, 1, 14, 0, 0).getTime() / 1000;
    const since = M.TodayLib.midnight(now);
    const lastWeek = since - 5 * 86400;
    const chats = [
      {
        id: 'c-mixed', archived: 0, updated_at: now - 60, done_at: now - 60,
        done: 'Built old feature\nFixed old bug\nAdded today metric',
        done_times: [lastWeek, lastWeek, now - 60],
      },
      {
        id: 'c-renamed', archived: 0, updated_at: now - 30, done_at: lastWeek,
        done: 'Shipped last week on older daemon',
      },
    ];
    assert.deepEqual(M.TodayLib.today(chats, now, since).map((d) => d.text), ['Added today metric']);
  }
  console.log('ok - today section excludes work from earlier days');

  // ── 12. Waiting: Still open ownership uses the current person rather than a fixed name
  {
    const slot = { people: { names: [], me: null }, info: { owner_name: 'Sam' } };
    const names = M.WaitingLib.personNames(slot);
    assert.equal(M.WaitingLib.mine({ id: '1', project_id: 'p1', title: 'A', body: '', state: 'todo', owner: 'Sam', area: '', sort: 0, comments: [], created_at: 10, updated_at: 10, closed_at: null }, names), true);
    assert.equal(M.WaitingLib.mine({ id: '2', project_id: 'p1', title: 'B', body: '', state: 'todo', owner: 'Alex', area: '', sort: 0, comments: [], created_at: 10, updated_at: 10, closed_at: null }, names), false);
    assert.equal(M.WaitingLib.mine({ id: '3', project_id: 'p1', title: 'C', body: '', state: 'todo', owner: 'you', area: '', sort: 0, comments: [], created_at: 10, updated_at: 10, closed_at: null }, names), true);
  }
  console.log('ok - waiting page matches current person names');

  // ── 13. Widgets: remote pictures stay behind a host placeholder until requested
  {
    assert.equal(M.WidgetsLib.imageSource('https://pics.example.org/chart.png', () => '/f'), null);
    assert.equal(M.WidgetsLib.imageSource('https://pics.example.org/chart.png', () => '/f', true), 'https://pics.example.org/chart.png');
    assert.equal(M.WidgetsLib.imageSource('/Users/you/Pictures/local.png', (p) => `F:${p}`), 'F:/Users/you/Pictures/local.png');

    const card = (tool, input) => act(async () => root.render(h(M.Widget, {
      tool: `mcp__divan-widgets__${tool}`, input, shown: true, hostKey: HOST_A,
    })));
    const imgs = () => [...document.querySelectorAll('img')].map((i) => i.getAttribute('src'));

    await card('image_display_v0', {
      images: [
        { src: 'https://pics.example.org/chart.png', caption: 'Remote' },
        { src: '/Users/you/Pictures/local.png', caption: 'Local' },
      ],
    });
    assert.ok(!imgs().includes('https://pics.example.org/chart.png'), 'remote image is not requested on render');
    assert.ok(imgs().some((s) => s?.includes('/files?')), 'local file image loads immediately');
    assert.ok(document.querySelector('[data-picture-held="pics.example.org"]'));
    await act(async () => { document.querySelector('[data-show-pictures]').click(); });
    assert.ok(imgs().includes('https://pics.example.org/chart.png'), 'remote image loads after click');

    await card('image_display_v0', {
      images: [{ src: 'https://reader@www.media.example.org/harbour.jpg' }],
    });
    assert.deepEqual(imgs(), [], 'a different remote host waits for its own click');
    assert.ok(document.querySelector('[data-picture-held="www.media.example.org"]'));

    await card('link_preview_display_v0', {
      links: [{ url: 'https://docs.example.org/guide', title: 'Guide', image: 'https://cdn.example.org/preview.png' }],
    });
    assert.deepEqual(imgs(), [], 'link preview remote image waits for click');
    await act(async () => { document.querySelector('[data-show-pictures]').click(); });
    assert.ok(imgs().includes('https://cdn.example.org/preview.png'), 'link preview remote image loads after click');

    await card('recipe_display_v0', {
      title: 'Soup',
      images: ['https://chef.example.org/soup.jpg'],
      ingredients: [{ name: 'water' }],
      steps: [{ text: 'Boil.' }],
    });
    assert.deepEqual(imgs(), [], 'recipe remote image waits for click');
    assert.ok(document.querySelector('[data-picture-held="chef.example.org"]'));
    await act(async () => { document.querySelector('[data-show-pictures]').click(); });
    assert.ok(imgs().includes('https://chef.example.org/soup.jpg'), 'recipe remote image loads after click');
    await act(async () => root.render(null));
  }
  console.log('ok - widget remote images load only on click');

  // ── 14. Work: stale hold events, trimmed dependencies and closed_total reporting
  {
    const now = new Date(2027, 0, 1, 18, 0, 0).getTime() / 1000;
    const baseTicket = (id, over = {}) => ({
      id, title: `Ticket ${id}`, status: 'queued', stage: 'worker', round: 1,
      repo: '/workspace/quire', project: 'quire', branch: 'b', created_at: now - 3600, updated_at: now - 60,
      started_at: null, round_started_at: null, finished_at: null, goal: '', summary: '',
      done_criteria: [], verify_cmd: '', escalation: '', ask: '', notes: [], note_count: 0, steps: [],
      ...over,
    });
    const snap = {
      available: true,
      closed_total: 120,
      queue: { last_tick: now, paused_until: null, slots: 6 },
      tickets: [
        ...Array.from({ length: 30 }, (_, i) => baseTicket(500 + i, {
          status: 'done', finished_at: now - (i + 1) * 3600, updated_at: now - (i + 1) * 3600,
        })),
        baseTicket(1, { last_event: { ts: now - 120, kind: 'limit', msg: 'account main five-hour limit until 19:30; switching to backup' } }),
        baseTicket(2, { last_event: { ts: now - 7200, kind: 'limit', msg: 'account main five-hour limit until 17:05; waiting it out' } }),
        baseTicket(3, { last_event: { ts: now - 120, kind: 'limit', msg: 'account g1 limit until 19:30; worker runs on gemini-pro, so it waits for a Gemini account' } }),
        baseTicket(4, { depends_on: null, last_event: { ts: now - 120, kind: 'depends', msg: '#302 -> none' } }),
        baseTicket(5, { wake_at: now - 60, last_event: { ts: now - 1800, kind: 'waiting', msg: 'worker is waiting 30m (until 17:59): CI' } }),
        baseTicket(6, { depends_on: 302, depends_status: 'done' }),
        baseTicket(7, { depends_on: 302 }), // older daemon without depends_status, trimmed snapshot
        baseTicket(8, { depends_on: 303, depends_status: 'cancelled' }),
      ],
    };
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 1), snap, now), null, 'account switch limit event does not park');
    assert.equal(M.Work.startBlock(snap.tickets.find((t) => t.id === 1), snap, now), null);
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 2), snap, now), null, 'expired limit event does not park');
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 3), snap, now), 'usage limit', 'active own-model limit still parks');
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 4), snap, now), null, 'cleared depends_on ignores old depends event');
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 5), snap, now), null, 'past wake_at ignores waiting event');
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 6), snap, now), null, 'depends_status done releases ticket');
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 7), snap, now), null, 'trimmed missing dependency does not hold on older daemon');
    assert.equal(M.Work.parked(snap.tickets.find((t) => t.id === 8), snap, now), 'waits for #303', 'cancelled dependency keeps holding');

    assert.ok(M.Work.closedLimitFor('30d', false, now) >= 450);
    const span30 = M.Work.spanOf('30d', now);
    const omitted = M.Work.missingClosed([snap], span30, false);
    assert.equal(omitted, 90);
    assert.ok(M.Work.headLine([], '30d', omitted).includes('90 older finished not loaded'));
    assert.ok(M.Work.nothing('30d', omitted).includes('90 older finished not loaded'));
  }
  console.log('ok - work queue hold judgements and trimmed closed counts');

  // ── 15. Office steps bundle: self-contained ESM with no unresolved relative imports
  {
    const cfgOut = join(out, 'vite-config.mjs');
    const stampDir = join(out, 'webui-out');
    mkdirSync(stampDir, { recursive: true });
    await build({
      entryPoints: [join(web, 'vite.config.ts')],
      bundle: true,
      format: 'esm',
      platform: 'node',
      packages: 'external',
      outfile: cfgOut,
    });
    const viteCfg = (await import(pathToFileURL(cfgOut).href)).default;
    const stamp = viteCfg.plugins.flat().find((p) => p && p.name === 'stamp-build');
    assert.ok(stamp, 'stamp-build plugin is registered in vite.config.ts');
    stamp.configResolved({ root: web, build: { outDir: stampDir } });
    stamp.closeBundle();
    const officePath = join(stampDir, 'office-steps.js');
    const officeSrc = readFileSync(officePath, 'utf8');
    assert.ok(!/from\s+['"]\.\//.test(officeSrc), 'office-steps.js has no unbundled relative imports');
    const officeSteps = await import(pathToFileURL(officePath).href);
    assert.equal(typeof officeSteps.tell, 'function');
    assert.equal(typeof officeSteps.doingNow, 'function');
    assert.equal(typeof officeSteps.counted, 'function');
    assert.ok(officeSteps.doingNow([], 'en').length > 0);
  }
  console.log('ok - office-steps.js loads as a self-contained ES module');

  console.log('\nall good');
} finally {
  root.unmount();
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
process.exit(0);
