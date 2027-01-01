#!/usr/bin/env node
/** A table and a diagram in an answer, drawn in a real browser.
 *
 *     cd web && npm run test:ui
 *
 *  `scripts/prose-harness.tsx` mounts `Prose` with an answer that holds a pipe
 *  table, two ```mermaid fences, one that is not mermaid and one still
 *  streaming. Headless Chrome loads it from a local server that serves mermaid
 *  the way the daemon serves the panel's files; then: the table is a <table>
 *  with its head, rows and inline marks; each good diagram's frame reports a
 *  size and is shown at it; the broken one and the unclosed one are code; the
 *  frames are sandboxed to scripts alone; a key an agent shared is a chip that
 *  copies on a real click and greys out after its hour. Then a diagram wider
 *  than the chat (`app/scripts/fixtures/wide-sequence.mmd`), in a 360 and a
 *  730 px column: all of it is in sight, measured inside its frame, and a click
 *  opens it at its own size. A picture of each is written next to the build, to
 *  be looked at. */
import * as esbuild from 'esbuild';
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { panelFonts } from './panel-fonts.mjs';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const build = join(web, '.test-build', 'prose-ui');
rmSync(build, { recursive: true, force: true });
mkdirSync(build, { recursive: true });
const chrome = [
  process.env.CHROME,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

// What vite does with `?url`: the file becomes an asset of the build, and the
// import its address.
const MERMAID = join(web, 'node_modules', 'mermaid', 'dist', 'mermaid.min.js');
await esbuild.build({
  entryPoints: [join(web, 'scripts', 'prose-harness.tsx')],
  bundle: true, format: 'iife', jsx: 'automatic', target: 'es2022',
  outfile: join(build, 'harness.js'), logLevel: 'warning',
  define: { 'process.env.NODE_ENV': '"production"', 'import.meta.env.DEV': 'false' },
  loader: { '.png': 'dataurl', '.woff2': 'dataurl', '.ttf': 'dataurl', '.mmd': 'text' },
  plugins: [{
    name: 'url',
    setup(b) {
      b.onResolve({ filter: /\?url$/ }, (a) => ({ path: a.path, namespace: 'url' }));
      b.onLoad({ filter: /.*/, namespace: 'url' }, () => ({ contents: 'export default "/assets/mermaid.min.js";', loader: 'js' }));
    },
  }],
});
const html = '<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="/harness.css">' + panelFonts()
  + '<style>html,body{margin:0;background:var(--bg,#18191c)}</style></head><body><div id="root"></div><script src="/harness.js"></script></body></html>';
let mermaidHits = 0;
const server = createServer((req, res) => {
  const path = (req.url ?? '/').split('?')[0];
  if (path === '/assets/mermaid.min.js') {
    mermaidHits++;
    res.writeHead(200, { 'content-type': 'text/javascript' });
    res.end(readFileSync(MERMAID));
    return;
  }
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
  `--user-data-dir=${join(build, 'profile')}`, '--window-size=900,1400', 'about:blank'],
{ stdio: ['ignore', 'ignore', 'pipe'] });
try {
  const endpoint = await new Promise((done, fail) => {
    let buf = '';
    const t = setTimeout(() => fail(new Error('browser did not start')), 20000);
    browser.stderr.on('data', (d) => { buf += d; const m = buf.match(/ws:\/\/[^\s]+/); if (m) { clearTimeout(t); done(m[0]); } });
  });
  const ws = new WebSocket(endpoint);
  await new Promise((done) => { ws.onopen = done; });
  let id = 0;
  const waiting = new Map();
  const logs = [];
  // Every page's script context, by the frame it runs in. A sandboxed frame may
  // be a process of its own, which is then a session of its own.
  const contexts = new Map();
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.method === 'Target.attachedToTarget' && m.params.targetInfo.type === 'iframe') void cdp('Runtime.enable', {}, m.params.sessionId);
    if (m.method === 'Runtime.executionContextCreated' && m.params.context.auxData?.isDefault) {
      contexts.set(m.params.context.auxData.frameId, { sessionId: m.sessionId, contextId: m.params.context.id });
    }
    if (m.method === 'Runtime.exceptionThrown') logs.push(m.params.exceptionDetails?.exception?.description ?? m.params.exceptionDetails?.text);
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') logs.push(m.params.args.map((a) => a.value ?? a.description).join(' '));
    if (m.method === 'Log.entryAdded') logs.push(m.params.entry.text);
    const w = waiting.get(m.id); if (w) { waiting.delete(m.id); w(m); }
  };
  const cdp = (method, params = {}, sessionId) => new Promise((done) => {
    const n = ++id; waiting.set(n, done); ws.send(JSON.stringify({ id: n, method, params, sessionId }));
  });
  const { result: { targetId } } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { result: { sessionId } } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  const page = async (m, p) => (await cdp(m, p, sessionId)).result;
  await page('Runtime.enable');
  await cdp('Browser.grantPermissions', { origin: `http://127.0.0.1:${port}`, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] });
  await page('Page.enable');
  // Every message a frame sends the page, so a failure says what the frame said.
  await page('Page.addScriptToEvaluateOnNewDocument', { source: "if (window.top === window) { window.__said = []; addEventListener('message', function (e) { window.__said.push(JSON.stringify(e.data).slice(0, 120)); }, true); }" });
  await page('Log.enable');
  await page('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
  const evaluate = async (expr) => (await page('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })).result.value;
  /** The same, inside the frame `selector` finds: the page around it cannot look in. */
  const evaluateIn = async (selector, expr) => {
    const { result: { objectId } } = await page('Runtime.evaluate', { expression: `document.querySelector(${JSON.stringify(selector)})` });
    const { node } = await page('DOM.describeNode', { objectId });
    const at = contexts.get(node.frameId);
    if (!at) return null;
    const r = await cdp('Runtime.evaluate', { expression: expr, returnByValue: true, contextId: at.contextId }, at.sessionId);
    return r.result?.result?.value ?? null;
  };
  const until = async (expr, ms = 15000) => {
    for (const t0 = Date.now(); Date.now() - t0 < ms;) {
      if (await evaluate(`!!(${expr})`)) return true;
      await new Promise((r) => setTimeout(r, 50));
    }
    return false;
  };
  const click = async (x, y) => {
    for (const type of ['mousePressed', 'mouseReleased']) await page('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
  };
  const picture = async (name) => {
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(build, name), Buffer.from(shot.data, 'base64'));
    console.log(`  picture: ${join(build, name)}`);
  };

  for (const scheme of ['dark', 'light']) {
    console.log(`── ${scheme}`);
    await page('Emulation.setDeviceMetricsOverride', { width: 900, height: 1400, deviceScaleFactor: 1, mobile: false });
    await page('Page.navigate', { url: `http://127.0.0.1:${port}/?theme=${scheme}` });
    // Both good diagrams report a size, or the broken one has turned to code: wait for both.
    // Polled from here, a snapshot at a time, rather than by a promise held open
    // inside the page.
    const snapshot = `(() => {
      const frames = [...document.querySelectorAll('[data-diagram] iframe')];
      const shown = frames.filter((f) => f.style.opacity === '1');
      const cell = document.querySelector('[data-table] td:nth-child(3)');
      return {
        frames: frames.length, said: window.__said,
        shown: shown.map((f) => ({ w: f.getBoundingClientRect().width, h: f.getBoundingClientRect().height, sandbox: f.getAttribute('sandbox') })),
        open: document.querySelectorAll('[data-diagram-open]').length,
        pres: [...document.querySelectorAll('pre')].map((p) => p.textContent),
        th: [...document.querySelectorAll('[data-table] th')].map((x) => x.textContent),
        rows: document.querySelectorAll('[data-table] tbody tr').length,
        strong: document.querySelectorAll('[data-table] td strong').length,
        code: document.querySelectorAll('[data-table] td code').length,
        right: cell ? getComputedStyle(cell).textAlign : null,
        pipes: document.body.innerText.includes('|---|'),
      };
    })()`;
    let state;
    const t0 = Date.now();
    for (;;) {
      await new Promise((r) => setTimeout(r, 250));
      state = await evaluate(snapshot);
      if ((state?.shown.length >= 2 && state.pres.length >= 2) || Date.now() - t0 > 15000) break;
    }
    ok('the table is a table: its head', JSON.stringify(state.th) === JSON.stringify(['Service', 'What it does', 'Monthly']), JSON.stringify(state.th));
    ok('three rows, bold and code kept in the cells', state.rows === 3 && state.strong === 3 && state.code === 1, JSON.stringify(state));
    ok('a right-aligned column is right-aligned', state.right === 'right', state.right);
    ok('no raw delimiter row left on the page', !state.pipes);
    ok('both good diagrams drawn at a real size', state.shown.length === 2 && state.shown.every((s) => s.w > 150 && s.h > 100), JSON.stringify([state.frames, state.said, state.shown]));
    const said = state.said.filter((m) => m.includes('"size"')).map((m) => JSON.parse(m)).map((m) => `${m.w}x${m.h}`).sort();
    ok('…each at the size it was drawn, not stretched to the column, with nothing to open', said.length === 2
      && JSON.stringify(state.shown.map((s) => `${s.w}x${s.h}`).sort()) === JSON.stringify(said) && state.shown.every((s) => s.w < 760) && state.open === 0,
    JSON.stringify([said, state.shown, state.open]));
    ok('each frame is sandboxed to scripts alone', state.shown.every((s) => s.sandbox === 'allow-scripts'), JSON.stringify(state.shown));
    ok('the broken diagram falls back to its code', state.pres.some((p) => p.includes('this is not mermaid')), JSON.stringify(state.pres));
    ok('the fence still streaming is code', state.pres.some((p) => p.includes('pie title Half')), JSON.stringify(state.pres));
    // A shared key: a chip, never the token; a click asks the daemon about this
    // chat and this key and copies the answer; an hour later, or with no chat,
    // there is nothing to click.
    const share = await evaluate(`(() => {
      const chips = (c) => [...document.querySelectorAll('[data-case="' + c + '"] [data-share]')];
      return {
        raw: document.body.innerText.includes('[secret-share'),
        live: chips('live').map((b) => [b.textContent, b.disabled]),
        old: chips('old').map((b) => [b.textContent, b.disabled]),
        nochat: chips('nochat').map((b) => [b.textContent, b.disabled]),
        value: document.body.innerText.includes('the-value-123'),
      };
    })()`);
    ok('no share token is printed as text', !share.raw);
    ok('a fresh share is a chip with its label, enabled', share.live[0]?.[0] === '🔑 Gri Koc trial password' && share.live[0]?.[1] === false, JSON.stringify(share.live));
    ok('a share without a label takes its name', share.live[1]?.[0] === '🔑 gone', JSON.stringify(share.live));
    ok('after the hour the chip is grey and does nothing', share.old.every(([t, d]) => d && t.includes('expired')), JSON.stringify(share.old));
    ok('without a chat a share is only its name', share.nochat.every(([t, d]) => d && t.startsWith('🔒')), JSON.stringify(share.nochat));
    // A real click: the clipboard only takes text behind a user's gesture.
    const box = await evaluate(`(() => { const b = document.querySelector('[data-case="live"] [data-share="rac-secret-grikoc-deneme"]'); b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
    for (const type of ['mousePressed', 'mouseReleased']) {
      await page('Input.dispatchMouseEvent', { type, x: box.x, y: box.y, button: 'left', clickCount: 1 });
    }
    await new Promise((r) => setTimeout(r, 300));
    const after = await evaluate(`({ calls: window.__calls, chip: document.querySelector('[data-case="live"] [data-share="rac-secret-grikoc-deneme"]').textContent, shown: document.body.innerText.includes('the-value-123') })`);
    ok('the click asks secret.copy for this chat and key', JSON.stringify(after.calls.slice(-1)) === JSON.stringify([{ host: 'studio', type: 'secret.copy', data: { chat_id: 'c1', service: 'rac-secret-grikoc-deneme' } }]), JSON.stringify(after.calls));
    ok('and says it copied, never showing the value', after.chip === '✓ copied' && !after.shown, JSON.stringify(after));
    ok('the value is on the clipboard', await evaluate(`navigator.clipboard.readText()`) === 'the-value-123');
    await evaluate(`document.querySelector('[data-case="live"] [data-share="rac-secret-gone"]').click()`);
    await new Promise((r) => setTimeout(r, 300));
    const gone = await evaluate(`(() => { const b = document.querySelector('[data-case="live"] [data-share="rac-secret-gone"]'); return [b.textContent, b.disabled]; })()`);
    ok('a key the daemon no longer has turns the chip off', gone[1] === true, JSON.stringify(gone));
    const shot = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
    const file = join(build, `prose-${scheme}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(`  picture: ${file}`);
  }

  // ── a diagram wider than the chat ──
  // Where the whole drawing is inside its frame: the svg's own box and that of
  // everything drawn in it, against what the frame shows.
  const DRAWN = `(() => {
    const svg = document.querySelector('#d svg'), r = svg.getBoundingClientRect(), b = svg.getBBox(), m = svg.getScreenCTM();
    const ink = { x: b.x * m.a + m.e, y: b.y * m.d + m.f, r: (b.x + b.width) * m.a + m.e, b: (b.y + b.height) * m.d + m.f };
    return { w: innerWidth, h: innerHeight, svg: r.width, ratio: r.height / r.width,
      left: Math.min(r.left, ink.x), top: Math.min(r.top, ink.y), right: Math.max(r.right, ink.r), bottom: Math.max(r.bottom, ink.b),
      scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight] };
  })()`;
  const BOX = `(() => {
    const box = document.querySelector('[data-diagram]'), f = box.querySelector('iframe'), r = f.getBoundingClientRect(), c = box.getBoundingClientRect();
    return { column: document.getElementById('column').clientWidth, client: box.clientWidth, scroll: box.scrollWidth, w: r.width, h: r.height,
      inside: r.left >= c.left && r.right <= c.right && r.top >= c.top && r.bottom <= c.bottom, box: c.width };
  })()`;
  const fits = (b, d) => b.w <= b.client && b.scroll <= b.client && b.box <= b.column && b.inside
    && d.left >= 0 && d.top >= 0 && d.right <= d.w && d.bottom <= d.h && Math.abs(d.w - b.w) < 1 && Math.abs(d.h - b.h) < 1;
  let natural = null;
  const ratios = [];
  for (const px of [360, 730]) {
    console.log(`── wider than a ${px} px chat`);
    await page('Page.navigate', { url: `http://127.0.0.1:${port}/?theme=dark&wide=${px}` });
    await until("document.querySelector('[data-diagram-open]')");
    const b = await evaluate(BOX);
    const d = await evaluateIn('[data-diagram] iframe', DRAWN);
    natural = JSON.parse((await evaluate('window.__said')).find((m) => m.includes('"size"')));
    ratios.push(d?.ratio);
    ok('the drawing says its own size, wider than the chat', natural.w > 730, JSON.stringify(natural));
    ok('it is drawn no wider than the chat, with nothing to scroll sideways and all of it in sight', d && fits(b, d) && d.right - d.left > 0.9 * d.w,
      JSON.stringify([b, d]));
    ok('its box is as tall as the shrunk drawing', Math.abs(b.h - (natural.h * b.w) / natural.w) <= 1, JSON.stringify([b, natural]));
    await picture(`wide-${px}.png`);
  }
  ok('…in the same proportions at both widths', Math.abs(ratios[0] - ratios[1]) < 0.001, JSON.stringify(ratios));
  await evaluate('window.__column(500)');
  await until("document.querySelector('[data-diagram] iframe').getBoundingClientRect().width < 500", 3000);
  await new Promise((r) => setTimeout(r, 200));
  const refit = [await evaluate(BOX), await evaluateIn('[data-diagram] iframe', DRAWN)];
  ok('a chat made narrower fits it again', refit[0].w > 400 && fits(...refit), JSON.stringify(refit));

  console.log('── at its own size');
  await evaluate('window.__column(360)');
  await until("document.querySelector('[data-diagram] iframe').getBoundingClientRect().width < 360", 3000);
  // Something under the view that closes on Escape too, as the chat's own panes do.
  await evaluate("window.__under = 0; addEventListener('keydown', (e) => { if (e.key === 'Escape') window.__under++; }); true");
  const FULL = "!!document.querySelector('[data-diagram-full]')";
  const at = (selector, fx = 0.5, fy = 0.5) => evaluate(`(() => { const r = document.querySelector('${selector}').getBoundingClientRect(); return [r.left + r.width * ${fx}, r.top + r.height * ${fy}]; })()`);
  const open = async () => { await click(...await at('[data-diagram] iframe')); return until(FULL, 3000); };
  ok('a click on it opens the full-size view', await open());
  await page('Emulation.setDeviceMetricsOverride', { width: 800, height: 420, deviceScaleFactor: 1, mobile: false });
  let big = null;
  for (let i = 0; i < 100 && !(big?.svg > 0); i++) {
    await new Promise((r) => setTimeout(r, 100));
    big = await evaluateIn('[data-diagram-full] iframe', "document.querySelector('#d svg') ? " + DRAWN + ' : null');
  }
  ok('the drawing in it is at its natural width', big && big.w === natural.w && big.h === natural.h && Math.abs(big.svg - (natural.w - 20)) <= 1 && big.svg > 360,
    JSON.stringify([big, natural]));
  const view = await evaluate(`(() => {
    const f = document.querySelector('[data-diagram-full] iframe'), card = f.parentElement;
    card.scrollTo(1e5, 1e5);
    return { sandbox: f.getAttribute('sandbox'), same: f.srcdoc === document.querySelector('[data-diagram] iframe').srcdoc,
      at: [card.scrollLeft, card.scrollTop], end: [card.scrollWidth - card.clientWidth, card.scrollHeight - card.clientHeight] };
  })()`);
  ok('it scrolls both ways to the far corner', view.at[0] > 0 && view.at[1] > 0 && Math.abs(view.at[0] - view.end[0]) < 1 && Math.abs(view.at[1] - view.end[1]) < 1, JSON.stringify(view));
  ok('its frame is the same page, sandboxed to scripts alone', view.sandbox === 'allow-scripts' && view.same, JSON.stringify(view));
  await evaluate("document.querySelector('[data-diagram-full] iframe').parentElement.scrollTo(0, 0)");
  await picture('wide-full.png');
  // A click on the drawing is not a click beside it, and must not take the keyboard with it.
  await click(...await at('[data-diagram-full]'));
  const still = await evaluate(FULL);
  for (const type of ['keyDown', 'keyUp']) await page('Input.dispatchKeyEvent', { type, key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  ok('Escape closes it, also after a click on the drawing, and closes nothing under it',
    still && !(await evaluate(FULL)) && await evaluate('window.__under') === 0, JSON.stringify([still, await evaluate('window.__under')]));
  await open();
  await click(...await at('[data-diagram-full] button'));
  ok('the close button closes it', !(await evaluate(FULL)));
  await open();
  await click(...await at('[data-diagram-full]', 0.5, 0.01));
  ok('a click on the backdrop closes it', !(await evaluate(FULL)));
  ok('nothing on the page failed meanwhile', logs.filter((l) => !/favicon/.test(l)).length === 0, logs.join('\n    '));
  ok('mermaid was fetched from the panel\'s own files', mermaidHits > 0, String(mermaidHits));
  ws.close();
} finally {
  browser.kill();
  server.close();
}
if (failures) { console.error(`\n${failures} failed`); process.exit(1); }
console.log('\nall passed');
