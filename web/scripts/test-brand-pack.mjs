#!/usr/bin/env node
/** A white-label brand pack on the web panel (src/lib/brand.ts).
 *
 *  The answer is the example pack in docs/examples/brand, shaped the way the
 *  daemon's `brand.get` shapes it (daemon/tests/test_brand.py holds the daemon
 *  to that shape). Checked in a jsdom document:
 *
 *    - with no brand there is no style element, and the title, the favicon
 *      and every icon are Divan's own;
 *    - the pack's colours become CSS custom property overrides of both the
 *      panel's `--dv-*` and the design sheet's own properties, in the light
 *      and the dark scheme, and an unknown key or an invalid colour is not;
 *    - the pack's font answers for Geist through `@font-face`, Geist Mono is
 *      left alone when the pack has no mono font;
 *    - the kit's `Icon` draws the pack's `search` SVG in place of its own path,
 *      and its own path for an icon the pack has not got;
 *    - the title and the favicon are the pack's, and go back without one;
 *    - the brand is kept in the browser and an empty answer does not erase it.
 *
 *  `test-brand-pack-ui.mjs` holds the same overrides to a real browser's cascade.
 *
 *     cd web && npm test
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
import { exampleAnswer } from './brand-fixture.mjs';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'brand-pack');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail !== undefined ? `\n    ${JSON.stringify(detail)}` : ''}`);
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/lib/brand.ts', 'src/ui/kit.tsx', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const p = join(f.parentPath ?? f.path, f.name);
  writeFileSync(p, readFileSync(p, 'utf8').replace(/(from\s+['"])(\.{1,2}\/[^'"]+?)(['"])/g,
    (m, a, b, c) => (/\.(js|json)$/.test(b) ? m : `${a}${b}.js${c}`)));
}

const dom = new JSDOM('<!doctype html><html data-theme="dark"><head><title>Divan</title>'
  + '<link rel="icon" type="image/png" href="/favicon-32.png"><link rel="icon" href="/favicon-64.png"></head>'
  + '<body><div id="root" class="dv-root" data-theme="dark"></div></body></html>', { url: 'http://localhost/' });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
  localStorage: dom.window.localStorage });

const { createElement: h } = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const B = await import(pathToFileURL(join(out, 'src/lib/brand.js')));
const { Icon, P } = await import(pathToFileURL(join(out, 'src/ui/kit.js')));
const answer = exampleAnswer();
const favicons = () => [...document.querySelectorAll('link[rel~="icon"]')].map((l) => l.getAttribute('href'));
const style = () => document.getElementById('dv-brand');

console.log('── no brand');
ok('no style element, Divan\'s title and favicons', !style() && document.title === 'Divan'
  && favicons().join() === '/favicon-32.png,/favicon-64.png');
ok('no overrides and no font faces', B.brandColourCss() === '' && B.brandFontCss() === '');
let markup = renderToStaticMarkup(h(Icon, { path: P.search, color: '#123456' }));
ok('the kit\'s own search path', markup.includes(`d="${P.search}"`) && !markup.includes('data-brand-icon'));

console.log('── colours');
const tampered = JSON.parse(JSON.stringify(answer));
tampered.brand.tokens.light.bogus = '#000000';
tampered.brand.tokens.light.ink2 = 'red';
tampered.brand.tokens.dark.ink3 = 'url(javascript:x)';
tampered.brand.tokens.dark['--canvas'] = '#000000';
tampered.brand.tokens.dark.redBg = '#111111';            // drawn in --hairline, which it does not own
B.setBrand(tampered);
const css = style()?.textContent ?? '';
const rule = (scheme) => css.split('\n').find((l) => l.startsWith(`html[data-theme="${scheme}"]`)) ?? '';
const dark = rule('dark'), light = rule('light');
ok('a dark rule that sets the panel\'s and the sheet\'s properties',
  dark.includes('--dv-bg:#0d1520') && dark.includes('--canvas:#0d1520') && dark.includes('--dv-amber:#58a6ff')
  && dark.includes('--amber:#58a6ff') && dark.includes('--glass-1:#142030'), dark);
ok('…and a light one', light.includes('--dv-amber:#1f6feb') && light.includes('--amber:#1f6feb')
  && light.includes('--dv-bg:#eef3f8') && light.includes('--canvas:#eef3f8') && light.includes('--ink:#0d1b2a'), light);
ok('an unknown key is not written', !css.includes('bogus') && !/[;{]--canvas:#000000/.test(css));
ok('an invalid colour is not written', !light.includes('--dv-ink2') && !light.includes('--ink-2:')
  && !dark.includes('--dv-ink3') && !css.includes('javascript'));
ok('the selectors outrank [data-theme] and .dv-root[data-theme]',
  dark.startsWith('html[data-theme="dark"],html[data-theme="dark"] [data-theme="dark"]{'));
ok('a token drawn in a shared property does not repaint it', dark.includes('--dv-redBg:#111111')
  && !dark.includes('--hairline:') && !css.includes('--shadow'));

console.log('── fonts');
B.setBrand(answer);
const fonts = B.brandFontCss();
ok('the pack\'s font answers for Geist, weight by weight',
  ['400', '500', '600', '700'].every((w) => fonts.includes(`font-family:"Geist";font-style:normal;font-weight:${w};`))
  && fonts.includes('src:url("data:font/ttf;base64,') && fonts.includes('format("truetype")'));
ok('…and Geist Mono stays Divan\'s', !fonts.includes('"Geist Mono"'));
ok('the style element carries both, last in the head', style()?.textContent.startsWith('@font-face')
  && document.head.lastElementChild === style());

console.log('── icons, name and logo');
markup = renderToStaticMarkup(h(Icon, { path: P.search, color: '#123456', size: 18 }));
ok('the pack\'s search SVG is drawn in place of the kit\'s path, in the asked colour',
  markup.includes('data-brand-icon="search"') && markup.includes('data:image/svg+xml;base64,')
  && markup.includes('background:#123456') && !markup.includes('<path'), markup.slice(0, 200));
markup = renderToStaticMarkup(h(Icon, { path: P.plus }));
ok('an icon the pack has not got is the kit\'s own', markup.includes(`d="${P.plus}"`) && !markup.includes('data-brand-icon'));
ok('the title and the favicons are the pack\'s', document.title === 'Harbor'
  && favicons().every((f) => f.startsWith('data:image/svg+xml;base64,')));
ok('the name and logo the top bar shows', B.brandShortName() === 'Harbor' && B.brandLogo()?.startsWith('data:image/svg+xml'));

console.log('── kept, and never erased by an empty answer');
const kept = localStorage.getItem('rac.brand');
ok('the brand is kept in this browser', kept && JSON.parse(kept).brand.name === 'Harbor');
for (const empty of [{ version: '', brand: {}, assets: {} }, { version: answer.version, brand: {}, assets: {} }, null, undefined]) {
  B.setBrand(empty);
}
ok('an empty brand.get answer changes nothing', localStorage.getItem('rac.brand') === kept && document.title === 'Harbor'
  && B.hasBrand());
const B2 = await import(`${pathToFileURL(join(out, 'src/lib/brand.js'))}?next-visit`);
ok('the next visit starts in the kept brand', B2.hasBrand() && B2.brandName() === 'Harbor'
  && B2.brandColourCss().includes('--dv-bg:#0d1520'));

console.log('── back to Divan');
B.resetBrand();
ok('without a brand: no style element, the title and favicons as they were', !style() && document.title === 'Divan'
  && favicons().join() === '/favicon-32.png,/favicon-64.png');

rmSync(out, { recursive: true, force: true });
if (failures) { console.error(`\n${failures} failed`); process.exit(1); }
console.log('\nall passed');
