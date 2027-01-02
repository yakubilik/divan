/** Pool reads and writes belong to one connected computer, including late replies. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';

const require = createRequire(import.meta.url);
const web = fileURLToPath(new URL('../', import.meta.url));
mkdirSync(join(web, '.test-build'), { recursive: true });
const out = mkdtempSync(join(web, '.test-build', 'pool-host-'));
const dom = new JSDOM('<div id="root"></div>', { url: 'http://fixture.invalid/' });
let root;
try {
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });
  await build({ stdin: { contents: "export { Pool } from './src/screens/Pool'; export { useFleet } from './src/lib/fleet'; export { locale } from './src/lib/i18n';",
    resolveDir: web, loader: 'tsx' }, bundle: true, platform: 'node', format: 'cjs', packages: 'external',
    define: { 'import.meta.env.DEV': 'false' }, outfile: join(out, 'pool.cjs'),
    loader: { '.png': 'dataurl', '.css': 'empty' } });
  const React = require('react');
  const { createRoot } = require('react-dom/client');
  const { Pool, useFleet, locale: uiLocale } = require(join(out, 'pool.cjs'));
  const pending = [];
  let hosts = { a: { status: 'online', info: { name: 'Computer A' } },
    b: { status: 'offline', info: { name: 'Computer B' } } };
  useFleet.setState({ focus: 'a', hosts, order: ['a', 'b'], call: (host, type, data) =>
    new Promise((resolve, reject) => pending.push({ host, type, data, resolve, reject })) });
  root = createRoot(document.getElementById('root'));
  const draw = async (focus) => React.act(async () => {
    useFleet.setState({ focus, hosts });
    root.render(React.createElement(Pool, { hostKey: focus, slot: hosts[focus] }));
  });
  const answer = async (request, view) => React.act(async () => request.resolve(view));
  const view = (threshold, label) => ({ settings: { enabled: true, threshold,
    thresholds: { five_hour: 0.95, seven_day: 0.975 } }, accounts: [{ blocked: true, label }] });
  const selected = () => document.querySelector('[aria-label="General threshold"] [aria-checked="true"]')?.textContent;
  await draw('a');
  assert.equal(pending[0].host, 'a');
  assert.equal(document.querySelectorAll('[role="radio"]').length, 0, 'No edits before the first answer');
  await answer(pending[0], view(0.99, 'Account A'));
  assert.equal(selected(), '99%');
  assert.match(document.body.textContent, /five hour override: 95%/);
  assert.match(document.body.textContent, /seven day override: 97.5%/);
  const button = [...document.querySelectorAll('[aria-label="General threshold"] button')]
    .find(el => el.textContent === '80%');
  await React.act(async () => { button.click(); button.click(); });
  assert.equal(pending.length, 2, 'Only one update can be in flight');
  assert.deepEqual(pending[1].data, { threshold: 0.8 }, 'General edit preserves window overrides');
  assert.ok(document.querySelector('fieldset').disabled);
  await draw('b');
  assert.doesNotMatch(document.body.textContent, /Account A|99%/);
  assert.equal(document.querySelectorAll('[role="radio"]').length, 0, 'Offline computer has no stale controls');
  await answer(pending[1], view(0.8, 'Account A'));
  assert.doesNotMatch(document.body.textContent, /Account A|80%/);
  hosts = { ...hosts, b: { ...hosts.b, status: 'online', lastOnline: 1 } };
  await draw('b');
  assert.equal(pending[2].host, 'b');
  await answer(pending[2], view(0.875, 'Account B'));
  assert.equal(selected(), '87.5%', 'Non-preset thresholds remain selected accurately');
  hosts = { ...hosts, b: { ...hosts.b, lastOnline: 2 } };
  await draw('b');
  assert.equal(document.querySelectorAll('[role="radio"]').length, 0, 'Reconnect waits for fresh settings');
  await draw('a');
  await answer(pending[3], view(0.875, 'Account B'));
  assert.doesNotMatch(document.body.textContent, /Account B/);
  await answer(pending[4], view(0.99, 'Account A'));
  assert.equal(selected(), '99%');
  // A sign-in kept out by a weekly window says the day it comes back.
  const back = new Date(); back.setDate(back.getDate() + 3); back.setHours(14, 0, 0, 0);
  hosts = { ...hosts, a: { ...hosts.a, lastOnline: 3 } };
  await draw('a');
  await answer(pending.at(-1), { ...view(0.99, 'Account A'),
    accounts: [{ blocked: true, label: 'Account A', until: Math.floor(back.getTime() / 1000) }] });
  const day = back.toLocaleDateString(uiLocale(), { weekday: 'short' });
  const clock = back.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' });
  assert.ok(document.body.textContent.includes(`Account A is out until ${day} ${clock}`),
    'the day is named, not the clock alone');
  console.log('Pool host ownership, reconnects, late reads/writes and actual thresholds passed');
} finally {
  if (root) { const React = require('react'); await React.act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
