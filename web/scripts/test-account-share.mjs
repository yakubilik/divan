#!/usr/bin/env node
/** Settings › Accounts on a shared Mac: who has a sign-in, and the admin's
 *  Share / Stop sharing; and the token sign-in as the first way to sign in.
 *
 *     cd web && npm test
 *
 *  `Preferences` mounted into jsdom on one computer whose `call` is a stand-in,
 *  the way `test-accounts-refetch.mjs` mounts the whole panel. Checked: a
 *  shared sign-in says with whom to anybody, but only an `account.list` that
 *  carries `sharing` (the admin's, on the admin's daemon) offers Share and Stop
 *  sharing; Share asks first, sends `account.share`, and says whom it did not
 *  work for; and the token method, first in the computer's list, starts with
 *  the address only when one is typed.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'account-share');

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
  '--outDir', '.test-build/account-share', '--rootDir', '.',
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
process.on('unhandledRejection', () => {});

// ── one computer ────────────────────────────────────────────────────────────

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { Preferences } = await load('src/screens/Preferences.js');
const { useFleet } = await load('src/lib/fleet.js');
const { setThemeChoice } = await load('src/lib/theme.js');
const { host: fixtureHost } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

const accounts = () => [
  { id: 'default-claude', provider: 'claude', label: "This computer's account", logged_in: true,
    detail: 'Claude Code', is_default: true },
  { id: 'claude-0a0b0c', provider: 'claude', label: 'Work', logged_in: true, detail: 'subscription',
    is_default: false, has_key: true, shared_with: ['ann', 'bob'] },
  { id: 'claude-1a1b1c', provider: 'claude', label: 'Spare', logged_in: true, detail: 'spare@example.com',
    is_default: false, shared_with: [] },
  { id: 'claude-2a2b2c', provider: 'claude', label: 'Old', logged_in: false, detail: '', is_default: false },
];
const METHODS = [
  { id: 'token', wants_email: true, needs_code: true },
  { id: 'subscription', wants_email: true, needs_code: true },
  { id: 'api_key', needs_key: true },
];

const asked = [];
/** What `account.list` says about sharing: absent unless the admin asks. */
let sharing = null;
let failed = {};
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act ?? (await import('react-dom/test-utils')).act;
const seed = (store, patch) => { Object.assign(store.getInitialState(), patch); store.setState(patch); };
const h = fixtureHost();
seed(useFleet, {
  hosts: { studio: { ...h, accounts: [], loading: {} } },
  order: ['studio'], focus: 'studio', ready: true,
  call: async (key, type, data) => {
    asked.push({ key, type, data });
    if (type === 'account.list') return { accounts: accounts(), ...(sharing ? { sharing } : {}) };
    if (type === 'tool.status') {
      return { tools: [{ provider: 'claude', version: '2.1.334', path: '/x/claude', login_methods: METHODS }], npm: true };
    }
    if (type === 'account.share' || type === 'account.unshare') {
      return { account: accounts().find((a) => a.id === data.account_id), failed };
    }
    if (type === 'account.login') return { started: true, provider: 'claude', needs_code: true };
    return {};
  },
});
setThemeChoice('dark');

const doc = w.document;
const tick = (ms = 0) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const settle = async () => { for (let i = 0; i < 6; i++) await tick(10); };
const click = async (el) => {
  await act(async () => {
    el.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  });
};
const text = () => (doc.body.textContent ?? '').replace(/\s+/g, ' ');
const card = (label) => [...doc.querySelectorAll('.dv-acct')]
  .find((el) => el.querySelector('.dv-acct-who')?.textContent?.includes(label)) ?? null;
const button = (scope, label) => [...(scope?.querySelectorAll('button') ?? [])]
  .find((b) => (b.textContent ?? '').trim() === label) ?? null;
const sent = (type) => asked.filter((a) => a.type === type);

let root = createRoot(doc.getElementById('root'));
const mount = async () => {
  await act(async () => { root.render(React.createElement(Preferences, { section: 'accounts' })); });
  await settle();
};
const remount = async () => {
  await act(async () => { root.unmount(); });
  root = createRoot(doc.getElementById('root'));
  await mount();
};

