#!/usr/bin/env node
/** Once a handover has been seen in its chat or closed from its sheet, it does
 *  not pop up again over another chat or page, nor after a reload.
 *
 *     cd web && node scripts/test-handover-seen.mjs
 *
 *  Covers:
 *   1. Handover open on chat A while chat B is on screen shows the sheet;
 *      "Go to the chat" opens A; moving back to B or any other page shows none.
 *   2. Reaching chat A via the sidebar or a hidden-tab browser notification
 *      click likewise marks the handover seen, while dangerous approvals still
 *      take precedence over the sheet.
 *   3. Handover arriving while its chat is already on screen keeps its inline
 *      card in the chat and does not pop up when moving to another chat.
 *   4. A new handover (new id) on a chat whose earlier handover was seen still
 *      pops up when another chat is on screen.
 *   5. Closing the sheet with x persists `${hostKey}/${id}` in localStorage so
 *      it stays gone after a page reload, while an unseen handover still pops
 *      up after the reload and stale ids are pruned when `handover.list`
 *      answers (and capped at 50, falling back silently when storage throws).
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'handover-seen');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  · ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
function group(name) { console.log(`── ${name}`); }

// ── build ───────────────────────────────────────────────────────────────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/App.tsx', 'src/vite-env.d.ts',
  '--outDir', '.test-build/handover-seen', '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
      spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
    )));
}
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── a document, opened on chat B (/chats/c2) ────────────────────────────────

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/chats/c2', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of Object.getOwnPropertyNames(w)) {
  if (name in globalThis) continue;
  try { globalThis[name] = w[name]; } catch { /* not ours */ }
}
for (const name of ['window', 'document', 'location', 'history', 'localStorage',
                    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
                    'Node', 'Element', 'HTMLElement', 'Event', 'KeyboardEvent', 'MouseEvent']) {
  try { globalThis[name] = w[name]; } catch { /* as above */ }
}
try { Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true }); } catch { /* fine */ }
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  if (!globalThis[name]) {
    globalThis[name] = class { observe() {} unobserve() {} disconnect() {} };
    w[name] = globalThis[name];
  }
}
if (!w.Element.prototype.scrollIntoView) w.Element.prototype.scrollIntoView = function () {};
w.focus = () => {};
w.HTMLCanvasElement.prototype.getContext = () => null;

const notifications = [];
class FakeNotification {
  static permission = 'granted';
  constructor(title, opts = {}) {
    this.title = title;
    this.body = opts.body ?? '';
    this.tag = opts.tag ?? '';
    this.onclick = null;
    this.closed = false;
    notifications.push(this);
  }
  close() { this.closed = true; }
}
globalThis.Notification = FakeNotification;
w.Notification = FakeNotification;

const unhandled = [];
process.on('unhandledRejection', (e) => unhandled.push(String(e?.message ?? e)));

// ── the panel ───────────────────────────────────────────────────────────────

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { App } = await load('src/App.js');
const { useFleet, clientFor, hostKey } = await load('src/lib/fleet.js');
const { RacClient } = await load('src/lib/ws.js');
const { useDivanStore, answered } = await load('src/lib/divan.js');
const { setThemeChoice } = await load('src/lib/theme.js');
const fixture = await import(pathToFileURL(join(web, 'scripts', 'divan-fixture.js')).href);
const { host: fixtureHost, chat: fakeChat } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act;

RacClient.prototype.connect = function () {};

const cfg = { host: '127.0.0.1', port: 5177, token: 't', name: 'studio' };
const KEY = hostKey(cfg);
const at = Date.now() / 1000 - 60;
const chats = [
  fakeChat({ id: 'c1', title: 'Webhook retry policy', status: 'idle', updated_at: at }),
  fakeChat({ id: 'c2', title: 'Safari login', status: 'idle', updated_at: at - 10 }),
  fakeChat({ id: 'c3', title: 'Invoice PDF', status: 'idle', updated_at: at - 20 }),
];

/** Open handovers on the stand-in computer, served by `handover.list`. */
const openHandovers = new Map();
/** Per-chat event logs, served by `chat.get`. */
const chatLogs = { c1: [], c2: [], c3: [] };
let seq = 0;

const rpc = async (type, data = {}) => {
  if (type === 'hello') return { host: fixtureHost().info, catalog: fixtureHost().catalog };
  if (type === 'host.info') return fixtureHost().info;
  if (type === 'host.projects') return { projects: fixtureHost().projects };
  if (type === 'limits.get') return { accounts: fixtureHost().limits };
  if (type === 'chat.list') return { chats, groups: fixtureHost().groups };
  if (type === 'chat.get') {
    const list = chatLogs[data.chat_id] ?? [];
    return { events: list.filter((e) => e.seq > (data.since_seq ?? 0)), more: false, busy: false };
  }
  if (type === 'handover.list') return { handovers: [...openHandovers.values()] };
  if (type === 'account.list') return { accounts: fixtureHost().accounts };
  if (type === 'agent.list') return { agents: [] };
  if (type === 'resident.list') return { residents: [] };
  if (type === 'fleet.list') return { peers: [] };
  if (type === 'ustabasi.notifications') return { available: true, last: 0, items: [] };
  if (type === 'divan.snapshot') return fixture.studio();
  return {};
};

