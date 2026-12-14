#!/usr/bin/env node
/** What a board's stored filter means once In review is a column of its own.
 *
 *     cd web && npm test
 *
 *  A filter saved when the board had four columns and asked for In progress
 *  meant what was being checked too. It is read with In review added, once, and
 *  after that what is stored is what the person chose: unticking In review
 *  stays unticked.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'board-prefs');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  · ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/lib/prefs.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const p = join(f.parentPath ?? f.path, f.name);
  writeFileSync(p, readFileSync(p, 'utf8').replace(/(from\s+['"])(\.{1,2}\/[^'"]+?)(['"])/g,
    (m, a, b, c) => (/\.(js|json)$/.test(b) ? m : `${a}${b}.js${c}`)));
}

// A browser's storage, with a board saved by the panel as it was.
const stored = new Map([['rac.board', JSON.stringify({ studio: { tab: 'backlog', filter: { state: ['in_progress'], priority: ['high'] } } })]]);
globalThis.localStorage = {
  getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => { stored.set(k, String(v)); }, removeItem: (k) => { stored.delete(k); },
};
const { boardPrefs, usePrefs } = await import(pathToFileURL(join(out, 'src/lib/prefs.js')));
const states = (d) => boardPrefs(d).filter.state;

console.log('── a filter saved for four columns');
ok('on In progress it is read with In review too', JSON.stringify(states({ filter: { state: ['in_progress'] } })) === '["in_progress","review"]');
ok('on anything else, or already with In review, it is read as it was',
  JSON.stringify(states({ filter: { state: ['queued'] } })) === '["queued"]'
  && JSON.stringify(states({ filter: { state: ['review', 'in_progress'] } })) === '["review","in_progress"]');
ok('one stamped with the five columns is the person’s own choice', JSON.stringify(states({ columns: 5, filter: { state: ['in_progress'] } })) === '["in_progress"]');

console.log('── what is written down');
const first = usePrefs.getState();
ok('the stored board is read with In review in it', JSON.stringify(states(first.boards.studio)) === '["in_progress","review"]');
first.setBoard('studio', { tab: 'board' });
const saved = JSON.parse(stored.get('rac.board')).studio;
ok('any change writes it down as read, stamped, with what else was in it kept',
  JSON.stringify(saved.filter.state) === '["in_progress","review"]' && saved.columns === 5 && saved.tab === 'board' && saved.filter.priority[0] === 'high',
  JSON.stringify(saved));
usePrefs.getState().setBoard('studio', { filter: { ...boardPrefs(saved).filter, state: ['in_progress'] } });
ok('then unticking In review sticks', JSON.stringify(states(usePrefs.getState().boards.studio)) === '["in_progress"]'
  && JSON.stringify(states(JSON.parse(stored.get('rac.board')).studio)) === '["in_progress"]');

console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
