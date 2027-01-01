#!/usr/bin/env node
/** The Dashboard's floating chat for what agents are asking, mounted and used.
 *
 *     cd web && node scripts/test-asking.mjs
 *
 *  The whole panel in jsdom, as `test-drive.mjs` mounts it, with a fake
 *  transport that records every request. A question arrives on the board and
 *  the window opens by itself; an answer is typed and sent; the board moves the
 *  way the queue moves it — back to work, then a follow-up, then finished — and
 *  what is on screen and what went out are read after each step.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'asking');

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
  '--outDir', '.test-build/asking', '--rootDir', '.',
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

// Images are imported as modules; under Node each is its path, as in test-drive.mjs.
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── a document ──────────────────────────────────────────────────────────────

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/', pretendToBeVisual: true,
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
if (!globalThis.ResizeObserver) {
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  w.ResizeObserver = globalThis.ResizeObserver;
}
if (!w.Element.prototype.scrollIntoView) w.Element.prototype.scrollIntoView = function () {};
if (!globalThis.IntersectionObserver) {
  globalThis.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} };
  w.IntersectionObserver = globalThis.IntersectionObserver;
}
process.on('unhandledRejection', () => {});

// ── the panel ───────────────────────────────────────────────────────────────

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { App } = await load('src/App.js');
const { useFleet } = await load('src/lib/fleet.js');
const { useDivanStore, answered } = await load('src/lib/divan.js');
const { useAsking, NO_ASK, points, sync, pending } = await load('src/lib/asking.js');
const { setThemeChoice } = await load('src/lib/theme.js');
const { boards } = await import(pathToFileURL(join(web, 'scripts', 'overview-fixture.js')).href);
const { host: fixtureHost, chat: fakeChat } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);
const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act;

const NOW = Math.floor(Date.now() / 1000);

/** The question the screenshot shows, as the queue wrote it: a list on one
 *  line, one point made twice word for word. */
const STRIX = '- Can you sign in to ChatGPT once on the Mac, so the Strix scan runs on your ChatGPT subscription? '
  + '- If you would rather not sign in, should I use a paid API key for this scan? '
  + '- Can you sign in to ChatGPT once on the Mac, so the Strix scan runs on your ChatGPT subscription?';
const FOLLOW = 'Got it. Should the scan also cover the staging site?';
/** Triage's question on #276 (23 Dec 2026), translated, as the queue's record now keeps it:
 *  whole. The record used to hold the push's cut, `- …will you leave the lid open…`, and this
 *  window showed that with nothing to say what it was about. */
const Q276 = "The Mac's lid is closed and it has nowhere to play sound, so the phone app closes at the "
  + 'first tap in the test; will you leave the lid open until the tests end, plug in headphones '
  + 'or a speaker, or shall we install a virtual sound output?';

/** The two boards, with the studio's ticket asking the screenshot's question
 *  and the mini's ticket asking one of its own. `edit` moves a card the way the
 *  queue's mirror moves it. */
let studioCard = { agent_status: 'asking', agent_status_at: NOW - 600, agent_detail: STRIX };
let miniCard = { agent_status: 'asking', agent_status_at: NOW - 300, agent_detail: 'Which region should the API deploy to?' };
const snaps = () => {
  const [studio, mini] = boards(NOW).busy;
  const s = structuredClone(studio.snap);
  const m = structuredClone(mini.snap);
  s.cards = s.cards.map((c) => (c.id === 'k2' ? { ...c, title: 'Security scan', ...studioCard } : c));
  m.cards = m.cards.map((c) => (c.id === 'm1' ? { ...c, ...miniCard } : c));
  return { studio: answered(s, NOW), mini: answered(m, NOW) };
};
const board = async () => { await act(async () => { useDivanStore.setState({ snaps: snaps() }); }); await settle(); };

const asked = [];
/** The chat that holds a structured question and an approval. */
let qchat = fakeChat({ id: 'q1', title: 'Pick a pricing model', status: 'awaiting_approval', updated_at: NOW - 120 });
const studioHost = () => {
  const h = fixtureHost();
  return {
    ...h,
    chats: [
      ...h.chats.map((c) => ({ ...c, status: c.status === 'awaiting_approval' ? 'idle' : c.status })),
      ...(qchat ? [qchat] : []),
    ],
  };
};
const chats = async () => {
  await act(async () => { useFleet.setState((s) => ({ hosts: { ...s.hosts, studio: studioHost() } })); });
  await settle();
};
useFleet.setState({
  hosts: { studio: studioHost(), mini: { ...fixtureHost(), chats: [] } },
  order: ['studio', 'mini'], focus: 'studio', ready: true,
  call: async (key, type, data) => {
    asked.push({ key, type, data });
    if (type === 'divan.snapshot') throw new Error('not in this check');
    if (type === 'chat.get') return { events: [], more: false };
    if (type.startsWith('ustabasi.')) return { ok: true, message: 'noted' };
    return {};
  },
});
useDivanStore.setState({ snaps: snaps() });
setThemeChoice('dark');

