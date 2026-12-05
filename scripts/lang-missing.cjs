#!/usr/bin/env node
/** Which keys of the app's and the panel's string tables a language pack lacks.
 *
 *     node scripts/lang-missing.cjs tr                 # every table, report
 *     node scripts/lang-missing.cjs tr --json          # the same, as JSON
 *     node scripts/lang-missing.cjs tr --template      # the missing keys with their
 *                                                      # English, to translate
 *     DIVAN_LANG_DIR=/some/lang node scripts/lang-missing.cjs tr
 *
 *  The English is the tables themselves: `en` in app/src/i18n.ts and in
 *  web/src/lib/i18n.ts. The other language is the computer's pack, found the
 *  way the daemon finds it (scripts/lang.cjs: $DIVAN_LANG_DIR, else
 *  <$DIVAN_HOME or ~/.divan>/lang):
 *
 *     <lang dir>/<lang>/app/i18n.json        {"strings": {key: text}}
 *     <lang dir>/<lang>/app/i18n-talk.json   the call screen's, read after it
 *     <lang dir>/<lang>/web/i18n.json        {"strings": {key: text}}
 *
 *  A key is missing when the pack has no string for it, or an empty one. A
 *  string with a `{placeholder}` the English one does not have is reported
 *  too: `t()` fills in only the names the English has, so it would be shown
 *  as written. One that leaves out a placeholder of the English is listed as
 *  `dropped` and not counted against the pack: a language without plurals has
 *  no use for the English `{s}`. Keys the pack has and the table does not are
 *  listed as stale; they do no harm.
 *
 *  Exit status: 0 when nothing is missing and no placeholder differs, 1
 *  otherwise, 2 for bad usage. docs/LANGUAGE.md says where the packs are kept.
 */
const fs = require('fs');
const path = require('path');
const lang = require('./lang.cjs');

const ROOT = path.join(__dirname, '..');

/** A table's `en` object, read without compiling TypeScript: the object
 *  literal between `const en = {` and the `};` that closes it holds only
 *  string values and comments. */
function table(rel) {
  const s = fs.readFileSync(path.join(ROOT, rel), 'utf8');
  const a = s.indexOf('const en = {');
  const b = s.indexOf('\n};', a);
  if (a < 0 || b < 0) throw new Error(`${rel}: no \`const en = {\` table`);
  // eslint-disable-next-line no-new-func
  return new Function(`return ${s.slice(a + 'const en = '.length, b + 2)}`)();
}

const TABLES = [
  { name: 'app', file: 'app/src/i18n.ts', packs: ['app/i18n', 'app/i18n-talk'] },
  { name: 'web', file: 'web/src/lib/i18n.ts', packs: ['web/i18n'] },
];

const holes = (s) => [...new Set(String(s).match(/\{[A-Za-z0-9_$]+\}/g) || [])].sort();

/** What `lang` lacks, table by table. */
function report(code) {
  return TABLES.map((tb) => {
    const en = table(tb.file);
    const found = tb.packs.map((p) => lang.load(code, p)).filter(Boolean);
    const words = {};
    // The first pack named wins, as in `t()`.
    for (const p of [...found].reverse()) Object.assign(words, p && typeof p.strings === 'object' ? p.strings : {});
    const missing = [];
    const placeholders = [];
    const dropped = [];
    for (const [k, v] of Object.entries(en)) {
      const w = words[k];
      if (typeof w !== 'string' || !w) { missing.push(k); continue; }
      const want = holes(v);
      const got = holes(w);
      if (got.some((h) => !want.includes(h))) placeholders.push(k);
      else if (want.some((h) => !got.includes(h))) dropped.push(k);
    }
    const stale = Object.keys(words).filter((k) => !(k in en));
    return { table: tb.name, file: tb.file, packs: tb.packs, found: found.length, keys: Object.keys(en).length,
             missing, placeholders, dropped, stale, en };
  });
}

function main(argv) {
  const code = argv.find((a) => !a.startsWith('--'));
  if (!code || !/^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$/.test(code) || code === 'en') {
    console.error('usage: node scripts/lang-missing.cjs <lang> [--json | --template]   (e.g. tr)');
    return 2;
  }
  const rows = report(code);
  const bad = rows.some((r) => r.missing.length || r.placeholders.length);
  if (argv.includes('--template')) {
    const out = {};
    for (const r of rows) {
      out[r.packs[0]] = Object.fromEntries([...r.missing, ...r.placeholders].map((k) => [k, r.en[k]]));
    }
    console.log(JSON.stringify(out, null, 2));
    return bad ? 1 : 0;
  }
  if (argv.includes('--json')) {
    console.log(JSON.stringify({ lang: code, dir: lang.langDir(), tables: rows.map(({ en, ...r }) => r) }, null, 2));
    return bad ? 1 : 0;
  }
  console.log(`language packs in ${path.join(lang.langDir(), code)}`);
  for (const r of rows) {
    const what = r.found ? `${r.keys - r.missing.length}/${r.keys} keys` : `no pack (${r.packs[0]}.json)`;
    console.log(`${code} ${r.table}: ${what}, ${r.missing.length} missing, ${r.placeholders.length} with unknown placeholders, ${r.dropped.length} dropping one, ${r.stale.length} stale`);
    for (const k of r.missing) console.log(`  missing      ${k}: ${JSON.stringify(r.en[k])}`);
    for (const k of r.placeholders) console.log(`  placeholders ${k}: ${JSON.stringify(r.en[k])}`);
  }
  const total = rows.reduce((n, r) => n + r.missing.length, 0);
  console.log(`${code}: ${total} missing`);
  return bad ? 1 : 0;
}

// exitCode, not exit(): a long report into a pipe is written asynchronously on
// macOS, and exit() would cut it off before its last line.
if (require.main === module) process.exitCode = main(process.argv.slice(2));

module.exports = { report, table, TABLES };
