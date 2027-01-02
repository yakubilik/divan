#!/usr/bin/env node
/** The Terminal tab against a real daemon, in a real browser, with xterm.js.
 *
 *     node scripts/e2e-term-browser.mjs '<panel url from `divan web --no-open`>' [shot-dir]
 *
 *  Not part of `npm test` — it needs a running daemon and a Chrome. A
 *  throwaway daemon does: build the panel (`npm run build`), then
 *
 *     cd daemon && DIVAN_HOME=/tmp/d DIVAN_PORT=8911 .venv/bin/python -m divan serve --bind 127.0.0.1
 *     DIVAN_HOME=/tmp/d DIVAN_PORT=8911 .venv/bin/python -m divan web --no-open
 *
 *  and set `terminal = true` in /tmp/d/config.toml: a new install starts with
 *  the terminal off, and every `term.*` would answer `terminal_disabled`.
 *
 *  Pressed: Machine › Terminal (a shell opens, the prompt is drawn), `echo hi`
 *  and Enter (`hi` comes back), the window made smaller (`stty size` in the
 *  shell reports the new grid), `+` and the new tab's × (the daemon's log then
 *  says `term … killed: closed`). Leaves `terminal.png` in the shot dir. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { checker, launch, web } from './walk-browser.mjs';

const panel = process.argv[2];
if (!panel) { console.error('usage: e2e-term-browser.mjs <panel url> [shot-dir]'); process.exit(2); }
const shots = resolve(process.argv[3] || join(web, '.test-build', 'e2e-term'));
mkdirSync(shots, { recursive: true });

const { ok, done } = checker();
const b = await launch('e2e-term-browser', { at: panel });
const { page } = b;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (expr) => (await page('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }))?.result?.value;
async function until(expr, ms = 15000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await js(expr)) return true; await sleep(200); }
  return false;
}
/** What the shell in front shows, row by row, read off xterm's own buffer. */
const screenText = () => js(`(() => {
  const rows = document.querySelector('[data-shell-pane][aria-hidden="false"] .xterm-rows');
  return rows ? [...rows.children].map((r) => r.textContent.replace(/\\u00a0/g, ' ')).join('\\n') : '';
})()`);
async function typeLine(text) {
  await js(`document.querySelector('[data-shell-pane][aria-hidden="false"] textarea')?.focus()`);
  await page('Input.insertText', { text });
  await page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' });
  await page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
}
const setSize = (width, height) => page('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });

try {
  await setSize(1440, 900);
  const u = new URL(panel);
  await page('Page.navigate', { url: `${u.origin}/machine/machines${u.hash}` });
  ok('the panel came up on Machine', await until(`!!document.querySelector('[aria-label="Machine"]')`));
  await until(`[...document.querySelectorAll('.dv-dot')].length >= 0 && document.body.textContent.length > 100`);
  await sleep(1500);

  await js(`[...document.querySelectorAll('[aria-label="Machine"] button')].find((b) => b.textContent.trim().startsWith('Terminal')).click()`);
  ok('clicking Terminal draws an xterm', await until(`!!document.querySelector('[data-shell-pane][aria-hidden="false"] .xterm-rows')`));
  ok('…and the shell’s prompt appears in it', await until(`(() => {
    const r = document.querySelector('[data-shell-pane][aria-hidden="false"] .xterm-rows');
    return r && r.textContent.replace(/\\u00a0/g, ' ').trim().length > 0;
  })()`), await screenText());
  await sleep(1500);

  await typeLine('echo hi');
  ok('echo hi + Enter prints hi back', await until(`(() => {
    const r = document.querySelector('[data-shell-pane][aria-hidden="false"] .xterm-rows');
    return r && [...r.children].some((l) => l.textContent.replace(/\\u00a0/g, ' ').trim() === 'hi');
  })()`), await screenText());

  await typeLine('clear; stty size');
  await sleep(800);
  const before = (await screenText()).match(/^(\d+) (\d+)\s*$/m);
  await setSize(1000, 700);
  await sleep(800);
  await typeLine('clear; stty size');
  await sleep(800);
  const after = (await screenText()).match(/^(\d+) (\d+)\s*$/m);
  ok('resizing the window resizes the shell’s pty (stty size moves)',
    before && after && (before[1] !== after[1] || before[2] !== after[2]),
    `${before?.[0]} → ${after?.[0]}`);
  const grid = await js(`(() => { const t = document.querySelector('[data-shell-pane][aria-hidden="false"] .xterm-screen'); return t ? t.getBoundingClientRect().width : 0; })()`);
  ok('…to the grid xterm drew', !!after && Number(after[2]) > 20, `${after?.[0]} in ${grid}px`);
  await setSize(1440, 900);
  await sleep(800);

  await js(`document.querySelector('button[aria-label="Open another shell"]').click()`);
  ok('+ opens a second tab', await until(`document.querySelectorAll('[role="tab"]').length === 2`));
  ok('…with its own prompt', await until(`(() => {
    const r = document.querySelector('[data-shell-pane][aria-hidden="false"] .xterm-rows');
    return r && r.textContent.replace(/\\u00a0/g, ' ').trim().length > 0;
  })()`));
  await js(`document.querySelectorAll('[role="tab"]')[1].parentElement.querySelector('button[aria-label^="Close"]').click()`);
  ok('× closes it', await until(`document.querySelectorAll('[role="tab"]').length === 1`));

  await typeLine('clear; echo hi; ls -d /usr/bin');
  await sleep(1000);
  const shot = await page('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(shots, 'terminal.png'), Buffer.from(shot.data, 'base64'));
  console.log(`  · ${join(shots, 'terminal.png')}`);
} finally {
  await b.close();
}
process.exit(done());
