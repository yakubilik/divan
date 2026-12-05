#!/usr/bin/env node
/** A resident agent's model and effort, picked in its settings sheet.
 *
 *     cd web && npm test
 *
 *  The roster mounted into jsdom with one agent on it. Its sheet opens, the
 *  model picker is changed, and what goes to the computer is asserted: one
 *  `resident.set` naming that model. The fake computer then keeps the new
 *  model and announces `routines.changed`, the way the daemon does; the panel
 *  asks `resident.list` again, and the sheet, closed and opened again, shows
 *  the new model. The effort picker is checked the same way.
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
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── a document ──────────────────────────────────────────────────────────────

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of Object.getOwnPropertyNames(w)) {
  if (name in globalThis) continue;
  try { globalThis[name] = w[name]; } catch { /* not ours */ }
}
for (const name of ['window', 'document', 'location', 'localStorage', 'getComputedStyle',
                    'requestAnimationFrame', 'cancelAnimationFrame', 'Node', 'Element', 'HTMLElement',
                    'Event', 'KeyboardEvent', 'MouseEvent']) {
  try { globalThis[name] = w[name]; } catch { /* as above */ }
}
try { Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true }); } catch { /* fine */ }
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.WebSocket = class { constructor() { throw new Error('Network forbidden in this test'); } };

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { Roster } = await load('src/components/Roster.js');
const { useFleet, clientFor, hostKey } = await load('src/lib/fleet.js');
const { RacClient } = await load('src/lib/ws.js');
RacClient.prototype.connect = function () {};
const { host: fixtureHost } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

const AGENT = 'user:health-coach';
let row = { agent_id: AGENT, home_chat_id: 'c1', provider: 'claude', account_id: null,
  model: 'claude-sonnet-5', effort: 'low', proactivity: 'normal', quiet_hours: null, paused: false,
  routines: 1, label: 'Health coach', character: 'doctor', presence: { agent_id: AGENT, state: 'idle' } };
const host = { ...fixtureHost(), residents: [row] };
const HOST = hostKey(host.cfg);
useFleet.getState().addHost(host.cfg);
useFleet.setState({ hosts: { [HOST]: host }, order: [HOST], focus: HOST, ready: true });
const client = clientFor(HOST);
const asked = [];
client.call = async (type, data = {}) => {
  asked.push({ type, data });
  if (type === 'resident.set') {
    row = { ...row, ...('model' in data ? { model: data.model } : {}), ...('effort' in data ? { effort: data.effort } : {}) };
    for (const l of client.listeners) l({ event: 'routines.changed', seq: null, chat_id: null, data: { agent_id: AGENT } });
    return { resident: row };
  }
  if (type === 'resident.list') return { residents: [row] };
  if (type === 'routine.list') return { routines: [], runs: [] };
  return {};
};

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act;
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
const doc = w.document;
const root = createRoot(doc.getElementById('root'));
const openSheet = async () => {
  const card = doc.querySelector(`[aria-label^="Health coach"]`);
  await act(async () => { card.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'i', bubbles: true })); });
  await settle();
};
const pick = async (label, value) => {
  const sel = doc.querySelector(`select[aria-label="${label}"]`);
  const set = Object.getOwnPropertyDescriptor(w.HTMLSelectElement.prototype, 'value').set;
  await act(async () => { set.call(sel, value); sel.dispatchEvent(new w.Event('change', { bubbles: true })); });
  await settle();
};
const shown = (label) => doc.querySelector(`select[aria-label="${label}"]`)?.value;

try {
  console.log('── model picker');
  await act(async () => { root.render(React.createElement(Roster, { hostKey: HOST, selected: null, onOpen: () => {} })); });
  await openSheet();
  ok('the sheet shows the current model and effort', shown('Model') === 'claude-sonnet-5' && shown('Effort') === 'low',
    `${shown('Model')} / ${shown('Effort')}`);
  await pick('Model', 'claude-opus-5');
  const sets = asked.filter((a) => a.type === 'resident.set');
  ok('choosing a model sends resident.set with it', sets.length === 1
    && sets[0].data.agent_id === AGENT && sets[0].data.model === 'claude-opus-5', JSON.stringify(sets));
  ok('the roster is asked again after the change', asked.some((a) => a.type === 'resident.list'));
  await pick('Effort', 'high');
  const last = asked.filter((a) => a.type === 'resident.set').at(-1);
  ok('choosing an effort sends it with the model', last.data.model === 'claude-opus-5' && last.data.effort === 'high',
    JSON.stringify(last));

  console.log('── after reload');
  await act(async () => { root.unmount(); });
  useFleet.setState((s) => ({ hosts: { [HOST]: { ...s.hosts[HOST], residents: [] } } }));
  const fresh = createRoot(doc.getElementById('root'));
  useFleet.setState((s) => ({ hosts: { [HOST]: { ...s.hosts[HOST], residents: [row] } } }));
  await act(async () => { fresh.render(React.createElement(Roster, { hostKey: HOST, selected: null, onOpen: () => {} })); });
  await openSheet();
  ok('the sheet shows the new model and effort', shown('Model') === 'claude-opus-5' && shown('Effort') === 'high',
    `${shown('Model')} / ${shown('Effort')}`);
  await act(async () => { fresh.unmount(); });
} finally {
  rmSync(out, { recursive: true, force: true });
}

if (failures) { console.error(`\n${failures} failure(s)`); process.exit(1); }
console.log('\nall passed');
process.exit(0);
