/** Settings persistence and screen lifetimes, with in-memory storage and dummy RPCs only. */
const assert = require('node:assert/strict');
const Module = require('node:module');
const path = require('node:path');
const { R } = require('./render-chat.cjs');
const disk = new Map(), sent = [], alerts = [];
require('expo-secure-store').setItemAsync = async (key, value) => disk.set(key, value);
delete require.cache[require.resolve('../src/store.ts')];
const Store = require('../src/store.ts');
const { useStore: store } = Store;
const { client } = require('../src/ws.ts');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const Focus = React.createContext(true);
const router = require('expo-router');
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request === 'expo-router') return { ...router, useFocusEffect: (callback) => {
    const focused = React.useContext(Focus);
    React.useEffect(() => focused ? callback() : undefined, [focused, callback]);
  } };
  if (request.startsWith('.') && parent && path.resolve(path.dirname(parent.filename), request) === path.resolve(__dirname, '../src/store')) return Store;
  return beneath.call(this, request, parent, main);
};
const overlay = require('../src/components/overlay');
let prompt;
overlay.alert = (...args) => alerts.push(args);
overlay.prompt = (options) => { prompt = options; };
overlay.afterOverlays = (run) => run();
let menu;
overlay.openMenu = (options) => { menu = options; };
overlay.measure = async () => null;
client.call = async (type, data) => {
  assert.equal(type, 'chat.update', 'no other RPC is allowed');
  sent.push(data);
  return { ...store.getState().chats[data.chat_id], ...data };
};
const ModelSheet = require('../app/model-sheet.tsx').default;
const Accounts = require('../app/accounts.tsx').default;
const Pool = require('../app/pool.tsx').default;
const Settings = require('../app/settings.tsx').default;
const AccountLogin = require('../app/account-login.tsx').default;
const LoginWeb = require('../app/login-web.tsx').default;
const { ComputerSettings } = require('../src/components/computer-settings.tsx');
const { freshAccount, freshChat } = require('../src/fresh-chat.ts');
const { withDefault } = require('../src/compose.ts');
const { ListRow, Segments } = require('../src/components/divan');
const initial = store.getState();
const catalog = Object.fromEntries(['claude', 'codex'].map((provider) => [provider, {
  models: [{ id: `${provider}-one`, label: `${provider} one` }, { id: `${provider}-two`, label: `${provider} two` }],
  efforts: ['low', 'high'], perm_modes: ['safe', 'bypass'],
}]));
const accounts = ['claude', 'codex'].flatMap((provider) => [
  { id: `default-${provider}`, provider, is_default: true, logged_in: true, label: 'Computer' },
  { id: `${provider}-second`, provider, is_default: false, logged_in: true, label: 'Second' },
]);
const defaults = { provider: 'claude', model: 'claude-one', effort: 'high', perm_mode: 'safe', lastAgent: null,
  byProvider: { codex: { model: 'codex-one', effort: 'high', perm_mode: 'safe', account_id: 'codex-second' } } };
let root, commits = 0;
const noop = async () => {};
function reset() {
  R.params.reset();
  store.setState({ ...initial, catalog, accounts, defaults, activeHostId: 'fixture', defaultsByHost: {},
    ready: true, conn: 'online', loadAccounts: noop, loadTools: noop, loadPool: noop,
    cancelLogin: noop, startLogin: noop, host: null, hostInfo: null });
  R.store.set(store.getState());
}
const element = (Component, focused = true) => h(Focus.Provider, { value: focused },
  h(React.Profiler, { id: 'screen', onRender: () => commits++ }, h(Component)));
