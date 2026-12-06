/** A white-label brand pack on the phone (src/brand.ts), end to end from the
 *  daemon's own answer.
 *
 *  The example pack in docs/examples/brand is copied into a temporary
 *  DIVAN_BRAND_DIR (beside a temporary DIVAN_HOME), the daemon's brand.py
 *  answers `brand.get` for it, and that answer is what the phone is handed.
 *  Then, rendered without a phone (render-divan.cjs):
 *
 *    - with no brand, every colour, font and icon is Divan's own, the very
 *      same objects as before;
 *    - the pack's colours lay over Divan's in both palettes, and a token the
 *      app does not have or a value that is not a colour is ignored;
 *    - the pack's typeface replaces Geist once loaded (mono, which the pack
 *      does not set, stays Geist Mono), and a font that fails to load is Geist;
 *    - the pack's `search` SVG is drawn instead of the Material one, and an
 *      icon the pack does not have is the Material one;
 *    - the welcome screen shows the pack's name and logo;
 *    - the brand is kept across launches, and an empty answer does not erase it.
 *
 *  Run: PY=/path/to/daemon/python node scripts/test-brand-pack.cjs
 */
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const R = require('./render-divan.cjs');

const root = path.join(__dirname, '..');
const repo = path.join(root, '..');
const h = R.React.createElement;

const checks = [];
const check = (name, ok, detail) => checks.push([name, !!ok, detail]);

