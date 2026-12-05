/** The chat screen's mic when it dictates (src/use-dictation.ts), with the
 *  native half replaced by a stand-in that records what it was asked and
 *  sends what a computer would. The screen itself is real, in a test renderer.
 *
 *  A tap starts a dictation (not a call, not a recording) on the chat's own
 *  line, with the start and stop sounds handed over before any tap; words
 *  fill the box while they are spoken, after what was typed; the mic becomes
 *  the stop button whatever the box holds, and a tap on it ends the
 *  dictation; the final words stay. Holding the mic still records a voice
 *  note, and a computer without calls gets the voice note on a tap, as before.
 *
 *  Run: node scripts/test-dictation-screen.cjs
 */
const assert = require('node:assert/strict');
const Module = require('node:module');

// The native module: what a phone has, and what it was asked. Installed
// before the screen is loaded, so the screen's own import is this one.
const NATIVE = { available: true, started: [], ended: [], stopped: [], cues: null, listeners: [] };
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request.endsWith('/modules/talk')) {
    return {
      talkAvailable: true,
      get dictationAvailable() { return NATIVE.available; },
      onTalk: (fn) => { NATIVE.listeners.push(fn); return { remove() { NATIVE.listeners = NATIVE.listeners.filter((f) => f !== fn); } }; },
      startTalk: async (o) => { NATIVE.started.push(o); return 7; },
      stopTalk: async (l) => { NATIVE.stopped.push(l); },
      endDictation: (l) => { NATIVE.ended.push(l); },
      setDictationCues: (a, b) => { NATIVE.cues = [a, b]; },
      setTalkStartAllowed() {}, setTalkMuted() {}, setTalkSpeaker() {}, setTalkUrl() {}, confirmTalk() {},
    };
  }
  if (request.endsWith('/modules/drop-target')) return { useFileDrop: () => {} };
  return beneath.call(this, request, parent, main);
};

const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
RN.Image.resolveAssetSource = () => ({ uri: 'file:///bundle/sound.mp3' });
const { useStore } = require('../src/store.ts');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error']) {
  const real = console[k];
  console[k] = (...a) => { if (!/act\(|not wrapped/.test(String(a[0]))) real(...a); };
}
const alerts = [];
require('../src/components/overlay').alert = (...args) => alerts.push(args);
const Conversation = require('../app/chat/[id].tsx').Conversation;

const host = { id: 'h1', name: 'studio', token: 'tok', host: '100.64.0.1', port: 8790 };
function stand(talk) {
  R.words.real(); R.store.reset();
  R.store.set({ ...useStore.getState(), activeHostId: host.id, host, hosts: [host], ready: true, conn: 'online',
    accountsLoaded: true, hostInfo: { name: 'studio', talk, os: 'Darwin', transcription: true },
    chats: { chat: { id: 'chat', title: 'Refunds', status: 'idle', provider: 'claude', cwd: '/dummy', updated_at: 1 } },
    loadedChats: { chat: true }, events: { chat: [] }, peekChat: async () => {}, loadDivan: async () => {},
    uploadAttachment: async () => null,
  });
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const emit = (e) => { for (const f of NATIVE.listeners) f({ line: 7, ...e }); };
let root;
const field = () => root.root.findAll((n) => typeof n.props.onChangeText === 'function' && typeof n.props.value === 'string')[0];
const button = (label) => root.root.findAll((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function');
const checks = [];
const check = (name, ok) => { checks.push([name, !!ok]); };

async function main() {
  // ── a computer with calls: the mic dictates ────────────────────────────────
  stand(true);
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  check('the start and stop sounds are handed to the native side before any tap',
    NATIVE.cues && NATIVE.cues.length === 2 && NATIVE.cues.every((u) => u.endsWith('.mp3')));
  const mic = button('Dictate');
  check('the mic is a dictation button, and holding it still records a voice note',
    mic.length === 1 && typeof mic[0].props.onLongPress === 'function');
  await act(async () => { field().props.onChangeText('Note:'); });
  // With words in the box the send button stands where the mic was; the
  // mic is for an empty box, as before. Dictation starts from an empty one.
  await act(async () => { field().props.onChangeText(''); });
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  const o = NATIVE.started[0] || {};
  check('a tap starts a dictation on the chat’s line: mode dictate, the chat socket’s /talk',
    NATIVE.started.length === 1 && o.mode === 'dictate' && o.kind === 'chat' && o.chatId === 'chat'
    && o.url === 'ws://100.64.0.1:8790/talk?token=tok');
  await act(async () => {
    emit({ type: 'listening', ms: 120 });
    emit({ type: 'words', n: 1, text: 'open the', final: false });
    await wait(300);
  });
  check('words appear in the box while they are being spoken', field().props.value === 'open the');
  check('while dictating, the mic is the stop button though the box has words in it',
    button('Stop dictating').length === 1 && button('Send').length === 0);
  const seen = [];
  await act(async () => {
    emit({ type: 'words', n: 1, text: 'Open the payment page.', final: true, ms: 410 });
    emit({ type: 'words', n: 2, text: 'and run', final: false });
  });
  for (let i = 0; i < 14; i++) {
    await act(async () => { await wait(50); });
    seen.push(field().props.value);
  }
  check('the final takes the preview’s place, and the next phrase’s preview follows it',
    field().props.value === 'Open the payment page. and run');
  check('…written a word at a time, not all at once',
    seen.filter((v, i) => i === 0 || v !== seen[i - 1]).length >= 3);
  await act(async () => { button('Stop dictating')[0].props.onPress(); });
  check('the stop tap ends this dictation, it does not hang it up',
    JSON.stringify(NATIVE.ended) === '[7]' && NATIVE.stopped.length === 0);
  await act(async () => {
    emit({ type: 'words', n: 2, text: 'And run the tests.', final: true, ms: 380 });
    emit({ type: 'ended', reason: 'done', numbers: {} });
    await wait(20);
  });
  check('the last words land after the stop, whole', field().props.value === 'Open the payment page. And run the tests.');
  check('…the box is the person’s again, to send', button('Send').length === 1 && button('Stop dictating').length === 0);
  check('nothing was said to be wrong', alerts.length === 0);
  await act(async () => root.unmount());

  // ── a computer without calls: the mic is the voice note it always was ─────
  NATIVE.started.length = 0;
  stand(false);
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  const record = button('Record a voice note');
  check('a computer without calls keeps the voice-note mic, with no hold on it',
    record.length === 1 && !record[0].props.onLongPress && button('Dictate').length === 0);
  await act(async () => { record[0].props.onPress(); await wait(10); });
  check('…and a tap on it starts no dictation', NATIVE.started.length === 0);
  await act(async () => root.unmount());

  // ── a build without dictation: the same ─────────────────────────────────
  NATIVE.available = false;
  stand(true);
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  check('a build without dictation keeps the voice-note mic too', button('Record a voice note').length === 1);
  await act(async () => root.unmount());
  root = null;
}

main().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) {
    console.log(`${ok ? '✓' : '✗'} ${name}`);
    if (!ok) failed++;
  }
  assert.equal(failed, 0, `${failed} failed`);
  console.log('ok — dictation on the chat screen');
  process.exit(0);
}).catch((e) => { console.error(e); process.exit(1); });