const doc = w.document;
let root = createRoot(doc.getElementById('root'));
const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => {}); };
const mount = async () => {
  await act(async () => { root.render(React.createElement(App)); });
  await settle();
};
const reload = async () => {
  await act(async () => { root.unmount(); });
  // What a reload keeps is what was written down; the store is read back from it.
  const kept = JSON.parse(w.localStorage.getItem('rac.asking') || 'null');
  useAsking.setState({ ...NO_ASK, ...kept });
  root = createRoot(doc.getElementById('root'));
  await mount();
};
await mount();

const win = () => doc.querySelector('[data-asking-window]');
const winId = () => win()?.getAttribute('data-asking-window') ?? null;
const tabs = () => [...doc.querySelectorAll('[data-asking-tab]')];
const tab = (id) => doc.querySelector(`[data-asking-tab="${id}"]`);
const lines = () => [...(win()?.querySelectorAll('[data-asking-line]') ?? [])].map((e) => e.getAttribute('data-asking-line'));
const row = (id) => doc.querySelector(`[data-asking-row="${id}"]`);
const notes = () => asked.filter((a) => a.type === 'ustabasi.note');
const click = async (el) => { await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); }); await settle(); };
const btn = (label, within = doc) => [...within.querySelectorAll('button')].find((b) => (b.textContent ?? '').trim() === label
  || b.getAttribute('aria-label') === label) ?? null;
const typeAndSend = async (text) => {
  const input = win().querySelector('input[type="text"]');
  await act(async () => {
    Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set.call(input, text);
    input.dispatchEvent(new w.Event('input', { bubbles: true }));
  });
  await act(async () => {
    input.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  });
  await settle();
};
const body = () => doc.body.textContent ?? '';

// ── 1 ───────────────────────────────────────────────────────────────────────

group('a pending question opens itself as a floating chat on the Dashboard');
{
  const w1 = win();
  const said = w1?.textContent ?? '';
  const items = [...(w1?.querySelectorAll('[data-asking-line="agent"] li') ?? [])].map((li) => li.textContent);
  ok('the window is open over the Dashboard with no navigation',
    !!w1 && w.location.pathname === '/' && !!doc.querySelector('h1.dv-greet'), `${winId()} ${w.location.pathname}`);
  ok('…the oldest question first, with the project and the agent in its head',
    winId() === 'studio:k2' && said.includes('Quire · Engineering') && said.includes('Coder') && said.includes('asking'),
    said.slice(0, 200));
  ok('…the whole question, each point once, as a list',
    items.length === 2 && items[0].startsWith('Can you sign in') && items[1].startsWith('If you would rather'),
    JSON.stringify(items));
  ok('Needs you holds a one-line row for it, not a second copy of the question',
    !!row('studio:k2') && !row('studio:k2').textContent.includes('Strix')
      && body().split('If you would rather not sign in').length - 1 === 1, row('studio:k2')?.textContent);
  ok('every pending request has its own tab: two tickets on two machines and the chat holding a request',
    tabs().map((t) => t.getAttribute('data-asking-tab')).join(' ') === 'studio:k2 mini:m1 chat:studio:q1',
    tabs().map((t) => t.getAttribute('data-asking-tab')).join(' '));
}

// ── 2 ───────────────────────────────────────────────────────────────────────

group('an answer goes to the ticket that asked, once, and the chat stays open');
{
  asked.length = 0;
  await typeAndSend('Use the API key in the keychain for now');
  const sent = notes();
  ok('one ustabasi.note, to the studio, on ticket 42, with the words typed',
    sent.length === 1 && sent[0].key === 'studio' && sent[0].data.id === 42
      && sent[0].data.text === 'Use the API key in the keychain for now', JSON.stringify(sent));
  ok('the window is still open on the same conversation, the answer under the question',
    winId() === 'studio:k2' && lines().join(',') === 'agent,you', lines().join(','));
}

// ── 3 ───────────────────────────────────────────────────────────────────────

