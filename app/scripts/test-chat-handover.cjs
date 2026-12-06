/** A handover in the chat (daemon captcha.py, `divan handover`): a captcha, a
 *  site's sign-in page or a 2FA code, done by hand in a card in the thread.
 *
 *   · the card is built from the chat's `handover.open` / `handover.closed`
 *     events and placed where the agent asked; once closed it is one line
 *     (solved / signed in / given up / dropped);
 *   · open, it shows the live frame, passes taps and typing to the page with
 *     `handover.frame` / `handover.input`, and hides a password as it is typed;
 *   · while a finger is on the picture the chat list does not scroll;
 *   · the old bar over the chat is gone (no `captcha.list`, no banner);
 *   · a handover push opens the chat scrolled to the card, and a captcha push
 *     with no chat still opens the full screen.
 *
 *  Run: node scripts/test-chat-handover.cjs
 */
const Module = require('module');
const fs = require('fs');
const path = require('path');

// The native half of a call, which only a phone has (as test-agents).
const beneath = Module._load;
const root = path.join(__dirname, '..');
// The socket: every call the card makes is recorded, and a frame is answered.
const WS = { calls: [], frames: 0 };
const FRAME = { state: 'open', jpeg: 'AAAA', w: 480, h: 360, frame: 7, reason: 'login',
                focus: { x: 0.3, y: 0.4, w: 0.4, h: 0.08, secret: true } };
const client = {
  call: (type, data) => {
    WS.calls.push([type, data]);
    if (type === 'handover.frame' || type === 'captcha.frame') {
      WS.frames += 1;
      return Promise.resolve(WS.frames === 1 ? FRAME : { state: 'open', same: true, frame: 7 });
    }
    return Promise.resolve({ ok: true });
  },
  on: () => () => {},
};
Module._load = function load(request, parent, isMain) {
  if (request.endsWith('/modules/talk') || request === '../modules/talk') {
    return { talkAvailable: false, onTalk: () => ({ remove() {} }), startTalk: async () => 1, stopTalk: async () => {},
             setTalkMuted() {}, setTalkSpeaker() {}, setTalkUrl() {}, confirmTalk() {} };
  }
  if (request.startsWith('.') && parent && path.resolve(path.dirname(parent.filename), request) === path.join(root, 'src/ws')) {
    // The real store (for buildTimeline) subscribes to more than this; every
    // other method answers nothing.
    return { client: new Proxy(client, { get: (t, k) => (k in t ? t[k] : () => () => {}) }) };
  }
  return beneath.call(this, request, parent, isMain);
};

const { R, scrolls } = require('./render-chat.cjs');
const C = require('../src/compose.ts');
const roster = require('../src/roster.ts');
const P = require('../src/tap.ts');
const RN = require('react-native');
// What a phone has and the stand-ins lack: the pixel ratio's size helper and
// the success buzz.
RN.PixelRatio.getPixelSizeForLayoutSize ??= (n) => n * 3;
const HAPTICS = require('expo-haptics');
HAPTICS.notificationAsync ??= () => Promise.resolve();
HAPTICS.NotificationFeedbackType ??= { Success: 'success' };

const h = R.React.createElement;
const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.requestAnimationFrame ??= (fn) => setTimeout(() => fn(Date.now()), 0);
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}
const flush = async () => { await act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0)); }); };

const Conversation = require(path.join(root, 'app/chat/[id].tsx')).Conversation;
const { HandoverCard, closedLine } = require(path.join(root, 'src/components/handover.tsx'));
const buildTimeline = require(path.join(root, 'src/store.ts')).buildTimeline;

const NOW = Math.floor(Date.now() / 1000);
const CHAT = (id, title) => ({ id, group_id: null, title, provider: 'claude', model: 'opus', effort: 'high',
  perm_mode: 'default', cwd: '/r/shop', provider_session_id: 's', account_id: null, status: 'running',
  last_preview: 'ok', max_turns: null, max_budget_usd: null, total_cost_usd: 0, pinned: 0, archived: 0,
  created_at: NOW - 86400, updated_at: NOW - 60, project_id: null, seen_at: null, owner: 'Yakup' });
