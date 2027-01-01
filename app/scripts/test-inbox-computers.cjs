/** The inbox is one computer's: another computer's notices are not shown under
 *  it, where the reader got to is kept for any computer id, and a kind the
 *  phone has no word for is named as the queue names it. */
const assert = require('node:assert/strict');
const Module = require('node:module');
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

// The secure store's own rule for a key, which the library checks before it
// stores anything: letters, digits, `.`, `_` and `-`.
const Secure = require('expo-secure-store');
const keys = new Map();
const valid = (k) => typeof k === 'string' && /^[\w.-]+$/.test(k);
Secure.__esModule = true;
Secure.getItemAsync = async (k) => { if (!valid(k)) throw Error('invalid key'); return keys.get(k) ?? null; };
Secure.setItemAsync = async (k, v) => { if (!valid(k)) throw Error('invalid key'); keys.set(k, v); };

const Store = require('../src/store.ts');
RN.AppState.currentState = 'active';
RN.AppState.addEventListener = () => ({ remove() {} });
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request.endsWith('/src/store') || request === './store') return Store;
  return beneath.call(this, request, parent, main);
};
const { useInbox, unread, useShownInbox } = require('../src/inbox.ts');
const InboxScreen = require('../app/inbox.tsx').default;
const { client } = require('../src/ws.ts');

const T0 = 1766500000;
const notice = (id, extra = {}) => ({ id, kind: 'done', headline: `Fixture ${id}`, title: '', body: '', ts: T0 + id, ...extra });
const settle = () => act(async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); });
const text = (node) => JSON.stringify(node.toJSON());
let answer = { available: true, last: 0, items: [] };
const computer = (id, conn = 'online') => ({ ready: true, locked: false, conn, activeHostId: id, host: { id, name: id } });
Store.useStore.setState({ ...computer('desk'), queueNotices: async () => answer });

let shown = null;
function Probe() { shown = useShownInbox(); return null; }
const roots = [];
const mount = async (el) => { let r; await act(async () => { r = TR.create(el); }); roots.push(r); return r; };

async function main() {
  // A computer switched to that has not answered yet: the last one's notices
  // are not drawn under its name.
  answer = { available: true, last: 1, items: [notice(1, { title: 'Desk finished a ticket', ticket: 7, chat: 'desk-chat' })] };
  const screen = await mount(h(InboxScreen));
  await mount(h(Probe));
  await settle();
  assert(text(screen).includes('Desk finished a ticket'), 'the computer in use shows its own notices');
  await act(async () => Store.useStore.setState(computer('mini', 'offline')));
  assert(!text(screen).includes('Desk finished a ticket'), 'an offline computer does not show the previous one\'s notices');
  assert.equal(shown.items.length, 0);
  assert.equal(unread(shown.items, shown.seen), 0, 'nor counts them as new on the dashboard row');
  await act(async () => Store.useStore.setState(computer('desk', 'online')));
  assert.equal(shown.items.length, 1, 'back on that computer they are its own again');
  await act(async () => Store.useStore.setState({ ...computer('desk', 'online'), host: { id: 'desk', name: 'desk', historyDenied: true } }));
  assert.equal(shown.items.length, 0, 'a computer that refused the phone shows nothing of it');

  // A computer paired by address has an id the secure store will not take as
  // part of a key: where the reader got to is kept all the same.
  const manual = '100.64.0.1:8790';
  answer = { available: true, last: 2, items: [notice(1), notice(2)] };
  await act(async () => Store.useStore.setState(computer(manual)));
  await act(async () => useInbox.getState().poll());
  await act(async () => useInbox.getState().markSeen(manual, T0 + 2));
  await settle();
  await act(async () => { useInbox.setState({ host: null, items: [], last: 0, seen: 0 }); });
  await act(async () => useInbox.getState().poll());
  assert.equal(useInbox.getState().seen, T0 + 2, 'the read position of a manually paired computer survives');
  assert.equal(unread(useInbox.getState().items, useInbox.getState().seen), 0);
  // …and one an earlier app kept under a key of its own is still read.
  keys.set('rac.inbox.seen.legacy-desk', String(T0 + 1));
  await act(async () => Store.useStore.setState(computer('legacy-desk')));
  await act(async () => useInbox.getState().poll());
  assert.equal(useInbox.getState().seen, T0 + 1, 'a position kept by an earlier app is read');

  // A kind the phone has no word for is not called done.
  R.words.real();
  answer = { available: true, last: 3, items: [notice(3, { kind: 'auth', ticket: 12, title: 'Sign-in ran out' })] };
  await act(async () => Store.useStore.setState(computer('fresh')));
  await act(async () => useInbox.getState().poll());
  await act(async () => screen.update(h(InboxScreen)));
  const rows = text(screen);
  assert(rows.includes('#12 · auth'), 'an unknown kind is named as the queue names it');
  assert(!rows.includes('#12 · done'), 'and is never drawn as done');
  console.log('Inbox computers: no notices of another computer, read position for any id, unknown kinds named passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  for (const r of roots) await act(async () => r.unmount());
  client.__outbox.stop(); client.disconnect(); Module._load = beneath;
});
