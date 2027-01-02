/** Driven web Timeline test: queued bubbles show 'Send now', clicking sends
 *  chat.send_now with that seq, and live/reloaded timelines clear the queued state. */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { build } from 'esbuild';
import { existsSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const repo = resolve(web, '..');
const out = join(web, '.test-build', 'send-now');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
Object.assign(globalThis, {
  window: dom.window, document: dom.window.document, localStorage: dom.window.localStorage,
  HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true,
});

function findPython() {
  const candidates = [
    process.env.PYTHON,
    process.env.PY,
    join(repo, 'daemon/.venv312/bin/python'),
    join(repo, 'daemon/.venv/bin/python'),
  ].filter(Boolean);
  for (const p of candidates) if (existsSync(p)) return p;
  const common = spawnSync('git', ['-C', repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'], { encoding: 'utf8' });
  if (common.status === 0) {
    const main = dirname(common.stdout.trim());
    for (const rel of ['daemon/.venv312/bin/python', 'daemon/.venv/bin/python']) {
      if (existsSync(join(main, rel))) return join(main, rel);
    }
  }
  return 'python3';
}

const WIRE_PY = `
import asyncio, json, os, tempfile
from pathlib import Path
from unittest.mock import AsyncMock
from divan.config import Config
from divan.db import DB
from divan.providers.base import TurnResult
from divan.server import Server
from divan.session import SessionManager

class Prov:
    def __init__(self):
        self.calls = []
        self.steered = []
        self.can_steer = False
        self.gate = asyncio.Event()
    async def run(self, prompt, attachments=None):
        self.calls.append(prompt)
        await self.gate.wait()
        return TurnResult(None, None, {}, 1, 1)
    async def steer(self, prompt, attachments=None):
        if self.can_steer:
            self.steered.append(prompt)
            return True
        return False
    def has_pending(self):
        return False
    async def interrupt(self):
        self.gate.set()
    async def close(self):
        pass

async def main(home: Path):
    live = []
    async def record(ev):
        if ev.get('seq') is not None:
            live.append(ev)
    host = object.__new__(Server)
    host.db = DB(home / 'db.sqlite')
    host.cfg = Config()
    host.cfg.demo = True
    host.broadcast = record
    host.sessions = SessionManager(host.db, host.cfg, record, AsyncMock())
    host._sent, host._send_dispatches, host._send_locks = {}, {}, {}
    host._recovery, host.draining = None, None
    cid = host.db.create_chat(cwd=str(home), title='Web send now')['id']
    sess = host.sessions.get(cid)
    for fn in ('_recap_now', '_rename_if_due', '_review_if_due', '_note_skills'):
        setattr(sess, fn, lambda: None)
    prov = Prov()
    sess._build_provider = lambda _chat: prov
    await sess.send('Running prompt', [])
    while not prov.calls:
        await asyncio.sleep(0)
    await sess.send('First queued', [])
    prov.can_steer = True
    await sess.send('Second queued', [])
    seqs = [e['seq'] for e in host.db.events(cid) if e['event'] == 'message.user']
    before = (await host.h_chat_get(None, {'chat_id': cid}))['events']
    cursor = before[-1]['seq']
    await host.h_chat_send_now(None, {'chat_id': cid, 'seq': seqs[2]})
    delta = [e for e in live if e['seq'] > cursor]
    reloaded = (await host.h_chat_get(None, {'chat_id': cid}))['events']
    prov.gate.set()
    await sess.running
    host.db._c.close()
    print(json.dumps({'cid': cid, 'seqs': seqs, 'before': before, 'delta': delta, 'reloaded': reloaded}))

with tempfile.TemporaryDirectory(prefix='divan-web-send-now-') as d:
    os.environ['DIVAN_HOME'] = d
    asyncio.run(main(Path(d)))
`;

let root;
try {
  await build({
    stdin: {
      contents: "export { Timeline } from './src/components/Timeline'; export { useLogs, logKey } from './src/lib/timeline'; export { useFleet, clientFor, hostKey } from './src/lib/fleet'; export { RacClient } from './src/lib/ws';",
      resolveDir: web,
    },
    outfile: join(out, 'bundle.mjs'),
    bundle: true, packages: 'external', platform: 'node', format: 'esm', jsx: 'automatic',
    loader: { '.png': 'dataurl' }, define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent',
  });

  const { Timeline, useLogs, logKey, useFleet, clientFor, hostKey, RacClient } = await import(pathToFileURL(join(out, 'bundle.mjs')));
  const { createElement: h, act } = await import('react');
  const { createRoot } = await import('react-dom/client');
  root = createRoot(document.getElementById('root'));

  const wire = spawnSync(findPython(), ['-c', WIRE_PY], {
    // It imports the daemon: up to a minute on a loaded Mac, and the app's
    // fixtures give it three (app/scripts/ws-live-kit.cjs, DAEMON_START_MS).
    encoding: 'utf8', timeout: 180000,
    env: { ...process.env, PYTHONPATH: join(repo, 'daemon') },
  });
  assert.equal(wire.status, 0, wire.stderr || String(wire.error));
  const fixture = JSON.parse(wire.stdout);

  RacClient.prototype.connect = function () {};
  const cfg = { host: 'fixture.invalid', port: 9, token: 'dummy', name: 'Fixture' };
  useFleet.getState().addHost(cfg);
  const host = hostKey(cfg);
  const cid = fixture.cid;
  const key = logKey(host, cid);

  const sent = [];
  let nextChatGet = { events: fixture.before, more: false };
  clientFor(host).call = async (type, data) => {
    sent.push([type, data]);
    if (type === 'chat.get') return nextChatGet;
    return { ok: true };
  };

  const release = useLogs.getState().retain(host, cid);
  await useLogs.getState().open(host, cid);

  const renderLog = async () => {
    const items = useLogs.getState().logs[key].items;
    await act(async () => root.render(h(Timeline, { items, hostKey: host, chatId: cid, busy: true, onRespond() {} })));
  };

  await renderLog();
  let buttons = [...document.querySelectorAll('button[data-send-now]')];
  assert.equal(buttons.length, 2, 'two queued bubbles render Send now buttons');
  assert.deepEqual(buttons.map((b) => [Number(b.getAttribute('data-send-now')), b.textContent]), [
    [fixture.seqs[1], 'Send now'],
    [fixture.seqs[2], 'Send now'],
  ]);

  // Click the second queued message's Send now button.
  sent.length = 0;
  await act(async () => { buttons[1].click(); });
  assert.deepEqual(sent, [['chat.send_now', { chat_id: cid, seq: fixture.seqs[2] }]]);

  // Live delivery update clears queued & removes Send now on the sent-now bubble only.
  for (const ev of fixture.delta) useLogs.getState().feed(host, ev);
  await renderLog();
  buttons = [...document.querySelectorAll('button[data-send-now]')];
  assert.deepEqual(buttons.map((b) => Number(b.getAttribute('data-send-now'))), [fixture.seqs[1]]);
  const queuedLabels = () => [...document.querySelectorAll('span,div')].filter((el) => el.childNodes.length === 1 && el.textContent === 'queued');
  assert.equal(queuedLabels().length, 1);

  // Cold reload from chat.get also keeps the sent-now bubble unqueued.
  release();
  useLogs.getState().forget(host, cid);
  nextChatGet = { events: fixture.reloaded, more: false };
  const releaseReload = useLogs.getState().retain(host, cid);
  await useLogs.getState().open(host, cid);
  await renderLog();
  buttons = [...document.querySelectorAll('button[data-send-now]')];
  assert.deepEqual(buttons.map((b) => Number(b.getAttribute('data-send-now'))), [fixture.seqs[1]]);
  assert.equal(queuedLabels().length, 1);
  // A held message during daemon restart renders the maintenance notice and no Send now button.
  await act(async () => root.render(h(Timeline, {
    items: [{ kind: 'user', id: 's99', ts: 1, text: 'Held note', attachments: [], queued: true, held: true }],
    hostKey: host, chatId: cid, busy: false, onRespond() {},
  })));
  assert.equal(document.querySelectorAll('button[data-send-now]').length, 0, 'held bubble omits Send now button');
  assert(document.body.textContent.includes('on hold during brief maintenance'), 'held bubble shows maintenance notice');
  releaseReload();

  console.log('Web Send now: rendered control, sent chat.send_now with seq, cleared on live and reload');
} finally {
  if (root) { const { act } = await import('react'); await act(async () => root.unmount()); }
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
