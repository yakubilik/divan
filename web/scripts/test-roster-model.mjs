#!/usr/bin/env node
/** An agent's sheet on the roster sets the model and effort its routines run on.
 *
 *     cd web && npm test
 *
 *  The roster mounted into jsdom with one computer and one resident. Opening
 *  the agent's sheet shows a model and an effort picker beside "speaks up";
 *  picking one sends `resident.set` with that field alone, and once the
 *  resident list comes back with the stored value the picker shows it.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'roster-model');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

// ── build ───────────────────────────────────────────────────────────────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/components/Roster.tsx', 'src/vite-env.d.ts',
  '--outDir', '.test-build/roster-model', '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });

for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/import\.meta\.env\.DEV/g, 'false')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
      spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
    )));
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
for (const name of ['window', 'document', 'location', 'history', 'localStorage',
                    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
                    'Node', 'Element', 'HTMLElement', 'Event', 'KeyboardEvent', 'MouseEvent']) {
  try { globalThis[name] = w[name]; } catch { /* as above */ }
}
try {
  Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
} catch { /* node's own is good enough */ }
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  if (!globalThis[name]) {
    globalThis[name] = class { observe() {} unobserve() {} disconnect() {} };
    w[name] = globalThis[name];
  }
}
if (!w.Element.prototype.scrollIntoView) w.Element.prototype.scrollIntoView = function scrollIntoView() {};

// ── the roster ──────────────────────────────────────────────────────────────

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { Roster, AgentsStrip } = await load('src/components/Roster.js');
const { useFleet, hostKey, pokeAll } = await load('src/lib/fleet.js');
const realFleet = { ...useFleet.getState() };
const { host: fixtureHost } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act ?? (await import('react-dom/test-utils')).act;

const resident = {
  agent_id: 'user:coach', home_chat_id: 'home', provider: 'claude', account_id: null,
  proactivity: 'normal', quiet_hours: null, paused: false, routines: 1, label: 'Coach',
  model: null, effort: null, presence: { state: 'idle' },
};
const catalog = {
  claude: {
    models: [
      { id: 'opus', label: 'Opus', hint: '', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'sonnet', label: 'Sonnet', hint: '', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'haiku', label: 'Haiku', hint: '', efforts: [] },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'], perm_modes: ['default'],
  },
};
const asked = [];
const fleetHost = { ...fixtureHost(), status: 'online', catalog, residents: [resident] };
const seed = { hosts: { mac: fleetHost }, order: ['mac'], focus: 'mac', ready: true,
  call: async (key, type, data) => {
    asked.push({ key, type, data });
    if (type === 'routine.list') return { routines: [], runs: [] };
    return { resident };
  } };
Object.assign(useFleet.getInitialState(), seed);
useFleet.setState(seed);

const root = createRoot(document.getElementById('root'));
await act(async () => { root.render(React.createElement(Roster, { hostKey: 'mac', selected: null, onOpen() {} })); });

const row = document.querySelector('[role="button"][aria-label^="Coach"]');
ok('the resident is on the roster', !!row);
await act(async () => { row.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'i', bubbles: true })); });
const select = (label) => document.querySelector(`select[aria-label="${label}"]`);
ok('the sheet has a model picker beside speaks up', !!select('Model') && /RUNS ON/.test(document.body.textContent));
ok('…and an effort picker', !!select('Effort'));
ok('a resident with none shows the default', select('Model')?.value === '' && select('Effort')?.value === '');

const pick = async (label, value) => {
  await act(async () => {
    const el = select(label);
    el.value = value;
    el.dispatchEvent(new w.Event('change', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 0));
  });
};
const sets = () => asked.filter((x) => x.type === 'resident.set').map((x) => x.data);

await pick('Model', 'opus');
ok('picking a model sends resident.set with the model',
  JSON.stringify(sets().at(-1)) === JSON.stringify({ agent_id: 'user:coach', model: 'opus' }), JSON.stringify(sets()));
await pick('Effort', 'max');
ok('picking an effort sends resident.set with the effort',
  JSON.stringify(sets().at(-1)) === JSON.stringify({ agent_id: 'user:coach', effort: 'max' }), JSON.stringify(sets()));

// The resident list comes back with what was stored, as it does on a reload.
await act(async () => {
  useFleet.setState((s) => ({ hosts: { ...s.hosts, mac: { ...s.hosts.mac,
    residents: [{ ...resident, model: 'opus', effort: 'max' }] } } }));
});
ok('the picker shows the stored model', select('Model')?.value === 'opus', select('Model')?.value);
ok('…and the stored effort', select('Effort')?.value === 'max', select('Effort')?.value);

await pick('Model', '');
ok('Default clears the model', JSON.stringify(sets().at(-1)) === JSON.stringify({ agent_id: 'user:coach', model: '' }));

// ── the chat an agent opens on ──────────────────────────────────────────────
// The held `home_chat_id` ('home') names no chat in the list: it was deleted.
// The computer is asked, and its answer is the chat that opens.

