/** Corrupt phone queues on isolated real files; no daemon or device storage. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');
require.extensions['.ts'] = (module, filename) => module._compile(ts.transpileModule(fs.readFileSync(filename, 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, filename);
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-outbox-recovery-'));
const files = require('./disk-files.cjs')(dir);
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request === 'expo-file-system') return files;
  return beneath.call(this, request, parent, main);
};
const { OUTBOX_STORAGE: storage } = require('../src/outbox-storage.ts');
const { Outbox } = require('../src/outbox.ts');
const boxes = [], notices = [], calls = [], errors = [];
const message = (id) => ({ client_id: id, host: 'fixture', chat_id: 'chat', text: id,
  attachments: [{ path: '/dummy/note.txt', name: 'note.txt' }], at: 1, state: 'sending' });
const queue = path.join(dir, 'outbox');
const reset = () => { fs.rmSync(queue, { force: true, recursive: true }); fs.mkdirSync(queue); };
const put = (name, raw) => fs.writeFileSync(path.join(queue, name), raw);
const box = () => {
  const result = new Outbox({ storage, host: () => 'fixture', online: () => false,
    onChange: () => {}, onRecovery: () => notices.push('recovered'), onError: (e) => errors.push(e.message),
    call: async (_type, data) => { calls.push(data); throw Object.assign(Error('offline'), { code: 'offline' }); } });
  boxes.push(result); return result;
};
const settle = () => new Promise((resolve) => setImmediate(resolve));
async function main() {
  reset();
  const previous = JSON.stringify([message('older')]);
  const damaged = JSON.stringify([message('recent')]).slice(0, -1) + ',{"incomplete":';
  put('1.json', previous); put('2.json', damaged);
  const first = box();
  await first.load();
  assert.deepEqual(first.items.map((m) => m.client_id), ['older', 'recent']);
  assert(first.items.every((m) => m.state === 'failed' && m.error));
  first.link(true); await settle(); assert.equal(calls.length, 0, 'uncertain recovered work needs manual retry');
  assert.equal(notices.length, 1, 'recovery is visible');
  assert.equal(fs.readFileSync(path.join(queue, '1.json'), 'utf8'), previous);
  assert(fs.readdirSync(queue).some((n) => n.endsWith('.corrupt') && fs.readFileSync(path.join(queue, n), 'utf8') === damaged));
  await first.add('fixture', 'chat', 'fresh send'); await settle(); first.stop();
  assert.equal(calls.at(-1).text, 'fresh send');
  const restarted = box(); await restarted.load();
  assert.deepEqual(restarted.items.map((m) => m.text), ['older', 'recent', 'fresh send']);
  assert(restarted.items.slice(0, 2).every((m) => m.state === 'failed'));
  restarted.stop();

  reset();
  const invalidBytes = Buffer.from([0xff, 0x7b, 0x00]);
  put('1.json', invalidBytes);
  const byteRecovery = box(); await byteRecovery.load(); byteRecovery.stop();
  assert(fs.readdirSync(queue).some((n) => n.endsWith('.corrupt')
    && fs.readFileSync(path.join(queue, n)).equals(invalidBytes)), 'archive preserves undecodable bytes');

  for (const raw of ['{broken', '{}', 'null', '', JSON.stringify([message('good'), { ...message('bad'), text: 7 }, null]), JSON.stringify([{ ...message('good'), state: 'sent' }])]) {
    reset(); fs.writeFileSync(path.join(dir, 'outbox.json'), raw);
    const recovered = box(); await recovered.load();
    assert.deepEqual(recovered.items.map((m) => m.client_id), raw.includes('good') ? ['good'] : []);
    assert(recovered.items.every((m) => m.state === 'failed'), 'a persisted acknowledgement cannot be replayed automatically');
    await recovered.add('fixture', 'chat', 'after legacy corruption'); await settle(); recovered.stop();
    assert(fs.readdirSync(queue).some((n) => n.endsWith('.corrupt') && fs.readFileSync(path.join(queue, n), 'utf8') === raw));
  }

  reset(); put('1.json', previous); put('2.json', JSON.stringify([message('same'), null, message('recent')]));
  const mixed = box(); await mixed.load();
  assert.deepEqual(mixed.items.map((m) => m.client_id), ['older', 'same', 'recent']); mixed.stop();

  reset(); put('1.json', previous); put('2.json', damaged);
  const read = files.File.prototype.text;
  files.File.prototype.text = async function () { if (this.name === '2.json') throw Error('temporary read failure'); return read.call(this); };
  const retry = box();
  await assert.rejects(retry.add('fixture', 'chat', 'keep draft'), /temporary read failure/);
  assert.deepEqual(fs.readdirSync(queue), ['1.json', '2.json']);
  files.File.prototype.text = read;
  const write = files.File.prototype.write;
  files.File.prototype.write = function () { throw Error('disk full'); };
  await assert.rejects(retry.add('fixture', 'chat', 'keep draft'), /disk full/);
  assert.equal(fs.readFileSync(path.join(queue, '2.json'), 'utf8'), damaged);
  files.File.prototype.write = write;
  const move = files.File.prototype.move;
  files.File.prototype.move = function () { throw Error('rename failed'); };
  await assert.rejects(retry.add('fixture', 'chat', 'keep draft'), /rename failed/);
  assert.equal(fs.readFileSync(path.join(queue, '2.json'), 'utf8'), damaged);
  files.File.prototype.move = move;
  await retry.add('fixture', 'chat', 'retried'); await settle(); retry.stop();
  assert.equal(retry.items.at(-1).text, 'retried');
  files.File.prototype.write = function () { throw Error('disk full'); };
  await assert.rejects(retry.add('fixture', 'chat', 'keep new draft'), /disk full/);
  assert(!retry.items.some((m) => m.text === 'keep new draft'));
  assert(errors.includes('temporary read failure') && errors.includes('disk full') && errors.includes('rename failed'));
  files.File.prototype.write = write;
  await storage.dismissRecovery();
  const noticeCount = notices.length;
  const dismissed = box(); await dismissed.load(); dismissed.stop();
  assert.equal(notices.length, noticeCount, 'dismissed recovery does not warn on restart');
  put('9999999999999.json', damaged);

  Module._load = beneath;
  const { R } = require('./render-chat.cjs');
  const { useStore } = require('../src/store.ts');
  const { history } = require('../src/store-disk.ts');
  const { client } = require('../src/ws.ts');
  try {
    await client.__outbox.load();
    assert.equal(useStore.getState().outboxRecovered, true);
    R.words.real(); R.store.reset();
    const fixture = { ...useStore.getState(), ready: true, conn: 'offline', accountsLoaded: true,
      chats: { chat: { id: 'chat', title: 'Fixture', status: 'idle', provider: 'claude', cwd: '/dummy', updated_at: 1 } },
      loadedChats: { chat: true }, events: { chat: [] } };
    R.store.set(fixture);
    const Conversation = require('../app/chat/[id].tsx').Conversation;
    const page = () => R.render('light', R.React.createElement(Conversation, { id: 'chat' }));
    assert(page().includes('Some saved messages were damaged.'));
    files.File.prototype.write = function () { throw Error('background disk failure'); };
    await assert.rejects(client.__outbox.discard(client.__outbox.items[0].client_id), /background disk failure/);
    R.store.set({ ...fixture, outboxError: useStore.getState().outboxError });
    assert(page().includes('Could not save or restore pending messages: background disk failure'));
    files.File.prototype.write = write;
    await client.__outbox.add('other', 'chat', 'keep the other computer');
    await client.__outbox.forgetHost('fixture');
    assert.deepEqual(client.__outbox.items.map((m) => m.host), ['other']);
    assert.deepEqual(JSON.parse(await storage.read()).map((m) => m.text), ['keep the other computer']);
    assert.equal(fs.readdirSync(queue).length, 1, 'forget removes prior snapshots and unclassifiable diagnostics');
    assert(!fs.existsSync(path.join(dir, 'outbox.json')));
  } finally {
    files.File.prototype.write = write;
    client.__outbox.stop(); client.disconnect(); await history.flush();
  }
  console.log('Outbox recovery: preserved snapshots and damaged bytes, manual retry, new sends, restart, legacy/schema repair and transient I/O failures passed');
}
main().catch((error) => { console.error(error); process.exitCode = 1; }).finally(() => {
  for (const item of boxes) item.stop(); Module._load = beneath;
  fs.rmSync(dir, { recursive: true, force: true });
});