const mount = async (Component) => act(async () => { root = TR.create(element(Component)); });
const unmount = async () => { await act(async () => root.unmount()); root = null; };
const patch = async (value) => act(async () => store.setState(value));
const select = async (value, key) => act(async () => {
  const segments = root.root.findAllByType(Segments).find((n) => n.props.segments.some((s) => s.key === key));
  assert(segments, `choice ${key} is visible`);
  await segments.props.onChange(value);
});
async function main() {
  reset();
  // The account picker writes its choice before the model sheet edits anything.
  await store.getState().setDefaults(withDefault(store.getState().defaults, 'claude', { account_id: 'claude-second' }));
  R.params.set({ defaults: '1' });
  await mount(ModelSheet);
  const row = (title) => act(async () => root.root.findAllByType(ListRow).find((n) => n.props.title === title).props.onPress());
  // The sheet's rows open a menu of their choices; its segments save at once.
  const pick = async (title, label) => { await row(title); await act(async () => menu.items.find((i) => i.label === label).onPress()); };
  await pick('Model', 'claude two');
  await select('low', 'low');
  await select('bypass', 'bypass');
  // Another tool and back keeps what each tool was given.
  await select('codex', 'codex');
  await select('claude', 'claude');
  await unmount();
  const saved = JSON.parse(disk.get('rac.defaults')).fixture;
  assert.equal(saved.byProvider.claude.account_id, 'claude-second');
  assert.equal(saved.byProvider.codex.account_id, 'codex-second');
  assert.equal(saved.byProvider.claude.model, 'claude-two');
  assert.equal(saved.byProvider.claude.effort, 'low');
  assert.equal(saved.byProvider.claude.perm_mode, 'bypass');
  const next = freshChat({ defaults: saved, catalog, cwd: '/dummy', account: freshAccount(saved, accounts), agent: null });
  assert.equal(next.account_id, 'claude-second');
  assert.equal(next.model, 'claude-two');

  // A press followed by an immediate close still updates the open chat.
  reset(); R.params.set({ id: 'chat' });
  await patch({ chats: { chat: { id: 'chat', provider: 'claude', model: 'claude-one', effort: 'high', perm_mode: 'safe' } } });
  const call = client.call;
  let finishSave;
  client.call = async (type, data) => {
    const result = await call(type, data);
    await new Promise((resolve) => { finishSave = resolve; });
    return result;
  };
  await mount(ModelSheet);
  await select('bypass', 'bypass');
  assert.equal(sent.length, 1, 'save starts at selection, without a debounce');
  await unmount();
  await act(async () => finishSave());
  assert.equal(store.getState().chats.chat.perm_mode, 'bypass');
  client.call = async () => { throw Error('Dummy save failure'); };
  const before = store.getState().defaults;
  await mount(ModelSheet);
  await select('safe', 'safe');
  assert.equal(alerts.length, 1, 'failed saves remain visible');
  // The chat did not take it: the sheet shows what the chat is on, and new
  // chats are not opened with it either.
  const perms = root.root.findAllByType(Segments).find((n) => n.props.segments.some((x) => x.key === 'safe'));
  assert.equal(perms.props.value, 'bypass', 'a refused choice is not left selected');
  assert.deepEqual(store.getState().defaults, before, 'a refused choice is not kept for new chats');
  await unmount(); client.call = call;

  // The computer's own sign-in, once chosen, is named by its real id, and its
  // row is the one with the mark.
  await patch({ chats: { chat: { ...store.getState().chats.chat, account_id: 'default-claude' } } });
  await mount(ModelSheet);
  const own = require('../src/i18n.ts').t('useDefaultAccount');
  const marked = root.root.findAllByType(ListRow).filter((n) => n.props.right && [own, 'Second'].includes(n.props.title))
    .map((n) => n.props.title);
  assert.deepEqual(marked, [own], 'the computer\'s own sign-in is marked');
  await unmount();

  // A focus owns one refresh; reconnecting while blurred must not load.
  for (const [Component, fields] of [[Accounts, ['loadAccounts', 'loadTools']], [Pool, ['loadPool']]]) {
    reset(); const calls = Object.fromEntries(fields.map((f) => [f, 0]));
    store.setState({ conn: 'online', ...Object.fromEntries(fields.map((f) => [f, async () => { calls[f]++; }])) });
    await mount(Component);
    assert(fields.every((f) => calls[f] === 1));
    await act(async () => root.update(element(Component, false)));
    await patch({ conn: 'offline' }); await patch({ conn: 'online' });
    assert(fields.every((f) => calls[f] === 1));
    await act(async () => root.update(element(Component, true)));
    assert(fields.every((f) => calls[f] === 2));
    await patch({ conn: 'offline' }); await patch({ conn: 'online' });
    assert(fields.every((f) => calls[f] === 3));
    await unmount();
  }

  // A sign-in kept away by a weekly window says the day it comes back.
  {
    reset();
    const back = new Date(); back.setDate(back.getDate() + 3); back.setHours(14, 0, 0, 0);
    const until = Math.floor(back.getTime() / 1000);
    const blocked = { account_id: 'claude-second', provider: 'claude', label: 'Second', blocked: true, window: 'seven_day',
      until, utilization: 1, on_overage: false, spending: false, step: null, margin: 0, strict: false, unknown: false };
    store.setState({ pool: { enabled: true, threshold: 0.99 }, poolAccounts: [blocked] });
    await mount(Pool);
    const day = back.toLocaleDateString(require('../src/i18n.ts').locale(), { weekday: 'short' });
    const shown = JSON.stringify(root.toJSON());
    assert(shown.includes(`blocked until ${day} 14:00`), 'the row names the weekday, not the clock alone');
    await unmount();
  }

  // The merged account refresh still cleans up abandoned sign-ins, but a
  // response from before Add cannot remove the account just created.
  for (const signedIn of [false, true]) {
    reset(); const removed = []; let finishLoad; let loads = 0;
    store.setState({ conn: 'online', accountsLoaded: true,
      loadAccounts: async () => { if (++loads === 1) await new Promise((resolve) => { finishLoad = resolve; }); },
      createAccount: async () => {
        const account = { id: 'new-account', provider: 'claude', logged_in: false, label: 'New' };
        store.setState({ accounts: [...accounts, account] }); return account;
      },
      deleteAccount: async (id) => removed.push(id),
    });
    await mount(Accounts);
    await act(async () => root.root.findAllByType(ListRow).find((n) => n.props.title === 'Add Claude account').props.onPress());
    await act(async () => prompt.submit('New'));
    await act(async () => finishLoad());
    assert.deepEqual(removed, [], 'an older refresh cannot discard a new sign-in');
    await act(async () => root.update(element(Accounts, false)));
    if (signedIn) await patch({ accounts: store.getState().accounts.map((a) => ({ ...a, logged_in: true })) });
    await act(async () => root.update(element(Accounts, true)));
    assert.equal(loads, 2, 'returning from sign-in uses one shared list refresh');
    assert.deepEqual(removed, signedIn ? [] : ['new-account']);
    await unmount();
  }

  // Unrelated streaming writes do not rerender these screens; relevant state does.
  for (const [Component, relevant] of [
    [Accounts, { accounts: [...accounts] }], [Pool, { poolAccounts: [] }],
    [Settings, { device: { push_approval: false, push_done: true } }],
    [AccountLogin, { loginSubmitting: true }], [LoginWeb, { ready: false }],
    [ComputerSettings, { updateStatus: { state: 'idle' } }],
  ]) {
    reset(); R.params.set({ id: 'claude-second', provider: 'claude' });
    await mount(Component); const before = commits;
    await patch({ live: { other: { text: 'Dummy token' } }, progress: { other: [] }, chats: { other: { id: 'other' } } });
    assert.equal(commits, before, `${Component.name} ignores another chat's stream`);
    await patch(relevant);
    assert(commits > before, `${Component.name} still observes its own fields`);
    await unmount();
  }
  console.log('Mobile settings: account persistence, immediate save/error, focus refresh and six selective subscriptions passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  if (root) await unmount();
  client.__outbox.stop(); client.disconnect(); Module._load = beneath;
});
