#!/usr/bin/env node
/** Screen-level behaviours across Admin, Board, Fleet, Machine, Onboarding,
 *  Overview, Preferences, Projects, and Screen.
 *
 *     cd web && node scripts/test-panel-screens.mjs
 */
import assert from 'node:assert/strict';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'panel-screens');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://10.0.0.8:8790/',
  pretendToBeVisual: true,
});
const w = dom.window;
for (const name of Object.getOwnPropertyNames(w)) {
  if (name in globalThis) continue;
  try { globalThis[name] = w[name]; } catch {}
}
for (const name of [
  'window', 'document', 'location', 'history', 'localStorage',
  'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
  'Node', 'Element', 'HTMLElement', 'HTMLInputElement', 'HTMLTextAreaElement',
  'Event', 'KeyboardEvent', 'MouseEvent', 'WheelEvent',
]) {
  try { globalThis[name] = w[name]; } catch {}
}
try {
  Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
} catch {}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  if (!globalThis[name]) {
    globalThis[name] = class { observe() {} unobserve() {} disconnect() {} };
    w[name] = globalThis[name];
  }
}

Object.defineProperty(w.HTMLElement.prototype, 'clientWidth', { configurable: true, get() { return 800; } });
Object.defineProperty(w.HTMLElement.prototype, 'clientHeight', { configurable: true, get() { return 450; } });
w.HTMLElement.prototype.scrollIntoView = () => {};
w.HTMLCanvasElement.prototype.getContext = () => null;
const BASE_RECT = { left: 0, top: 0, width: 800, height: 450, right: 800, bottom: 450, x: 0, y: 0 };
w.HTMLElement.prototype.getBoundingClientRect = function rect() {
  if (this.dataset && 'screenPic' in this.dataset) {
    const tf = this.style.transform || '';
    const sm = /scale\(([^)]+)\)/.exec(tf);
    const tm = /translate\(([^,]+)px,\s*([^)]+)px\)/.exec(tf);
    const z = sm ? Number(sm[1]) : 1;
    const tx = tm ? Number(tm[1]) * z : 0;
    const ty = tm ? Number(tm[2]) * z : 0;
    const pw = 800 * z;
    const ph = 450 * z;
    const left = 400 - pw / 2 + tx;
    const top = 225 - ph / 2 + ty;
    return { left, top, width: pw, height: ph, right: left + pw, bottom: top + ph, x: left, y: top, toJSON() {} };
  }
  return { ...BASE_RECT, toJSON() {} };
};

let fetched = [];
let healthResponse = { version: '0.2.0' };
globalThis.fetch = async (url, opts) => {
  fetched.push({ url: String(url), opts });
  if (String(url).endsWith('/health')) {
    if (!healthResponse) throw new Error('network down');
    return { ok: true, json: async () => healthResponse };
  }
  if (String(url).endsWith('/tunnel/pair')) {
    return { ok: false, json: async () => null };
  }
  return { ok: false, json: async () => null };
};
w.fetch = globalThis.fetch;

class InertWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  readyState = 0;
  constructor(url) { this.url = url; }
  send() {}
  close() { this.readyState = 3; }
}
globalThis.WebSocket = InertWebSocket;
w.WebSocket = InertWebSocket;
process.on('unhandledRejection', () => {});

await build({
  stdin: {
    resolveDir: web,
    loader: 'tsx',
    contents: `
      export { App } from './src/App';
      export { Admin } from './src/screens/Admin';
      export { Board } from './src/screens/Board';
      export { Fleet } from './src/screens/Fleet';
      export { Machine } from './src/screens/Machine';
      export { Onboarding } from './src/screens/Onboarding';
      export { Overview } from './src/screens/Overview';
      export { LoginSheet, Preferences, planLine } from './src/screens/Preferences';
      export { Projects } from './src/screens/Projects';
      export { Screen, clampPan, screenTiming } from './src/screens/Screen';
      export { Terminal } from './src/screens/Terminal';
      export { Palette } from './src/components/Palette';
      export { useFleet, hostKey } from './src/lib/fleet';
      export { useDivanStore, merge, answered } from './src/lib/divan';
      export { foldSearch, titleParts } from './src/lib/format';
      export { needle, matches } from './src/lib/chat-list';
      export { fieldRows } from './src/lib/fields';
      export { kindPage } from './src/lib/plan';
      export { localIsMac } from './src/lib/screen';
      export { refuse } from './src/lib/refusal';
    `,
  },
  outfile: join(out, 'bundle.mjs'),
  bundle: true,
  platform: 'node',
  format: 'esm',
  jsx: 'automatic',
  external: ['react', 'react/*', 'react-dom', 'react-dom/*', 'zustand', 'zustand/*'],
  loader: { '.png': 'dataurl', '.svg': 'dataurl', '.css': 'empty', '.mp3': 'dataurl' },
  define: { 'import.meta.env.DEV': 'false' },
  logLevel: 'silent',
});

