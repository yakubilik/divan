#!/usr/bin/env node
/** The panel draws agents in the looks the computer lists (`agent.looks`,
 *  docs/AGENT-ART.md), not in a list compiled into it.
 *
 *     cd web && npm test
 *
 *  The roster's look picker and sprites, mounted into jsdom over one computer
 *  whose list has the two posed defaults and a look its own pack added. What
 *  is checked: the picker offers exactly the listed looks, the pack's among
 *  them, by their labels; each picture is fetched from that computer's
 *  `/agent-art` by the file name the list gave, with the list's version in the
 *  address and the token in a header (never in the address); a figure is drawn
 *  in the pose of its state; a new version is fetched again while the same
 *  version is not; and the fleet asks for the list with the roster.
 */
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'agent-looks');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/', pretendToBeVisual: true,
});
const g = globalThis;
for (const k of ['window', 'document', 'navigator', 'HTMLElement', 'Node', 'localStorage', 'sessionStorage',
                 'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame', 'matchMedia']) {
  if (dom.window[k] !== undefined) Object.defineProperty(g, k, { value: dom.window[k], configurable: true, writable: true });
}
g.window.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
g.matchMedia = g.window.matchMedia;
g.IS_REACT_ACT_ENVIRONMENT = true;

// What the computer is asked for, and what it answers: a PNG's bytes, which
// become a local address an <img> can draw.
const asked = [];
let made = 0;
g.fetch = async (url, init = {}) => {
  asked.push({ url: String(url), auth: init.headers?.Authorization ?? null });
  return new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), { status: 200, headers: { 'content-type': 'image/png' } });
};
URL.createObjectURL = () => `blob:art-${++made}`;

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
await build({
  stdin: {
    contents: `export { CharacterGrid, AgentFigure, AgentFace } from './src/components/Roster';
               export { useFleet } from './src/lib/fleet';
               export { createElement } from 'react';
               export { createRoot } from 'react-dom/client';
               export { act } from 'react';`,
    resolveDir: web, loader: 'tsx',
  },
  bundle: true, format: 'esm', platform: 'browser', outfile: join(out, 'looks.mjs'), jsx: 'automatic',
  loader: { '.png': 'text', '.svg': 'text', '.css': 'empty', '.woff2': 'empty' },
  define: { 'process.env.NODE_ENV': '"development"', 'import.meta.env.DEV': 'false' }, logLevel: 'error',
});
const M = await import(pathToFileURL(join(out, 'looks.mjs')).href);
const h = M.createElement;

const KEY = 'studio';
const looks = (version) => ({ version, looks: [
  { id: 'doctor', label: 'Doctor', posed: true, head: 'head-doctor.png',
    poses: { face: 'doctor-face.png', front: 'doctor-front.png', back: 'doctor-back.png', 'walk-front': 'doctor-walk-front.png' } },
  { id: 'engineer', label: 'Engineer', posed: true, head: 'head-engineer.png',
    poses: { face: 'engineer-face.png', front: 'engineer-front.png', back: 'engineer-back.png', 'walk-front': 'engineer-walk-front.png' } },
  // Added by a pack in that computer's home (<DIVAN_HOME>/agent-art/looks.json).
  { id: 'pirate', label: 'Pirate', posed: false, head: 'head-pirate.png', poses: { face: 'pirate.png' } },
] });
const stand = (version) => M.useFleet.setState({ hosts: { [KEY]: {
  cfg: { host: '100.64.0.1', port: 8765, token: 'sekrit-token' }, status: 'online', residents: [], looks: looks(version),
} } });

const settle = async () => { await M.act(async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 0)); }); };
const container = document.getElementById('root');
const root = M.createRoot(container);
const draw = async (el) => { await M.act(async () => { root.render(el); }); await settle(); };