const opened = [];
let home = async () => ({ chat_id: 'new-home' });
useFleet.setState({ call: async (key, type, data) => {
  asked.push({ key, type, data });
  if (type === 'resident.home') return home();
  if (type === 'routine.list') return { routines: [], runs: [] };
  return { resident };
} });
await act(async () => {
  root.render(React.createElement(Roster, { hostKey: 'mac', selected: null, onOpen: (k, c) => opened.push([k, c]) }));
});
const pressCoach = async () => {
  await act(async () => {
    document.querySelector('[role="button"][aria-label^="Coach"]').click();
    await new Promise((r) => setTimeout(r, 0));
  });
};
await pressCoach();
ok('an agent whose home chat is gone opens on the one the computer names',
  JSON.stringify(opened) === JSON.stringify([['mac', 'new-home']]), JSON.stringify(opened));
home = async () => { throw new Error('offline'); };
await pressCoach();
ok('…and when the computer cannot be asked, the gone chat is not opened',
  opened.length === 1, JSON.stringify(opened));

// ── recovery after a failed resident.list, without a page reload ────────────

const sockets = [];
let residentCalls = 0;
let residentBehavior = 'fail';
const liveResidents = [
  { ...resident, agent_id: 'user:hermes', label: 'Hermes', home_chat_id: 'h1', presence: { state: 'working', detail: 'Nightly check' } },
  resident,
];

class FakeSocket {
  static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    sockets.push(this);
    setTimeout(() => { if (this.readyState === 0) { this.readyState = 1; this.onopen?.(); } }, 0);
  }
  send(raw) {
    const req = JSON.parse(raw);
    let type = 'ok';
    let data = {};
    if (req.type === 'hello') data = { host: { name: 'box' }, catalog };
    else if (req.type === 'host.info') data = { name: 'box' };
    else if (req.type === 'chat.list') data = { chats: [], groups: [] };
    else if (req.type === 'host.projects') data = { projects: [] };
    else if (req.type === 'limits.get') data = { accounts: {} };
    else if (req.type === 'agent.looks') data = { version: '', looks: [] };
    else if (req.type === 'resident.list') {
      residentCalls++;
      if (residentBehavior === 'fail') {
        type = 'error';
        data = { message: 'bad parameter or other API misuse' };
      } else if (residentBehavior === 'old') {
        type = 'error';
        data = { message: 'unknown type: resident.list' };
      } else {
        data = { residents: liveResidents };
      }
    }
    setTimeout(() => {
      if (this.readyState === 1) this.onmessage?.({ data: JSON.stringify({ id: req.id, type, data }) });
    }, 0);
  }
  event(event, data = {}) {
    this.onmessage?.({ data: JSON.stringify({ type: 'event', event, chat_id: null, seq: null, ts: 1, data }) });
  }
  close() { this.readyState = 3; }
}
globalThis.WebSocket = FakeSocket;
w.WebSocket = FakeSocket;

const wait = async (cond, ms = 3000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    if (cond()) return true;
  }
  return cond();
};

const cfg = { host: '127.0.0.1', port: 8791, token: 'tok-1', name: 'box' };
const key = hostKey(cfg);
useFleet.setState({ ...realFleet, hosts: {}, order: [], focus: null, ready: true });

await act(async () => {
  useFleet.getState().addHost(cfg);
  root.render(React.createElement('div', null,
    React.createElement(Roster, { hostKey: key, selected: null, onOpen() {} }),
    React.createElement(AgentsStrip, {})));
});

await wait(() => residentCalls >= 1 && useFleet.getState().hosts[key]?.status === 'online');
ok('initial failed resident.list leaves the roster empty at first',
  residentCalls === 1 && !document.querySelector('[role="button"][aria-label^="Hermes"]'));

// Next roster refresh (presence event or explicit refresh, before the backoff timer) fills it in without reloading.
residentBehavior = 'ok';
await act(async () => {
  sockets.at(-1).event('agent.presence', { agent_id: 'user:hermes', state: 'working' });
});
await wait(() => !!document.querySelector('[role="button"][aria-label^="Hermes"]'));
ok('next roster refresh fills in Roster without a page reload',
  !!document.querySelector('[role="button"][aria-label^="Hermes"]')
  && !!document.querySelector('[role="button"][aria-label^="Coach"]'));
ok('…and fills in the Dashboard AgentsStrip too',
  !!document.querySelector('section[aria-labelledby="agents"]'));

// Once healthy, an agentless routine's presence (`chat:*` or `default`) does not refetch resident.list.
const callsAfterRecovery = residentCalls;
await act(async () => {
  sockets.at(-1).event('agent.presence', { agent_id: 'chat:plain-1', state: 'working' });
  sockets.at(-1).event('agent.presence', { agent_id: 'default', state: 'idle' });
  await new Promise((r) => setTimeout(r, 60));
});
ok('agentless presence does not refetch a healthy roster', residentCalls === callsAfterRecovery, `calls=${residentCalls}`);

