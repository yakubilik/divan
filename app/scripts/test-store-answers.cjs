/** Answers that arrive in an order of their own: a board read that went out
 *  before a write, an installation that outlasts the usual request, and a new
 *  group that the computer announces before it answers. */
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { INSTALL_WAIT_MS } = require('../src/store-accounts.ts');
const { client } = require('../src/ws.ts');

const answers = {};
const asked = [];
client.connect = () => {};
client.poke = () => {};
client.call = async (type, data, timeoutMs) => { asked.push({ type, data, timeoutMs }); return answers[type] ? answers[type](data) : {}; };
const frame = (e) => client.handle(JSON.stringify({ type: 'event', seq: null, chat_id: null, ts: 1, ...e }));
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const state = () => useStore.getState();
const desk = { id: 'desk', device_id: 'desk', host: '100.64.0.1', port: 8790, token: 'dummy', name: 'Desk' };
const card = (column) => ({ id: 'card-1', project_id: 'p', title: 'Fixture card', column, position: 0, executor: 'coding_agent' });
const count = (type) => asked.filter((a) => a.type === type).length;

async function main() {
  useStore.setState({ ready: true, locked: false, hosts: [desk], activeHostId: desk.id, host: desk, conn: 'online' });

  // A board read is out on a slow link when the person moves a card.
  let answerOld;
  answers['divan.snapshot'] = () => new Promise((r) => { answerOld = () => r({ machine: 'Desk', cards: [card('queued')] }); });
  const before = state().loadDivan(desk.id);
  await settle();
  answers['divan.card.move'] = async () => ({});
  answers['divan.snapshot'] = async () => ({ machine: 'Desk', cards: [card('in_progress')] });
  await state().moveCard({ host: desk.id, card: 'card-1', column: 'in_progress' });
  assert.equal(count('divan.snapshot'), 2, 'the read after the write goes out beside the one already out');
  answerOld();
  await before;
  assert.equal(state().divan.desk.snapshot.cards[0].column, 'in_progress', 'the read from before the write is not drawn');
  // The same for an answer to a waiting card.
  answers['divan.snapshot'] = () => new Promise((r) => { answerOld = () => r({ machine: 'Desk', cards: [card('queued')] }); });
  const poll = state().loadDivan(desk.id);
  await settle();
  answers['ustabasi.note'] = async () => ({ ok: true });
  answers['divan.snapshot'] = async () => ({ machine: 'Desk', cards: [card('review')] });
  await state().answerCard({ host: desk.id, ticket: 12 }, 'Go ahead');
  answerOld();
  await poll;
  assert.equal(state().divan.desk.snapshot.cards[0].column, 'review', 'an answered card does not go back to waiting');

  // An installation that takes longer than an ordinary request.
  answers['tool.install'] = async () => { throw Object.assign(Error('cut off'), { code: 'offline' }); };
  answers['tool.status'] = async () => ({ tools: [{ provider: 'gemini', path: '/bin/gemini' }], npm: true, brew: true });
  await assert.rejects(state().installTool('gemini'), /cut off/);
  const install = asked.find((a) => a.type === 'tool.install');
  assert(install.timeoutMs > 15 * 60_000, 'the phone waits longer than the computer gives the installer');
  assert.equal(install.timeoutMs, INSTALL_WAIT_MS);
  assert.deepEqual(state().tools.map((t) => t.provider), ['gemini'], 'what is installed is read again, whatever the answer');

  // A new group: the computer tells every socket before it answers.
  useStore.setState({ groups: [] });
  answers['group.create'] = async () => {
    const g = { id: 'g-1', name: 'Errands', position: 0 };
    frame({ event: 'groups.changed', data: { groups: [g] } });
    return g;
  };
  await state().createGroup('Errands');
  assert.deepEqual(state().groups.map((g) => g.id), ['g-1'], 'the group is in the list once');
  console.log('Store answers: board read before a write, long installation, group announced first passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(() => {
  client.__outbox.stop(); client.disconnect();
});
