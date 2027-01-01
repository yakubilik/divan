#!/usr/bin/env node
/** Thinking orbs side by side: the library's own page (https://libraries.dev/orbs),
 *  the panel, and the phone, at the same state, size and instant.
 *
 *     node scripts/shot-orbs.mjs <out-dir> [--site] [--sim <dir>]
 *
 *  Every orb is a function of the time it is drawn at, `performance.now()`
 *  times its preset speed. So each page is opened with that clock frozen at a
 *  few chosen instants, and the same instant gives the same frame wherever the
 *  library's code is the same — shape, colour, and (because the instants are
 *  far apart) motion and speed too. The panel's canvases are compared with the
 *  library page's pixel for pixel; `--sim <dir>` adds the phone's captures of
 *  `divan://orb-gallery?at=<ms>&scheme=<theme>` (`sim-<theme>-<ms>.png`, made by
 *  `app/app/orb-gallery.tsx` with the same instants) to the pictures.
 *
 *  `--site` reads the library's page: its free Playground has seven states at
 *  64 and 20; weaving and shaping are on it only as the 20px preview cards, so
 *  at 64 those two are compared with the package drawn bare instead. Nothing
 *  behind the page's Pro sign-in is opened.
 *
 *  Writes `parity.json` (every comparison) and `parity-<theme>.png`. Not a
 *  check: it needs the network and a browser. */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const build = join(web, '.test-build', 'orbs-shot');
const args = process.argv.slice(2);
const out = resolve(args.find((a, i) => !a.startsWith('--') && args[i - 1] !== '--sim') || build);
const site = args.includes('--site');
const simDir = args.includes('--sim') ? resolve(args[args.indexOf('--sim') + 1]) : null;
mkdirSync(build, { recursive: true });
mkdirSync(out, { recursive: true });

const INSTANTS = [1000, 2300, 4700];
const STATES = ['working', 'searching', 'solving', 'listening', 'connecting', 'weaving', 'composing', 'breathing', 'shaping'];
const PLAYGROUND = ['working', 'searching', 'solving', 'listening', 'connecting', 'composing', 'breathing'];
const CARD = { weaving: 'Weaving…', shaping: 'Shaping…' };