// Also check automatic retry when no event arrives at all.
residentCalls = 0;
residentBehavior = 'fail';
const cfg2 = { host: '127.0.0.1', port: 8792, token: 'tok-2', name: 'box2' };
const key2 = hostKey(cfg2);
await act(async () => {
  useFleet.getState().addHost(cfg2);
  root.render(React.createElement(Roster, { hostKey: key2, selected: null, onOpen() {} }));
});
await wait(() => residentCalls >= 1 && useFleet.getState().hosts[key2]?.status === 'online');
residentBehavior = 'ok';
await wait(() => !!document.querySelector('[role="button"][aria-label^="Hermes"]'), 3000);
ok('automatic retry after a failed resident.list also fills the roster without reload',
  residentCalls >= 2 && !!document.querySelector('[role="button"][aria-label^="Hermes"]'));

// And pokeAll() (tab wake) immediately recovers a stale roster without waiting out backoff.
residentCalls = 0;
residentBehavior = 'fail';
await act(async () => { await useFleet.getState().refresh(key2); });
ok('a failed refresh keeps the previously loaded roster on screen',
  !!document.querySelector('[role="button"][aria-label^="Hermes"]'));
residentBehavior = 'ok';
const beforePoke = residentCalls;
await act(async () => { pokeAll(); });
await wait(() => residentCalls > beforePoke);
ok('pokeAll reloads a stale roster on tab wake', residentCalls > beforePoke);

// Consecutive timer-driven retries advance through ROSTER_RETRY_MS ([1500, 4000, 10000, 15000]) and reset after recovery.
const realSetTimeout = globalThis.setTimeout;
const realClearTimeout = globalThis.clearTimeout;
const scheduledBackoffs = [];
const pendingBackoffs = new Map();
let nextFakeTimerId = 900000;
globalThis.setTimeout = (fn, ms, ...rest) => {
  if (typeof ms === 'number' && ms >= 1000 && ms <= 15000) {
    const id = ++nextFakeTimerId;
    scheduledBackoffs.push(ms);
    pendingBackoffs.set(id, fn);
    return id;
  }
  return realSetTimeout(fn, ms, ...rest);
};
globalThis.clearTimeout = (id) => {
  if (pendingBackoffs.delete(id)) return;
  return realClearTimeout(id);
};
try {
  residentBehavior = 'fail';
  await act(async () => { await useFleet.getState().refreshResidents(key2); });
  for (let i = 0; i < 4; i++) {
    const [[id, fn]] = [...pendingBackoffs.entries()];
    pendingBackoffs.delete(id);
    await act(async () => {
      fn();
      await new Promise((r) => realSetTimeout(r, 20));
    });
  }
  ok('consecutive timer retries advance through ROSTER_RETRY_MS backoff intervals',
    JSON.stringify(scheduledBackoffs) === JSON.stringify([1500, 4000, 10000, 15000, 15000]),
    JSON.stringify(scheduledBackoffs));

  // Succeed on the next timer tick, then confirm a later failure starts at 1500ms again.
  residentBehavior = 'ok';
  const [[lastId, lastFn]] = [...pendingBackoffs.entries()];
  pendingBackoffs.delete(lastId);
  await act(async () => {
    lastFn();
    await new Promise((r) => realSetTimeout(r, 20));
  });
  scheduledBackoffs.length = 0;
  residentBehavior = 'fail';
  await act(async () => {
    sockets.at(-1).event('agent.presence', { agent_id: 'user:new-helper', state: 'idle' });
    await new Promise((r) => realSetTimeout(r, 20));
  });
  ok('backoff step resets to 1500ms after a successful resident.list',
    JSON.stringify(scheduledBackoffs) === JSON.stringify([1500]),
    JSON.stringify(scheduledBackoffs));
  residentBehavior = 'ok';
  await act(async () => { await useFleet.getState().refreshResidents(key2); });
} finally {
  pendingBackoffs.clear();
  globalThis.setTimeout = realSetTimeout;
  globalThis.clearTimeout = realClearTimeout;
}

// An older daemon without resident.list is not retried.
residentCalls = 0;
residentBehavior = 'old';
const cfgOld = { host: '127.0.0.1', port: 8793, token: 'tok-3', name: 'oldbox' };
await act(async () => { useFleet.getState().addHost(cfgOld); });
await wait(() => residentCalls >= 1);
await act(async () => { pokeAll(); await new Promise((r) => setTimeout(r, 100)); });
ok('an older daemon without resident.list is not retried', residentCalls === 1, `calls=${residentCalls}`);

for (const k of [key, key2, hostKey(cfgOld)]) await useFleet.getState().removeHost(k).catch(() => {});
await act(async () => { root.unmount(); });
rmSync(out, { recursive: true, force: true });
if (failures) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log('\nRoster model and effort: all checks passed');
process.exit(0);
