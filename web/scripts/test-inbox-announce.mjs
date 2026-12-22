#!/usr/bin/env node
/** Only a notice that needs the reader, or a queue that stopped, pops a browser
 *  notification; done, ci, a limit pause and a digest stay in the inbox list.
 *
 *     cd web && npm test
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'inbox-announce');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/lib/inbox.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}
const dom = new JSDOM('', { url: 'http://localhost/' });
const shown = [];
class FakeNotification {
  static permission = 'granted';
  constructor(title, opts) { shown.push({ title, ...opts }); }
  close() {}
}
Object.assign(globalThis, {
  window: dom.window, document: dom.window.document, localStorage: dom.window.localStorage,
  Notification: FakeNotification,
});
const { announce } = await import(pathToFileURL(join(out, 'src/lib/inbox.js')));

const notice = (kind) => ({ id: 1, host: 'h', kind, ticket: 7, title: 'A ticket', headline: '', ts: 0 });
for (const kind of ['done', 'ci', 'limit', 'digest', 'reminder']) {
  announce(notice(kind), () => {});
  assert.equal(shown.length, 0, `${kind} popped a browser notification`);
}
for (const kind of ['blocked', 'failed', 'deadman', 'auth']) announce(notice(kind), () => {});
assert.equal(shown.length, 4, 'a notice that needs the reader was not announced');
console.log('inbox announce: ok');
