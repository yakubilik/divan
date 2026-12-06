/** The language setting, and the words of another language read key by key.
 *
 *  `t()` (src/i18n.ts) reads English from the table, and the words of the
 *  chosen language from the computer's pack `app/i18n` (lang.ts). Checked here,
 *  on a made-up pack so that no real one is needed (GitHub CI has none):
 *
 *   - with no setting, or English, or no pack, every key reads exactly the table;
 *   - with Turkish chosen, a key the pack carries reads the pack, and a key it
 *     lacks, or carries empty, falls back to English one key at a time;
 *   - System follows the phone's own language, and only Turkish turns it;
 *   - dates and times follow the chosen language (`locale()`);
 *   - the setting is written with the rest of the phone's preferences and read
 *     back on the next launch (`init`), and the computer is told the language
 *     its notifications are to be worded in (`hello`, `device.prefs`);
 *   - Settings shows the Language row, offers System / English / Turkish, and a
 *     pick there re-renders the screen in the new language.
 *
 *  When this machine has the real pack, every key of the table has a value in
 *  it (the same check `scripts/lang-missing.cjs` makes).
 *
 *  Run: node scripts/test-language.cjs  (npm test runs it on its own).
 */
const assert = require('node:assert/strict');
const Module = require('node:module');
const path = require('node:path');
const { R } = require('./render-chat.cjs');

const disk = new Map();
const secure = require('expo-secure-store');
secure.setItemAsync = async (key, value) => { disk.set(key, value); };
secure.getItemAsync = async (key) => (disk.has(key) ? disk.get(key) : null);
delete require.cache[require.resolve('../src/store.ts')];
const Store = require('../src/store.ts');
const { useStore: store } = Store;
const { client } = require('../src/ws.ts');
const I = require('../src/i18n.ts');
const L = require('../src/lang.ts');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request.startsWith('.') && parent && path.resolve(path.dirname(parent.filename), request) === path.resolve(__dirname, '../src/store')) return Store;
  return beneath.call(this, request, parent, main);
};
const overlay = require('../src/components/overlay');
let menu = null;
overlay.openMenu = (m) => { menu = m; };
overlay.measure = async () => ({ x: 0, y: 0, width: 1, height: 1 });
const Settings = require('../app/settings.tsx').default;
const { ListRow } = require('../src/components/divan');

const checks = [];
const check = (name, ok, detail) => checks.push([name, !!ok, detail]);

// Made-up words: the repository holds English only, and these only have to differ.
const PACK = { 'app/i18n': { strings: { cancel: 'CANCEL-x', active: '{n} ACTIVE-x', now: 'NOW-x', save: '', errNoChat: 'NOCHAT-x' } },
               'app/i18n-talk': { strings: { talkTitle: 'CALL-x', cancel: 'not this one' } } };