const chrome = [
  process.env.CHROME, '/opt/browsers/chrome-bin',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

execFileSync(join(web, 'node_modules', '.bin', 'esbuild'), [
  'scripts/orbs-harness.tsx', '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(build, 'harness.js')}`, '--define:process.env.NODE_ENV="production"',
  '--define:import.meta.env.DEV=false', '--loader:.png=dataurl', '--log-level=warning',
], { cwd: web, stdio: 'inherit' });
const page = (body) => '<!doctype html><html lang="en"><head><meta charset="utf-8"><link rel="stylesheet" href="/harness.css">'
  + `<style>html,body{margin:0}</style></head><body>${body}</body></html>`;
let montage = '';
const server = createServer((req, res) => {
  const path = (req.url ?? '/').split('?')[0];
  if (path === '/harness.js' || path === '/harness.css') {
    res.writeHead(200, { 'content-type': path.endsWith('.js') ? 'text/javascript' : 'text/css' });
    res.end(existsSync(join(build, path)) ? readFileSync(join(build, path)) : '');
  } else if (path.startsWith('/sim/') && simDir) {
    res.writeHead(200, { 'content-type': 'image/png' });
    res.end(readFileSync(join(simDir, path.slice(5))));
  } else if (path === '/montage') {
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end(montage);
  } else {
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end(page('<div id="root"></div><script src="/harness.js"></script>'));
  }
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const local = `http://127.0.0.1:${server.address().port}`;

const browser = spawn(chrome, ['--headless=new', '--use-mock-keychain', '--disable-gpu', '--no-first-run', '--remote-debugging-port=0',
  '--hide-scrollbars', `--user-data-dir=${join(build, 'profile')}`, 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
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

/** A tab whose clock reads `at` milliseconds, always. */
async function tab(at, width = 1200, height = 1000) {
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  const p = (m, q) => cdp(m, q, sessionId);
  await p('Page.enable');
  await p('Runtime.enable');
  await p('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 2, mobile: false });
  if (at != null) {
    await p('Page.addScriptToEvaluateOnNewDocument', { source: `performance.now = () => ${at};` });
  }
  const run = async (expression) => (await p('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.value;
  return { p, run, close: () => cdp('Target.closeTarget', { targetId }) };
}

const results = { instants: INSTANTS, compared: [] };
const ours = {};    // `${theme}:${at}` → { 'ours:state-size' | 'bare:state-size': dataURL }
const theirs = {};  // `${at}` → { 'state-size': dataURL }
try {
  for (const theme of ['dark', 'light']) {
    for (const at of INSTANTS) {
      const t = await tab(at);
      await t.p('Page.navigate', { url: `${local}/?theme=${theme}` });
      await sleep(1500);
      ours[`${theme}:${at}`] = await t.run('window.orbs()');
      writeFileSync(join(out, `orbs-${theme}-${at}.json`), JSON.stringify(ours[`${theme}:${at}`]));
      await t.close();
    }
  }
  if (site) {
    for (const at of INSTANTS) {
      const t = await tab(at, 1200, 1800);
      await t.p('Page.navigate', { url: 'https://libraries.dev/orbs' });
      await sleep(7000);
      const got = {};
      for (const state of PLAYGROUND) {
        for (const size of [64, 20]) {
          got[`${state}-${size}`] = await t.run(`(async () => {
            const tap = (w) => [...document.querySelectorAll('button.pg-tab')].find((b) => b.textContent.trim() === w).click();
            tap(${JSON.stringify(state[0].toUpperCase() + state.slice(1))}); tap('${size}px');
            await new Promise((r) => setTimeout(r, 600));
            const c = [...document.querySelectorAll('canvas')].pop();
            return c.getBoundingClientRect().width === ${size} ? c.toDataURL('image/png') : null;
          })()`);
        }
      }
      for (const [state, label] of Object.entries(CARD)) {
        got[`${state}-20`] = await t.run(`(() => {
          const c = [...document.querySelectorAll('canvas')].find((c) => c.getAttribute('aria-label') === ${JSON.stringify(label)}
            && c.getBoundingClientRect().width === 20);
          return c ? c.toDataURL('image/png') : null;
        })()`);
      }
      theirs[at] = got;
      await t.close();
    }
  }

  // Pixel for pixel, in a page of our own: how many pixels differ, and by how much.
  const cmp = await tab(null);
  await cmp.p('Page.navigate', { url: `${local}/montage` });
  await sleep(300);
  await cmp.run(`window.diff = async (a, b) => {
    const load = (u) => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = u; });
    const [x, y] = await Promise.all([load(a), load(b)]);
    if (x.width !== y.width || x.height !== y.height) return { size: [x.width, y.width], differ: -1, max: 255 };
    const px = (i) => { const c = document.createElement('canvas'); c.width = i.width; c.height = i.height;
      const g = c.getContext('2d'); g.drawImage(i, 0, 0); return g.getImageData(0, 0, i.width, i.height).data; };
    const p = px(x), q = px(y);
    let differ = 0, max = 0, ink = 0;
    for (let k = 0; k < p.length; k += 4) {
      let d = 0;
      for (let j = 0; j < 4; j++) d = Math.max(d, Math.abs(p[k + j] - q[k + j]));
      if (d) differ++;
      if (d > max) max = d;
      if (p[k + 3]) ink++;
    }
    return { size: [x.width, x.height], differ, max, ink };
  }; true`);
  const diff = (a, b) => cmp.run(`window.diff(${JSON.stringify(a)}, ${JSON.stringify(b)})`);
  for (const at of INSTANTS) {
    for (const state of STATES) {
      for (const size of [64, 20]) {
        const key = `${state}-${size}`;
        const mine = ours[`dark:${at}`][`ours:${key}`];
        const bare = ours[`dark:${at}`][`bare:${key}`];
        const ref = theirs[at]?.[key] ?? null;
        results.compared.push({
          at, state, size,
          reference: ref ? 'libraries.dev' : 'package drawn bare',
          vsReference: await diff(mine, ref ?? bare),
          vsBare: await diff(mine, bare),
        });
      }
    }
  }
  // The light theme has no counterpart on the library's page, which is dark:
  // the panel's light orbs are held to the package drawn bare in the same theme.
  for (const at of INSTANTS) {
    for (const state of STATES) {
      for (const size of [64, 20]) {
        const key = `${state}-${size}`;
        results.compared.push({ at, state, size, theme: 'light', reference: 'package drawn bare',
          vsReference: await diff(ours[`light:${at}`][`ours:${key}`], ours[`light:${at}`][`bare:${key}`]) });
      }
    }
  }
  // The clock really moves them: one instant's frame is not the next one's, so
  // matching at every instant is matching in motion and speed, not in a still.
  results.moved = [];
  for (const state of STATES) {
    for (const size of [64, 20]) {
      const d = await diff(ours[`dark:${INSTANTS[0]}`][`ours:${state}-${size}`], ours[`dark:${INSTANTS[1]}`][`ours:${state}-${size}`]);
      results.moved.push({ state, size, differ: d.differ });
    }
  }
  // The phone against the panel. Skia and Chrome do not rasterise a circle to
  // the same pixels, and the phone draws at 3 pixels a point where the panel
  // draws at 2, so this is a measure rather than an equality: the phone's crop
  // brought to the panel's pixels, the panel's canvas laid on the phone's
  // ground, and how far apart they are — on average, and at the worst 1%.
  if (simDir) {
    await cmp.run(`window.near = async (sim, cx, cy, size, orb) => {
      const load = (u) => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = u; });
      const [s, o] = await Promise.all([load(sim), load(orb)]);
      const n = size * 2, box = size * 3;
      const a = document.createElement('canvas'); a.width = n; a.height = n;
      const ga = a.getContext('2d'); ga.imageSmoothingQuality = 'high';
      ga.drawImage(s, cx - box / 2, cy - box / 2, box, box, 0, 0, n, n);
      const ground = ga.getImageData(0, 0, 1, 1).data;
      const b = document.createElement('canvas'); b.width = n; b.height = n;
      const gb = b.getContext('2d'); gb.fillStyle = 'rgb(' + ground[0] + ',' + ground[1] + ',' + ground[2] + ')';
      gb.fillRect(0, 0, n, n); gb.drawImage(o, 0, 0, n, n);
      const p = ga.getImageData(0, 0, n, n).data, q = gb.getImageData(0, 0, n, n).data;
      const d = [];
      for (let k = 0; k < p.length; k += 4) d.push(Math.abs(p[k] - q[k]));
      d.sort((x, y) => x - y);
      return { mean: +(d.reduce((x, y) => x + y, 0) / d.length).toFixed(2), p99: d[Math.floor(d.length * 0.99)], max: d[d.length - 1] };
    }; true`);
    results.phone = [];
    for (const theme of ['dark', 'light']) {
      for (const at of INSTANTS) {
        const file = join(simDir, `sim-${theme}-${at}.png`);
        if (!existsSync(file)) continue;
        const sim = `data:image/png;base64,${readFileSync(file).toString('base64')}`;
        for (const [i, state] of STATES.entries()) {
          for (const size of [64, 20]) {
            const r = await cmp.run(`window.near(${JSON.stringify(sim)}, ${(size === 64 ? 168 : 240) * 3}, ${(108 + 76 * i) * 3}, ${size}, ${JSON.stringify(ours[`${theme}:${at}`][`ours:${state}-${size}`])})`);
            results.phone.push({ theme, at, state, size, ...r });
          }
        }
      }
    }
  }
  writeFileSync(join(out, 'parity.json'), JSON.stringify(results, null, 1));

  // The picture: per instant and state, the library's page, the panel, the phone.
  // The phone's gallery lays a row out every 76pt from 108pt down, the 64 orb at
  // x 168pt and the 20 at 240pt, captured at 3 pixels a point.
  for (const theme of ['dark', 'light']) {
    const bg = theme === 'dark' ? '#18191b' : '#f6f5f1';
    const ink = theme === 'dark' ? '#aaa' : '#555';
    const sim = (at, i, size) => {
      if (!simDir || !existsSync(join(simDir, `sim-${theme}-${at}.png`))) return '<i>—</i>';
      const box = size * 3, cx = (size === 64 ? 168 : 240) * 3, cy = (108 + 76 * i) * 3;
      const k = (size === 64 ? 128 : 60) / box;
      return `<div style="width:${box * k}px;height:${box * k}px;background:url(/sim/sim-${theme}-${at}.png) ${-(cx - box / 2) * k}px ${-(cy - box / 2) * k}px/${1206 * k}px auto no-repeat"></div>`;
    };
    const img = (u, w) => (u ? `<img src="${u}" style="width:${w}px;height:${w}px;image-rendering:auto">` : '<i>—</i>');
    let rows = '';
    for (const at of INSTANTS) {
      rows += `<tr><th colspan="9" style="text-align:left;padding:14px 4px 4px">performance.now() = ${at} ms</th></tr>`;
      rows += '<tr><td></td><td>libraries.dev</td><td>panel</td><td>phone</td><td></td><td>libraries.dev</td><td>panel</td><td>phone</td></tr>';
      STATES.forEach((state, i) => {
        const cells = [64, 20].map((size) => {
          const w = size === 64 ? 128 : 60;
          const ref = theme === 'dark' ? (theirs[at]?.[`${state}-${size}`] ?? null) : null;
          return `<td>${ref ? img(ref, w) : '<i>bare pkg</i><br>' + img(ours[`${theme}:${at}`][`bare:${state}-${size}`], w)}</td>`
            + `<td>${img(ours[`${theme}:${at}`][`ours:${state}-${size}`], w)}</td><td>${sim(at, i, size)}</td>`;
        });
        rows += `<tr><td>${state}</td>${cells[0]}<td style="width:24px"></td>${cells[1]}</tr>`;
      });
    }
    montage = page(`<div style="background:${bg};color:${ink};font:13px ui-monospace,monospace;padding:16px;display:inline-block">
      <div>${theme} · 64 (left three) and 20 (right three, shown 3×) · each column at the same frozen clock</div>
      <table style="border-collapse:collapse;text-align:center">${rows}</table></div>`);
    const m = await tab(null, 1000, 800);
    await m.p('Page.navigate', { url: `${local}/montage` });
    await sleep(1500);
    const shot = await m.p('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
    writeFileSync(join(out, `parity-${theme}.png`), Buffer.from(shot.data, 'base64'));
    await m.close();
  }
  await cmp.close();
  const bad = results.compared.filter((r) => r.vsReference.differ !== 0);
  console.log(`${results.compared.length} comparisons, ${bad.length} with any pixel different`);
  console.log(`${results.compared.filter((r) => r.reference === 'libraries.dev').length} against libraries.dev itself`);
  const still = results.moved.filter((m) => m.differ === 0);
  if (results.phone) {
    const worst = [...results.phone].sort((x, y) => y.mean - x.mean).slice(0, 6);
    console.log(`phone vs panel, ${results.phone.length} orbs: worst mean ${worst[0]?.mean}/255; `
      + worst.map((w) => `${w.theme} ${w.state}-${w.size}@${w.at} mean ${w.mean} p99 ${w.p99} max ${w.max}`).join('; '));
  }
  console.log(`frames move between instants: ${results.moved.length - still.length} of ${results.moved.length}`
    + (still.length ? ` (still: ${still.map((m) => `${m.state}-${m.size}`).join(' ')})` : ''));
  for (const r of bad) console.log(`  ${r.theme ?? 'dark'} ${r.state}-${r.size} @${r.at}: ${JSON.stringify(r.vsReference)} vs ${r.reference}`);
} finally {
  ws.close();
  const gone = new Promise((done) => browser.once('exit', done));
  browser.kill();
  await gone;
  server.close();
}
process.exit(0);
