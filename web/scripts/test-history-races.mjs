// Dummy sockets and deferred replies exercise the same stores and mounted readers
// as the panel. No daemon, provider, browser notification or network is started.
import assert from 'node:assert/strict';
import { historyPage } from './chat-history-fixture.mjs';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build/history-races');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), ['src/App.tsx', 'src/vite-env.d.ts', '--outDir', out,
  '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck'], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => spec.endsWith('.js') ? m : `${a}${spec}.js${z}`));
}
mkdirSync(join(out, 'src/assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src/assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src/assets', `${f}.js`), 'export default "fixture.png";\n');
}
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/', pretendToBeVisual: true });
for (const name of Object.getOwnPropertyNames(dom.window)) {
  if (!(name in globalThis)) try { globalThis[name] = dom.window[name]; } catch { /* readonly */ }
}
Object.assign(globalThis, { window: dom.window, document: dom.window.document, localStorage: dom.window.localStorage,
  IS_REACT_ACT_ENVIRONMENT: true });
globalThis.fetch = async () => { throw new Error('Network forbidden in this test'); };
globalThis.WebSocket = class { constructor() { throw new Error('Sockets forbidden in this test'); } };
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.IntersectionObserver = class { observe() {} disconnect() {} };
dom.window.Element.prototype.scrollIntoView = function () {};
const load = (p) => import(pathToFileURL(join(out, `src/${p}.js`)));
const { RacClient } = await load('lib/ws');
RacClient.prototype.connect = function () {};
const { useFleet, clientFor, hostKey } = await load('lib/fleet');
const { useLogs, logKey } = await load('lib/timeline');
const { unread, useInbox } = await load('lib/inbox');
const { useRun } = await load('lib/run');
const { OlderHistory } = await load('components/OlderHistory');
const { Sidebar } = await load('components/Sidebar');
const { App } = await load('App');
const { Terminal } = await load('screens/Terminal');
const cfg = { host: 'fixture.invalid', port: 9, token: 'dummy', name: 'Fixture' };
useFleet.getState().addHost(cfg);
const host = hostKey(cfg);
const client = clientFor(host);
const fleet = () => useFleet.getState();
const logs = () => useLogs.getState();
const row = (id, patch = {}) => ({ id, title: id, archived: 0, status: 'idle', updated_at: 100,
  last_preview: 'Fixture message', created_at: 1, provider: 'claude', cwd: '/fixture', ...patch });
const event = (id, seq, kind = 'message.user', data = { text: `message ${seq}` }) =>
  ({ chat_id: id, seq, ts: seq ?? 1, event: kind, data });
