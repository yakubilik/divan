/** Queue badges follow the delivery's seq, never an earlier answer. */
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { buildTimeline } = require('../src/timeline.ts');
const { UserBubble } = require('../src/components/chat.tsx');
const h = R.React.createElement;
R.words.real();
const notice = '🔔 ustabasi #157 is done: Dummy task\n\nDummy result.\n\nYou filed this ticket from this chat and `ustabasi show 157` has the details.';
const event = (seq, event, data) => ({ seq, chat_id: 'dummy', event, data, ts: 1 });
const user = (seq, text, state) => event(seq, 'message.user', { text, queued: true, ...(state ? { delivery_state: state } : {}) });
const change = (seq, target, state) => event(seq, 'message.delivery', { deliveries: [{ seq: target, state }] });
{
  const audio = { kind: 'audio', path: '/dummy/note.m4a', name: 'note.m4a', duration: 7 };
  const receipt = event(11, 'message.user', { delivery_state: 'pending', queued: true,
    text: 'Voice message', attachments: [{ ...audio, transcribing: true }] });
  const draw = (events, out) => {
    const rows = buildTimeline(events);
    assert.equal(rows.length, 1);
    const data = rows[0].data;
    return R.render('dark', h(UserBubble, { ...data, deliveryState: data.delivery_state, onSendNow() {}, out }));
  };
  const pending = draw([receipt]);
  assert(pending.includes('Sent · Transcribing…'));
  assert(!/No speech detected|Sending…|>queued</.test(pending));
  assert(!draw([receipt], 'sending').includes('Transcribing'));
  assert(!draw([receipt, change(12, 11, 'cancelled')]).includes('Transcribing'));
  const words = 'Spoken once';
  const done = event(12, 'message.transcribed', { seq: 11, text: words,
    attachments: [{ ...audio, transcript: words, peaks: [1, 50] }] });
  assert(!/Send now|>queued</.test(draw([receipt, done])));
  assert(draw([receipt, done, change(13, 11, 'pending')]).includes('Send now'));
  const rendered = draw([receipt, done, change(13, 11, 'running')]);
  assert.equal(rendered.split(words).length, 2);
  assert(!rendered.includes('Transcribing'));
}
const history = [user(1, 'First dummy', 'running'), user(2, 'Second dummy', 'pending'), user(3, notice, 'held')];
function badges(events, expected) {
  const rows = buildTimeline(events).filter((row) => row.kind === 'user');
  assert.deepEqual(rows.map((row) => row.data.queued), expected);
  for (const [i, row] of rows.entries()) {
    const html = R.render('dark', h(UserBubble, row.data));
    const isNotice = typeof row.data.text === 'string' && row.data.text.startsWith('🔔');
    if (expected[i] && row.data.held && !isNotice) {
      assert(html.includes('on hold during brief maintenance'), `held row ${row.key} renders maintenance notice`);
      assert(!/>queued</.test(html), `held row ${row.key} does not render queued`);
    } else {
      assert.equal(/>queued</.test(html), expected[i], `rendered row ${row.key}`);
    }
  }
}
badges([event(9, 'message.user', { text: 'Idle dummy', delivery_state: 'pending', queued: false })], [false]);
badges([...history, event(9, 'message.assistant', { text: 'Dummy', deliveries: [{ seq: 2, state: 'done' }] })], [false, true, true]);
badges(history, [false, true, true]);
history.push(event(4, 'message.assistant', { text: 'First answer' }));
history.push(event(5, 'turn.done', { deliveries: [{ seq: 1, state: 'done' }] }));
badges(history, [false, true, true]);
history.push(change(6, 2, 'running'));
badges(history, [false, false, true]);
history.push(event(7, 'turn.error', { message: 'Dummy failure', deliveries: [{ seq: 2, state: 'done' }] }));
badges(history, [false, false, true]);
history.push(change(8, 3, 'running'));
badges(history, [false, false, false]);
for (const state of ['cancelled', 'failed', 'done', 'unknown']) badges([user(1, notice, 'held'), change(2, 1, state)], [false]);
// Legacy arrivals stay queued through the previous answer. Turn boundaries
// consume one queued message at a time; cold history has no turn.started.
const legacy = [event(1, 'message.user', { text: 'First legacy' }), user(2, 'Legacy dummy'), user(3, notice)];
badges(legacy, [false, true, true]);
legacy.push(event(4, 'message.assistant', { text: 'First answer' }));
badges(legacy, [false, true, true]);
legacy.push(event(5, 'turn.done', {}));
badges(legacy, [false, true, true]);
badges([...legacy, event(null, 'turn.started', {})], [false, false, true]);
legacy.push(event(6, 'message.assistant', { text: 'Second answer' }));
badges(legacy, [false, false, true]);
legacy.push(event(7, 'turn.done', {}));
badges(legacy, [false, false, true]);
legacy.push(event(8, 'turn.done', {}));
badges(legacy, [false, false, false]);
badges([event(1, 'message.user', { text: 'Held dummy', queued: true, held: true }), event(null, 'turn.started', {})], [false]);
badges([user(1, 'Cancelled dummy'), event(2, 'turn.done', { stop_reason: 'interrupted' })], [false]);
badges([user(1, 'Completed dummy', 'done'), user(2, notice, 'done')], [false, false]);
const cutoff = [user(20, 'First waiter'), user(21, 'Second waiter')];
badges([...cutoff, event(22, 'turn.done', {})], [true, true]);
badges([...cutoff, event(22, 'turn.done', {}), event(null, 'turn.started', {})], [false, true]);
badges([...cutoff, event(22, 'pool.exhausted', {})], [false, false]);
// A fresh unqueued send proves that an old Stop or failed resume dropped the
// remaining queue, even when that daemon omitted the corresponding end event.
for (const prior of [[], [event(22, 'turn.error', { message: 'Resume failed' })]]) {
  badges([...cutoff, ...prior, event(23, 'message.user', { text: 'Fresh turn' }), user(24, 'New waiter'),
    event(25, 'message.assistant', { text: 'Fresh answer' })], [false, false, false, true]);
}

