#!/usr/bin/env node
/** A handover typed into in a real browser, as a desk and as a phone.
 *
 *     CHROME=/path/to/chrome node scripts/test-handover-ui.mjs [shots-dir]
 *
 *  `test-handover.mjs` reads the keys from strings; only a browser says what
 *  its own key presses, pastes and a phone keyboard's word-at-a-time typing
 *  turn into. This opens a chat with a sign-in handed over
 *  (`handover-harness.tsx`), on a stand-in computer whose page is a picture of
 *  a sign-in form, and checks what reaches that page:
 *
 *   - a click on the page's field gives the keyboard to it, with no box and no
 *     Send: each key goes as it is pressed, Backspace, Tab and Enter
 *     included, with no frame for a newer picture to refuse it by, and the
 *     paste shortcut pastes;
 *   - Next field and Paste leave the keys with the page, not on a button;
 *   - the field turns into a password field when the page's does;
 *   - the wheel scrolls the page once it has been clicked;
 *   - Full screen shows the page larger, where typing works the same;
 *   - on a phone a tap on the field brings the keyboard up by itself, what it
 *     composes arrives whole, a finger swiped over the page scrolls it, and
 *     Paste reads the clipboard;
 *   - Done tells the computer and the card becomes one line.
 *
 *  With a shots-dir it leaves `handover-card.png` and `handover-open.png` there.
 */
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { panelFonts } from './panel-fonts.mjs';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'handover-ui');
const shots = process.argv[2] ? resolve(process.argv[2]) : null;
const chrome = [
  process.env.CHROME,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].filter(Boolean).find((p) => existsSync(p));
if (!chrome) { console.error('no browser found — set CHROME to one'); process.exit(2); }

mkdirSync(out, { recursive: true });
if (shots) mkdirSync(shots, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'esbuild'), [
  'scripts/handover-harness.tsx', '--bundle', '--format=iife', '--jsx=automatic', '--target=es2022',
  `--outfile=${join(out, 'harness.js')}`, '--define:process.env.NODE_ENV="production"',
  '--define:import.meta.env.DEV=false', '--log-level=warning',
], { cwd: web, stdio: 'inherit' });
const html = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/harness.css">' + panelFonts()
  + '<style>html,body,#root{height:100%;margin:0}button,input,textarea{font:inherit;color:inherit}</style>'
  + '</head><body><div id="root"></div><script src="/frame.js"></script><script src="/harness.js"></script></body></html>';
// The page the agent's browser is on, photographed for the stand-in's frames.
const signIn = '<!doctype html><html><body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;'
  + 'background:#f0f4f9;font-family:Helvetica,Arial,sans-serif"><div style="background:#fff;border-radius:28px;padding:36px 40px;'
  + 'width:720px;display:flex;gap:36px;box-sizing:border-box"><div style="flex:1"><div style="width:40px;height:40px;border-radius:50%;'
  + 'background:#0b57d0"></div><h1 style="font-weight:400;font-size:34px;margin:22px 0 12px;color:#1f1f1f">Sign in</h1>'
  + '<p style="font-size:16px;color:#1f1f1f;margin:0">Use your account</p></div><div style="flex:1;padding-top:64px">'
  + '<input id="email" placeholder="Email or phone" style="width:100%;box-sizing:border-box;height:54px;border:1px solid #747775;'
  + 'border-radius:4px;padding:0 14px;font-size:16px"><p style="color:#0b57d0;font-size:14px;font-weight:600">Forgot email?</p>'
  + '<div style="display:flex;justify-content:flex-end;margin-top:36px"><span style="background:#0b57d0;color:#fff;border-radius:20px;'
  + 'padding:11px 24px;font-size:14px;font-weight:600">Next</span></div></div></div></body></html>';
