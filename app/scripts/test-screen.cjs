/** The remote screen on the phone, mounted and tapped (#213).
 *
 *  The screen is stood up live — `react-test-renderer`, because a refusal has
 *  to re-render — over the shared harness, with the socket swapped for a
 *  recorder and the gesture handler taken straight off `PanResponder.create`.
 *  What is asserted is what goes to the computer, in order:
 *
 *   · a tap on the live frame is `screen.input` with a normalised click;
 *   · Paste is `screen.clipboard.set` with the phone's text, then the
 *     computer's own paste shortcut; Copy from remote is its copy shortcut,
 *     then `screen.clipboard.get`, and the text lands on the phone;
 *   · with control off or refused (Accessibility on a Mac) the screen says why
 *     in words and a tap is not sent;
 *   · a second tap at the same spot is the second click of a double-click, a
 *     drag let go off the picture lets go at its edge, and two fingers that
 *     land together scroll as far as they travel;
 *   · a picture that is slow to come is waited for, not asked for again, and
 *     the next one is asked for smaller.
 *
 *  Run: node scripts/test-screen.cjs
 */
const Module = require('module');
const path = require('path');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;

// ── what the screen reaches for ─────────────────────────────────────────────
const calls = [];
let inputRefusal = null;
let remoteCaps = null;
const client = {
  call: async (type, data) => {
    calls.push({ type, data });
    if (type === 'screen.info') return { ...remoteCaps };
    if (type === 'screen.input' && inputRefusal) throw Object.assign(new Error(inputRefusal.message), inputRefusal);
    if (type === 'screen.clipboard.get') return { text: 'words on the computer', truncated: false };
    if (type === 'screen.clipboard.set') return { chars: data.text.length };
    return {};
  },
};
const beneath = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request === 'expo-screen-orientation') {
    return { lockAsync: () => Promise.resolve(), OrientationLock: { DEFAULT: 0, LANDSCAPE: 1, PORTRAIT_UP: 2 } };
  }
  if (request.startsWith('.') && parent
      && path.resolve(path.dirname(parent.filename), request) === path.join(root, 'src/ws')) return { client };
  return beneath.call(this, request, parent, isMain);
};
const clip = require('expo-clipboard');
let phoneClipboard = 'from the phone · \u015f';
clip.getStringAsync = async () => phoneClipboard;
clip.setStringAsync = async (t) => { phoneClipboard = t; return true; };
const RN = require('react-native');
let gesture = null;
RN.PanResponder = { create: (cfg) => { gesture = cfg; return { panHandlers: {} }; } };
RN.PixelRatio.getPixelSizeForLayoutSize = (n) => n * 3;
// The clock and the frame watchdog, in the check's hands: a slow line is ten
// seconds that pass in no time at all.
const realNow = Date.now;
let skew = 0;
Date.now = () => realNow() + skew;
const { WATCHDOG_MS } = require(path.join(root, 'src/screen.ts'));
const watchdogs = [];
const realInterval = globalThis.setInterval;
globalThis.setInterval = (fn, ms, ...rest) => {
  if (ms === WATCHDOG_MS) watchdogs.push(fn);
  return realInterval(fn, ms, ...rest);
};

const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}

const ACCESSIBILITY = 'macOS has not granted this app Accessibility permission, so clicks would go nowhere — '
  + 'System Settings › Privacy & Security › Accessibility';
const MAC = { view: true, control: true, enabled: true, os: 'Darwin', reason: null, displays: [] };

