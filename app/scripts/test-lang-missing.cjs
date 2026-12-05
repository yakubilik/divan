#!/usr/bin/env node
/** `scripts/lang-missing.cjs`, the report of what a language pack lacks.
 *
 *     cd app && npm test
 *
 *  Run as a person runs it, against made-up packs in a scratch language
 *  directory (`DIVAN_LANG_DIR`), never against this machine's own:
 *
 *   - no pack at all: every key of both tables is missing, exit 1;
 *   - a key given an empty string counts as missing;
 *   - a key whose words carry a `{placeholder}` the English has not is reported,
 *     exit 1; one that leaves out an English placeholder is only listed;
 *   - a key the table no longer has is listed as stale and does no harm;
 *   - the call screen's pack `app/i18n-talk` counts for the app's table;
 *   - a complete pack is 0 missing, exit 0; `--template` gives the English of
 *     what is left to translate; a bad language code is exit 2.
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

const root = path.join(__dirname, '..', '..');
const SCRIPT = path.join(root, 'scripts', 'lang-missing.cjs');
const { table, TABLES } = require(SCRIPT);

const checks = [];
const check = (name, ok, detail) => checks.push([name, !!ok, detail]);

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'lang-missing-'));
const run = (...args) => {
  const r = spawnSync(process.execPath, [SCRIPT, ...args], {
    encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, env: { ...process.env, DIVAN_LANG_DIR: dir, DIVAN_HOME: dir },
  });
  return { code: r.status, out: r.stdout, err: r.stderr };
};
const write = (name, strings) => {
  const file = path.join(dir, 'xx', `${name}.json`);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify({ strings }));
};
const json = () => {
  const r = run('xx', '--json');
  return { code: r.code, tables: Object.fromEntries(JSON.parse(r.out).tables.map((tb) => [tb.table, tb])) };
};

try {
  const app = table('app/src/i18n.ts');
  const web = table('web/src/lib/i18n.ts');
  const appKeys = Object.keys(app);
  const webKeys = Object.keys(web);
  check('both tables are read', TABLES.length === 2 && appKeys.length > 100 && webKeys.length > 100
    && app.settings === 'Settings');

  // ── no pack ──────────────────────────────────────────────────────────────
  let r = run('xx');
  check('with no pack every key is missing, exit 1',
    r.code === 1 && r.out.includes(`xx: ${appKeys.length + webKeys.length} missing`) && r.out.includes('no pack'), r.out.slice(-300));

  // ── a complete pack, then holes in it ───────────────────────────────────
  const full = (en) => Object.fromEntries(Object.entries(en).map(([k, v]) => [k, `X ${v}`]));
  const appWords = full(app);
  const talk = {};
  for (const k of appKeys.filter((k) => k.startsWith('talk'))) { talk[k] = appWords[k]; delete appWords[k]; }
  write('app/i18n', appWords);
  write('app/i18n-talk', talk);
  write('web/i18n', full(web));
  r = run('xx');
  check('a complete pack (the call screen\'s words in their own) is 0 missing, exit 0',
    r.code === 0 && r.out.includes('xx: 0 missing'), r.out.slice(-300));

  const withHole = webKeys.find((k) => /\{[A-Za-z0-9_]+\}/.test(web[k]));
  const words = full(web);
  words.settings = '';
  delete words.cancel;
  words[withHole] = 'no placeholder left';
  words.save = `X ${web.save} {nope}`;
  words.goneKey = 'X';
  write('web/i18n', words);
  let j = json();
  check('an empty value and an absent key are missing', j.tables.web.missing.includes('settings')
    && j.tables.web.missing.includes('cancel') && j.tables.web.missing.length === 2, JSON.stringify(j.tables.web.missing));
  check('a placeholder the English has not is reported', j.tables.web.placeholders.join() === 'save');
  check('a dropped placeholder is only listed', j.tables.web.dropped.includes(withHole) && !j.tables.web.missing.includes(withHole));
  check('a key the table no longer has is stale', j.tables.web.stale.join() === 'goneKey');
  check('…and the run is exit 1', j.code === 1);
  check('the app table is untouched by the web pack', j.tables.app.missing.length === 0);

  r = run('xx', '--template');
  const tpl = JSON.parse(r.out);
  check('--template gives the English of what is left to translate',
    tpl['web/i18n'].settings === web.settings && tpl['web/i18n'].save === web.save
    && Object.keys(tpl['app/i18n']).length === 0);

  delete words.cancel; words.settings = 'X'; words.cancel = 'X'; words.save = 'X';
  write('web/i18n', words);
  r = run('xx');
  check('only a dropped placeholder left: 0 missing, exit 0', r.code === 0 && r.out.includes('xx: 0 missing'), r.out.slice(-300));

  check('English is not a pack: exit 2', run('en').code === 2);
  check('no language: exit 2', run().code === 2);
  check('a bad code: exit 2', run('../x').code === 2);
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
