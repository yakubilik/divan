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
 *  The box is locked while it dictates, and nothing heard leaves it alone; a
 *  message taken back from the outbox while it dictates stays, and the words
 *  go after it. A start given up while it opens (the screen left, the app
 *  backgrounded) stops the line it gets, but the microphone question, which
 *  only makes the app inactive, gives nothing up; a linked computer is asked
 *  for its port again on every return from the background and after a line
 *  that failed.
 *
 *  Run: node scripts/test-dictation-screen.cjs
 */
const assert = require('node:assert/strict');
const Module = require('node:module');

// The native module: what a phone has, and what it was asked. Installed
// before the screen is loaded, so the screen's own import is this one.
const NATIVE = { available: true, started: [], ended: [], stopped: [], urls: [], cues: null, listeners: [], gate: null, line: 7, port: 50001, opened: 0 };
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request.endsWith('/modules/talk')) {
    return {
      talkAvailable: true,
      get dictationAvailable() { return NATIVE.available; },
      onTalk: (fn) => { NATIVE.listeners.push(fn); return { remove() { NATIVE.listeners = NATIVE.listeners.filter((f) => f !== fn); } }; },
      startTalk: async (o) => { NATIVE.started.push(o); if (NATIVE.gate) await NATIVE.gate; return NATIVE.line; },
      stopTalk: async (l) => { NATIVE.stopped.push(l); },
      endDictation: (l) => { NATIVE.ended.push(l); },
      setDictationCues: (a, b) => { NATIVE.cues = [a, b]; },
      setTalkStartAllowed() {}, setTalkMuted() {}, setTalkSpeaker() {}, setTalkUrl: (u) => { NATIVE.urls.push(u); }, confirmTalk() {},
    };
  }
  if (request.endsWith('/modules/link')) {
    return { linkAvailable: true, openLink: async () => { NATIVE.opened++; return NATIVE.port; }, forgetLink: async () => {}, pairLink: async () => ({}) };
  }
  if (request.endsWith('/modules/drop-target')) return { useFileDrop: () => {} };
  return beneath.call(this, request, parent, main);
};

