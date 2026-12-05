/** Peer frames use the gateway's routes; direct board passes remain supported. */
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
const out = mkdtempSync(join(web, '.test-build', 'peer-frames-'));
const dom = new JSDOM('<div id="root"></div>', { url: 'http://gateway.invalid:8790/' });
let root;
try {
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    location: dom.window.location, localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });
  await build({ stdin: { contents: "export { OfficeFrame } from './src/screens/Office'; export { PlaneFrame } from './src/screens/Plane'; export { useFleet } from './src/lib/fleet';",
    resolveDir: web, loader: 'tsx' }, bundle: true, platform: 'node', format: 'cjs', packages: 'external',
    define: { 'import.meta.env.DEV': 'false' }, outfile: join(out, 'frames.cjs'),
    loader: { '.png': 'dataurl', '.css': 'empty' } });
  const React = require('react');
  const { createRoot } = require('react-dom/client');
  const { OfficeFrame, PlaneFrame, useFleet } = require(join(out, 'frames.cjs'));
  const cfg = { host: 'gateway.invalid', port: 8790, token: 'dummy-browser', via: 'desk', name: 'Desk' };
  const hosts = { desk: { cfg, status: 'online', info: { name: 'Desk' } } };
  useFleet.setState({ focus: 'desk', hosts, order: ['desk'], allHosts: false });
  root = createRoot(document.getElementById('root'));
  await React.act(async () => root.render(React.createElement(OfficeFrame, { onOpen() {} })));
  assert.match(document.querySelector('iframe').src, /^http:\/\/gateway.invalid:8790\/peer\/desk\/office\/\?/);
  assert.equal(new URL(document.querySelector('iframe').src).searchParams.get('token'), 'dummy-browser');
  let param = 'divan_peer_pass';
  let base = 'http://gateway.invalid:8791';
  let forward = true;
  let status = 200;
  let passPath = '/peer/desk/plane/pass';
  globalThis.fetch = async (url, options) => {
    assert.equal(url, 'http://gateway.invalid:8790' + passPath);
    assert.equal(options.headers.Authorization, 'Bearer dummy-browser');
    return { ok: status === 200, status, json: async () => ({ base, upstream: 'http://private-plane.invalid',
      ticket: 'dummy-ticket', ...(param ? { ticket_param: param } : {}),
      ...(forward === undefined ? {} : { forward }) }) };
  };
  const draw = async (key, page = 'http://private-plane.invalid/workspace/projects/') => React.act(async () => root.render(React.createElement(PlaneFrame,
    { key, hostKey: 'desk', url: page })));
  await draw('peer');
  let src = new URL(document.querySelector('iframe').src);
  assert.equal(src.origin, base);
  assert.equal(src.pathname, '/workspace/projects/');
  assert.equal(src.searchParams.get('divan_peer_pass'), 'dummy-ticket');
  status = 404;
  await draw('old-gateway');
  assert.equal(document.querySelector('iframe'), null);
  assert.match(document.body.textContent, /This gateway cannot show another computer's board/);
  status = 200;
  forward = undefined;
  await draw('peer-without-forwarding-capability');
  assert.equal(document.querySelector('iframe'), null);
  assert.match(document.body.textContent, /Open in Plane/);
  param = undefined;
  forward = undefined;
  passPath = '/plane/pass';
  await React.act(async () => useFleet.setState({ hosts: {
    desk: { ...hosts.desk, cfg: { ...cfg, via: undefined } },
  } }));
  await draw('direct');
  src = new URL(document.querySelector('iframe').src);
  assert.equal(src.searchParams.get('divan_pass'), 'dummy-ticket');
  forward = false;
  passPath = '/peer/desk/plane/pass';
  await React.act(async () => useFleet.setState({ hosts }));
  await draw('unsupported-forwarding');
  assert.equal(document.querySelector('iframe'), null);
  assert.match(document.body.textContent, /Open in Plane/);
  let opened;
  dom.window.open = (...args) => { opened = args; };
  await React.act(async () => [...document.querySelectorAll('button')]
    .find(button => button.textContent.includes('Open in Plane')).click());
  assert.deepEqual(opened, ['http://private-plane.invalid/workspace/projects/', '_blank', 'noopener']);
  forward = true;
  base = '';
  await draw('no-gateway');
  assert.equal(document.querySelector('iframe'), null);
  assert.match(document.body.textContent, /Open in Plane/);
  await draw('loopback-peer', 'http://127.0.0.1:8080/workspace/projects/');
  assert.equal(document.querySelector('iframe'), null);
  assert(![...document.querySelectorAll('button')].some(button => button.textContent.includes('Open in Plane')));
  assert.match(document.body.textContent, /Update the gateway and the computer hosting this board/);
  console.log('Office peer URL, Plane peer/direct tickets and external-link fallback passed');
} finally {
  if (root) { const React = require('react'); await React.act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
