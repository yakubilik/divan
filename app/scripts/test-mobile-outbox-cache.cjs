/** Durable queue and bounded presentation caches with dummy, in-memory files. */
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { Outbox } = require('../src/outbox.ts');
const { OUTBOX_STORAGE } = require('../src/outbox-storage.ts');
const { File, Directory, Paths, reset } = require('./memory-files.cjs');
const C = require('../src/render-cache.ts');
const Secure = require('expo-secure-store');
Secure.__esModule = true;
const keys = new Map();
Secure.getItemAsync = async (key) => keys.get(key) ?? null;
Secure.setItemAsync = async (key, value) => { keys.set(key, value); };
Secure.deleteItemAsync = async (key) => { keys.delete(key); };
delete require.cache[require.resolve('../src/store.ts')];
let { useStore } = require('../src/store.ts');
const { history } = require('../src/store-disk.ts');
const { client } = require('../src/ws.ts');
const tick = () => new Promise((r) => setImmediate(r));
const offline = () => Object.assign(Error('dummy offline'), { code: 'offline' });
const boxes = [];
function rig(storage = OUTBOX_STORAGE) {
  let host = 'a', call = async () => { throw offline(); };
  const calls = [];
  const box = new Outbox({ storage, host: () => host, online: () => false, onChange: () => {},
    call: (type, data) => { calls.push(data); return call(data); } });
  boxes.push(box);
  return { box, calls, host: (value) => { host = value; }, answer: (fn) => { call = fn; } };
}
async function main() {
  reset();
  const startupRoot = new Directory(Paths.cache, 'external-files');
  startupRoot.create();
  const startupCopy = new File(startupRoot, 'old-share.pdf');
  startupCopy.write('fixture');
  await useStore.getState().init();
  assert.equal(startupCopy.exists, false, 'Startup purges previous-session copies');
  const old = new File(Paths.document, 'outbox.json');
  old.write('[]');
  const fixture = JSON.stringify([{ client_id: 'fixture', host: 'a', chat_id: 'chat', text: 'fixture', attachments: [], at: 1, state: 'sending' }]);
  await OUTBOX_STORAGE.write(fixture);
  assert.equal(await OUTBOX_STORAGE.read(), fixture);
  assert(old.exists);
  const move = File.prototype.move, write = File.prototype.write;
  File.prototype.move = function () { throw Error('dummy rename unavailable'); };
  await assert.rejects(OUTBOX_STORAGE.write('[{"fixture":2}]'), /rename/);
  assert.equal(await OUTBOX_STORAGE.read(), fixture);
  File.prototype.move = move;
  File.prototype.write = function () { throw Error('dummy disk full'); };
  await assert.rejects(OUTBOX_STORAGE.write('[]'), /disk full/);
  assert.equal(await OUTBOX_STORAGE.read(), fixture);
  File.prototype.write = write;
  await OUTBOX_STORAGE.write('[]');
  assert.equal(new Directory(Paths.document, 'outbox').list().length, 2);

  let readable = false;
  const unreadable = rig({ read: async () => { if (!readable) throw Error('dummy read failure'); return '[]'; }, write: async () => {} });
  await assert.rejects(unreadable.box.add('a', 'chat', 'keep the draft'), /read failure/);
  assert.equal(unreadable.calls.length, 0);
  readable = true;
  await unreadable.box.add('a', 'chat', 'retry the draft');
  assert.equal(unreadable.box.items.length, 1);
  unreadable.box.stop();

  const r = rig();
  let release;
  const writeGate = new Promise((done) => { release = done; });
  const save = OUTBOX_STORAGE.write;
  OUTBOX_STORAGE.write = async (text) => { await writeGate; await save(text); };
  const adding = r.box.add('a', 'chat', 'first', [{ path: '/dummy/file', name: 'fixture.txt', kind: 'file' }]);
  await tick();
  assert.equal(r.calls.length, 0); assert.equal(r.box.items.length, 0);
  release(); const first = await adding; await tick();
  assert.equal(r.calls.length, 1);
  OUTBOX_STORAGE.write = async () => { throw Error('dummy disk full'); };
  await assert.rejects(r.box.add('a', 'chat', 'restore this draft'), /disk full/);
  assert.equal(r.box.items.length, 1);
  assert.equal(r.calls.length, 1);
  await assert.rejects(r.box.discard(first.client_id), /disk full/);
  await assert.rejects(r.box.forgetHost('a'), /disk full/);
  assert.equal(r.box.items.length, 1);
  OUTBOX_STORAGE.write = save;
  await Promise.all([r.box.add('a', 'chat', 'second'), r.box.add('b', 'chat', 'third')]);
  await tick();
  assert.deepEqual(JSON.parse(await OUTBOX_STORAGE.read()).map((m) => m.text), ['first', 'second', 'third']);
  r.answer(() => new Promise((done) => { release = done; }));
  const flushing = r.box.flush(); await tick();
  await r.box.forgetHost('a');
  assert.deepEqual(r.box.items.map((m) => m.host), ['b']);
  assert.equal(r.box.timer, null);
  release({ client_id: first.client_id }); await flushing;
  assert.deepEqual(JSON.parse(await OUTBOX_STORAGE.read()).map((m) => m.host), ['b']);
  await assert.rejects(r.box.add('a', 'chat', 'late draft'), /removed/);
  const restored = rig(); await restored.box.load();
  assert.deepEqual(restored.box.items.map((m) => m.host), ['b']);
  assert.equal(restored.box.timer, null);
  restored.host('b'); restored.box.link(false); assert(restored.box.timer); restored.box.stop();

  const cache = new C.RenderCache();
  for (let i = 0; i < C.RENDER_CACHE_LIMIT; i++) cache.set(`dummy-${i}`, i);
  cache.get('dummy-0'); cache.set('overflow', 999);
  assert.equal(cache.size, C.RENDER_CACHE_LIMIT); assert.equal(cache.get('dummy-1'), undefined);
  assert.equal(cache.get('dummy-0'), 0);
  const source = 'diagram fixture '.repeat(10000);
  cache.set(source, 42);
  assert.equal(cache.get(source), 42);
  assert([...cache.entries.keys()].every((k) => k.length < 50));
  const now = Date.now;
  let time = 100;
  Date.now = () => time;
  try {
    C.diagramFailures.set('temporary failure', true, C.NEGATIVE_CACHE_MS);
    time += C.NEGATIVE_CACHE_MS;
    assert.equal(C.diagramFailures.get('temporary failure'), undefined);
  } finally { Date.now = now; }
  let disposed = 0;
  C.mediaPosters.set('dummy-video', { uri: '/dummy/poster', dispose: () => { disposed++; } });
  C.diagramSizes.set('dummy-diagram', { w: 1, h: 2 });
  C.mediaSizes.set('dummy-photo', { w: 3, h: 4 });

  const external = new Directory(Paths.cache, 'external-files');
  external.create();
  const sharedCopy = new File(external, `${C.cacheKey('a')}~old-share.pdf`);
  sharedCopy.write('fixture');
  // The actual host-removal action owns both cache and queue cleanup.
  const host = { id: 'a', device_id: 'a', host: 'dummy.invalid', port: 8790, token: 'dummy', name: 'Fixture' };
  useStore.setState({ ready: true, host, hosts: [host], activeHostId: 'a' });
  client.call = async (type) => { if (type === 'chat.send') throw offline(); return {}; };
  client.connect = () => {};
  await useStore.getState().send('chat', 'remove this pending message', []);
  await tick();
  const pending = useStore.getState().outbox;
  const persisted = await OUTBOX_STORAGE.read();
  const secureWrite = Secure.setItemAsync;
  for (const failedKey of ['rac.defaults', 'rac.hosts']) {
    Secure.setItemAsync = async (key, value) => {
      if (key === failedKey) throw Error('dummy pairing write unavailable');
      return secureWrite(key, value);
    };
    await assert.rejects(useStore.getState().removeHost('a', true), /pairing write unavailable/);
    assert.equal(useStore.getState().hosts[0], host, 'failed removal keeps the pairing');
    assert.deepEqual(useStore.getState().outbox, pending, 'failed removal keeps pending messages');
    assert.equal(await OUTBOX_STORAGE.read(), persisted, 'failed removal keeps the durable queue');
    assert.equal(disposed, 0, 'failed removal does not destroy cached presentation');
    const restart = rig(); await restart.box.load(); restart.box.stop();
    assert(restart.box.items.some((m) => m.host === 'a' && m.text === 'remove this pending message'));
  }
  Secure.setItemAsync = secureWrite;
  await useStore.getState().send('chat', 'send after failed removal', []);
  assert(useStore.getState().outbox.some((m) => m.text === 'send after failed removal'));
  history.touch('a', 'chat', () => ({ v: 1, chat: { id: 'chat' },
    events: [{ event: 'message', chat_id: 'chat', seq: 1 }], at: Date.now(), truncated: false }));
  await history.flush();
  const listExternal = Directory.prototype.list;
  Directory.prototype.list = function () {
    if (this.uri === external.uri) throw Error('dummy external cache failure');
    return listExternal.call(this);
  };
  OUTBOX_STORAGE.write = async () => { throw Error('dummy cleanup disk full'); };
  await assert.rejects(useStore.getState().removeHost('a', true), /cleanup disk full/);
  assert.equal(useStore.getState().hosts.length, 0, 'pairing removal was saved before cleanup failed');
  assert(useStore.getState().outbox.some((m) => m.host === 'a'));
  assert(await history.load('a', 'chat'), 'interrupted cleanup still has a transcript copy');
  OUTBOX_STORAGE.write = save;
  await useStore.getState().removeHost('a', true);
  assert(!useStore.getState().outbox.some((m) => m.host === 'a'));
  assert(!JSON.parse(await OUTBOX_STORAGE.read()).some((m) => m.host === 'a'));
  assert.equal(await history.load('a', 'chat'), null, 'retry finishes transcript cleanup too');
  assert.equal(C.diagramSizes.size + C.mediaSizes.size + C.mediaPosters.size, 0);
  assert.equal(disposed, 1);
  assert.equal(sharedCopy.exists, true, 'An external cache error cannot block mandatory queue and history removal');
  Directory.prototype.list = listExternal;
  require('../src/open-file.ts').clearExternalFiles('a');
  assert.equal(sharedCopy.exists, false, 'A later cache cleanup can remove the failed copy');
  C.diagramSizes.set('account fixture', { w: 1, h: 1 });
  await useStore.getState().deleteAccount('dummy-account');
  assert.equal(C.diagramSizes.size, 0);

  for (const recovery of ['relaunch', 're-pair']) {
    await useStore.getState().addHost(host);
    await useStore.getState().send('chat', `old pending ${recovery}`, []);
    history.touch('a', 'chat', () => ({ v: 1, chat: { id: 'chat' },
      events: [{ event: 'message', chat_id: 'chat', seq: 1 }], at: Date.now(), truncated: false }));
    await history.flush();
    OUTBOX_STORAGE.write = async () => { throw Error('dummy cleanup disk full'); };
    await assert.rejects(useStore.getState().removeHost('a', true), /cleanup disk full/);
    assert(!JSON.stringify(JSON.parse(keys.get('rac.hosts'))).includes('dummy'), 'cleanup keeps no pairing credentials');
    if (recovery === 're-pair') {
      await assert.rejects(useStore.getState().addHost({ ...host, token: 'dummy-new' }), /cleanup disk full/);
      assert.equal(useStore.getState().hosts.length, 0, 're-pair waits for old content to be erased');
    }
    OUTBOX_STORAGE.write = save;
    if (recovery === 'relaunch') {
      client.disconnect();
      delete require.cache[require.resolve('../src/store.ts')];
      ({ useStore } = require('../src/store.ts'));
      await useStore.getState().init();
    } else await useStore.getState().addHost({ ...host, token: 'dummy-new' });
    assert(!useStore.getState().outbox.some((m) => m.host === 'a'), `${recovery} discards the old queue`);
    assert(!JSON.parse(await OUTBOX_STORAGE.read()).some((m) => m.host === 'a'));
    assert.equal(await history.load('a', 'chat'), null, `${recovery} finishes transcript cleanup`);
    if (recovery === 'relaunch') await useStore.getState().addHost({ ...host, token: 'dummy-new' });
    await useStore.getState().send('chat', 'fresh pairing message', []);
    assert.deepEqual(useStore.getState().outbox.filter((m) => m.host === 'a').map((m) => m.text), ['fresh pairing message']);
    await useStore.getState().removeHost('a', true);
  }

  await useStore.getState().addHost(host);
  history.touch('a', 'chat', () => ({ v: 1, chat: { id: 'chat' },
    events: [{ event: 'message', chat_id: 'chat', seq: 1 }], at: Date.now(), truncated: false }));
  await history.flush();
  const deleteFile = File.prototype.delete;
  File.prototype.delete = function () {
    if (this.uri.startsWith('/dummy/cache/chats/')) throw Error('dummy transcript deletion unavailable');
    return deleteFile.call(this);
  };
  try {
    await assert.rejects(useStore.getState().removeHost('a', true), /transcript deletion unavailable/);
    assert.equal(useStore.getState().hosts.length, 0);
    assert(await history.load('a', 'chat'));
    client.disconnect();
    delete require.cache[require.resolve('../src/store.ts')];
    ({ useStore } = require('../src/store.ts'));
    await useStore.getState().init();
    await assert.rejects(useStore.getState().addHost(host), /transcript deletion unavailable/);
    assert.equal(useStore.getState().hosts.length, 0, 'unfinished transcript cleanup blocks re-pair after relaunch');
  } finally { File.prototype.delete = deleteFile; }
  await useStore.getState().removeHost('a', true);
  assert.equal(await history.load('a', 'chat'), null);
  assert.deepEqual(JSON.parse(keys.get('rac.hosts')), [], 'completed cleanup removes its durable intent');
  console.log('Outbox/cache: atomic revision recovery, persistence-before-send, draft rejection, serialized writes, removal/late-ack, restart, timer ownership, LRU/TTL and cleanup passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(async () => {
  for (const box of boxes) box.stop(); client.__outbox.stop(); client.disconnect(); await history.flush();
});
