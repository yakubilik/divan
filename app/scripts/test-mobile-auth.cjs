/** Pairing, revocation and cached-history policy with in-memory storage and transport. */
const assert = require('node:assert/strict');
const path = require('node:path');
const { R } = require('./render-chat.cjs');
const root = path.join(__dirname, '..');

const WS = require('../src/ws.ts');
const Link = require('../modules/link');
const H = require('../src/history.ts');
const Secure = require('expo-secure-store');
const Auth = require('expo-local-authentication');
const disk = new Map(), keys = new Map(), writes = [], dials = [], calls = [], liveCalls = [];
let writeFails = false, level = 2, authenticated = [], revokeError = null;
let liveTarget = null, liveRevokeError = null;
Secure.getItemAsync = async (k) => keys.get(k) ?? null;
Secure.setItemAsync = async (k, v) => {
  writes.push(['write', k]);
  if (writeFails && k === 'rac.hosts') throw Error('dummy write unavailable');
  keys.set(k, v);
};
Secure.deleteItemAsync = async (k) => { writes.push(['delete', k]); keys.delete(k); };
Auth.getEnrolledLevelAsync = async () => level;
Auth.authenticateAsync = async (options) => { authenticated.push(options); return { success: true }; };
Secure.__esModule = true; Auth.__esModule = true;
delete require.cache[require.resolve('../src/store.ts')];
const { useStore: store } = require('../src/store.ts');
const { history, HISTORY_STORAGE } = require('../src/store-disk.ts');
HISTORY_STORAGE.read = async (k) => disk.get(k) ?? null;
HISTORY_STORAGE.write = async (k, v) => { disk.set(k, v); };
HISTORY_STORAGE.remove = async (k) => { disk.delete(k); };
HISTORY_STORAGE.list = async () => [...disk.keys()].map((key) => ({ key, at: 1 }));
WS.client.connect = (...args) => { dials.push(args); liveTarget = args; };
WS.client.disconnect = () => { liveTarget = null; WS.client.status = 'idle'; };
WS.client.peer = () => liveTarget?.[2] ?? null;
WS.client.aims = (host, port) => liveTarget?.[0] === host && liveTarget?.[1] === port;
WS.client.poke = () => {};
WS.callOnce = async (...args) => { calls.push(args); if (revokeError) throw revokeError; return {}; };
Link.openLink = async () => 48765;
Link.forgetLink = async () => {};
WS.client.call = async (type) => {
  if (type === 'device.revoke_self') {
    liveCalls.push([...liveTarget, type]);
    if (liveRevokeError) throw liveRevokeError;
  }
  if (type === 'chat.list') return { chats: [], groups: [] };
  return {};
};
const initial = store.getState();
const a = { id: 'a', device_id: 'a', host: '100.64.0.1', port: 8790, token: 'dummy-a', name: 'Desk', lan: '192.168.1.8' };
const b = { id: 'b', device_id: 'b', host: '100.64.0.2', port: 8790, token: 'dummy-b', name: 'Laptop' };
const tick = () => new Promise((r) => setImmediate(r));
const state = () => store.getState();
function paired(hosts = [a, b]) {
  liveTarget = null; WS.client.status = 'idle';
  store.setState({ ...initial, ready: true, hosts, host: hosts[0], activeHostId: hosts[0]?.id, authAvailable: true });
}
async function main() {
  // M27: failed migration leaves its only durable source intact; retry writes first.
  keys.set('rac.host', JSON.stringify(a)); writeFails = true;
  await state().init();
  assert(keys.has('rac.host')); assert(!writes.some(([op]) => op === 'delete'));
  writeFails = false; writes.length = 0;
  await state().init();
  assert.equal(state().host.token, 'dummy-a');
  assert(writes.findIndex(([op, k]) => op === 'write' && k === 'rac.hosts') < writes.findIndex(([op]) => op === 'delete'));
  assert(!keys.has('rac.host'));

  // M02: a cold first launch can pair; a previously paired locked app cannot mutate.
  keys.clear(); store.setState({ ...initial });
  const adding = state().addHost(a);
  await tick(); assert.equal(state().hosts.length, 0);
  await state().init(); await adding;
  assert.equal(state().host.id, 'a'); assert.equal(state().locked, false);
  store.setState({ locked: true });
  await assert.rejects(state().addHost(b)); assert.equal(state().host.id, 'a');

  // M14: passcode-only devices actually authenticate; devices with no local auth say so.
  level = 1; authenticated = [];
  assert(await state().authenticate('dummy reason'));
  assert.equal(authenticated.length, 1); assert.equal(authenticated[0].disableDeviceFallback, false);
  level = 0; await state().init();
  assert.equal(state().authAvailable, false); assert.equal(state().locked, false);
  level = 2;

  // M16: old pairings retain their original route and need consent for the LAN shortcut.
  paired(); dials.length = 0;
  await state().switchHost('b'); await state().switchHost('a');
  assert.deepEqual(dials.at(-1), [a.host, a.port, a.token, null]);
  await state().setLanTrusted('a', true);
  assert.deepEqual(dials.at(-1)[3], { host: a.lan, deviceId: a.device_id });
  await state().setLanTrusted('a', false);
  assert.equal(dials.at(-1)[3], null);
  const linked = { ...b, link: { fp: 'b'.repeat(64), addrs: ['dummy.invalid:8792'] }, lan: '192.168.1.9', lanTrusted: true };
  paired([a, linked]); await state().switchHost('b'); await tick();
  assert.deepEqual(dials.at(-1), ['127.0.0.1', 48765, b.token, null]);

  // M05: the named inactive machine receives revocation via its pinned route.
  paired([a, linked]); calls.length = 0;
  await state().removeHost('b');
  assert.deepEqual(calls[0], ['127.0.0.1', 48765, 'dummy-b', 'device.revoke_self', {}]);
  assert.equal(state().host.id, 'a'); assert.deepEqual(state().hosts.map((h) => h.id), ['a']);
  paired(); revokeError = Error('dummy offline');
  await assert.rejects(state().removeHost('b'));
  assert.equal(state().hosts.length, 2);
  const before = calls.length;
  await state().removeHost('b', true); assert.equal(calls.length, before);
  assert.equal(state().hosts.length, 1);
  paired(); revokeError = Object.assign(Error('already revoked'), { code: 'unauthorized' });
  await state().removeHost('a'); assert.equal(state().host.id, 'b');
  revokeError = null;

  // M05/M16: the authenticated LAN connection works when the VPN address does not.
  paired([{ ...a, lanTrusted: true }, b]);
  await state().setLanTrusted('a', true);
  WS.client.status = 'online'; calls.length = 0; liveCalls.length = 0;
  revokeError = Error('dummy VPN unavailable');
  await state().removeHost('a');
  assert.equal(calls.length, 0);
  assert.deepEqual(liveCalls, [[a.host, a.port, a.token, { host: a.lan, deviceId: a.device_id }, 'device.revoke_self']]);
  assert.equal(state().host.id, 'b');
  assert.deepEqual(JSON.parse(keys.get('rac.hosts')).map((h) => h.id), ['b']);

  // A stale active selection, token or endpoint never authorizes reuse of another socket.
  for (const target of [[a.host, a.port, b.token], [b.host, b.port, a.token], [a.host, a.port + 1, a.token]]) {
    paired(); liveTarget = target; WS.client.status = 'online';
    const sent = liveCalls.length;
    await assert.rejects(state().removeHost('a'), /VPN unavailable/);
    assert.equal(liveCalls.length, sent); assert.equal(state().hosts.length, 2);
    assert.deepEqual(calls.at(-1), [a.host, a.port, a.token, 'device.revoke_self', {}]);
  }

  // A matching but offline socket uses the one-shot route; a live failure remains retryable.
  paired(); liveTarget = [a.host, a.port, a.token]; WS.client.status = 'offline';
  await assert.rejects(state().removeHost('a'), /VPN unavailable/);
  WS.client.status = 'online'; liveRevokeError = Error('dummy live disconnect');
  const attempts = calls.length;
  await assert.rejects(state().removeHost('a'), /live disconnect/);
  assert.equal(state().hosts.length, 2); assert.equal(calls.length, attempts);
  liveRevokeError = null;
  await state().removeHost('a'); assert.equal(state().host.id, 'b');
  revokeError = null;

  // M11: offline copies stay readable; explicit refusal closes loaded and pending history.
  paired();
  const chat = { id: 'chat-a', title: 'Dummy chat' };
  const events = [{ event: 'message.assistant', chat_id: chat.id, seq: 1, data: { text: 'Dummy history' } }];
  disk.set(H.keyOf('a', chat.id), JSON.stringify(H.snapshot(chat, events, false, 1)));
  disk.set(H.keyOf('b', 'other'), '{}');
  await state().peekChat(chat.id); assert.equal(state().events[chat.id].length, 1);
  store.setState({ chatsLoaded: true, live: { [chat.id]: { segment: 1, text: 'Dummy live' } } });
  let release;
  WS.client.call = async () => new Promise((resolve) => { release = () => resolve({ chat, events, busy: false }); });
  const opening = state().openChat(chat.id); await tick();
  WS.client.setStatus('unauthorized');
  assert.deepEqual(state().events, {}); assert.deepEqual(state().chats, {}); assert.deepEqual(state().live, {});
  release(); await opening; await tick();
  assert.deepEqual(state().events, {}); assert(state().host.historyDenied);
  assert(JSON.parse(keys.get('rac.hosts')).find((h) => h.id === 'a').historyDenied);
  assert(!disk.has(H.keyOf('a', chat.id))); assert(disk.has(H.keyOf('b', 'other')));
  await state().peekChat(chat.id); assert.deepEqual(state().events, {});
  await state().init(); await tick();
  assert(state().host.historyDenied); assert.deepEqual(state().events, {});
  store.setState({ locked: false });
  await state().addHost({ ...a, token: 'dummy-new-pairing' });
  assert(!state().host.historyDenied); assert(!disk.has(H.keyOf('a', chat.id)));
  await history.flush();
  WS.client.__outbox.stop();
  console.log('mobile auth: migration, first launch, passcode, LAN consent, revocation and history passed');
}
main().then(() => process.exit(0), (e) => { console.error(e); process.exit(1); });
