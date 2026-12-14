#!/usr/bin/env node
/** Dropdown and pill menu viewport clamping on the company board:
 *
 *     cd web && npm test
 *
 *  Mounts `Chip` (`useDrop`) and `FiltersMenu` / `DisplayMenu` (`PillMenu`) in
 *  jsdom with measured anchor and menu rects at 1440x900, 1024x768 and 390x844,
 *  both when there is room and when the trigger sits next to the right or
 *  bottom edge of the window with a long epic label.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'board-menus');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  \u2713 ${name}`); return; }
  failures++;
  console.error(`  \u2717 ${name}${detail ? `\n    ${detail}` : ''}`);
}

// audit: language-data — long epic title from ticket #182
const LONG_EPIC = 'Pilot ilk s\u00fcr\u00fcm (14 Ara toplant\u0131s\u0131) ve \u00e7ok daha uzun bir ba\u015fl\u0131k';
// audit: end-language-data

// ── build ───────────────────────────────────────────────────────────────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/components/BoardCreate.tsx', 'src/components/BoardMenus.tsx', 'src/screens/Machine.tsx', 'src/vite-env.d.ts',
  '--outDir', '.test-build/board-menus', '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });

for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
      spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
    )));
}
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── document ────────────────────────────────────────────────────────────────

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/board', pretendToBeVisual: true,
});
const w = dom.window;
w.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
for (const name of Object.getOwnPropertyNames(w)) {
  if (name in globalThis) continue;
  try { globalThis[name] = w[name]; } catch { /* host property */ }
}
for (const name of ['window', 'document', 'location', 'history', 'localStorage',
                    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
                    'Node', 'Element', 'HTMLElement', 'Event', 'KeyboardEvent', 'MouseEvent']) {
  try { globalThis[name] = w[name]; } catch { /* host property */ }
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const setViewport = (vw, vh) => {
  Object.defineProperty(w, 'innerWidth', { value: vw, configurable: true, writable: true });
  Object.defineProperty(w, 'innerHeight', { value: vh, configurable: true, writable: true });
};

let anchorRect = { left: 200, top: 100, right: 320, bottom: 136, width: 120, height: 36 };
let menuWidth = 220;
let pillRect = { left: 200, top: 12, right: 288, bottom: 48, width: 88, height: 36 };
let pillBodyHeight = 216;

const origRect = w.HTMLElement.prototype.getBoundingClientRect;
w.HTMLElement.prototype.getBoundingClientRect = function () {
  if (this.classList?.contains('dv-cb-chipslot') || this.classList?.contains('dv-whose-slot')) return anchorRect;
  if (this.classList?.contains('dv-menu')) return { left: 0, top: 0, right: menuWidth, bottom: 160, width: menuWidth, height: 160 };
  if (this.classList?.contains('dv-cb-slot')) return pillRect;
  if (this.classList?.contains('dv-cb-ghost')) return { left: pillRect.left, top: pillRect.top, right: pillRect.right, bottom: pillRect.bottom, width: pillRect.width, height: pillRect.height };
  return origRect.call(this);
};
Object.defineProperty(w.HTMLElement.prototype, 'offsetHeight', {
  configurable: true,
  get() { return this.classList?.contains('dv-cb-menu') ? pillBodyHeight : 0; },
});

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { Chip } = await load('src/components/BoardCreate.js');
const { FiltersMenu, DisplayMenu } = await load('src/components/BoardMenus.js');
const { ComputerPicker } = await load('src/screens/Machine.js');
const { useFleet } = await load('src/lib/fleet.js');
const { NO_FILTER } = await load('src/lib/board.js');

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act;
const h = React.createElement;
const host = w.document.getElementById('root');
const root = createRoot(host);

// ── useDrop / Chip ──────────────────────────────────────────────────────────

console.log('\u2500\u2500 useDrop and Chip clamp rendered width and height inside the viewport');

const mountChip = async () => {
  await act(async () => {
    root.render(h(Chip, {
      name: 'Epic',
      text: LONG_EPIC,
      value: 'e1',
      onPick: () => {},
      choices: [{ value: '', label: 'None' }, { value: 'e1', label: LONG_EPIC }],
    }));
  });
};

setViewport(1440, 900);
anchorRect = { left: 200, top: 100, right: 320, bottom: 136, width: 120, height: 36 };
menuWidth = 220;
await mountChip();
await act(async () => { host.querySelector('button.dv-cb-chip').click(); });
let menu = host.querySelector('.dv-menu');
ok('keeps its natural anchor position when there is room',
  parseFloat(menu.style.left) === 200 && parseFloat(menu.style.top) === 142);
await act(async () => { host.querySelector('button.dv-cb-chip').click(); });

for (const [vw, vh, ax] of [[1440, 900, 1202], [1024, 768, 840], [390, 844, 260]]) {
  setViewport(vw, vh);
  anchorRect = { left: ax, top: 290, right: ax + 148, bottom: 326, width: 148, height: 36 };
  menuWidth = 320;
  await mountChip();
  await act(async () => { host.querySelector('button.dv-cb-chip').click(); });
  menu = host.querySelector('.dv-menu');
  const left = parseFloat(menu.style.left);
  const maxW = parseFloat(menu.style.maxWidth);
  const top = parseFloat(menu.style.top);
  const maxH = parseFloat(menu.style.maxHeight);
  const choice = menu.querySelectorAll('[role=menuitemradio]')[1];
  const chipText = host.querySelector('button.dv-cb-chip .t');
  ok(`at ${vw}x${vh} near the right edge, long-label Epic menu stays within 0..${vw} and 0..${vh} and exposes full hover title`,
    left >= 12 && left + menuWidth <= vw - 12 && maxW <= vw - 24
    && top >= 12 && top + maxH <= vh - 12
    && choice.title === LONG_EPIC && chipText.title === LONG_EPIC,
    JSON.stringify({ left, right: left + menuWidth, maxW, top, maxH, title: choice?.title }));
  await act(async () => { host.querySelector('button.dv-cb-chip').click(); });
}

// Near the bottom edge at 390x844: opens upward and stays inside 0..844.
setViewport(390, 844);
anchorRect = { left: 260, top: 760, right: 374, bottom: 804, width: 114, height: 44 };
menuWidth = 320;
await mountChip();
await act(async () => { host.querySelector('button.dv-cb-chip').click(); });
menu = host.querySelector('.dv-menu');
const bottom = parseFloat(menu.style.bottom);
const upMaxH = parseFloat(menu.style.maxHeight);
ok('at 390x844 near the bottom-right corner, useDrop flips upward and stays within 0..390 and 0..844',
  menu.style.top === 'auto' && bottom >= 12 && 844 - bottom - upMaxH >= 12
  && parseFloat(menu.style.left) >= 12 && parseFloat(menu.style.left) + menuWidth <= 390 - 12,
  JSON.stringify({ left: menu.style.left, bottom, upMaxH }));

// ── PillMenu (Filters & Display) ────────────────────────────────────────────

console.log('\u2500\u2500 PillMenu (Filters and Display) clamps near right and bottom edges');

const mountPills = async () => {
  await act(async () => {
    root.render(h('div', null,
      h(FiltersMenu, { filter: NO_FILTER, items: [], people: [], onChange: () => {} }),
      h(DisplayMenu, { order: 'manual', hidden: [], onOrder: () => {}, onHidden: () => {} }),
    ));
  });
};

setViewport(1440, 900);
pillRect = { left: 960, top: 12, right: 1048, bottom: 48, width: 88, height: 36 };
pillBodyHeight = 216;
await mountPills();
await act(async () => { host.querySelector('[data-menu=filters] .dv-cb-box .dv-cb-pill').click(); });
let liquid = host.querySelector('[data-menu=filters] .dv-cb-liquid');
let box = host.querySelector('[data-menu=filters] .dv-cb-box');
ok('keeps zero shift when there is room to grow down and right',
  !liquid.style.left && !liquid.style.top && parseFloat(box.style.width) === 236);
await act(async () => { host.querySelector('[data-menu=filters] .dv-cb-box .dv-cb-pill').click(); });

for (const [vw, vh, px, py, pw, ph] of [
  [1440, 900, 1340, 12, 88, 36],
  [1440, 900, 1340, 840, 88, 36],
  [390, 844, 284, 52, 44, 44],
  [390, 844, 334, 788, 44, 44],
]) {
  setViewport(vw, vh);
  pillRect = { left: px, top: py, right: px + pw, bottom: py + ph, width: pw, height: ph };
  pillBodyHeight = 216;
  await mountPills();
  for (const which of ['filters', 'display']) {
    await act(async () => { host.querySelector(`[data-menu=${which}] .dv-cb-box .dv-cb-pill`).click(); });
    liquid = host.querySelector(`[data-menu=${which}] .dv-cb-liquid`);
    box = host.querySelector(`[data-menu=${which}] .dv-cb-box`);
    const lx = parseFloat(liquid.style.left || '0');
    const ly = parseFloat(liquid.style.top || '0');
    const bx = parseFloat(box.style.left || '0');
    const by = parseFloat(box.style.top || '0');
    const bw = parseFloat(box.style.width);
    const bh = parseFloat(box.style.height);
    const realLeft = px + lx + bx;
    const realRight = realLeft + bw;
    const realTop = py + ly + by;
    const realBottom = realTop + bh;
    ok(`${which} at (${px},${py}) in ${vw}x${vh} opens inside [12..${vw - 12}] x [12..${vh - 12}]`,
      realLeft >= 12 && realRight <= vw - 12 && realTop >= 12 && realBottom <= vh - 12,
      JSON.stringify({ realLeft, realRight, realTop, realBottom }));
    await act(async () => { host.querySelector(`[data-menu=${which}] .dv-cb-box .dv-cb-pill`).click(); });
  }
}

// ── ComputerPicker (2 computers vs 4+ computers with long names) ────────────

console.log('\u2500\u2500 ComputerPicker switches to compact dropdown for 3+ computers and keeps names ellipsized');

const hostSlot = (name, status = 'online') => ({ cfg: { name }, info: { name }, status, chats: [], groups: [] });
useFleet.setState({
  hosts: { studio: hostSlot('Studio-MacBook-Pro'), mini: hostSlot('Mini-Server', 'offline') },
  order: ['studio', 'mini'],
  focus: 'studio',
  ready: true,
});
await act(async () => { root.render(h(ComputerPicker)); });
ok('2 computers render as a 2-segment control with ellipsized .dv-seg-name spans',
  !!host.querySelector('.dv-seg') && host.querySelectorAll('.dv-seg .dv-seg-name').length === 2);

useFleet.setState({
  hosts: {
    mb: hostSlot('MacBook'),
    win: hostSlot('Windows'),
    navi: hostSlot('Navi-MacBook-Pro'),
    yakup: hostSlot('Yakup-MacBook-Pro'),
  },
  order: ['mb', 'win', 'navi', 'yakup'],
  focus: 'navi',
  ready: true,
});
setViewport(1440, 900);
anchorRect = { left: 16, top: 92, right: 208, bottom: 128, width: 192, height: 36 };
menuWidth = 220;
await act(async () => { root.render(h(ComputerPicker)); });
const whoseBtn = host.querySelector('button.dv-whose-pick');
ok('4 computers render as a compact single-button dropdown picker instead of wrapping segments',
  !host.querySelector('.dv-seg') && !!whoseBtn && whoseBtn.textContent.trim() === 'Navi-MacBook-Pro');
await act(async () => { whoseBtn.click(); });
const whoseMenu = host.querySelector('.dv-whose-slot .dv-menu');
const choices = [...whoseMenu.querySelectorAll('[role=menuitemradio]')];
ok('opening 4-computer picker lists all 4 computers inside viewport and selects another computer',
  choices.length === 4 && parseFloat(whoseMenu.style.left) >= 12
  && choices.map((c) => c.title).join(',') === 'MacBook,Windows,Navi-MacBook-Pro,Yakup-MacBook-Pro');
await act(async () => { choices[3].click(); });
ok('picking a computer updates fleet focus and closes the menu',
  useFleet.getState().focus === 'yakup' && !host.querySelector('.dv-whose-slot .dv-menu'));

await act(async () => { root.unmount(); });
rmSync(out, { recursive: true, force: true });
console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
