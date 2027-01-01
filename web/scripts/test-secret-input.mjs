#!/usr/bin/env node
/** Slash-command matching and message formatting for the masked secret box
 *  (`web/src/lib/secret-input.ts`, twin of `app/src/secret-input.ts`).
 *
 *     cd web && npm test
 */
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const web = resolve(here, '..');
const appFile = resolve(web, '..', 'app', 'src', 'secret-input.ts');
const webFile = resolve(web, 'src', 'lib', 'secret-input.ts');

const tmp = join(web, '.test-build', 'secret-input');
mkdirSync(tmp, { recursive: true });
const outFile = join(tmp, 'secret-input.mjs');

try {
  await build({
    entryPoints: [webFile],
    outfile: outFile,
    bundle: true,
    format: 'esm',
    platform: 'node',
  });
  const mod = await import(pathToFileURL(outFile).href);

  const checks = [];
  const ok = (name, cond, detail = '') => checks.push([name, !!cond, detail]);

  ok('web and app copies are identical',
    readFileSync(webFile, 'utf8') === readFileSync(appFile, 'utf8'));

  const en = mod.secretCommands('/secret,/password');
  const localized = mod.secretCommands('/keybox,/secret,/password');
  ok('secretCommands normalizes and keeps builtins',
    en.includes('/secret') && en.includes('/password')
    && localized.includes('/keybox') && localized.includes('/secret'));

  ok('matchSecretPrefix matches slash prefixes and command with label',
    mod.matchSecretPrefix('/', en)
    && mod.matchSecretPrefix('/sec', en)
    && mod.matchSecretPrefix('/SECRET', en)
    && mod.matchSecretPrefix('/secret GitHub', en)
    && !mod.matchSecretPrefix('/unknown', en)
    && !mod.matchSecretPrefix('/unknown label', en)
    && !mod.matchSecretPrefix('plain text', en)
    && !mod.matchSecretPrefix('/secret\nline2', en));

  ok('parseSecretCommand extracts optional label',
    JSON.stringify(mod.parseSecretCommand('/secret', en)) === '{"label":""}'
    && JSON.stringify(mod.parseSecretCommand('/PASSWORD   AWS prod  ', en)) === '{"label":"AWS prod"}'
    && mod.parseSecretCommand('/sec', en) === null
    && mod.parseSecretCommand('hello /secret', en) === null);

  ok('secretCommandLabel returns label only for complete commands',
    mod.secretCommandLabel('/secret Stripe', en) === 'Stripe'
    && mod.secretCommandLabel('/sec', en) === '');

  const ph = '[secret password rac-secret-password-deadbeef — read with: security find-generic-password -s rac-secret-password-deadbeef -w]';
  ok('formatSecretMessage combines optional draft, label and placeholder',
    mod.formatSecretMessage(ph) === ph
    && mod.formatSecretMessage(ph, 'GitHub') === `GitHub: ${ph}`
    && mod.formatSecretMessage(ph, 'GitHub', 'Log in please') === `Log in please\nGitHub: ${ph}`
    && mod.formatSecretMessage(ph, '', 'Log in please') === `Log in please\n${ph}`);

  let failed = 0;
  for (const [name, pass, detail] of checks) {
    console.log(`${pass ? '  ok  ' : '  FAIL'}  ${name}${!pass && detail ? `  (${detail})` : ''}`);
    if (!pass) failed++;
  }
  assert.equal(failed, 0, `${failed} check(s) failed`);
  console.log(`all ${checks.length} checks passed`);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