group('answered, the asking state clears while the conversation stays');
{
  studioCard = { agent_status: 'running', agent_status_at: NOW - 30, agent_detail: '' };
  await board();
  ok('the row leaves Needs you and the tab says it is working',
    !row('studio:k2') && tab('studio:k2')?.getAttribute('data-phase') === 'working',
    `${!!row('studio:k2')} ${tab('studio:k2')?.getAttribute('data-phase')}`);
  ok('the window has not closed: the ticket working is not the exchange ending',
    winId() === 'studio:k2' && /working with your answer/.test(win().textContent), win()?.textContent?.slice(-120));
  // The same snapshot read again, as the next poll reads it.
  await board();
  ok('a poll that changed nothing changes nothing', lines().join(',') === 'agent,you' && tabs().length === 3);
}

group('a follow-up arrives in the same chat');
{
  studioCard = { agent_status: 'asking', agent_status_at: NOW - 10, agent_detail: FOLLOW };
  await board();
  ok('the follow-up is under the answer, in the same window, with no new tab',
    winId() === 'studio:k2' && lines().join(',') === 'agent,you,agent' && win().textContent.includes(FOLLOW)
      && tabs().length === 3, `${winId()} ${lines()} ${tabs().length}`);
  await board();
  await reload();
  ok('neither the next poll nor a reload draws it twice',
    winId() === 'studio:k2' && lines().join(',') === 'agent,you,agent'
      && win().textContent.split(FOLLOW).length - 1 === 1 && tabs().length === 3,
    `${lines()} ${tabs().length}`);
  asked.length = 0;
  await typeAndSend('Yes, staging too');
  ok('answering the follow-up is one more note to the same ticket, and the window stays',
    notes().length === 1 && notes()[0].data.id === 42 && notes()[0].key === 'studio' && winId() === 'studio:k2'
      && lines().join(',') === 'agent,you,agent,you', `${JSON.stringify(notes())} ${lines()}`);
}

// ── 4 ───────────────────────────────────────────────────────────────────────

group('putting it away and closing it are the reader’s, and it can always come back');
{
  studioCard = { agent_status: 'asking', agent_status_at: NOW - 5, agent_detail: 'Last one: weekly or daily scans?' };
  await board();
  await click(btn('Put this away', win()));
  ok('– puts the window away; the tab stays and the row under Needs you stays',
    winId() !== 'studio:k2' && !!tab('studio:k2') && !!row('studio:k2'), `${winId()}`);
  await click(tab('studio:k2').querySelector('button, [role="button"]') ?? tab('studio:k2').firstElementChild);
  ok('…and its tab opens it again', winId() === 'studio:k2', winId());
  await click(btn('Close', win()));
  ok('× closes it: no window, no tab, but still waiting under Needs you',
    winId() !== 'studio:k2' && !tab('studio:k2') && !!row('studio:k2'), `${winId()} ${!!tab('studio:k2')}`);
  await board();
  await reload();
  ok('a closed question does not jump back on the next poll or a reload', !tab('studio:k2') && !!row('studio:k2'));
  await click(btn('Reply', row('studio:k2')));
  ok('Reply on the row reopens it as the open window', winId() === 'studio:k2', winId());
}

// ── 5 ───────────────────────────────────────────────────────────────────────

group('several questions are each their own, and an answer cannot cross over');
{
  await click(tab('mini:m1').firstElementChild);
  const said = win()?.textContent ?? '';
  asked.length = 0;
  await typeAndSend('eu-west-1');
  const sent = notes();
  ok('the mini’s tab opens the mini’s question, and its answer goes to the mini’s ticket only',
    winId() === 'mini:m1' && said.includes('Which region') && !said.includes('weekly or daily')
      && sent.length === 1 && sent[0].key === 'mini' && sent[0].data.id === 44 && sent[0].data.text === 'eu-west-1',
    `${winId()} ${JSON.stringify(sent)}`);
  await click(tab('studio:k2').firstElementChild);
  ok('…and the studio’s conversation did not get the mini’s answer',
    winId() === 'studio:k2' && !win().textContent.includes('eu-west-1'), win()?.textContent?.slice(-120));
}