const B = await import(pathToFileURL(join(out, 'bundle.mjs')).href);
const { host: fakeHost, chat: fakeChat, NOW } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);
const fixture = await import(pathToFileURL(join(web, 'scripts', 'divan-fixture.js')).href);
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const { act, createElement: h } = React;

const doc = w.document;
const root = createRoot(doc.getElementById('root'));
const wait = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const settle = async (n = 5, ms = 10) => {
  for (let i = 0; i < n; i++) await act(async () => { await wait(ms); });
};
const text = () => (doc.body.textContent ?? '').replace(/\s+/g, ' ').trim();
const buttons = (scope = doc) => [...scope.querySelectorAll('button')];
const findButton = (label, scope = doc) => buttons(scope).find((b) => (b.textContent ?? '').trim() === label) ?? null;
const click = async (el) => {
  assert(el, 'expected element to click');
  await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true })); });
};
const setInput = async (el, value) => {
  assert(el, 'expected input element');
  const proto = el.tagName === 'TEXTAREA' ? w.HTMLTextAreaElement.prototype : w.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  await act(async () => {
    setter.call(el, value);
    el.dispatchEvent(new w.Event('input', { bubbles: true }));
    el.dispatchEvent(new w.Event('change', { bubbles: true }));
  });
};
const seedFleet = async (patch) => {
  await act(async () => {
    Object.assign(B.useFleet.getInitialState(), patch);
    B.useFleet.setState(patch);
  });
};

// ── 1 · Admin and Machine sign-in scoping + full chat totals ────────────────
console.log('── Admin and Machine sign-in scoping and full database totals');
{
  const studio = {
    ...fakeHost(),
    accounts: [
      { id: 'c1', provider: 'claude', label: 'Primary', logged_in: true, detail: 'ok', is_default: true, expires_at: NOW + 40 * 86400 },
    ],
    chats: Array.from({ length: 50 }, (_, i) => fakeChat({ id: `a${i}`, archived: 1, total_cost_usd: 0.1 })),
    archiveMore: true,
    info: { ...fakeHost().info, name: 'studio', total_chats: 300, total_cost_usd: 42.5 },
  };
  const mini = {
    ...fakeHost(),
    cfg: { ...fakeHost().cfg, name: 'mini', host: '10.0.0.3' },
    info: { ...fakeHost().info, name: 'mini' },
    accounts: [
      { id: 'm1', provider: 'claude', label: 'Expired', logged_in: true, detail: 'old', is_default: true, expires_at: NOW - 86400 },
    ],
  };
  await seedFleet({
    hosts: { studio, mini },
    order: ['studio', 'mini'],
    focus: 'studio',
    ready: true,
    refreshAccounts: async () => {},
    call: async (k, type) => (type === 'host.info' ? (k === 'studio' ? studio.info : mini.info) : {}),
  });

  const fleetView = B.merge([
    { key: 'studio', name: 'studio', state: B.answered(fixture.studio(), NOW) },
    { key: 'mini', name: 'mini', state: B.answered(fixture.mini(), NOW) },
  ], NOW);

  await act(async () => {
    root.render(h(B.Machine, {
      view: 'admin', fleet: fleetView, onView() {}, onOpenChat() {}, onNewChat() {}, onNewChatIn() {}, onPeek() {},
    }));
  });
  await settle();
  const rendered = text();
  assert(rendered.includes('1 connected'), `focused studio should show its own 1 connected sign-in: ${rendered}`);
  assert(!rendered.includes('want you'), `mini's expired sign-in must not be attributed to studio: ${rendered}`);
  assert(rendered.includes('300 sessions') && rendered.includes('$42.50'),
    `Admin should draw full database chat count and spend from host.info: ${rendered}`);
  const accountsTab = buttons().find((b) => (b.textContent ?? '').includes('Accounts'));
  assert(accountsTab && !accountsTab.querySelector('.dv-dot--ask'),
    'Accounts tab should not carry an amber dot when the focused computer has no expiring sign-in');

  // Unread focused computer while peer has answered: says not read yet, and older daemon marks partial archive totals.
  const olderStudio = {
    ...studio,
    accounts: [],
    info: { ...fakeHost().info, name: 'studio' },
  };
  await act(async () => {
    B.useFleet.setState({
      hosts: { studio: olderStudio, mini },
      call: async () => ({}),
    });
  });
  await settle();
  const partialText = text();
  assert(partialText.includes('not read yet'), `unread focused computer should report not read yet: ${partialText}`);
  assert(partialText.includes('50+ sessions') && partialText.includes('$5.00+'),
    `older daemon without total_chats marks truncated archive sums with +: ${partialText}`);
}

