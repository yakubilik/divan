// Offline JSDOM checks for the Terminal chat wall, queue wall, Ticket page,
// Waiting open-item routing, Update screen, Work board and shared Table/Choice parts.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build/panel-walls');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/screens/Terminal.tsx', 'src/screens/Ticket.tsx', 'src/screens/Update.tsx',
  'src/screens/Ustabasi.tsx', 'src/screens/Waiting.tsx', 'src/screens/Work.tsx',
  'src/ui/divan.tsx', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });

for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const p = join(f.parentPath ?? f.path, f.name);
  writeFileSync(p, readFileSync(p, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}
mkdirSync(join(out, 'src/assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src/assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src/assets', `${f}.js`), 'export default "fixture.png";\n');
}

const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/work', pretendToBeVisual: true });
for (const name of Object.getOwnPropertyNames(dom.window)) {
  if (!(name in globalThis)) try { globalThis[name] = dom.window[name]; } catch { /* readonly */ }
}
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  localStorage: dom.window.localStorage,
  IS_REACT_ACT_ENVIRONMENT: true,
});
globalThis.fetch = async () => { throw new Error('Network forbidden in this test'); };
globalThis.WebSocket = class { constructor() { throw new Error('Sockets forbidden in this test'); } };
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.IntersectionObserver = class { observe() {} disconnect() {} };
dom.window.Element.prototype.scrollIntoView = function () {};
const { createRoot } = await import('react-dom/client');

const load = (p) => import(pathToFileURL(join(out, `src/${p}.js`)).href);
const { RacClient } = await load('lib/ws');
RacClient.prototype.connect = function () {};

const { useFleet, clientFor, hostKey } = await load('lib/fleet');
const { useLogs, logKey } = await load('lib/timeline');
const { answered, merge, useDivanStore } = await load('lib/divan');
const { Terminal } = await load('screens/Terminal');
const { Ticket } = await load('screens/Ticket');
const { Update } = await load('screens/Update');
const { Ustabasi } = await load('screens/Ustabasi');
const { Waiting } = await load('screens/Waiting');
const { Work } = await load('screens/Work');
const { Button, Choice, NameCell, SidePanel, Table } = await load('ui/divan');

const NOW = 1_790_600_000;
const DAY = 86_400;
const defer = () => {
  let resolveP, rejectP;
  const promise = new Promise((a, b) => { resolveP = a; rejectP = b; });
  return { promise, resolve: resolveP, reject: rejectP };
};
const flush = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};
const settle = async () => {
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); await flush(); });
};
const click = async (el) => {
  assert.ok(el, 'expected element to click');
  await act(async () => { el.click(); await flush(); });
  await settle();
};
const setInputValue = async (el, value) => {
  assert.ok(el, 'expected input element');
  const proto = el.tagName === 'TEXTAREA' ? dom.window.HTMLTextAreaElement.prototype : dom.window.HTMLInputElement.prototype;
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
    el.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
    await flush();
  });
  await settle();
};
const findBtn = (prefix, scope = document) =>
  [...scope.querySelectorAll('button')].find((b) => (b.textContent ?? '').trim().startsWith(prefix));
const exactBtn = (label, scope = document) =>
  [...scope.querySelectorAll('button')].find((b) => (b.textContent ?? '').trim() === label);

const cfgStudio = { host: 'studio.invalid', port: 9, token: 'tok-studio', name: 'studio' };
const cfgMini = { host: 'mini.invalid', port: 9, token: 'tok-mini', name: 'mini' };
useFleet.getState().addHost(cfgStudio);
useFleet.getState().addHost(cfgMini);
const studio = hostKey(cfgStudio);
const mini = hostKey(cfgMini);
const studioClient = clientFor(studio);
const miniClient = clientFor(mini);

const chatRow = (id, patch = {}) => ({
  id, group_id: null, title: `Chat ${id}`, provider: 'claude', model: 'claude-opus-5',
  effort: 'high', perm_mode: 'default', cwd: '/work/proj', provider_session_id: null,
  account_id: '', status: 'idle', last_preview: 'Last line', max_turns: null,
  max_budget_usd: null, total_cost_usd: 0.1, pinned: 0, archived: 0,
  created_at: NOW - 600, updated_at: NOW - 60, ...patch,
});
const ev = (chatId, seq, kind, data = {}) => ({ chat_id: chatId, seq, ts: NOW - 30 + seq, event: kind, data });

const root = createRoot(document.getElementById('root'));

