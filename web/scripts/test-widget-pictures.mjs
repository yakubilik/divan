#!/usr/bin/env node
/** A card's pictures from other sites, and its Copy button.
 *
 *     cd web && node scripts/test-widget-pictures.mjs
 *
 *  The cards in jsdom:
 *  - a picture kept on another site is a tile naming the site until the
 *    card's button asks for it; a picture on the computer is drawn at once;
 *  - Copy says Copied only once the text is on the clipboard, and says it
 *    could not copy otherwise.
 */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'widget-pictures');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: 'http://localhost/', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of ['window', 'document', 'localStorage', 'sessionStorage', 'HTMLElement', 'Element', 'Node',
                    'Event', 'KeyboardEvent', 'MouseEvent', 'getComputedStyle', 'requestAnimationFrame',
                    'cancelAnimationFrame', 'location', 'history']) {
  globalThis[name] = w[name];
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let root;
try {
  await build({
    stdin: {
      contents: [
        "export { Widget } from './src/components/Widget';",
        "export { useFleet, hostKey } from './src/lib/fleet';",
        "export { RacClient } from './src/lib/ws';",
      ].join('\n'),
      resolveDir: web,
    },
    outfile: join(out, 'bundle.mjs'),
    bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
    loader: { '.png': 'dataurl', '.css': 'empty' }, define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
  });
  const M = await import(pathToFileURL(join(out, 'bundle.mjs')));
  const { createElement: h, act } = await import('react');
  const { createRoot } = await import('react-dom/client');

  M.RacClient.prototype.connect = function () {};
  const cfg = { host: 'studio.invalid', port: 9, token: 'dummy', name: 'studio' };
  M.useFleet.getState().addHost(cfg);
  const HOST = M.hostKey(cfg);

  root = createRoot(document.getElementById('root'));
  const P = 'mcp__divan-widgets__';
  const card = (tool, input) => act(async () => root.render(h(M.Widget, { tool: P + tool, input, shown: true, hostKey: HOST })));
  const click = async (el) => { assert.ok(el, 'nothing to press'); await act(async () => { el.click(); }); };
  const pictures = () => [...document.querySelectorAll('img')].map((i) => i.getAttribute('src'));
  const button = (text) => [...document.querySelectorAll('button')].find((b) => b.textContent.includes(text)) ?? null;

  // ── pictures from elsewhere wait to be asked for ──────────────────────────
  await card('image_display_v0', { images: [
    { src: 'https://img.example.org/fjord.jpg', caption: 'The fjord' },
    { src: '/srv/pictures/cabin.png' },
  ] });
  assert.ok(!pictures().includes('https://img.example.org/fjord.jpg'), 'the other site is not asked for the picture on its own');
  assert.ok(pictures().some((s) => s.includes('/files?')), 'the picture on the computer is drawn at once');
  assert.ok(document.querySelector('[data-picture-held="img.example.org"]'), 'a tile names the site it would come from');
  await click(button('Show pictures from img.example.org'));
  assert.ok(pictures().includes('https://img.example.org/fjord.jpg'), 'asked for, it is drawn');
  assert.ok(!document.querySelector('[data-picture-held]'), 'and its tile is gone');

  await card('image_display_v0', { images: [
    { src: 'https://reader@www.media.example.org/harbour.jpg' },
  ] });
  assert.deepEqual(pictures(), [], 'another site waits to be asked for on its own');
  assert.ok(document.querySelector('[data-picture-held="www.media.example.org"]'), 'the full host of the address is named');
  assert.ok(button('Show pictures from www.media.example.org'));

  await card('link_preview_display_v0', { links: [
    { url: 'https://news.example.com/story', title: 'A story', image: 'https://cdn.example.com/thumb.png' },
  ] });
  assert.deepEqual(pictures(), [], "a link's picture waits the same way");
  assert.ok(button('Show pictures from cdn.example.com'), 'under the same button');

  // ── Copy says what happened ───────────────────────────────────────────────
  let takes = false;
  document.execCommand = () => takes;
  await card('translation_display_v0', { source_text: 'Good morning', translated_text: 'God morgen' });
  await click(button('Copy'));
  assert.ok(button('could not copy'), 'a copy the browser refused says so');
  assert.ok(!button('Copied'), 'and does not say it was copied');
  await card('link_preview_display_v0', { links: [{ url: 'https://example.org/', title: 'Other' }] });
  takes = true;
  await card('translation_display_v0', { source_text: 'Good night', translated_text: 'God natt' });
  await click(button('Copy'));
  assert.ok(button('Copied'), 'a copy that went through says Copied');

  console.log('Widget cards: pictures from other sites wait to be asked for, Copy says whether it copied');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