useFleet.getState().addHost(cfg);
const client = clientFor(KEY);
client.disconnect();
client.call = rpc;

const baseHost = { ...fixtureHost(), cfg, chats, status: 'idle', unheard: {} };
useFleet.setState({
  hosts: { [KEY]: baseHost },
  order: [KEY],
  focus: KEY,
  ready: true,
  call: (_k, type, data) => rpc(type, data),
});
useDivanStore.setState({ snaps: { [KEY]: answered(fixture.studio(), Date.now() / 1000) } });
setThemeChoice('dark');

const doc = w.document;
let root = createRoot(doc.getElementById('root'));
const settle = async () => {
  for (let i = 0; i < 5; i++) await act(async () => { await new Promise((r) => setTimeout(r, 5)); });
};

const emit = async (event, chatId, data) => {
  await act(async () => {
    client.handle(JSON.stringify({ type: 'event', event, chat_id: chatId, seq: ++seq, ts: Date.now() / 1000, data }));
  });
  await settle();
};

const openHandover = async (id, chatId, reason = 'login') => {
  const entry = {
    id, chat_id: chatId, reason, state: 'open',
    url: 'https://accounts.example.com/signin', title: 'Sign in',
    created: Date.now() / 1000, deadline: Date.now() / 1000 + 600,
  };
  openHandovers.set(id, entry);
  const logEv = {
    seq: ++seq, chat_id: chatId, event: 'handover.open', ts: Date.now() / 1000,
    data: { handover_id: id, reason, url: entry.url, title: entry.title, deadline: entry.deadline },
  };
  chatLogs[chatId]?.push(logEv);
  await act(async () => {
    client.handle(JSON.stringify({ type: 'event', event: 'captcha', chat_id: chatId, ts: logEv.ts, data: { what: 'open', ...entry } }));
    client.handle(JSON.stringify({ type: 'event', ...logEv }));
  });
  await settle();
};

const closeHandoverOnDaemon = async (id) => {
  const entry = openHandovers.get(id);
  if (!entry) return;
  openHandovers.delete(id);
  const logEv = {
    seq: ++seq, chat_id: entry.chat_id, event: 'handover.closed', ts: Date.now() / 1000,
    data: { handover_id: id, reason: entry.reason, state: 'done' },
  };
  chatLogs[entry.chat_id]?.push(logEv);
  await act(async () => {
    client.handle(JSON.stringify({ type: 'event', event: 'captcha', chat_id: entry.chat_id, ts: logEv.ts,
      data: { what: 'closed', ...entry, state: 'solved', outcome: 'done' } }));
    client.handle(JSON.stringify({ type: 'event', ...logEv }));
  });
  await settle();
};

/** The pop-up HandoverSheet over the screen (never the inline HandoverCard in a chat). */
const sheetView = () => [...doc.querySelectorAll('[data-handover]')].find((el) => !el.closest('[data-handover-card]')) ?? null;
const sheetId = () => sheetView()?.getAttribute('data-handover') ?? null;
const sheetModal = () => sheetView()?.closest('.dv-root') ?? null;
const card = (id) => doc.querySelector(`[data-handover-card="${id}"]`);
const where = () => w.location.pathname + w.location.search;
const btn = (label, within = doc) => [...(within?.querySelectorAll('button') ?? [])]
  .find((b) => (b.textContent ?? '').trim() === label || b.getAttribute('aria-label') === label) ?? null;
const row = (title) => [...(doc.querySelectorAll('.dv-chatpane button') ?? [])]
  .find((b) => (b.textContent ?? '').includes(title) && !b.getAttribute('aria-label')) ?? null;
const click = async (el) => {
  if (!el) throw new Error('missing button to click');
  await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); });
  await settle();
};
const reload = async (path) => {
  await act(async () => { root.unmount(); });
  client.setStatus('offline');
  w.history.pushState(null, '', path);
  root = createRoot(doc.getElementById('root'));
  await act(async () => { root.render(React.createElement(App)); });
  await act(async () => { client.setStatus('online'); });
  await settle();
};