// ── 2 · Board offline banner + Epic summary navigation ──────────────────────
console.log('── Board offline state and summary epic routing');
{
  assert.deepEqual(B.kindPage('epic'), { tab: 'roadmap' });
  const snap = {
    rev: 1,
    you: { key: 'u1', name: 'Alex', admin: true },
    admin: { key: 'u1', name: 'Alex' },
    people: [{ key: 'u1', name: 'Alex', admin: true }],
    projects: [{ id: 'p1', key: 'DIV', name: 'Divan' }],
    sprints: [],
    meetings: [],
    items: [{
      id: 'i1', ref: 'DIV-1', project_id: 'p1', title: 'Ship board notice',
      column: 'in_progress', status: 'running', priority: 'normal', labels: [],
      created_at: NOW - 100, updated_at: NOW - 10,
    }],
  };
  const studio = { ...fakeHost(), status: 'online' };
  await seedFleet({
    hosts: { studio },
    order: ['studio'],
    focus: 'studio',
    ready: true,
    call: async (_k, type) => (type === 'board.snapshot' ? snap : {}),
  });
  await act(async () => {
    root.render(h(B.Board, { hostKey: 'studio', open: null, onOpen() {}, onExpand() {} }));
  });
  await settle();
  assert(text().includes('Ship board notice'), 'board renders snapshot while online');
  assert.equal(doc.querySelector('[data-board-offline]'), null);

  await act(async () => {
    B.useFleet.setState({ hosts: { studio: { ...studio, status: 'offline' } } });
  });
  await settle();
  const banner = doc.querySelector('[data-board-offline]');
  assert(banner && banner.textContent.includes('studio is not answering'),
    `expected offline notice above kept board, got: ${banner?.textContent}`);
  assert(text().includes('Ship board notice'), 'board snapshot stays visible below notice');
}

// ── 3 · Fleet Stop click isolation, expired windows, and offline rows ───────
console.log('── Fleet Stop isolation, reset plan windows, and offline sessions');
{
  const opened = [];
  const interrupted = [];
  let failInterrupt = false;
  const liveNow = Math.floor(Date.now() / 1000);
  const studio = {
    ...fakeHost(),
    status: 'online',
    chats: [
      fakeChat({ id: 'run1', title: 'Active turn', status: 'running', updated_at: liveNow - 25 }),
      fakeChat({ id: 'ask1', title: 'Needs approval', status: 'awaiting_approval', updated_at: liveNow - 40 }),
    ],
    limits: {
      c1: [
        { window: 'five_hour', utilization: 1.0, status: 'rejected', resets_at: liveNow - 3600 },
        { window: 'seven_day', utilization: 0.35, status: 'allowed', resets_at: liveNow + 7200 },
      ],
    },
    accounts: [{ id: 'c1', provider: 'claude', label: 'Main Claude', logged_in: true, detail: '', is_default: true }],
  };
  const laptop = {
    ...fakeHost(),
    status: 'offline',
    cfg: { ...fakeHost().cfg, name: 'laptop', host: '10.0.0.9' },
    info: { ...fakeHost().info, name: 'laptop' },
    chats: [
      fakeChat({ id: 'sleep1', title: 'Sleeping turn', status: 'running', updated_at: NOW - 90 }),
    ],
    limits: {},
  };
  await seedFleet({
    hosts: { studio, laptop },
    order: ['studio', 'laptop'],
    focus: 'studio',
    ready: true,
    call: async (k, type, data) => {
      if (type === 'chat.interrupt') {
        interrupted.push(`${k}/${data.chat_id}`);
        if (failInterrupt) throw new Error('computer did not answer interrupt');
      }
      return {};
    },
  });

  await act(async () => {
    root.render(h(B.Fleet, {
      onOpenChat: (hk, cid) => opened.push(`${hk}/${cid}`),
      onNewChat() {},
    }));
  });
  await settle();

  // No nested <button> inside <button>.
  assert.equal(doc.querySelector('button button'), null, 'Fleet must not nest a button inside a button');

  // Stop interrupts without navigating away; Answer opens once.
  const stopBtns = buttons().filter((b) => (b.textContent ?? '').trim() === 'Stop');
  assert.equal(stopBtns.length, 1, 'only the online running session has a Stop button');
  await click(stopBtns[0]);
  await settle();
  assert.deepEqual(interrupted, ['studio/run1']);
  assert.deepEqual(opened, [], 'clicking Stop must not open the chat');

  await click(findButton('Answer'));
  assert.deepEqual(opened, ['studio/ask1'], 'clicking Answer invokes onOpenChat once');

  // Lapsed 5-hour window is omitted; current weekly window stays.
  const body = text();
  assert(!body.includes('used up') && !body.includes('5-hour'), `lapsed plan window should be hidden: ${body}`);
  assert(body.includes('35%'), `active weekly window should remain visible: ${body}`);

  // Failed interrupt surfaces the error.
  failInterrupt = true;
  await click(buttons().find((b) => (b.textContent ?? '').trim() === 'Stop'));
  await settle();
  assert(text().includes('computer did not answer interrupt'), 'failed interrupt error should be shown');
}

