/** Shared Node ESM build of the whole panel for the offline `web` test suite.
 *
 *  When `scripts/run-tests.mjs` runs `web`, it sets `PANEL_BUILD` to an id for
 *  that run; the first file that calls `panelBuild` compiles the panel into
 *  `.test-build/panel`, and the rest of the run reuses that tree. A test file
 *  run on its own has no `PANEL_BUILD` and compiles into `.test-build/<name>`. */
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { build, web } from './mount-panel.mjs';

export const PANEL_ENTRIES = [
  'src/App.tsx',
  'src/lib/term.ts',
  'scripts/divan-gallery.tsx',
  'src/vite-env.d.ts',
];

export function panelBuild(name = 'panel', { reuse = false } = {}) {
  const runId = process.env.PANEL_BUILD;
  if (!runId) {
    const built = build(name, PANEL_ENTRIES, { reuse });
    return {
      ...built,
      clean: () => rmSync(built.out, { recursive: true, force: true }),
    };
  }
  const out = join(web, '.test-build', 'panel');
  const stamp = join(out, '.panel-build-id');
  if (existsSync(stamp) && readFileSync(stamp, 'utf8') === runId) {
    const load = (p) => import(pathToFileURL(join(out, p.endsWith('.js') ? p : `${p}.js`)).href);
    return { out, load, clean: () => {} };
  }
  const built = build('panel', PANEL_ENTRIES);
  writeFileSync(stamp, runId);
  return { ...built, clean: () => {} };
}