group('a chat holding a structured question and an approval answers through its own handlers');
{
  // The chat's timeline as the computer holds it: a structured question and
  // an approval, both open. Seeded rather than fetched: the timeline reaches a
  // computer through its socket, and there is none here.
  const { useLogs, logKey, apply } = await load('src/lib/timeline.js');
  const evs = [
    { seq: 1, event: 'message.user', chat_id: 'q1', ts: NOW - 200, data: { text: 'Price the plans', attachments: [] } },
    { seq: 2, event: 'approval.request', chat_id: 'q1', ts: NOW - 150, data: {
      request_id: 'rq', tool: 'AskUserQuestion', preview: 'Which model?',
      input: { kind: 'user_input', questions: [{ id: 'model', question: 'Which pricing model?',
                                                  options: [{ label: 'Seats' }, { label: 'Usage' }] }] } } },
    { seq: 3, event: 'approval.request', chat_id: 'q1', ts: NOW - 140, data: {
      request_id: 'rb', tool: 'Bash', preview: 'npm run price-check', input: { command: 'npm run price-check' } } },
  ];
  await act(async () => {
    useLogs.setState({ logs: { [logKey('studio', 'q1')]: {
      items: evs.reduce((acc, ev) => apply(acc, ev), []), seq: 3, truncated: false, busy: false,
      pending: [], loading: false, error: null,
    } } });
  });
  await click(tab('chat:studio:q1').firstElementChild);
  const here = win();
  ok('the chat’s window is the chat: its question form and its approval are in it',
    winId() === 'chat:studio:q1' && !!here.querySelector('form') && here.textContent.includes('Which pricing model?')
      && !!btn('Allow', here), here?.textContent?.slice(0, 160));
  asked.length = 0;
  // An approval card's answers are pressed once it has been on screen a moment.
  const { APPROVAL_SETTLE_MS } = await load('src/components/Timeline.js');
  await act(() => new Promise((r) => setTimeout(r, APPROVAL_SETTLE_MS + 50)));
  await click([...here.querySelectorAll('form button')].find((b) => b.textContent.includes('Usage')));
  await click(btn('Submit answers', here));
  await click(btn('Allow', here));
  const responses = asked.filter((a) => a.type === 'approval.respond');
  ok('the form answers request rq once with its answers, Allow answers rb once, both on chat q1, and nothing goes to a ticket',
    responses.length === 2
      && responses[0].data.chat_id === 'q1' && responses[0].data.request_id === 'rq' && responses[0].data.decision === 'allow'
      && JSON.stringify(responses[0].data.response) === JSON.stringify({ answers: { model: { answers: ['Usage'] } } })
      && responses[1].data.chat_id === 'q1' && responses[1].data.request_id === 'rb' && responses[1].data.decision === 'allow'
      && !notes().length && winId() === 'chat:studio:q1',
    JSON.stringify(asked));
}

// ── 6 ───────────────────────────────────────────────────────────────────────

group('it closes by itself only when the agent says the exchange is over');
{
  await click(tab('studio:k2').firstElementChild);
  // He answers the last question (a window he never wrote in closes as soon
  // as its question is no longer asked of him: section 8).
  await typeAndSend('Weekly');
  miniCard = { agent_status: 'cancelled', agent_status_at: NOW - 2, agent_detail: '' };
  studioCard = { agent_status: 'running', agent_status_at: NOW - 2, agent_detail: '' };
  await board();
  ok('a withdrawn request clears its asking state and says so, and is left for the reader to close',
    !row('mini:m1') && tab('mini:m1')?.getAttribute('data-phase') === 'withdrawn', tab('mini:m1')?.getAttribute('data-phase'));
  ok('the studio ticket back at work, where he answered, still has its window', winId() === 'studio:k2');
  studioCard = { agent_status: 'verified', agent_status_at: NOW - 1, agent_detail: '', column: 'done' };
  await board();
  ok('the ticket finished and verified — the agent’s own word that it has what it needed — and the window closes',
    !tab('studio:k2') && winId() !== 'studio:k2' && !row('studio:k2'), `${winId()} ${!!tab('studio:k2')}`);
}

