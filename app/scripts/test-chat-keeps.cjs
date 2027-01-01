/** What is written on the chat screen stays there until it is sent or thrown
 *  away. The screen is real, in a test renderer, over a store that answers the
 *  way the test says:
 *
 *    · a voice note whose upload fails is kept in the composer, to be tried
 *      again, sent with the next message or thrown away;
 *    · words typed while a voice note uploads stay in the box when it is sent;
 *    · a new chat whose first message is still waiting to leave the phone is
 *      not removed as empty when its screen is left;
 *    · a chat deleted elsewhere while it is open takes the screen back to the
 *      list instead of a skeleton that never fills;
 *    · a link shared from another app is in the box of the chat it opens, and
 *      nothing is sent until the person sends it.
 *
 *  Run: node scripts/test-chat-keeps.cjs
 */
const Module = require('node:module');
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error']) {
  const real = console[k];
  console[k] = (...a) => { if (!/act\(|not wrapped/.test(String(a[0]))) real(...a); };
}

// A recorder that has something recorded, four seconds of it, and a drop
// target that is not there. Installed over render-chat's own stand-ins.
const RECORDED = 'file:///cache/recording-1.m4a';
const AUDIO = {
  AudioModule: { requestRecordingPermissionsAsync: () => Promise.resolve({ granted: true }) },
  RecordingPresets: { HIGH_QUALITY: {} },
  setAudioModeAsync: () => Promise.resolve(),
  useAudioRecorder: () => ({ record() {}, stop: () => Promise.resolve(), uri: RECORDED, currentTime: 4,
                             prepareToRecordAsync: () => Promise.resolve() }),
  useAudioRecorderState: () => ({ isRecording: false, durationMillis: 4000, metering: -20 }),
  useAudioPlayer: () => ({ play() {}, pause() {}, remove() {} }),
  useAudioPlayerStatus: () => ({ playing: false, currentTime: 0, duration: 0 }),
};
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request === 'expo-audio') return AUDIO;
  if (request.endsWith('/modules/drop-target')) return { useFileDrop: () => {} };
  return beneath.call(this, request, parent, main);
};

const router = require('expo-router');
router.useFocusEffect = (cb) => React.useEffect(() => cb(), [cb]);
const alerts = [];
require('../src/components/overlay').alert = (...args) => alerts.push(args);
const share = require('../src/share.ts');
const Conversation = require('../app/chat/[id].tsx').Conversation;

const checks = [];
const check = (name, ok, got) => checks.push([ok ? name : `${name} — ${JSON.stringify(got)}`, !!ok]);
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const later = () => { let done, fail; const p = new Promise((y, n) => { done = y; fail = n; }); return { p, done, fail }; };

let sends, uploads, deleted, opened;
const chat = (id, o = {}) => ({ id, title: 'Refunds', status: 'idle', provider: 'claude', model: 'opus', cwd: '/r/walk',
                                updated_at: 1, total_cost_usd: 0, ...o });
function stand(o = {}) {
  sends = []; uploads = []; deleted = []; opened = 0; alerts.length = 0;
  R.words.real(); R.store.reset(); R.nav.reset();
  R.store.set({
    ready: true, conn: 'online', linkGen: 1, accountsLoaded: true, accounts: [], limits: {}, groups: [],
    host: { id: 'h1', name: 'studio' }, activeHostId: 'h1', hostInfo: { name: 'studio', os: 'Darwin' },
    chats: { c1: chat('c1') }, loadedChats: { c1: true }, events: { c1: [] },
    live: {}, busy: {}, thinking: {}, progress: {}, truncated: {}, earlier: {}, outbox: [], residents: [],
    peekChat: async () => {}, holdChat: () => () => {}, frontChat: () => {}, loadAccounts: async () => {},
    markSeen: async () => {}, loadDivan: async () => {}, settleLive: () => {},
    openChat: async () => { opened += 1; },
    send: async (id, text, atts) => { sends.push({ id, text, atts: (atts ?? []).map((a) => `${a.kind}:${a.path}`) }); },
    uploadAttachment: (id, uri, name) => { const w = later(); uploads.push({ id, uri, name, ...w }); return w.p; },
    deleteChat: async (id) => { deleted.push(id); },
    ...o,
  });
}
let root;
const all = (pred) => root.root.findAll(pred);
const field = () => all((n) => typeof n.props.onChangeText === 'function' && typeof n.props.value === 'string')[0];
const type = (text) => act(async () => { field().props.onChangeText(text); });
const labelled = (label) => all((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function')[0];
/** The pressable that holds the glyph `name` (the recorder's bar has no words on it). */
function around(name) {
  let n = all((x) => x.props.name === name && typeof x.type === 'function')[0];
  while (n && typeof n.props.onPress !== 'function') n = n.parent;
  return n;
}
const shows = (words) => JSON.stringify(root.toJSON()).includes(words);
const flush = () => act(async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); });
/** A voice note from the mic: held down is a recording, the check mark sends it. */
async function record() {
  await act(async () => { labelled('Record a voice note').props.onPress(); });
  await flush();
  await act(async () => { around('check').props.onPress(); });
  await flush();
}