try {
  // ── 1. Shared UI: Choice/SidePanel/Tap font ordering and Table inner buttons ──
  {
    let rowsOpened = 0;
    let stopsPressed = 0;
    let choicePicked = 'a';
    const tree = React.createElement('div', null,
      React.createElement(Choice, {
        label: 'Mode', value: choicePicked, onChange: (v) => { choicePicked = v; },
        options: [{ key: 'a', label: 'First' }, { key: 'b', label: 'Second' }],
      }),
      React.createElement(SidePanel, {
        title: 'Settings', value: 'general', onChange() {},
        items: [{ key: 'general', label: 'General' }],
      }),
      React.createElement(Table, {
        columns: [{ label: 'session', width: '1fr' }, { label: '', width: '80px' }],
        rows: [{
          key: 's1',
          onClick: () => { rowsOpened++; },
          cells: [
            React.createElement(NameCell, { title: 'Running build' }),
            React.createElement(Button, { small: true, face: 'outline', label: 'Stop', onClick: () => { stopsPressed++; } }),
          ],
        }],
      }),
    );
    const ssr = renderToStaticMarkup(tree);
    await act(async () => { root.render(tree); });
    const radio = document.querySelector('[role="radio"]');
    assert.equal(radio.style.fontSize, '13px');
    assert.equal(radio.style.fontWeight, '500');
    assert.match(ssr, /role="radio"[^>]*style="[^"]*font:inherit;font-size:13px;font-weight:500/);

    const navBtn = document.querySelector('nav button');
    assert.equal(navBtn.style.fontSize, '14px');
    assert.equal(navBtn.style.fontWeight, '500');
    assert.match(ssr, /aria-current="page"[^>]*style="[^"]*font:inherit;font-size:14px;font-weight:500/);

    const stopBtn = exactBtn('Stop');
    assert.equal(stopBtn.style.fontSize, '13px');
    assert.equal(stopBtn.style.fontWeight, '500');
    assert.equal(document.querySelectorAll('button button').length, 0, 'table row must not nest buttons');

    await click(stopBtn);
    assert.equal(stopsPressed, 1);
    assert.equal(rowsOpened, 0, 'pressing Stop inside a table row must not trigger row navigation');

    const rowBox = document.querySelector('[role="button"]');
    await click(rowBox.querySelector('span'));
    assert.equal(rowsOpened, 1, 'pressing the row itself opens it');
    await act(async () => {
      rowBox.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });
    assert.equal(rowsOpened, 2, 'Enter on the focused row opens it');
    console.log('ok - divan.tsx: font shorthand order and non-nested Table action buttons');
  }

  // ── 2. Terminal chat wall: phase retention > 8 chats, Add while filtered, safe approval actions ──
  {
    const initialIds = [
      'd1', 'd2', 'd3', 'd4',
      'e1', 'e2', 'e3',
      's1', 's2', 's3',
    ];
    const extraIds = ['add-err', 'add-done', 'ask-1'];
    const allIds = [...initialIds, ...extraIds];
    const historyByChat = new Map([
      ...['d1', 'd2', 'd3', 'd4', 'add-done'].map((id) => [id, [
        ev(id, 1, 'message.user', { text: `Run ${id}` }),
        ev(id, 2, 'turn.done', { cost_usd: 0.02, duration_ms: 1200 }),
      ]]),
      ...['e1', 'e2', 'e3', 'add-err'].map((id) => [id, [
        ev(id, 1, 'message.user', { text: `Run ${id}` }),
        ev(id, 2, 'turn.error', { message: `Failure on ${id}` }),
      ]]),
      ...['s1', 's2', 's3'].map((id) => [id, [
        ev(id, 1, 'message.user', { text: `Run ${id}` }),
        ev(id, 2, 'turn.done', { stop_reason: 'interrupted' }),
      ]]),
      ['ask-1', [
        ev('ask-1', 1, 'message.user', { text: 'Clean build' }),
        ev('ask-1', 2, 'approval.request', {
          request_id: 'req-1', tool: 'Bash', input: { command: 'npm run clean\nnpm run build' },
          preview: 'npm run clean\nnpm run build', danger: true, reason: 'rebuilds output folder',
        }),
      ]],
    ]);

    const denyCalls = [];
    let denyError = new Error('Connection dropped before reply');
    studioClient.call = async (type, data) => {
      if (type === 'chat.get') {
        const list = historyByChat.get(data.chat_id) ?? [];
        return { events: list.filter((x) => x.seq > (data.since_seq ?? 0)) };
      }
      if (type === 'approval.respond') {
        denyCalls.push(data);
        if (denyError) throw denyError;
        return { ok: true };
      }
      return {};
    };
    useFleet.setState((s) => ({
      focus: studio,
      order: [studio],
      hosts: {
        ...s.hosts,
        [studio]: {
          ...s.hosts[studio],
          status: 'online',
          chats: allIds.map((id) => chatRow(id, id === 'ask-1' ? { status: 'awaiting_approval' } : {})),
        },
      },
    }));
    localStorage.setItem('rac.terminal.wall', JSON.stringify(initialIds.map((id) => logKey(studio, id))));

    const peeked = [];
    await act(async () => {
      root.render(React.createElement(Terminal, {
        source: 'chats', onSource() {}, onNewChat() {},
        onPeek: (h, c) => peeked.push(`${h}/${c}`),
      }));
    });
    await settle();

    assert.match(findBtn('Done').textContent, /Done\s*4/);
    assert.match(findBtn('Error').textContent, /Error\s*3/);
    assert.match(findBtn('Stopped').textContent, /Stopped\s*3/);

    await click(findBtn('Working'));
    assert.ok(Object.keys(useLogs.getState().logs).length <= 8, 'unmounted idle logs are trimmed to 8');
    assert.match(findBtn('Done').textContent, /Done\s*4/, 'Done count survives cache eviction');
    assert.match(findBtn('Error').textContent, /Error\s*3/, 'Error count survives cache eviction');
    assert.match(findBtn('Stopped').textContent, /Stopped\s*3/, 'Stopped count survives cache eviction');

    await click(findBtn('Done'));
    for (const id of ['d1', 'd2', 'd3', 'd4']) {
      assert.ok(document.body.textContent.includes(`Chat ${id}`), `expected ${id} mounted under Done`);
    }

    await click(findBtn('Error'));
    await click(findBtn('Add 3'));
    await settle();
    assert.match(findBtn('Error').textContent, /Error\s*4/, 'newly added error chat loads while filtered');
    assert.match(findBtn('Done').textContent, /Done\s*5/, 'newly added done chat counts while filtered');
    assert.ok(document.body.textContent.includes('Chat add-err'));

    await click(findBtn('Needs approval'));
    assert.ok(document.body.textContent.includes('rebuilds output folder'), 'tile renders approval reason');
    assert.equal(exactBtn('Allow'), undefined, 'tile opens the chat to answer approvals rather than allowing directly');
    assert.ok(exactBtn('Answer request'), 'tile offers opening the chat to inspect and answer');

    await click(exactBtn('Deny'));
    assert.equal(denyCalls.length, 1);
    assert.equal(denyCalls[0].decision, 'deny');
    assert.equal(peeked.length, 0, 'pressing Deny on a tile does not open peek');
    assert.ok(document.body.textContent.includes('Connection dropped before reply'), 'failed Deny flashes error toast');

    await click(exactBtn('Answer request'));
    assert.deepEqual(peeked, [`${studio}/ask-1`]);
    localStorage.removeItem('rac.terminal.wall');
    console.log('ok - Terminal.tsx: wall filter cache retention, Add while filtered, and tile approval actions');
  }

  // ── 3. Queue wall (Ustabasi.tsx): host switch drops stale state & in-flight poll ──
  {
    const ticketItem = (id, title) => ({
      id, title, status: 'blocked', stage: 'worker', round: 1, repo: '/work/proj',
      project: 'quire', branch: 'b', created_at: NOW - 300, updated_at: NOW - 30,
      started_at: NOW - 200, round_started_at: NOW - 200, finished_at: null, git: null,
      goal: 'g', done_criteria: ['c1'], escalation: 'Which key?', ask: 'Which key?',
      verdict: null, notes: [], note_count: 0, last_event: null,
    });
    let holdStudio = null;
    const notesSent = [];
    useFleet.setState((s) => ({
      focus: studio,
      order: [studio, mini],
      hosts: {
        ...s.hosts,
        [studio]: { ...s.hosts[studio], status: 'online' },
        [mini]: { ...s.hosts[mini], status: 'online' },
      },
      call: async (key, type, data = {}) => {
        if (type === 'ustabasi.list') {
          if (key === studio) {
            if (holdStudio) return holdStudio.promise;
            return { available: true, tickets: [ticketItem(12, 'Studio ticket twelve')], queue: { last_tick: NOW - 10 } };
          }
          return { available: true, tickets: [ticketItem(12, 'Mini ticket twelve')], queue: { last_tick: NOW - 10 } };
        }
        if (type === 'ustabasi.run') return { available: false, reason: 'no_run', events: [], cursor: null, caught_up: true };
        if (type === 'ustabasi.note') { notesSent.push(`${key}:${data.id}:${data.text}`); return { ok: true }; }
        return {};
      },
    }));

    function ControlledWall() {
      const [openId, setOpenId] = React.useState(12);
      return React.createElement(Ustabasi, { open: openId, onOpen: setOpenId });
    }
    await act(async () => { root.render(React.createElement(ControlledWall)); });
    await settle();
    assert.ok(document.body.textContent.includes('Studio ticket twelve'));
    assert.ok(document.querySelector('[aria-label="Back to the wall"]'), 'ticket 12 window is open on studio');

    holdStudio = defer();
    // Trigger an in-flight studio reload from TicketChat / reconnect, then switch focused computer while in flight.
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'offline' } } }));
    });
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'online' } } }));
      await flush();
    });
    await act(async () => { useFleet.getState().setFocus(mini); await flush(); });
    await settle();
    assert.ok(!document.body.textContent.includes('Studio ticket twelve'), 'old computer tiles cleared on switch');
    assert.ok(document.body.textContent.includes('Mini ticket twelve'), 'new computer loaded immediately');
    assert.equal(document.querySelector('[aria-label="Back to the wall"]'), null, 'open ticket from previous computer closed on switch');

    await act(async () => {
      holdStudio.resolve({ available: true, tickets: [ticketItem(12, 'Stale studio reply')], queue: { last_tick: NOW } });
      await flush();
    });
    await settle();
    assert.ok(!document.body.textContent.includes('Stale studio reply'));
    assert.ok(document.body.textContent.includes('Mini ticket twelve'));
    console.log('ok - Ustabasi.tsx: switching computer isolates queue snapshot, open ticket and in-flight loads');
  }

  // ── 4. Ticket screen (Ticket.tsx): card-to-card isolation, remote updates, and refresh resilience ──
  {
    const savedCards = [];
    const savedQueueEdits = [];
    let cardBShouldFail = false;
    let cardBRequests = 0;

    const makeMergedCard = (id, title, ustabasiId, updatedAt) => ({
      host: studio, machine: 'studio', projectKey: 'quire', id, project_id: 'p-quire',
      branch_id: 'b-eng', branch: 'Engineering', column: 'in_progress', position: 0,
      title, summary: `Summary for ${id}`, executor: 'coding_agent', repo: '/work/quire',
      ustabasi_id: ustabasiId, agent_status: 'blocked', agent_status_at: NOW - 120,
      agent_detail: 'Need input', created_at: NOW - 900, updated_at: updatedAt, moved_at: NOW - 300,
    });
    const makeQueueTicket = (id, title, goal) => ({
      id, title, status: 'blocked', stage: 'worker', round: 1, repo: '/work/quire',
      project: 'Quire', branch: 'Engineering', created_at: NOW - 900, updated_at: NOW - 60,
      started_at: NOW - 600, round_started_at: NOW - 600, finished_at: null, git: null,
      goal, done_criteria: [`Criterion for ${id}`], verify_cmd: 'npm test',
      escalation: 'Need input', ask: 'Need input', verdict: null, notes: [], note_count: 0, last_event: null,
    });

    useDivanStore.setState({ load: async () => {} });
    useFleet.setState((s) => ({
      focus: studio,
      hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'online' } },
      call: async (key, type, data = {}) => {
        if (type === 'divan.card.get') {
          if (data.card_id === 'card-a') {
            return {
              card: { id: 'card-a', title: 'Card A', summary: 'Summary for card-a',
                      agent: { goal: 'Goal A', done_criteria: ['Crit A'], verify_cmd: 'npm test', constraints: [], paths: [], notes: '' } },
              ticket: makeQueueTicket(10, 'Queue title A', 'Goal A'),
              usage: { runs: [{ run: 'r1', stage: 'worker', round: 1, started_at: NOW - 300, ended_at: NOW - 100, live: false, model: 'claude', tokens: { input: 100, output: 50, cache_read: 0, cache_write: 0 }, cost_usd: 0.05 }], active_seconds: 200, tokens: { input: 100, output: 50, cache_read: 0, cache_write: 0 }, cost_usd: 0.05, cost_basis: 'estimate', unreported: 0 },
            };
          }
          cardBRequests++;
          if (cardBShouldFail) throw new Error('Temporary timeout');
          return {
            card: { id: 'card-b', title: 'Card B', summary: 'Summary for card-b',
                    agent: { goal: 'Goal B', done_criteria: ['Crit B'], verify_cmd: 'npm test', constraints: [], paths: [], notes: '' } },
            ticket: makeQueueTicket(20, 'Queue title B', 'Goal B'),
            usage: { runs: [{ run: 'r2', stage: 'worker', round: 1, started_at: NOW - 250, ended_at: NOW - 50, live: false, model: 'claude', tokens: { input: 200, output: 80, cache_read: 0, cache_write: 0 }, cost_usd: 0.09 }], active_seconds: 200, tokens: { input: 200, output: 80, cache_read: 0, cache_write: 0 }, cost_usd: 0.09, cost_basis: 'estimate', unreported: 0 },
          };
        }
        if (type === 'divan.card.update') {
          savedCards.push({ host: key, id: data.card_id, title: data.title, summary: data.summary });
          return { card: {} };
        }
        if (type === 'ustabasi.edit') {
          savedQueueEdits.push({ host: key, id: data.id, title: data.title, goal: data.goal });
          return { ok: true, message: 'Updated' };
        }
        if (type === 'ustabasi.note') return { ok: true, message: 'Noted' };
        if (type === 'ustabasi.run') return { available: false, reason: 'no_run', events: [], cursor: null, caught_up: true };
        if (type === 'ustabasi.report') return { id: data.id, title: '', status: '', summary: '', verdict: '', verdict_summary: '', files: [] };
        return {};
      },
    }));

    const cardA0 = makeMergedCard('card-a', 'Card A', 10, 100);
    await act(async () => {
      root.render(React.createElement(Ticket, { card: cardA0, project: null, index: 0, now: NOW, onProject() {} }));
    });
    await settle();

    // Rename Card A locally, then verify later server updates on Card A are not shadowed.
    await click(document.querySelector('.dv-ticket-title .dv-writable'));
    const titleInputA = document.querySelector('.dv-ticket-title input');
    await setInputValue(titleInputA, 'Card A locally edited');
    await act(async () => {
      titleInputA.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });
    await settle();
    assert.equal(savedCards.length, 1);
    assert.equal(savedCards[0].id, 'card-a');
    assert.equal(document.querySelector('.dv-ticket-title').textContent, 'Card A locally edited');

    // Board catches up and then another client renames Card A on the server.
    await act(async () => {
      root.render(React.createElement(Ticket, {
        card: makeMergedCard('card-a', 'Card A locally edited', 10, 101),
        project: null, index: 0, now: NOW, onProject() {},
      }));
    });
    await settle();
    await act(async () => {
      root.render(React.createElement(Ticket, {
        card: makeMergedCard('card-a', 'Card A from colleague', 10, 102),
        project: null, index: 0, now: NOW, onProject() {},
      }));
    });
    await settle();
    assert.equal(document.querySelector('.dv-ticket-title').textContent, 'Card A from colleague');

    // Open Queue Editor on Card A and type Card A's new title, plus type in SayBox.
    await click(exactBtn('Edit', document.querySelector('[data-queue]')));
    await setInputValue(document.querySelector('#q-title'), 'Card A brief title');
    await setInputValue(document.querySelector('#t-say'), 'Draft note for A');

    // Navigate directly from Card A to Card B without unmounting <Ticket>.
    const cardB0 = makeMergedCard('card-b', 'Card B', 20, 200);
    await act(async () => {
      root.render(React.createElement(Ticket, { card: cardB0, project: null, index: 0, now: NOW, onProject() {} }));
    });
    await settle();

    assert.equal(document.querySelector('.dv-ticket-title').textContent, 'Card B');
    assert.equal(document.querySelector('#t-say').value, '', 'SayBox draft from Card A does not leak to Card B');
    assert.equal(document.querySelector('#q-title'), null, 'open Queue Editor from Card A does not stay open on Card B');

    // Opening Edit on Card B starts with Card B's own title (an unchanged save sends nothing),
    // and editing Card B's goal sends only that changed field on Card B, never Card A's title.
    await click(exactBtn('Edit', document.querySelector('[data-queue]')));
    assert.equal(document.querySelector('#q-title').value, 'Queue title B');
    await act(async () => {
      document.querySelector('form.dv-editor').dispatchEvent(new dom.window.Event('submit', { bubbles: true, cancelable: true }));
    });
    await settle();
    assert.deepEqual(savedQueueEdits, []);
    await click(exactBtn('Edit', document.querySelector('[data-queue]')));
    await setInputValue(document.querySelector('#q-goal'), 'Goal B refined');
    await act(async () => {
      document.querySelector('form.dv-editor').dispatchEvent(new dom.window.Event('submit', { bubbles: true, cancelable: true }));
    });
    await settle();
    assert.deepEqual(savedQueueEdits, [{ host: studio, id: 20, title: undefined, goal: 'Goal B refined' }]);
    assert.equal(savedCards.filter((c) => c.id === 'card-b').length, 0, 'Card A title was never saved onto Card B');

    // Open Editor on Card B with half-written text, then fail a background refresh.
    await click(exactBtn('Edit', document.querySelector('[data-queue]')));
    await setInputValue(document.querySelector('#q-title'), 'Half-written B edit');
    cardBShouldFail = true;
    await act(async () => {
      root.render(React.createElement(Ticket, {
        card: makeMergedCard('card-b', 'Card B', 20, 201),
        project: null, index: 0, now: NOW, onProject() {},
      }));
    });
    await settle();
    assert.equal(document.querySelector('#q-title')?.value, 'Half-written B edit', 'failed refresh keeps open editor text');
    assert.ok(document.querySelector('[data-agent-face]').textContent.includes('Goal B'), 'failed refresh keeps last brief');
    assert.ok(document.querySelector('[data-usage]'), 'failed refresh keeps usage figures');
    assert.ok(document.querySelector('[data-refresh-error]')?.textContent.includes('Temporary timeout'));

    // Reconnecting the host triggers a fresh cardGet and clears the error.
    const beforeReconnect = cardBRequests;
    cardBShouldFail = false;
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'offline' } } }));
    });
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'online' } } }));
    });
    await settle();
    assert.ok(cardBRequests > beforeReconnect, 'host coming back online re-fetches the ticket');
    assert.equal(document.querySelector('[data-refresh-error]'), null);
    console.log('ok - Ticket.tsx: direct card switch isolation, server updates, and failed refresh preservation');
  }

  // ── 5. Waiting screen (Waiting.tsx): multi-computer Still open items route to the holding host ──
  {
    const openWrites = [];
    useFleet.setState((s) => ({
      call: async (key, type, data = {}) => {
        if (type === 'divan.project.open') {
          openWrites.push({ host: key, type, ...data });
          return { project_id: data.project_id, open_items: [] };
        }
        return {};
      },
    }));
    useDivanStore.setState({ load: async () => {} });

    const snapStudio = {
      machine: 'studio', os: 'Darwin', daemon_version: '0.9.0', at: NOW,
      projects: [{
        id: 'proj-on-studio', name: 'Quire', slug: 'quire', summary: '', kind: 'web',
        started_at: null, stage: 'live', milestones: [], open_items: [],
        repos: ['/work/quire'], sort: 1, archived: false, created_at: NOW - 1000, updated_at: NOW - 500,
        branches: [], counts: {}, running: 0, waiting: 0, summary_line: '',
      }],
      cards: [], agents: [], quota: null, activity: {}, queue: { available: false },
    };
    const snapMini = {
      machine: 'mini', os: 'Darwin', daemon_version: '0.9.0', at: NOW,
      projects: [{
        id: 'proj-on-mini', name: 'Quire', slug: 'quire', summary: '', kind: 'web',
        started_at: null, stage: 'live', milestones: [],
        open_items: [{
          id: 'item-mini-1', project_id: 'proj-on-mini', title: 'Registrar DNS record',
          body: 'Point apex to load balancer', state: 'todo', owner: '', area: 'infra',
          sort: 1, comments: [], created_at: NOW - 400, updated_at: NOW - 100, closed_at: null,
        }],
        repos: ['/work/quire'], sort: 1, archived: false, created_at: NOW - 1000, updated_at: NOW - 50,
        branches: [], counts: {}, running: 0, waiting: 0, summary_line: '',
      }],
      cards: [], agents: [], quota: null, activity: {}, queue: { available: false },
    };
    const merged = merge([
      { key: studio, name: 'studio', state: answered(snapStudio, NOW) },
      { key: mini, name: 'mini', state: answered(snapMini, NOW) },
    ], NOW);
    assert.equal(merged.projects[0].hosts[0], studio, 'studio is hosts[0] while mini holds the open item');

    await act(async () => {
      root.render(React.createElement(Waiting, { view: merged, onCard() {} }));
    });
    await settle();
    assert.ok(document.body.textContent.includes('Registrar DNS record'));

    await click(exactBtn('Comment'));
    const commentInput = document.querySelector('form.dv-say input');
    await setInputValue(commentInput, 'DNS updated now');
    await act(async () => {
      document.querySelector('form.dv-say').dispatchEvent(new dom.window.Event('submit', { bubbles: true, cancelable: true }));
    });
    await settle();

    await click(exactBtn('Mark done'));
    assert.deepEqual(openWrites, [
      { host: mini, type: 'divan.project.open', project_id: 'proj-on-mini', item_id: 'item-mini-1', comment: 'DNS updated now', who: 'you' },
      { host: mini, type: 'divan.project.open', project_id: 'proj-on-mini', item_id: 'item-mini-1', set: { state: 'done' } },
    ]);
    console.log('ok - Waiting.tsx: finishing and commenting on a two-computer product go to the holding computer');
  }

  // ── 6. Update screen (Update.tsx): draining across reconnect, long apply timeout, retryable failed commit ──
  {
    let drainingNow = { reason: 'asked for', force: false, deadline: NOW + 120 };
    let pendingNow = [{ chat_id: 'c1', busy: true, queued: 0 }];
    let updateBusy = false;
    let applyTimeouts = [];
    let applyMode = 'timeout-while-busy';
    let cancelCalls = 0;

    useFleet.setState((s) => ({
      order: [studio],
      focus: studio,
      hosts: {
        ...s.hosts,
        [studio]: {
          ...s.hosts[studio],
          status: 'online',
          info: { name: 'studio', daemon_version: '0.9.0', uptime_s: 3600, started_at: NOW - 3600, restarts: 1 },
        },
      },
      call: async (_key, type, _data = {}, timeoutMs) => {
        if (type === 'daemon.status') {
          return {
            started_at: NOW - 3600, uptime_s: 3600, restarts: 1,
            pending: pendingNow, draining: drainingNow,
            supervisor: { supervised: true, how: 'launchd', detail: null },
          };
        }
        if (type === 'daemon.restart.cancel') { cancelCalls++; return { ok: true }; }
        if (type === 'daemon.restart') {
          return { ok: true, already: true, force: false, pending: pendingNow, deadline: NOW + 120, reason: 'asked for' };
        }
        if (type === 'update.status') {
          return {
            repo: true, auto: true, behind: 2, ahead: 0, busy: updateBusy,
            error: 'held on abc1234: npm ci failed — not retried until origin/main moves or someone asks for the update',
            checked_at: NOW - 10,
            local: { commit: '1111111', branch: 'main', dirty: false },
            remote: { commit: 'abc1234', subject: 'New release' },
            web: { built: true, npm: true, stale: false, sha: '1111111' },
            blockers: ['the update to abc1234 failed; waiting for a newer commit'],
          };
        }
        if (type === 'update.apply') {
          applyTimeouts.push(timeoutMs);
          if (applyMode === 'timeout-while-busy') {
            updateBusy = true;
            throw new Error('request timed out');
          }
          updateBusy = false;
          return { ok: true, pulled: false, web: { rebuilt: true, commit: 'abc1234' }, restarting: false };
        }
        return {};
      },
    }));

    await act(async () => { root.render(React.createElement(Update, {})); });
    await settle();

    // Fresh page shows draining note and Cancel button from daemon.status.
    assert.ok(document.body.textContent.includes('Waiting for work to finish'));
    assert.ok(exactBtn('Cancel'), 'Cancel button shown on fresh mount while draining');

    // Reconnect while still draining keeps the waiting note and Cancel button.
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'offline' } } }));
    });
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'online' } } }));
    });
    await settle();
    assert.ok(document.body.textContent.includes('Waiting for work to finish'));
    await click(exactBtn('Cancel'));
    assert.equal(cancelCalls, 1);

    // Once draining ends and reconnects, Restart returns; pressing Restart when already draining shows Cancel, not Stopping.
    drainingNow = null;
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'offline' } } }));
    });
    await act(async () => {
      useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'online' } } }));
    });
    await settle();
    await click(exactBtn('Restart'));
    assert.ok(exactBtn('Cancel'), 'already: true from daemon.restart restores draining Cancel state');

    // Failed-commit blocker shows Held note but leaves Update button enabled for manual retry.
    assert.ok(document.body.textContent.includes('Held'));
    const updateBtn = exactBtn('Update');
    assert.ok(updateBtn, 'Update button is rendered');
    assert.equal(updateBtn.getAttribute('disabled'), null, 'Update button stays enabled on retryable failed commit');

    // Pressing Update passes a long timeout and stays Updating (no red timeout note) while daemon reports busy.
    await click(updateBtn);
    assert.equal(applyTimeouts.length, 1);
    assert.ok(applyTimeouts[0] >= 30 * 60 * 1000, `expected long timeout, got ${applyTimeouts[0]}`);
    assert.ok(document.body.textContent.includes('Updating…'), 'card keeps showing Updating while daemon update.status is busy');
    assert.ok(!document.body.textContent.includes('That did not work'), 'client timeout while daemon is busy shows no false failure');
    console.log('ok - Update.tsx: draining reconnect state, retryable failed commit, and long update timeout');
  }

  // ── 7. Work board (Work.tsx): started->done message, closed_limit, >7d open tickets, date typing, filtered queue top, column stretch, cancel confirm ──
  {
    const nowWork = Math.floor(Date.now() / 1000);
    const mkTicket = (id, project, status, patch = {}) => ({
      id, title: `Ticket ${id}`, status, stage: 'worker', round: 1, repo: `/work/${project}`,
      project, branch: `b-${id}`, priority: 5, created_at: nowWork - 3 * DAY, updated_at: nowWork - 60,
      started_at: status === 'running' ? nowWork - 300 : null, round_started_at: status === 'running' ? nowWork - 300 : null,
      finished_at: status === 'done' || status === 'cancelled' || status === 'failed' ? nowWork - 120 : null,
      git: null, goal: 'g', done_criteria: ['c'], escalation: status === 'blocked' ? 'Which region?' : '',
      ask: status === 'blocked' ? 'Which region?' : '', verdict: null, notes: [], note_count: 0,
      last_event: { ts: nowWork - 60, kind: 'start', msg: 'working' }, ...patch,
    });

    const manyDone = Array.from({ length: 65 }, (_, i) => mkTicket(1000 + i, 'alpha', 'done', {
      updated_at: nowWork - (i % 20) * DAY - 300,
      finished_at: nowWork - (i % 20) * DAY - 300,
      merged: 'merged into main',
    }));
    let workTickets = [
      mkTicket(1, 'alpha', 'queued', { priority: 1 }),
      mkTicket(2, 'beta', 'queued', { priority: 5 }),
      mkTicket(3, 'beta', 'queued', { priority: 5 }),
      mkTicket(50, 'beta', 'queued', { priority: 6, depends_on: 1064 }),
      mkTicket(77, 'beta', 'blocked', {
        updated_at: nowWork - 14 * DAY,
        last_event: { ts: nowWork - 14 * DAY, kind: 'blocked', msg: 'Old unanswered question' },
      }),
      mkTicket(88, 'beta', 'running'),
      ...manyDone,
    ];
    const workCalls = [];
    const listLimits = [];

    useFleet.setState((s) => ({
      order: [studio],
      focus: studio,
      hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'online' } },
      call: async (_key, type, data = {}) => {
        if (type === 'ustabasi.list') {
          const lim = data.closed_limit ?? 30;
          listLimits.push(lim);
          const closed = workTickets.filter((t) => t.status === 'done' || t.status === 'cancelled');
          const kept = new Set(
            [...closed].sort((a, b) => (b.finished_at || 0) - (a.finished_at || 0)).slice(0, lim).map((t) => t.id),
          );
          return {
            available: true,
            tickets: workTickets.filter((t) => (t.status !== 'done' && t.status !== 'cancelled') || kept.has(t.id)),
            closed_total: closed.length,
            queue: { last_tick: nowWork - 10 },
          };
        }
        if (type === 'ustabasi.priority' || type === 'ustabasi.cancel' || type === 'ustabasi.restart') {
          workCalls.push({ type, ...data });
          if (type === 'ustabasi.priority') {
            workTickets = workTickets.map((t) => (t.id === data.id ? { ...t, priority: data.priority } : t));
          }
          if (type === 'ustabasi.cancel') {
            workTickets = workTickets.map((t) => (t.id === data.id ? { ...t, status: 'cancelled', finished_at: nowWork } : t));
          }
          return { ok: true, message: '' };
        }
        return {};
      },
    }));

    const layouts = [];
    function ControlledWork() {
      const [layout, setLayout] = React.useState({ range: null, search: '', project: null });
      return React.createElement(Work, {
        layout,
        onLayout: (next) => { layouts.push(next); setLayout(next); },
      });
    }
    await act(async () => { root.render(React.createElement(ControlledWork)); });
    await settle();

    // Column stretch for pointer hit-testing across tall and empty columns.
    assert.equal(document.querySelector('.dv-board-cols').style.alignItems, 'stretch');

    // closed_limit exceeded 30: all 65 finished tickets arrived, so #50's old done dependency #1064 is known done (Queued, not Waiting).
    assert.ok(listLimits[0] >= 65);
    assert.ok(document.querySelector('[data-work-column="queued"] [data-work-row$=":50"]'),
      'ticket depending on older done ticket #1064 is placed in Queued, not Waiting');

    // Blocked ticket #77 with no movement for 14 days remains visible on the default board.
    assert.ok(document.querySelector('[data-work-column="blocked"] [data-work-row$=":77"]'),
      '14-day-old blocked ticket stays visible on the default board');

    // Date typing: mid-typing inverted day or <1970 year does not swap or push intermediate layouts.
    await click(document.querySelector('[data-work-preset="30d"]'));
    const fromInput = document.querySelector('[data-work-from]');
    const toInput = document.querySelector('[data-work-to]');
    await setInputValue(fromInput, '2026-12-25');
    await setInputValue(toInput, '2026-12-31');
    const beforeTyping = layouts.length;

    toInput.focus();
    await setInputValue(toInput, '2026-12-02');
    assert.equal(layouts.length, beforeTyping, 'typing first digit 2 of 28 does not swap From and To');
    assert.equal(fromInput.value, '2026-12-25');
    assert.equal(toInput.value, '2026-12-02');
    await setInputValue(toInput, '2026-12-28');
    assert.equal(layouts.length, beforeTyping + 1);
    assert.equal(layouts.at(-1).range, '2026-12-25..2026-12-28');

    fromInput.focus();
    await setInputValue(fromInput, '0002-12-20');
    assert.equal(layouts.length, beforeTyping + 1, 'year < 1970 is held in draft without committing 1902');
    await setInputValue(fromInput, '2026-12-20');
    assert.equal(layouts.length, beforeTyping + 2);
    assert.equal(layouts.at(-1).range, '2026-12-20..2026-12-28');

    // Return to default 7d and filter to project 'beta'; Top of Queued on beta's first card #2 must still beat alpha's hidden #1 (priority 1).
    await click(document.querySelector('[data-work-preset="7d"]'));
    await click(document.querySelector('[data-work-project-picker]'));
    await click(document.querySelector('[data-work-project-option="beta"]'));
    const card2 = document.querySelector('[data-work-row$=":2"]');
    await click(card2.querySelector('[data-work-move]'));
    const topItem = exactBtn('Top of Queued', document.querySelector('[data-work-menu]'));
    assert.ok(topItem, 'Top of Queued is offered on first visible card when a hidden higher-priority card exists');
    await click(topItem);
    assert.deepEqual(workCalls.at(-1), { type: 'ustabasi.priority', id: 2, priority: 0 });

    // Start ticket #3 from the board -> runs -> finishes done: must not say 'before it started'.
    const card3 = () => document.querySelector('[data-work-row$=":3"]');
    await click(card3().querySelector('[data-work-move]'));
    await click(findBtn('In progress', document.querySelector('[data-work-menu]')));
    assert.equal(card3().querySelector('[data-work-said]')?.textContent, 'Starting…');

    // Also open 'Cancel it' confirmation on running #88, then finish both #3 and #88 as done on the next poll.
    const card88 = () => document.querySelector('[data-work-row$=":88"]');
    await click(card88().querySelector('[data-work-move]'));
    await click(findBtn('Cancelled', document.querySelector('[data-work-menu]')));
    assert.ok(card88().querySelector('[data-work-confirm]'), 'Cancel confirmation shown while #88 is running');

    workTickets = workTickets.map((t) => (t.id === 3
      ? { ...t, status: 'running', started_at: Date.now() / 1000, round_started_at: Date.now() / 1000 }
      : t));
    // Trigger a fresh poll via another card's quick read or preset toggle.
    await click(document.querySelector('[data-work-preset="30d"]'));
    await click(document.querySelector('[data-work-preset="7d"]'));
    // Force a re-read by toggling online status briefly? Better: trigger WorkChat's or wait? No, toggling host online->offline->online triggers `load()` cleanly!
    const refreshWork = async () => {
      await act(async () => {
        useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'offline' } } }));
      });
      await act(async () => {
        useFleet.setState((s) => ({ hosts: { ...s.hosts, [studio]: { ...s.hosts[studio], status: 'online' } } }));
      });
      await settle();
    };
    await refreshWork();
    assert.equal(card3().querySelector('[data-work-said]')?.textContent, 'Started.');

    workTickets = workTickets.map((t) => (t.id === 3 || t.id === 88
      ? { ...t, status: 'done', finished_at: nowWork, updated_at: nowWork }
      : t));
    await refreshWork();
    assert.equal(card3().querySelector('[data-work-said]'), null,
      'a started ticket that ran and finished clears Started. instead of saying before it started');
    assert.equal(card88().querySelector('[data-work-confirm]'), null,
      'Cancel confirmation disappears once #88 finishes');
    assert.equal(workCalls.filter((c) => c.type === 'ustabasi.cancel').length, 0);
    console.log('ok - Work.tsx: start->done lifecycle, closed_limit, >7d open tickets, date typing, filtered queue top, column stretch, and cancel guard');
  }
} finally {
  await act(async () => { root.unmount(); });
  studioClient.disconnect();
  miniClient.disconnect();
  dom.window.close();
}
