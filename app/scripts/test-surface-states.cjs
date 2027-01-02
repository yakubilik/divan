/** Component and helper states across reconnects, clocks, remote widget
 *  pictures, recipe timers, outbox failures and push registration.
 *
 *  Run: node scripts/test-surface-states.cjs
 */
const Module = require('node:module');
const path = require('node:path');
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => {
    if (!/act\(|not wrapped|deprecated|multiple renderers/.test(String(a[0]))) real(...a);
  };
}

const root = path.join(__dirname, '..');
RN.Settings = { get: () => undefined };
const appListeners = new Set();
RN.AppState = {
  currentState: 'active',
  addEventListener: (_ev, fn) => { appListeners.add(fn); return { remove: () => appListeners.delete(fn) }; },
};
const announcements = [];
RN.AccessibilityInfo.announceForAccessibility = (msg) => { announcements.push(msg); };
RN.Animated.ValueXY = class ValueXY { constructor() { this.x = new RN.Animated.Value(0); this.y = new RN.Animated.Value(0); } };
RN.Animated.event = () => () => {};

let thumbCalls = 0;
let thumbImpl = () => Promise.reject(new Error('offline'));
let tokenCalls = 0;
let tokenImpl = () => Promise.reject(new Error('offline'));
const downloads = [];
const shared = [];
RN.Share = { share: async (data) => { shared.push(data); return { action: 'sharedAction' }; } };

const haptics = require('expo-haptics');
const hapticNotices = [];
haptics.NotificationFeedbackType = { Success: 'success', Warning: 'warning', Error: 'error' };
haptics.notificationAsync = (kind) => { hapticNotices.push(kind); return Promise.resolve(); };

const memFs = require('./memory-files.cjs');
memFs.Directory.prototype.delete = function () {};
memFs.File.downloadFileAsync = async (url, file, options) => {
  downloads.push({ url, to: file.uri, options });
  return file;
};

const dev = require('expo-device');
dev.isDevice = true;
const notif = require('expo-notifications');
notif.getLastNotificationResponseAsync = () => Promise.resolve(null);
notif.getPresentedNotificationsAsync = () => Promise.resolve([]);
notif.getPermissionsAsync = () => Promise.resolve({ status: 'granted' });
notif.requestPermissionsAsync = () => Promise.resolve({ status: 'granted' });
notif.getExpoPushTokenAsync = () => { tokenCalls++; return tokenImpl(); };

const STANDS = {
  'expo-font': { useFonts: () => [true, null], loadAsync: () => Promise.resolve() },
  'expo-status-bar': { StatusBar: () => null },
  'expo-video-thumbnails': { getThumbnailAsync: (...a) => { thumbCalls++; return thumbImpl(...a); } },
};

const beneath = Module._load;
Module._load = function (request, parent, main) {
  if (STANDS[request]) return STANDS[request];
  if (request.startsWith('.') && parent) {
    const to = path.resolve(path.dirname(parent.filename), request);
    if (to === path.join(root, 'src/app-update')) return { checkStore: async () => ({ kind: 'unknown' }), openStore() {} };
  }
  return beneath.call(this, request, parent, main);
};

R.words.real();
const { LimitsRing } = require(path.join(root, 'src/components/limits.tsx'));
const media = require(path.join(root, 'src/components/media.tsx'));
const { Report } = require(path.join(root, 'src/components/report.tsx'));
const { TicketPage } = require(path.join(root, 'src/components/ticket.tsx'));
const C = require(path.join(root, 'src/card.ts'));
const D = require(path.join(root, 'src/divan.ts'));
const W = require(path.join(root, 'src/widgets.ts'));
const { Widget } = require(path.join(root, 'src/components/widget.tsx'));
const { asImages } = require(path.join(root, 'src/components/widget-kit.tsx'));
const { viewerSources } = require(path.join(root, 'src/media-size.ts'));
const { openFile } = require(path.join(root, 'src/open-file.ts'));
const { clearRenderCaches } = require(path.join(root, 'src/render-cache.ts'));
const { chatOptionAnswers } = require(path.join(root, 'src/option-answers.ts'));
const { buildTimeline } = require(path.join(root, 'src/timeline.ts'));
delete require.cache[path.join(root, 'src/push.ts')];
const { registerForPush } = require(path.join(root, 'src/push.ts'));
const RootLayout = require(path.join(root, 'app/_layout.tsx')).default;

