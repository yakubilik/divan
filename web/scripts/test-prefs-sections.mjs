#!/usr/bin/env node
/** Settings in three sections: General, Computers and Accounts (settings
 *  redesign, 8 Dec 2026).
 *
 *     cd web && npm test
 *
 *  `Preferences` mounted into jsdom over two computers whose `call` is a
 *  stand-in, the way `test-account-share.mjs` mounts it. Checked: the side menu
 *  has exactly the three sections and the seven old ids land on the one that
 *  holds them; General draws the new-chat defaults beside this browser, and a
 *  model picked there is the same `usePrefs` defaults update the old New chat
 *  defaults section made; Computers is one card a computer with Screen and Use
 *  this machine, the managed one carrying its folder, archive, roots, tools
 *  (with Install for a missing one), paired devices and one mono line; and
 *  Accounts keeps its sign-ins with the pool and moving a sign-in under `more`
 *  and the plan line beside the title. Reload and Back are `test-nav.mjs`'s.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'prefs-sections');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
function group(name) { console.log(`── ${name}`); }

// ── build ───────────────────────────────────────────────────────────────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/screens/Preferences.tsx', 'src/vite-env.d.ts',
  '--outDir', '.test-build/prefs-sections', '--rootDir', '.',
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
process.on('unhandledRejection', () => {});

// ── two computers ───────────────────────────────────────────────────────────

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { Preferences, sectionOf } = await load('src/screens/Preferences.js');
const { useFleet } = await load('src/lib/fleet.js');
const { usePrefs } = await load('src/lib/prefs.js');
const { setThemeChoice } = await load('src/lib/theme.js');
const { host: fixtureHost, NOW } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

const asked = [];
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act ?? (await import('react-dom/test-utils')).act;
const seed = (store, patch) => { Object.assign(store.getInitialState(), patch); store.setState(patch); };
const h = fixtureHost();
const studio = { ...h, info: { ...h.info, connected_devices: 3 },
  catalog: { ...h.catalog, codex: { models: [{ id: 'gpt-5', label: 'GPT-5' }], efforts: [], perm_modes: [] } } };
const cinema = { ...fixtureHost(), cfg: { ...h.cfg, host: '10.0.0.9', port: 8790, name: 'cinema' },
  info: { ...h.info, name: 'Cinema PC', os: 'Windows', os_version: '11', active_sessions: 0 } };
seed(useFleet, {
  hosts: { studio, cinema }, order: ['studio', 'cinema'], focus: 'studio', ready: true,
  call: async (key, type, data) => {
    asked.push({ key, type, data });
    if (type === 'account.list') return { accounts: h.accounts };
    if (type === 'chat.autoarchive') return { hours: data?.hours ?? 168 };
    if (type === 'tool.status') {
      return { tools: [{ provider: 'claude', version: '1.2.3' }, { provider: 'codex', version: null },
                       { provider: 'gemini', version: '0.4.0' }], npm: true };
    }
    if (type === 'tool.install') return { provider: data.provider, version: '9.9.9' };
    if (type === 'agent.list') return { agents: [] };
    return {};
  },
});
setThemeChoice('dark');

const doc = w.document;
const tick = (ms = 0) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const settle = async () => { for (let i = 0; i < 6; i++) await tick(10); };
const click = async (el) => {
  await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); });
};
const pick = async (sel, value) => {
  await act(async () => {
    sel.value = value;
    sel.dispatchEvent(new w.Event('change', { bubbles: true }));
  });
};
const text = (el = doc.body) => (el?.textContent ?? '').replace(/\s+/g, ' ');
const button = (scope, label) => [...(scope?.querySelectorAll('button') ?? [])]
  .find((b) => (b.textContent ?? '').trim() === label) ?? null;
const select = (label) => doc.querySelector(`select[aria-label="${label}"]`);
const sent = (type) => asked.filter((a) => a.type === type);

let root = createRoot(doc.getElementById('root'));
const mount = async (props) => {
  await act(async () => { root.unmount(); });
  root = createRoot(doc.getElementById('root'));
  await act(async () => { root.render(React.createElement(Preferences, props)); });
  await settle();
};

group('the side menu: three sections, and every old id lands on the one that holds it');
await mount({});
const rail = [...doc.querySelectorAll('nav button')].map((b) => b.textContent.trim());
ok('exactly General, Computers and Accounts', JSON.stringify(rail) === '["General","Computers","Accounts"]', JSON.stringify(rail));
ok('…and it opens on General', doc.querySelector('nav [aria-current="page"]')?.textContent.trim() === 'General');
const FOLD = { defaults: 'general', appearance: 'general', hosts: 'computers', tools: 'computers',
  security: 'computers', about: 'computers', general: 'general', computers: 'computers', accounts: 'accounts' };
ok('sectionOf maps the seven old ids and the three new ones',
  Object.entries(FOLD).every(([id, to]) => sectionOf(id) === to) && sectionOf(null) === 'general' && sectionOf('nope') === 'general');
for (const [old, to] of Object.entries({ tools: 'Computers', appearance: 'General', about: 'Computers' })) {
  await mount({ section: old });
  ok(`section ${old} opens ${to}`, doc.querySelector('nav [aria-current="page"]')?.textContent.trim() === to);
}

group('General: the new-chat defaults beside this browser');
await mount({ section: 'general' });
ok('new chats start with: tool, account, model, effort, permissions, agent',
  ['new chats start with', 'Tool', 'Account', 'Model', 'Effort', 'Permissions', 'Agent'].every((x) => text().includes(x)),
  text().slice(0, 400));
ok('…beside this browser: theme, language, dictation',
  ['This browser', 'Theme', 'Language', 'Dictation language'].every((x) => text().includes(x)));
ok('…in two columns', doc.querySelectorAll('.dv-prefs-cols > .dv-prefs-col').length === 2);
// What the old New chat defaults section did with a model: the same call on
// the same store, made here by hand on a copy to compare against.
const before = JSON.stringify(usePrefs.getState().defaults);
await act(async () => { usePrefs.getState().setProviderDefaults('studio', 'claude', { model: 'claude-sonnet-5' }); });
const expected = JSON.stringify(usePrefs.getState().defaults);
await act(async () => { usePrefs.setState({ defaults: JSON.parse(before) }); });
await settle();
ok('the model select offers the computer’s models', [...(select('Model')?.options ?? [])].map((o) => o.value).join() === 'claude-opus-5,claude-sonnet-5');
await pick(select('Model'), 'claude-sonnet-5');
await settle();
ok('changing the model sends the same defaults update the old section sent',
  JSON.stringify(usePrefs.getState().defaults) === expected
  && usePrefs.getState().defaults.studio?.byProvider?.claude?.model === 'claude-sonnet-5'
  && JSON.parse(w.localStorage.getItem('rac.defaults') ?? '{}').studio?.byProvider?.claude?.model === 'claude-sonnet-5',
  `${JSON.stringify(usePrefs.getState().defaults)} vs ${expected}`);
ok('…and the select now says it', select('Model')?.value === 'claude-sonnet-5');

group('Computers: a card a computer');
const opened = [];
await mount({ section: 'computers', onScreen: (k) => opened.push(k) });
const cards = [...doc.querySelectorAll('[data-computer]')];
ok('one card for each of the two computers', cards.length === 2
  && cards[0].getAttribute('data-computer') === 'studio' && cards[1].getAttribute('data-computer') === 'cinema');
ok('the one in hand says this one and has Screen; the other has Use this machine and Screen',
  text(cards[0]).includes('this one') && !!button(cards[0], 'Screen') && !button(cards[0], 'Use this machine')
  && !!button(cards[1], 'Use this machine') && !!button(cards[1], 'Screen'));
const card = cards[0].parentElement;
ok('default folder, archive idle chats, agents may open, installed, paired devices',
  ['Default folder', 'Archive idle chats', 'Agents may open', '~/projects', 'Installed', 'Claude', 'Gemini', 'Paired devices']
    .every((x) => text(card).includes(x)) && /Paired devices\s*3/.test(text(card)), text(card));
ok('…the archive answer is the computer’s', select('Archive idle chats')?.value === '168'
  && sent('chat.autoarchive').some((a) => a.key === 'studio' && a.data && !('hours' in a.data)));
await pick(select('Archive idle chats'), '24');
await settle();
ok('…and changing it sets it there', sent('chat.autoarchive').some((a) => a.data?.hours === 24) && select('Archive idle chats')?.value === '24');
const facts = [...card.querySelectorAll('div')].find((d) => /daemon/.test(d.textContent ?? '') && d.children.length === 0);
ok('one mono line of OS, daemon version, uptime and running count',
  /^darwin 15\.1 · daemon 0\.9\.0 · up .+ · 2 running$/.test(facts?.textContent ?? '')
  && /mono|monospace/i.test(facts?.getAttribute('style') ?? ''), facts?.textContent);
ok('…and the other computer’s line is under its name', /Windows 11 · daemon 0\.9\.0 · up .+ · idle/.test(text(cards[1])));
const installBtn = button(card, 'Install Codex');
ok('a missing tool has its Install', !!installBtn);
await click(installBtn);
await settle();
ok('…which installs it on that computer', sent('tool.install').some((a) => a.key === 'studio' && a.data.provider === 'codex'));
await click(button(cards[1], 'Screen'));
ok('Screen opens that computer’s screen', JSON.stringify(opened) === '["cinema"]', JSON.stringify(opened));
await click(button(cards[1], 'Use this machine'));
await settle();
ok('Use this machine puts that computer in hand', useFleet.getState().focus === 'cinema');
await act(async () => { useFleet.getState().setFocus('studio'); });

group('Accounts: the sign-ins, more, and the plan line');
await mount({ section: 'accounts', now: NOW });
const plan = doc.querySelector('[data-plan]');
ok('the plan left is one line beside the title', /^Claude plan: \d+% left( · resets in .+)?$/.test(plan?.textContent ?? '')
  && plan?.closest('h1, [role="heading"], div')?.textContent.includes('Accounts'), plan?.textContent);
ok('the account cards are kept, by tool, each with an Add row',
  doc.querySelectorAll('.dv-acct').length === 3 && text().includes('Add Claude account') && text().includes('Add Codex account'));
const moreRows = [...doc.querySelectorAll('button, [role="button"]')].filter((b) => /Account pool|Move a sign-in from another computer/.test(b.textContent ?? ''));
const shared = moreRows.length === 2 && moreRows[0].parentElement === moreRows[1].parentElement;
ok('Account pool and Move a sign-in from another computer are one group under more',
  shared && /more/.test(moreRows[0].parentElement?.parentElement?.textContent ?? ''), moreRows.map((b) => b.textContent).join(' | '));
await click(moreRows.find((b) => /Move a sign-in/.test(b.textContent)));
ok('…moving one says it goes through the phone app', /Divan phone app/.test(text()));
await click(button(doc.body, 'Close'));
await click(moreRows.find((b) => /Account pool/.test(b.textContent)));
await settle();
ok('…and the pool opens', /When a sign-in runs out/.test(text()));

await act(async () => { root.unmount(); });
console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