/** One part of the file: a part that throws is a failed check, and the ones
 *  after it still run. */
async function section(name, fn) {
  try { await fn(); }
  catch (e) {
    checks.push([`${name} ran to the end — ${e.message}`, false]);
    if (root) { try { await act(async () => root.unmount()); } catch {} }
  }
}

async function main() {
  // ── a voice note that could not be uploaded ───────────────────────────────
  await section('a voice note that could not be uploaded', async () => {
    stand();
    await act(async () => { root = TR.create(h(Conversation, { id: 'c1' })); });
    await record();
    await act(async () => { uploads[0].fail(new Error('the connection dropped')); });
    await flush();
    const failed = alerts.at(-1) ?? [];
    check('a voice note whose upload fails is kept in the composer and said to have failed, with nothing sent',
      uploads.length === 1 && uploads[0].uri === RECORDED
      && failed[0] === 'Upload failed' && failed[1] === 'the connection dropped'
      && eq((failed[2] ?? []).map((b) => b.text), ['Cancel', 'Delete message', 'Try again'])
      && shows('Voice message') && sends.length === 0,
      { failed: failed.slice(0, 2), sends });
    // Dismissed, it is still there, and a tap on it asks again.
    await act(async () => { labelled('Voice message, Upload failed').props.onPress(); });
    const asked = alerts.length === 2;
    await act(async () => { alerts.at(-1)[2].find((b) => b.text === 'Try again').onPress(); });
    await flush();
    await act(async () => { uploads[1].done({ path: '/up/voice.m4a', name: 'voice.m4a', kind: 'file' }); });
    await flush();
    check('…and Try again uploads the same recording and sends it, leaving the composer empty',
      asked && uploads.length === 2 && uploads[1].uri === RECORDED
      && eq(sends, [{ id: 'c1', text: 'Voice message', atts: ['audio:/up/voice.m4a'] }])
      && !shows('Voice message'),
      { uploads: uploads.length, sends });

    // Kept, it goes with the next thing sent.
    sends.length = 0;
    await record();
    await act(async () => { uploads[2].fail(new Error('no route to host')); });
    await flush();
    await type('about the refunds');
    await act(async () => { labelled('Send').props.onPress(); });
    await flush();
    await act(async () => { uploads[3].done({ path: '/up/voice2.m4a', name: 'voice2.m4a', kind: 'file' }); });
    await flush();
    check('…a kept voice note goes with the words sent after it',
      uploads[3]?.uri === RECORDED && eq(sends, [{ id: 'c1', text: 'about the refunds', atts: ['audio:/up/voice2.m4a'] }])
      && field().props.value === '' && !shows('Voice message'),
      { sends, box: field().props.value });

    // Thrown away on purpose, it is gone.
    sends.length = 0;
    await record();
    await act(async () => { uploads[4].fail(new Error('no route to host')); });
    await flush();
    await act(async () => { alerts.at(-1)[2].find((b) => b.text === 'Delete message').onPress(); });
    check('…and Delete message throws the kept note away, sending nothing',
      !shows('Voice message') && sends.length === 0, { sends });
    await act(async () => root.unmount());
  });

  // ── words typed while a voice note uploads ────────────────────────────────
  await section('words typed while a voice note uploads', async () => {
    stand();
    await act(async () => { root = TR.create(h(Conversation, { id: 'c1' })); });
    await record();
    await type('and this is the next message');
    await act(async () => { uploads[0].done({ path: '/up/v2.m4a', name: 'v2.m4a', kind: 'file' }); });
    await flush();
    check('words typed while a voice note uploads stay in the box when the note is sent',
      eq(sends, [{ id: 'c1', text: 'Voice message', atts: ['audio:/up/v2.m4a'] }])
      && field().props.value === 'and this is the next message',
      { sends, box: field().props.value });
    await act(async () => root.unmount());
  });

  // ── a new chat whose first message has not left the phone ────────────────
  await section('a new chat whose first message has not left the phone', async () => {
    const waiting = { client_id: 'm1', host: 'h1', chat_id: 'n1', text: 'hello from the train', attachments: [], state: 'sending', created_at: 1 };
    stand({ chats: { n1: chat('n1', { title: 'New chat' }) }, loadedChats: { n1: true }, events: { n1: [] }, outbox: [waiting] });
    await act(async () => { root = TR.create(h(Conversation, { id: 'n1' })); });
    const bubble = shows('hello from the train');
    await act(async () => root.unmount());
    const kept = deleted.length === 0;
    stand({ chats: { n1: chat('n1', { title: 'New chat' }) }, loadedChats: { n1: true }, events: { n1: [] } });
    await act(async () => { root = TR.create(h(Conversation, { id: 'n1' })); });
    await act(async () => root.unmount());
    check('a new chat whose message is still waiting to be sent is not removed when its screen is left (one with nothing in it still is)',
      bubble && kept && eq(deleted, ['n1']), { bubble, kept, deleted });
  });

  // ── a chat deleted elsewhere while it is open ─────────────────────────────
  await section('a chat deleted elsewhere while it is open', async () => {
    let gone = false;
    stand({ openChat: async () => { opened += 1; if (gone) throw Object.assign(new Error('no such chat'), { code: 'no_chat' }); } });
    await act(async () => { root = TR.create(h(Conversation, { id: 'c1' })); });
    await flush();
    const before = { opened, replaced: R.nav.replaced().length };
    gone = true;
    // What the `chat.deleted` event leaves: no row, no transcript, not loaded.
    R.store.set({ chats: {}, events: {}, loadedChats: {} });
    await act(async () => { root.update(h(Conversation, { id: 'c1' })); });
    await flush();
    check('a chat deleted on another device while it is open is asked for again, and the screen goes back to the list',
      before.opened === 1 && before.replaced === 0 && opened === 2 && eq(R.nav.replaced(), ['/chat']),
      { before, opened, replaced: R.nav.replaced() });
    await act(async () => root.unmount());
  });

  // ── a link shared from another app ────────────────────────────────────────
  await section('a link shared from another app', async () => {
    stand({ chats: { s1: chat('s1', { title: 'Hermes' }) }, loadedChats: { s1: true }, events: { s1: [] } });
    share.fillBox('s1', 'https://x.com/a/status/1');
    await act(async () => { root = TR.create(h(Conversation, { id: 's1' })); });
    await flush();
    const filled = field().props.value;
    const sendable = !!labelled('Send');
    await act(async () => root.unmount());
    await act(async () => { root = TR.create(h(Conversation, { id: 's1' })); });
    const once = field().props.value === '';
    await act(async () => root.unmount());
    check('a shared link is in the box of the chat it opened, with Send offered and nothing sent — and only the first time',
      filled === 'https://x.com/a/status/1' && sendable && sends.length === 0 && once, { filled, sendable, sends, once });
  });

  root = null;
}

main().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) { console.log(`${ok ? '  ok  ' : '  FAIL'}  ${name}`); if (!ok) failed++; }
  console.log(failed ? `${failed} of ${checks.length} failed` : `all ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
}).catch((e) => { console.error(e); process.exit(1); });
