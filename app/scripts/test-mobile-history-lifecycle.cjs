/** Reconnect and eviction lifetimes over the real store, with dummy RPC/storage. */
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { history } = require('../src/store-disk.ts');
const { client } = require('../src/ws.ts');
const { MEMORY_CHATS, WINDOW } = require('../src/history.ts');
const transcripts = new Map(), busy = new Map();
const state = () => useStore.getState();
const frame = (event) => client.handle(JSON.stringify({ type: 'event', ...event }));
const event = (id, seq, kind = 'message.assistant', data = { segment: seq, text: `Fixture ${seq}` }) =>
  ({ event: kind, chat_id: id, seq, ts: seq, data });
let holdNext = null;
client.call = async (type, q) => {
  if (type !== 'chat.get') return type === 'chat.list' ? { chats: [], groups: [] } : {};
  const all = transcripts.get(q.chat_id) ?? [], limit = q.limit ?? 500;
  const eligible = all.filter((e) => q.before_seq ? e.seq < q.before_seq : e.seq > (q.since_seq ?? 0));
  const events = q.since_seq ? eligible.slice(0, limit) : eligible.slice(-limit);
  const reply = { chat: { id: q.chat_id }, busy: !!busy.get(q.chat_id), events,
    truncated: !q.since_seq && eligible.length > events.length,
    more: !!q.since_seq && eligible.length > events.length };
  if (holdNext?.id === q.chat_id) {
    const held = holdNext; holdNext = null;
    held.enter(); await held.wait;
  }
  return reply;
};
function delay(id) {
  let release, enter;
  const wait = new Promise((resolve) => { release = resolve; });
  const entered = new Promise((resolve) => { enter = resolve; });
  holdNext = { id, wait, enter };
  return { release, entered };
}
async function openOlder(id) {
  transcripts.set(id, Array.from({ length: 2000 }, (_, i) => event(id, i + 1)));
  await state().openChat(id);
  while (state().events[id].length <= WINDOW) await state().loadEarlier(id);
}
function stream(id) {
  busy.set(id, true);
  frame({ event: 'turn.started', chat_id: id, data: {} });
  frame({ event: 'text.delta', chat_id: id, data: { segment: 2001, text: 'Partial' } });
  frame({ event: 'thinking.delta', chat_id: id, data: { text: 'Thinking' } });
  frame({ event: 'turn.progress', chat_id: id, data: { output_tokens: 4, open_tools: 1 } });
  assert.equal(state().live[id]?.text, 'Partial');
}
function finishOffline(id) {
  client.setStatus('offline');
  transcripts.get(id).push(event(id, 2001), event(id, 2002, 'turn.done', {}));
  busy.set(id, false);
  client.setStatus('online');
}
function settled(id) {
  assert.equal(state().busy[id], false);
  assert.equal(state().live[id], null);
  assert.equal(state().thinking[id], '');
  assert.equal(state().progress[id], null);
}
async function reconnect() {
  const id = 'older-reconnect';
  await openOlder(id); stream(id);
  const top = state().events[id][0].seq;
  finishOffline(id);
  await state().openChat(id);
  settled(id);
  // Far up the chat, a reconnect brings what was missed and lets go of nothing.
  assert.deepEqual(state().events[id].map((e) => e.seq), Array.from({ length: 2003 - top }, (_, i) => top + i));
  assert.equal(state().events[id].at(-1).event, 'turn.done');

  const active = 'older-still-streaming';
  await openOlder(active);
  transcripts.get(active).push(event(active, 2001, 'message.user', { text: 'Next prompt' }));
  stream(active);
  await state().openChat(active);
  assert.equal(state().busy[active], true);
  assert.equal(state().live[active]?.text, 'Partial', 'a current segment is retained');
  transcripts.get(active).push(event(active, 2002, 'message.assistant', { segment: 2001, text: 'Completed segment' }));
  await state().openChat(active);
  assert.equal(state().busy[active], true);
  assert.equal(state().live[active], null, 'a persisted segment is cleared even while the turn continues');
  console.log('History reconnect: older position retained, offline completion reconciled on open, active/persisted segments distinguished');
}
async function evictions() {
  for (const beforeReopen of [true, false]) {
    const id = `evicted-${beforeReopen}`;
    await openOlder(id);
    const old = delay(id), pending = state().loadEarlier(id);
    await old.entered;
    assert(state().earlier[id]);
    for (let i = 0; i < MEMORY_CHATS; i++) await state().openChat(`${id}-other-${i}`);
    assert(!state().loadedChats[id]);
    assert(!state().earlier[id], 'eviction releases the paging flag');
    if (beforeReopen) { old.release(); await pending; }
    await state().openChat(id);
    const reopened = state().events[id];
    const fresh = delay(id), paging = state().loadEarlier(id);
    await fresh.entered;
    if (!beforeReopen) {
      old.release(); await pending;
      assert.equal(state().events[id], reopened, 'an old response cannot replace the reopened window');
      assert(state().earlier[id], 'an old finally cannot unlock a new request');
    }
    fresh.release(); await paging;
    assert(!state().earlier[id]);
    assert(state().events[id][0].seq < reopened[0].seq, 'backward pagination works after reopening');
    assert.equal(state().events[id].at(-1).seq, 2000);
    assert(!state().earlier[id]);
  }
  console.log('History eviction: pending requests released before/after reopen, obsolete responses ignored, new locks protected');
}
async function main() {
  useStore.setState({ activeHostId: 'fixture', host: { id: 'fixture', token: 'dummy' } });
  client.setStatus('online');
  if (process.argv[2] !== 'eviction') await reconnect();
  if (process.argv[2] !== 'reconnect') await evictions();
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  await history.flush(); client.disconnect(); client.__outbox.stop();
});