try {
  console.log('── the look picker');
  stand('v1');
  let picked = null;
  await draw(h(M.CharacterGrid, { hostKey: KEY, value: 'doctor', onPick: (c) => { picked = c; } }));
  const buttons = [...container.querySelectorAll('button')];
  ok(`it offers exactly the computer's looks, the pack's among them (${buttons.map((b) => b.getAttribute('aria-label')).join(', ')})`,
    buttons.map((b) => b.getAttribute('aria-label')).join() === 'Doctor,Engineer,Pirate');
  const pirate = buttons.find((b) => b.getAttribute('aria-label') === 'Pirate');
  await M.act(async () => { pirate.click(); });
  ok('a look a pack added can be picked', picked === 'pirate', String(picked));
  const srcs = [...container.querySelectorAll('img')].map((i) => i.getAttribute('src'));
  ok(`every figure is drawn from a picture fetched from the computer (${srcs.join(', ')})`,
    srcs.length === 3 && srcs.every((s) => /^blob:art-\d+$/.test(s ?? '')));
  const urls = asked.map((a) => a.url);
  ok(`each by the file the list named, its version in the address (${urls.join(' ')})`,
    ['doctor-face.png', 'engineer-face.png', 'pirate.png'].every((n) => urls.includes(`http://100.64.0.1:8765/agent-art?name=${n}&v=v1`)));
  ok('the token rides in a header, never in the address',
    asked.every((a) => a.auth === 'Bearer sekrit-token' && !a.url.includes('sekrit')));

  console.log('── sprites by state, cached by version');
  asked.length = 0;
  await draw(h('div', null,
    h(M.AgentFigure, { hostKey: KEY, r: { character: 'engineer' }, state: 'working' }),
    h(M.AgentFigure, { hostKey: KEY, r: { character: 'doctor' }, state: 'news' }),
    h(M.AgentFace, { hostKey: KEY, r: { character: 'pirate' }, state: 'idle' })));
  ok(`a posed look is drawn in its state's pose and a head is the look's head (${asked.map((a) => a.url.split('name=')[1]).join(', ')})`,
    ['engineer-back.png&v=v1', 'doctor-walk-front.png&v=v1', 'head-pirate.png&v=v1'].every((n) => asked.some((a) => a.url.endsWith(n))));
  asked.length = 0;
  await draw(h(M.CharacterGrid, { hostKey: KEY, value: 'doctor', onPick() {} }));
  ok('the same version is not fetched again', asked.length === 0, JSON.stringify(asked));
  await M.act(async () => { stand('v2'); });
  await settle();
  await draw(h(M.CharacterGrid, { hostKey: KEY, value: 'doctor', onPick() {} }));
  ok(`a changed pack is a new version, and is fetched again (${asked.length})`,
    asked.length === 3 && asked.every((a) => a.url.endsWith('&v=v2')));
  asked.length = 0;
  await M.act(async () => { stand('v3'); });
  await draw(h(M.AgentFigure, { hostKey: KEY, r: { character: 'gone-look' }, state: 'idle' }));
  ok('a look the computer no longer has is drawn as its first', asked.some((a) => a.url.includes('name=doctor-face.png')),
    JSON.stringify(asked));

  console.log('── the list comes from the computer');
  const fleet = readFileSync(join(web, 'src/lib/fleet.ts'), 'utf8');
  const roster = readFileSync(join(web, 'src/components/Roster.tsx'), 'utf8');
  ok("the fleet asks each computer for 'agent.looks' with its roster", /c\.call\('agent\.looks', \{\}\)/.test(fleet)
    && /async function loadResidents/.test(fleet));
  ok('no look, label or picture path is compiled into the panel', !/\/agents\/|CHARACTERS\s*=|'avatar-\d'/.test(roster));
} finally {
  await M.act(async () => { root.unmount(); });
  rmSync(out, { recursive: true, force: true });
}

if (failures) { console.error(`\n${failures} failed`); process.exit(1); }
console.log('\nall passed');
process.exit(0);