group('a chat window stays while its finished turn is unread, closes once read, and opens again on a new request');
{
  await click(btn('Close', win()));
  ok('(the chat window chat:studio:q1 is open)',
    winId() === 'chat:studio:q1' && !!tab('chat:studio:q1'), `${winId()} ${!!tab('chat:studio:q1')}`);
  qchat = { ...qchat, status: 'idle', done_at: NOW - 10, seen_at: NOW - 60 };
  await chats();
  ok('turning idle with done_at newer than seen_at leaves both its tab and its window',
    winId() === 'chat:studio:q1' && !!tab('chat:studio:q1') && tab('chat:studio:q1')?.getAttribute('data-phase') === 'quiet',
    `${winId()} ${tab('chat:studio:q1')?.getAttribute('data-phase')}`);
  qchat = { ...qchat, seen_at: NOW - 10 };
  await chats();
  ok('once the chat list reports seen_at >= done_at, both window and tab close with no click',
    !win() && !tab('chat:studio:q1') && useAsking.getState().closed['chat:studio:q1'] === undefined,
    `${winId()} ${!!tab('chat:studio:q1')} ${JSON.stringify(useAsking.getState().closed)}`);
  qchat = { ...qchat, status: 'awaiting_approval' };
  await chats();
  ok('going awaiting_approval again after an auto-close opens its window again',
    winId() === 'chat:studio:q1' && !!tab('chat:studio:q1'), `${winId()} ${!!tab('chat:studio:q1')}`);

  await act(async () => {
    w.innerWidth = 1440;
    w.dispatchEvent(new w.Event('resize'));
    w.history.pushState(null, '', '/chats');
    w.dispatchEvent(new w.PopStateEvent('popstate', { state: null }));
  });
  await settle();
  const room = () => parseInt(doc.querySelector('[data-chat-column]')?.style.paddingRight || '0', 10);
  ok('on the Chat place, useAskingRoom holds right-side room while the chat window is open',
    winId() === 'chat:studio:q1' && room() > 0, `${winId()} paddingRight=${room()}`);
  qchat = { ...qchat, status: 'idle', archived: 1 };
  await chats();
  ok('archiving the chat removes its open window and tab and releases useAskingRoom padding',
    !win() && !tab('chat:studio:q1') && room() === 0, `${winId()} ${!!tab('chat:studio:q1')} paddingRight=${room()}`);
  qchat = { ...qchat, status: 'awaiting_approval', archived: 0 };
  await chats();
  ok('(the chat window reopens when unarchived and awaiting_approval)',
    winId() === 'chat:studio:q1' && room() > 0, `${winId()} paddingRight=${room()}`);
  qchat = null;
  await chats();
  ok('removing the chat from an online host’s loaded list removes its open window and tab and releases padding',
    !win() && !tab('chat:studio:q1') && room() === 0, `${winId()} ${!!tab('chat:studio:q1')} paddingRight=${room()}`);
}

// ── 7 ───────────────────────────────────────────────────────────────────────

group('a long question is drawn whole in the window, its context first and nothing cut in front');
{
  await act(async () => {
    w.history.pushState(null, '', '/');
    w.dispatchEvent(new w.PopStateEvent('popstate', { state: null }));
  });
  studioCard = { agent_status: 'asking', agent_status_at: NOW, agent_detail: `- ${Q276}` };
  await board();
  if (winId() !== 'studio:k2' && row('studio:k2')) await click(btn('Reply', row('studio:k2')));
  const said = [...(win()?.querySelectorAll('[data-asking-line="agent"]') ?? [])].pop();
  const text = said?.lastElementChild?.textContent ?? '';
  ok('the ticket asking it has its window open', winId() === 'studio:k2', winId());
  ok('…and the window says the question word for word, with no ellipsis in front of it',
    text === Q276 && !text.startsWith('…') && !said.querySelector('li'), JSON.stringify(text));
}

// ── the rules, without a document ───────────────────────────────────────────