const ev = (seq, event, data) => ({ event, chat_id: 'c1', seq, ts: NOW - 900 + seq * 10, data });
const EVENTS = [
  ev(1, 'message.user', { text: 'Order the usual from the shop.' }),
  ev(2, 'message.assistant', { text: 'The shop wants a captcha first.' }),
  ev(3, 'handover.open', { handover_id: 'hc', reason: 'captcha', url: 'https://shop.example/check', title: 'Check', deadline: NOW + 600 }),
  ev(4, 'handover.closed', { handover_id: 'hc', reason: 'captcha', state: 'done' }),
  ev(5, 'message.assistant', { text: 'Now it wants me signed in.' }),
  ev(6, 'handover.open', { handover_id: 'hl', reason: 'login', url: 'https://shop.example/login', title: 'Sign in', deadline: NOW + 600 }),
  ...Array.from({ length: 10 }, (_, i) => ev(7 + i, 'message.assistant', { text: `Later line ${i}` })),
];

function stand(events = EVENTS) {
  R.store.reset();
  R.params.reset();
  R.nav.reset();
  R.menus.reset();
  scrolls.reset();
  WS.calls = [];
  WS.frames = 0;
  R.store.set({
    hosts: [{ id: 'h1', name: 'navi-mac', host: '100.64.0.1', port: 8765 }],
    ready: true, locked: false, authAvailable: true, activeHostId: 'h1', host: { id: 'h1', name: 'navi-mac', token: 't' }, conn: 'online',
    divan: {}, loadDivan() {}, ustabasi: null, ustabasiOld: false, loadUstabasi() {},
    chats: { c1: CHAT('c1', 'Shopping') }, events: { c1: events },
    agentActivity: {}, live: {}, thinking: {}, progress: {}, busy: { c1: true }, loadedChats: { c1: true },
    limits: {}, groups: [], people: { names: ['Yakup'], me: 'Yakup' }, showArchived: false, chatsLoaded: true, switching: false,
    prefs: { chatView: 'flat', voiceIds: {} },
    hostInfo: { name: 'navi-mac', talk: false, os: 'Darwin', os_version: '25', daemon_version: '1', versions: { claude: '1' },
      roots: ['/r'], uptime_s: 1, active_sessions: 1, transcription: true },
    catalog: { claude: { models: [{ id: 'opus', label: 'Opus 5', hint: '' }], efforts: ['high'], perm_modes: ['default'] } },
    defaults: { provider: 'claude', model: 'opus', effort: 'high', perm_mode: 'default', cwd: '/r/shop',
      byProvider: { claude: { model: 'opus', effort: 'high', perm_mode: 'default', account_id: '' } } },
    accounts: [{ id: 'default-claude', provider: 'claude', label: 'own', logged_in: true, is_default: true, detail: '' }],
    accountsLoaded: true, loadAccounts: async () => {}, projects: [], pool: null, device: null, updateStatus: null,
    openChat: async () => {}, settleLive() {}, refresh: async () => {}, loadProjects: async () => {},
    send: async () => {}, interrupt: async () => {}, respond: async () => {}, uploadAttachment: async () => null,
    updateChat: async () => {}, deleteChat: async () => {}, setShowArchived() {}, setPrefs: async () => {},
    switchHost: async () => {}, createChat: async () => ({ id: 'n1' }), listAgents: async () => [],
    compose: { ...C.NO_DRAFT, picks: {} }, setCompose() {}, drafts: {}, setDraft() {},
    residents: [], looks: null, loadResidents: async () => {},
  });
}

const strings = (node, out = []) => {
  if (node == null) return out;
  if (typeof node === 'string') { out.push(node); return out; }
  if (Array.isArray(node)) { node.forEach((n) => strings(n, out)); return out; }
  (node.children ?? []).forEach((n) => strings(n, out));
  return out;
};
const byLabel = (tree, label) => tree.root.findAll((n) => n.props?.accessibilityLabel === label && typeof n.props.onPress === 'function');
const list = (tree) => tree.root.find((n) => n.type?.render?.name === 'FlatList' || n.type?.displayName === 'FlatList'
  || (n.props && 'inverted' in n.props && 'renderItem' in n.props));

