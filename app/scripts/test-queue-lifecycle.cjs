/** Queue badges follow the delivery's seq, never an earlier answer. */
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const { buildTimeline } = require('../src/store.ts');
const { UserBubble } = require('../src/components/chat.tsx');
const h = R.React.createElement;
R.words.real();
const notice = '🔔 ustabasi #157 is done: Dummy task\n\nDummy result.\n\nYou filed this ticket from this chat and `ustabasi show 157` has the details.';
const event = (seq, event, data) => ({ seq, chat_id: 'dummy', event, data, ts: 1 });
const user = (seq, text, state) => event(seq, 'message.user', { text, queued: true, ...(state ? { delivery_state: state } : {}) });
const change = (seq, target, state) => event(seq, 'message.delivery', { deliveries: [{ seq: target, state }] });
const history = [user(1, 'First dummy', 'running'), user(2, 'Second dummy', 'pending'), user(3, notice, 'held')];
function badges(events, expected) {
  const rows = buildTimeline(events).filter((row) => row.kind === 'user');
  assert.deepEqual(rows.map((row) => row.data.queued), expected);
  for (const [i, row] of rows.entries()) {
    const html = R.render('dark', h(UserBubble, row.data));
    assert.equal(/>queued</.test(html), expected[i], `rendered row ${row.key}`);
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
// Older daemons only know an arrival flag; it is not current queue evidence.
badges([user(1, 'Legacy dummy'), user(2, notice)], [false, false]);
badges([user(1, 'Completed dummy', 'done'), user(2, notice, 'done')], [false, false]);
console.log('Queue lifecycle: native timeline and ordinary/notice bubbles passed');