// ── 4 · Onboarding page origin probe + App keeps Onboarding until online ────
console.log('── Onboarding origin health probe and persistent setup screen in App');
{
  // 4a. Plain HTTP from another device probes that host:port instead of 127.0.0.1.
  fetched = [];
  healthResponse = { version: '0.2.9' };
  dom.reconfigure({ url: 'http://10.0.0.8:8790/' });
  w.localStorage.clear();
  await seedFleet({
    hosts: {},
    order: [],
    focus: null,
    pending: null,
    ready: true,
    removalNotice: null,
    boot() {},
  });
  await act(async () => { root.render(h(B.Onboarding, { onPaired() {} })); });
  await act(async () => { await wait(420); });
  await settle();
  assert(fetched.some((f) => f.url === 'http://10.0.0.8:8790/health'),
    `expected LAN HTTP origin probe, got: ${JSON.stringify(fetched.map((f) => f.url))}`);
  await act(async () => { root.render(null); });

  // 4b. HTTPS tunnel probes https://panel.example.com:443/health via httpBase and stays mounted in App.
  fetched = [];
  dom.reconfigure({ url: 'https://panel.example.com/' });
  w.localStorage.clear();
  await seedFleet({
    hosts: {},
    order: [],
    focus: null,
    pending: null,
    ready: true,
    removalNotice: null,
    boot() {},
  });

  await act(async () => { root.render(h(B.App)); });
  await act(async () => { await wait(420); });
  await settle();
  assert(fetched.some((f) => f.url === 'https://panel.example.com:443/health'),
    `expected HTTPS origin probe via httpBase, got: ${JSON.stringify(fetched.map((f) => f.url))}`);
  assert(text().includes('panel.example.com:443'), 'Onboarding starts from location.hostname and 443 on HTTPS');

  // Enter a mistyped host and token and press Connect: Onboarding stays mounted in App.
  const [hostInput, portInput, tokenInput] = [...doc.querySelectorAll('input')];
  await setInput(hostInput, '10.0.0.99');
  await setInput(portInput, '8790');
  await setInput(tokenInput, 'bad-token-12345678');
  await click(findButton('Connect'));
  await settle();

  assert.equal(B.useFleet.getState().order.length, 1, 'addHost added the pairing key');
  assert(text().includes('Let’s finish setting up') || text().includes("Let's finish setting up"),
    'Onboarding stays mounted after Connect while connecting');

  // Simulate refusal: refusal sentence appears on Onboarding and Connect re-enables.
  const badKey = B.useFleet.getState().order[0];
  await act(async () => {
    B.useFleet.setState((s) => ({
      hosts: {
        ...s.hosts,
        [badKey]: { ...s.hosts[badKey], status: 'unauthorized', refusal: { kind: 'revoked' } },
      },
    }));
  });
  await settle();
  assert(findButton('Connect') && !findButton('Connect').disabled,
    'Connect button is re-enabled after unauthorized refusal');

  // Retry with corrected host: mistyped pairing is removed and panel opens once online.
  await setInput(hostInput, 'panel.example.com');
  await setInput(portInput, '443');
  await setInput(tokenInput, 'good-token-87654321');
  await click(findButton('Connect'));
  await settle();
  const goodKey = 'panel.example.com:443';
  assert(B.useFleet.getState().order.includes(goodKey) && !B.useFleet.getState().order.includes(badKey),
    `retrying with a corrected host removes the failed pairing: ${B.useFleet.getState().order}`);

  await act(async () => {
    B.useFleet.setState((s) => ({
      hosts: {
        ...s.hosts,
        [goodKey]: { ...s.hosts[goodKey], status: 'online', info: fakeHost().info },
      },
    }));
  });
  await settle();
  assert(text().includes('All three done'), 'Step 3 shows completion before closing Onboarding');
  await act(async () => { await wait(760); });
  await settle();
  assert(!text().includes('All three done'), 'App transitions out of Onboarding once onPaired fires');
  dom.reconfigure({ url: 'http://10.0.0.8:8790/' });
}

