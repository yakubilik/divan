/** A terminal delivery failure gets a new identity only after a manual retry. */
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { Outbox, GIVE_UP_MS, TICK_MS } = require('../src/outbox.ts');
const { client } = require('../src/ws.ts');
const tick = () => new Promise((resolve) => setImmediate(resolve));
const boxes = [];
async function scenario(code) {
  let raw = null, writable = true, refused = true, now = 1;
  const calls = [];
  const storage = { read: async () => raw, write: async (value) => {
    if (!writable) throw Error('disk full'); raw = value;
  } };
  function box() {
    const result = new Outbox({ storage, host: () => 'fixture', online: () => code !== 'offline', now: () => now, onChange: () => {},
      call: async (_type, data) => {
        calls.push(data);
        if (refused) {
          if (code === 'delivery_failed') result.seen([data.client_id]);
          throw Object.assign(Error('could not start'), { code });
        }
        return { accepted: true, client_id: data.client_id };
      } });
    boxes.push(result); return result;
  }
  const original = box(); original.link(false);
  const sent = await original.add('fixture', 'chat', 'retry me', [{ path: '/dummy/note.txt', name: 'note.txt' }]);
  await tick();
  if (code === 'offline') {
    // The outbox's clock, ticking while the app is awake.
    for (const end = now + GIVE_UP_MS + TICK_MS; now < end;) { now += TICK_MS; original.tick(); }
    await tick();
  }
  original.stop();
  assert.equal(JSON.parse(raw)[0].error_code, code === 'offline' ? undefined : code);
  const restored = box(); await restored.load();
  restored.link(true); await tick();
  assert.equal(calls.length, 1, 'reconnect never retries a terminal failure');
  refused = false; writable = false;
  await assert.rejects(restored.retry(sent.client_id), /disk full/);
  assert.equal(restored.items[0].client_id, sent.client_id);
  assert.equal(calls.length, 1, 'failed durable handoff cannot send');
  writable = true;
  if (code === 'delivery_failed') {
    R.words.real(); R.store.reset();
    const host = { id: 'fixture', name: 'Fixture', host: 'dummy.invalid', port: 1 };
    R.store.set({ ...useStore.getState(), ready: true, host, hosts: [host], activeHostId: host.id,
      conn: 'offline', accountsLoaded: true, outbox: restored.items, retrySend: (id) => restored.retry(id),
      chats: { chat: { id: 'chat', title: 'Fixture', status: 'idle', provider: 'claude', cwd: '/dummy', updated_at: 1 } },
      loadedChats: { chat: true }, events: { chat: [{ event: 'message.user', chat_id: 'chat', seq: 1, ts: 1,
        data: { text: sent.text, attachments: [], client_id: sent.client_id } }] } });
    let buttons;
    const overlay = require('../src/components/overlay');
    const alert = overlay.alert;
    overlay.alert = (_title, _message, actions) => { buttons = actions; };
    try {
      const Conversation = require('../app/chat/[id].tsx').Conversation;
      const page = R.render('light', R.React.createElement(Conversation, { id: 'chat' }));
      assert(page.includes('Not sent · Tap to retry'), 'the timeline copy must keep the actual retry gesture');
      assert.equal(page.split('retry me').length - 1, 1, 'annotate the existing bubble without duplicating text');
      R.presses().find((p) => p.text.includes('Not sent · Tap to retry')).press();
      buttons.find((b) => b.text === 'Try again').onPress();
      await tick();
    } finally { overlay.alert = alert; }
  } else { await restored.retry(sent.client_id); await tick(); }
  assert.equal(calls.length, 2);
  if (code === 'delivery_failed') assert.notEqual(calls[1].client_id, sent.client_id);
  else assert.equal(calls[1].client_id, sent.client_id);
  assert.deepEqual({ ...calls[1], client_id: sent.client_id }, calls[0]);
  assert.equal(restored.items[0].state, 'sent');
  assert.equal(restored.items[0].error_code, null);
  assert.deepEqual(JSON.parse(raw), []);
}
(async () => {
  await scenario('delivery_failed'); await scenario('no_chat'); await scenario('offline');
  console.log('Outbox terminal retry: durable failure code, no automatic retry, explicit new identity, normal identity and disk failure passed');
})().catch((e) => { console.error(e); process.exitCode = 1; }).finally(() => {
  for (const box of boxes) box.stop(); client.__outbox.stop(); client.disconnect();
});