group('anybody: who has a sign-in, and nothing to share it with');
await mount();
ok('a shared sign-in says with whom', /Shared with ann, bob/.test(card('Work')?.textContent ?? ''),
  card('Work')?.textContent);
ok('one shared with nobody says nothing about it', !/Shared/.test(card('Spare')?.textContent ?? ''));
ok('no Share or Stop sharing without `sharing` in the list',
  !button(doc.body, 'Share') && !button(doc.body, 'Stop sharing'), text().slice(0, 400));

group('the admin on a shared Mac');
sharing = { people: ['ann', 'bob', 'carl'] };
await remount();
ok('Share on a signed-in account that was added', !!button(card('Spare'), 'Share') && !!button(card('Work'), 'Share'));
ok('…not on the computer’s own, nor on one signed out',
  !button(card("This computer"), 'Share') && !button(card('Old'), 'Share'));
ok('Stop sharing only where somebody has it',
  !!button(card('Work'), 'Stop sharing') && !button(card('Spare'), 'Stop sharing'));

await click(button(card('Spare'), 'Share'));
await settle();
ok('Share asks first, naming who gets it', sent('account.share').length === 0
  && /Share Spare\?/.test(text()) && /ann, bob, carl get this sign-in/.test(text()), text().slice(0, 600));
failed = { carl: 'their Divan is stopped' };
const confirm = [...doc.querySelectorAll('button')].filter((b) => (b.textContent ?? '').trim() === 'Share').pop();
await click(confirm);
await settle();
ok('…then sends account.share for that account', sent('account.share').length === 1
  && sent('account.share')[0].data.account_id === 'claude-1a1b1c', JSON.stringify(sent('account.share')));
ok('…and says whom it did not work for, and why', /It did not work for carl \(their Divan is stopped\)/.test(text()),
  text().slice(0, 600));

failed = {};
await click(button(card('Work'), 'Stop sharing'));
await settle();
ok('Stop sharing sends account.unshare at once', sent('account.unshare').length === 1
  && sent('account.unshare')[0].data.account_id === 'claude-0a0b0c');

sharing = { people: ['ann', 'bob'] };
await remount();
ok('shared with all of the Mac’s people is "everyone"', /Shared with everyone/.test(card('Work')?.textContent ?? ''),
  card('Work')?.textContent);

group('the token sign-in comes first, the address optional');
await click(button(card('Old'), 'Sign in'));
await settle();
ok('the sheet opens on the token method', /Claude token \(1 year\)/.test(text())
  && /lasts a year instead of 30 days/.test(text()), text().slice(0, 600));
ok('…saying what the address is for', /Optional\. With it, that computer signs in/.test(text()));
await click(button(doc.body, 'Start'));
await settle();
const first = sent('account.login').at(-1)?.data;
ok('without an address it starts with none', first?.method === 'token' && !('email' in first),
  JSON.stringify(first));
ok('…and asks for the code the page shows', /Paste the code the page shows at the end/.test(text()));

await click(button(doc.body, 'Cancel'));
await settle();
await click(button(card('Old'), 'Sign in'));
await settle();
const field = doc.querySelector('input[placeholder="you@example.com"]');
await act(async () => {
  Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set.call(field, 'old@example.com');
  field.dispatchEvent(new w.Event('input', { bubbles: true }));
});
await click(button(doc.body, 'Start'));
await settle();
const second = sent('account.login').at(-1)?.data;
ok('with one it goes along, and that computer is asked to sign in by mail',
  second?.method === 'token' && second?.email === 'old@example.com'
  && /Asking Claude to email old@example\.com/.test(text()), `${JSON.stringify(second)} ${text().slice(0, 400)}`);

await act(async () => { root.unmount(); });
rmSync(out, { recursive: true, force: true });
if (failures) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log('\nSharing a sign-in, and the token method: all checks passed');
process.exit(0);