// Both reducers consume the same real Session.send/_run events. Only the
// provider and ancillary recap/review work are replaced in the Python fixture.
const path = require('node:path');
const Module = require('node:module');
const { spawnSync } = require('node:child_process');
const web = path.resolve(__dirname, '../../web/src');
const previous = Module._load;
Module._load = function (request, parent, main) {
  if (parent?.filename?.startsWith(web)) {
    if (request === './fleet') return { onAnyEvent() {}, onAnyStatus() {}, useFleet: { subscribe() {} } };
    if (request === './i18n') return { t: key => key };
    if (request === 'zustand') return require('zustand');
  }
  return previous.call(this, request, parent, main);
};
const { apply } = require(path.join(web, 'lib/timeline.ts'));
const kit = require('./ws-live-kit.cjs');
const py = kit.python();
assert(py, 'Set PY to the daemon Python for the real queue fixture');
const wire = spawnSync(py, [path.join(__dirname, 'queue-wire.py')], {
  // Importing the daemon takes up to a minute of wall time on a busy Mac (check.sh
  // runs its parts side by side); 20 s timed out there with nothing wrong.
  encoding: 'utf8', timeout: kit.DAEMON_START_MS,
  env: { ...process.env, PYTHONPATH: process.env.QUEUE_DAEMON || path.resolve(__dirname, '../../daemon') },
});
assert.equal(wire.status, 0, wire.stderr || String(wire.error));
const { client } = require('../src/ws.ts');
for (const snapshot of JSON.parse(wire.stdout)) {
  badges(snapshot.events, snapshot.expected);
  assert.deepEqual(snapshot.events.reduce(apply, []).filter(row => row.kind === 'user').map(row => row.queued),
    snapshot.expected, snapshot.name);
  const cid = snapshot.events.find(e => e.event === 'message.user').chat_id;
  useStore.setState({ events: {}, loadedChats: { [cid]: true }, activeHostId: null });
  for (const event of snapshot.events) client.handle(JSON.stringify({ type: 'event', ...event }));
  badges(useStore.getState().events[cid], snapshot.expected);
  assert(useStore.getState().events[cid].every(e => e.seq != null), 'Live starts must not corrupt durable cursors');
}
console.log('Queue lifecycle: native timeline and ordinary/notice bubbles passed');
