#!/usr/bin/env node
/** A picture of the "asks you" window at a phone's width, with a reply typed
 *  into its box so the send button beside the microphone is armed.
 *
 *     node scripts/shot-sessions.mjs [out-dir]
 *
 *  Leaves `asks-you-narrow.png` (and `-light`). Not a check: what it leaves is
 *  the thing to look at. Needs a browser, like `test-divan-ui.mjs`. */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { panelFonts } from './panel-fonts.mjs';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const build = join(web, '.test-build', 'sessions');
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
  'scripts/sessions-harness.tsx', '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(build, 'harness.js')}`, '--define:process.env.NODE_ENV="production"',
  '--define:import.meta.env.DEV=false', '--loader:.png=dataurl', '--log-level=warning',
], { cwd: web, stdio: 'inherit' });
writeFileSync(join(build, 'harness.html'),
  '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="./harness.css">' + panelFonts()
  + '<style>html,body,#root{height:100%;margin:0}body{overflow:hidden}button,input,textarea{font:inherit;color:inherit}</style>'
  + '</head><body><div id="root"></div><script src="./harness.js"></script></body></html>');

const browser = spawn(chrome, ['--headless=new', '--use-mock-keychain', '--disable-gpu', '--no-first-run', '--remote-debugging-port=0',
  `--user-data-dir=${join(build, 'profile')}`, '--window-size=1440,900', 'about:blank'],
{ stdio: ['ignore', 'ignore', 'pipe'] });
let failed = false;
try {
  const endpoint = await new Promise((done, fail) => {
    let buf = '';
    const timer = setTimeout(() => fail(new Error('the browser never said where it was listening')), 20000);
    browser.stderr.on('data', (d) => { buf += d; const m = buf.match(/ws:\/\/[^\s]+/); if (m) { clearTimeout(timer); done(m[0]); } });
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
  const evaluate = async (expression) => (await page('Runtime.evaluate', { expression, returnByValue: true })).result?.value;
  // The browser's own speech engine is enough for the microphone to be drawn.
  await page('Page.addScriptToEvaluateOnNewDocument', {
    source: 'window.SpeechRecognition = window.webkitSpeechRecognition = window.webkitSpeechRecognition || function () {};',
  });
  for (const scheme of ['dark', 'light']) {
    await page('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await page('Page.navigate', { url: `file://${join(build, 'harness.html')}?theme=${scheme}` });
    for (let i = 0; i < 60 && !(await evaluate(`!!document.querySelector('input[placeholder^="Reply to"]')`)); i++) {
      await new Promise((r) => setTimeout(r, 250));
    }
    await page('Runtime.evaluate', { expression: `document.querySelector('input[placeholder^="Reply to"]').focus()` });
    await page('Input.insertText', { text: 'Use the test keys first' });
    await new Promise((r) => setTimeout(r, 800));
    const seen = await evaluate(`(() => {
      const box = document.querySelector('input[placeholder^="Reply to"]').parentElement;
      const fits = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.left >= 0 && r.right <= innerWidth + 0.5; };
      const send = box.querySelector('button[aria-label="Send"]');
      const mic = [...box.querySelectorAll('button')].find((b) => b !== send);
      return { send: send?.dataset.send, sendFits: !!send && fits(send), mic: !!mic && fits(mic) };
    })()`);
    console.log(scheme, JSON.stringify(seen));
    if (seen?.send !== 'armed' || !seen.sendFits || !seen.mic) failed = true;
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    const file = join(out, `asks-you-narrow${scheme === 'dark' ? '' : '-light'}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
  ws.close();
} finally { browser.kill(); }
process.exit(failed ? 1 : 0);