group('the rules');
{
  ok('points: a list on one line is split, a repeated point dropped, a wrapped line kept with its point',
    JSON.stringify(points('- A one? - B two? - A one?')) === JSON.stringify(['A one?', 'B two?'])
      && JSON.stringify(points('- first point that\nwraps here.\n- second.')) === JSON.stringify(['first point that wraps here.', 'second.']));
  const view = (await load('src/lib/divan.js')).merge(
    Object.entries(snaps()).map(([key, state]) => ({ key, name: key, state })), NOW);
  const list = pending(view, {});
  const once = sync(NO_ASK, list, view, NOW);
  ok('sync is idempotent: the same input twice is the same state', sync(once, list, view, NOW) === once);

  const other = fakeChat({ id: 'c1', status: 'idle' });
  const ask = fakeChat({ id: 'q9', title: 'Deploy check', status: 'awaiting_approval', updated_at: NOW - 60 });
  const hostsFor = (cs, status = 'online') => ({ studio: { status, chats: cs } });
  const syncChats = (state, h) => sync(state, pending(view, h), view, NOW, h);
  const hasQ9 = (s) => s.threads.some((t) => t.id === 'chat:studio:q9');
  const openState = syncChats(NO_ASK, hostsFor([other, ask]));
  ok('sync: an asking chat opens a chat thread', hasQ9(openState));
  const unread = syncChats(openState, hostsFor([other, { ...ask, status: 'idle', done_at: NOW - 10, seen_at: NOW - 30 }]));
  ok('sync: an idle chat with done_at newer than seen_at stays', hasQ9(unread));
  const readEq = syncChats(openState, hostsFor([other, { ...ask, status: 'idle', done_at: NOW - 10, seen_at: NOW - 10 }]));
  const readAfter = syncChats(openState, hostsFor([other, { ...ask, status: 'idle', done_at: NOW - 10, seen_at: NOW - 5 }]));
  ok('sync: the same chat with seen_at >= done_at is dropped without recording closed',
    !hasQ9(readEq) && !hasQ9(readAfter) && readEq.closed['chat:studio:q9'] === undefined);
  const archived = syncChats(openState, hostsFor([other, { ...ask, status: 'idle', archived: 1, done_at: NOW - 10, seen_at: NOW - 30 }]));
  ok('sync: an archived chat is dropped', !hasQ9(archived));
  const goneOnline = syncChats(openState, hostsFor([other], 'online'));
  ok('sync: a chat missing from an online computer’s loaded list is dropped', !hasQ9(goneOnline));
  const goneOffline = syncChats(openState, hostsFor([other], 'offline'));
  const notLoaded = syncChats(openState, hostsFor([], 'online'));
  ok('sync: a chat missing while its computer is offline (or before its list has loaded) stays',
    hasQ9(goneOffline) && hasQ9(notLoaded));
  const awaitingSeen = syncChats(openState, hostsFor([other, { ...ask, status: 'awaiting_approval', done_at: NOW - 20, seen_at: NOW - 10 }]));
  const runningSeen = syncChats(openState, hostsFor([other, { ...ask, status: 'running', done_at: NOW - 20, seen_at: NOW - 10 }]));
  const bgSeen = syncChats(openState, hostsFor([other, {
    ...ask, status: 'idle', done_at: NOW - 20, seen_at: NOW - 10,
    bg: [{ id: 'b1', kind: 'local_bash', label: 'npm test', since: NOW - 15 }],
  }]));
  const noDoneAt = syncChats(openState, hostsFor([other, { ...ask, status: 'idle', done_at: null, seen_at: NOW }]));
  ok('sync: a chat that is awaiting_approval, running, has a background task, or has no done_at stays even when seen',
    hasQ9(awaitingSeen) && hasQ9(runningSeen) && hasQ9(bgSeen) && hasQ9(noDoneAt));
}

// ── 8 · a question Hermes still has (23 Dec 2026) ───────────────────────────
// The owner: "if I am not really needed, I do not want to see it." A ticket
// that blocks goes to a hidden queue chat first; until Hermes hands the
// question over, the daemon writes the card `running` and the bell's
// notification `held` (daemon/divan/server.py `_holds`).

const { announce, unread } = await load('src/lib/inbox.js');
const { TicketPage } = await load('src/screens/Ticket.js');
const { TicketChat } = await load('src/components/TicketChat.js');
const { setLangPref } = await load('src/lib/i18n.js');
const { resetPacks } = await load('src/lib/lang.js');

group('a question Hermes still has opens no window and raises no banner');
{
  await act(async () => { useAsking.setState({ ...NO_ASK }); });
  studioCard = { agent_status: 'running', agent_status_at: NOW, agent_detail: '' };
  miniCard = { agent_status: 'running', agent_status_at: NOW, agent_detail: '' };
  await board();
  ok('no window, no tab and no row under Needs you for it',
    !win() && !tabs().length && !row('studio:k2'), `${winId()} ${tabs().length}`);
  const raised = [];
  globalThis.Notification = class { constructor(title, o) { raised.push(title); } static permission = 'granted'; };
  const notice = { id: 9, ticket: 42, ts: NOW, kind: 'blocked', headline: '#42 ⛔', body: Q276, title: 'Sound in tests',
                   status: 'blocked', project: null, host: 'studio' };
  announce(notice, () => {});
  ok('once it is handed over, the bell counts it and raises a browser banner',
    raised.length === 1 && unread([notice], {}) === 1, JSON.stringify(raised));
  delete globalThis.Notification;
}

