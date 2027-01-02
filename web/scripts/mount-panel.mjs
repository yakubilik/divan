/** Compiles the panel (or selected files) with `tsc` for Node ESM and mounts a
 *  jsdom document with the browser globals React expects.
 *
 *  Shared across the offline web tests (`test-*.mjs`); each test keeps its own
 *  transport, media and window stubs on top of `page()`. */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');

export function build(
  name,
  entries = ['src/App.tsx', 'src/vite-env.d.ts'],
  { cwd = web, reuse = false } = {},
) {
  const out = join(web, '.test-build', name);
  if (!reuse || !existsSync(out)) {
    rmSync(out, { recursive: true, force: true });
    mkdirSync(out, { recursive: true });
    execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
      ...entries,
      '--outDir', out, '--rootDir', '.',
      '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
      '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
    ], { cwd, stdio: 'inherit' });

    for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
      if (!f.isFile() || !f.name.endsWith('.js')) continue;
      const path = join(f.parentPath ?? f.path, f.name);
      writeFileSync(path, readFileSync(path, 'utf8')
        .replace(/import\.meta\.env\.DEV/g, 'false')
        .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
          spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
        )));
    }

    const assetsOut = resolve(cwd) === web ? join(out, 'src', 'assets') : join(out, 'web', 'src', 'assets');
    mkdirSync(assetsOut, { recursive: true });
    for (const f of readdirSync(join(web, 'src', 'assets'), { withFileTypes: true })) {
      if (!f.isFile() || f.name.startsWith('.')) continue;
      writeFileSync(join(assetsOut, `${f.name}.js`), `export default ${JSON.stringify(`/assets/${f.name}`)};\n`);
    }
  }
  const load = (p) => import(pathToFileURL(join(out, p.endsWith('.js') ? p : `${p}.js`)).href);
  return { out, load };
}

export async function page(
  url = 'http://127.0.0.1:5177/',
  html = '<!doctype html><html><head></head><body><div id="root"></div></body></html>',
) {
  const { JSDOM } = await import('jsdom');
  const dom = new JSDOM(html, { url, pretendToBeVisual: true });
  const w = dom.window;
  for (const name of Object.getOwnPropertyNames(w)) {
    if (name in globalThis) continue;
    try { globalThis[name] = w[name]; } catch { /* host property */ }
  }
  for (const name of [
    'window', 'document', 'location', 'history', 'localStorage', 'sessionStorage',
    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
    'Node', 'Element', 'HTMLElement', 'HTMLInputElement', 'HTMLTextAreaElement',
    'HTMLSelectElement', 'SVGElement', 'Event', 'CustomEvent', 'KeyboardEvent',
    'MouseEvent', 'FocusEvent', 'WheelEvent', 'PopStateEvent', 'MutationObserver',
  ]) {
    if (w[name]) {
      try { globalThis[name] = w[name]; } catch { /* host property */ }
    }
  }
  try {
    Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
  } catch { /* node's own is good enough */ }
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  for (const name of ['ResizeObserver', 'IntersectionObserver']) {
    if (!globalThis[name]) {
      globalThis[name] = class { observe() {} unobserve() {} disconnect() {} };
    }
    w[name] = globalThis[name];
  }
  if (!w.Element.prototype.scrollIntoView) {
    w.Element.prototype.scrollIntoView = function scrollIntoView() {};
  }
  return { dom, w };
}
