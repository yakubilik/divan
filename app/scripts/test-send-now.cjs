/** Driven phone test: queued bubbles render 'Send now', pressing sends chat.send_now
 *  with that message's seq, and live/reloaded timelines clear the queued state. */
const assert = require('node:assert/strict');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { R } = require('./render-chat.cjs');
const machine = require('./machine-stand.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
const { Conversation } = require('../app/chat/[id].tsx');

const h = R.React.createElement;
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); };

(async () => {
  R.words.real();

  const NOW = Math.floor(Date.now() / 1000);
  const ev = (seq, event, data) => ({ seq, chat_id: 'c1', event, data, ts: NOW - 30 + seq });
  const events = [
    ev(10, 'message.user', { text: 'Running message', attachments: [], queued: false, delivery_state: 'running' }),
    ev(11, 'tool.use', { id: 't1', tool: 'Bash', input: { command: 'pytest' } }),
    ev(12, 'message.user', { text: 'First queued message', attachments: [], queued: true, delivery_state: 'pending' }),
    ev(13, 'message.user', { text: 'Second queued message', attachments: [], queued: true, delivery_state: 'pending' }),
  ];

  machine.stand({ busy: true });
  R.store.set({ events: { c1: events, c2: [] } });

  const rpcCalls = [];
  const origCall = client.call;
  client.call = async (type, data) => {
    rpcCalls.push([type, data]);
    return { ok: true };
  };
  try {
    const html = R.render('dark', h(Conversation, { id: 'c1' }));
    assert(html.includes('Send now'), 'queued bubble renders Send now label');
    const buttons = R.presses().filter((p) => p.text === 'Send now' || p.label === 'Send now');
    assert.equal(buttons.length, 2, 'exactly one Send now control per queued user bubble');

    // Conversation list is inverted: index 0 is newest (seq 13), index 1 is seq 12.
    buttons[0].press();
    await flush();
    buttons[1].press();
    await flush();
    assert.deepEqual(rpcCalls, [
      ['chat.send_now', { chat_id: 'c1', seq: 13 }],
      ['chat.send_now', { chat_id: 'c1', seq: 12 }],
    ]);

    // A held message during maintenance renders the maintenance notice and no Send now button.
    const heldEvents = [
      ev(20, 'message.user', { text: 'Held during maintenance', attachments: [], queued: true, held: true, delivery_state: 'held' }),
    ];
    R.store.set({ events: { c1: heldEvents, c2: [] } });
    const heldHtml = R.render('dark', h(Conversation, { id: 'c1' }));
    assert(heldHtml.includes('on hold during brief maintenance'), 'held bubble renders maintenance notice');
    assert.equal(R.presses().filter((p) => p.text === 'Send now' || p.label === 'Send now').length, 0, 'held bubble omits Send now');

    // Releasing a held message into a busy queue restores queued + Send now.
    R.store.set({ events: { c1: [...heldEvents, ev(21, 'message.delivery', { deliveries: [{ seq: 20, state: 'pending' }] })], c2: [] } });
    const releasedHtml = R.render('dark', h(Conversation, { id: 'c1' }));
    assert(!releasedHtml.includes('on hold during brief maintenance'), 'released pending bubble leaves maintenance notice');
    assert.equal(R.presses().filter((p) => p.text === 'Send now' || p.label === 'Send now').length, 1, 'released pending bubble restores Send now');

    // Verify live delivery events and cold reload from the real Python daemon clear queued & Send now.
    const kit = require('./ws-live-kit.cjs');
    const py = kit.python();
    assert(py, 'Set PY to the daemon Python');
    const wire = spawnSync(py, [path.resolve(__dirname, '../../daemon/scripts/send_now_fixture.py')], {
      // It imports the daemon, which on a loaded Mac takes up to a minute by itself.
      encoding: 'utf8', timeout: kit.DAEMON_START_MS,
      env: { ...process.env, PYTHONPATH: path.resolve(__dirname, '../../daemon') },
    });
    assert.equal(wire.status, 0, wire.stderr || String(wire.error));
    const fixtures = JSON.parse(wire.stdout);

    for (const mode of ['steer', 'preempt']) {
      const { cid, seqs, before, live, reloaded } = fixtures[mode];
      machine.stand({ busy: true });
      R.store.set({
        chats: {
          [cid]: {
            id: cid, group_id: null, title: 'Phone send now', provider: 'claude', model: 'opus',
            effort: 'high', perm_mode: 'default', cwd: '/r/quire', status: 'running', last_preview: 'ok',
            pinned: 0, archived: 0, created_at: NOW, updated_at: NOW,
          },
        },
        events: { [cid]: before },
        busy: { [cid]: true },
        loadedChats: { [cid]: true },
      });
      R.render('dark', h(Conversation, { id: cid }));
      assert.equal(R.presses().filter((p) => p.text === 'Send now').length, 2, `${mode}: two Send now buttons before`);

      // Live stream update through client.handle
      useStore.setState({ events: {}, loadedChats: { [cid]: true }, activeHostId: null });
      for (const e of live) client.handle(JSON.stringify({ type: 'event', ...e }));
      const liveEvents = useStore.getState().events[cid];
      R.store.set({ events: { [cid]: liveEvents } });
      R.render('dark', h(Conversation, { id: cid }));
      const liveButtons = R.presses().filter((p) => p.text === 'Send now');
      assert.equal(liveButtons.length, 1, `${mode}: live stream leaves only the remaining queued message`);
      rpcCalls.length = 0;
      liveButtons[0].press();
      await flush();
      assert.deepEqual(rpcCalls, [['chat.send_now', { chat_id: cid, seq: seqs[1] }]], `${mode}: remaining button targets seqs[1]`);

      // Cold reload from h_chat_get
      R.store.set({ events: { [cid]: reloaded } });
      const reloadHtml = R.render('dark', h(Conversation, { id: cid }));
      const reloadButtons = R.presses().filter((p) => p.text === 'Send now');
      assert.equal(reloadButtons.length, 1, `${mode}: reload no longer shows sent-now bubble as queued`);
      assert((reloadHtml.match(/>queued</g) || []).length === 1, `${mode}: reload shows only one queued label`);
    }
  } finally {
    client.call = origCall;
  }
  console.log('Phone Send now: rendered control, sent chat.send_now with seq, cleared on live and reload');
})();