// ── 5 · Overview ticket-to-ticket navigation resets state (Done Criterion 4) ─
console.log('── Moving straight from one ticket to another never carries or saves the first title');
{
  const savedCards = [];
  const savedTickets = [];
  const cardA = {
    id: 'card-a', host: 'studio', machine: 'studio', project: 'Quire', projectKey: 'quire', projectId: 'p-quire',
    title: 'First ticket original', summary: 'First summary', column: 'queued', branch: 'engineering',
    ustabasi_id: 11, updated_at: NOW - 30, created_at: NOW - 300,
  };
  const cardB = {
    id: 'card-b', host: 'studio', machine: 'studio', project: 'Quire', projectKey: 'quire', projectId: 'p-quire',
    title: 'Second ticket clean', summary: 'Second summary', column: 'queued', branch: 'engineering',
    ustabasi_id: 12, updated_at: NOW - 20, created_at: NOW - 200,
  };
  const project = {
    key: 'quire', name: 'Quire', hosts: ['studio'], ids: { studio: 'p-quire' },
    plane: null, stage: 'beta', summary: 'Quire app', counts: { icebox: 0, queued: 2, in_progress: 0, done: 0 },
    cards: [cardA, cardB], open: [], repos: [], stale: false, staleMachines: [], lastSeen: NOW,
  };
  const view = {
    now: NOW, hosts: [{ key: 'studio', name: 'studio', machine: 'studio', reachable: true, missing: false, stale: false, old: false, age: 1, running: 0, error: null, quota: null }],
    projects: [project], cards: [cardA, cardB], agents: [],
    quota: { left: 0.8, resets_at: NOW + 3600, spent: false, spentMachines: [], stale: false, staleMachines: [], unknown: false },
  };
  B.useDivanStore.setState({ load: async () => {} });
  await seedFleet({
    hosts: { studio: fakeHost() },
    order: ['studio'],
    focus: 'studio',
    ready: true,
    call: async (_k, type, data) => {
      if (type === 'divan.card.get') {
        if (data.card_id === 'card-a') {
          return {
            card: { ...cardA },
            ticket: { id: 11, title: 'Queue A title', goal: 'Goal A', status: 'queued', done_criteria: ['Crit A'], verify_cmd: 'npm test' },
          };
        }
        return {
          card: { ...cardB },
          ticket: { id: 12, title: 'Queue B title', goal: 'Goal B', status: 'queued', done_criteria: ['Crit B'], verify_cmd: 'npm test' },
        };
      }
      if (type === 'divan.card.update') {
        savedCards.push(data);
        return { card: { ...(data.card_id === 'card-a' ? cardA : cardB), ...data } };
      }
      if (type === 'ustabasi.edit') {
        savedTickets.push(data);
        return { ok: true };
      }
      return {};
    },
  });

  await act(async () => {
    root.render(h(B.Overview, { view, project, onProject() {}, card: 'studio:card-a', onCard() {} }));
  });
  await settle();

  // Rename card A's title and open Queue Editor on card A.
  const headingBtn = doc.querySelector('.dv-ticket-title button, .dv-ticket-title [role="button"]')
    ?? doc.querySelector('.dv-ticket-title')?.firstElementChild;
  await click(headingBtn);
  await settle();
  const titleInput = doc.querySelector('.dv-ticket-title input, .dv-ticket-title textarea');
  await setInput(titleInput, 'Renamed ticket A');
  await act(async () => {
    titleInput.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  });
  await settle();
  assert(savedCards.some((c) => c.card_id === 'card-a' && c.title === 'Renamed ticket A'),
    'card A rename saved to card A');

  await click(findButton('Edit', doc.querySelector('[data-queue]')));
  await settle();
  assert.equal(doc.querySelector('#q-title')?.value, 'Queue A title');
  await setInput(doc.querySelector('#q-title'), 'Unsaved A draft title');

  // Navigate directly to card B without leaving the ticket view.
  await act(async () => {
    root.render(h(B.Overview, { view, project, onProject() {}, card: 'studio:card-b', onCard() {} }));
  });
  await settle();

  const headingText = doc.querySelector('.dv-ticket-title')?.textContent ?? '';
  assert(headingText.includes('Second ticket clean') && !headingText.includes('Renamed ticket A'),
    `ticket B must show its own title, got: ${headingText}`);
  assert.equal(doc.querySelector('#q-title'), null, 'ticket A open Editor must not carry over to ticket B');

  await click(findButton('Edit', doc.querySelector('[data-queue]')));
  await settle();
  assert.equal(doc.querySelector('#q-title')?.value, 'Queue B title');
  await setInput(doc.querySelector('#q-goal'), 'Goal B updated');
  await act(async () => {
    doc.querySelector('form.dv-editor').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
  });
  await settle();
  assert.equal(savedTickets.length, 1);
  assert.equal(savedTickets[0].ticket_id ?? savedTickets[0].id, 12);
  assert.equal(savedTickets[0].goal, 'Goal B updated');
  assert.equal(savedTickets[0].title, undefined,
    `saving on ticket B never writes ticket A's title: ${JSON.stringify(savedTickets)}`);
}

