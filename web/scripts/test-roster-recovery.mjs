#!/usr/bin/env node
/** A failed `resident.list` does not leave the web roster empty for good:
 *  it retries on its next refresh and draws the agents without a reload.
 *
 *     cd web && node scripts/test-roster-recovery.mjs
 */
import { rmSync } from 'node:fs';
import { build, page } from './mount-panel.mjs';

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

const { out, load } = build('roster-recovery-unit', ['src/components/Roster.tsx', 'src/vite-env.d.ts']);
const { dom, w } = await page();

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
