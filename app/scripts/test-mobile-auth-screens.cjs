/** Safe screen lifecycle checks. All URLs, pairings, browser views and native calls are fixtures. */
const assert = require('node:assert/strict');
const Module = require('node:module');
const path = require('node:path');
const { R } = require('./render-chat.cjs');
const Store = require('../src/store.ts');
const { useStore: store } = Store;
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const dialogs = [], added = [], submitted = [], nativeStarts = [], stopped = [], gate = [];
let focused = true;
const listeners = new Set();
RN.AppState.currentState = 'active';
RN.AppState.addEventListener = (_, fn) => { listeners.add(fn); return { remove: () => listeners.delete(fn) }; };
const parentLoad = Module._load;
function Browser() { return null; }
Module._load = function (request, parent, main) {
  if (request === '@react-navigation/native') return { useIsFocused: () => focused };
  if (request === 'react-native-webview') return { WebView: Browser };
  if (request.endsWith('/src/store') || request === '../store') return Store;
  return parentLoad.call(this, request, parent, main);
};
const overlay = require('../src/components/overlay');
overlay.alert = (title, body, buttons = []) => dialogs.push({ title, body, buttons });
const TalkNative = require('../modules/talk');
TalkNative.talkAvailable = true;
TalkNative.onTalk = () => ({ remove() {} });
TalkNative.setTalkStartAllowed = (on) => gate.push(on);
TalkNative.startTalk = async (options) => { nativeStarts.push(options); return nativeStarts.length; };
TalkNative.stopTalk = async (line) => { stopped.push(line); };
const Reach = require('../src/reach');
let waitingAddress = null;
Reach.reach = async () => waitingAddress ? await waitingAddress : { host: '127.0.0.1', port: 48765 };
const Pair = require('../app/pair.tsx').default;
const Talk = require('../app/talk.tsx').default;
const Login = require('../app/login-web.tsx');
const Settings = require('../app/settings.tsx').default;
const { ComputerSettings } = require('../src/components/computer-settings.tsx');
const { LanConsent } = require('../src/components/lan-consent');
const host = { id: 'desk', host: 'dummy.invalid', port: 8790, token: 'dummy', name: 'Desk' };
const initial = store.getState();
const update = async (patch) => act(async () => { store.setState(patch); });
const mount = async (Component) => { let r; await act(async () => { r = TR.create(h(Component)); }); return r; };
const unmount = async (r) => act(async () => r.unmount());
const setApp = async (s) => act(async () => { RN.AppState.currentState = s; for (const fn of listeners) fn(s); });
async function main() {
  // M02: external legacy links wait through initialization and lock; then show the destination.
  R.params.set({ host: host.host, token: host.token, name: host.name });
  store.setState({ ...initial, addHost: async (cfg) => { added.push(cfg); }, ready: false, locked: false });
  let r = await mount(Pair);
  assert.equal(dialogs.length, 0); assert.equal(added.length, 0);
  await update({ ready: true, locked: true, hosts: [host] });
  assert.equal(dialogs.length, 0);
  await update({ locked: false });
  assert.equal(dialogs.length, 1); assert(dialogs[0].body.includes('dummy.invalid:8790'));
  const confirm = dialogs[0].buttons.at(-1).onPress;
  await update({ locked: true }); await act(async () => confirm());
  assert.equal(added.length, 0);
  await update({ locked: false });
  await act(async () => dialogs.at(-1).buttons.at(-1).onPress());
  assert.equal(added.length, 1); assert.equal(added[0].host, host.host);
  await unmount(r);
  dialogs.length = 0;
  store.setState({ ready: true, hosts: [], locked: false });
  r = await mount(Pair);
  assert.equal(dialogs.length, 1); // First pairing also gets an explicit confirmation.
  await act(async () => dialogs[0].buttons[0].onPress()); assert.equal(added.length, 1);
  await unmount(r);

  const PairCode = require('../src/pair');
  const Link = require('../modules/link');
  const linked = [];
  Link.pairLink = async (...args) => { linked.push(args); return { device_id: 'link-fixture', token: 'dummy-link', port: 8790 }; };
  R.params.set({ link: PairCode.packLink('divan://link?v=2&fp=' + 'a'.repeat(64) + '&code=' + 'd'.repeat(32) + '&a=dummy.invalid%3A8792') });
  dialogs.length = 0;
  r = await mount(Pair); assert.equal(linked.length, 0);
  await act(async () => dialogs.at(-1).buttons.at(-1).onPress());
  assert.equal(linked.length, 1); assert.equal(added.at(-1).link.fp, 'a'.repeat(64));
  await unmount(r);
  assert(PairCode.legacyPair({ host: '[::1]', port: '8790', token: 'dummy' }));
  assert.equal(PairCode.legacyPair({ host: 'dummy.invalid', port: 'not-a-port', token: 'dummy' }), null);

  // M05: the failed revocation dialog actually retries or explicitly forgets locally.
  const { removeWithFeedback } = require('../src/remove-host');
  const removals = []; let fail = true, done = 0;
  const remove = async (id, local) => { removals.push([id, local]); if (fail && !local) throw Error('dummy offline'); };
  const words = (key) => key;
  await removeWithFeedback('desk', 'Desk', remove, () => done++, words);
  assert.equal(done, 0);
  fail = false; dialogs.at(-1).buttons[1].onPress(); await act(async () => {});
  assert.equal(done, 1); assert.deepEqual(removals, [['desk', false], ['desk', false]]);
  fail = true;
  await removeWithFeedback('desk', 'Desk', remove, () => done++, words);
  dialogs.at(-1).buttons[2].onPress(); await act(async () => {});
  assert.equal(done, 2); assert.deepEqual(removals.at(-1), ['desk', true]);

  // M04: mounted under the lock, not focused or backgrounded does not start audio.
  R.params.set({});
  store.setState({ ...initial, ready: false, host, hosts: [host], activeHostId: host.id });
  r = await mount(Talk);
  await update({ ready: true, locked: true }); assert.equal(nativeStarts.length, 0);
  focused = false; await act(async () => r.update(h(Talk)));
  await update({ locked: false }); assert.equal(nativeStarts.length, 0);
  await setApp('background'); focused = true; await act(async () => r.update(h(Talk)));
  assert.equal(nativeStarts.length, 0);
  await setApp('active'); assert.equal(nativeStarts.length, 1);
  await setApp('background'); await update({ locked: true });
  assert.equal(stopped.length, 0); assert.equal(gate.at(-1), false); // Established audio survives.
  await setApp('active'); await update({ locked: false }); assert.equal(nativeStarts.length, 1);
  await unmount(r); assert.deepEqual(stopped, [1]);

  // A delayed route resolution is discarded after the lock closes or the screen leaves.
  let release;
  waitingAddress = new Promise((resolve) => { release = resolve; });
  r = await mount(Talk); await update({ locked: true });
  await act(async () => release({ host: '127.0.0.1', port: 48765 }));
  assert.equal(nativeStarts.length, 1);
  waitingAddress = null; await unmount(r);

  // M15: a route cannot supply a browser destination or code; the pending provider session does.
  const prompt = { account_id: 'dummy-account', provider: 'claude', expires_at: Date.now() / 1000 + 300,
    url: 'https://claude.com/oauth/authorize?state=dummy-state&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback',
    needs_code: true, url_host: 'claude.com', code: null };
  R.params.set({ id: prompt.account_id, url: 'https://example.invalid/login', code: 'route-only' });
  store.setState({ ...initial, ready: true, locked: false, loginPrompt: null, submitLoginCode: async (...args) => submitted.push(args) });
  r = await mount(Login.default); assert.equal(r.root.findAllByType(Browser).length, 0);
  await update({ loginPrompt: prompt });
  const web = r.root.findByType(Browser);
  assert.equal(web.props.source.uri, prompt.url);
  await update({ locked: true });
  assert.equal(r.root.findByType(Browser).props.source.uri, prompt.url);
  await update({ locked: false });
  assert.equal(Login.pendingLogin({ ...prompt, expires_at: 1 }, prompt.account_id), null);
  assert.equal(Login.pendingLogin({ ...prompt, provider: 'codex' }, prompt.account_id), null);
  assert.equal(Login.pendingLogin(prompt, 'another-account'), null);
  assert.equal(Login.pendingLogin({ ...prompt, url: 'http://claude.com/oauth/authorize' }, prompt.account_id), null);
  const callback = 'https://platform.claude.com/oauth/code/callback?code=dummy-authorization&state=dummy-state';
  assert.equal(Login.codeFromCallback(callback, prompt.url), 'dummy-authorization#dummy-state');
  assert.equal(Login.codeFromCallback(callback.replace('dummy-state', 'previous-state'), prompt.url), null);
  assert.equal(Login.codeFromCallback(callback.replace('/callback?', '/callback/next?'), prompt.url), null);
  const onNav = web.props.onNavigationStateChange;
  await update({ loginPrompt: null });
  await act(async () => onNav({ url: callback, loading: false }));
  assert.equal(submitted.length, 0);
  await unmount(r);
  await update({ loginPrompt: prompt }); r = await mount(Login.default);
  const nav = r.root.findByType(Browser).props.onNavigationStateChange;
  await act(async () => { nav({ url: callback, loading: false }); nav({ url: callback, loading: false }); });
  assert.deepEqual(submitted, [[prompt.account_id, 'dummy-authorization#dummy-state']]);
  await unmount(r);
  assert(Login.pendingLogin({ ...prompt, provider: 'codex', url: 'https://auth.openai.com/device', code: 'DUMMY-CODE' }, prompt.account_id));

  // A device sign-in typed into the page ends only by the computer's word: the
  // page goes at once, and once, rather than saying the sign-in is not pending.
  const device = { ...prompt, provider: 'codex', url: 'https://auth.openai.com/device', code: 'DUMMY-CODE', needs_code: false };
  const Router = require('expo-router');
  const realRouter = Router.useRouter;
  let backs = 0;
  Router.useRouter = () => ({ ...realRouter(), back: () => { backs += 1; } });
  store.setState({ ...initial, ready: true, locked: false, loginPrompt: device, loginDone: null });
  r = await mount(Login.default);
  assert.equal(r.root.findAllByType(Browser).length, 1);
  await update({ loginPrompt: null, loginDone: { account_id: device.account_id, ok: true, detail: 'x', error: null, retryable: false } });
  await update({ loginDone: { account_id: device.account_id, ok: true, detail: 'x', error: null, retryable: false } });
  assert.equal(backs, 1, 'the sign-in page closes once when the sign-in is done');
  assert(!JSON.stringify(r.toJSON()).includes('no longer pending'), 'and never says the sign-in is not pending');
  await unmount(r);
  Router.useRouter = realRouter;

  // M14/M16: unavailable protection is visibly off; LAN opt-in has an explicit confirmation.
  const lan = [];
  dialogs.length = 0;
  store.setState({ ...initial, hosts: [host], authAvailable: false, setLanTrusted: async (...args) => lan.push(args) });
  r = await mount(Settings);
  const switches = r.root.findAll((n) => n.props.accessibilityRole === 'switch');
  const launch = switches.find((n) => n.props.accessibilityLabel === 'Face ID on launch');
  assert(launch.props.disabled); assert.equal(launch.props.accessibilityState.checked, false);
  await unmount(r);
  // The shortcut is the held computer's, on its card on Computers.
  store.setState({ host, conn: 'offline', updateStatus: null, hostInfo: { name: 'Desk', os: 'Darwin', os_version: '25',
    daemon_version: '1', roots: ['/r'], uptime_s: 60, active_sessions: 0 } });
  r = await mount(ComputerSettings);
  const shortcut = r.root.findAll((n) => n.props.accessibilityRole === 'switch')
    .find((n) => n.props.accessibilityLabel === 'Faster at home');
  await act(async () => shortcut.props.onPress()); assert.equal(lan.length, 0);
  await act(async () => dialogs.at(-1).buttons.at(-1).onPress());
  assert.deepEqual(lan, [[host.id, true]]);
  await unmount(r);
  dialogs.length = 0;
  const legacy = { ...host, lan: '192.168.1.8' };
  store.setState({ ready: true, locked: true, host: legacy, hosts: [legacy] });
  r = await mount(LanConsent); assert.equal(dialogs.length, 0);
  await update({ locked: false }); assert.equal(dialogs.length, 1);
  assert(dialogs[0].body.includes('192.168.1.8'));
  await act(async () => dialogs[0].buttons[0].onPress());
  // The answer is about the address the question named.
  assert.deepEqual(lan.at(-1), [host.id, false, '192.168.1.8']);
  await unmount(r);
  dialogs.length = 0;
  await update({ host: { ...legacy, link: { fp: 'a'.repeat(64), addrs: [] } } });
  r = await mount(LanConsent); assert.equal(dialogs.length, 0); await unmount(r);
  console.log('mobile auth screens: pairing, Talk lifecycle, pending login and explicit settings passed');
}
main().then(() => process.exit(0), (e) => { console.error(e); process.exit(1); });
