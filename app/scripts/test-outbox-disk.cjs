/** Real store/revision files across SIGKILL, with no socket or daemon needed. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const kit = require('./ws-live-kit.cjs');

async function main() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-outbox-disk-'));
  const phones = [];
  const phone = () => {
    const child = kit.phone('outbox-offline-child.cjs', { OUTBOX_DIR: dir });
    phones.push(child);
    return child;
  };
  const committed = () => {
    const names = fs.readdirSync(path.join(dir, 'outbox')).filter((n) => /^\d+\.json$/.test(n))
      .sort((a, b) => Number(b.slice(0, -5)) - Number(a.slice(0, -5)));
    assert(names.length >= 1 && names.length <= 2);
    return JSON.parse(fs.readFileSync(path.join(dir, 'outbox', names[0]), 'utf8'));
  };
  try {
    const first = phone();
    await first.ask('pair', { port: 1, token: 'dummy-offline-token' });
    const attachments = [{ path: '/dummy/note.txt', name: 'note.txt', kind: 'file' }];
    const sent = await first.ask('send', { chat: 'dummy-chat', text: 'Keep this draft through a crash', attachments });
    assert.match(sent.client_id, /^m-/);
    const saved = committed();
    assert.equal(saved.length, 1);
    assert.deepEqual(saved[0], { client_id: sent.client_id, host: 'mac', chat_id: 'dummy-chat',
      text: 'Keep this draft through a crash', attachments, at: saved[0].at, state: 'sending', error: null });
    assert(Number.isFinite(saved[0].at));
    const state = await first.ask('state');
    assert.deepEqual(JSON.parse(state.disk), saved);
    assert.equal(state.requests.length, 0);
    assert(state.attempts > 0);
    // A partial next write must not mask the committed revision after death.
    fs.writeFileSync(path.join(dir, 'outbox/pending.tmp'), '[{"incomplete":');
    await first.kill();
    const second = phone();
    const restored = await second.ask('init');
    assert.deepEqual(restored.outbox, saved);
    assert.deepEqual(committed(), saved);
    const next = await second.ask('send', { chat: 'dummy-chat', text: 'After restart' });
    const both = committed();
    assert.deepEqual(both[0], saved[0]);
    assert.equal(both[1].client_id, next.client_id);
    assert.equal(both[1].text, 'After restart');
    assert.equal(both.length, 2);
    await second.kill();
    const third = phone();
    assert.deepEqual((await third.ask('init')).outbox, both);
    assert.equal((await third.ask('state')).requests.length, 0);
    console.log('Outbox disk: real store writes before return, attachments, SIGKILL recovery, incomplete revision recovery and second restart passed');
  } finally {
    for (const child of phones) await child.close();
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
