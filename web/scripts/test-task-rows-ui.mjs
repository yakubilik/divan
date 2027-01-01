#!/usr/bin/env node
/** Tickets in a chat as capsule task rows, moving, in a real browser.
 *
 *     CHROME=/path/to/chrome node scripts/test-task-rows-ui.mjs
 *
 *  `npm test` (`test-task-rows.mjs`) checks what each row draws in jsdom, which
 *  has no styles and no keyboard. Here: the movements as the browser computes
 *  them — rows fading up 80 ms apart, the running ring turning, badges popping
 *  in, the dropdown opening and folding in 300 ms on the reference's curve,
 *  its lines one after another, the chevron turning and the corners tightening
 *  — the row opened and shut from the keyboard with aria-expanded following,
 *  Go details, and every movement stopped under prefers-reduced-motion. With
 *  USTABASI_SHOTS set it leaves one picture per state there
 *  (`web-task-row-<state>.png`), one opened and one of the whole chat.
 */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { panelFonts } from './panel-fonts.mjs';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'task-rows-ui');

const CHROMES = [
  process.env.CHROME,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
].filter(Boolean);
const chrome = CHROMES.find((p) => existsSync(p));
if (!chrome) {
  console.error('no browser found — set CHROME to one');
  process.exit(2);
}

// ── build the page ──────────────────────────────────────────────────────────

mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'esbuild'), [
  'scripts/task-rows-harness.tsx',
  '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(out, 'harness.js')}`, '--loader:.css=css',
  '--define:process.env.NODE_ENV="development"',
  // timeline.ts reaches fleet.ts, whose dev-only branch reads import.meta.env.
  '--define:import.meta.env={"DEV":false}',
  '--log-level=warning',
], { cwd: web, stdio: 'inherit' });

writeFileSync(join(out, 'harness.html'),
  '<!doctype html><html lang="en"><head><meta charset="utf-8">'
  + '<title>Task rows harness</title><link rel="stylesheet" href="./harness.css">' + panelFonts() + '<style>'
  + 'html,body,#root{height:100%;margin:0;'
  + 'font-family:-apple-system,system-ui,sans-serif}</style></head>'
  + '<body><div id="root"></div><script src="./harness.js"></script></body></html>');

// ── drive it ────────────────────────────────────────────────────────────────

const browser = spawn(chrome, [
  '--headless=new', '--use-mock-keychain', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=0', '--user-data-dir=' + join(out, 'chrome-profile'),
  '--window-size=1000,760', 'about:blank',
], { stdio: ['ignore', 'ignore', 'pipe'] });

const endpoint = await new Promise((done, fail) => {
  let buf = '';
  const timer = setTimeout(() => fail(new Error('the browser never said where it was listening')), 20000);
  browser.stderr.on('data', (d) => {
    buf += d;
    const m = buf.match(/ws:\/\/[^\s]+/);
    if (m) { clearTimeout(timer); done(m[0]); }
  });
  browser.on('exit', (code) => { clearTimeout(timer); fail(new Error(`the browser stopped (${code})`)); });
});

const ws = new WebSocket(endpoint);
await new Promise((done, fail) => { ws.onopen = done; ws.onerror = fail; });

let id = 0;
const waiting = new Map();
ws.onmessage = (e) => {
  const msg = JSON.parse(e.data);
  const w = waiting.get(msg.id);
  if (!w) return;
  waiting.delete(msg.id);
  msg.error ? w.fail(new Error(msg.error.message)) : w.done(msg.result);
};
const cdp = (method, params = {}, sessionId) => new Promise((done, fail) => {
  const n = ++id;
  waiting.set(n, { done, fail });
  ws.send(JSON.stringify({ id: n, method, params, sessionId }));
});

const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
const page = (method, params) => cdp(method, params, sessionId);

/** Run an expression in the page and hand back what it evaluated to. */
async function evaluate(expression) {
  const r = await page('Runtime.evaluate', {
    expression: `(async () => { ${expression} })()`,
    awaitPromise: true, returnByValue: true,
  });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'threw');
  return r.result.value;
}

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  · ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