const checks = [];
const ready = (async () => {
  R.words.real();
  remoteCaps = { ...MAC };
  const stand = (screen) => R.store.set({
    host: { id: 'h1', name: 'studio', host: '100.64.0.1', port: 8790, token: 't'.repeat(32) },
    conn: 'online', hostInfo: { name: 'studio', os: 'Darwin', screen },
  });
  stand({ ...MAC });
  const Screen = require(path.join(root, 'app/screen.tsx')).default;
  const view = () => h(R.theme.ForceScheme, { scheme: 'dark' }, h(Screen));
  let page;
  await act(async () => { page = TR.create(view()); });
  const settle = async (ms = 20) => { await act(async () => { await new Promise((r) => setTimeout(r, ms)); }); };
  await settle();
  const canvas = page.root.findAll((n) => typeof n.props.onLayout === 'function')[0];
  await act(async () => { canvas.props.onLayout({ nativeEvent: { layout: { x: 0, y: 0, width: 800, height: 450 } } }); });
  const tap = async (x, y) => {
    await act(async () => {
      gesture.onPanResponderGrant({ nativeEvent: { pageX: x, pageY: y, touches: [{}] } });
      gesture.onPanResponderRelease({ nativeEvent: { pageX: x, pageY: y } });
    });
    await settle();
  };
  const press = async (label) => {
    const [p] = page.root.findAll((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function'
      && typeof n.type !== 'string');
    if (!p) return false;
    await act(async () => { p.props.onPress(); });
    await settle(250);
    return true;
  };
  const words = () => JSON.stringify(page.toJSON());
  const inputs = () => calls.filter((c) => c.type === 'screen.input').map((c) => c.data.actions[0]);

  // 1 · a tap
  calls.length = 0;
  await tap(200, 112.5);
  const [click] = inputs();
  checks.push(['screen: a tap on the live frame sends screen.input with a normalised left click',
    click?.kind === 'click' && click.button === 'left' && click.x === 0.25 && click.y === 0.25]);

  // 1b · a long press is a right-click and nothing else. Lifting the finger
  // used to send a left button-up as well, and a Mac or a PC takes that stray
  // up as a left-click on the menu the right-click had just opened.
  calls.length = 0;
  await act(async () => {
    gesture.onPanResponderGrant({ nativeEvent: { pageX: 200, pageY: 112.5, touches: [{}] } });
  });
  await settle(550);
  await act(async () => {
    gesture.onPanResponderMove({ nativeEvent: { pageX: 230, pageY: 140, touches: [{}] } }, { dx: 30, dy: 27.5 });
    gesture.onPanResponderRelease({ nativeEvent: { pageX: 230, pageY: 140 } });
  });
  await settle();
  const held = inputs();
  checks.push(['screen: a long press sends one right-click, and lifting or sliding the finger after it sends no left button',
    held.length === 1 && held[0].kind === 'click' && held[0].button === 'right'
    && held[0].x === 0.25 && held[0].y === 0.25]);

  // 1c · a double tap. Every tap used to be its own single click, so a Mac
  // never saw a double-click and nothing opened.
  calls.length = 0;
  await tap(600, 337.5);
  await tap(604, 339);
  const runs = calls.filter((c) => c.type === 'screen.input').map((c) => c.data.actions);
  checks.push(['screen: a second tap at the same spot is sent as the second click of a double-click, where the first landed',
    runs.length === 2 && runs[0].length === 1 && runs[0][0].kind === 'click'
    && runs[1].length === 2 && runs[1][0].kind === 'down' && runs[1][1].kind === 'up'
    && runs[1].every((a) => a.clicks === 2 && a.button === 'left' && a.x === 0.75 && a.y === 0.75)]);

  // 1d · a drag let go off the picture lets go at its edge, not back where it
  // began.
  await settle(400);
  calls.length = 0;
  await act(async () => {
    gesture.onPanResponderGrant({ nativeEvent: { pageX: 400, pageY: 225, touches: [{}] } });
    gesture.onPanResponderMove({ nativeEvent: { pageX: 600, pageY: 225, touches: [{}] } }, { dx: 200, dy: 0 });
    gesture.onPanResponderMove({ nativeEvent: { pageX: 880, pageY: 225, touches: [{}] } }, { dx: 480, dy: 0 });
    gesture.onPanResponderRelease({ nativeEvent: { pageX: 880, pageY: 225 } });
  });
  await settle();
  const dragged = inputs();
  const lift = dragged[dragged.length - 1];
  checks.push(['screen: a drag let go beside the picture takes the pointer to the edge and lets go there',
    dragged[0]?.kind === 'down' && dragged[0].x === 0.5
    && dragged.some((a) => a.kind === 'move' && a.x === 1)
    && lift?.kind === 'up' && lift.x === 1 && lift.y === 0.5]);

  // 1e · two fingers landing together and moving 80 points down scroll 80
  // points' worth (three units a point, 120 to the notch), towards the top.
  calls.length = 0;
  const pair = (y) => [{ pageX: 300, pageY: y }, { pageX: 500, pageY: y }];
  await act(async () => {
    gesture.onPanResponderGrant({ nativeEvent: { pageX: 300, pageY: 150, touches: pair(150) } });
    for (let i = 1; i <= 8; i++) {
      gesture.onPanResponderMove({ nativeEvent: { pageX: 300, pageY: 150 + 10 * i, touches: pair(150 + 10 * i) } },
        { dx: 0, dy: 10 * i });
    }
    gesture.onPanResponderRelease({ nativeEvent: { pageX: 300, pageY: 230 } });
  });
  await settle();
  const wheel = inputs().filter((a) => a.kind === 'scroll');
  checks.push(['screen: two fingers that land together scroll as far as they travel, in their direction',
    wheel.length === 2 && wheel.reduce((n, a) => n + a.dy, 0) === 240 && wheel.every((a) => !a.dx)
    && !inputs().some((a) => a.kind !== 'scroll')]);

  // 2 · Paste
  calls.length = 0;
  const pasted = await press('Paste');
  const setAt = calls.findIndex((c) => c.type === 'screen.clipboard.set');
  const vAt = calls.findIndex((c) => c.type === 'screen.input' && c.data.actions[0].key === 'v');
  checks.push(['screen: Paste is in the toolbar, sets the computer\'s clipboard to the phone\'s text, then sends ⌘V to the Mac',
    pasted && setAt >= 0 && calls[setAt].data.text === 'from the phone · \u015f' && vAt > setAt
    && JSON.stringify(calls[vAt].data.actions[0].mods) === '["cmd"]']);

  // 3 · Copy from remote
  calls.length = 0;
  const copied = await press('Copy from remote');
  const cAt = calls.findIndex((c) => c.type === 'screen.input' && c.data.actions[0].key === 'c');
  const getAt = calls.findIndex((c) => c.type === 'screen.clipboard.get');
  checks.push(['screen: Copy from remote sends ⌘C, reads the computer\'s clipboard and puts it on the phone',
    copied && cAt >= 0 && getAt > cAt && JSON.stringify(calls[cAt].data.actions[0].mods) === '["cmd"]'
    && phoneClipboard === 'words on the computer' && words().includes('Copied 21 characters to this phone')]);

  // 4 · control off, from host.status
  stand({ ...MAC, enabled: false });
  await act(async () => { page.update(view()); });
  await settle();
  calls.length = 0;
  await tap(200, 112.5);
  checks.push(['screen: with control turned off elsewhere the screen follows host.status, says so in words, and a tap is not sent',
    words().includes('Remote control is off on this computer') && inputs().length === 0
    && !page.root.findAll((n) => n.props.accessibilityLabel === 'Paste').length]);

  // 5 · Accessibility missing
  stand({ ...MAC, control: false, reason: ACCESSIBILITY });
  await act(async () => { page.update(view()); });
  await settle();
  checks.push(['screen: a Mac without Accessibility shows the daemon\'s reason in words',
    page.root.findAll((n) => n.props.accessibilityLabel === 'Why control is unavailable')
      .some((n) => JSON.stringify(n.props.children).includes('Accessibility'))]);

  // 6 · refused by the daemon after the screen thought it could
  stand({ ...MAC });
  await act(async () => { page.update(view()); });
  await settle();
  inputRefusal = { code: 'control_unavailable', message: ACCESSIBILITY };
  remoteCaps = { ...MAC, control: false, reason: ACCESSIBILITY };
  calls.length = 0;
  await tap(400, 225);
  checks.push(['screen: a tap the daemon refuses shows its reason and the screen asks again what is allowed',
    words().includes('Accessibility') && calls.some((c) => c.type === 'screen.info')]);
  inputRefusal = null;

  const { StyleSheet } = RN;
  // 7 · a slow line. The picture asked for is still coming ten seconds on: it
  // is waited for rather than asked for again, which would start its download
  // over every few seconds and never show anything.
  const frames = () => [...new Set(page.root.findAll((n) => typeof n.props.onLoadEnd === 'function'
    && /\/screen\.jpg/.test(n.props.source?.uri ?? '')).map((n) => n.props.source.uri))];
  const onScreen = () => page.root.findAll((n) => typeof n.props.onLoadEnd === 'function'
    && StyleSheet.flatten(n.props.style)?.opacity === 1).map((n) => n.props.source?.uri)[0];
  const coming = frames();
  skew += 10_000;
  await act(async () => { for (const w of watchdogs) w(); });
  await settle();
  const waited = frames();
  checks.push(['screen: a picture still on its way after ten seconds is waited for, not asked for again',
    coming.length === 1 && waited.length === 1 && waited[0] === coming[0]]);
  // It arrives; the next one is asked for smaller and at a lower quality.
  await act(async () => {
    page.root.findAll((n) => typeof n.props.onLoadEnd === 'function' && n.props.source?.uri === coming[0])[0]
      ?.props.onLoadEnd();
  });
  await settle(120);
  const next = frames().find((u) => u !== coming[0]);
  const q = (u, k) => Number(new URL(u).searchParams.get(k));
  const drawn = onScreen() === coming[0];
  // One that never comes at all is asked for again in the end.
  skew += 30_000;
  await act(async () => { for (const w of watchdogs) w(); });
  await settle();
  checks.push(['screen: the slow picture is drawn, the next is asked for smaller and at a lower quality, '
    + 'and one that never comes is asked for again after the stall limit',
    drawn && !!next && q(next, 'w') < 800 * 3 && q(next, 'q') < 72
    && frames().some((u) => u !== coming[0] && u !== next)]);

  await act(async () => { page.unmount(); });
})();

module.exports = { checks, ready };

if (require.main === module) {
  ready.then(() => {
    let bad = 0;
    for (const [name, ok] of checks) {
      console.log((ok ? '  ok    ' : '  FAIL  ') + name);
      if (!ok) bad++;
    }
    console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
    process.exit(bad ? 1 : 0);
  }).catch((e) => { console.error(e); process.exit(1); });
}
