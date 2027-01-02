/** What a new socket leaves on screen: a streaming bubble finished while it
 *  was away goes, an older archived chat being read keeps its row, a sign-in
 *  that finished on the computer ends on the phone, and a LAN consent is kept
 *  only for the address it was given for. */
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
const { LOGIN_WATCH_MS } = require('../src/store-accounts.ts');
const { client } = require('../src/ws.ts');

const answers = {};
client.connect = () => {};
client.poke = () => {};
client.call = async (type, data) => (answers[type] ? answers[type](data) : {});
const lans = [];
client.setLan = (lan) => { lans.push(lan); };
const frame = (e) => client.handle(JSON.stringify({ type: 'event', seq: null, chat_id: null, ts: 1, ...e }));
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const state = () => useStore.getState();
const desk = { id: 'desk', device_id: 'desk', host: '100.64.0.1', port: 8790, token: 'dummy', name: 'Desk' };
const chat = (id, extra = {}) => ({ id, title: `Chat ${id}`, status: 'idle', provider: 'claude', cwd: '/r', updated_at: 100, archived: 0, ...extra });
const ev = (seq, event, data) => ({ seq, chat_id: 'c1', event, data, ts: seq });

async function main() {
  useStore.setState({ ready: true, locked: false, hosts: [desk], activeHostId: desk.id, host: desk });
  answers.hello = async () => ({ host: { name: 'Desk' }, catalog: null });
  answers['chat.list'] = async () => ({ chats: [], groups: [] });
  client.setStatus('online');
  await settle();

  // The socket went while segment 0 streamed. Meanwhile segment 0 was
  // finished, a tool ran, segment 1 was finished and another tool started.
  useStore.setState({ live: { c1: { segment: 0, text: 'Half of the fir' } }, busy: { c1: true } });
  answers['chat.get'] = async () => ({ chat: chat('c1'), busy: true, more: false, events: [
    ev(1, 'message.user', { text: 'Ask' }), ev(2, 'message.assistant', { segment: 0, text: 'Half of the first part.' }),
    ev(3, 'tool.use', { name: 'Bash' }), ev(4, 'message.assistant', { segment: 1, text: 'Second part.' }),
    ev(5, 'tool.use', { name: 'Bash' })] });
  await state().openChat('c1');
  assert.equal(state().live.c1 ?? null, null, 'the finished segment is not left streaming under the later ones');
  assert.equal(state().busy.c1, true);

  // An archived chat past the first page is open and being read; the list
  // that comes with the next socket holds only the newest page of the archive.
  const newest = Array.from({ length: 10 }, (_, i) => chat(`a${i}`, { archived: 1, updated_at: 90 - i }));
  useStore.setState({ chats: { ...state().chats, old: chat('old', { archived: 1, updated_at: 3, title: 'An old archived chat' }) } });
  const release = state().holdChat('old');
  answers['chat.list'] = async () => ({ chats: newest, groups: [] });
  await state().refresh();
  assert.equal(state().chats.old?.title, 'An old archived chat', 'the chat on screen keeps its row');
  assert(!state().chats.c1, 'a chat no screen holds goes with the list, as before');
  release();

  // A sign-in whose page opened outside the app: the socket it began on is
  // gone, and the code is pasted over the next one.
  let signedIn = false;
  useStore.setState({ accounts: [{ id: 'acc', provider: 'gemini', label: 'Gemini', logged_in: false, detail: '', is_default: false }] });
  answers['account.login'] = async () => ({ started: true, provider: 'gemini', needs_code: true });
  answers['account.login.submit'] = async () => ({});
  answers['account.list'] = async () => ({ accounts: [{ id: 'acc', provider: 'gemini', label: 'Gemini', logged_in: signedIn,
                                                        detail: signedIn ? 'me@example.invalid' : '', is_default: false }] });
  await state().startLogin('acc', { method: 'google' });
  client.setStatus('offline');
  client.setStatus('online');
  await settle();
  await state().submitLoginCode('acc', 'dummy-code');
  assert.equal(state().loginSubmitting, true);
  signedIn = true;                       // the computer finished it; its event went to the old socket
  await sleep(LOGIN_WATCH_MS + 500);
  assert.equal(state().loginDone?.ok, true, 'the sign-in ends as done on the phone');
  assert.equal(state().loginDone?.account_id, 'acc');
  assert.equal(state().loginSubmitting, false, 'and the finishing spinner stops');
  assert.equal(state().loginBusy, false);

  // The LAN shortcut was turned on for one address.
  const trusted = { ...desk, lan: '192.168.1.8' };
  useStore.setState({ hosts: [trusted], host: trusted });
  await state().setLanTrusted('desk', true, '192.168.1.8');
  lans.length = 0;
  frame({ event: 'host.status', data: { lan: ['192.168.1.8'] } });
  assert.deepEqual(lans.at(-1), { host: '192.168.1.8', deviceId: 'desk' }, 'the address agreed to is used');
  frame({ event: 'host.status', data: { lan: ['10.0.0.7'] } });
  await settle();
  assert.equal(lans.at(-1), null, 'another address is not dialled on the old consent');
  assert.equal(state().hosts[0].lan, '10.0.0.7');
  assert.equal(state().hosts[0].lanTrusted, undefined, 'and the person is asked again');
  assert.equal(JSON.parse(keys.get('rac.hosts'))[0].lanTrusted, undefined);
  // A pairing that agreed before the address was kept with it: the address it had.
  const older = { ...desk, lan: '192.168.1.8', lanTrusted: true };
  useStore.setState({ hosts: [older], host: older });
  frame({ event: 'host.status', data: { lan: ['192.168.1.8'] } });
  assert.deepEqual(lans.at(-1), { host: '192.168.1.8', deviceId: 'desk' });
  frame({ event: 'host.status', data: { lan: ['10.1.1.1'] } });
  assert.equal(lans.at(-1), null);
  console.log('Reconnect state: finished segment, open archived chat, sign-in on a new socket, LAN consent per address passed');
}
main().catch((e) => { console.error(e); process.exitCode = 1; }).finally(() => {
  client.__outbox.stop(); client.disconnect();
});
