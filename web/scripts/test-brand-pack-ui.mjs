#!/usr/bin/env node
/** The example brand pack in a real browser: the Dashboard drawn without a
 *  pack and with docs/examples/brand installed, in both themes, and what the
 *  browser's own cascade makes of it:
 *
 *    - without a pack, the design sheet's and the panel's colours, Geist, the
 *      seal, the kit's icons and the title are Divan's own;
 *    - with it, `--canvas`, `--dv-bg` and the page's background are the pack's
 *      in both themes, text is set in the pack's face, `search` and `check` are
 *      the pack's SVGs while `plus` is still the kit's path, and the title,
 *      the favicon, the top bar's mark and word are the pack's.
 *
 *  Screenshots go to `.test-build/brand-pack/` (and `$USTABASI_SHOTS` when set):
 *  `web-panel-divan.png` and `web-panel-brand-pack.png` (dark), and their `-light`.
 *
 *     CHROME=/path/to/chrome node scripts/test-brand-pack-ui.mjs
 */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { panelFonts } from './panel-fonts.mjs';
import { exampleAnswer } from './brand-fixture.mjs';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const build = join(web, '.test-build', 'brand-pack');
const shots = process.env.USTABASI_SHOTS || '';
rmSync(build, { recursive: true, force: true });
mkdirSync(build, { recursive: true });
const chrome = [
  process.env.CHROME,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

execFileSync(join(web, 'node_modules', '.bin', 'esbuild'), [
  'scripts/brand-pack-harness.tsx', '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(build, 'harness.js')}`, '--define:process.env.NODE_ENV="production"',
  '--define:import.meta.env.DEV=false', '--loader:.png=dataurl', '--log-level=warning',
], { cwd: web, stdio: 'inherit' });
writeFileSync(join(build, 'brand.js'), `window.__BRAND = ${JSON.stringify(exampleAnswer())};`);
for (const [name, extra] of [['divan', ''], ['brand', '<script src="./brand.js"></script>']]) {
  writeFileSync(join(build, `${name}.html`),
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
    + '<link rel="icon" type="image/png" href="/favicon-32.png"><title>Divan</title><link rel="stylesheet" href="./harness.css">' + panelFonts()
    + '<style>html,body,#root{height:100%;margin:0}body{overflow:hidden}button,input,textarea{font:inherit;color:inherit}</style>'
    + `</head><body><div id="root"></div>${extra}<script src="./harness.js"></script></body></html>`);
}

// The panel's own files (the seal, the favicons) at the root, the way the
// daemon serves them, beside the harness.
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml' };
const server = createServer((req, res) => {
  const name = decodeURIComponent((req.url ?? '/').split('?')[0]).replace(/^\/+/, '');
  const file = [join(build, name), join(web, 'public', name)]
    .find((f) => !name.includes('..') && existsSync(f) && statSync(f).isFile());
  if (!file) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream' });
  res.end(readFileSync(file));
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const base = `http://127.0.0.1:${server.address().port}`;

const profile = process.env.CHROME_PROFILE || join(build, 'profile');
const browser = spawn(chrome, ['--headless=new', '--use-mock-keychain', '--disable-gpu', '--no-first-run', '--remote-debugging-port=0',
  `--user-data-dir=${profile}`, '--window-size=1440,900', 'about:blank'],
{ stdio: ['ignore', 'ignore', 'pipe'] });
let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail !== undefined ? `\n    ${JSON.stringify(detail)}` : ''}`);
}
try {
  const endpoint = await new Promise((done, fail) => {
    let buf = '';
    const t = setTimeout(() => fail(new Error('the browser did not start')), 20000);
    browser.stderr.on('data', (d) => { buf += d; const m = buf.match(/ws:\/\/[^\s]+/); if (m) { clearTimeout(t); done(m[0]); } });
  });
  const ws = new WebSocket(endpoint);
  await new Promise((done) => { ws.onopen = done; });
  let id = 0;
  const waiting = new Map();
  ws.onmessage = (e) => { const m = JSON.parse(e.data); const w = waiting.get(m.id); if (w) { waiting.delete(m.id); w(m.result ?? m); } };
  const cdp = (method, params = {}, sessionId) => new Promise((done) => {
    const n = ++id; waiting.set(n, done); ws.send(JSON.stringify({ id: n, method, params, sessionId }));
  });
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  const page = (m, p) => cdp(m, p, sessionId);
  const evaluate = async (expr) => (await page('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })).result?.value;

  const READ = `(async () => {
    await document.fonts.ready;
    const root = document.getElementById('root');
    const cs = getComputedStyle(root);
    const icon = (n) => !!document.querySelector('[data-icons] [data-brand-icon="' + n + '"]');
    const word = document.querySelector('.dv-word') || document.querySelector('.dv-wordmark');
    return {
      canvas: cs.getPropertyValue('--canvas').trim(), dvBg: cs.getPropertyValue('--dv-bg').trim(),
      amber: cs.getPropertyValue('--amber').trim(), dvAmber: cs.getPropertyValue('--dv-amber').trim(),
      body: getComputedStyle(document.body).backgroundColor,
      title: document.title,
      favicon: document.querySelector('link[rel~="icon"]').getAttribute('href').slice(0, 26),
      search: icon('search'), check: icon('check'), plus: icon('plus'),
      plusPath: !!document.querySelector('[data-icons] svg path'),
      logo: (() => { const s = (document.querySelector('header img') || {}).src ?? ''; return s.startsWith('data:') ? s.slice(0, 26) : s; })(),
      logoOk: (document.querySelector('header img') || {}).naturalWidth > 0,
      word: word ? word.textContent.trim() : '',
      brandFaces: [...document.fonts].filter((f) => f.family.replace(/"/g, '') === 'Geist' && f.status === 'loaded').length,
      width: (() => { const c = document.createElement('canvas').getContext('2d'); c.font = '600 40px Geist'; return Math.round(c.measureText('Harbor agents').width); })(),
    };
  })()`;

  const seen = {};
  for (const [name, file] of [['divan', 'divan.html'], ['brand-pack', 'brand.html']]) {
    for (const scheme of ['dark', 'light']) {
      await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
      await page('Page.navigate', { url: `${base}/${file}?theme=${scheme}` });
      await new Promise((r) => setTimeout(r, 1800));
      seen[`${name}-${scheme}`] = await evaluate(READ);
      const shot = await page('Page.captureScreenshot', { format: 'png' });
      const png = `web-panel-${name}${scheme === 'dark' ? '' : '-light'}.png`;
      writeFileSync(join(build, png), Buffer.from(shot.data, 'base64'));
      if (shots) writeFileSync(join(shots, png), Buffer.from(shot.data, 'base64'));
    }
  }
  const d = seen['divan-dark'], dl = seen['divan-light'], b = seen['brand-pack-dark'], bl = seen['brand-pack-light'];
  console.log('── without a pack: Divan');
  ok('the sheet\'s and the panel\'s colours, both themes', d.canvas === '#18191c' && d.dvBg === '#18191c'
    && dl.canvas === '#f1f1ef' && dl.dvBg === '#f1f1ef' && d.amber === '#e6b261' && d.body === 'rgb(24, 25, 28)', { d, dl });
  ok('the kit\'s icons, the seal, the title', !d.search && !d.check && d.plusPath && d.title === 'Divan'
    && d.logo.endsWith('/divan-seal.png') && d.logoOk && d.favicon === '/favicon-32.png', d);
  console.log('── with the example pack');
  ok('the pack\'s colours in the dark theme, through the real cascade', b.canvas === '#0d1520' && b.dvBg === '#0d1520'
    && b.amber === '#58a6ff' && b.dvAmber === '#58a6ff' && b.body === 'rgb(13, 21, 32)', b);
  ok('…and in the light one', bl.canvas === '#eef3f8' && bl.dvBg === '#eef3f8' && bl.amber === '#1f6feb'
    && bl.body === 'rgb(238, 243, 248)', bl);
  ok('text is set in the pack\'s face, not Geist', b.brandFaces >= 1 && b.width !== d.width, { brand: b.width, divan: d.width });
  ok('search and check are the pack\'s SVGs, plus is still the kit\'s', b.search && b.check && !b.plus && b.plusPath, b);
  ok('the title, favicon, mark and word are the pack\'s', b.title === 'Harbor' && b.favicon.startsWith('data:image/svg+xml')
    && b.logo.startsWith('data:image/svg+xml') && b.logoOk && b.word.includes('Harbor'), b);
  ws.close();
} finally {
  browser.kill();
  server.close();
}
if (failures) { console.error(`\n${failures} failed`); process.exit(1); }
console.log(`\nall passed; screenshots in ${build}${shots ? ` and ${shots}` : ''}`);
