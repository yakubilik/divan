#!/usr/bin/env node
/** A picture of notes from other agents in a chat: one opened, one closed.
 *
 *     node scripts/shot-agent-note.mjs [out-dir]
 *
 *  Not a check; `test-agent-note.mjs` is. */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const build = join(web, '.test-build', 'agent-note-shot');
const out = resolve(process.argv[2] || build);
mkdirSync(build, { recursive: true });
mkdirSync(out, { recursive: true });
const chrome = [
  process.env.CHROME,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

execFileSync(join(web, 'node_modules', '.bin', 'esbuild'), [
  'scripts/agent-note-harness.tsx', '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(build, 'harness.js')}`, '--define:process.env.NODE_ENV="development"',
  '--define:import.meta.env={"DEV":false}', '--loader:.png=dataurl', '--log-level=warning',
], { cwd: web, stdio: 'inherit' });
writeFileSync(join(build, 'harness.html'),
  '<!doctype html><html lang="en"><head><meta charset="utf-8"><style>html,body,#root{height:100%;margin:0;'
  + 'font-family:-apple-system,system-ui,sans-serif}</style></head>'
  + '<body><div id="root"></div><script src="./harness.js"></script></body></html>');

const browser = spawn(chrome, ['--headless=new', '--use-mock-keychain', '--disable-gpu', '--no-first-run', '--remote-debugging-port=0',
  `--user-data-dir=${join(build, 'profile')}`, '--window-size=1000,700', 'about:blank'],
{ stdio: ['ignore', 'ignore', 'pipe'] });
try {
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
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  const page = (m, p) => cdp(m, p, sessionId);
  await page('Emulation.setDeviceMetricsOverride', { width: 1000, height: 700, deviceScaleFactor: 2, mobile: false });
  await page('Page.navigate', { url: `file://${join(build, 'harness.html')}` });
  for (let i = 0; i < 150; i++) {
    const up = await page('Runtime.evaluate', { expression: `!!document.querySelector('[data-agent-note]')`, returnByValue: true });
    if (up.result?.value) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  const r = await page('Runtime.evaluate', { expression: `document.querySelector('[data-agent-note="c-planner"] button').click()` });
  if (r.exceptionDetails) throw new Error(`the harness did not come up: ${r.exceptionDetails.exception?.description}`);
  await new Promise((r) => setTimeout(r, 300));
  const shot = await page('Page.captureScreenshot', { format: 'png' });
  const file = join(out, 'web-agent-note.png');
  writeFileSync(file, Buffer.from(shot.data, 'base64'));
  console.log(file);
  ws.close();
} finally { browser.kill(); }
