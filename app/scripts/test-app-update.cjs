/** An app the App Store has a newer version of is held at one page until it is
 *  updated (src/app-update.ts, src/components/update-wall.tsx).
 *
 *   · versions compare part by part as numbers: 1.1.10 > 1.1.9, 1.2 > 1.1.9,
 *     an equal or older live version is not "behind";
 *   · a newer version that needs a later iOS than the phone has is "current";
 *   · every way the lookup can fail (offline, a non-200, a body without a
 *     version, a version that does not parse) is "unknown", and the app opens
 *     with no page and nothing said;
 *   · with a newer version live the page is up, on the window, over a stand-in
 *     app whose Chats, Dashboard and Settings presses it hides; Back (Android's
 *     close request) leaves it up;
 *   · its one button asks for the App Store app's page, falling back to https,
 *     and the page stays up until a lookup says this version is current;
 *   · the lookup is asked again on every return to the foreground.
 *
 *  Run: node scripts/test-app-update.cjs
 */
const path = require('path');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}

const RN = require('react-native');
// The phone's side of things: what the app asked to open, and the foreground.
const opened = [];
let refuseStoreApp = false;
RN.Linking.openURL = (url) => {
  opened.push(url);
  return refuseStoreApp && url.startsWith('itms-apps:') ? Promise.reject(new Error('no store')) : Promise.resolve();
};
const appState = [];
RN.AppState.addEventListener = (ev, fn) => { appState.push(fn); return { remove() { appState.splice(appState.indexOf(fn), 1); } }; };
require('expo-constants').default.expoConfig = { extra: {}, ios: { bundleIdentifier: 'org.example.divan' } };

const U = require(path.join(root, 'src/app-update.ts'));
const { UpdateWall } = require(path.join(root, 'src/components/update-wall.tsx'));
const own = require(path.join(root, 'app.json')).expo.version;

/** A lookup answer, the way `fetch` hands it over. */
const asked = [];
let answer;
const reply = (status, body) => () => Promise.resolve({ status, json: () => Promise.resolve(body) });
const found = (version) => reply(200, { resultCount: 1, results: [{ version, trackId: 42, trackViewUrl: 'https://apps.apple.com/app/id42' }] });
globalThis.fetch = (url) => { asked.push(url); return answer(); };
const OFFLINE = () => Promise.reject(new TypeError('Network request failed'));
const FAILURES = {
  offline: OFFLINE,
  'a non-200': reply(503, {}),
  'a body with no version': reply(200, { resultCount: 0, results: [] }),
  'a version that does not parse': found('1.2-beta'),
  'a body that is not JSON': () => Promise.resolve({ status: 200, json: () => Promise.reject(new SyntaxError('x')) }),
};

/** One version past this one, and one before it, from app.json. */
const parts = own.split('.').map(Number);
const NEWER = [...parts.slice(0, -1), parts[parts.length - 1] + 1].join('.');
const OLDER = parts.join('.') === '0.0.0' ? '0.0.0' : [...parts.slice(0, -1), Math.max(0, parts[parts.length - 1] - 1)].join('.');

/** What is on screen: the stand-in app (its three places as presses), and the
 *  page over it when it is up. */
function Screen() {
  return h(R.React.Fragment, null,
    h(RN.View, null, ...['Chats', 'Dashboard', 'Settings'].map((t) => h(RN.Pressable, { key: t, onPress() {} }, h(RN.Text, null, t)))),
    h(UpdateWall));
}
const words = (tree) => JSON.stringify(tree.toJSON());
const { FullWindowOverlay } = require('react-native-screens');
const wall = (tree) => tree.root.findAll((n) => n.type === FullWindowOverlay || n.type === RN.Modal);
const presses = (tree) => tree.root.findAll((n) => n.type === RN.Pressable);
const settle = () => act(async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); });
const foreground = () => act(async () => { for (const fn of [...appState]) fn('active'); });

