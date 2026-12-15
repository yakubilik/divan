#!/usr/bin/env node
/** An incomplete Turkish pack on this machine is a WARN, not a failure, in
 *  app/scripts/test-language.cjs and web/scripts/test-language.mjs.
 *
 *     cd app && npm test
 *
 *  Runs both against a scratch pack in a temp `DIVAN_LANG_DIR`, never the real one.
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');
const { table } = require('../../scripts/lang-missing.cjs');

const root = path.join(__dirname, '..', '..');
const app = table('app/src/i18n.ts');
const web = table('web/src/lib/i18n.ts');
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'lang-incomplete-'));
const checks = [];
const check = (name, ok, detail) => checks.push([name, !!ok, detail]);

const write = (name, strings) => {
  const file = path.join(dir, 'tr', `${name}.json`);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify({ strings }));
};
const full = (en) => Object.fromEntries(Object.entries(en).map(([k, v]) => [k, `X ${v}`]));
const run = (pkg, file, lang) => {
  const r = spawnSync(process.execPath, [path.join('scripts', file)], {
    cwd: path.join(root, pkg), encoding: 'utf8', maxBuffer: 64 * 1024 * 1024,
    env: { ...process.env, DIVAN_LANG_DIR: lang, DIVAN_HOME: lang },
  });
  return { code: r.status, out: (r.stdout || '') + (r.stderr || '') };
};

try {
  // the web script compiles with web's own tsc; CI's app job does not install web
  const runs = [['app', 'test-language.cjs', 'app/i18n', app], ['web', 'test-language.mjs', 'web/i18n', web]]
    .filter(([pkg]) => pkg === 'app' || fs.existsSync(path.join(root, 'web/node_modules/.bin/tsc'))
      || (console.log('SKIP  web: web/node_modules not installed'), false));
  for (const [pkg, file, pack, en] of runs) {
    // The call screen's words live in their own pack, so the app one is given whole there.
    const words = full(en);
    write('app/i18n', full(app)); write('web/i18n', full(web));
    delete words.settings;
    write(pack, words);
    let r = run(pkg, file, dir);
    check(`${pkg}: a pack lacking one key exits 0 and warns naming it`,
      r.code === 0 && /WARN .*lacks 1 key\(s\): settings/.test(r.out) && r.out.includes('lang-missing.cjs tr'), `${r.code} ${r.out.slice(-400)}`);
    write(pack, full(en));
    r = run(pkg, file, dir);
    check(`${pkg}: a complete pack does not warn`, r.code === 0 && !r.out.includes('WARN'), `${r.code} ${r.out.slice(-400)}`);
    const none = fs.mkdtempSync(path.join(os.tmpdir(), 'lang-none-'));
    r = run(pkg, file, none);
    fs.rmSync(none, { recursive: true, force: true });
    check(`${pkg}: no pack still skips`, r.code === 0 && !r.out.includes('WARN') && r.out.includes('SKIP'), `${r.code} ${r.out.slice(-400)}`);
  }
} finally {
  fs.rmSync(dir, { recursive: true, force: true });
}

let bad = 0;
for (const [name, ok, detail] of checks) {
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${name}${!ok && detail ? `\n        ${detail}` : ''}`);
  if (!ok) bad++;
}
console.log(bad ? `${bad} of ${checks.length} failed` : `all ${checks.length} passed`);
process.exit(bad ? 1 : 0);
