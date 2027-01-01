#!/usr/bin/env node
/** Two parts of what a chat draws, mounted in jsdom: bold words that hold a
 *  link or code (`Prose`, `src/components/Bubble.tsx`), and a photo opened
 *  from a chat that sits in a layer of its own (`src/components/Lightbox.tsx`).
 *
 *     cd web && npm test
 *
 *  How an answer is cut into blocks is `test-blocks.mjs`; the drawing in a real
 *  browser is `test-prose-ui.mjs` and `test-media-ui.mjs`. */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'timeline-parts');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/Bubble.tsx', 'src/components/Lightbox.tsx', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}

const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
Object.assign(globalThis, {
  window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
  localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true,
});
const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const { Prose } = await import(pathToFileURL(join(out, 'src/components/Bubble.js')).href);
const { Lightbox } = await import(pathToFileURL(join(out, 'src/components/Lightbox.js')).href);

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
const rootEl = document.getElementById('root');
const root = createRoot(rootEl);

console.log('── bold words are read for links and code too');
await act(async () => root.render(h(Prose, {
  text: 'Opened **[PR #12](https://github.com/o/r/pull/12)**, see **https://example.com/a**. **Run `npm test`** first.',
})));
const bold = [...rootEl.querySelectorAll('strong')];
ok('a Markdown link in bold is a link, in bold, that says its own words',
  bold[0]?.querySelector('a')?.getAttribute('href') === 'https://github.com/o/r/pull/12' && bold[0].textContent === 'PR #12',
  bold[0]?.outerHTML);
ok('a bare address in bold is a link', bold[1]?.querySelector('a')?.getAttribute('href') === 'https://example.com/a', bold[1]?.outerHTML);
ok('code in bold is code, without its backticks',
  bold[2]?.querySelector('code')?.textContent === 'npm test' && !bold[2].textContent.includes('`'), bold[2]?.outerHTML);

console.log('── a photo opened is drawn on the page, over every layer');
// A pane of the Panes screen is a layer of its own: what is drawn inside it
// stays under the panes and dividers drawn after it.
await act(async () => root.render(h('div', { className: 'dv-pane', style: { position: 'absolute', zIndex: 1 } },
  h(Lightbox, { shots: [{ src: 'http://localhost/a.png', download: 'http://localhost/a.png?download=1', name: 'a.png' }], start: 0, onClose() {} }))));
const box = document.querySelector('[data-lightbox]');
ok('the lightbox is drawn on the body, not inside the pane it was opened from',
  !!box && box.parentElement === document.body && !rootEl.contains(box), box?.parentElement?.outerHTML.slice(0, 120));
ok('…in the panel’s own theme', box?.classList.contains('dv-root') && !!box.getAttribute('data-theme'));

await act(async () => root.unmount());
dom.window.close();
rmSync(out, { recursive: true, force: true });
console.log(failures ? `\n${failures} failed` : '\nTimeline parts: all good');
process.exit(failures ? 1 : 0);