// ── 6 · Preferences Claude fallback method, reconnect recovery, and planLine ─
console.log('── Preferences Claude default sign-in method, reconnect recovery, and planLine');
{
  const slot = {
    ...fakeHost(),
    accounts: [
      { id: 'codex-1', provider: 'codex', label: 'Codex', logged_in: true, detail: '', is_default: true },
      { id: 'claude-1', provider: 'claude', label: 'Claude', logged_in: true, detail: '', is_default: false },
    ],
    limits: {
      'codex-1': [{ window: 'five_hour', utilization: 1.0, resets_at: NOW - 600 }],
      'claude-1': [{ window: 'five_hour', utilization: 0.25, resets_at: NOW + 1800 }],
    },
  };
  const line = B.planLine(slot, NOW);
  assert(line && line.includes('Claude') && line.includes('75%'),
    `planLine must skip reset window and show current 75% left on Claude: ${line}`);

  const loginCalls = [];
  let listedLoggedIn = false;
  let finished = 0;
  await seedFleet({
    hosts: { studio: { ...fakeHost(), lastOnline: 1000 } },
    order: ['studio'],
    focus: 'studio',
    ready: true,
    call: async (_k, type, data) => {
      loginCalls.push({ type, data });
      if (type === 'account.login') return { started: true, needs_code: true };
      if (type === 'account.list') {
        return {
          accounts: [{ id: 'new-claude', provider: 'claude', label: 'Work', logged_in: listedLoggedIn, detail: 'work@example.com', is_default: false }],
        };
      }
      return {};
    },
  });

  const acct = { id: 'new-claude', provider: 'claude', label: 'Work', logged_in: false, detail: '', is_default: false };
  await act(async () => {
    root.render(h(B.LoginSheet, {
      hostKey: 'studio', account: acct, methods: [], auto: false,
      onClose() {}, onFinished: () => { finished++; },
    }));
  });
  await settle();
  const startBtn = findButton('Start');
  assert(startBtn && !startBtn.disabled, 'Claude LoginSheet before tool.status answers enables Start immediately');

  // When real methods arrive while untouched, method updates and offers Sign in another way.
  const realMethods = [
    { id: 'token', needs_code: true },
    { id: 'subscription', wants_email: true, needs_code: true },
  ];
  await act(async () => {
    root.render(h(B.LoginSheet, {
      hostKey: 'studio', account: acct, methods: realMethods, auto: false,
      onClose() {}, onFinished: () => { finished++; },
    }));
  });
  await settle();
  assert(text().includes('Sign in another way'), 'untouched sheet adopts incoming methods');

  // Start sign-in, then simulate socket reconnect after sign-in succeeded on the daemon.
  await click(findButton('Start'));
  await settle();
  assert.equal(loginCalls.find((c) => c.type === 'account.login')?.data?.method, 'token');

  listedLoggedIn = true;
  await act(async () => {
    B.useFleet.setState((s) => ({
      hosts: { ...s.hosts, studio: { ...s.hosts.studio, lastOnline: 2000 } },
    }));
  });
  await settle();
  assert.equal(finished, 1, 'reconnect during LoginSheet reads account.list and finishes when signed in');
  assert(text().includes('Done') && text().includes('work@example.com'), `expected Done state: ${text()}`);

  // When an older daemon sends no replay on reconnect and the account is still signed out,
  // the 350ms post-reconnect timeout exits the spinner so Start can be pressed again.
  listedLoggedIn = false;
  await act(async () => { root.render(null); });
  await settle();
  await act(async () => {
    root.render(h(B.LoginSheet, {
      hostKey: 'studio', account: { ...acct, id: 'retry-claude' }, methods: realMethods, auto: false,
      onClose() {}, onFinished() {},
    }));
  });
  await settle();
  await click(findButton('Start'));
  await settle();
  assert(!findButton('Start'), 'sheet enters in-flight stage without Start button');
  await act(async () => {
    B.useFleet.setState((s) => ({
      hosts: { ...s.hosts, studio: { ...s.hosts.studio, lastOnline: 3000 } },
    }));
  });
  await act(async () => { await wait(420); });
  await settle();
  assert(findButton('Start') && !findButton('Start').disabled,
    '350ms post-reconnect fallback exits spinner and restores Start button when no replay arrives');
}

