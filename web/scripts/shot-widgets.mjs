#!/usr/bin/env node
/** Pictures of every widget card in the chat (`widgets-harness.tsx`), one
 *  file per card, cropped to the card, in both themes.
 *
 *     node scripts/shot-widgets.mjs [out-dir] [prefix] [dark|light|both]
 *
 *  Files are `<prefix><card>-<theme>.png`, the card named by its
 *  `data-widget`. Not a check. */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const build = join(web, '.test-build', 'widgets-shot');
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
  'scripts/widgets-harness.tsx', '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(build, 'harness.js')}`, '--define:process.env.NODE_ENV="production"',
  '--define:import.meta.env.DEV=false', '--loader:.png=dataurl', '--loader:.json=json', '--log-level=warning',
], { cwd: web, stdio: 'inherit' });
const html = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/harness.css">'
  + '<style>html,body,#root{height:100%;margin:0}body{overflow:hidden}button,input,textarea{font:inherit;color:inherit}</style>'
  + '</head><body><div id="root"></div><script src="/harness.js"></script></body></html>';
// Every path is the panel, the way the daemon serves it; the two files are files.
const server = createServer((req, res) => {
  const path = (req.url ?? '/').split('?')[0];
  if (path === '/harness.js' || path === '/harness.css') {
    res.writeHead(200, { 'content-type': path.endsWith('.js') ? 'text/javascript' : 'text/css' });
    res.end(existsSync(join(build, path)) ? readFileSync(join(build, path)) : '');
    return;
  }
  res.writeHead(200, { 'content-type': 'text/html' });
  res.end(html);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const port = server.address().port;

const browser = spawn(chrome, ['--headless=new', '--use-mock-keychain', '--disable-gpu', '--no-first-run', '--remote-debugging-port=0',
  `--user-data-dir=${join(build, 'profile')}`, '--window-size=820,720', 'about:blank'],
{ stdio: ['ignore', 'ignore', 'pipe'] });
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
try {
  const prefix = process.argv[3] ?? 'web-';
  const schemes = !process.argv[4] || process.argv[4] === 'both' ? ['dark', 'light'] : [process.argv[4]];
  for (const scheme of schemes) {
    // A panel's chat column, about as wide as a card is drawn at.
    await page('Emulation.setDeviceMetricsOverride', { width: 720, height: 9000, deviceScaleFactor: 2, mobile: false });
    await page('Page.navigate', { url: `http://127.0.0.1:${port}/?theme=${scheme}` });
    await new Promise((r) => setTimeout(r, 2500));
    const found = await page('Runtime.evaluate', { returnByValue: true, expression: `[...document.querySelectorAll('[data-widget]')]
      .map((e, i) => { const r = e.getBoundingClientRect(); const v = e.getAttribute('data-widget');
        return { name: v && v !== 'true' ? v : 'card' + i, x: r.x, y: r.y, w: r.width, h: r.height }; })` });
    const seen = new Map();
    for (const c of found.result.value) {
      // Two charts are two cards of one name: the second is `-2`.
      const n = (seen.get(c.name) ?? 0) + 1;
      seen.set(c.name, n);
      if (n > 1) c.name += `-${n}`;
      const m = 12;
      const shot = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
        clip: { x: Math.max(0, c.x - m), y: Math.max(0, c.y - m), width: c.w + 2 * m, height: c.h + 2 * m, scale: 1 } });
      const file = join(out, `${prefix}${c.name}-${scheme}.png`);
      writeFileSync(file, Buffer.from(shot.data, 'base64'));
      console.log(file);
    }
    // The timers' states: the first one running, the second paused.
    const timers = (js) => page('Runtime.evaluate', { returnByValue: true, expression: `(() => { const b = [...document.querySelectorAll('.dv-wg-timer')]; ${js} })()` });
    await timers('b[0].click(); b[1].click();');
    await new Promise((r) => setTimeout(r, 3200));
    await timers('b[1].click();');
    await new Promise((r) => setTimeout(r, 400));
    const card = await page('Runtime.evaluate', { returnByValue: true, expression: `(() => { const r = document.querySelector('[data-widget="recipe_display_v0"]').getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height }; })()` });
    const r = card.result.value;
    const timed = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
      clip: { x: Math.max(0, r.x - 12), y: Math.max(0, r.y - 12), width: r.w + 24, height: r.h + 24, scale: 1 } });
    writeFileSync(join(out, `${prefix}recipe-timers-${scheme}.png`), Buffer.from(timed.data, 'base64'));
    console.log(join(out, `${prefix}recipe-timers-${scheme}.png`));
    // Cooking mode, on its first step.
    await page('Runtime.evaluate', { expression: `[...document.querySelectorAll('[data-widget="recipe_display_v0"] button')].find((b) => b.textContent === 'Start cooking').click()` });
    await new Promise((r) => setTimeout(r, 400));
    const cook = (await page('Runtime.evaluate', { returnByValue: true, expression: `(() => { const r = document.querySelector('[data-widget="recipe_display_v0"]').getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height }; })()` })).result.value;
    const cooking = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
      clip: { x: Math.max(0, cook.x - 12), y: Math.max(0, cook.y - 12), width: cook.w + 24, height: cook.h + 24, scale: 1 } });
    writeFileSync(join(out, `${prefix}recipe-cooking-${scheme}.png`), Buffer.from(cooking.data, 'base64'));
    console.log(join(out, `${prefix}recipe-cooking-${scheme}.png`));
  }
} finally {
  ws.close();
  const gone = new Promise((done) => browser.once('exit', done));
  browser.kill();
  await gone;
  server.close();
}
// The server's keep-alive sockets would hold the process open.
process.exit(0);
