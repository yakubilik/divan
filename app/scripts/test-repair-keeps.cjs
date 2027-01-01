/** Pairing the same computer again gives it a new id. What the phone keeps
 *  for that computer goes with it: a message still waiting is sent over the
 *  new pairing, and its defaults and the launch choice still apply. */
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const Secure = require('expo-secure-store');
const keys = new Map();
Secure.__esModule = true;
Secure.getItemAsync = async (k) => keys.get(k) ?? null;
Secure.setItemAsync = async (k, v) => { keys.set(k, v); };
Secure.deleteItemAsync = async (k) => { keys.delete(k); };
delete require.cache[require.resolve('../src/store.ts')];
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
const { reset } = require('./memory-files.cjs');

const sent = [];
client.connect = () => {};
client.poke = () => {};
client.call = async (type, data) => {
  if (type === 'chat.send') {
    if (client.status !== 'online') throw Object.assign(Error('dummy offline'), { code: 'offline' });
    sent.push(data); return { accepted: true, client_id: data.client_id };
  }
  if (type === 'chat.list') return { chats: [], groups: [] };
  return {};
};
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const state = () => useStore.getState();

async function main() {
  reset();
  const old = { id: 'desk-1', device_id: 'desk-1', host: '100.64.0.9', port: 8790, token: 'dummy-old', name: 'Desk', lanTrusted: false };
  const mine = { provider: 'claude', model: 'opus', effort: 'high', perm_mode: 'default', cwd: '/work/desk' };
  useStore.setState({ ready: true, locked: false, hosts: [old], activeHostId: old.id, host: old,
    defaultsByHost: { [old.id]: mine }, defaults: mine, prefs: { ...state().prefs, launchHost: old.id } });
  client.status = 'offline';
  client.__outbox.link(false);
  await state().send('chat-1', 'typed before the new code was scanned');
  await settle();
  assert.equal(await state().pendingSends(old.id), 1);
  assert.equal(sent.length, 0);

  // `divan pair` on the same computer: the same address, a new device.
  await state().addHost({ host: old.host, port: old.port, token: 'dummy-new', name: 'Desk', device_id: 'desk-2' });
  await settle();
  assert.deepEqual(state().hosts.map((h) => h.id), ['desk-2']);
  assert.equal(await state().pendingSends('desk-2'), 1, 'the waiting message is the new pairing\'s to send');
  assert.equal(state().defaults.cwd, '/work/desk', 'the computer\'s defaults still apply');
  assert.equal(state().prefs.launchHost, 'desk-2', 'and it is still the one a launch opens on');
  assert(!('desk-1' in state().defaultsByHost));

  // The new pairing comes up: the message goes, once.
  client.status = 'online';
  client.__outbox.link(true);
  await settle();
  assert.equal(sent.length, 1, 'the message is sent over the new pairing');
  assert.equal(sent[0].text, 'typed before the new code was scanned');
  assert.equal(await state().pendingSends('desk-2'), 0);
  console.log('Re-pair: waiting message, defaults and launch choice moved to the new pairing passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(() => {
  client.__outbox.stop(); client.disconnect();
});