const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
RN.Image.resolveAssetSource = () => ({ uri: 'file:///bundle/sound.mp3' });
// The app's state, moved by the test: to the background and back.
const APP = { listeners: [] };
RN.AppState = {
  currentState: 'active',
  addEventListener: (_k, fn) => { APP.listeners.push(fn); return { remove() { APP.listeners = APP.listeners.filter((f) => f !== fn); } }; },
};
const appGoes = (s) => { RN.AppState.currentState = s; for (const f of [...APP.listeners]) f(s); };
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
function stand(talk, at = host) {
  R.words.real(); R.store.reset();
  R.store.set({ ...useStore.getState(), activeHostId: at.id, host: at, hosts: [at], ready: true, conn: 'online',
    accountsLoaded: true, hostInfo: { name: 'studio', talk, os: 'Darwin', transcription: true },
    chats: { chat: { id: 'chat', title: 'Refunds', status: 'idle', provider: 'claude', cwd: '/dummy', updated_at: 1 } },
    loadedChats: { chat: true }, events: { chat: [] }, peekChat: async () => {}, loadDivan: async () => {},
    uploadAttachment: async () => null,
  });
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const emit = (e) => { for (const f of NATIVE.listeners) f({ line: NATIVE.line, ...e }); };
const reset = () => { NATIVE.started.length = 0; NATIVE.ended.length = 0; NATIVE.stopped.length = 0; NATIVE.gate = null; };
function gate() { let open; NATIVE.gate = new Promise((r) => { open = r; }); return () => { NATIVE.gate = null; open(); }; }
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
  check('the box is locked while it dictates, so nothing typed is written over', field().props.editable === false);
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
  check('…and the box opens again for typing', field().props.editable !== false);

  // ── nothing heard: what the box holds stays as it is ──────────────────────
  reset();
  await act(async () => { field().props.onChangeText(''); });
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => { emit({ type: 'listening', ms: 90 }); await wait(10); });
  // Text the screen itself puts in the box meanwhile (nothing is typed: it is locked).
  await act(async () => { field().props.onChangeText('kept'); });
  await act(async () => { button('Stop dictating')[0].props.onPress(); emit({ type: 'ended', reason: 'done', numbers: {} }); await wait(20); });
  check('a dictation that heard nothing does not write over the box', field().props.value === 'kept');
  await act(async () => { field().props.onChangeText(''); });

  // ── the app goes to the background while the line is still opening ────────
  reset();
  let open = gate();
  NATIVE.line = 8;
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => { appGoes('background'); await wait(10); });
  check('backgrounded while it opens, the mic is a mic again', button('Dictate').length === 1);
  await act(async () => { open(); await wait(10); });
  check('…and the line it got afterwards is stopped, not left listening',
    JSON.stringify(NATIVE.stopped) === '[8]' && NATIVE.ended.length === 0);
  await act(async () => { emit({ type: 'listening', ms: 50 }); await wait(10); });
  check('…and its late events change nothing', button('Dictate').length === 1);
  await act(async () => { appGoes('active'); await wait(10); });

  // ── the microphone question on a first dictation ──────────────────────────
  // iOS asks inside the start, and asking makes the app inactive, not
  // backgrounded; after Allow it is active again and the line comes.
  reset();
  open = gate();
  NATIVE.line = 20;
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => { appGoes('inactive'); await wait(10); });
  check('the microphone question (the app inactive) does not give up a line that is opening',
    button('Stop dictating').length === 1 && NATIVE.stopped.length === 0);
  await act(async () => { appGoes('active'); await wait(10); });
  await act(async () => { open(); await wait(10); });
  await act(async () => {
    emit({ type: 'listening', ms: 1900 });
    emit({ type: 'words', n: 1, text: 'hello there', final: false });
    await wait(300);
  });
  check('…after Allow the line it gets is kept, and it listens and writes',
    NATIVE.stopped.length === 0 && NATIVE.ended.length === 0 && field().props.value === 'hello there');
  await act(async () => { appGoes('inactive'); await wait(10); });
  check('a line that is up still ends the moment the app is not in front',
    JSON.stringify(NATIVE.ended) === '[20]' && NATIVE.stopped.length === 0);
  await act(async () => {
    emit({ type: 'words', n: 1, text: 'Hello there.', final: true, ms: 300 });
    emit({ type: 'ended', reason: 'done', numbers: {} });
    await wait(20);
  });
  check('…with what it heard kept', field().props.value === 'Hello there.');
  await act(async () => { appGoes('active'); await wait(10); });
  await act(async () => { field().props.onChangeText(''); });

  // ── the stop tap while the line is still opening ───────────────────────────
  reset();
  open = gate();
  NATIVE.line = 9;
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => { button('Stop dictating')[0].props.onPress(); await wait(10); });
  await act(async () => { open(); await wait(10); });
  check('a stop tap while it opens ends the line the moment it has one', JSON.stringify(NATIVE.ended) === '[9]');
  await act(async () => { emit({ type: 'ended', reason: 'done', numbers: {} }); await wait(10); });
  await act(async () => root.unmount());

  // ── the screen is left while the line is still opening ─────────────────────
  reset();
  NATIVE.line = 10;
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  open = gate();
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => root.unmount());
  await act(async () => { open(); await wait(10); });
  check('a screen left while the line opened stops that line once it comes', JSON.stringify(NATIVE.stopped) === '[10]');

  // ── a linked computer whose port moves ─────────────────────────────────────
  reset();
  NATIVE.line = 11;
  const linked = { ...host, id: 'h2', host: '', port: 0, link: { fp: 'fp1', addrs: ['10.0.0.2:8790'] } };
  stand(true, linked);
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); await wait(10); });
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => { emit({ type: 'ended', reason: 'done', numbers: {} }); await wait(10); });
  const asked = NATIVE.opened;
  await act(async () => { appGoes('inactive'); appGoes('active'); await wait(10); });
  check('a prompt that only makes the app inactive does not ask the linked computer again', NATIVE.opened === asked);
  NATIVE.port = 50002;
  await act(async () => { appGoes('background'); appGoes('active'); await wait(10); });
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  check('a linked computer is dialled at the port it has after a return to the foreground',
    NATIVE.started[0]?.url === 'ws://127.0.0.1:50001/talk?token=tok' && NATIVE.started[1]?.url === 'ws://127.0.0.1:50002/talk?token=tok');
  // The port moves again with nobody leaving the app: the failed line asks anew.
  NATIVE.port = 50003;
  await act(async () => { emit({ type: 'ended', reason: 'lost', numbers: {} }); await wait(10); });
  check('…a line that was lost says so', alerts.length === 1);
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  check('…and the next one after it dials the port the computer has now',
    NATIVE.started[2]?.url === 'ws://127.0.0.1:50003/talk?token=tok');
  await act(async () => { emit({ type: 'ended', reason: 'done', numbers: {} }); await wait(10); });

  // ── the line breaks while they talk, and comes back ───────────────────────
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  NATIVE.port = 50004;
  await act(async () => {
    emit({ type: 'words', n: 1, text: 'Open the page.', final: true });
    emit({ type: 'phase', phase: 'reconnecting' });
    await wait(300);
  });
  check('a line that breaks is dialled again at the port the computer has now, and it still dictates',
    NATIVE.urls.at(-1) === 'ws://127.0.0.1:50004/talk?token=tok' && button('Stop dictating').length === 1 && alerts.length === 1);
  await act(async () => {
    emit({ type: 'words', n: 2, text: 'then the', final: false });
    emit({ type: 'ended', reason: 'timeout', numbers: {} });
    await wait(20);
  });
  check('one that never came back keeps what was heard, and says the end may be missing',
    field().props.value === 'Open the page. then the' && alerts.length === 2 && /last words/.test(JSON.stringify(alerts[1])));
  await act(async () => root.unmount());

  // ── a message taken back from the outbox while it dictates ────────────────
  reset();
  NATIVE.line = 21;
  stand(true);
  const lostMsg = { client_id: 'c1', host: 'h1', chat_id: 'chat', text: 'Ship the fix', attachments: [], at: 1, state: 'failed', error: 'refused' };
  R.store.set({ outbox: [lostMsg], discardSend: async () => lostMsg, retrySend: async () => {} });
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => { emit({ type: 'listening', ms: 80 }); await wait(10); });
  const said = alerts.length;
  const failedOut = root.root.findAll((n) => n.props.testID === 'out-failed' && typeof n.props.onPress === 'function');
  await act(async () => { failedOut[0].props.onPress(); });
  const discard = (alerts[said]?.[2] || []).find((b) => b.style === 'destructive');
  await act(async () => { discard.onPress(); await wait(10); });
  check('a message taken back from the outbox while it dictates lands in the box', field().props.value === 'Ship the fix');
  await act(async () => { emit({ type: 'words', n: 1, text: 'and the docs', final: false }); await wait(500); });
  check('…and the words heard go after it, not over it', field().props.value === 'Ship the fix and the docs');
  await act(async () => {
    button('Stop dictating')[0].props.onPress();
    emit({ type: 'words', n: 1, text: 'And the docs.', final: true, ms: 200 });
    emit({ type: 'ended', reason: 'done', numbers: {} });
    await wait(20);
  });
  check('…and it is still there when the dictation ends', field().props.value === 'Ship the fix And the docs.');
  await act(async () => root.unmount());
  NATIVE.line = 7;

  // ── a computer without calls: the mic is the voice note it always was ─────
  NATIVE.started.length = 0;
  stand(false);
  const audio = require('expo-audio'), recorder = audio.useAudioRecorder;
  audio.useAudioRecorder = () => ({ ...recorder(), uri: 'file:///note.m4a', currentTime: 7 });
  let uploaded, receive;
  const sentNotes = [];
  R.store.set({
    uploadAttachment: (...args) => { uploaded = args; return new Promise((resolve) => { receive = resolve; }); },
    send: async (...args) => { sentNotes.push(args); },
  });
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  const record = button('Record a voice note');
  check('a computer without calls keeps the voice-note mic, with no hold on it',
    record.length === 1 && !record[0].props.onLongPress && button('Dictate').length === 0);
  await act(async () => { record[0].props.onPress(); await wait(10); });
  check('…and a tap on it starts no dictation', NATIVE.started.length === 0);
  const confirm = root.root.findAll((n) => n.props.onPress && n.props.children?.props?.name === 'check')[0];
  await act(async () => { confirm.props.onPress(); });
  check('a recording requests an early receipt and waits for the file to arrive',
    uploaded[0] === 'chat' && uploaded[1] === 'file:///note.m4a' && uploaded[3] === true && !sentNotes.length);
  await act(async () => { field().props.onChangeText('The next message'); });
  await act(async () => { receive({ path: '/note.m4a', name: 'note.m4a', transcribing: true }); });
  const [id, body, [note]] = sentNotes[0];
  check('the receipt sends one playable note before its words are known and leaves the next draft ready',
    sentNotes.length === 1 && id === 'chat' && body === 'Voice message' && note.path === '/note.m4a'
    && note.duration === 7 && note.transcribing && note.use_transcript && !note.transcript
    && field().props.value === 'The next message' && button('Send').length > 0);
  await act(async () => root.unmount());
  audio.useAudioRecorder = recorder;

  // ── a build without dictation: the same ─────────────────────────────────
  NATIVE.available = false;
  stand(true);
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  check('a build without dictation keeps the voice-note mic too', button('Record a voice note').length === 1);
  await act(async () => root.unmount());

  // ── another screen is pushed over the chat: losing focus ends dictation ────
  const router = require('expo-router'), quiet = router.useFocusEffect;
  const Focus = React.createContext(true);
  router.useFocusEffect = (cb) => {
    const focused = React.useContext(Focus);
    React.useEffect(() => (focused ? cb() : undefined), [focused, cb]);
  };
  NATIVE.available = true;
  reset();
  NATIVE.line = 31;
  stand(true);
  await act(async () => { root = TR.create(h(Focus.Provider, { value: true }, h(Conversation, { id: 'chat' }))); });
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => {
    emit({ type: 'listening', ms: 60 });
    emit({ type: 'words', n: 1, text: 'check the', final: false });
    await wait(300);
  });
  await act(async () => { root.update(h(Focus.Provider, { value: false }, h(Conversation, { id: 'chat' }))); await wait(10); });
  check('pushing another screen over the mounted chat ends the dictation line',
    JSON.stringify(NATIVE.ended) === '[31]' && NATIVE.stopped.length === 0);
  await act(async () => {
    emit({ type: 'words', n: 1, text: 'Check the ticket.', final: true, ms: 240 });
    emit({ type: 'ended', reason: 'done', numbers: {} });
    await wait(20);
  });
  check('…keeps the final words in the box, and leaves the mic idle',
    field().props.value === 'Check the ticket.' && button('Stop dictating').length === 0);
  reset();
  NATIVE.line = 32;
  open = gate();
  await act(async () => {
    root.update(h(Focus.Provider, { value: true }, h(Conversation, { id: 'chat' })));
    await wait(10);
  });
  await act(async () => { field().props.onChangeText(''); });
  await act(async () => { button('Dictate')[0].props.onPress(); await wait(10); });
  await act(async () => { root.update(h(Focus.Provider, { value: false }, h(Conversation, { id: 'chat' }))); await wait(10); });
  await act(async () => { open(); await wait(10); });
  check('…and a start still opening when another screen is pushed frees the microphone once it resolves',
    JSON.stringify(NATIVE.stopped) === '[32]' && button('Dictate').length === 1);
  await act(async () => root.unmount());

  // ── the store is told which chat is in front, and when its screen is gone ──
  const told = [];
  router.useFocusEffect = (cb) => React.useEffect(() => cb(), [cb]);
  stand(false);
  R.store.set({ holdChat: (id) => { told.push(`open ${id}`); return () => told.push(`gone ${id}`); }, frontChat: (id) => told.push(`front ${id}`) });
  await act(async () => { root = TR.create(h(Conversation, { id: 'chat' })); });
  await act(async () => root.unmount());
  router.useFocusEffect = quiet;
  check('the chat screen says it is open, in front, and gone', told.join() === 'open chat,front chat,gone chat');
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