async function main() {
  const english = Object.fromEntries(I.keys().map((k) => [k, I.t(k)]));

  // ── the table, untouched ──────────────────────────────────────────────────
  L.resetPacks({});
  check('no setting: the app is English', I.langPref() === 'system' && I.activeLang() === 'en' && I.locale() === 'en-US');
  L.resetPacks({ tr: PACK });
  check('a pack on the phone changes nothing while English is shown',
    I.keys().every((k) => I.t(k) === english[k]));
  I.setLangPref('en');
  check('English chosen: every key reads the table', I.keys().every((k) => I.t(k) === english[k]));

  // ── Turkish, key by key ────────────────────────────────────────────────────
  I.setLangPref('tr');
  check('Turkish chosen: a key the pack carries reads the pack', I.t('cancel') === 'CANCEL-x');
  check('…with its parameters filled in', I.t('active', { n: 3 }) === '3 ACTIVE-x');
  check('a key the pack lacks falls back to English, that key only', I.t('delete') === english.delete && I.t('cancel') !== english.cancel);
  check('a key the pack carries empty falls back to English', I.t('save') === english.save);
  check('the call screen\'s own pack is read too, after the main one', I.t('talkTitle') === 'CALL-x');
  check('an error code is worded from the pack the same way', I.errText('no_chat', 'raw') === 'NOCHAT-x' && I.errText('a_new_code', 'raw') === 'raw');
  check('dates and times follow the chosen language', I.locale() === 'tr-TR');
  // Relative times: a list's corner (`compose.short`) and a machine's
  // `seen just now` / `last seen 3h ago` are whole sentences of the table.
  const C = require('../src/compose.ts');
  const M = require('../src/machine.ts');
  const seen = (age, reachable) => M.machineLines({ hosts: [{ id: 'h', machine: 'h', reachable, missing: false, age, at: 0,
    running: 0, quota: null, os: '', osVersion: '' }], agents: [], cards: [], projects: [], totals: {}, now: 0, quota: {} },
  (s) => `${s}S`)[0].seen.said;
  L.resetPacks({ tr: { 'app/i18n': { strings: { unitMin: 'MIN', unitHour: 'HR', unitDay: 'DAY', unitWeek: 'WK', unitMonth: 'MON',
    maSeenJustNow: 'SEEN-NOW-x', maLastSeenAgo: 'LAST-{d}-x' } } } });
  check('with Turkish chosen, a list\'s age reads the pack\'s units',
    [C.short(120), C.short(7200), C.short(200000), C.short(20 * 86400), C.short(90 * 86400)].join() === '2MIN,2HR,2DAY,2WK,3MON');
  check('…and a machine seen just now, or last seen a while ago, is one sentence of the table',
    seen(10, true).key === 'maSeenJustNow' && I.t(seen(10, true).key) === 'SEEN-NOW-x'
    && seen(9000, false).key === 'maLastSeenAgo' && I.t('maLastSeenAgo', seen(9000, false).params) === 'LAST-9000S-x');
  I.setLangPref('en');
  check('…and in English they are as they were', [C.short(120), C.short(7200), C.short(200000), C.short(20 * 86400), C.short(90 * 86400)].join() === '2m,2h,2d,2w,3mo'
    && I.t('maSeenJustNow') === 'seen just now' && I.t('maLastSeenAgo', { d: '3h' }) === 'last seen 3h ago');
  I.setLangPref('tr');
  L.resetPacks({});
  check('Turkish chosen but no pack: every key reads English exactly as before',
    I.keys().every((k) => I.t(k) === english[k]));
  L.resetPacks({ tr: PACK });

  // ── System ─────────────────────────────────────────────────────────────────
  I.setLangPref('system');
  I.setDeviceLocale('tr-TR');
  check('System on a Turkish phone: Turkish', I.activeLang() === 'tr' && I.t('cancel') === 'CANCEL-x');
  I.setDeviceLocale('de-DE');
  check('System on a phone in a language with no table: English', I.activeLang() === 'en' && I.t('cancel') === english.cancel);
  I.setDeviceLocale('en-GB');
  check('System on an English phone: English', I.activeLang() === 'en' && I.locale() === 'en-US');
  check('a setting resolves without the phone', I.resolveLang('system', 'tr') === 'tr' && I.resolveLang('en', 'tr-TR') === 'en'
    && I.resolveLang('tr', 'en-US') === 'tr' && I.resolveLang('system', 'trk') === 'en');
  I.setComputerLang('tr');
  check('System on an English phone follows the computer\'s default', I.activeLang() === 'tr');
  I.setLangPref('en');
  check('a person who chose English still sees English', I.activeLang() === 'en');
  I.setLangPref('system');
  I.setComputerLang('de');
  check('a computer with no default (or one it cannot read) leaves the phone\'s language', I.activeLang() === 'en');
  check('a stored value that is not a setting is read as System',
    (I.setLangPref('xx'), I.langPref() === 'system') && !I.isLangPref('de') && I.isLangPref('tr'));

  let told = 0;
  const off = I.onLang(() => { told += 1; });
  I.setLangPref('tr');
  L.setPacks('tr', { 'app/i18n': { strings: { cancel: 'CANCEL-y' } } });
  off();
  check('a change of language and a new pack each tell the screens to re-render', told === 2 && I.t('cancel') === 'CANCEL-y');
  L.resetPacks({ tr: PACK });
  I.setLangPref('system');

  // ── the setting, across a restart ──────────────────────────────────────────
  const calls = [];
  client.call = async (type, data) => { calls.push([type, data]); return {}; };
  store.setState({ conn: 'online' });
  await store.getState().setPrefs({ lang: 'tr' });
  const stored = JSON.parse(disk.get('rac.prefs') || '{}');
  check('choosing Turkish writes it with the phone\'s preferences', stored.lang === 'tr' && I.activeLang() === 'tr');
  check('…and tells the computer which language to word its notifications in',
    calls.some(([type, d]) => type === 'device.prefs' && d.lang === 'tr'));
  I.setLangPref('system');
  store.setState({ prefs: { faceIdLaunch: true, faceIdBypass: true, chatView: 'grouped' }, conn: 'offline' });
  await store.getState().init();
  check('the next launch reads it back', store.getState().prefs.lang === 'tr' && I.langPref() === 'tr' && I.activeLang() === 'tr');
  calls.length = 0;
  await store.getState().setPrefs({ chatView: 'flat' });
  check('another preference changing does not touch the language', I.langPref() === 'tr' && !calls.length);

  // ── Settings › Language ───────────────────────────────────────────────────
  await store.getState().setPrefs({ lang: 'en' });
  store.setState({ ready: true, conn: 'offline', hosts: [], accounts: [], catalog: null, device: null });
  let root;
  await act(async () => { root = TR.create(h(Settings)); });
  const langRow = () => root.root.findAllByType(ListRow).find((n) => n.props.title === I.t('language'));
  check('Settings has a Language row, showing the setting', langRow() && langRow().props.meta === english.langEn);
  await act(async () => { langRow().props.onPress(); await new Promise((r) => setTimeout(r, 0)); });
  check('it offers System, English and Turkish',
    menu && JSON.stringify(menu.items.map((i) => i.label)) === JSON.stringify([english.langSystem, english.langEn, english.langTr])
    && menu.items.find((i) => i.checked)?.label === english.langEn);
  L.resetPacks({ tr: { 'app/i18n': { strings: { language: 'LANGUAGE-x', settings: 'SETTINGS-x' } } } });
  await act(async () => { menu.items[2].onPress(); await new Promise((r) => setTimeout(r, 0)); });
  const titles = root.root.findAllByType(ListRow).map((n) => n.props.title);
  check('picking Turkish re-renders the screen in it', titles.includes('LANGUAGE-x') && I.langPref() === 'tr');
  await act(async () => root.unmount());
  I.setLangPref('system');
  L.resetPacks({});

  // ── the real pack, when this machine has one ──────────────────────────────
  // Both packs `t()` reads: the call screen's words are kept in their own.
  const real = require('../../scripts/lang.cjs').load('tr', 'app/i18n');
  if (real && real.strings) {
    const talk = require('../../scripts/lang.cjs').load('tr', 'app/i18n-talk');
    const words = { ...(talk && talk.strings), ...real.strings };
    const missing = I.keys().filter((k) => typeof words[k] !== 'string' || !words[k]);
    check('this machine\'s Turkish pack has a value for every key of the table', !missing.length, missing.slice(0, 20).join(', '));
  } else {
    require('../../scripts/lang.cjs').skip('app/i18n');
  }

  const bad = checks.filter(([, ok]) => !ok);
  for (const [name, ok, detail] of checks) console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${ok || !detail ? '' : `\n      ${detail}`}`);
  console.log(`\n${checks.length - bad.length}/${checks.length} passed`);
  process.exit(bad.length ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(1); });