// ── the daemon's answer, from a pack in a folder of this test's own ─────────
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-brand-pack-'));
let answer;
try {
  const home = path.join(tmp, 'home');
  const dir = path.join(tmp, 'brand');
  fs.mkdirSync(home);
  fs.cpSync(path.join(repo, 'docs/examples/brand'), dir, { recursive: true });
  const py = process.env.PY || 'python3';
  const out = execFileSync(py, ['-c', 'import json, sys; from divan import brand; sys.stdout.write(json.dumps(brand.get()))'], {
    cwd: path.join(repo, 'daemon'),
    env: { ...process.env, PYTHONPATH: path.join(repo, 'daemon'), DIVAN_HOME: home, DIVAN_BRAND_DIR: dir,
           DIVAN_SHARED_BRAND_DIR: path.join(tmp, 'shared') },
    encoding: 'utf8',
  });
  answer = JSON.parse(out);
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
check('the daemon answers the example pack', answer.brand.name === 'Harbor' && answer.version.length === 16);

const B = require(path.join(root, 'src/brand.ts'));
const K = require(path.join(root, 'src/tokens.ts'));
const { theme } = R;
const { Icon } = require(path.join(root, 'src/components/icon.tsx'));
const { Text } = require(path.join(root, 'src/components/text.tsx'));
const Welcome = require(path.join(root, 'app/welcome.tsx')).default;

/** The palette a screen gets, in a scheme. */
function paletteIn(scheme) {
  let got = null;
  function Probe() { got = theme.useColors(); return null; }
  R.render(scheme, h(Probe));
  return got;
}
function tokensIn(scheme) {
  let got = null;
  function Probe() { got = theme.useTokens(); return null; }
  R.render(scheme, h(Probe));
  return got;
}
const fontOf = (markup) => R.styles(markup).map((s) => s.fontFamily).filter(Boolean);

(async () => {
  // ── no brand: Divan, unchanged ────────────────────────────────────────────
  B.resetBrand();
  check('no brand: the light and dark palettes are Divan\'s own objects',
    paletteIn('light') === K.light && paletteIn('dark') === K.dark
    && tokensIn('light') === K.LIGHT && tokensIn('dark') === K.DARK);
  check('no brand: Geist and Geist Mono', theme.family(400, false) === 'Geist-Regular'
    && theme.family(600, true) === 'GeistMono-SemiBold');
  let plain = R.render('light', h(Icon, { name: 'search', size: 20 }));
  check('no brand: the Material search icon', plain.includes('data-rn="Path"') && !plain.includes('SvgXml'));
  check('no brand: the welcome screen shows the Divan seal',
    /data-label="Divan"/.test(R.render('light', h(Welcome))));

  // ── colours ───────────────────────────────────────────────────────────────
  const tampered = JSON.parse(JSON.stringify(answer));
  tampered.brand.tokens.light.bogus = '#000000';        // not a token the app has
  tampered.brand.tokens.light.ink2 = 'red';              // a name, not a colour this accepts
  tampered.brand.tokens.dark.ink3 = 'url(javascript:x)';
  tampered.brand.tokens.dark.scheme = '#000000';         // not a colour token
  B.setBrand(tampered);
  const L = tokensIn('light'), D = tokensIn('dark');
  const pl = paletteIn('light'), pd = paletteIn('dark');
  check('the pack\'s colours override Divan\'s in the light palette',
    L.amber === '#1f6feb' && L.bg === '#eef3f8' && pl.bg === '#eef3f8' && pl.warn === '#1f6feb' && pl.card === '#f8fbfe');
  check('…and in the dark one',
    D.amber === '#58a6ff' && D.bg === '#0d1520' && pd.bg === '#0d1520' && pd.ink === '#e6eef7' && pd.warn === '#58a6ff');
  check('what the pack does not set stays Divan\'s', L.red === K.LIGHT.red && D.run === K.DARK.run && L.scheme === 'light');
  check('an unknown key is ignored', !('bogus' in L) && D.scheme === 'dark');
  check('an invalid colour is ignored, Divan\'s stands', L.ink2 === K.LIGHT.ink2 && D.ink3 === K.DARK.ink3);
  check('Divan\'s own tables are untouched', K.LIGHT.amber === '#8a560c' && K.DARK.bg === '#18191c'
    && K.light.bg === '#f1f1ef');
  const card = R.render('dark', h(R.parts.Card, null, h(Text, null, 'x')));
  check('a part drawn in the brand: a card on the brand\'s surface', R.paint(card).has('#142030'), [...R.paint(card)]);

  // ── fonts ─────────────────────────────────────────────────────────────────
  B.setBrand(answer);
  check('before the files load: still Geist', theme.family(400, false) === 'Geist-Regular');
  const written = {};
  const registered = {};
  const got = await B.loadBrandFonts({
    write: (name, bytes, ext) => { written[name] = { bytes, ext }; return `file:///cache/${name}.${ext}`; },
    load: async (families) => { Object.assign(registered, families); },
  });
  const ui = `Brand-${answer.version.slice(0, 8)}-ui-`;
  const ttf = fs.readFileSync(path.join(repo, 'docs/examples/brand/fonts/Poppins-SemiBold.ttf'));
  check('the pack\'s font files are written out byte for byte and registered',
    got.length === 4 && Object.values(written).every((w) => w.ext === 'ttf' && Buffer.from(w.bytes).equals(ttf))
    && registered[`${ui}400`] === `file:///cache/${ui}400.ttf`);
  check('the pack\'s typeface is used in place of Geist', theme.family(400, false) === `${ui}400`
    && theme.family('bold', false) === `${ui}700` && theme.family(800, false) === `${ui}700`);
  const txt = R.render('light', h(Text, { style: { fontWeight: '600' } }, 'Harbor'));
  check('…by the text the app draws', fontOf(txt).includes(`${ui}600`), fontOf(txt));
  check('a role the pack has no font for stays Geist Mono', theme.family(400, true) === 'GeistMono-Regular'
    && fontOf(R.render('light', h(Text, { mono: true }, '12'))).includes('GeistMono-Regular'));
  B.resetBrand(answer);                                   // the brand, with nothing loaded
  await B.loadBrandFonts({ write: () => { throw new Error('disk full'); }, load: async () => {} });
  check('a font that fails to load falls back to Geist', theme.family(400, false) === 'Geist-Regular');

  // ── icons ─────────────────────────────────────────────────────────────────
  const search = R.render('light', h(Icon, { name: 'search', size: 20, color: '#123456' }));
  const svg = fs.readFileSync(path.join(repo, 'docs/examples/brand/icons/search.svg'), 'utf8');
  check('the pack\'s search SVG is drawn in place of the Material icon, in the asked colour',
    search.includes('data-rn="SvgXml"') && !search.includes('data-rn="Path"')
    && search.includes('data-color="#123456"') && B.brandIcon('search') === svg);
  const gear = R.render('light', h(Icon, { name: 'settings', size: 20 }));
  check('an icon the pack has not got is the Material one', gear.includes('data-rn="Path"') && !gear.includes('SvgXml'));

  // ── name and logo ─────────────────────────────────────────────────────────
  const welcome = R.render('light', h(Welcome));
  check('the welcome screen shows the pack\'s name and logo in place of the seal',
    /data-label="Harbor"/.test(welcome) && welcome.includes('data-rn="SvgXml"') && welcome.includes('0 0 64 64'));

  // ── kept across launches; an empty answer never erases it ─────────────────
  let kept = null;
  B.resetBrand();
  await B.keepBrandIn({ read: async () => null, write: (text) => { kept = text; } });
  B.setBrand(answer);
  check('a brand delivered is kept', kept && JSON.parse(kept).brand.name === 'Harbor');
  const before = kept;
  let told = 0;
  const off = B.onBrand(() => { told++; });
  for (const empty of [{ version: '', brand: {}, assets: {} }, { version: answer.version, brand: {}, assets: {} }, null, undefined, {}]) {
    B.setBrand(empty);
  }
  off();
  check('an empty brand.get answer erases nothing: not on screen, not in the kept file, no re-render',
    B.brandName() === 'Harbor' && B.hasBrand() && kept === before && told === 0);

  // The next launch: a fresh module that has only the kept file.
  const file = require.resolve(path.join(root, 'src/brand.ts'));
  delete require.cache[file];
  const B2 = require(file);
  check('a fresh launch starts with no brand until the kept one is read', !B2.hasBrand());
  await B2.keepBrandIn({ read: async () => kept, write: () => {} });
  check('the next launch draws branded before any socket opens',
    B2.brandName() === 'Harbor' && B2.brandTokens('dark').bg === '#0d1520' && B2.brandVersion() === answer.version);
  B2.setBrand({ version: '', brand: {}, assets: {} });
  check('…and a computer without a pack does not take it away', B2.brandName() === 'Harbor');
  await B2.keepBrandIn({ read: async () => '{not json', write: () => {} });
  check('an unreadable kept file is no brand, not a crash, and keeps what is there', B2.brandName() === 'Harbor');

  B.resetBrand();
  const bad = checks.filter(([, ok]) => !ok);
  for (const [name, ok, detail] of checks) {
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${!ok && detail !== undefined ? `\n      ${JSON.stringify(detail)}` : ''}`);
  }
  console.log(`\n${checks.length - bad.length}/${checks.length} passed`);
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