/** Find the single localStorage key holding `${hostKey}/${id}` seen entries. */
const seenStorageEntries = () => {
  const baseline = new Set(['rac.hosts', 'rac.focus', 'rac.allHosts', 'rac.sidebar', 'rac.theme', 'rac.asking']);
  const keys = [];
  for (let i = 0; i < w.localStorage.length; i++) {
    const k = w.localStorage.key(i);
    if (k && !baseline.has(k)) keys.push(k);
  }
  const match = keys.find((k) => {
    try {
      const v = JSON.parse(w.localStorage.getItem(k) || 'null');
      return Array.isArray(v) && v.some((x) => typeof x === 'string' && x.startsWith(`${KEY}/`));
    } catch { return false; }
  });
  return { keys, key: match ?? null, list: match ? JSON.parse(w.localStorage.getItem(match)) : [] };
};

// Mount on chat B (/chats/c2) and bring the computer online.
await act(async () => { root.render(React.createElement(App)); });
await act(async () => { client.setStatus('online'); });
await settle();

ok('the panel opens on chat B (/chats/c2) with no handover sheet',
  where() === '/chats/c2' && sheetId() === null, `${where()} sheet=${sheetId()}`);

// ── 1 · "Go to the chat" marks the handover seen ────────────────────────────

group('1 · "Go to the chat" opens chat A and never pops that handover up again');
await openHandover('h1', 'c1', 'login');
ok('with handover h1 open on chat A and chat B on screen, the sheet shows',
  sheetId() === 'h1', `sheet=${sheetId()}`);

await click(btn('Go to the chat', sheetModal()));
ok('pressing "Go to the chat" opens chat A and hides the sheet',
  where() === '/chats/c1' && sheetId() === null && !!card('h1'),
  `where=${where()} sheet=${sheetId()} card=${!!card('h1')}`);

await click(row('Safari login'));
ok('opening chat B afterwards shows no sheet for h1 while h1 is still open',
  where() === '/chats/c2' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);

await click(doc.querySelector('header button.dv-back[aria-label="Back to Dashboard"]'));
ok('opening the Dashboard shows no sheet for h1',
  where() === '/' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);

await click(btn('Settings', doc.querySelector('header')));
ok('opening Settings shows no sheet for h1',
  where() === '/machine/settings' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);

await click(btn('Chats', doc.querySelector('header')));
await click(row('Safari login'));
ok('back on chat B, still no sheet for h1',
  where() === '/chats/c2' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);

// ── 2 · arrival while already reading its chat ──────────────────────────────

group('2 · a handover arriving while its chat is on screen does not pop up later');
await click(row('Webhook retry policy'));
ok('chat A is on screen', where() === '/chats/c1');

await openHandover('h2', 'c1', 'captcha');
ok('h2 arriving on chat A shows no pop-up sheet, and its card inside chat A has Full screen, Give up and Done',
  sheetId() === null && !!card('h2')
  && !!btn('Full screen', card('h2')) && !!btn('Give up', card('h2')) && !!btn('Done', card('h2')),
  `sheet=${sheetId()} card=${!!card('h2')}`);

await click(row('Safari login'));
ok('moving from chat A to chat B does not pop up h2',
  where() === '/chats/c2' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);

// ── 3 · sidebar, hidden-tab notification click, and dangerous approval ──────

group('3 · sidebar visit, hidden-tab notification click, and dangerous approval precedence');
await emit('approval.request', 'c3', {
  request_id: 'req-danger', tool: 'Bash', input: { command: 'rm -rf dist' },
  preview: 'rm -rf dist', danger: true, reason: 'destructive',
});
await openHandover('h-side', 'c1', 'login');
ok('a dangerous approval takes precedence over the handover sheet',
  sheetId() === null && (doc.body.textContent ?? '').includes('rm -rf dist'),
  `sheet=${sheetId()}`);

await emit('approval.resolved', 'c3', { request_id: 'req-danger', decision: 'deny' });
ok('once the dangerous approval resolves on chat B, unseen h-side pops up',
  sheetId() === 'h-side', `sheet=${sheetId()}`);

await click(row('Webhook retry policy'));
ok('opening chat A from the sidebar hides the sheet',
  where() === '/chats/c1' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);
await click(row('Safari login'));
ok('moving back to chat B does not pop h-side up again',
  where() === '/chats/c2' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);

notifications.length = 0;
await act(async () => {
  Object.defineProperty(doc, 'hidden', { value: true, configurable: true });
  doc.dispatchEvent(new w.Event('visibilitychange'));
});
await openHandover('h-notif', 'c1', 'code');
ok('a hidden tab still raises a browser notification when a handover arrives',
  notifications.length === 1 && notifications[0].tag === 'handover-h-notif',
  JSON.stringify(notifications.map((n) => n.tag)));

await act(async () => {
  Object.defineProperty(doc, 'hidden', { value: false, configurable: true });
  doc.dispatchEvent(new w.Event('visibilitychange'));
});
await act(async () => { notifications[0]?.onclick?.(); });
await settle();
ok('clicking the browser notification opens chat A',
  where() === '/chats/c1' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);
