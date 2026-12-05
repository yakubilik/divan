#!/usr/bin/env node
/** The panel's language: the setting, and words read from a pack key by key.
 *
 *     cd web && npm test
 *
 *  `t()` (src/lib/i18n.ts) reads English from the table and the chosen
 *  language from the pack `web/i18n` the computer sends (`lang.get`, kept by
 *  src/lib/lang.ts). Checked on a made-up pack, so no real one is needed:
 *
 *   - with no setting, or English, or no pack, every key reads the table;
 *   - with Turkish chosen, a key the pack carries reads the pack, and one it
 *     lacks or carries empty falls back to English, one key at a time;
 *   - System follows the browser's language, and only Turkish turns it;
 *   - the setting is kept in this browser and read back on the next load;
 *   - dates follow the chosen language (`locale()`), error codes too;
 *   - Preferences offers the setting.
 *
 *  When this machine has the real pack, every key of the table has a value in
 *  it (`node scripts/lang-missing.cjs tr` says which do not).
 */
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'language');

let failures = 0;
let count = 0;
function ok(name, cond, detail) {
  count++;
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

// ── build ───────────────────────────────────────────────────────────────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/lib/i18n.ts', 'src/lib/lang.ts', 'src/lib/format.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}

// ── a browser: its storage and its language ─────────────────────────────────

const stored = new Map();
globalThis.localStorage = {
  getItem: (k) => (stored.has(k) ? stored.get(k) : null),
  setItem: (k, v) => { stored.set(k, String(v)); },
  removeItem: (k) => { stored.delete(k); },
};
globalThis.window = { navigator: { language: 'en-US' } };

const I18N = pathToFileURL(join(out, 'src/lib/i18n.js')).href;
const I = await import(I18N);
const L = await import(pathToFileURL(join(out, 'src/lib/lang.js')).href);
const english = Object.fromEntries(I.keys().map((k) => [k, I.t(k)]));

// ── no setting, English, no pack ────────────────────────────────────────────

ok('with no setting the panel is in English', I.langPref() === 'system' && I.activeLang() === 'en');
L.resetPacks({ tr: { 'web/i18n': { strings: { settings: 'SETTINGS-x' } } } });
ok('with a pack but English shown, every key reads the table', I.keys().every((k) => I.t(k) === english[k]));
I.setLangPref('tr');
L.resetPacks({});
ok('with Turkish chosen and no pack, every key reads the table', I.keys().every((k) => I.t(k) === english[k]));

// ── key by key ──────────────────────────────────────────────────────────────

const withParam = I.keys().find((k) => /\{[A-Za-z0-9_]+\}/.test(english[k]));
const param = english[withParam].match(/\{([A-Za-z0-9_]+)\}/)[1];
L.resetPacks({ tr: { 'web/i18n': { strings: {
  settings: 'SETTINGS-x', cancel: '', [withParam]: `P-{${param}}-x`,
} } } });
ok('a key the pack carries reads the pack', I.t('settings') === 'SETTINGS-x');
ok('a key it carries empty reads English', I.t('cancel') === english.cancel);
ok('a key it lacks reads English', I.t('save') === english.save);
ok('placeholders are filled in the pack\'s words too', I.t(withParam, { [param]: 7 }) === 'P-7-x');
ok('every other key reads English',
  I.keys().filter((k) => !['settings', withParam].includes(k)).every((k) => I.t(k) === english[k]));
ok('dates are written in Turkish', I.locale() === 'tr-TR');

// An error code the daemon sends: in the pack's words when it has them.
L.resetPacks({ tr: { 'web/i18n': { strings: { errBadTicket: 'BAD-x' } } } });
ok('a daemon error code reads the pack', I.errText('bad_ticket', 'no such ticket') === 'BAD-x');
ok('…and the daemon\'s English where the pack has none', I.errText('restarting', 'the daemon is restarting') === 'the daemon is restarting');
I.setLangPref('en');
ok('…and in English the daemon\'s own words', I.errText('bad_ticket', 'no such ticket') === 'no such ticket');
ok('dates are written in English', I.locale() === 'en-GB');

// ── System follows the browser ──────────────────────────────────────────────

I.setLangPref('system');
let told = 0;
const off = I.onLang(() => { told++; });
I.setBrowserLocale('tr-TR');
ok('System with a Turkish browser is Turkish', I.activeLang() === 'tr' && I.t('errBadTicket') === 'BAD-x');
ok('…and a change of it is told to the panel', told > 0);
I.setBrowserLocale('de-DE');
ok('System with a German browser is English', I.activeLang() === 'en');
I.setBrowserLocale('en-US');
off();
ok('resolveLang reads a tag the same way', I.resolveLang('system', 'tr') === 'tr' && I.resolveLang('system', 'en-GB') === 'en'
  && I.resolveLang('tr', 'en-GB') === 'tr' && I.resolveLang('en', 'tr-TR') === 'en');

// ── the computer's default ──────────────────────────────────────────────────

I.setComputerLang('tr');
ok('System on an English browser follows the computer\'s default', I.activeLang() === 'tr' && stored.get('rac.langDefault') === 'tr');
ok('…and the next load opens in it before any greeting', (await import(`${I18N}?load=d`)).activeLang() === 'tr');
I.setLangPref('en');
ok('a person who chose English still sees English', I.activeLang() === 'en');
I.setLangPref('system');
I.setComputerLang(null);
ok('a computer with no default leaves the browser\'s language', I.activeLang() === 'en' && !stored.has('rac.langDefault'));

// ── kept in this browser ────────────────────────────────────────────────────

I.setLangPref('tr');
ok('the setting is written to this browser', stored.get('rac.lang') === 'tr');
const again = await import(`${I18N}?load=2`);
ok('…and read back on the next load', again.langPref() === 'tr' && again.activeLang() === 'tr');
stored.set('rac.lang', 'nonsense');
const third = await import(`${I18N}?load=3`);
ok('a setting it cannot read is System', third.langPref() === 'system');
I.setLangPref(null);
ok('clearing it is System', I.langPref() === 'system' && stored.get('rac.lang') === 'system');

// ── relative times ──────────────────────────────────────────────────────────

// `ago()` and `until()` (src/lib/format.ts) are what every list's corner says:
// `now`, `3m`, `yesterday`. Their words are the table's, so a pack turns them.
const F = await import(pathToFileURL(join(out, 'src/lib/format.js')).href);
const at = (s) => Date.now() / 1000 - s;
const sayAll = () => [F.ago(at(10)), F.ago(at(180)), F.ago(at(7200)), F.ago(at(100000)), F.until(at(10)), F.duration(75000), F.uptime(90061)];
I.setLangPref('en');
L.resetPacks({});
const englishTimes = sayAll();
ok('relative times in English are as they were', englishTimes.join('|') === 'now|3m|2h|yesterday|now|1m 15s|1d 1h',
  englishTimes.join('|'));
L.resetPacks({ tr: { 'web/i18n': { strings: {
  now: 'NOW-x', agoYesterday: 'YESTERDAY-x', durM: '{n}MIN', durH: '{n}HR', durS: '{n}SEC', durD: '{n}DAY',
} } } });
ok('…and with a pack but English chosen, still', sayAll().join('|') === englishTimes.join('|'));
I.setLangPref('tr');
ok('with Turkish chosen, now, yesterday and every unit read the pack',
  sayAll().join('|') === 'NOW-x|3MIN|2HR|YESTERDAY-x|NOW-x|1MIN 15SEC|1DAY 1HR', sayAll().join('|'));
I.setLangPref('system');
L.resetPacks({});

// ── Preferences offers it ───────────────────────────────────────────────────

const prefs = readFileSync(join(web, 'src/screens/Preferences.tsx'), 'utf8');
ok('Preferences shows a Language row offering System, English and Turkish',
  /function LanguageRow\(/.test(prefs) && /<LanguageRow\b/.test(prefs) && /LANG_PREFS/.test(prefs) && /setLangPref\(/.test(prefs));
ok('the three are labelled from the table', I.LANG_PREFS.join() === 'system,en,tr'
  && I.LANG_PREFS.every((p) => typeof english[I.LANG_LABEL[p]] === 'string'));

// ── the real pack, when this machine has one ────────────────────────────────

const require = createRequire(import.meta.url);
const real = require('../../scripts/lang.cjs').load('tr', 'web/i18n');
if (real && real.strings) {
  const missing = I.keys().filter((k) => typeof real.strings[k] !== 'string' || !real.strings[k]);
  ok('this machine\'s Turkish pack has a value for every key of the table', !missing.length, missing.slice(0, 20).join(', '));
} else {
  require('../../scripts/lang.cjs').skip('web/i18n');
}

rmSync(out, { recursive: true, force: true });
console.log(failures ? `${failures} of ${count} failed` : `all ${count} checks passed`);
process.exit(failures ? 1 : 0);