// ── 7 · Search case-folding for capital I & Projects git loading state ───────
console.log('── Search case-folding for capital I and Folders git loading state');
{
  assert.equal(B.foldSearch('Invoices'), 'invoices');
  assert.equal(B.foldSearch('Improve login'), 'improve login');
  // audit: language-data — dotted and dotless I characters folded by search
  assert.equal(B.foldSearch('\u0130nput'), 'input');
  assert.equal(B.foldSearch('f\u0131le'), 'file');
  // audit: end-language-data
  assert.equal(B.titleParts('Invoices · April', '/Users/you/projects/invoices').title, 'April');
  assert(B.matches(fakeChat({ title: 'Improve login', last_preview: 'done' }), B.needle('improve')));
  const opts = B.fieldRows('cwd', {
    chat: fakeChat(),
    catalog: null,
    query: 'invoices',
    projects: [{ path: '/Users/you/projects/Invoices', name: 'Invoices', is_git: true }],
  });
  assert.equal(opts.length, 1);

  let resolveGit;
  const studio = {
    ...fakeHost(),
    projects: [{ path: '/Users/you/projects/Invoices', name: 'Invoices', is_git: true }],
    chats: [fakeChat({ id: 'imp1', title: 'Improve login', cwd: '/Users/you/projects/Invoices', last_preview: 'ok' })],
  };
  await seedFleet({
    hosts: { studio },
    order: ['studio'],
    focus: 'studio',
    ready: true,
    call: (_k, type) => {
      if (type === 'host.git') return new Promise((r) => { resolveGit = r; });
      return Promise.resolve({});
    },
  });

  await act(async () => {
    root.render(h(B.Projects, { onNewChatIn() {}, onOpenChat() {} }));
  });
  await settle();
  const whileLoading = text();
  assert(!whileLoading.includes('No git information came'), 'Projects hides restart-daemon note while host.git is loading');
  assert(!whileLoading.includes('nothing committed'), 'Projects leaves last-commit cell empty while git info is absent');

  const searchBox = doc.querySelector('input');
  await setInput(searchBox, 'invoices');
  await settle();
  assert(text().includes('Invoices'), 'lower-case invoices finds folder Invoices');

  await act(async () => {
    resolveGit({ repos: { '/Users/you/projects/Invoices': { is_git: true, branch: 'main', dirty: 0, subject: 'Initial commit' } } });
  });
  await settle();
  assert(text().includes('Initial commit') && !text().includes('No git information came'));

  // Palette search also finds 'Improve login' when typing 'improve'.
  await act(async () => {
    root.render(h(B.Palette, { commands: [], onClose() {}, onOpenChat() {} }));
  });
  await settle();
  await setInput(doc.querySelector('input'), 'improve');
  await settle();
  assert(text().includes('Improve login'), 'Palette search finds Improve login for lower-case improve');

  // Terminal wall search directly finds 'Improve login' when typing 'improve'.
  w.localStorage.setItem('rac.terminal.wall', JSON.stringify(['studio/imp1']));
  await act(async () => {
    root.render(h(B.Terminal, { source: 'chats', onPeek() {}, onNewChat() {} }));
  });
  await settle();
  const wallInput = [...doc.querySelectorAll('input')].find((i) =>
    (i.getAttribute('placeholder') ?? '').toLowerCase().includes('filter')
    || (i.getAttribute('placeholder') ?? '').toLowerCase().includes('search')
    || i.type === 'text') ?? doc.querySelector('input');
  await setInput(wallInput, 'improve');
  await settle();
  assert(text().includes('Improve login'), `Terminal wall search finds Improve login for lower-case improve: ${text()}`);
}