const checks = [];
const check = (name, ok, detail) => checks.push([ok ? name : `${name} — ${JSON.stringify(detail)}`, !!ok]);
const flush = () => act(async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)); });
const stringsOf = (tree) => tree.root.findAll((x) => typeof x.type === 'string'
  && (typeof x.props.children === 'string' || typeof x.props.children === 'number'))
  .map((x) => String(x.props.children));

async function main() {
  // 1. LimitsRing drops windows whose reset time has passed, and updates on reset.
  {
    const nowSec = Math.floor(Date.now() / 1000);
    R.store.reset();
    R.store.set({
      locked: false, busy: {},
      accounts: [
        { id: 'default-claude', provider: 'claude', label: 'Default', detail: 'Claude · Max', logged_in: true, is_default: true },
        { id: 'acc-2', provider: 'claude', label: 'Work', detail: 'Claude · Pro', logged_in: true, is_default: false },
      ],
      limits: {
        'default-claude': [
          { window: 'five_hour', utilization: 0.92, resets_at: nowSec - 30, at: nowSec - 300 },
          { window: 'seven_day', utilization: 0.35, resets_at: nowSec + 3600, at: nowSec - 300 },
        ],
        'acc-2': [
          { window: 'five_hour', utilization: 0.88, resets_at: nowSec - 10, at: nowSec - 300 },
        ],
      },
    });
    let tree;
    await act(async () => { tree = TR.create(h(LimitsRing, { chatId: 'c1', provider: 'claude', label: 'Max', dot: '#22c55e' })); });
    const ringWords = stringsOf(tree);
    const chip = tree.root.findAll((n) => n.type?.displayName === 'Pressable')[0];
    await act(async () => { chip.props.onPress(); });
    await flush();
    const cardWords = stringsOf(tree).join(' | ');
    check('limits: expired windows are excluded from the ring, the card and account rows',
      ringWords.includes('35') && !ringWords.includes('92')
      && cardWords.includes('35') && !cardWords.includes('92') && !cardWords.includes('88%'),
      { ringWords, cardWords });
    await act(async () => { tree.unmount(); });

    const realNow = Date.now;
    const soonSec = Math.floor(realNow() / 1000) + 10;
    R.store.set({
      accounts: [],
      limits: { 'default-claude': [{ window: 'five_hour', utilization: 0.8, resets_at: soonSec, at: nowSec }] },
    });
    Date.now = () => soonSec * 1000 - 40;
    try {
      await act(async () => { tree = TR.create(h(LimitsRing, { provider: 'claude', label: 'Max', dot: '#22c55e' })); });
      const before = stringsOf(tree);
      Date.now = () => soonSec * 1000 + 50;
      await act(async () => { await new Promise((r) => setTimeout(r, 150)); });
      await flush();
      const after = stringsOf(tree);
      check('limits: a window that crosses its reset time while mounted drops off the ring',
        before.includes('80') && after.includes('–') && !after.includes('80'), { before, after });
      await act(async () => { tree.unmount(); });
    } finally {
      Date.now = realNow;
    }
  }

  // 2. Thumb and VideoBubble recover when the connection comes back.
  {
    clearRenderCaches();
    R.store.reset();
    R.store.set({ locked: false, conn: 'offline', linkGen: 1, host: { host: '100.64.0.1', port: 8790, token: 't' } });
    const item = { kind: 'image', path: '/u/photo.jpg', name: 'photo.jpg' };
    let tree;
    await act(async () => { tree = TR.create(h(media.ImageGroup, { items: [item] })); });
    const imgs1 = tree.root.findAll((n) => n.type?.displayName === 'Image');
    await act(async () => { imgs1[0].props.onError(); });
    const afterErr = tree.root.findAll((n) => n.type?.displayName === 'Image').length;
    await act(async () => { R.store.set({ conn: 'online', linkGen: 2 }); tree.update(h(media.ImageGroup, { items: [item] })); });
    await flush();
    const afterOnline = tree.root.findAll((n) => n.type?.displayName === 'Image').length;
    check('media: a photo thumbnail that failed offline reloads once online',
      imgs1.length === 1 && afterErr === 0 && afterOnline === 1, { before: imgs1.length, afterErr, afterOnline });
    await act(async () => { tree.unmount(); });

    thumbCalls = 0;
    thumbImpl = () => Promise.reject(new Error('no link'));
    R.store.set({ conn: 'offline', linkGen: 2 });
    const clip = { kind: 'video', path: '/u/clip.mp4', name: 'clip.mp4' };
    await act(async () => { tree = TR.create(h(media.VideoBubble, { item: clip })); });
    await flush();
    const failedCalls = thumbCalls;
    const imgsOffline = tree.root.findAll((n) => n.type?.displayName === 'Image').length;
    thumbImpl = () => Promise.resolve({ uri: 'file:///cache/poster.jpg', width: 640, height: 360 });
    await act(async () => { R.store.set({ conn: 'online', linkGen: 3 }); tree.update(h(media.VideoBubble, { item: clip })); });
    await flush();
    const imgsBack = tree.root.findAll((n) => n.type?.displayName === 'Image');
    check('media: a video poster that failed offline retries on reconnect',
      failedCalls === 1 && imgsOffline === 0 && thumbCalls === 2 && imgsBack[0]?.props.source?.uri === 'file:///cache/poster.jpg',
      { failedCalls, imgsOffline, thumbCalls, src: imgsBack[0]?.props.source?.uri });
    await act(async () => { tree.unmount(); });
  }

  // 3. Report reloads on reconnect and preserves an existing report on refresh failure.
  {
    let mode = 'fail';
    R.store.reset();
    R.store.set({
      conn: 'offline', linkGen: 1,
      ticketReport: async () => {
        if (mode === 'fail') throw new Error('offline');
        return { summary: 'Rotation complete.', verdict: 'passed', verdict_summary: 'Verified.', files: [] };
      },
    });
    let tree;
    await act(async () => { tree = TR.create(h(Report, { id: 14, status: 'done' })); });
    await flush();
    const firstText = stringsOf(tree).join(' ');
    mode = 'ok';
    await act(async () => { R.store.set({ conn: 'online', linkGen: 2 }); tree.update(h(Report, { id: 14, status: 'done' })); });
    await flush();
    const secondText = stringsOf(tree).join(' ');
    mode = 'fail';
    await act(async () => { R.store.set({ linkGen: 3 }); tree.update(h(Report, { id: 14, status: 'done' })); });
    await flush();
    const thirdText = stringsOf(tree).join(' ');
    check('report: retries when the connection returns and keeps a loaded report if a refresh fails',
      firstText.includes('The report did not come: offline') && secondText.includes('Rotation complete.') && thirdText.includes('Rotation complete.'),
      { firstText, secondText, thirdText });
    await act(async () => { tree.unmount(); });
  }

  // 4. TicketPage Live drops the live cursor and notes when a card poll errors.
  {
    const now = Math.floor(Date.now() / 1000);
    const snap = {
      machine: 'studio', os: 'Darwin', at: now - 5,
      projects: [{ id: 'p1', name: 'Quire', slug: 'quire', summary: '', repos: [], sort: 0, archived: false,
                   created_at: 0, updated_at: now, branches: [{ id: 'e', kind: 'engineering', name: 'Engineering', summary: '', summary_at: null, cards: { in_progress: 1 }, open: 1 }],
                   counts: { in_progress: 1 }, running: 1, waiting: 0, summary_line: '' }],
      cards: [{ id: 'q3', project_id: 'p1', branch_id: 'e', branch: 'engineering', column: 'in_progress', position: 0,
                title: 'Import roster', summary: 'Upload CSV.', executor: 'coding_agent', machine: null, repo: null,
                ustabasi_id: 9, agent_status: 'running', agent_status_at: now - 30, agent_detail: '',
                created_at: now - 100, updated_at: now - 10, moved_at: now - 60 }],
      agents: [], quota: null, activity: {}, queue: {},
    };
    const opened = C.took(C.opening('q3', 'h1'), {
      card: snap.cards[0],
      project: snap.projects[0],
      ticket: null,
      run: { available: true, reason: '', run: 'r1', cursor: 'r1:2', live: true, caught_up: true,
             events: [{ k: 'text', text: 'Checking rows' }] },
    }, now - 5);
    const withErr = C.missed(opened, 'timeout', false);
    R.store.reset();
    R.params.reset();
    R.store.set({
      hosts: [{ id: 'h1', name: 'studio' }],
      divan: { h1: { snapshot: snap, at: now - 5, reachable: true, error: null, old: false } },
      host: { id: 'h1' }, conn: 'online',
      loadDivan() {}, loadCard() {}, sayCard() {}, handCard() {}, setDraft() {}, drafts: {},
      openCard: withErr,
    });
    const html = R.render('dark', h(TicketPage, { id: 'q3', host: 'h1', from: null }));
    check('ticket live: a failed card poll drops the live cursor and shows the computer is not answering',
      !html.includes('▍') && html.includes('studio is not answering'), html.slice(0, 400));
  }

  // 5. Remote http(s) widget pictures wait for a tap, keep distinct viewer items, and share without credentials.
  {
    const initial = asImages([
      { src: 'https://cdn.example.org/a.png', caption: 'Remote' },
      { src: '/tmp/local.png', caption: 'Local' },
    ]);
    const allowedOne = asImages([{ src: 'https://cdn.example.org/a.png', caption: 'Remote' }], new Set(['https://cdn.example.org/a.png']));
    check('widgets: asImages withholds http(s) URLs until tapped and keeps local paths',
      initial.length === 1 && initial[0].path === '/tmp/local.png'
      && allowedOne.length === 1 && allowedOne[0].path === '' && allowedOne[0].localUri === 'https://cdn.example.org/a.png');

    R.store.reset();
    R.store.set({ locked: false, host: { host: '100.64.0.1', port: 8790, token: 'secret-token', device_id: 'h1' } });
    const P = W.WIDGET_PREFIX;
    for (const [tool, input] of [
      [P + 'image_display_v0', { images: [{ src: 'https://cdn.example.org/a.png', caption: 'Cat' }] }],
      [P + 'recipe_display_v0', { title: 'Tea', images: ['https://cdn.example.org/tea.png'], ingredients: [{ name: 'leaf' }], steps: [{ text: 'Steep.' }] }],
      [P + 'link_preview_display_v0', { links: [{ url: 'https://example.org/p', title: 'Post', image: 'https://cdn.example.org/thumb.png' }] }],
    ]) {
      let tree;
      await act(async () => { tree = TR.create(h(Widget, { tool, input, shown: true })); });
      const beforeImgs = tree.root.findAll((n) => n.type?.displayName === 'Image').length;
      const btn = tree.root.findAll((n) => n.props.testID === 'remote-image-load' && typeof n.props.onPress === 'function')[0];
      const hostShown = btn ? stringsOf({ root: btn }).join('') : '';
      await act(async () => { btn.props.onPress(); });
      const afterImgs = tree.root.findAll((n) => n.type?.displayName === 'Image');
      check(`widgets: ${W.widgetName(tool)} waits for a tap before loading a remote image`,
        beforeImgs === 0 && hostShown === 'cdn.example.org' && afterImgs.length === 1
        && afterImgs[0].props.source?.uri?.startsWith('https://cdn.example.org/'),
        { beforeImgs, hostShown, after: afterImgs.map((x) => x.props.source?.uri) });
      await act(async () => { tree.unmount(); });
    }

    const allowed = new Set(['https://cdn.example.org/one.png', 'https://cdn.example.org/two.png']);
    const items = asImages([
      { src: 'https://cdn.example.org/one.png', caption: 'First' },
      { src: 'https://cdn.example.org/two.png', caption: 'Second' },
    ], allowed);
    let fileCalls = 0;
    const sources = viewerSources(items[1], () => { fileCalls++; return 'bad'; });
    const sourcesPathUrl = viewerSources({ path: 'https://cdn.example.org/raw.png', view: 'https://cdn.example.org/v.png' }, () => { fileCalls++; return 'bad'; });
    check('media: tapped remote pictures keep empty computer paths and never pass http(s) to fileUrl',
      items.length === 2 && items[0].path === '' && items[1].path === ''
      && fileCalls === 0 && sources[0] === 'https://cdn.example.org/two.png'
      && sourcesPathUrl[0] === 'https://cdn.example.org/raw.png',
      { items, fileCalls, sources, sourcesPathUrl });

    let galleryTree;
    await act(async () => {
      galleryTree = TR.create(h(media.GalleryProvider, { items }, h(media.ImageGroup, { items })));
    });
    const thumbs = galleryTree.root.findAll((n) => n.type?.displayName === 'Pressable'
      && typeof n.props.accessibilityLabel === 'string' && n.props.accessibilityLabel.startsWith('photo '));
    await act(async () => { thumbs[1].props.onPress(); });
    const pagerWords = stringsOf(galleryTree).join(' ');
    check('media: tapping the second remote picture opens the viewer on page 2, not page 1',
      pagerWords.includes('2 / 2') && pagerWords.includes('Second'), pagerWords);
    await act(async () => { galleryTree.unmount(); });

    downloads.length = 0;
    shared.length = 0;
    const pairedHost = { host: '100.64.0.1', port: 8790, token: 'secret-token', device_id: 'h1' };
    await openFile(items[0], pairedHost);
    await openFile(items[1], null);
    check('openFile: remote http(s) items download directly without a paired host or Authorization header',
      downloads.length === 2
      && downloads[0].url === 'https://cdn.example.org/one.png'
      && !downloads[0].options?.headers
      && downloads[0].to.endsWith('.png')
      && downloads[1].url === 'https://cdn.example.org/two.png'
      && !JSON.stringify(downloads).includes('secret-token')
      && shared.length === 2,
      { downloads, shared });
  }

  // 6. RecipeCard keeps servings, cooking step and running timers across unmount and settles expired timers.
  {
    clearRenderCaches();
    hapticNotices.length = 0;
    announcements.length = 0;
    const realNow = Date.now;
    let nowMs = 9_000_000;
    Date.now = () => nowMs;
    const recipeInput = {
      title: 'Pilaf', servings: 2,
      ingredients: [{ name: 'rice', amount: 1, unit: 'cup' }],
      steps: [{ text: 'Simmer.', timer_seconds: 120 }, { text: 'Rest.', timer_seconds: 60 }],
    };
    try {
      let tree;
      await act(async () => {
        tree = TR.create(h(Widget, { id: 'h1:c1:tu9', tool: W.WIDGET_PREFIX + 'recipe_display_v0', input: recipeInput, shown: true }));
      });
      const said = (n) => n.children.map((x) => (typeof x === 'string' ? x : said(x))).join('');
      const byLabel = (text) => tree.root.findAll((n) => typeof n.props.onPress === 'function' && typeof n.type !== 'string'
        && (n.props.accessibilityLabel === text || said(n) === text))[0];
      const stepTimer = () => tree.root.findAll((n) => n.props.testID === 'step-timer' && typeof n.props.onPress === 'function'
        && typeof n.type !== 'string')[0];
      await act(async () => { byLabel('More servings').props.onPress(); });
      await act(async () => { stepTimer().props.onPress(); });
      await act(async () => { byLabel('Start cooking').props.onPress(); });
      await act(async () => { byLabel('Next').props.onPress(); });
      await act(async () => { tree.unmount(); });

      nowMs += 30_000;
      await act(async () => {
        tree = TR.create(h(Widget, { id: 'h1:c1:tu9', tool: W.WIDGET_PREFIX + 'recipe_display_v0', input: recipeInput, shown: true }));
      });
      const stepHeading = stringsOf(tree).join(' | ');
      await act(async () => { byLabel('Leave cooking mode').props.onPress(); });
      const listWords = stringsOf(tree);
      const timerLabel = stepTimer().props.accessibilityLabel;
      check('recipe: servings, cooking step and running countdown survive unmount and remount',
        stepHeading.includes('Step 2 of 2') && listWords.includes('3') && timerLabel === 'Pause the timer, 1:30 left',
        { stepHeading, timerLabel });

      await act(async () => { tree.unmount(); });
      nowMs += 95_000;
      await act(async () => { await new Promise((r) => setTimeout(r, 360)); });
      check('recipe: a timer finishing while unmounted fires haptic and accessibility notice',
        hapticNotices.includes('warning') && announcements.some((a) => a.includes('Step 1: timer finished')),
        { hapticNotices, announcements });
      clearRenderCaches();
    } finally {
      Date.now = realNow;
    }
  }

  // 7. chatOptionAnswers ignores failed outbox entries.
  {
    const OPT = W.WIDGET_PREFIX + 'options_card_display_v0';
    const input = { options: [{ label: 'Tea' }, { label: 'Coffee' }] };
    const evs = [
      { seq: 1, ts: 1, event: 'tool.use', data: { id: 'o1', tool: OPT, input } },
      { seq: 2, ts: 2, event: 'tool.result', data: { id: 'o1', output: 'Shown', is_error: false } },
    ];
    const failedOutbox = [{ client_id: 'c1', chat_id: 'x', text: 'Tea', state: 'failed', attachments: [] }];
    const pendingOutbox = [{ client_id: 'c2', chat_id: 'x', text: 'Coffee', state: 'pending', attachments: [] }];
    const gotFailed = chatOptionAnswers(buildTimeline(evs), failedOutbox, evs);
    const gotPending = chatOptionAnswers(buildTimeline(evs), pendingOutbox, evs);
    check('options: a failed outbox message leaves the options card open',
      !gotFailed.has('o1') && gotPending.get('o1') === 'Coffee',
      { failed: [...gotFailed], pending: [...gotPending] });
  }

  // 8. registerForPush deduplicates concurrent calls and RootLayout retries on online / foreground.
  {
    tokenCalls = 0;
    let release;
    tokenImpl = () => new Promise((r) => { release = r; });
    const p1 = registerForPush();
    const p2 = registerForPush();
    await new Promise((r) => setTimeout(r, 10));
    const singleInFlight = tokenCalls === 1;
    release({ data: 'ExponentPushToken[first]' });
    const [r1, r2] = await Promise.all([p1, p2]);
    check('push: concurrent registerForPush calls share one request',
      singleInFlight && r1 === 'ExponentPushToken[first]' && r2 === 'ExponentPushToken[first]',
      { tokenCalls, r1, r2 });

    tokenCalls = 0;
    tokenImpl = () => Promise.reject(new Error('offline at launch'));
    const savedTokens = [];
    R.store.reset();
    R.store.set({
      ready: true, locked: false, conn: 'offline', pushToken: null,
      init: async () => {}, unlock: async () => false, lock() {}, foreground() {},
      setPushToken: (tok) => { savedTokens.push(tok); R.store.set({ pushToken: tok }); },
      hostInfo: null, host: null, hosts: [],
    });
    let app;
    await act(async () => { app = TR.create(h(RootLayout)); });
    await flush();
    const launchCalls = tokenCalls;
    await act(async () => { for (const fn of [...appListeners]) fn('active'); });
    await flush();
    const afterActive = tokenCalls;
    tokenImpl = () => Promise.resolve({ data: 'ExponentPushToken[retried]' });
    await act(async () => { R.store.set({ conn: 'online' }); app.update(h(RootLayout)); });
    await flush();
    const afterOnline = tokenCalls;
    await act(async () => { for (const fn of [...appListeners]) fn('active'); });
    await flush();
    check('push: RootLayout retries push registration on foreground and reconnect until a token is stored',
      launchCalls === 1 && afterActive === 2 && afterOnline === 3 && tokenCalls === 3
      && savedTokens[0] === 'ExponentPushToken[retried]',
      { launchCalls, afterActive, afterOnline, tokenCalls, savedTokens });
    await act(async () => { app.unmount(); });
  }
}

main().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) {
    console.log(`${ok ? '  ok  ' : '  FAIL'}  ${name}`);
    if (!ok) failed++;
  }
  console.log(failed ? `${failed} of ${checks.length} failed` : `all ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
}).catch((e) => { console.error(e); process.exit(1); });
