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
const { Roster } = await load('src/components/Roster.js');
const { useFleet } = await load('src/lib/fleet.js');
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

await act(async () => { root.unmount(); });
rmSync(out, { recursive: true, force: true });
if (failures) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log('\nRoster model and effort: all checks passed');
process.exit(0);