await click(row('Safari login'));
ok('moving back to chat B after the notification click shows no sheet for h-notif',
  where() === '/chats/c2' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);

// ── 4 · new handover id on a chat seen before still pops up ─────────────────

group('4 · a new handover (new id) on a chat whose earlier handover was seen still pops up');
await openHandover('h3', 'c1', 'login');
ok('new handover h3 on chat A pops up over chat B',
  where() === '/chats/c2' && sheetId() === 'h3', `where=${where()} sheet=${sheetId()}`);

// ── 5 · closing with x survives reload, unseen pops up, stale ids pruned ────

group('5 · closing with x survives reload in localStorage; unseen handover still pops up; closed ids are pruned');
await click(btn('Close', sheetModal()));
ok('pressing the sheet x closes h3',
  sheetId() === null, `sheet=${sheetId()}`);

const storedBefore = seenStorageEntries();
ok('seen handovers are persisted under one localStorage key as `${hostKey}/${id}`',
  storedBefore.key !== null && storedBefore.list.includes(`${KEY}/h3`) && storedBefore.list.includes(`${KEY}/h1`),
  JSON.stringify(storedBefore));

// Earlier handovers finish on the computer; h3 stays open on chat A, and a
// different handover h4 (on chat C, never opened or closed) is also open.
await closeHandoverOnDaemon('h1');
await closeHandoverOnDaemon('h2');
await closeHandoverOnDaemon('h-side');
await closeHandoverOnDaemon('h-notif');
openHandovers.set('h4', {
  id: 'h4', chat_id: 'c3', reason: 'captcha', state: 'open',
  url: 'https://shop.example.com/verify', title: 'Verify',
  created: Date.now() / 1000, deadline: Date.now() / 1000 + 600,
});

await reload('/chats/c2');
ok('after a page reload, h3 (closed with x) does not come back while unseen h4 pops up',
  where() === '/chats/c2' && sheetId() === 'h4', `where=${where()} sheet=${sheetId()}`);

const storedAfter = seenStorageEntries();
ok('handover.list drops ids that are no longer open while keeping open seen ids',
  storedAfter.list.includes(`${KEY}/h3`)
  && !storedAfter.list.includes(`${KEY}/h1`)
  && !storedAfter.list.includes(`${KEY}/h2`),
  JSON.stringify(storedAfter.list));

// Dismiss h4 so we can check capping and private-mode fallback cleanly.
await click(btn('Close', sheetModal()));
ok('closing h4 hides it too', sheetId() === null, `sheet=${sheetId()}`);

// ── 6 · cap at 50 and private-mode fallback when localStorage throws ────────

group('6 · seen set is capped at 50 and falls back to memory when localStorage throws');
await click(row('Webhook retry policy'));
for (let i = 1; i <= 55; i++) {
  await openHandover(`cap-${i}`, 'c1', 'captcha');
}
const capped = seenStorageEntries();
ok('localStorage seen set is capped at the last 50 entries',
  capped.list.length <= 50 && capped.list.length > 0
  && capped.list.includes(`${KEY}/cap-55`) && !capped.list.includes(`${KEY}/cap-1`),
  `len=${capped.list.length} first=${capped.list[0]} last=${capped.list.at(-1)}`);

openHandovers.clear();
const origGet = w.Storage.prototype.getItem;
const origSet = w.Storage.prototype.setItem;
w.Storage.prototype.getItem = function () { throw new Error('SecurityError: storage disabled'); };
w.Storage.prototype.setItem = function () { throw new Error('QuotaExceededError'); };
try {
  await reload('/chats/c2');
  await openHandover('h-priv-x', 'c1', 'login');
  ok('in private mode (localStorage throws), an unseen handover still pops up',
    sheetId() === 'h-priv-x', `sheet=${sheetId()}`);
  await click(btn('Close', sheetModal()));
  ok('in private mode, closing with x dismisses the sheet in memory without throwing',
    sheetId() === null, `sheet=${sheetId()}`);

  await openHandover('h-priv-go', 'c1', 'login');
  ok('in private mode, a new handover pops up', sheetId() === 'h-priv-go', `sheet=${sheetId()}`);
  await click(btn('Go to the chat', sheetModal()));
  await click(row('Safari login'));
  ok('in private mode, "Go to the chat" remembers the seen handover in memory across chats',
    where() === '/chats/c2' && sheetId() === null, `where=${where()} sheet=${sheetId()}`);
} finally {
  w.Storage.prototype.getItem = origGet;
  w.Storage.prototype.setItem = origSet;
}

ok('no unhandled promise rejections', unhandled.length === 0, JSON.stringify(unhandled));

await act(async () => { root.unmount(); });
dom.window.close();
rmSync(out, { recursive: true, force: true });

console.log(failures ? `\n${failures} failed` : '\nHandover seen rule: all good');
process.exit(failures ? 1 : 0);
