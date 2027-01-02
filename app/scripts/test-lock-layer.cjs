/** The app lock covers everything the app has open. The root layout is real,
 *  in a test renderer, with the native parts it reaches for stood in:
 *
 *    · the lock is drawn on the window layer (`FullWindowOverlay` on iOS),
 *      where sheets, full-screen pages, menus and dialogs are drawn too, and
 *      after them;
 *    · a menu open when the app locks is put away;
 *    · a dialog is not drawn while the app is locked, and is back once it is
 *      unlocked.
 *
 *  Run: node scripts/test-lock-layer.cjs
 */
const Module = require('node:module');
const path = require('node:path');
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error']) {
  const real = console[k];
  console[k] = (...a) => { if (!/act\(|not wrapped/.test(String(a[0]))) real(...a); };
}
const root = path.join(__dirname, '..');
RN.Settings = { get: () => undefined };
RN.AppState = { currentState: 'active', addEventListener: () => ({ remove() {} }) };
RN.Animated.ValueXY = class ValueXY { constructor() { this.x = new RN.Animated.Value(0); this.y = new RN.Animated.Value(0); } };
RN.Animated.event = () => () => {};

// What the layout reaches for beyond the screens: fonts, the status bar, the
// notification centre, push, and the App Store lookup. None of it is asked
// anything a check reads.
const STANDS = {
  'expo-font': { useFonts: () => [true, null], loadAsync: () => Promise.resolve() },
  'expo-status-bar': { StatusBar: () => null },
  'expo-notifications': { getLastNotificationResponseAsync: () => Promise.resolve(null),
                          addNotificationResponseReceivedListener: () => ({ remove() {} }),
                          addNotificationReceivedListener: () => ({ remove() {} }),
                          setNotificationHandler: () => {}, getPresentedNotificationsAsync: () => Promise.resolve([]) },
};
let openFileCalls = 0;
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (STANDS[request]) return STANDS[request];
  if (request.startsWith('.') && parent) {
    const to = path.resolve(path.dirname(parent.filename), request);
    if (to === path.join(root, 'src/app-update')) return { checkStore: async () => ({ kind: 'unknown' }), openStore() {} };
    if (to === path.join(root, 'src/open-file')) return { openFile: async () => { openFileCalls++; }, clearExternalFiles() {} };
    if (to === path.join(root, 'src/push')) {
      return { getOpenChat: () => null, jumpInChat() {}, protectChat() {}, isProtectedChat: () => false,
               registerForPush: async () => null };
    }
  }
  return beneath.call(this, request, parent, main);
};

R.words.real();
const overlay = require(path.join(root, 'src/components/overlay.tsx'));
const { Gallery } = require(path.join(root, 'src/components/media.tsx'));
const { Diagram } = require(path.join(root, 'src/components/diagram.tsx'));
const { LimitsRing } = require(path.join(root, 'src/components/limits.tsx'));
const RootLayout = require('../app/_layout.tsx').default;

const checks = [];
const check = (name, ok, got) => checks.push([ok ? name : `${name} — ${JSON.stringify(got)}`, !!ok]);
const flush = () => act(async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0)); });

let app;
/** Each window layer in the order it is drawn, by the words on it. */
const layers = () => app.root.findAll((n) => n.type?.displayName === 'FullWindowOverlay')
  .map((n) => JSON.stringify(n.findAll((x) => typeof x.props.children === 'string').map((x) => x.props.children)));
const modals = () => app.root.findAll((n) => n.type?.displayName === 'Modal');

function OpenSurfaces() {
  return h(React.Fragment, null,
    h(RootLayout),
    h(LimitsRing, { provider: 'claude', label: 'Max', dot: '#22c55e' }),
    h(Gallery, { items: [{ kind: 'image', path: '/p/a.jpg', name: 'a.jpg' }], start: 0, onClose() {} }),
    h(Diagram, { code: 'graph LR\n  A-->B' }),
  );
}