group('a window he never wrote in closes once its question is no longer asked of him; one he wrote in stays');
{
  studioCard = { agent_status: 'asking', agent_status_at: NOW + 1, agent_detail: STRIX };
  miniCard = { agent_status: 'asking', agent_status_at: NOW + 1, agent_detail: 'Which region should the API deploy to?' };
  await board();
  if (winId() !== 'mini:m1') await click(tab('mini:m1').firstElementChild);
  await typeAndSend('eu-west-1');
  ok('(both windows are open, and he answered the mini’s)',
    !!tab('studio:k2') && !!tab('mini:m1') && lines().join(',') === 'agent,you', `${tabs().length} ${lines()}`);
  // Hermes settled the studio's; the mini's goes back to work with his answer.
  studioCard = { agent_status: 'running', agent_status_at: NOW + 2, agent_detail: '' };
  miniCard = { agent_status: 'running', agent_status_at: NOW + 2, agent_detail: '' };
  await board();
  ok('the studio’s window closes by itself, and is not remembered as closed',
    !tab('studio:k2') && useAsking.getState().closed['studio:k2'] === undefined,
    `${!!tab('studio:k2')} ${JSON.stringify(useAsking.getState().closed)}`);
  ok('the mini’s, where he wrote, stays open on its conversation',
    winId() === 'mini:m1' && tab('mini:m1')?.getAttribute('data-phase') === 'working' && lines().join(',') === 'agent,you',
    `${winId()} ${lines()}`);
  studioCard = { agent_status: 'asking', agent_status_at: NOW + 3, agent_detail: FOLLOW };
  await board();
  ok('a question handed to him later opens the studio’s window again', !!tab('studio:k2'));
}

group('a held question is on the card and the ticket for whoever opens them, and an answer reaches the ticket');
{
  const view = (await load('src/lib/divan.js')).merge(
    Object.entries(snaps()).map(([key, state]) => ({ key, name: key, state })), NOW);
  const card = { ...view.cards.find((c) => c.host === 'studio' && c.id === 'k2'),
                 agent_status: 'running', agent_detail: '' };
  const held = { id: 42, title: 'Sound in tests', status: 'running', held: true, stage: 'worker', round: 1,
                 repo: '/x/quire', project: 'quire', branch: null, created_at: NOW - 900, updated_at: NOW,
                 started_at: NOW - 800, round_started_at: NOW - 800, finished_at: NOW - 60, git: null,
                 goal: 'g', done_criteria: [], escalation: `- ${Q276}`, ask: Q276, verdict: null, notes: [],
                 note_count: 0, last_event: null };
  const box = doc.createElement('div');
  doc.body.appendChild(box);
  const page = createRoot(box);
  await act(async () => {
    page.render(React.createElement(TicketPage, {
      card, project: null, index: 0, now: NOW, onProject: () => {},
      opened: { full: null, ticket: held, error: null },
    }));
  });
  await settle();
  const ENGLISH = 'Hermes is looking at this question; you can answer it here too.';
  ok('the card page shows the question whole, under a line saying Hermes is on it',
    box.querySelector('[data-held]')?.textContent === ENGLISH
      && box.querySelector('.dv-wait-q')?.textContent === Q276, box.querySelector('[data-asking]')?.textContent);
  asked.length = 0;
  const say = box.querySelector('#t-say');
  await act(async () => {
    Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set.call(say, 'Install the virtual output');
    say.dispatchEvent(new w.Event('input', { bubbles: true }));
  });
  await act(async () => { say.form.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })); });
  await settle();
  ok('an answer typed there is a note on that ticket',
    notes().length === 1 && notes()[0].key === 'studio' && notes()[0].data.id === 42
      && notes()[0].data.text === 'Install the virtual output', JSON.stringify(notes()));
  await act(async () => { page.unmount(); });

  const noted = [];
  const chatAt = async () => {
    const box2 = doc.createElement('div');
    doc.body.appendChild(box2);
    const r = createRoot(box2);
    await act(async () => {
      r.render(React.createElement(TicketChat, {
        t: held, tone: { color: '#888', wash: '#222', edge: '#333' }, hostKey: 'studio', onClose: () => {},
        onNote: async (text) => { noted.push(text); return 'noted'; },
      }));
    });
    await settle();
    return { box2, r };
  };
  const { box2, r } = await chatAt();
  ok('the ticket view shows it too, with the same line, and says an answer goes straight back',
    box2.querySelector('[data-held]')?.textContent === ENGLISH && box2.textContent.includes(Q276)
      && box2.textContent.includes('straight away'), box2.textContent.slice(0, 300));
  const input = box2.querySelector('textarea');
  await act(async () => {
    Object.getOwnPropertyDescriptor(w.HTMLTextAreaElement.prototype, 'value').set.call(input, 'Lid open');
    input.dispatchEvent(new w.Event('input', { bubbles: true }));
  });
  await act(async () => {
    input.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  });
  await settle();
  ok('…and its answer goes out as a note', noted.join() === 'Lid open', JSON.stringify(noted));
  await act(async () => { r.unmount(); });

  // In Turkish, from the machine's own pack where it has one (the words are
  // never in this repository).
  const require = (await import('node:module')).createRequire(import.meta.url);
  const real = require('../../scripts/lang.cjs').load('tr', 'web/i18n');
  if (real?.strings?.ticketHermesIsOnIt) {
    setLangPref('tr');
    resetPacks({ tr: { 'web/i18n': real } });
    const tr = await chatAt();
    ok('…and in Turkish, the pack’s line', tr.box2.querySelector('[data-held]')?.textContent === real.strings.ticketHermesIsOnIt,
      tr.box2.querySelector('[data-held]')?.textContent);
    await act(async () => { tr.r.unmount(); });
    setLangPref('en');
    resetPacks({});
  } else {
    console.log('  · (no Turkish pack on this machine: the Turkish line is not checked)');
  }
}

