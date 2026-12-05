/** Metered fallback is an explicit, persisted choice on the pool screen. No sockets. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';

const require = createRequire(import.meta.url);
const web = fileURLToPath(new URL('../', import.meta.url));
const parent = join(web, '.test-build');
mkdirSync(parent, { recursive: true });
const out = mkdtempSync(join(parent, 'pool-api-'));
const dom = new JSDOM('<div id="root"></div>', { url: 'http://fixture.invalid/' });
let root;
try {
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });
  await build({ stdin: { contents: "export { Pool } from './src/screens/Pool'; export { useFleet } from './src/lib/fleet';",
    resolveDir: web, loader: 'tsx' }, bundle: true, platform: 'node', format: 'cjs',
    packages: 'external', define: { 'import.meta.env.DEV': 'false' },
    outfile: join(out, 'pool.cjs'), loader: { '.png': 'dataurl', '.css': 'empty' } });
  const React = require('react');
  const { createRoot } = require('react-dom/client');
  const { Pool, useFleet } = require(join(out, 'pool.cjs'));
  let settings = { enabled: false, threshold: 0.9, allow_api_fallback: false };
  const writes = [];
  const hosts = { dummy: { status: 'online', info: { name: 'Dummy computer' } } };
  useFleet.setState({ focus: 'dummy', hosts, order: ['dummy'], call: async (host, type, data) => {
    assert.equal(host, 'dummy');
    assert.ok(['pool.get', 'pool.set'].includes(type));
    if (type === 'pool.set') { writes.push(data); settings = { ...settings, ...data }; }
    return { settings, accounts: [] };
  } });
  root = createRoot(document.getElementById('root'));
  const flush = async () => { await React.act(async () => { await new Promise(r => setTimeout(r, 0)); }); };
  await React.act(async () => { root.render(React.createElement(Pool, { hosts, order: ['dummy'] })); });
  await flush();
  const group = () => document.querySelector('[aria-label="Automatic API-key fallback"]');
  assert.ok(group(), 'The separate billing choice is exposed');
  assert.match(document.body.textContent, /API accounts bill usage separately/);
  assert.equal(group().querySelector('[aria-checked="true"]').textContent.trim(), 'Off');
  const choose = async label => {
    const button = [...group().querySelectorAll('[role="radio"]')].find(e => e.textContent.trim() === label);
    assert.ok(button);
    await React.act(async () => { button.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })); });
    await flush();
  };
  await choose('Allow metered usage');
  assert.deepEqual(writes.at(-1), { allow_api_fallback: true });
  assert.equal(settings.enabled, false, 'The billing choice does not implicitly enable the pool');
  await choose('Off');
  assert.deepEqual(writes.at(-1), { allow_api_fallback: false });
  settings = { enabled: false, threshold: 0.9 };
  await React.act(async () => { root.render(React.createElement(Pool, { key: 'legacy', hosts, order: ['dummy'] })); });
  await flush();
  assert.equal(group(), null, 'An unknown policy is not shown as off');
  assert.match(document.body.textContent, /Update this computer to control automatic API-key fallback/);
  assert.equal(writes.length, 2);
  console.log('Pool API fallback: default off, explicit opt-in and opt-out passed');
} finally {
  if (root) { const React = require('react'); await React.act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
