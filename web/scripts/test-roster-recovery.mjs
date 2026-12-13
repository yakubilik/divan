#!/usr/bin/env node
/** A failed `resident.list` does not leave the web roster empty for good:
 *  it retries on its next refresh and draws the agents without a reload.
 *
 *     cd web && node scripts/test-roster-recovery.mjs
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'roster-recovery-unit');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/components/Roster.tsx', 'src/vite-env.d.ts',
  '--outDir', '.test-build/roster-recovery-unit', '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });

for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
      spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
    )));
}
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of Object.getOwnPropertyNames(w)) {
  if (name in globalThis) continue;
  try { globalThis[name] = w[name]; } catch { /* ignore */ }
}
for (const name of ['window', 'document', 'location', 'history', 'localStorage',
                    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
                    'Node', 'Element', 'HTMLElement', 'Event', 'KeyboardEvent', 'MouseEvent']) {
  try { globalThis[name] = w[name]; } catch { /* ignore */ }
}
try {
  Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
} catch { /* ignore */ }
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  if (!globalThis[name]) {
    globalThis[name] = class { observe() {} unobserve() {} disconnect() {} };
    w[name] = globalThis[name];
  }
}

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { Roster, AgentsStrip, ROSTER_RETRY_MS } = await load('src/components/Roster.js');
const { useFleet, clientFor, hostKey } = await load('src/lib/fleet.js');
const { RacClient } = await load('src/lib/ws.js');

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act ?? (await import('react-dom/test-utils')).act;

RacClient.prototype.connect = function connect() {};

const cfg = { host: '127.0.0.1', port: 8765, token: 't'.repeat(32), name: 'studio' };
const key = hostKey(cfg);
const agents = [
  { agent_id: 'hermes', home_chat_id: 'h1', provider: 'claude', account_id: null,
    proactivity: 'normal', quiet_hours: null, paused: false, routines: 2, label: 'Hermes',
    presence: { agent_id: 'hermes', state: 'working', detail: 'Daily check' } },
  { agent_id: 'iris', home_chat_id: 'h2', provider: 'claude', account_id: null,
    proactivity: 'low', quiet_hours: null, paused: false, routines: 1, label: 'Iris',
    presence: { agent_id: 'iris', state: 'idle' } },
];

let listCalls = 0;
let failLeft = 1;
let oldDaemon = false;

useFleet.getState().addHost(cfg);
const client = clientFor(key);
client.call = async (type) => {
  if (type === 'hello') return { host: { name: 'studio' }, catalog: {} };
  if (type === 'chat.list') return { chats: [], groups: [], agent_marks: {}, project_marks: {} };
  if (type === 'host.projects') return { projects: [] };
  if (type === 'host.info') return { name: 'studio' };
  if (type === 'limits.get') return { accounts: {} };
  if (type === 'fleet.list') return { peers: [] };
  if (type === 'agent.looks') return { version: '', looks: [] };
  if (type === 'resident.list') {
    listCalls += 1;
    if (oldDaemon) throw new Error('unknown type: resident.list');
    if (failLeft > 0) {
      failLeft -= 1;
      throw new Error('bad parameter or other API misuse');
    }
    return { residents: agents };
  }
  return {};
};

const root = createRoot(document.getElementById('root'));
try {
  await act(async () => {
    client.setStatus('online');
    await new Promise((r) => setTimeout(r, 40));
  });

  ok('initial connect called resident.list once and recorded the failure',
    listCalls === 1 && !!useFleet.getState().hosts[key]?.residentsError,
    JSON.stringify({ listCalls, err: useFleet.getState().hosts[key]?.residentsError }));

  await act(async () => {
    root.render(React.createElement(Roster, { hostKey: key, selected: null, onOpen() {} }));
  });

  ok('while failed, roster does not claim there are no agents ("Make one")',
    !document.body.textContent.includes('An agent lives here')
    && !document.querySelector('[role="button"][aria-label^="Hermes"]'));

  // Wait for the roster's automatic retry refresh without reloading.
  await act(async () => {
    await new Promise((r) => setTimeout(r, ROSTER_RETRY_MS + 250));
  });

  ok('the roster asks resident.list again on its next refresh', listCalls === 2, `listCalls=${listCalls}`);
  ok('Hermes and Iris fill in on the roster without a reload',
    !!document.querySelector('[role="button"][aria-label^="Hermes"]')
    && !!document.querySelector('[role="button"][aria-label^="Iris"]'),
    document.body.textContent);
  ok('residentsError is cleared once resident.list succeeds',
    useFleet.getState().hosts[key]?.residentsError === null);

  // Foreground wake also heals a failed Dashboard AgentsStrip immediately.
  failLeft = 1;
  await act(async () => {
    useFleet.setState((s) => ({
      hosts: { ...s.hosts, [key]: { ...s.hosts[key], residents: [], residentsError: 'transient', residentsFailedAt: Date.now() } },
    }));
    root.render(React.createElement(AgentsStrip, {}));
  });
  ok('AgentsStrip is empty right after failure', !document.body.textContent.includes('Hermes'));
  failLeft = 0;
  await act(async () => {
    w.dispatchEvent(new w.Event('focus'));
    await new Promise((r) => setTimeout(r, 40));
  });
  ok('focus refresh fills in AgentsStrip without a reload',
    document.body.textContent.includes('Hermes') && document.body.textContent.includes('Iris'));

  // An older daemon that has never heard of resident.list is not marked failed.
  oldDaemon = true;
  await act(async () => {
    await useFleet.getState().refreshResidents(key);
  });
  ok('an older daemon ("unknown type") is not treated as a retryable failure',
    useFleet.getState().hosts[key]?.residentsError === null);
} finally {
  await act(async () => { root.unmount(); });
  useFleet.getState().removeHost(key).catch(() => {});
  rmSync(out, { recursive: true, force: true });
}

if (failures) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log('\nRoster recovery after resident.list failure: all checks passed');
process.exit(0);