// ── 9 · what is typed and not sent yet ──────────────────────────────────────

group('an answer being written is its ticket’s, and is kept until it has gone');
{
  await act(async () => { useAsking.setState({ ...NO_ASK }); });
  studioCard = { agent_status: 'asking', agent_status_at: NOW + 20, agent_detail: STRIX };
  miniCard = { agent_status: 'asking', agent_status_at: NOW + 20, agent_detail: 'Deploy to eu-west-1, or us-east-1?' };
  await board();
  const box = () => win()?.querySelector('input[type="text"]');
  const type = async (text) => {
    await act(async () => {
      Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set.call(box(), text);
      box().dispatchEvent(new w.Event('input', { bubbles: true }));
    });
  };
  const enter = async () => {
    await act(async () => { box().dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
    await settle();
  };
  if (winId() !== 'studio:k2') await click(tab('studio:k2').firstElementChild);
  await type('Sign in with the team account, not');
  await click(tab('mini:m1').firstElementChild);
  ok('another ticket’s window opens with its own empty box', winId() === 'mini:m1' && box()?.value === '', box()?.value);
  await type('Whichever is closer to');
  await click(tab('studio:k2').firstElementChild);
  ok('the first ticket’s half answer is there again when its tab is opened',
    winId() === 'studio:k2' && box()?.value === 'Sign in with the team account, not', box()?.value);
  await click(btn('Put this away', win()));
  await click(tab('studio:k2').firstElementChild);
  ok('…and when the window comes back after being put away', box()?.value === 'Sign in with the team account, not', box()?.value);

  // The question is settled somewhere else while the answer is half written.
  studioCard = { agent_status: 'running', agent_status_at: NOW + 21, agent_detail: '' };
  await board();
  ok('a window with an answer typed in it does not close by itself', winId() === 'studio:k2' && !!tab('studio:k2'),
    `${winId()} ${!!tab('studio:k2')}`);
  studioCard = { agent_status: 'asking', agent_status_at: NOW + 22, agent_detail: FOLLOW };
  await board();

  const fleetCall = useFleet.getState().call;
  let refuse = true;
  let held = null;
  useFleet.setState({ call: async (key, type, data) => {
    if (type === 'ustabasi.note' && refuse) { asked.push({ key, type, data }); throw new Error('the computer did not answer'); }
    if (type === 'ustabasi.note' && held) { asked.push({ key, type, data }); await held.promise; return { ok: true }; }
    return fleetCall(key, type, data);
  } });
  await type('Yes, staging too');
  await enter();
  ok('an answer that could not be sent stays in its box, with why',
    box()?.value === 'Yes, staging too' && /did not answer/.test(win().textContent), `${box()?.value}`);
  await click(tab('mini:m1').firstElementChild);
  await click(tab('studio:k2').firstElementChild);
  ok('…and is still there after another tab was opened', box()?.value === 'Yes, staging too', box()?.value);

  refuse = false;
  let release;
  held = { promise: new Promise((r) => { release = r; }) };
  await enter();
  await type('Yes, staging too. And the docs site');
  await act(async () => { release(); });
  await settle();
  ok('once it has gone, only what was typed while it was on its way is left',
    box()?.value === '. And the docs site', JSON.stringify(box()?.value));
  held = null;

  await click(tab('mini:m1').firstElementChild);
  asked.length = 0;
  const pill = btn('Us-east-1', win());
  ok('(the mini’s question offers its answers as pills)', !!pill, win()?.textContent?.slice(0, 200));
  if (pill) await click(pill);
  ok('a pill sends its own words and leaves what was typed in the box',
    notes().length === 1 && notes()[0].data.text === 'Us-east-1' && box()?.value === 'Whichever is closer to',
    `${JSON.stringify(notes())} ${box()?.value}`);
  useFleet.setState({ call: fleetCall });
}

console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
