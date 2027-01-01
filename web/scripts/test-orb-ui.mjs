#!/usr/bin/env node
/** The panel's Thinking orbs in a real browser: under reduced motion every orb
 *  holds one still frame, without it every orb moves, and flipping the panel's
 *  theme redraws a live orb in the other theme's ink — the same pixels a page
 *  opened in that theme draws. The page is `scripts/orbs-harness.tsx`: the nine
 *  states at both sizes through the panel's own `AgentOrb`.
 *
 *     CHROME=/path/to/chrome node scripts/test-orb-ui.mjs */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { panelFonts } from './panel-fonts.mjs';

/** Read once: the page is answered afresh for every request. */
const fonts = panelFonts();

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const build = join(web, '.test-build', 'orb-ui');
const chrome = [
  process.env.CHROME, '/opt/browsers/chrome-bin',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

rmSync(build, { recursive: true, force: true });
mkdirSync(build, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'esbuild'), [
  'scripts/orbs-harness.tsx', '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(build, 'harness.js')}`, '--define:process.env.NODE_ENV="production"',
  '--define:import.meta.env.DEV=false', '--loader:.png=dataurl', '--log-level=warning',
], { cwd: web, stdio: 'inherit' });

const server = createServer((req, res) => {
  const path = (req.url ?? '/').split('?')[0];
  if (path === '/harness.js' || path === '/harness.css') {
    res.writeHead(200, { 'content-type': path.endsWith('.js') ? 'text/javascript' : 'text/css' });
    res.end(existsSync(join(build, path)) ? readFileSync(join(build, path)) : '');
  } else {
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end('<!doctype html><html lang="en"><head><meta charset="utf-8"><link rel="stylesheet" href="/harness.css">' + fonts
      + '<style>html,body{margin:0}</style></head><body><div id="root"></div><script src="/harness.js"></script></body></html>');
  }
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const local = `http://127.0.0.1:${server.address().port}`;

const browser = spawn(chrome, ['--headless=new', '--use-mock-keychain', '--disable-gpu', '--no-first-run', '--remote-debugging-port=0',
  `--user-data-dir=${join(build, 'profile')}`, 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
const endpoint = await new Promise((done) => {
  let buf = '';
  browser.stderr.on('data', (d) => { buf += d; const m = buf.match(/ws:\/\/[^\s]+/); if (m) done(m[0]); });
});
const ws = new WebSocket(endpoint);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const waiting = new Map();
ws.onmessage = (e) => { const m = JSON.parse(e.data); const w = waiting.get(m.id); if (w) { waiting.delete(m.id); w(m.result); } };
const cdp = (method, params = {}, sessionId) => new Promise((done) => {
  const n = ++id; waiting.set(n, done); ws.send(JSON.stringify({ id: n, method, params, sessionId }));
});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function open(theme, reduced) {
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  const p = (m, q) => cdp(m, q, sessionId);
  await p('Page.enable');
  await p('Runtime.enable');
  // Tall enough for the whole grid: the library pauses an orb out of view.
  await p('Emulation.setDeviceMetricsOverride', { width: 800, height: 1000, deviceScaleFactor: 2, mobile: false });
  await p('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: reduced ? 'reduce' : 'no-preference' }] });
  await p('Page.navigate', { url: `${local}/?theme=${theme}` });
  await sleep(1200);
  const run = async (expression) => (await p('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.value;
  return { run, close: () => cdp('Target.closeTarget', { targetId }) };
}

let failed = 0;
let passed = 0;
const check = (ok, what) => { if (ok) passed++; else { failed++; console.error(`FAIL ${what}`); } };
const ours = (all) => Object.fromEntries(Object.entries(all).filter(([k]) => k.startsWith('ours:')));

try {
  for (const theme of ['dark', 'light']) {
    const still = await open(theme, true);
    const a = ours(await still.run('window.orbs()'));
    await sleep(700);
    const b = ours(await still.run('window.orbs()'));
    check(Object.keys(a).length === 18, `${theme}: 18 orbs drawn under reduced motion (${Object.keys(a).length})`);
    for (const k of Object.keys(a)) check(a[k] === b[k], `${theme}: ${k} holds still under reduced motion`);
    await still.close();

    const live = await open(theme, false);
    const c = ours(await live.run('window.orbs()'));
    await sleep(700);
    const d = ours(await live.run('window.orbs()'));
    for (const k of Object.keys(c)) check(c[k] !== d[k], `${theme}: ${k} moves without reduced motion`);
    await live.close();
  }

  // The theme switch under a live page: still frames, so the pixels can be held
  // against a page opened in the other theme from the start.
  const dark = await open('dark', true);
  const before = ours(await dark.run('window.orbs()'));
  await dark.run("window.setTheme('light')");
  await sleep(500);
  const after = ours(await dark.run('window.orbs()'));
  await dark.close();
  const light = await open('light', true);
  const fresh = ours(await light.run('window.orbs()'));
  await light.close();
  for (const k of Object.keys(before)) {
    check(before[k] !== after[k], `${k} redraws when the panel turns light`);
    check(after[k] === fresh[k], `${k} after the switch is the light page's frame`);
  }
} finally {
  ws.close();
  browser.kill();
  server.close();
  await sleep(300);
  rmSync(build, { recursive: true, force: true });
}

console.log(`test-orb-ui: ${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