/** One key, pressed and let go, at whatever has focus. */
async function press(key) {
  const k = key === 'Enter'
    ? { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' }
    : { key: ' ', code: 'Space', windowsVirtualKeyCode: 32, text: ' ' };
  await page('Input.dispatchKeyEvent', { type: 'keyDown', ...k });
  await page('Input.dispatchKeyEvent', { type: 'keyUp', ...k, text: undefined });
  await evaluate('await new Promise((r) => setTimeout(r, 40));');
}


const wait = (ms) => evaluate(`await new Promise((r) => setTimeout(r, ${ms}));`);

/** What the browser computed for one element. */
const computed = (selector, props) => evaluate(`
  const el = document.querySelector(${JSON.stringify(selector)});
  if (!el) return null;
  const cs = getComputedStyle(el);
  return Object.fromEntries(${JSON.stringify(props)}.map((p) => [p, cs.getPropertyValue(p)]));
`);
const all = (selector, prop) => evaluate(`
  return [...document.querySelectorAll(${JSON.stringify(selector)})].map((el) => getComputedStyle(el).getPropertyValue('${prop}'));
`);
const row = (id) => `[data-filed="${id}"]`;
const head = (id) => `${row(id)} button[aria-expanded]`;
const expanded = (id) => evaluate(`return document.querySelector('${head(id)}').getAttribute('aria-expanded');`);
const region = (id) => evaluate(`
  const id = document.querySelector('${head(id)}').getAttribute('aria-controls');
  const r = document.getElementById(id);
  return r ? { cls: r.className, text: r.innerText } : null;
`);

async function load(query = '', width = 760) {
  await page('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 2, mobile: false });
  await page('Page.navigate', { url: `file://${join(out, 'harness.html')}${query}` });
  const up = await evaluate(`
    for (let i = 0; i < 100; i++) {
      if (document.querySelector('.dv-task')) return true;
      await new Promise((r) => setTimeout(r, 100));
    }
    return false;
  `);
  if (!up) throw new Error('the harness did not come up');
}

/** A picture of the chat column, at the size it is. */
async function picture(name) {
  if (!process.env.USTABASI_SHOTS) return;
  // As a person sees it: no focus ring left over from the keyboard, and only
  // as tall as what the chat holds.
  const box = await evaluate(`document.activeElement?.blur();
    await new Promise((r) => setTimeout(r, 50));
    const chat = document.querySelector('[data-chat]');
    const r = chat.getBoundingClientRect();
    const bottom = Math.max(...[...chat.querySelectorAll('.dv-task, .dv-bubble, p')].map((n) => n.getBoundingClientRect().bottom));
    return { x: r.left, y: r.top, width: r.width, height: Math.ceil(Math.min(r.height, bottom - r.top + 16)) };`);
  const shot = await page('Page.captureScreenshot', { format: 'png', clip: { ...box, scale: 1 }, captureBeyondViewport: true });
  writeFileSync(join(process.env.USTABASI_SHOTS, name), Buffer.from(shot.data, 'base64'));
  console.log(`  · picture in ${process.env.USTABASI_SHOTS}/${name}`);
}

const EASE = 'cubic-bezier(0.23, 1, 0.32, 1)';

try {
  await page('Page.enable');
  await load();

  console.log('── arriving');
  const rows = await evaluate(`return [...document.querySelectorAll('.dv-task-stack > .dv-task')].map((el) => {
    const cs = getComputedStyle(el);
    return [cs.animationName, cs.animationDuration, cs.animationDelay, cs.animationTimingFunction].join(' / ');
  });`);
  ok('five filed in one turn fade up, 80 ms apart, on the reference curve',
    JSON.stringify(rows) === JSON.stringify(['0s', '0.08s', '0.16s', '0.24s', '0.32s'].map((d) => `dv-task-up / 0.45s / ${d} / ${EASE}`)),
    JSON.stringify(rows));
  const gap = await computed('.dv-task-stack', ['row-gap']);
  ok('stacked 8px apart', gap?.['row-gap'] === '8px', JSON.stringify(gap));

  console.log('── each state');
  const shape = await computed(head(184), ['height']);
  const corner = await computed(row(184), ['border-top-left-radius', 'box-shadow']);
  ok('a 44px capsule with round ends and a shadow', shape?.height === '44px' && corner?.['border-top-left-radius'] === '22px'
    && corner?.['box-shadow'] !== 'none', JSON.stringify({ shape, corner }));
  const spin = await computed(`${row(183)} .dv-task-ring`, ['animation-name', 'animation-duration', 'animation-iteration-count']);
  const round = await evaluate(`return document.querySelector('${row(183)} .dv-task-round')?.textContent;`);
  ok('running: the ring turns once every 1.1s, round 2 inside', spin?.['animation-name'] === 'dv-task-spin'
    && spin['animation-duration'] === '1.1s' && spin['animation-iteration-count'] === 'infinite' && round === '2', JSON.stringify(spin));
  const still = await computed(`${row(184)} .dv-task-ring`, ['animation-name']);
  ok('queued: the ring holds still', still?.['animation-name'] === 'none', JSON.stringify(still));
  const pops = await all('.dv-task-badge', 'animation-name');
  ok('done, failed and blocked: their badges pop in', pops.length === 6 && pops.every((p) => p === 'dv-task-pop'), JSON.stringify(pops));
  const pills = await evaluate(`return [...document.querySelectorAll('.dv-task-stack [data-pill]')].map((p) => p.innerText.trim());`);
  ok('and say Completed, Failed, Needs an answer', JSON.stringify(pills) === '["Completed","Failed","Needs an answer"]', JSON.stringify(pills));
  await wait(900);
  await picture('web-task-rows.png');

  console.log('── the keyboard');
  await evaluate(`document.querySelector('${head(183)}').focus();`);
  await press('Enter');
  const drop = await evaluate(`
    const r = document.getElementById(document.querySelector('${head(183)}').getAttribute('aria-controls'));
    const cs = getComputedStyle(r);
    return [cs.animationName, cs.animationDuration, cs.animationTimingFunction].join(' / ');`);
  const lines = await all(`${row(183)} .dv-task-line`, 'animation-delay');
  ok('Enter opens it: aria-expanded, and the dropdown drops in 300ms on the reference curve',
    (await expanded(183)) === 'true' && drop === `dv-task-open / 0.3s / ${EASE}`, drop);
  ok('its lines follow one another, 100ms apart', JSON.stringify(lines) === '["0.12s","0.22s","0.32s","0.42s"]', JSON.stringify(lines));
  await wait(500);
  const openShape = await computed(row(183), ['border-top-left-radius']);
  const chev = await computed(`${row(183)} .dv-task-chev svg`, ['transform']);
  ok('open: the corners tighten to 14px and the chevron has turned over',
    openShape?.['border-top-left-radius'] === '14px' && chev?.transform === 'matrix(-1, 0, 0, -1, 0, 0)', JSON.stringify({ openShape, chev }));
  const text = (await region(183))?.text ?? '';
  ok('it holds where the ticket is, its number, its title, the latest detail, and Go details',
    /In Progress\s+#183 · Quire/.test(text) && text.includes('floating chat on the dashboard')
    && text.includes('wiring the floating chat to the questions feed') && text.includes('Go details'), text);
  await page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  await page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  await press('Enter');
  ok('Tab, Enter: Go details asks for #183', JSON.stringify(await evaluate('return window.opened;')) === '[183]');
  await evaluate(`document.querySelector('${head(185)}').focus();`);
  await press(' ');
  await wait(700);
  await picture('web-task-row-open.png');
  await evaluate(`document.querySelector('${head(183)}').focus();`);
  await press(' ');
  const folding = await region(183);
  ok('Space shuts it: aria-expanded false, and the dropdown folds up', (await expanded(183)) === 'false'
    && /is-closing/.test(folding?.cls ?? ''), JSON.stringify(folding));
  await wait(450);
  ok('…and is gone once folded', (await region(183)) === null);

  console.log('── reduced motion');
  await page('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await load();
  const quiet = await evaluate(`
    const names = (sel) => [...document.querySelectorAll(sel)].map((el) => getComputedStyle(el).animationName);
    return { rows: names('.dv-task'), ring: names('.dv-task-ring.is-running'), badges: names('.dv-task-badge'), pills: names('.dv-task-pill') };`);
  ok('no row fades in, no ring turns, no badge pops',
    Object.values(quiet).every((list) => list.length && list.every((n) => n === 'none')), JSON.stringify(quiet));
  await evaluate(`document.querySelector('${head(183)}').focus();`);
  await press('Enter');
  const plain = await evaluate(`
    const r = document.getElementById(document.querySelector('${head(183)}').getAttribute('aria-controls'));
    const lines = [...r.querySelectorAll('.dv-task-line')].map((l) => getComputedStyle(l).animationName);
    const chev = getComputedStyle(document.querySelector('${row(183)} .dv-task-chev svg'));
    const box = getComputedStyle(document.querySelector('${row(183)}'));
    return { drop: getComputedStyle(r).animationName, lines, chev: chev.transitionDuration, turned: chev.transform,
             corner: box.transitionDuration, radius: box.borderTopLeftRadius };`);
  ok('the dropdown is simply open: nothing drops, nothing staggers, the chevron and corners do not ease',
    plain.drop === 'none' && plain.lines.every((n) => n === 'none') && plain.chev === '0s' && plain.corner === '0s'
    && plain.turned === 'matrix(-1, 0, 0, -1, 0, 0)' && plain.radius === '14px', JSON.stringify(plain));
  await press('Enter');
  ok('and simply shut, at once', (await expanded(183)) === 'false' && (await region(183)) === null);
  await page('Emulation.setEmulatedMedia', { features: [] });

  console.log('── one picture per state');
  for (const state of ['queued', 'running', 'done', 'failed', 'blocked']) {
    await load(`?only=${state}`, 560);
    await wait(900);
    await picture(`web-task-row-${state}.png`);
  }
} finally {
  ws.close();
  browser.kill();
}

console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
