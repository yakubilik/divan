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
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (STANDS[request]) return STANDS[request];
  if (request.startsWith('.') && parent) {
    const to = path.resolve(path.dirname(parent.filename), request);
    if (to === path.join(root, 'src/app-update')) return { checkStore: async () => ({ kind: 'unknown' }), openStore() {} };
    if (to === path.join(root, 'src/push')) {
      return { getOpenChat: () => null, jumpInChat() {}, protectChat() {}, isProtectedChat: () => false,
               registerForPush: async () => null };
    }
  }
  return beneath.call(this, request, parent, main);
};

R.words.real();
const overlay = require(path.join(root, 'src/components/overlay.tsx'));
const RootLayout = require('../app/_layout.tsx').default;

const checks = [];
const check = (name, ok, got) => checks.push([ok ? name : `${name} — ${JSON.stringify(got)}`, !!ok]);
const flush = () => act(async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0)); });

let app;
/** Each window layer in the order it is drawn, by the words on it. */
const layers = () => app.root.findAll((n) => n.type?.displayName === 'FullWindowOverlay')
  .map((n) => JSON.stringify(n.findAll((x) => typeof x.props.children === 'string').map((x) => x.props.children)));

async function main() {
  R.store.reset();
  R.store.set({ ready: true, locked: false, init: async () => {}, unlock: async () => false, lock() {},
    setPushToken() {}, foreground() {}, conn: 'idle', hostInfo: null, host: null, hosts: [] });
  await act(async () => { app = TR.create(h(RootLayout)); });
  await flush();

  // Something open, then the app locks: a menu out, and a dialog up.
  await act(async () => {
    overlay.openMenu({ anchor: { x: 0, y: 0, width: 10, height: 10 }, items: [{ label: 'Rename chat', onPress() {} }] });
  });
  const menuUp = layers().some((l) => l.includes('Rename chat'));
  R.store.set({ locked: true });
  await act(async () => { app.update(h(RootLayout)); });
  await flush();
  await act(async () => { overlay.alert('Delete chat?', 'This cannot be undone.'); });
  await flush();
  const locked = layers();
  check('the lock is drawn on the window layer, the last one, and nothing else is drawn there while it is up',
    menuUp && locked.length === 1 && locked[0].includes('Locked') && locked[0].includes('Unlock'), { menuUp, locked });

  R.store.set({ locked: false });
  await act(async () => { app.update(h(RootLayout)); });
  await flush();
  const open = layers();
  check('…the menu that was out is put away, and the dialog comes back once the app is unlocked',
    open.length === 1 && open[0].includes('Delete chat?') && !open.some((l) => l.includes('Rename chat') || l.includes('Locked')), { open });
  await act(async () => app.unmount());
}

main().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) { console.log(`${ok ? '  ok  ' : '  FAIL'}  ${name}`); if (!ok) failed++; }
  console.log(failed ? `${failed} of ${checks.length} failed` : `all ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
}).catch((e) => { console.error(e); process.exit(1); });
