#!/usr/bin/env node
/** The send disc and the dictation glow when their effect does not come.
 *
 *     cd web && npm test
 *
 *  metal-fx and voice-glow are stand-ins here, told to fail: a fetch that is
 *  refused, a ring that never draws its first frame (metal-fx keeps its own
 *  element invisible until then), one that throws. What the real ones draw is
 *  checked in a browser by `test-send-disc-ui.mjs`.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'send-disc');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/SendButton.tsx', 'src/components/Voice.tsx', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)
    .replace(/import\('(metal-fx|voice-glow)'\)/g, "globalThis.__fetch('$1')"));
}

const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/', pretendToBeVisual: true });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
  localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
dom.window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });

const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const load = (p) => import(pathToFileURL(join(out, 'src/components', p)));
const { SendButton } = await load('SendButton.js');
const { VoiceGlow } = await load('Voice.js');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

/** What the next fetch of an effect does, and how many there were. */
let answer = 'refused';
let asked = 0;
let throws = false;
const Ring = ({ children }) => {
  if (throws) throw new Error('metal-fx: WebGL2 not supported');
  return h('div', { 'data-effect': '', style: { visibility: 'hidden', opacity: 0 } }, children);
};
globalThis.__fetch = async () => {
  asked++;
  if (answer === 'refused') throw new TypeError('Failed to fetch dynamically imported module');
  return { MetalFx: Ring, VoiceBeam: Ring };
};

const el = document.getElementById('root');
const root = createRoot(el);
const draw = (node) => act(async () => { root.render(node); });
const wait = (ms) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const disc = (mode, key = 1) => h(SendButton, { key, size: 36, glyph: 16, mode, disabled: mode === 'idle', onClick() {}, label: 'Send' });
const button = () => el.querySelector('button.dv-send');
const effect = () => el.querySelector('[data-effect]');
/** Seen: neither it nor anything it stands in is hidden. */
const seen = () => {
  for (let x = button(); x; x = x.parentElement) {
    const cs = dom.window.getComputedStyle(x);
    if (cs.visibility === 'hidden' || cs.opacity === '0' || cs.display === 'none') return false;
  }
  return !!button();
};

console.log('── the send disc');
await draw(disc('stop'));
await wait(120);
ok('a ring that cannot be fetched leaves the button', seen() && !effect() && asked === 1, `asked ${asked}`);
answer = 'here';
await draw(disc('idle'));
const same = button();
await draw(disc('stop'));
await wait(120);
ok('…and is asked for again the next time the disc lights', asked === 2 && !!effect(), `asked ${asked}`);
ok('a ring that never draws its first frame does not hide the button', seen());
ok('the button is one element from quiet to lit, so it keeps the focus', button() === same);
await draw(disc('stop', 2));
ok('another chat\'s disc is there at once, its ring not yet: the last ring\'s context is still going', seen() && !effect());
await wait(120);
ok('…and the ring follows', !!effect() && asked === 2);
await act(async () => { root.render(disc('idle', 2)); });
await act(async () => { root.render(disc('stop', 2)); });
ok('nor is it there straight after a send that goes on to Stop', seen() && !effect());
await wait(120);
throws = true;
const log = console.error;
console.error = () => {};
await draw(disc('stop', 3));
await wait(120);
console.error = log;
throws = false;
ok('a ring that throws leaves the button', seen() && !effect());

console.log('── the dictation glow');
answer = 'refused';
asked = 0;
const glow = (on) => h(VoiceGlow, { on, radius: 28 });
await draw(null);
await draw(glow(false));
ok('nothing is fetched before a dictation', asked === 0);
await draw(glow(true));
await wait(20);
ok('a glow that cannot be fetched draws nothing', asked === 1 && !effect());
answer = 'here';
await draw(glow(false));
await draw(glow(true));
await wait(20);
ok('…and the next dictation has it', asked === 2 && !!effect(), `asked ${asked}`);
await draw(glow(false));
ok('it stays to fade out', !!effect());

await act(async () => root.unmount());
if (failures) { console.error(`\n${failures} failed`); process.exit(1); }
console.log('\nall passed');
process.exit(0);