async function main() {
  const future = Math.floor(Date.now() / 1000) + 3600;
  R.store.reset();
  R.store.set({ ready: true, locked: false, init: async () => {}, unlock: async () => false, lock() {},
    setPushToken() {}, foreground() {}, conn: 'idle', hostInfo: null,
    defaults: { provider: 'claude', model: 'opus', effort: 'high' }, host: { host: '100.64.0.1', port: 8790, token: 't' }, hosts: [],
    accounts: [], busy: {},
    limits: { 'default-claude': [{ window: 'five_hour', utilization: 0.4, resets_at: future, at: future - 3600 }] } });
  await act(async () => { app = TR.create(h(OpenSurfaces)); });
  await flush();

  // Open every surface that sits above a screen: a menu, a usage card, the
  // media viewer, and a full-screen diagram.
  await act(async () => {
    overlay.openMenu({ anchor: { x: 0, y: 0, width: 10, height: 10 }, items: [{ label: 'Rename chat', onPress() {} }] });
  });
  const ringTap = app.root.findAll((n) => n.type?.displayName === 'Pressable'
    && n.findAll((x) => x.props.children === 'Max').length > 0)[0];
  await act(async () => { ringTap.props.onPress(); });
  await flush();

  const diagramBox = app.root.findAll((n) => n.props.testID === 'diagram' && typeof n.props.onLayout === 'function')[0];
  await act(async () => { diagramBox.props.onLayout({ nativeEvent: { layout: { width: 202 } } }); });
  const webview = app.root.findAll((n) => typeof n.props.onMessage === 'function')[0];
  await act(async () => { webview.props.onMessage({ nativeEvent: { data: JSON.stringify({ t: 'size', w: 600, h: 300 }) } }); });
  const expandDiagram = app.root.findAll((n) => n.props.testID === 'diagram-open' && typeof n.props.onPress === 'function')[0];
  await act(async () => { expandDiagram.props.onPress(); });
  await flush();

  const sharePress = app.root.findAll((n) => n.type?.displayName === 'Pressable'
    && n.findAll((x) => x.props.name === 'ios_share').length > 0)[0].props.onPress;
  await act(async () => { await sharePress(); });
  const sharedWhileUnlocked = openFileCalls;

  const menuUp = layers().some((l) => l.includes('Rename chat'));
  const limitsUp = layers().some((l) => l.includes('Usage'));
  const modalsBefore = modals().length;

  // Now lock the app: every sheet and screen inside <Stack> sits beneath the
  // window-layer lock, and every floating layer or modal puts itself away.
  R.store.set({ locked: true });
  await act(async () => { app.update(h(OpenSurfaces)); });
  await flush();
  await act(async () => { overlay.alert('Delete chat?', 'This cannot be undone.'); });
  await act(async () => { await sharePress(); });
  await flush();
  const locked = layers();
  const modalsWhileLocked = modals().length;
  const topKids = app.toJSON();
  const rootTree = Array.isArray(topKids) ? topKids[0] : topKids;
  const childKinds = (rootTree?.children ?? []).map((c) => c.props?.['data-rn']);
  const stackBeforeLock = childKinds.indexOf('Stack') >= 0
    && childKinds.indexOf('Stack') < childKinds.lastIndexOf('FullWindowOverlay');

  check('the lock is drawn on the window layer after the navigation stack, and no menu, usage card or modal stays above it',
    menuUp && limitsUp && modalsBefore === 2 && modalsWhileLocked === 0 && stackBeforeLock
    && locked.length === 1 && locked[0].includes('Locked') && locked[0].includes('Unlock'),
    { menuUp, limitsUp, modalsBefore, modalsWhileLocked, stackBeforeLock, locked });
  check('sharing from the media viewer does nothing once the app is locked',
    sharedWhileUnlocked === 1 && openFileCalls === 1, { sharedWhileUnlocked, openFileCalls });

  R.store.set({ locked: false });
  await act(async () => { app.update(h(OpenSurfaces)); });
  await flush();
  const open = layers();
  check('…the menu and usage card stay put away, and the dialog comes back once the app is unlocked',
    open.length === 1 && open[0].includes('Delete chat?')
    && !open.some((l) => l.includes('Rename chat') || l.includes('Usage') || l.includes('Locked')), { open });
  await act(async () => app.unmount());
}

main().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) { console.log(`${ok ? '  ok  ' : '  FAIL'}  ${name}`); if (!ok) failed++; }
  console.log(failed ? `${failed} of ${checks.length} failed` : `all ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
}).catch((e) => { console.error(e); process.exit(1); });
