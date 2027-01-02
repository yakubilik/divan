/** A chat answer wears the brand pack too (src/components/chat.tsx).
 *
 *  An assistant answer is drawn by the Markdown renderer, which bakes the
 *  palette and the typeface into its styles once and keeps them. This renders
 *  one answer through the chat's real Markdown path (as test-secret-share.cjs
 *  does) at each step of a brand's arrival, in the same process, so a renderer
 *  built at an earlier step is still about:
 *
 *    - no brand: Divan's colours and Geist;
 *    - the brand delivered, its fonts not loaded yet: the pack's colours, Geist;
 *    - its fonts loaded (a change of no colour): the pack's typeface;
 *    - a replacement pack: its colours and its typeface, not the old ones;
 *    - the brand gone again (a test reset): Divan's own, as before.
 *
 *  Run: node scripts/test-brand-markdown.cjs
 */
const Module = require('module');
const fs = require('fs');
const path = require('path');
const { transform } = require('sucrase');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;

// The real react-native-markdown-display, not render-chat's words-only stand-in.
const MD_SRC = path.join(path.dirname(require.resolve('react-native-markdown-display/package.json')), 'src');
const plainJs = require.extensions['.js'];
require.extensions['.js'] = (mod, filename) => {
  if (!filename.startsWith(MD_SRC)) return plainJs(mod, filename);
  const code = transform(fs.readFileSync(filename, 'utf8'),
    { transforms: ['jsx', 'imports'], jsxRuntime: 'classic', filePath: filename }).code;
  mod._compile(code, filename);
};
const realMd = {};
for (const [req, file] of [
  ['react-native-markdown-display', 'index.js'],
  ['react-native-markdown-display/src/lib/util/cleanupTokens', 'lib/util/cleanupTokens.js'],
  ['react-native-markdown-display/src/lib/util/groupTextTokens', 'lib/util/groupTextTokens.js'],
  ['react-native-markdown-display/src/lib/util/omitListItemParagraph', 'lib/util/omitListItemParagraph.js'],
]) realMd[req] = path.join(MD_SRC, file);
const beneath = Module._load;
Module._load = function load(request, parent, isMain) {
  if (Object.prototype.hasOwnProperty.call(realMd, request)) return beneath.call(this, realMd[request], parent, isMain);
  if (request === 'react-native-webview') return { WebView: () => null };
  return beneath.call(this, request, parent, isMain);
};
const RN = require('react-native');
RN.Image = RN.Image || RN.View;
RN.TouchableWithoutFeedback = RN.TouchableWithoutFeedback || RN.Pressable;
RN.Platform = RN.Platform || { OS: 'ios', select: (o) => o.ios ?? o.default };

const B = require(path.join(root, 'src/brand.ts'));
const K = require(path.join(root, 'src/tokens.ts'));
const { AssistantText } = require(path.join(root, 'src/components/markdown.tsx'));

const checks = [];
const check = (name, ok, detail) => checks.push([name, !!ok, detail]);

const TEXT = 'Plain words, then **a strong one**.';
const answer = (scheme) => R.render(scheme, h(AssistantText, { text: TEXT }));
const fonts = (markup) => R.styles(markup).map((s) => s.fontFamily).filter(Boolean);
const colours = (markup) => R.styles(markup).map((s) => s.color).filter(Boolean);

// A pack of the test's own: a stand-in font file is enough, the loader is a fake.
const FONT = 'data:font/ttf;base64,' + Buffer.from('not really a font').toString('base64');
const pack = (version, light, dark) => ({
  version,
  brand: { name: `Pack ${version}`, tokens: { light, dark }, fonts: { ui: { 400: 'ui-400', 600: 'ui-600' } } },
  assets: { 'ui-400': FONT, 'ui-600': FONT },
});
const FIRST = pack('1111111111111111', { ink2: '#112233', ink: '#223344' }, { ink2: '#aabbcc', ink: '#bbccdd' });
const SECOND = pack('2222222222222222', { ink2: '#445566', ink: '#556677' }, { ink2: '#ddeeff', ink: '#eeffee' });
const loader = { write: (name) => `file:///cache/${name}.ttf`, load: async () => {} };

(async () => {
  // ── no brand: Divan's own, and the renderers are built ───────────────────
  B.resetBrand();
  const plain = { light: answer('light'), dark: answer('dark') };
  check('no brand: the answer is in Geist', fonts(plain.light).includes('Geist-Regular')
    && fonts(plain.light).includes('Geist-SemiBold') && !fonts(plain.light).some((f) => f.startsWith('Brand-')),
  fonts(plain.light));
  check('no brand: the answer is in Divan\'s colours, light and dark',
    colours(plain.light).includes(K.LIGHT.ink2) && colours(plain.dark).includes(K.DARK.ink2),
    [colours(plain.light), colours(plain.dark)]);

  // ── the brand arrives; its fonts are not loaded yet ───────────────────────
  B.setBrand(FIRST);
  let light = answer('light'), dark = answer('dark');
  check('the brand delivered: the answer takes its colours in both schemes',
    colours(light).includes('#112233') && colours(light).includes('#223344') && !colours(light).includes(K.LIGHT.ink2)
    && colours(dark).includes('#aabbcc') && colours(dark).includes('#bbccdd'),
    [colours(light), colours(dark)]);
  check('…and stays in Geist until the pack\'s fonts load', fonts(light).includes('Geist-Regular'), fonts(light));

  // ── its fonts finish loading: no colour changes, the typeface does ────────
  await B.loadBrandFonts(loader);
  light = answer('light');
  check('the pack\'s fonts loaded: the answer is drawn in them, regular and strong',
    fonts(light).includes('Brand-11111111-ui-400') && fonts(light).includes('Brand-11111111-ui-600')
    && !fonts(light).some((f) => f.startsWith('Geist-')), fonts(light));

  // ── a replacement pack ───────────────────────────────────────────────────
  B.setBrand(SECOND);
  await B.loadBrandFonts(loader);
  light = answer('light'); dark = answer('dark');
  check('a replacement pack: its colours, not the old pack\'s',
    colours(light).includes('#445566') && !colours(light).includes('#112233')
    && colours(dark).includes('#ddeeff') && !colours(dark).includes('#aabbcc'), [colours(light), colours(dark)]);
  check('…and its typeface, not the old one', fonts(light).includes('Brand-22222222-ui-400')
    && !fonts(light).some((f) => f.startsWith('Brand-11111111')), fonts(light));

  // ── gone again: Divan's own ──────────────────────────────────────────────
  B.resetBrand();
  check('no brand again: the answer is drawn exactly as before',
    answer('light') === plain.light && answer('dark') === plain.dark);

  const bad = checks.filter(([, ok]) => !ok);
  for (const [name, ok, detail] of checks) {
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${!ok && detail !== undefined ? `\n      ${JSON.stringify(detail)}` : ''}`);
  }
  console.log(`\n${checks.length - bad.length}/${checks.length} passed`);
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
