/** Focus, visibility and background transitions without navigation or network I/O. */
const assert = require('node:assert/strict');
const Module = require('node:module');
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const Store = require('../src/store.ts');
const RN = require('react-native');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const Focus = React.createContext(false);
const listeners = new Set(), intervals = new Map();
const setEvery = global.setInterval, clearEvery = global.clearInterval;
let timerId = 0;
global.setInterval = (fn) => { const id = ++timerId; intervals.set(id, fn); return id; };
global.clearInterval = (id) => intervals.delete(id);
RN.AppState.currentState = 'active';
RN.AppState.addEventListener = (_, fn) => { listeners.add(fn); return { remove: () => listeners.delete(fn) }; };
RN.FlatList = (props) => h('FixtureList', props);
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request === '@react-navigation/native') return { useIsFocused: () => React.useContext(Focus) };
  if (request.endsWith('/src/store') || request === './store') return Store;
  return beneath.call(this, request, parent, main);
};
const { useInbox, useInboxPolling, unread } = require('../src/inbox.ts');
const InboxScreen = require('../app/inbox.tsx').default;
const { client } = require('../src/ws.ts');
let calls = 0, last = 2, pending = null;
const T0 = 1766500000;
const item = (id, at = id) => ({ id, kind: 'done', headline: `Fixture ${id}`, title: '', body: '', ts: T0 + at });
const seen = () => useInbox.getState().seen - T0;
Store.useStore.setState({ ready: true, locked: false, conn: 'online', activeHostId: 'a',
  queueNotices: async () => { calls++; if (pending) return pending; return { available: true, last, items: Array.from({ length: last }, (_, n) => item(n + 1)) }; } });
function DashboardPoll() { useInboxPolling(); return null; }
function App({ page }) {
  return h(React.Fragment, null,
    h(Focus.Provider, { value: page === 'dashboard' }, h(DashboardPoll)),
    h(Focus.Provider, { value: page === 'inbox' }, h(InboxScreen)));
}
let root;
const show = async (page) => act(async () => root.update(h(App, { page })));
const visible = async (id) => act(async () => root.root.findByType('FixtureList').props.onViewableItemsChanged({ viewableItems: [{ item: item(id) }] }));
const background = async (state) => act(async () => { for (const listener of listeners) listener(state); });
async function main() {
  await act(async () => { root = TR.create(h(App, { page: 'dashboard' })); });
  assert.equal(intervals.size, 1); assert.equal(calls, 1);
  assert.equal(unread(useInbox.getState().items, useInbox.getState().seen), 2);
  await visible(2);
  assert.equal(useInbox.getState().seen, 0);
  last = 3;
  await show('inbox');
  assert.equal(intervals.size, 1);
  assert.equal(seen(), 2);
  assert.equal(unread(useInbox.getState().items, useInbox.getState().seen), 1);
  await visible(3); assert.equal(seen(), 3);

  let release;
  pending = new Promise((done) => { release = done; });
  await act(async () => { for (const poll of intervals.values()) poll(); });
  const before = calls;
  await act(async () => { for (const poll of intervals.values()) poll(); });
  assert.equal(calls, before); // the pending request has one owner
  await show('ticket'); assert.equal(intervals.size, 0);
  await act(async () => release({ available: true, last: 4, items: [item(4)] }));
  pending = null; last = 4;
  assert.equal(seen(), 3);
  await show('inbox'); await visible(4); assert.equal(seen(), 4);
  await background('background'); assert.equal(intervals.size, 0);
  await act(async () => { useInbox.setState({ last: 5, items: [item(5)] }); });
  await visible(5); assert.equal(seen(), 4);
  last = 5;
  await background('active'); assert.equal(intervals.size, 1);
  assert.equal(seen(), 5);
  // A question handed over late has an older id than what was seen: new all the
  // same. A number kept by an earlier app is an id.
  assert.equal(unread([item(5), item(1, 9)], T0 + 5), 1);
  assert.equal(unread([item(5), item(1, 9)], 4), 1);
  await act(async () => Store.useStore.setState({ locked: true }));
  assert.equal(intervals.size, 0);
  await act(async () => { useInbox.setState({ last: 6, items: [item(6)] }); });
  await visible(6); assert.equal(seen(), 5);
  await act(async () => Store.useStore.setState({ activeHostId: 'b' }));
  useInbox.getState().markSeen('a', T0 + 6); assert.equal(seen(), 5);
  await act(async () => root.unmount()); root = null;
  assert.equal(intervals.size, 0); assert.equal(listeners.size, 0);
  console.log('Inbox lifecycle: one focused poller, shared requests, visible IDs only, late response after blur, background/lock and host guards passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  if (root) await act(async () => root.unmount());
  global.setInterval = setEvery; global.clearInterval = clearEvery;
  client.__outbox.stop(); client.disconnect(); Module._load = beneath;
});
