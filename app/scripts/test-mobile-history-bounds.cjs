/** Large normal transcripts with an in-memory RPC/storage fixture. No daemon. */
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const H = require('../src/history.ts');
const { useStore } = require('../src/store.ts');
const { history } = require('../src/store-disk.ts');
const { client } = require('../src/ws.ts');
const counts = new Map(), asked = [];
const event = (id, seq) => ({ event: 'message.assistant', chat_id: id, seq, ts: seq, data: { segment: seq, text: `Fixture message ${seq}` } });
const frame = (e) => client.handle(JSON.stringify({ type: 'event', ...e }));
const range = (a, b) => Array.from({ length: Math.max(0, b - a + 1) }, (_, i) => a + i);
const state = () => useStore.getState();
const tick = () => new Promise((r) => setImmediate(r));
let failPage = 0, gate = null;
client.call = async (type, q) => {
  if (type !== 'chat.get') return type === 'chat.list' ? { chats: [], groups: [] } : {};
  asked.push(q);
  if (gate) await gate;
  if (failPage && --failPage === 0) throw Object.assign(Error('fixture offline'), { code: 'offline' });
  const end = counts.get(q.chat_id) ?? 80, limit = q.limit ?? 500;
  const first = q.before_seq ? Math.max(1, q.before_seq - limit) : q.since_seq ? q.since_seq + 1 : Math.max(1, end - limit + 1);
  const last = q.before_seq ? q.before_seq - 1 : q.since_seq ? Math.min(end, q.since_seq + limit) : end;
  return { chat: { id: q.chat_id }, busy: false, more: !q.before_seq && last < end,
    truncated: !q.since_seq && first > 1, events: range(first, last).map((n) => event(q.chat_id, n)) };
};
async function main() {
  useStore.setState({ activeHostId: 'fixture', host: { id: 'fixture', token: 'dummy' } });
  client.setStatus('online');
  counts.set('long', 80);
  await state().openChat('long');
  client.setStatus('offline'); counts.set('long', 6200); client.setStatus('online');
  frame(event('long', 6200));
  asked.length = 0;
  await state().openChat('long');
  assert(asked.filter((q) => q.since_seq).length > 10);
  assert.deepEqual(state().events.long.map((e) => e.seq), range(5201, 6200));
  assert(state().truncated.long);
  const reached = new Set(state().events.long.map((e) => e.seq));
  while (state().truncated.long) {
    await state().loadEarlier('long');
    assert.equal(state().events.long.at(-1).seq, 6200, 'reading back never lets go of the end');
    for (const e of state().events.long) reached.add(e.seq);
  }
  assert.deepEqual([...reached].sort((a, b) => a - b), range(1, 6200));
  counts.set('long', 6201);
  frame(event('long', 6201));
  await state().openChat('long');
  assert.deepEqual(state().events.long.map((e) => e.seq), range(1, 6201), 'a new message is drawn while far up, and moves nothing at the top');
  // A reconnect with a short gap keeps what the reader has; a longer one than
  // is caught up with leaves no hole behind it (below).
  client.setStatus('offline'); counts.set('long', 6300); client.setStatus('online');
  await state().openChat('long');
  assert.deepEqual(state().events.long.map((e) => e.seq), range(1, 6300));

  client.setStatus('offline'); counts.set('long', 8000); client.setStatus('online');
  failPage = 3;
  frame(event('long', 8000));
  await assert.rejects(state().openChat('long'), /fixture offline/);
  asked.length = 0;
  await state().openChat('long');
  assert.equal(asked[0].since_seq, 6300);
  assert.deepEqual(state().events.long.map((e) => e.seq), range(7001, 8000));

  for (let i = 0; i < H.MEMORY_CHATS + 5; i++) await state().openChat(`recent-${i}`);
  assert(Object.keys(state().loadedChats).length <= H.MEMORY_CHATS);
  assert(!state().events.long);
  frame(event('long', 8001));
  assert(!state().events.long);
  const latest = `recent-${H.MEMORY_CHATS + 4}`, inactive = `recent-${H.MEMORY_CHATS + 3}`;
  for (let n = 81; n <= 2000; n++) { frame(event(latest, n)); frame(event(inactive, n)); }
  assert.equal(state().events[latest].length, H.WINDOW);
  assert.equal(state().events[inactive].length, H.KEEP);
  await state().openChat('long');
  assert.equal(state().events.long.at(-1).seq, 8000);

  // A page asked for while a turn streams into a full window still lands.
  counts.set('streaming', 3000);
  await state().openChat('streaming');
  for (let n = 3001; n <= 4000; n++) frame(event('streaming', n));
  assert.deepEqual(state().events.streaming.map((e) => e.seq), range(3001, 4000));
  let land;
  gate = new Promise((r) => { land = r; });
  const page = state().loadEarlier('streaming');
  for (let n = 4001; n <= 4005; n++) frame(event('streaming', n));
  land(); gate = null; await page;
  assert.deepEqual(state().events.streaming.map((e) => e.seq), range(2801, 4005));
  // And one who has read back only a little keeps their place too.
  counts.set('little', 3000);
  await state().openChat('little');
  await state().loadEarlier('little');
  for (let n = 3001; n <= 4000; n++) frame(event('little', n));
  assert.equal(state().events.little[0].seq, 2721);
  // Another chat opened cuts it again, and from there it is bounded as before.
  await state().openChat('streaming');
  assert.equal(state().events.little.length, H.KEEP);
  await state().openChat('little');
  for (let n = 4001; n <= 5200; n++) frame(event('little', n));
  assert.equal(state().events.little.length, H.WINDOW);
  // Back on a screen that was under another: nothing is opened again, and it
  // is still the one kept whole.
  const close = {};
  for (const id of ['under', 'over']) { counts.set(id, 3000); close[id] = state().holdChat(id); state().frontChat(id); await state().openChat(id); }
  close.over(); state().frontChat('under');
  for (let i = 0; i < 3; i++) await state().loadEarlier('under');
  frame(event('under', 3001));
  assert.deepEqual(state().events.under.map((e) => e.seq), range(2321, 3001));
  // A chat under it that finishes its own catch-up last does not take its place.
  counts.set('over', 3010); client.setStatus('offline'); client.setStatus('online');
  await state().openChat('over');
  frame(event('under', 3002));
  assert.deepEqual(state().events.under.map((e) => e.seq), range(2321, 3002));
  // The same chat opened a second time on top, and that screen closed.
  while (state().events.under.length <= H.WINDOW) await state().loadEarlier('under');
  const top = state().events.under[0].seq;
  const second = state().holdChat('under'); state().frontChat('under');
  state().frontChat('under'); second();
  frame(event('under', 3003));
  assert.deepEqual(state().events.under.map((e) => e.seq), range(top, 3003));
  // Its screen gone, it is bounded again though no other chat was opened.
  close.under();
  for (let n = 3004; n <= 4500; n++) frame(event('under', n));
  assert.equal(state().events.under.length, H.WINDOW);

  let release;
  gate = new Promise((r) => { release = r; });
  const pending = state().openChat('deleted').catch(() => {});
  await tick();
  frame({ event: 'chat.deleted', data: { id: 'deleted' } });
  release(); gate = null; await pending; await history.flush();
  assert(!state().events.deleted && !state().loadedChats.deleted);

  gate = new Promise((r) => { release = r; });
  const unrelated = state().openChat('survivor');
  await tick(); frame({ event: 'chat.deleted', data: { id: 'other-chat' } });
  release(); gate = null; await unrelated;
  assert(state().loadedChats.survivor);

  const disk = new Map();
  let releaseWrite;
  const blocked = new Promise((r) => { releaseWrite = r; });
  let wait = false;
  const cache = new H.History({ storage: {
    read: async (k) => disk.get(k) ?? null,
    write: async (k, text) => { if (wait) await blocked; disk.set(k, text); },
    remove: async (k) => { disk.delete(k); },
    list: async () => [...disk.keys()].map((key, at) => ({ key, at })),
  } });
  for (let i = 0; i < H.MAX_CHATS + 5; i++) {
    cache.touch('fixture', String(i), () => H.snapshot({ id: String(i) }, [event(String(i), 1)], false, i));
    await cache.flush();
  }
  assert.equal(disk.size, H.MAX_CHATS);
  wait = true;
  cache.touch('fixture', 'pending', () => H.snapshot({}, [event('pending', 1)], false, 1));
  const writing = cache.flush(); await tick();
  const removing = cache.forgetHost('fixture');
  releaseWrite(); await writing; await removing;
  assert.equal(disk.size, 0);
  // Drawing a long history costs in step with its length, not its square: ten
  // times the events is about ten times the work, and was a hundred.
  const { buildTimeline } = require('../src/timeline.ts');
  const cost = (n) => {
    const list = range(1, n).map((seq) => ({ seq, ts: seq, event: 'message.assistant', data: { segment: seq, text: 'x' } }));
    return Math.min(...range(1, 7).map(() => { const t = performance.now(); buildTimeline(list); return performance.now() - t; }));
  };
  cost(4000);
  const small = cost(4000), large = cost(40000);
  assert(large < small * 40, `40000 events took ${large.toFixed(1)} ms, 4000 took ${small.toFixed(1)} ms`);

  console.log('History bounds: long reconnect, interrupted replay, pages above kept beside live events, live/inactive limits, LRU reopen, deletion race and disk pruning passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  await history.flush(); client.disconnect(); client.__outbox.stop();
});