// Served, not opened from disk: the clipboard is only there for a secure
// page, and localhost is one.
const server = createServer((req, res) => {
  const path = (req.url ?? '/').split('?')[0];
  const file = { '/harness.js': 'harness.js', '/harness.css': 'harness.css', '/frame.js': 'frame.js' }[path];
  if (file) {
    res.writeHead(200, { 'content-type': path.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(existsSync(join(out, file)) ? readFileSync(join(out, file)) : '');
    return;
  }
  res.writeHead(200, { 'content-type': 'text/html' });
  res.end(path === '/sign-in' ? signIn : html);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = `http://127.0.0.1:${server.address().port}`;

const browser = spawn(chrome, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=0', `--user-data-dir=${join(out, 'profile')}`, '--window-size=1280,900', 'about:blank'],
{ stdio: ['ignore', 'ignore', 'pipe'] });
const endpoint = await new Promise((done, fail) => {
  let buf = '';
  const timer = setTimeout(() => fail(new Error('the browser never said where it was listening')), 20000);
  browser.stderr.on('data', (d) => { buf += d; const m = buf.match(/ws:\/\/[^\s]+/); if (m) { clearTimeout(timer); done(m[0]); } });
});
const ws = new WebSocket(endpoint);
await new Promise((done, fail) => { ws.onopen = done; ws.onerror = fail; });
let id = 0;
const waiting = new Map();
ws.onmessage = (e) => {
  const m = JSON.parse(e.data);
  const w = waiting.get(m.id);
  if (!w) return;
  waiting.delete(m.id);
  m.error ? w.fail(new Error(m.error.message)) : w.done(m.result);
};
const cdp = (method, params = {}, sessionId) => new Promise((done, fail) => {
  const n = ++id; waiting.set(n, { done, fail }); ws.send(JSON.stringify({ id: n, method, params, sessionId }));
});
const tab = async () => {
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  return (m, p) => cdp(m, p, sessionId);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  · ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

/** What the page's fields hold after the actions, Tab moving to the next
 *  one, and the Enters: the page as the daemon would leave it. */
function onPage(actions) {
  const fields = [''];
  let enters = 0;
  for (const a of actions) {
    const at = fields.length - 1;
    if (a.type === 'text') fields[at] += a.text;
    else if (a.key === 'Backspace') fields[at] = [...fields[at]].slice(0, -1).join('');
    else if (a.key === 'Tab') fields.push('');
    else if (a.key === 'Enter') enters++;
  }
  return { fields, enters };
}

try {
  // ── the page the agent's browser is on ──────────────────────────────────
  {
    const page = await tab();
    await page('Emulation.setDeviceMetricsOverride', { width: 900, height: 600, deviceScaleFactor: 1, mobile: false });
    await page('Page.navigate', { url: `${origin}/sign-in` });
    await sleep(500);
    const r = await page('Runtime.evaluate', { returnByValue: true, expression:
      'JSON.stringify((({ left, top, width, height }) => ({ x: left / 900, y: top / 600, w: width / 900, h: height / 600 }))(document.getElementById("email").getBoundingClientRect()))' });
    const focus = { ...JSON.parse(r.result.value), secret: false };
    const shot = await page('Page.captureScreenshot', { format: 'jpeg', quality: 80 });
    writeFileSync(join(out, 'frame.js'),
      `window.__frame=${JSON.stringify(shot.data)};window.__size={w:900,h:600};window.__focus=${JSON.stringify(focus)};`);
  }

  // Opens the chat at a size and says where the page's field is on screen.
  const open = async (page, width, height, mobile) => {
    await page('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 2, mobile });
    await page('Emulation.setFocusEmulationEnabled', { enabled: true });
    await page('Page.navigate', { url: `${origin}/` });
    const e = async (expression) => {
      const r = await page('Runtime.evaluate', { expression: `(async () => { ${expression} })()`, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'threw');
      return r.result.value;
    };
    const up = await e(`
      for (let i = 0; i < 100; i++) {
        const img = document.querySelector('[data-handover-card] [data-handover-page] img');
        if (img && img.complete && img.naturalWidth) return true;
        await new Promise((r) => setTimeout(r, 100));
      }
      return false;`);
    return { e, up };
  };
  const fieldAt = (e, scope) => e(`
    const pic = document.querySelector('${scope} [data-handover-page]');
    const r = pic.getBoundingClientRect();
    const f = window.__focus;
    return { x: r.left + (f.x + f.w / 2) * r.width, y: r.top + (f.y + f.h / 2) * r.height, top: r.top, bottom: r.bottom };`);
  const inputs = (e) => e('return window.__inputs.slice()');
  const settle = () => sleep(250);
  const key = async (page, k) => {
    const named = { Backspace: [8, 'Backspace'], Tab: [9, 'Tab'], Enter: [13, 'Enter'] }[k];
    if (named) {
      const [code, name] = named;
      await page('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: name, code: name, windowsVirtualKeyCode: code,
        ...(name === 'Enter' ? { type: 'keyDown', text: '\r' } : {}) });
      await page('Input.dispatchKeyEvent', { type: 'keyUp', key: name, code: name, windowsVirtualKeyCode: code });
      return;
    }
    const upper = k.toUpperCase();
    await page('Input.dispatchKeyEvent', { type: 'keyDown', key: k, text: k, code: `Key${upper}`, windowsVirtualKeyCode: upper.charCodeAt(0) });
    await page('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code: `Key${upper}`, windowsVirtualKeyCode: upper.charCodeAt(0) });
  };
  const click = async (page, x, y) => {
    await page('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
    await page('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
    await page('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
  };
  const keysFocused = (e) => e('return !!document.activeElement?.matches("[data-handover-keys]")');

  // ── a desk: a mouse and a keyboard ──────────────────────────────────────
  {
    console.log('── desk (1280×900)');
    const page = await tab();
    await cdp('Browser.grantPermissions', { origin, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] });
    const { e, up } = await open(page, 1280, 900, false);
    ok('an open sign-in handover is a card in the chat, with the page in it', up);
    if (!up) throw new Error('no card');
    const words = await e('return document.querySelector("[data-handover-card]").textContent');
    ok('the card says what it is and where, and has no box to type in and no Send',
      /A sign-in for you/.test(words) && /accounts\.google\.com/.test(words) && !/Send/.test(words)
      && !(await e('return [...document.querySelectorAll("[data-handover-card] input")].some((i) => i.offsetWidth > 2)')), words);
    if (shots) {
      await e('document.querySelector("[data-handover-card]").scrollIntoView({ block: "center" })');
      await sleep(300);
      writeFileSync(join(shots, 'handover-card.png'), Buffer.from((await page('Page.captureScreenshot', { format: 'png' })).data, 'base64'));
    }

    const at = await fieldAt(e, '[data-handover-card]');
    await click(page, at.x, at.y);
    await settle();
    let got = await inputs(e);
    ok('a click on the page\'s field goes to the page as a tap there',
      got.length === 1 && got[0].type === 'tap' && got[0].x > 0.5 && got[0].y > 0.3 && got[0].y < 0.6, JSON.stringify(got));
    ok('…and the keyboard is the page\'s at once', await keysFocused(e));
    ok('…said under the page', /Your keys go to the page/.test(await e('return document.querySelector("[data-handover-card]").textContent')));

    for (const k of ['m', 'e', 'x', 'Backspace', 'Backspace', 'Backspace']) await key(page, k);
    await key(page, 'Backspace'); // nothing typed here now: it deletes what the page held before
    await settle();
    got = (await inputs(e)).slice(1);
    ok('each key reaches the page as it is pressed, a Backspace with nothing typed too',
      got.map((a) => a.text ?? a.key).join() === 'm,e,x,Backspace,Backspace,Backspace,Backspace', JSON.stringify(got));
    ok('…the keys naming no frame, the click the one it was made on',
      got.every((a) => a.frame === undefined) && (await inputs(e))[0].frame === 7, JSON.stringify(await inputs(e)));

    await page('Runtime.evaluate', { expression: 'navigator.clipboard.writeText("me@example.com")', awaitPromise: true });
    await page('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: 'v', code: 'KeyV', windowsVirtualKeyCode: 86, modifiers: 4, commands: ['paste'] });
    await page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'v', code: 'KeyV', windowsVirtualKeyCode: 86, modifiers: 4 });
    await settle();
    got = await inputs(e);
    ok('the paste shortcut pastes into the page\'s field', got.at(-1)?.text === 'me@example.com', JSON.stringify(got.at(-1)));

    await key(page, 'Tab');
    await settle();
    await e('window.__focus = { ...window.__focus, secret: true }');
    await sleep(500);
    ok('Tab goes to the page, and the keyboard stays with it', (await inputs(e)).at(-1)?.key === 'Tab' && await keysFocused(e));
    ok('a password field on the page makes ours one, so nothing typed shows or is remembered',
      await e('return document.querySelector("[data-handover-keys]").type') === 'password');
    for (const k of ['p', 'w']) await key(page, k);
    await key(page, 'Enter');
    await settle();
    got = await inputs(e);
    ok('the password goes key by key and Enter sends the form', got.slice(-3).map((a) => a.text ?? a.key).join() === 'p,w,Enter',
      JSON.stringify(got.slice(-3)));
    const filled = onPage(got.filter((a) => a.type !== 'tap'));
    ok('the page\'s fields end up holding what was typed', filled.fields.join('|') === 'me@example.com|pw' && filled.enters === 1,
      JSON.stringify(filled));

    await page('Input.dispatchMouseEvent', { type: 'mouseWheel', x: at.x, y: at.y, deltaX: 0, deltaY: 240 });
    await sleep(400);
    got = (await inputs(e)).filter((a) => a.type === 'scroll');
    ok('the wheel over a page that has been clicked scrolls it the way it turned',
      got.length >= 1 && got.every((a) => a.dy > 0 && a.dx === 0), JSON.stringify(got));

    // The chips pressed with the mouse, as a person would: the keys stay with
    // the page, and Enter is the page's, not the button's again.
    const chip = async (label) => {
      const c = await e(`const b = [...document.querySelectorAll("[data-handover-card] button")].find((x) => x.textContent.trim() === ${JSON.stringify(label)});
        const r = b.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 };`);
      await click(page, c.x, c.y);
      await settle();
    };
    const before = (await inputs(e)).length;
    await chip('Next field');
    await key(page, 'q');
    await chip('Paste');
    await key(page, 'Enter');
    await settle();
    got = (await inputs(e)).slice(before);
    ok('after Next field and Paste the keys still go to the page, and Enter is the page\'s',
      got.map((a) => a.text ?? a.key).join() === 'Tab,q,me@example.com,Enter' && await keysFocused(e), JSON.stringify(got));

    await e('[...document.querySelectorAll("[data-handover-card] button")].find((b) => b.textContent.includes("Full screen")).click()');
    await sleep(800);
    const views = await e('return document.querySelectorAll("[data-handover]").length');
    const full = await e('const p = document.querySelector("[data-handover-page]").getBoundingClientRect(); return { w: p.width, h: p.height }');
    ok('Full screen shows the page larger, and only there', views === 1 && full.w > 700, JSON.stringify({ views, full }));
    if (shots) {
      await sleep(300);
      writeFileSync(join(shots, 'handover-open.png'), Buffer.from((await page('Page.captureScreenshot', { format: 'png' })).data, 'base64'));
    }
    await e('window.__focus = { ...window.__focus, secret: false }');
    const big = await fieldAt(e, '');
    await click(page, big.x, big.y);
    await key(page, 'z');
    await settle();
    got = await inputs(e);
    ok('typing in the larger view works the same', got.at(-2)?.type === 'tap' && got.at(-1)?.text === 'z', JSON.stringify(got.slice(-2)));
  }

  // ── a phone: a finger and a keyboard on the screen ──────────────────────
  {
    console.log('── phone (390×844)');
    const page = await tab();
    await page('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
    const { e, up } = await open(page, 390, 844, true);
    ok('the card is in the chat on a phone', up);
    if (!up) throw new Error('no card');
    await e('document.querySelector("[data-handover-card]").scrollIntoView({ block: "center" })');
    await sleep(200);
    const at = await fieldAt(e, '[data-handover-card]');
    await page('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: at.x, y: at.y }] });
    await page('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await settle();
    let got = await inputs(e);
    ok('a tap on the page\'s field is a tap there', got.length === 1 && got[0].type === 'tap', JSON.stringify(got));
    ok('…and brings the keyboard up by itself, at the field', await keysFocused(e)
      && await e(`const k = document.querySelector('[data-handover-keys]').getBoundingClientRect(); return Math.abs(k.top - ${at.y}) < 4`));

    // A phone keyboard composes a word and then puts it down, corrected.
    await page('Input.insertText', { text: 'a' });
    await page('Input.imeSetComposition', { text: 'he', selectionStart: 2, selectionEnd: 2 });
    await settle();
    await page('Input.imeSetComposition', { text: 'hel', selectionStart: 3, selectionEnd: 3 });
    await page('Input.insertText', { text: 'hello' });
    await settle();
    got = await inputs(e);
    ok('what the keyboard composes reaches the page as it goes, and the word it puts down is the word on the page',
      onPage(got.slice(1)).fields.join('|') === 'ahello' && got.length > 3, JSON.stringify(got.slice(1)));

    await e('window.__paste = "me@example.com"; navigator.clipboard.writeText(window.__paste)');
    await e('[...document.querySelectorAll("[data-handover-card] button")].find((b) => b.textContent.trim() === "Paste").click()');
    await settle();
    ok('Paste types what is on the clipboard', (await inputs(e)).at(-1)?.text === 'me@example.com');

    const swipe = async (y0, y1) => {
      await page('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: at.x, y: y0 }] });
      for (let i = 1; i <= 6; i++) {
        await page('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: at.x, y: y0 + ((y1 - y0) * i) / 6 }] });
      }
      await page('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    };
    await swipe(at.y + 30, at.y - 30);
    await settle();
    got = await inputs(e);
    ok('a finger swiped up over the page scrolls it down', got.at(-1)?.type === 'scroll' && got.at(-1).dy > 0, JSON.stringify(got.at(-1)));

    await e('[...document.querySelectorAll("[data-handover-card] button")].find((b) => b.textContent.trim() === "Done").click()');
    await sleep(400);
    const fin = await e('return { finished: window.__finished, card: !!document.querySelector("[data-handover-card]"), line: document.querySelector("[data-handover-closed]")?.textContent }');
    ok('Done tells the computer, and the card becomes one line', fin.finished?.cancel === false && !fin.card && /Signed in/.test(fin.line ?? ''),
      JSON.stringify(fin));
  }
} finally {
  ws.close();
  const gone = new Promise((done) => browser.once('exit', done));
  browser.kill();
  await gone;
  server.close();
}

if (shots) console.log(`\npictures in ${shots}`);
console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
