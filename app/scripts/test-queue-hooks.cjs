/** The queue's screens ask again when there may be something new: a board
 *  item whose read failed offline is read when the socket is back, and a
 *  ticket's log that was read to its end is read again once the ticket moves. */
const assert = require('node:assert/strict');
const Module = require('node:module');
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
RN.AppState.addEventListener = () => ({ remove() {} });
// A focused screen: the effect runs when it mounts and whenever its callback changes.
require('expo-router').useFocusEffect = (effect) => React.useEffect(effect, [effect]);
const Store = require('../src/store.ts');
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request.endsWith('/src/store') || request === './store') return Store;
  return beneath.call(this, request, parent, main);
};
const { useBoardItem, useRun } = require('../src/queue.ts');
const { client } = require('../src/ws.ts');
const settle = () => act(async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); });
const roots = [];
const mount = async (el) => { let r; await act(async () => { r = TR.create(el); }); roots.push(r); return r; };

async function main() {
  // A board item opened while the socket was away: its read failed, and the
  // board's number is the same once the socket is back.
  const itemReads = [];
  Store.useStore.setState({ conn: 'offline', boards: { desk: { snap: { rev: 7, items: [] }, error: null } },
    loadBoard: async () => {}, loadBoardItem: async (host, id) => { itemReads.push([host, id]); } });
  function Item() { useBoardItem('desk', 'item-1'); return null; }
  await mount(h(Item));
  assert.equal(itemReads.length, 1);
  await act(async () => Store.useStore.setState({ conn: 'online' }));
  await settle();
  assert.equal(itemReads.length, 2, 'the item is read again when the socket is back');

  // A ticket that never ran: the daemon says so, and the log stops asking.
  let page = { available: true, reason: 'never_run', events: [], cursor: null, live: false, caught_up: true };
  const runReads = [];
  const ticket = (status, stage, round, started) => ({ id: 41, title: 'Fixture', status, stage, round, started_at: started,
                                                      round_started_at: started, notes: [], steps: [] });
  Store.useStore.setState({ ustabasi: { available: true, tickets: [ticket('queued', '', 1, null)], queue: {} },
    readRun: async (id, cursor) => { runReads.push(cursor); return page; } });
  let run = null;
  function Log() { run = useRun(41); return null; }
  await mount(h(Log));
  await settle();
  assert.equal(runReads.length, 1);
  // The queue starts the worker: the ticket moves, and its first page is read.
  page = { available: true, reason: '', run: 'r1-work-100', events: [{ k: 'text', text: 'Reading the code' }],
           cursor: 'r1-work-100:40', reset: true, live: true, caught_up: true };
  await act(async () => Store.useStore.setState({ ustabasi: { available: true, tickets: [ticket('running', 'work', 1, 100)], queue: {} } }));
  await settle();
  assert.equal(runReads.length, 2, 'the log is read again once the ticket has started');
  assert.equal(run.live, true);
  assert.equal(run.jumped, false, 'the first page of a run is not a jump');
  // The worker's run ends and is read to its end; the verifier's run begins.
  page = { available: true, reason: '', run: 'r1-work-100', events: [], cursor: 'r1-work-100:40', live: false, caught_up: true };
  await act(async () => Store.useStore.setState({ ustabasi: { available: true, tickets: [ticket('running', 'verify', 1, 100)], queue: {} } }));
  await settle();
  page = { available: true, reason: '', run: 'r1-verify-200', events: [{ k: 'text', text: 'Checking the criteria' }],
           cursor: 'r1-verify-200:30', reset: true, live: true, caught_up: true };
  await act(async () => Store.useStore.setState({ ustabasi: { available: true, tickets: [ticket('running', 'verify', 1, 200)], queue: {} } }));
  await settle();
  assert.equal(runReads.at(-1), 'r1-work-100:40');
  assert.equal(run.live, true, 'the next run is read');
  assert(run.turns.length > 0);
  assert.equal(run.jumped, false, 'a new run is its start, not a jump ahead');
  console.log('Queue hooks: board item after reconnect, ticket log after the ticket moves passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  for (const r of roots) await act(async () => r.unmount());
  client.__outbox.stop(); client.disconnect(); Module._load = beneath;
});
