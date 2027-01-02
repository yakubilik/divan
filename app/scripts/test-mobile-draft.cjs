/** The composer restores text and attachments when the durable handoff fails. */
const assert = require('node:assert/strict');
const Module = require('node:module');
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const { useStore } = require('../src/store.ts');
const { OUTBOX_STORAGE } = require('../src/outbox-storage.ts');
const { history } = require('../src/store-disk.ts');
const { client } = require('../src/ws.ts');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let drop;
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request.endsWith('/modules/drop-target')) return { useFileDrop: (_active, actions) => { drop = actions.onDrop; } };
  return beneath.call(this, request, parent, main);
};
const alerts = [];
require('../src/components/overlay').alert = (...args) => alerts.push(args);
const Conversation = require('../app/chat/[id].tsx').Conversation;
const host = { id: 'fixture', name: 'Fixture', token: 'dummy', host: 'dummy.invalid', port: 8790 };
useStore.setState({ activeHostId: host.id, host, hosts: [host] });
client.call = async () => { throw Object.assign(Error('dummy offline'), { code: 'offline' }); };
R.words.real(); R.store.reset();
R.store.set({ ...useStore.getState(), ready: true, conn: 'offline', accountsLoaded: true,
  chats: { chat: { id: 'chat', title: 'Fixture', status: 'idle', provider: 'claude', cwd: '/dummy', updated_at: 1 } },
  loadedChats: { chat: true }, events: { chat: [] }, peekChat: async () => {},
  uploadAttachment: async (_id, _uri, name) => ({ path: `/dummy/${name}`, name, kind: 'file' }),
  loadDivan: async () => {},
});
let root;
const field = () => root.root.findAll((n) => typeof n.props.onChangeText === 'function' && typeof n.props.value === 'string')[0];
const send = () => root.root.findAll((n) => n.props.accessibilityLabel === 'Send' && typeof n.props.onPress === 'function')[0].props.onPress();
const save = OUTBOX_STORAGE.write;
async function main() {
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  await act(async () => { field().props.onChangeText('original draft'); drop([{ uri: '/dummy/one.txt', name: 'one.txt' }]); });
  let reject;
  OUTBOX_STORAGE.write = () => new Promise((_resolve, fail) => { reject = fail; });
  await act(async () => send());
  assert.equal(field().props.value, '');
  await act(async () => { field().props.onChangeText('next draft'); drop([{ uri: '/dummy/two.txt', name: 'two.txt' }]); });
  await act(async () => reject(Error('dummy disk full')));
  assert.equal(field().props.value, 'original draft\nnext draft');
  assert.equal(alerts.length, 1);
  assert.equal(useStore.getState().outbox.length, 0);
  OUTBOX_STORAGE.write = save;
  await act(async () => send());
  const queued = useStore.getState().outbox[0];
  assert.equal(queued.text, 'original draft\nnext draft');
  assert.deepEqual(queued.attachments.map((a) => a.name), ['one.txt', 'two.txt']);
  assert.equal(field().props.value, '');
  await act(async () => root.unmount()); root = null;
  R.store.set({ ...useStore.getState(), ready: true });
  const HostSheet = require('../app/host-sheet.tsx').default;
  await act(async () => { root = TR.create(h(HostSheet)); });
  await act(async () => root.root.findAll((n) => typeof n.props.onLongPress === 'function')[0].props.onLongPress());
  assert(alerts.at(-1)[1].includes('Pending messages to delete from this phone: 1.'));
  assert.equal(useStore.getState().outbox.length, 1);
  console.log('Composer: failed durable handoff restores both drafts and attachments; retry queues them successfully');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  if (root) await act(async () => root.unmount());
  OUTBOX_STORAGE.write = save; Module._load = beneath; client.__outbox.stop(); client.disconnect(); await history.flush();
});
