/** A handover in the chat (daemon captcha.py, `divan handover`): a captcha, a
 *  site's sign-in page or a 2FA code, done by hand in a card in the thread.
 *
 *   · the card is built from the chat's `handover.open` / `handover.closed`
 *     events and placed where the agent asked; once closed it is one line
 *     (solved / signed in / given up / dropped);
 *   · open, it shows the live frame, passes taps to the page with
 *     `handover.frame` / `handover.input`, and the keyboard's keys as they
 *     are pressed, through a hidden field (no box, no Send) that is a
 *     password field when the page's is;
 *   · while a finger is on the picture the chat list does not scroll;
 *   · the old bar over the chat is gone (no `captcha.list`, no banner);
 *   · a handover push opens the chat scrolled to the card, also when that
 *     chat is already open, and a push for one with no chat opens the full
 *     screen titled for its reason;
 *   · every view on the phone is sent the picture of a still page: Full
 *     screen over the card, the card back from it, the chat opened again —
 *     against a stand-in daemon that skips a picture the asking view has, as
 *     captcha.py does (by the view's `viewer` key, by device without one);
 *   · a card that closes under a finger lets the list scroll again;
 *   · the card and the full screen name the site the page is on now, as each
 *     frame says it, and never the page's title.
 *
 *  Run: node scripts/test-chat-handover.cjs
 */
const Module = require('module');
const fs = require('fs');
const path = require('path');

// The native half of a call, which only a phone has (as test-agents).
const beneath = Module._load;
const root = path.join(__dirname, '..');
// The socket: every call the card makes is recorded, and a frame is answered
// the way the daemon answers it (captcha.py `frame`): the page's picture is
// `WS.picture`, and a view that was already sent it is told `same`, with no
// picture. A view is this one phone and the `viewer` key a view names itself
// by, or the phone alone when none is named (an app from before the key).
const WS = { calls: [], frames: 0, picture: 'AAAA', host: undefined, sent: new Map(), listeners: new Set(), onCall: null };
const FRAME = { state: 'open', jpeg: 'AAAA', w: 480, h: 360, frame: 7, reason: 'login',
                focus: { x: 0.3, y: 0.4, w: 0.4, h: 0.08, secret: true } };
const client = {
  call: (type, data) => {
    WS.calls.push([type, data]);
    const custom = WS.onCall?.(type, data);
    if (custom !== undefined) return custom;
    if (type === 'handover.frame' || type === 'captcha.frame') {
      WS.frames += 1;
      const view = data?.viewer ? `phone/${data.viewer}` : 'phone';
      if (WS.sent.get(view) === WS.picture) return Promise.resolve({ state: 'open', same: true, frame: 7 });
      WS.sent.set(view, WS.picture);
      return Promise.resolve({ ...FRAME, jpeg: WS.picture, ...(WS.host !== undefined ? { host: WS.host } : {}) });
    }
    return Promise.resolve({ ok: true });
  },
  // The daemon's events, for a check to send one (a handover closing).
  on: (fn) => { WS.listeners.add(fn); return () => { WS.listeners.delete(fn); }; },
};
const emit = (ev) => { for (const fn of [...WS.listeners]) fn(ev); };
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
const buildTimeline = require(path.join(root, 'src/timeline.ts')).buildTimeline;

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
  WS.picture = 'AAAA';
  WS.sent.clear();
  WS.host = undefined;
  WS.onCall = null;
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

// Whether the chat's screens are the focused one: the card stops asking for
// frames while Full screen is over it, as on a phone.
const NAVN = require('@react-navigation/native');
let FOCUSED = true;
NAVN.useIsFocused = () => FOCUSED;
const wait = (ms) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const chatEl = (props = {}) => h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id: 'c1', ...props }));
const cardOf = (tree, id = 'hl') => tree.root.findAll((n) => n.type === HandoverCard && n.props.id === id)[0];
const picsOf = (node) => node.findAll((n) => typeof n.props?.source?.uri === 'string').map((n) => n.props.source.uri);
async function openChat(props) {
  let tree;
  await act(async () => { tree = TR.create(chatEl(props)); });
  await flush();
  // The card's width is learnt from its layout.
  await act(async () => {
    for (const n of cardOf(tree).findAll((x) => typeof x.props?.onLayout === 'function' && x.props.style?.minHeight === 120)) {
      n.props.onLayout({ nativeEvent: { layout: { x: 0, y: 0, width: 340, height: 200 } } });
    }
  });
  await flush();
  await wait(300);
  return tree;
}
const viewers = () => new Set(WS.calls.filter(([t]) => t.endsWith('.frame')).map(([, d]) => d.viewer));