// ── 8 · Screen reconnect, slow frame watchdog, shortcut capture, wheel & zoom ─
console.log('── Remote screen reconnect, slow-link watchdog, shortcut capture, wheel banking, and zoom/pan');
{
  assert.deepEqual(B.clampPan({ x: 900, y: -900 }, 1, { w: 800, h: 450 }, { w: 800, h: 450 }), { x: 0, y: 0 });
  assert.deepEqual(B.clampPan({ x: 900, y: -900 }, 3, { w: 800, h: 450 }, { w: 800, h: 450 }), { x: 800, y: -450 });

  // 8a. Reconnect after initial screen.info failure re-asks and shows Connect.
  let infoOnline = false;
  const calls = [];
  const caps = { view: true, control: true, enabled: true, os: 'Darwin', reason: null, displays: [] };
  await seedFleet({
    hosts: { studio: { ...fakeHost(), status: 'offline' } },
    order: ['studio'],
    focus: 'studio',
    ready: true,
    call: async (k, type, data) => {
      calls.push({ k, type, data });
      if (type === 'screen.info') {
        if (!infoOnline) throw new Error('computer is asleep');
        return caps;
      }
      return {};
    },
  });

  await act(async () => { root.render(h(B.Screen)); });
  await settle();
  assert(text().includes('computer is asleep') && !findButton('Connect'), 'initial offline error shown');

  infoOnline = true;
  await act(async () => {
    B.useFleet.setState((s) => ({
      hosts: { ...s.hosts, studio: { ...s.hosts.studio, status: 'online', lastOnline: 5000 } },
    }));
  });
  await settle();
  assert(findButton('Connect') && !text().includes('computer is asleep'),
    'coming online re-requests screen.info, clears error, and draws Connect');

  // 8b. Slow-link watchdog leaves an in-flight frame alone past idleMs, and halves width after stallMs.
  const savedTiming = { ...B.screenTiming };
  B.screenTiming.checkMs = 30;
  B.screenTiming.idleMs = 40;
  B.screenTiming.stallMs = 160;
  try {
    await click(findButton('Connect'));
    await settle(2, 10);
    const firstImg = () => doc.querySelector('[data-screen-pic] img');
    const src1 = firstImg()?.getAttribute('src') ?? '';
    assert(src1.includes('w='), `expected initial frame src, got: ${src1}`);

    // Wait longer than idleMs (40ms) but less than stallMs (160ms): src must NOT be cancelled!
    await act(async () => { await wait(85); });
    const srcMid = firstImg()?.getAttribute('src') ?? '';
    assert.equal(srcMid, src1, 'in-flight frame download is not cancelled by the short idle timer');

    // Wait past stallMs (160ms): stalled transfer is replaced at half width.
    await act(async () => { await wait(130); });
    const srcAfterStall = firstImg()?.getAttribute('src') ?? '';
    const w1 = Number(/w=(\d+)/.exec(src1)?.[1]);
    const w2 = Number(/w=(\d+)/.exec(srcAfterStall)?.[1]);
    assert(srcAfterStall !== src1 && w2 < w1, `stalled frame should retry at smaller width: ${w1} -> ${w2}`);
  } finally {
    Object.assign(B.screenTiming, savedTiming);
  }

  // 8c. Trackpad wheel banking: sub-notch events accumulate into one 120-unit scroll.
  calls.length = 0;
  const pic = doc.querySelector('[data-screen-pic]');
  for (let i = 0; i < 9; i++) {
    await act(async () => {
      pic.dispatchEvent(new w.WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: 4, clientX: 400, clientY: 225 }));
    });
  }
  assert.equal(calls.filter((c) => c.type === 'screen.input').length, 0,
    '9 tiny 4px trackpad events stay banked below one 120-unit notch');
  await act(async () => {
    pic.dispatchEvent(new w.WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: 4, clientX: 400, clientY: 225 }));
  });
  const scrolls = calls.filter((c) => c.type === 'screen.input').map((c) => c.data.actions[0]);
  assert.equal(scrolls.length, 1);
  assert.equal(scrolls[0].kind, 'scroll');
  assert.equal(scrolls[0].dy, -120);

  // 8d. Pinch zoom around corner cursor + Alt+wheel pan + reset pill.
  for (let i = 0; i < 12; i++) {
    await act(async () => {
      pic.dispatchEvent(new w.WheelEvent('wheel', {
        bubbles: true, cancelable: true, ctrlKey: true, deltaY: -10, clientX: 0, clientY: 0,
      }));
    });
  }
  const zoomedTf = pic.style.transform;
  assert(zoomedTf.startsWith('scale(') && zoomedTf.includes('translate('),
    `corner pinch zoom applies both scale and clamped translation: ${zoomedTf}`);
  const beforePanTf = pic.style.transform;
  await act(async () => {
    pic.dispatchEvent(new w.WheelEvent('wheel', {
      bubbles: true, cancelable: true, altKey: true, deltaX: 250, deltaY: 120, clientX: 400, clientY: 225,
    }));
  });
  assert.notEqual(pic.style.transform, beforePanTf, 'Alt+wheel pans the zoomed remote screen');
  const resetPill = buttons().find((b) => /×$/.test((b.textContent ?? '').trim()));
  await click(resetPill);
  assert.equal(pic.style.transform, 'scale(1)', 'clicking the zoom pill resets zoom and pan');

  // 8e. Global panel shortcuts inside <App /> go to the remote screen while live & controllable (Done Criterion 3).
  w.history.replaceState(null, '', '/machine/screen');
  await seedFleet({
    hosts: { studio: { ...fakeHost(), status: 'online' } },
    order: ['studio'],
    focus: 'studio',
    pending: null,
    ready: true,
    boot() {},
    refreshAccounts: async () => {},
    call: async (k, type, data) => {
      calls.push({ k, type, data });
      if (type === 'screen.info') return caps;
      return {};
    },
  });
  await act(async () => { root.render(h(B.App)); });
  await settle();
  await click(findButton('Connect'));
  await settle();
  assert.equal(w.location.pathname, '/machine/screen');

  calls.length = 0;
  const mac = B.localIsMac();
  for (const [k, code] of [['f', 'KeyF'], ['n', 'KeyN'], ['k', 'KeyK'], ['b', 'KeyB'], [',', 'Comma']]) {
    await act(async () => {
      w.dispatchEvent(new w.KeyboardEvent('keydown', {
        key: k, code, metaKey: mac, ctrlKey: !mac, bubbles: true, cancelable: true,
      }));
    });
  }
  await settle();
  const sentKeys = calls
    .filter((c) => c.type === 'screen.input')
    .map((c) => c.data.actions[0]?.key);
  assert.deepEqual(sentKeys, ['f', 'n', 'k', 'b', ','],
    `expected all 5 shortcuts sent to remote screen, got: ${JSON.stringify(sentKeys)}`);
  assert.equal(w.location.pathname, '/machine/screen',
    `App must remain on /machine/screen while remote screen controls keyboard, got: ${w.location.pathname}`);
  assert.equal(doc.querySelector('[placeholder*="Jump"], [aria-label*="palette"]'), null,
    'Command palette must not open over live controllable remote screen');
}

await act(async () => { root.unmount(); });
dom.window.close();
rmSync(out, { recursive: true, force: true });
console.log('ok: all panel screen checks passed');
process.exit(0);