const checks = [];
const ready = (async () => {
  R.words.real();
  const T = require(path.join(root, 'src/i18n.ts')).t;

  // ── 1 · the timeline ─────────────────────────────────────────────────────
  {
    const items = buildTimeline(EVENTS);
    const cards = items.filter((i) => i.kind === 'handover');
    checks.push(['timeline: each handover.open is a card where it happened, and handover.closed closes that one',
      cards.length === 2 && cards[0].key === 'ho3' && cards[0].closed === 'done' && cards[1].key === 'ho6' && cards[1].closed === null
      && items.findIndex((i) => i.key === 'ho3') < items.findIndex((i) => i.key === 'ho6')]);
    const dropped = buildTimeline([...EVENTS, ev(40, 'handover.closed', { handover_id: 'hl', reason: 'login', state: 'dropped' })]);
    checks.push(['timeline: a handover a restart dropped is closed as dropped',
      dropped.find((i) => i.key === 'ho6')?.closed === 'dropped']);
    checks.push(['closed: done reads solved / signed in / code entered by kind; cancelled, timeout and dropped say so',
      T(closedLine('captcha', 'done').key) === 'Captcha solved' && T(closedLine('login', 'done').key) === 'Signed in'
      && T(closedLine('code', 'done').key) === 'Code entered' && T(closedLine('login', 'cancelled').key) === 'Given up'
      && T(closedLine('code', 'timeout').key) === 'Nobody came in time' && closedLine('login', 'dropped').key === 'hoDropped']);
  }

  // ── 2 · the chat draws the cards, and no bar ─────────────────────────────
  {
    stand();
    const page = R.render('dark', h(Conversation, { id: 'c1' }));
    checks.push(['chat: an open login handover is a card in the thread, with its title, its site and a field to type in',
      page.includes(T('hoLogin').toUpperCase()) && page.includes('shop.example')
      && page.includes(`data-placeholder="${T('capType')}"`) && page.includes(T('hoTab')) && page.includes(T('hoExpand'))]);
    checks.push(['chat: a closed one is a single line saying how it ended',
      page.includes('Captcha solved') && !page.includes(T('hoCaptcha').toUpperCase())]);
    checks.push(['chat: a turn waiting on a handover does not also say it is working',
      !page.includes(T('wsStarting')) && !page.includes(T('wsWorking'))]);
    const src = fs.readFileSync(path.join(root, 'app/chat/[id].tsx'), 'utf8');
    checks.push(['chat: the old captcha bar over the chat is gone (no captcha.list, no banner, no capBanner)',
      !src.includes("'captcha.list'") && !src.includes('capBanner') && !page.includes('A captcha is waiting for you')
      && !fs.readFileSync(path.join(root, 'src/i18n.ts'), 'utf8').includes('capBanner')]);
  }

  // ── 3 · live: frames, typing, a finger holding the list ──────────────────
  {
    stand();
    let tree;
    await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id: 'c1' }))); });
    await flush();
    const card = () => tree.root.findAll((n) => n.type === HandoverCard && n.props.id === 'hl')[0];
    // The card's width is learnt from its layout.
    await act(async () => {
      for (const n of card().findAll((x) => typeof x.props?.onLayout === 'function' && x.props.style?.minHeight === 120)) {
        n.props.onLayout({ nativeEvent: { layout: { x: 0, y: 0, width: 340, height: 200 } } });
      }
    });
    await flush();
    await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
    const asked = WS.calls.filter(([t, d]) => t === 'handover.frame' && d.id === 'hl');
    const pics = card().findAll((n) => typeof n.props?.source?.uri === 'string').map((n) => n.props.source.uri);
    checks.push([`live: the open card asks handover.frame for its own handover only and draws the picture (${asked.length} asks)`,
      asked.length >= 1 && !WS.calls.some(([t, d]) => t.endsWith('.frame') && d.id === 'hc')
      && pics.includes('data:image/jpeg;base64,AAAA')]);
    const field = card().findAll((n) => typeof n.props?.onChangeText === 'function' && n.props.maxLength)[0];
    checks.push(['live: a password field focused on the page makes the card\'s field secure, autofill-able and long enough for a paste',
      field.props.secureTextEntry === true && field.props.textContentType === 'password' && field.props.maxLength >= 1000
      && field.props.placeholder === T('hoPassword')]);
    await act(async () => { field.props.onChangeText('hunter2-long-password'); });
    const fieldNow = card().findAll((n) => typeof n.props?.onChangeText === 'function' && n.props.maxLength)[0];
    await act(async () => { fieldNow.props.onSubmitEditing(); });
    await act(async () => { byLabel({ root: card() }, T('hoTab'))[0].props.onPress(); });
    const inputs = WS.calls.filter(([t]) => t === 'handover.input');
    checks.push(['live: what is typed in the card goes to the page as text on the frame it was typed over, and Tab as a key',
      inputs.length === 2 && inputs[0][1].id === 'hl' && inputs[0][1].frame === 7
      && JSON.stringify(inputs[0][1].actions) === JSON.stringify([{ type: 'text', text: 'hunter2-long-password' }])
      && inputs[1][1].actions[0].key === 'Tab']);
    const after = card().findAll((n) => typeof n.props?.onChangeText === 'function' && n.props.maxLength)[0];
    checks.push(['live: the field is emptied once sent', after.props.value === '']);

    // A finger on the picture: the list stops scrolling until it lifts.
    const pic = card().findAll((n) => typeof n.props?.onTouchStart === 'function')[0];
    const before = list(tree).props.scrollEnabled;
    await act(async () => { pic.props.onTouchStart({}); });
    const holding = list(tree).props.scrollEnabled;
    await act(async () => { card().findAll((n) => typeof n.props?.onTouchEnd === 'function')[0].props.onTouchEnd({}); });
    const lifted = list(tree).props.scrollEnabled;
    checks.push([`hold: while a finger is on the card the chat list does not scroll (${before} → ${holding} → ${lifted})`,
      before === true && holding === false && lifted === true]);

    R.nav.reset();
    await act(async () => { byLabel({ root: card() }, T('hoExpand'))[0].props.onPress(); });
    const went = R.nav.pushed()[0];
    checks.push(['expand: Full screen opens the same handover on the full-screen route, with its kind',
      went?.pathname === '/captcha' && went.params.id === 'hl' && went.params.reason === 'login' && went.params.rpc === 'handover']);

    await act(async () => { byLabel({ root: card() }, T('capDone'))[0].props.onPress(); });
    await flush();
    const finished = WS.calls.find(([t]) => t === 'handover.finish');
    const words = strings(tree.toJSON()).join(' ');
    checks.push(['done: Done tells the computer and the card collapses to one line at once',
      finished?.[1].id === 'hl' && finished[1].cancel === false && words.includes('Signed in')]);
    await act(async () => { tree.unmount(); });
  }

  // ── 4 · a push opens the chat at the card ────────────────────────────────
  {
    const tap = P.tapFromPush({ kind: 'handover', handover_id: 'hl', reason: 'login', chat_id: 'c1', device_id: 'd1' });
    const route = P.routeForTap(tap);
    checks.push([`push: a handover push opens its chat at the card (${route.join(' ')})`,
      route.length === 1 && route[0] === '/chat/c1?at=handover%3Ahl']);
    checks.push(['push: a captcha with no chat (the computer\'s own sign-in) still opens the full screen',
      P.routeForTap(P.tapFromPush({ kind: 'captcha', captcha_id: 'ab12' })).join(' ') === '/captcha?id=ab12']);
    const items = buildTimeline(EVENTS);
    checks.push(['push: the chat\'s place for it is that card',
      roster.anchorKey(items, 'handover:hl') === 'ho6' && roster.anchorKey(items, 'handover:nope') === null]);
    stand();
    let tree;
    await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id: 'c1', at: 'handover:hl' }))); });
    await flush();
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
    const went = scrolls.all();
    checks.push([`push: opened at handover:hl, the chat is scrolled to the card, not left at the bottom (${JSON.stringify(went)})`,
      went.length === 1 && went[0].key === 'ho6' && went[0].index > 0]);
    await act(async () => { tree.unmount(); });
  }
})();

module.exports = { ready, checks, stand, FRAME, HandoverCard };

if (require.main === module) {
  ready.then(() => {
    let bad = 0;
    for (const [what, ok] of checks) { if (!ok) bad++; console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${what}`); }
    console.log(bad ? `\n${bad} of ${checks.length} failed` : `\nall ${checks.length} passed`);
    process.exit(bad ? 1 : 0);
  }, (e) => { console.error(e); process.exit(1); });
}