const checks = [];
const ok = (name, cond) => checks.push([name, !!cond]);
(async () => {
  // ── the comparison ─────────────────────────────────────────────────────
  ok('1.1.10 is newer than 1.1.9', U.isNewer('1.1.10', '1.1.9') === true);
  ok('1.2 is newer than 1.1.9', U.isNewer('1.2', '1.1.9') === true);
  ok('an equal version is not newer (1.1.9 / 1.1.9, 1.2 / 1.2.0)', U.isNewer('1.1.9', '1.1.9') === false && U.isNewer('1.2', '1.2.0') === false);
  ok('an older version is not newer (1.1.9 / 1.1.10, 1.1.9 / 1.2)', U.isNewer('1.1.9', '1.1.10') === false && U.isNewer('1.1.9', '1.2') === false);
  ok('a version that does not parse is no answer', [undefined, null, 12, '', 'abc', '1..2', '1.2-beta', 'v1.2'].every((v) => U.isNewer(v, '1.0') === null));

  // ── the lookup ────────────────────────────────────────────────────────
  answer = found('1.1.10');
  const v = await U.checkStore('org.example.divan', '1.1.9');
  ok('the lookup asks Apple by the bundle id', asked.at(-1) === 'https://itunes.apple.com/lookup?bundleId=org.example.divan');
  ok('newer live: behind, with the store page from the answer', v.kind === 'behind' && v.store.id === 42 && v.store.url === 'https://apps.apple.com/app/id42');
  answer = found('1.1.9');
  ok('equal live: current', (await U.checkStore('org.example.divan', '1.1.9')).kind === 'current');
  answer = found('1.1.8');
  ok('older live: current', (await U.checkStore('org.example.divan', '1.1.9')).kind === 'current');
  // A newer one this phone's iOS is too old to install: nothing to update to.
  const needs = (os) => reply(200, { resultCount: 1, results: [{ version: '1.1.10', minimumOsVersion: os, trackId: 42 }] });
  const phoneOs = RN.Platform.Version;
  RN.Platform.Version = '16.7';
  answer = needs('17.0');
  ok('newer live for a later iOS than the phone has: current', (await U.checkStore('org.example.divan', '1.1.9')).kind === 'current');
  answer = needs('16.0');
  ok('newer live for this iOS: behind', (await U.checkStore('org.example.divan', '1.1.9')).kind === 'behind');
  RN.Platform.Version = phoneOs;
  for (const [name, a] of Object.entries(FAILURES)) {
    answer = a;
    ok(`${name}: unknown`, (await U.checkStore('org.example.divan', '1.1.9')).kind === 'unknown');
  }
  const n = asked.length;
  ok('no bundle id: nothing is asked', (await U.checkStore(null, '1.1.9')).kind === 'unknown' && asked.length === n);
  ok('the bundle id is read from the expo config', (asked.length = 0, answer = found('1.0'), await U.checkStore(), asked[0]?.endsWith('bundleId=org.example.divan')));

  // ── the app opens as it does today when the lookup fails or is current ──
  for (const [name, a] of [...Object.entries(FAILURES), ['an equal version', found(own)], ['an older version', found(OLDER)]]) {
    answer = a;
    let tree;
    await act(async () => { tree = TR.create(h(Screen)); });
    await settle();
    ok(`${name} at launch: no page, nothing said, the app is all there is`,
      wall(tree).length === 0 && !/update|Update|error|wrong/.test(words(tree)) && presses(tree).length === 3);
    await act(async () => { tree.unmount(); });
  }

  // ── a newer version live ─────────────────────────────────────────────
  answer = found(NEWER);
  asked.length = 0;
  let tree;
  await act(async () => { tree = TR.create(h(Screen)); });
  await settle();
  const en = require(path.join(root, 'src/i18n.ts'));
  const t = (k) => en.t(k);
  // The harness's `useT` hands back the key it was asked for, so the words on
  // the page are the keys it asked the string table for.
  const said = (node) => node.findAll((n) => n.type === 'span' && n.props['data-rn'] === 'Text')
    .flatMap((n) => n.children.filter((c) => typeof c === 'string'));
  ok('newer at launch: the page is up, on the window', wall(tree).length === 1 && said(wall(tree)[0]).includes('updateTitle'));
  ok('every word on the page is from the string table, which has English for it',
    said(wall(tree)[0]).join(' ') === 'updateTitle updateBody updateBtn'
    && ['updateTitle', 'updateBody', 'updateBtn'].every((k) => t(k) && t(k) !== k));
  const inWall = wall(tree)[0].findAll((n) => n.type === RN.Pressable);
  ok('the page carries one button and nothing else to press', inWall.length === 1);
  // The page covers the window: absolute, all four edges, the page's own ground.
  const cover = wall(tree)[0].findAll((n) => n.props?.accessibilityViewIsModal)[0];
  const st = cover && RN.StyleSheet.flatten(cover.props.style);
  ok('the page covers the whole window, the app under it hidden from touch and VoiceOver',
    st && st.position === 'absolute' && st.top === 0 && st.bottom === 0 && st.left === 0 && st.right === 0 && !!st.backgroundColor);

  // Back on Android is the layer's close request: it does nothing.
  RN.Platform.OS = 'android';
  await act(async () => { tree.update(h(Screen)); });
  const modal = tree.root.findAll((n) => n.type === RN.Modal)[0];
  ok('on Android the page is a modal whose Back is refused', !!modal && typeof modal.props.onRequestClose === 'function');
  await act(async () => { modal.props.onRequestClose(); });
  ok('Back: the page is still up', wall(tree).length === 1 && said(wall(tree)[0]).includes('updateTitle'));
  RN.Platform.OS = 'ios';
  await act(async () => { tree.update(h(Screen)); });

  // The one button: the App Store app, and the page stays.
  const button = () => wall(tree)[0].findAll((n) => n.type === RN.Pressable)[0];
  await act(async () => { button().props.onPress(); });
  await settle();
  ok('the button asks for the App Store app’s page', opened.at(-1) === 'itms-apps://apps.apple.com/app/id42');
  ok('after the button the page is still up', wall(tree).length === 1);
  refuseStoreApp = true;
  await act(async () => { button().props.onPress(); });
  await settle();
  ok('no App Store app: the https page instead', opened.slice(-2).join(' ') === 'itms-apps://apps.apple.com/app/id42 https://apps.apple.com/app/id42');
  refuseStoreApp = false;

  // Back from the store, still not updated, or no answer: still up.
  const before = asked.length;
  await foreground();
  await settle();
  ok('a return to the foreground asks again', asked.length === before + 1);
  ok('back from the store, still behind: still up', wall(tree).length === 1);
  answer = OFFLINE;
  await foreground();
  await settle();
  ok('back from the store, lookup fails: still up (not let through)', wall(tree).length === 1);
  answer = found(own);
  await foreground();
  await settle();
  ok('back from the store, the lookup says current: the page is gone', wall(tree).length === 0 && presses(tree).length === 3);
  // …and it comes back if a newer one is published while the app is open.
  answer = found(NEWER);
  await foreground();
  await settle();
  ok('a newer one published later: the page is up on the next return', wall(tree).length === 1);
  await act(async () => { tree.unmount(); });
  ok('unmounting stops listening to the foreground', appState.length === 0);

  let bad = 0;
  for (const [name, pass] of checks) { console.log(`${pass ? '✓' : '✗'} ${name}`); if (!pass) bad++; }
  process.exit(bad ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
