/** Driven phone test: queued bubbles render 'Send now', pressing sends chat.send_now
 *  with that message's seq, and live/reloaded timelines clear the queued state. */
const assert = require('node:assert/strict');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { R } = require('./render-chat.cjs');
const machine = require('./test-handover-machine.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
const { Conversation } = require('../app/chat/[id].tsx');

const h = R.React.createElement;
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); };

const WIRE_PY = `
import asyncio, copy, json, os, tempfile
from pathlib import Path
from unittest.mock import AsyncMock

async def main(home: Path):
    from divan.config import Config
    from divan.db import DB
    from divan.providers.base import TurnResult
    from divan.server import Server
    from divan.session import ChatSession, SessionManager

    class GateProvider:
        def __init__(self, can_steer):
            self.can_steer = can_steer
            self.calls = []
            self.steered = []
            self.gates = [asyncio.Event(), asyncio.Event(), asyncio.Event()]
            self._active = None
            self._interrupted = False
        async def run(self, prompt, attachments=None):
            self.calls.append(prompt)
            self._interrupted = False
            g = self.gates.pop(0)
            self._active = g
            await g.wait()
            self._active = None
            return TurnResult(None, None, {}, 1, 1, stop_reason='interrupted' if self._interrupted else 'end_turn')
        async def steer(self, prompt, attachments=None):
            if self.can_steer:
                self.steered.append(prompt)
                return 'steered-turn'
            return False
        def has_pending(self):
            return False
        async def interrupt(self):
            self._interrupted = True
            if self._active is not None:
                self._active.set()
        async def close(self):
            pass

    out = {}
    for mode, can_steer in (('steer', True), ('preempt', False)):
        sub = home / mode
        sub.mkdir()
        live = []
        async def record(ev, bucket=live):
            if ev.get('seq') is not None:
                bucket.append(copy.deepcopy(ev))
        host = object.__new__(Server)
        host.db = DB(sub / 'db.sqlite')
        host.cfg = Config()
        host.cfg.demo = True
        host.broadcast = record
        host.sessions = SessionManager(host.db, host.cfg, record, AsyncMock())
        host._sent = {}
        host._send_dispatches = {}
        host._send_locks = {}
        host._recovery = None
        host.draining = None
        cid = host.db.create_chat(cwd=str(sub), title='Phone send now')['id']
        sess = host.sessions.get(cid)
        for fn in ('_recap_now', '_rename_if_due', '_review_if_due', '_note_skills'):
            setattr(sess, fn, lambda: None)
        prov = GateProvider(False)
        sess._build_provider = lambda _chat, p=prov: p
        await sess.send('First prompt', [], client_id='c0')
        while len(prov.calls) < 1:
            await asyncio.sleep(0)
        await sess.send('Waiter one', [], client_id='c1')
        prov.can_steer = can_steer
        await sess.send('Waiter two', [], client_id='c2')
        seqs = [e['seq'] for e in host.db.events(cid) if e['event'] == 'message.user']
        before = (await host.h_chat_get(None, {'chat_id': cid}))['events']
        await host.h_chat_send_now(None, {'chat_id': cid, 'seq': seqs[2]})
        if not can_steer:
            while len(prov.calls) < 2:
                await asyncio.sleep(0)
        live_after = copy.deepcopy(live)
        reloaded = (await host.h_chat_get(None, {'chat_id': cid}))['events']
        for g in list(prov.gates):
            g.set()
        if prov._active is not None:
            prov._active.set()
        await sess.running
        host.db._c.close()
        out[mode] = {'cid': cid, 'seqs': seqs, 'before': before, 'live': live_after, 'reloaded': reloaded}
    print(json.dumps(out))

with tempfile.TemporaryDirectory(prefix='divan-send-now-') as d:
    os.environ['DIVAN_HOME'] = d
    asyncio.run(main(Path(d)))
`;

(async () => {
  await machine.ready;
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
    const wire = spawnSync(py, ['-c', WIRE_PY], {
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
