/** The call screen's mute and loudspeaker state across startup and redials
 *  (app/talk.tsx), with the native module replaced by a stand-in.
 *
 *  Tapping Mute or Speaker while the call is still resolving the computer's
 *  address or asking for the microphone carries that choice into the new line,
 *  and tapping Call again after an ended call starts the next line with the
 *  mute and speaker state shown on the controls.
 *
 *  Run: node scripts/test-talk-screen.cjs
 */
const assert = require('node:assert/strict');
const Module = require('node:module');

const NATIVE = {
  started: [], muted: [], speaker: [], stopped: [], listeners: [],
  gate: null, line: 0,
};
const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (request.endsWith('/modules/talk')) {
    const React = require('react');
    return {
      talkAvailable: true,
      talkRingAvailable: false,
      TalkRing: null,
      TalkControls: (props) => React.createElement('div', { 'data-controls': true, ...props }),
      onTalk: (fn) => {
        NATIVE.listeners.push(fn);
        return { remove() { NATIVE.listeners = NATIVE.listeners.filter((f) => f !== fn); } };
      },
      startTalk: async (o) => {
        NATIVE.started.push(o);
        if (NATIVE.gate) await NATIVE.gate;
        return ++NATIVE.line;
      },
      stopTalk: async (l) => { NATIVE.stopped.push(l); },
      setTalkStartAllowed() {},
      setTalkMuted: (on) => { NATIVE.muted.push(on); },
      setTalkSpeaker: (on) => { NATIVE.speaker.push(on); },
      setTalkUrl() {},
      confirmTalk() {},
    };
  }
  if (request.endsWith('/modules/link')) {
    return { linkAvailable: true, openLink: async () => 50001, forgetLink: async () => {}, pairLink: async () => ({}) };
  }
  return beneath.call(this, request, parent, main);
};

const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
RN.AppState = { currentState: 'active', addEventListener: () => ({ remove() {} }) };
const { useStore } = require('../src/store');
if (!useStore.subscribe) useStore.subscribe = () => () => {};
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const Talk = require('../app/talk.tsx').default;
const host = { id: 'h1', name: 'studio', token: 'tok', host: '100.64.0.1', port: 8790 };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
function gate() { let open; NATIVE.gate = new Promise((r) => { open = r; }); return () => { NATIVE.gate = null; open(); }; }
const emit = (e) => { for (const f of [...NATIVE.listeners]) f({ line: NATIVE.line, ...e }); };

async function main() {
  R.words.real();
  R.store.reset();
  R.store.set({
    ...useStore.getState(), activeHostId: host.id, host, hosts: [host], ready: true, locked: false,
    conn: 'online', hostInfo: { name: 'studio', talk: true, os: 'Darwin' }, chats: {},
  });

  let open = gate();
  let root;
  await act(async () => { root = TR.create(h(Talk)); await wait(10); });

  const controls = () => root.root.findAll((n) => n.props['data-controls'])[0];
  assert(controls(), 'controls are drawn while connecting');
  assert.equal(controls().props.muted, false);
  assert.equal(controls().props.speakerOn, true);

  // Tapped while `startTalk` is still waiting on the microphone prompt.
  await act(async () => {
    controls().props.onMute();
    controls().props.onSpeaker();
  });
  assert.equal(controls().props.muted, true);
  assert.equal(controls().props.speakerOn, false);

  await act(async () => { open(); await wait(10); });
  assert.equal(NATIVE.started.length, 1);
  assert.equal(NATIVE.started[0].muted, false, 'start was called before the tap');
  assert.equal(NATIVE.muted.at(-1), true, 'current mute state is re-applied once startTalk resolves');
  assert.equal(NATIVE.speaker.at(-1), false, 'current speaker state is re-applied once startTalk resolves');

  // The call ends, and the caller taps "Call again" while still muted with speaker off.
  await act(async () => {
    emit({ type: 'ended', reason: 'lost', numbers: { turns: 0, msMedian: null, msP90: null, msLast: null, underrunsMs: 0, reconnects: 1, rttMs: null, codec: 'opus', seconds: 4 } });
    await wait(10);
  });
  const again = root.root.findAll((n) => typeof n.props.onPress === 'function' && n.props.label === 'Call again')[0];
  assert(again, 'Call again button is shown');

  await act(async () => { again.props.onPress(); await wait(20); });
  assert.equal(NATIVE.started.length, 2, 'second call started');
  assert.equal(NATIVE.started[1].muted, true, 'Call again passes muted=true matching the button on screen');
  assert.equal(NATIVE.started[1].speaker, false, 'Call again passes speaker=false matching the button on screen');
  assert.equal(controls().props.muted, true);
  assert.equal(controls().props.speakerOn, false);

  await act(async () => { root.unmount(); });
  console.log('ok — call screen mute and speaker choices hold across connecting taps and redials');
}

main().catch((e) => { console.error(e); process.exit(1); });