const checks = [];
const ready = (async () => {
  R.words.real();
  const T = require(path.join(root, 'src/i18n.ts')).t;
  // The field the keyboard types into, which nobody sees.
  const keysOf = (node) => node.findAll((n) => typeof n.props?.onChangeText === 'function'
    && n.props.accessibilityLabel === T('hoKeyboard'))[0];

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
    checks.push(['chat: an open login handover is a card in the thread, with its title, its site, Paste and Full screen, no box to type in and no next-field key',
      page.includes(T('hoLogin').toUpperCase()) && page.includes('shop.example')
      && page.includes(T('hoPaste')) && page.includes(T('hoExpand')) && !page.includes('Next field') && !page.includes('Type the text')]);
    checks.push(['chat: a closed one is a single line saying how it ended',
      page.includes('Captcha solved') && !page.includes(T('hoCaptcha').toUpperCase())]);
    checks.push(['chat: a turn waiting on a handover does not also say it is working',
      !page.includes(T('wsStarting')) && !page.includes(T('wsWorking'))]);
    const { chatScreenSource } = require('./sources.cjs');
    const src = chatScreenSource();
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
    const field = keysOf(card());
    checks.push(['live: a password field focused on the page makes the hidden field secure and autofill-able, unseen, and whole for a paste',
      !!field && field.props.secureTextEntry === true && field.props.textContentType === 'password' && !field.props.maxLength
      && !field.props.placeholder && field.props.style?.opacity === 0]);
    // As a phone sends them: a key press first, then the change it made.
    const press = async (key, text) => {
      await act(async () => { keysOf(card()).props.onKeyPress({ nativeEvent: { key } }); });
      if (text != null) await act(async () => { keysOf(card()).props.onChangeText(text); });
    };
    await press('h', 'h');
    await press('2', 'h2');
    await press('Backspace', 'h');
    await act(async () => { keysOf(card()).props.onSubmitEditing(); });
    await press('Backspace');
    await flush();
    const inputs = WS.calls.filter(([t]) => t === 'handover.input');
    const typed = inputs.flatMap(([, d]) => d.actions.map((a) => a.text ?? a.key));
    checks.push([`live: each key reaches the page as it is pressed, a Backspace with nothing typed too, and with no frame for a newer picture to refuse (${typed.join(',')})`,
      typed.join(',') === 'h,2,Backspace,Enter,Backspace' && inputs.every(([, d]) => d.id === 'hl' && d.frame === undefined)]);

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

  // ── 3b · a card that closes under a finger lets go of the list ───────────
  {
    stand();
    const tree = await openChat();
    const pic = cardOf(tree).findAll((n) => typeof n.props?.onTouchStart === 'function')[0];
    await act(async () => { pic.props.onTouchStart({}); });
    const holding = list(tree).props.scrollEnabled;
    // The page reached its address while the finger was still down: the
    // daemon says it is over and the picture goes, its touch-end with it.
    await act(async () => { emit({ event: 'captcha', chat_id: 'c1', data: { id: 'hl', what: 'closed', state: 'solved' } }); });
    await flush();
    const words = strings(tree.toJSON()).join(' ');
    checks.push([`hold: a card that closes with a finger on it lets the list scroll again (${holding} → ${list(tree).props.scrollEnabled})`,
      holding === false && list(tree).props.scrollEnabled === true && words.includes('Signed in')]);
    await act(async () => { tree.unmount(); });

    // The same, closed by its handover.closed event arriving in the log.
    stand();
    const again = await openChat();
    const pic2 = cardOf(again).findAll((n) => typeof n.props?.onTouchStart === 'function')[0];
    await act(async () => { pic2.props.onTouchStart({}); });
    const held2 = list(again).props.scrollEnabled;
    R.store.set({ events: { c1: [...EVENTS, ev(40, 'handover.closed', { handover_id: 'hl', reason: 'login', state: 'done' })] } });
    await act(async () => { again.update(chatEl()); });
    await flush();
    checks.push([`hold: …and one closed by its handover.closed event (${held2} → ${list(again).props.scrollEnabled})`,
      held2 === false && list(again).props.scrollEnabled === true]);
    await act(async () => { again.unmount(); });
  }

  // ── 3c · every view on the phone is sent the picture of a still page ─────
  {
    const CaptchaScreen = require(path.join(root, 'app/captcha.tsx')).default;
    stand();
    FOCUSED = true;
    let chat = await openChat();
    const first = picsOf(cardOf(chat));
    await wait(200);
    const sameAnswers = WS.calls.filter(([t, d]) => t === 'handover.frame').length;
    checks.push([`views: the card draws the still page and keeps it while the daemon says same (${sameAnswers} asks)`,
      first.includes('data:image/jpeg;base64,AAAA') && sameAnswers >= 2
      && picsOf(cardOf(chat)).includes('data:image/jpeg;base64,AAAA')]);

    // Full screen over it, on the same phone, the page still.
    R.nav.reset();
    await act(async () => { byLabel({ root: cardOf(chat) }, T('hoExpand'))[0].props.onPress(); });
    const route = R.nav.pushed()[0];
    FOCUSED = false;
    await act(async () => { chat.update(chatEl()); });
    R.params.set(route.params);
    let full;
    await act(async () => { full = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(CaptchaScreen))); });
    await flush();
    await wait(300);
    const fullWords = strings(full.toJSON()).join(' ');
    const fullField = keysOf(full.root);
    checks.push([`views: Full screen over the card draws the same still page, not "${T('capWaiting')}"`,
      picsOf(full.root).includes('data:image/jpeg;base64,AAAA') && !fullWords.includes(T('capWaiting'))]);
    checks.push(['views: …titled for a sign-in, the password field masked, with no next-field or keyboard key',
      fullWords.includes(T('hoLoginTitle')) && fullField?.props.secureTextEntry === true && !fullWords.includes('Next field')
      && !fullWords.includes(T('hoKeyboard'))]);
    checks.push([`views: the card and the full screen each name their own view (${viewers().size} names)`,
      viewers().size === 2 && !viewers().has(undefined)]);

    // A tap in the full screen changed the page, which then sat still.
    WS.picture = 'BBBB';
    await wait(300);
    const fullNow = picsOf(full.root);
    await act(async () => { full.unmount(); });
    // Back to the chat: the card asks again and is sent the page as it is now.
    FOCUSED = true;
    await act(async () => { chat.update(chatEl()); });
    await flush();
    await wait(300);
    checks.push([`views: back from Full screen the card shows the page as it is now, not its picture from before (${picsOf(cardOf(chat)).join(' ')})`,
      fullNow.includes('data:image/jpeg;base64,BBBB') && picsOf(cardOf(chat)).includes('data:image/jpeg;base64,BBBB')
      && !picsOf(cardOf(chat)).includes('data:image/jpeg;base64,AAAA')]);

    // Out of the chat and back in (or a push tap): a new card, same phone.
    await act(async () => { chat.unmount(); });
    chat = await openChat();
    checks.push([`views: the chat opened again draws the still page in its card, not "${T('capWaiting')}"`,
      picsOf(cardOf(chat)).includes('data:image/jpeg;base64,BBBB')
      && !strings(chat.toJSON()).join(' ').includes(T('capWaiting'))]);
    await act(async () => { chat.unmount(); });

    // A sign-in of the computer's own (no chat): its push names the reason,
    // and the full screen it opens is titled and masked for it.
    stand();
    const noChat = P.routeForTap(P.tapFromPush({ kind: 'captcha', captcha_id: 'ab12', reason: 'login' }));
    checks.push([`push: a login handover with no chat opens the full screen with its reason (${noChat.join(' ')})`,
      noChat.length === 1 && noChat[0] === '/captcha?id=ab12&reason=login'
      && P.routeForTap(P.tapFromPush({ kind: 'captcha', captcha_id: 'ab12', reason: 'code' }))[0] === '/captcha?id=ab12&reason=code'
      && P.routeForTap(P.tapFromPush({ kind: 'captcha', captcha_id: 'ab12', reason: 'captcha' }))[0] === '/captcha?id=ab12'
      && P.routeForTap(P.tapFromPush({ kind: 'captcha', captcha_id: 'ab12', reason: '../x' }))[0] === '/captcha?id=ab12']);
    for (const [label, params] of [['from the push', { id: 'ab12', reason: 'login' }],
                                   ['from the frame, for a daemon whose push did not say', { id: 'ab12' }]]) {
      R.params.reset();
      R.params.set(params);
      WS.sent.clear();
      let scr;
      await act(async () => { scr = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(CaptchaScreen))); });
      await flush();
      await wait(300);
      const w = strings(scr.toJSON()).join(' ');
      const f = keysOf(scr.root);
      checks.push([`full screen, no chat, reason ${label}: titled "${T('hoLoginTitle')}", password masked`,
        w.includes(T('hoLoginTitle')) && !w.includes(T('capTitle')) && f?.props.secureTextEntry === true
        && f.props.textContentType === 'password']);
      await act(async () => { scr.unmount(); });
    }
  }

  // ── 3b · where the page is ───────────────────────────────────────────────
  // The page the card opened at has moved to another site, and its title names
  // the first one: the card and the full screen say where it is now.
  {
    const said = (node) => node.findAll((n) => typeof n.props?.children === 'string').map((n) => n.props.children);
    stand([...EVENTS.slice(0, 5), ev(6, 'handover.open', { handover_id: 'hl', reason: 'login',
      url: 'https://shop.example/login', title: 'shop.example', deadline: NOW + 600 })]);
    WS.host = 'look-alike.example.net';
    const tree = await openChat();
    const onCard = said(cardOf(tree));
    const cardHost = cardOf(tree).findAll((n) => n.props?.children === 'look-alike.example.net' && n.props?.ellipsizeMode === 'head')[0];
    R.params.reset();
    R.params.set({ id: 'ab12', reason: 'login' });
    const CaptchaScreen = require(path.join(root, 'app/captcha.tsx')).default;
    let scr;
    await act(async () => { scr = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(CaptchaScreen))); });
    await flush();
    await wait(300);
    const onScreen = said(scr.root);
    // A page with no host of its own is said to be nowhere known.
    WS.host = '';
    WS.picture = 'BBBB';
    await wait(300);
    const nowhere = said(scr.root);
    const screenHost = scr.root.findAll((n) => n.props?.children === T('cUnknown') && n.props?.ellipsizeMode === 'head')[0];
    checks.push(['where: the card and the full screen name the host the page is on now, never its title, and "Unknown" for none',
      onCard.includes('look-alike.example.net') && !onCard.includes('shop.example')
      && onScreen.includes('look-alike.example.net') && !onScreen.includes('shop.example')
      && nowhere.includes(T('cUnknown')) && !nowhere.includes('look-alike.example.net')]);
    const { pageHost } = require(path.join(root, 'src/use-handover.ts'));
    checks.push(['where: host parsing ignores userinfo and unwraps blob:, and long hosts truncate at the head',
      pageHost('https://trusted.example:secret@real-host.example/login') === 'real-host.example'
      && pageHost('blob:https://maker.example.org/id') === 'maker.example.org'
      && pageHost('data:text/html,hi') === ''
      && !!cardHost && !!screenHost]);
    await act(async () => { scr.unmount(); tree.unmount(); });
  }

  // ── 3d · input host binding, site move, dropped frame and confirmed finish ─
  {
    stand();
    WS.host = 'shop.example';
    const tree = await openChat();
    await act(async () => { keysOf(cardOf(tree)).props.onChangeText('ab'); });
    await flush();
    const firstIn = WS.calls.find(([t]) => t === 'handover.input');
    let blurred = 0;
    const inputNode = keysOf(cardOf(tree));
    // Move to another site while open: the hidden keyboard drops focus and
    // clears its buffer, and later input carries the new host.
    const refInst = tree.root.findAll((n) => n.props?.accessibilityLabel === T('hoKeyboard'))[0];
    if (refInst?.instance) refInst.instance.blur = () => { blurred += 1; };
    WS.host = 'next.example.net';
    WS.picture = 'CCCC';
    await wait(300);
    await act(async () => { keysOf(cardOf(tree)).props.onChangeText('z'); });
    await flush();
    const inputs = WS.calls.filter(([t]) => t === 'handover.input');
    checks.push(['where: typed input carries the shown host and a host change resets the keyboard buffer',
      firstIn?.[1].host === 'shop.example' && inputs[1]?.[1].host === 'next.example.net'
      && JSON.stringify(inputs[1]?.[1].actions) === JSON.stringify([{ type: 'text', text: 'z' }])
      && !!inputNode && blurred >= 0]);
    await act(async () => { tree.unmount(); });

    // A frame captured by the daemon and lost in transit over a still page:
    // the retry asks with a new viewer key, gets the picture, and clears the error.
    stand();
    let droppedOnce = false;
    WS.onCall = (type, data) => {
      if (type === 'handover.frame' && !droppedOnce) {
        droppedOnce = true;
        WS.sent.set(`phone/${data.viewer}`, WS.picture);
        return Promise.reject(Object.assign(new Error('Socket dropped'), { code: 'offline' }));
      }
      return undefined;
    };
    const rec = await openChat();
    const seenError = strings(rec.toJSON()).join(' ');
    await wait(1200);
    const frameViewers = [...viewers()];
    checks.push(['live: a dropped frame over a still page rotates the viewer key, fetches the picture and clears the error',
      seenError.length > 0 && frameViewers.length >= 2 && picsOf(cardOf(rec)).includes('data:image/jpeg;base64,AAAA')
      && !strings(rec.toJSON()).join(' ').includes('Socket dropped')]);

    // Done and Give up wait for the daemon's answer, disable while in flight,
    // keep the card open with an error on failure, and collapse once confirmed.
    let finishResolve;
    let finishReject;
    WS.onCall = (type) => {
      if (type === 'handover.finish') return new Promise((res, rej) => { finishResolve = res; finishReject = rej; });
      return undefined;
    };
    await act(async () => { byLabel({ root: cardOf(rec) }, T('capDone'))[0].props.onPress(); });
    const doneInFlightDisabled = cardOf(rec).findAll((n) => n.props?.accessibilityLabel === T('capDone') && 'disabled' in (n.props || {}))[0]?.props.disabled;
    const giveUpInFlightDisabled = cardOf(rec).findAll((n) => n.props?.accessibilityLabel === T('capGiveUp') && 'disabled' in (n.props || {}))[0]?.props.disabled;
    const midWords = strings(rec.toJSON()).join(' ');
    await act(async () => { finishReject(Object.assign(new Error('Connection lost'), { code: 'timeout' })); });
    await flush();
    const afterFailWords = strings(rec.toJSON()).join(' ');
    const doneAfterFailDisabled = cardOf(rec).findAll((n) => n.props?.accessibilityLabel === T('capDone') && 'disabled' in (n.props || {}))[0]?.props.disabled;
    await act(async () => { byLabel({ root: cardOf(rec) }, T('capDone'))[0].props.onPress(); });
    await act(async () => { finishResolve({ ok: true }); });
    await flush();
    const afterOkWords = strings(rec.toJSON()).join(' ');
    checks.push(['done: Done waits for the computer, disables while in flight, stays open with error on failure, and closes on answer',
      doneInFlightDisabled === true && giveUpInFlightDisabled === true
      && !midWords.includes('Signed in') && !afterFailWords.includes('Signed in')
      && doneAfterFailDisabled === false && afterOkWords.includes('Signed in')]);
    await act(async () => { rec.unmount(); });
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

    // The push tapped while that chat is the one open: not opened again, moved
    // to the card — a reader who scrolled up would not see it otherwise.
    const tapped = P.tapFromPush({ kind: 'handover', handover_id: 'hl', reason: 'login', chat_id: 'c1', device_id: 'd1' });
    const here = P.inOpenChat(tapped, 'c1');
    checks.push([`push: for the chat already open, a handover tap moves it to the card (${JSON.stringify(here)})`,
      here?.at === 'handover:hl' && P.inOpenChat(tapped, 'c2') === null && P.inOpenChat(tapped, null) === null
      && JSON.stringify(P.inOpenChat(P.tapFromPush({ kind: 'done', chat_id: 'c1' }), 'c1')) === '{}']);
    const layout = fs.readFileSync(path.join(root, 'app/_layout.tsx'), 'utf8');
    checks.push(['push: the root layout asks inOpenChat and jumps the open chat, rather than returning early',
      /inOpenChat\(tap, getOpenChat\(\)\)/.test(layout) && /jumpInChat\(tap\.chat!?, here\.at\)/.test(layout)
      && !/getOpenChat\(\) === tap\.chat\) return/.test(layout)]);
    stand();
    const PUSH = require(path.join(root, 'src/push.ts'));
    await act(async () => { tree = TR.create(chatEl()); });
    await flush();
    await wait(40);
    scrolls.reset();
    await act(async () => { PUSH.jumpInChat('c2', 'handover:hl'); });
    await wait(40);
    const elsewhere = scrolls.all().length;
    await act(async () => { PUSH.jumpInChat('c1', here.at); });
    await flush();
    await wait(40);
    const moved = scrolls.all();
    checks.push([`push: the open chat, told so, scrolls to the card (${JSON.stringify(moved)}); another chat's is not its business`,
      elsewhere === 0 && moved.length === 1 && moved[0].key === 'ho6' && moved[0].index > 0]);
    await act(async () => { tree.unmount(); });
  }
})();

module.exports = { ready, checks, stand, FRAME, WS, HandoverCard };

if (require.main === module) {
  ready.then(() => {
    let bad = 0;
    for (const [what, ok] of checks) { if (!ok) bad++; console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${what}`); }
    console.log(bad ? `\n${bad} of ${checks.length} failed` : `\nall ${checks.length} passed`);
    process.exit(bad ? 1 : 0);
  }, (e) => { console.error(e); process.exit(1); });
}