const emit = (ev) => { for (const listener of client.listeners) listener(ev); };
const defer = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const flush = async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); };
const current = (id) => logs().logs[logKey(host, id)];
const patchHost = (patch) => useFleet.setState((s) => ({ hosts: { ...s.hosts, [host]: { ...s.hosts[host], ...patch } } }));
const root = createRoot(document.getElementById('root'));
let unmounted = false;
const releases = [];
try {
  // More than ten reconnect pages, plus live traffic ahead of those pages.
  const history = [event('long', 1)];
  let requests = 0;
  client.call = async (type, data) => {
    if (type !== 'chat.get') return {};
    requests++;
    if (data.since_seq === 1) emit(event('long', 6003));
    return historyPage(history, data);
  };
  const releaseLong = logs().retain(host, 'long'); releases.push(releaseLong);
  await logs().open(host, 'long');
  for (let seq = 2; seq <= 6002; seq++) history.push(event('long', seq));
  logs().hostStatus(host, 'offline');
  await logs().open(host, 'long');
  assert.equal(current('long').items.length, 6003);
  assert.deepEqual(current('long').items.map((i) => i.id), Array.from({ length: 6003 }, (_, i) => `s${i + 1}`));
  assert.ok(requests > 11);
  releaseLong();
  const cached = current('long');
  assert.ok(cached.items.length <= 500);
  emit(event('long', 6004));
  assert.equal(current('long'), cached, 'closed history does not grow');
  requests = 0;
  logs().hostStatus(host, 'online'); await flush();
  assert.equal(requests, 0, 'closed chats do not reconnect');
  for (let n = 0; n < 12; n++) {
    client.call = async () => ({ events: [event(`cached-${n}`, 1)] });
    await logs().open(host, `cached-${n}`);
  }
  assert.ok(Object.keys(logs().logs).length <= 8, 'inactive cache is bounded');

  // Cold opens use the tail, not the first forward page. Fetch all older
  // pages through the mounted control, with gaps belonging to other chats.
  const coldHistory = Array.from({ length: 1003 }, (_, n) => event('cold', (n + 1) * 3));
  const coldReads = [];
  client.call = async (type, data) => {
    assert.equal(type, 'chat.get');
    coldReads.push(data);
    return historyPage(coldHistory, data);
  };
  const releaseCold = logs().retain(host, 'cold'); releases.push(releaseCold);
  await logs().open(host, 'cold');
  assert.equal(current('cold').items.length, 500);
  assert.equal(current('cold').firstSeq, coldHistory[503].seq);
  assert.equal(current('cold').seq, coldHistory.at(-1).seq);
  function ColdReader() {
    const log = useLogs((s) => s.logs[logKey(host, 'cold')]);
    return React.createElement(OlderHistory, { hostKey: host, chatId: 'cold', log });
  }
  await act(async () => root.render(React.createElement(ColdReader)));
  for (let page = 0; page < 2; page++) {
    const button = document.querySelector('button');
    assert.ok(button, 'older history remains reachable until the first message');
    await act(async () => button.click());
  }
  assert.deepEqual(coldReads.map((r) => r.before_seq ?? r.since_seq), [0, 1512, 12]);
  assert.deepEqual(current('cold').items.map((i) => i.id), coldHistory.map((e) => `s${e.seq}`));
  assert.equal(current('cold').truncated, false);
  assert.equal(document.querySelector('button'), null);
  await act(async () => root.render(null)); releaseCold();

  client.call = async () => ({ events: [event('tokens', 1)] });
  const releaseTokens = logs().retain(host, 'tokens'); releases.push(releaseTokens);
  await logs().open(host, 'tokens');
  for (let n = 0; n < 501; n++) emit(event('tokens', null, 'text.delta', { text: 'x' }));
  releaseTokens();
  assert.equal(current('tokens'), undefined, 'a transient-only cache tail is reopened from the server');

  // Deletion and host removal invalidate the owner of every in-flight response.
  let delayed = defer(); client.call = () => delayed.promise;
  const pending = logs().open(host, 'deleted'); await flush();
  emit({ event: 'chat.deleted', data: { id: 'deleted' } });
  delayed.resolve({ events: [event('deleted', 1)] }); await pending;
  assert.equal(current('deleted'), undefined);

  // Reading back reconstructs a tool split across the page boundary and keeps live events.
  client.call = async () => ({ events: [event('older', 3, 'tool.result', { id: 'tool', output: 'done' }),
    event('older', 4)], truncated: true });
  const releaseOlder = logs().retain(host, 'older'); releases.push(releaseOlder);
  await logs().open(host, 'older');
  assert.equal(current('older').firstSeq, 3);
  delayed = defer(); let before;
  client.call = (_type, data) => { before = data.before_seq; return delayed.promise; };
  function OlderReader() {
    const log = useLogs((s) => s.logs[logKey(host, 'older')]);
    return React.createElement('div', { style: { overflowY: 'auto' }, id: 'scroll' },
      React.createElement(OlderHistory, { hostKey: host, chatId: 'older', log }));
  }
  await act(async () => root.render(React.createElement(OlderReader)));
  const box = document.getElementById('scroll');
  let height = 1000;
  Object.defineProperty(box, 'scrollHeight', { get: () => height }); box.scrollTop = 40;
  await act(async () => document.querySelector('button').click());
  assert.equal(before, 3);
  assert.equal(document.querySelector('button'), null, 'the loading control cannot start a second request');
  assert.ok(document.body.textContent.includes('Loading older messages'));
  emit(event('older', 5)); height = 1300;
  await act(async () => {
    delayed.resolve({ events: [event('older', 1), event('older', 2, 'tool.use', { id: 'tool', tool: 'Read', input: {} })], truncated: false });
    await logs().older(host, 'older');
  });
  assert.equal(current('older').items.find((i) => i.kind === 'tool').output, 'done');
  assert.equal(current('older').firstSeq, 1);
  assert.equal(current('older').seq, 5);
  assert.equal(box.scrollTop, 340, 'prepending preserves the reading position');
  assert.equal(document.querySelector('button'), null);
  await act(async () => root.render(null)); releaseOlder();

  client.call = async () => ({ events: [event('older', 10)], truncated: true });
  logs().forget(host, 'older');
  const releaseScroll = logs().retain(host, 'older'); releases.push(releaseScroll);
  await logs().open(host, 'older');
  let upwardCalls = 0;
  client.call = async (_type, data) => {
    assert.equal(data.before_seq, 10); upwardCalls++;
    return { events: [event('older', 9)], truncated: false };
  };
  await act(async () => root.render(React.createElement(OlderReader)));
  const upwardBox = document.getElementById('scroll');
  await act(async () => { upwardBox.scrollTop = 100; upwardBox.dispatchEvent(new dom.window.Event('scroll')); });
  await act(async () => { upwardBox.scrollTop = 20; upwardBox.dispatchEvent(new dom.window.Event('scroll')); });
  assert.equal(upwardCalls, 1, 'scrolling toward the top loads an older page');
  await act(async () => root.render(null)); releaseScroll();

  // Reading on while that page is on its way: it lands keeping the line the
  // reader is on then, not the one they were on when it was asked for.
  client.call = async () => ({ events: [event('older', 10)], truncated: true });
  logs().forget(host, 'older');
  const releaseMoved = logs().retain(host, 'older'); releases.push(releaseMoved);
  await logs().open(host, 'older');
  const slowPage = defer();
  client.call = () => slowPage.promise;
  await act(async () => root.render(React.createElement(OlderReader)));
  const movedBox = document.getElementById('scroll');
  let movedHeight = 1000;
  Object.defineProperty(movedBox, 'scrollHeight', { get: () => movedHeight });
  for (const top of [100, 20, 200]) {
    await act(async () => { movedBox.scrollTop = top; movedBox.dispatchEvent(new dom.window.Event('scroll')); });
  }
  movedHeight = 1300;
  await act(async () => { slowPage.resolve({ events: [event('older', 9)], truncated: false }); await flush(); });
  assert.equal(current('older').firstSeq, 9);
  assert.equal(movedBox.scrollTop, 500, 'a page that lands after the reader moved keeps the line they are on now');
  await act(async () => root.render(null)); releaseMoved();

  // Reading older history is independent of the current live cursor.
  client.call = async () => ({ events: [event('older-failure', 10)], truncated: true });
  const releaseOlderFailure = logs().retain(host, 'older-failure'); releases.push(releaseOlderFailure);
  await logs().open(host, 'older-failure');
  const failedOlder = defer(); client.call = () => failedOlder.promise;
  const readingOlder = logs().older(host, 'older-failure'); await flush();
  emit(event('older-failure', 11, 'turn.started'));
  emit(event('older-failure', null, 'text.delta', { text: 'live' }));
  failedOlder.reject(new Error('Older page unavailable')); await readingOlder;
  assert.equal(current('older-failure').seq, 11, 'failed backward pagination drains buffered live events');
  assert.equal(current('older-failure').busy, true);
  assert.equal(current('older-failure').items.at(-1).text, 'live');
  emit(event('older-failure', 12, 'message.assistant', { text: 'live answer' }));
  emit(event('older-failure', 13, 'turn.done'));
  assert.equal(current('older-failure').seq, 13, 'future incoming messages still advance without a reconnect');
  assert.equal(current('older-failure').busy, false);
  assert.equal(current('older-failure').error, 'Older page unavailable');
  client.call = async (_type, data) => {
    assert.equal(data.before_seq, 10);
    return { events: [event('older-failure', 9)], truncated: false };
  };
  await logs().older(host, 'older-failure');
  assert.equal(current('older-failure').firstSeq, 9);
  assert.equal(current('older-failure').seq, 13);
  assert.deepEqual(current('older-failure').items.filter(i => i.kind === 'assistant').map(i => i.text), ['live answer']);
  releaseOlderFailure();

  // A failed middle page must leave the durable cursor available for retry.
  client.call = async () => ({ events: [event('retry', 1)] });
  const releaseRetry = logs().retain(host, 'retry'); releases.push(releaseRetry);
  await logs().open(host, 'retry');
  let attempts = 0;
  client.call = async () => {
    attempts++;
    if (attempts === 1) return { events: [event('retry', 2)], more: true };
    throw new Error('Temporary read failure');
  };
  await logs().open(host, 'retry');
  emit(event('retry', 4));
  assert.equal(current('retry').seq, 1);
  client.call = async (_type, data) => {
    assert.equal(data.since_seq, 1);
    return { events: [event('retry', 2), event('retry', 3), event('retry', 4)], more: false };
  };
  await logs().open(host, 'retry');
  assert.equal(current('retry').seq, 4);
  assert.equal(current('retry').items.length, 4); releaseRetry();
  // A held partial answer that the snapshot completed is not drawn twice.
  client.call = async () => ({ events: [event('streamed', 1)] });
  const releaseStreamed = logs().retain(host, 'streamed'); releases.push(releaseStreamed);
  await logs().open(host, 'streamed');
  const completed = defer(); client.call = () => completed.promise;
  const catching = logs().open(host, 'streamed'); await flush();
  emit(event('streamed', null, 'text.delta', { text: 'partial' }));
  const answer = event('streamed', 2, 'message.assistant', { text: 'complete' });
  emit(answer);
  completed.resolve({ events: [answer] }); await catching;
  assert.deepEqual(current('streamed').items.filter((i) => i.kind === 'assistant').map((i) => i.text), ['complete']);
  releaseStreamed();
  console.log('ok - W05/W07/W08: bounded readers, invalidation, older pages and complete reconnect');

  // Mount Terminal on its own: App must not accidentally own the wall's readers.
  const wallIds = ['wall-a', 'wall-b'];
  localStorage.setItem('rac.terminal.wall', JSON.stringify(wallIds.map((id) => logKey(host, id))));
  patchHost({ chats: wallIds.map((id) => row(id)), status: 'online' });
  const wallHistory = new Map(wallIds.map((id) => [id, [event(id, 1)]]));
  const wallReads = [];
  client.call = async (type, data) => {
    if (type === 'chat.list') return { chats: wallIds.map((id) => row(id)), groups: [] };
    if (type === 'host.projects') return { projects: [] };
    if (type !== 'chat.get') return {};
    wallReads.push(data);
    return { events: wallHistory.get(data.chat_id).filter((e) => e.seq > data.since_seq) };
  };
  const wallView = (source = 'chats') => React.createElement(Terminal, {
    source, onSource() {}, onPeek() {}, onNewChat() {},
  });
  const reconnectWall = async () => {
    await act(async () => {
      client.setStatus('offline');
      client.setStatus('online');
      await flush();
    });
  };
  await act(async () => root.render(wallView('ustabasi')));
  assert.equal(wallReads.length, 0, 'a hidden wall does not open histories on mount');
  await act(async () => root.render(wallView()));
  assert.deepEqual(wallReads.map((r) => r.chat_id).sort(), wallIds);
  const wallAnswer = event('wall-a', 2, 'message.assistant', { text: 'Live wall answer' });
  wallHistory.get('wall-a').push(wallAnswer);
  await act(async () => emit(wallAnswer));
  assert.ok(document.body.textContent.includes('Live wall answer'), 'the mounted wall follows live answers');
  wallHistory.get('wall-a').push(event('wall-a', 3, 'message.assistant', { text: 'Recovered wall answer' }));
  wallReads.length = 0;
  await reconnectWall();
  assert.equal(wallReads.find((r) => r.chat_id === 'wall-a').since_seq, 2);
  assert.ok(document.body.textContent.includes('Recovered wall answer'), 'the mounted wall catches up after reconnect');

  // Dismissing one tile must not release a sibling or another screen's reader.
  let releaseShared;
  await act(async () => { releaseShared = logs().retain(host, 'wall-a'); await flush(); });
  releases.push(releaseShared);
  await act(async () => document.querySelector('[title="Take off the wall"]').click());
  wallReads.length = 0; await reconnectWall();
  assert.deepEqual(wallReads.map((r) => r.chat_id).sort(), wallIds);
  await act(async () => releaseShared());
  wallReads.length = 0; await reconnectWall();
  assert.deepEqual(wallReads.map((r) => r.chat_id), ['wall-b']);

  // Changing the phase filter unmounts the excluded tiles.
  const workingFilter = [...document.querySelectorAll('button')].find((b) => b.textContent.startsWith('Working'));
  assert.ok(workingFilter);
  await act(async () => workingFilter.click());
  wallReads.length = 0; await reconnectWall();
  assert.equal(wallReads.length, 0, 'filtered tiles do not reconnect');
  const allFilter = [...document.querySelectorAll('button')].find((b) => b.textContent.startsWith('All'));
  assert.ok(allFilter);
  await act(async () => allFilter.click());
  wallReads.length = 0; await reconnectWall();
  assert.deepEqual(wallReads.map((r) => r.chat_id), ['wall-b']);

  for (const source of ['shell', 'ustabasi']) {
    await act(async () => root.render(wallView(source)));
    const hidden = current('wall-b');
    const missed = event('wall-b', wallHistory.get('wall-b').at(-1).seq + 1,
      'message.assistant', { text: `Answer during ${source}` });
    wallHistory.get('wall-b').push(missed);
    await act(async () => emit(missed));
    assert.equal(current('wall-b'), hidden, `${source} does not retain hidden wall tiles`);
    wallReads.length = 0; await reconnectWall();
    assert.equal(wallReads.length, 0, `${source} does not request hidden wall history`);
    await act(async () => root.render(wallView()));
    assert.ok(document.body.textContent.includes(`Answer during ${source}`), 'returning to the wall catches up its cached reader');
  }
  await act(async () => root.render(null));
  wallReads.length = 0; await reconnectWall();
  assert.equal(wallReads.length, 0, 'unmounted Terminal releases its readers');

  // A response from a hidden wall cannot publish after it has been released.
  const lateWall = defer();
  client.call = (type) => type === 'chat.get' ? lateWall.promise : Promise.resolve({});
  await act(async () => root.render(wallView()));
  await act(async () => root.render(null));
  const beforeLateWall = current('wall-b');
  await act(async () => lateWall.resolve({ events: [event('wall-b', 10)] }));
  assert.equal(current('wall-b'), beforeLateWall);
  localStorage.removeItem('rac.terminal.wall');
  console.log('ok - W05/W08 Terminal: live answers, reconnect cursor, shared readers, filters, source switches, unmount and late replies');

  // chat.list is not held behind host.info, and broadcasts win over its snapshot.
  const list = defer(), info = defer(), projects = defer();
  client.call = async (type) => {
    if (type === 'chat.list') return list.promise;
    if (type === 'host.info') return info.promise;
    if (type === 'host.projects') return projects.promise;
    return {};
  };
  patchHost({ chats: [row('updated'), row('deleted')], status: 'online' });
  const refreshing = fleet().refresh(host);
  emit({ event: 'chat.updated', data: row('updated', { title: 'new title' }) });
  emit({ event: 'chat.deleted', data: { id: 'deleted' } });
  emit({ event: 'chat.created', data: row('created') });
  list.resolve({ chats: [row('updated'), row('deleted')], groups: [] }); await flush();
  assert.equal(fleet().hosts[host].chats.find((c) => c.id === 'updated').title, 'new title');
  assert.deepEqual(fleet().hosts[host].chats.map((c) => c.id).sort(), ['created', 'updated']);
  emit({ event: 'chat.created', data: row('after-list') });
  projects.resolve({ projects: [] }); info.resolve({}); await refreshing;
  assert.ok(fleet().hosts[host].chats.some((c) => c.id === 'after-list'));
  console.log('ok - W13: independent list response preserves concurrent changes');

  // A later refresh also owns its replies when two refreshes overlap.
  const oldList = defer(); let firstList = true;
  client.call = async (type) => {
    if (type === 'host.projects') return { projects: [] };
    if (type !== 'chat.list') return {};
    if (firstList) { firstList = false; return oldList.promise; }
    return { chats: [row('new-snapshot')], groups: [] };
  };
  const oldRefresh = fleet().refresh(host);
  await fleet().refresh(host);
  oldList.resolve({ chats: [row('stale-snapshot')], groups: [] }); await oldRefresh;
  assert.deepEqual(fleet().hosts[host].chats.map((c) => c.id), ['new-snapshot']);

  const archivedRows = Array.from({ length: 135 }, (_, n) => row(`archive-${n}`, { archived: 1, updated_at: 1000 - n }));
  client.call = async (type, data) => {
    if (type === 'host.projects') return { projects: [] };
    if (type === 'chat.list') return { chats: archivedRows.slice(0, data.archived_limit), groups: [] };
    if (type === 'chat.archived') {
      const remaining = archivedRows.filter((c) => c.updated_at < data.before);
      return { chats: remaining.slice(0, data.limit), more: remaining.length > data.limit };
    }
    return {};
  };
  await fleet().refresh(host);
  while (fleet().hosts[host].archiveMore) await fleet().loadArchive(host);
  assert.equal(fleet().hosts[host].chats.length, 135, 'every archive row beyond the initial hundred is reachable');

  // Archive pages stay isolated per host, merge by id, and preserve changes in flight.
  patchHost({ chats: [], archiveMore: true, archiveCursor: 100 });
  const archive = defer(); let archiveCalls = 0;
  client.call = async (type, data) => {
    assert.equal(type, 'chat.archived'); assert.equal(data.before, 100);
    archiveCalls++; return archive.promise;
  };
  const fetching = fleet().loadArchive(host);
  await fleet().loadArchive(host);
  assert.equal(archiveCalls, 1);
  emit({ event: 'chat.deleted', data: { id: 'old-deleted' } });
  archive.resolve({ chats: [row('old-deleted', { archived: 1, updated_at: 80 }), row('old', { archived: 1, updated_at: 70 })], more: false });
  await fetching;
  assert.ok(!fleet().hosts[host].chats.some((c) => c.id === 'old-deleted'));
  assert.ok(fleet().hosts[host].chats.some((c) => c.id === 'old'));
  assert.equal(fleet().hosts[host].archiveMore, false);
  assert.equal(fleet().hosts[host].archiveCursor, 70);

  patchHost({ archiveMore: true, archiveCursor: 70 });
  useFleet.setState({ focus: host, allHosts: false });
  client.call = async () => ({ chats: [row('oldest', { archived: 1, updated_at: 50 })], more: false });
  await act(async () => root.render(React.createElement(Sidebar, { onSelect() {}, onNewChat() {} })));
  const archiveButton = [...document.querySelectorAll('button')].find((b) => b.textContent.includes('Archive'));
  assert.ok(archiveButton); await act(async () => archiveButton.click());
  assert.ok(document.body.textContent.includes('oldest'));
  await act(async () => root.render(null));
  console.log('ok - W09: archive continuation and mounted archive entrance');

  // A target switch starts immediately even when the previous ticket is pending.
  const runA = defer(), runB = defer(); const runs = [];
  client.call = async (type, data) => {
    assert.equal(type, 'ustabasi.run'); runs.push(data);
    return data.id === 1 ? runA.promise : runB.promise;
  };
  let runState;
  function Watch({ ticket }) { runState = useRun(host, ticket); return null; }
  await act(async () => root.render(React.createElement(Watch, { ticket: 1 })));
  await act(async () => root.render(React.createElement(Watch, { ticket: 2 })));
  assert.deepEqual(runs.map((r) => r.id), [1, 2]);
  await act(async () => runA.resolve({ available: true, cursor: 'a', live: false, caught_up: true, events: [], shots: [{ path: 'a' }] }));
  assert.equal(runState.loading, true); assert.deepEqual(runState.shots, []);
  await act(async () => runB.resolve({ available: true, cursor: 'b', live: true, caught_up: true, events: [], shots: [{ path: 'b' }] }));
  assert.equal(runState.live, true); assert.equal(runState.shots[0].path, 'b');
  await act(async () => root.render(null));
  console.log('ok - W16: an old completed run cannot stop its replacement');

  // Poll overlap does not return the same notices for two browser announcements.
  useInbox.setState({ items: [], last: {} });
  client.call = async () => ({ available: true, items: [{ id: 1, ts: 1 }], last: 1 });
  assert.deepEqual(await useInbox.getState().poll(), []);
  const notices = defer(); let noticeCalls = 0;
  client.call = async () => { noticeCalls++; return notices.promise; };
  const poll = useInbox.getState().poll();
  assert.deepEqual(await useInbox.getState().poll(), []);
  assert.equal(noticeCalls, 1);
  notices.resolve({ available: true, items: [{ id: 1, ts: 1 }, { id: 2, ts: 2 }, { id: 2, ts: 2 }], last: 2 });
  assert.deepEqual((await poll).map((n) => n.id), [2]);
  client.call = async () => ({ available: true, items: [{ id: 1, ts: 1 }], last: 1 });
  assert.deepEqual(await useInbox.getState().poll(), []);
  assert.equal(useInbox.getState().last[host], 2);
  console.log('ok - W18: one poll per host, new identities only, monotonic cursor');

  // A question Hermes had for a while and then handed over: older by id than
  // what the reader has seen, and still fetched, announced and counted.
  const at = 1766500000;
  useInbox.setState({ items: [], last: {}, seen: { [host]: 7 } });          // an id, from an earlier panel
  const asked = [];
  const kept = [{ id: 9, ts: at }, { id: 6, ts: at - 60 }];
  client.call = async (_type, d) => { asked.push(d.after); return { available: true, items: kept, last: 7 }; };
  await useInbox.getState().poll();
  assert.equal(unread(useInbox.getState().items, useInbox.getState().seen), 1);
  useInbox.getState().markSeen();
  assert.equal(unread(useInbox.getState().items, useInbox.getState().seen), 0);
  client.call = async (_type, d) => { asked.push(d.after); return { available: true, items: [{ id: 9, ts: at }, { id: 8, ts: at + 60 }], last: 9 }; };
  assert.deepEqual((await useInbox.getState().poll()).map((n) => n.id), [8]);
  assert.deepEqual(asked, [0, 7]);
  assert.equal(unread(useInbox.getState().items, useInbox.getState().seen), 1);
  console.log('ok - a question handed over late is fetched, announced and counted');

  // Count renders while two background readers stream. The root and fleet
  // subscribers should see neither token stream; each selected reader sees its own.
  client.call = async (_type, data) => ({ events: data?.chat_id ? [event(data.chat_id, 1)] : [] });
  const releaseA = logs().retain(host, 'stream-a'), releaseB = logs().retain(host, 'stream-b');
  releases.push(releaseA, releaseB);
  await logs().open(host, 'stream-a'); await logs().open(host, 'stream-b');
  useFleet.setState({ ready: true, boot() {}, call: async () => ({}) });
  let rootRenders = 0, aRenders = 0;
  function Shell() { rootRenders++; return React.createElement(App); }
  function Selected() { useLogs((s) => s.logs[logKey(host, 'stream-a')]); aRenders++; return null; }
  let fleetNotifications = 0;
  const unsubscribe = useFleet.subscribe(() => fleetNotifications++);
  await act(async () => root.render(React.createElement(React.Fragment, null,
    React.createElement(React.Profiler, { id: 'app', onRender: () => rootRenders++ }, React.createElement(Shell)),
    React.createElement(Selected))));
  const beforeRoot = rootRenders, beforeA = aRenders;
  fleetNotifications = 0;
  for (let n = 0; n < 8; n++) await act(async () => {
    emit(event('stream-a', null, 'text.delta', { text: 'a' }));
    emit(event('stream-b', null, 'text.delta', { text: 'b' }));
  });
  assert.equal(fleetNotifications, 0);
  assert.equal(rootRenders, beforeRoot);
  assert.equal(aRenders - beforeA, 8);
  unsubscribe();
  await act(async () => root.render(null)); releaseA(); releaseB();
  console.log('ok - W06: 16 background deltas, zero fleet notifications or shell commits, 8 selected renders');

  delayed = defer(); client.call = () => delayed.promise;
  const removed = logs().open(host, 'removed'); await flush();
  useFleet.setState((s) => ({ hosts: {}, order: [], focus: null }));
  delayed.resolve({ events: [event('removed', 1)] }); await removed;
  assert.equal(Object.keys(logs().logs).filter((k) => k.startsWith(`${host}/`)).length, 0);
} finally {
  if (!unmounted) { await act(async () => root.unmount()); unmounted = true; }
  for (const release of releases) release();
  client.disconnect(); dom.window.close();
}
