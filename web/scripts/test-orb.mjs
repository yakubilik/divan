#!/usr/bin/env node
/** Thinking orbs in the panel: every place that shows an agent at work draws
 *  the library's `ThinkingOrb` in the state that work maps to, in the panel's
 *  theme; and the loading that is not an agent keeps its `Spinner`.
 *
 *     cd web && npm test
 *
 *  `lib/orb.ts` is the table; the conversation (`Timeline`) is rendered in a
 *  DOM with the turns that show each state; the other screens are read off
 *  their source. What the orbs look like, and that they hold still under
 *  reduced motion, is checked in a real browser by `test-orb-ui.mjs`.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM, VirtualConsole } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'orb');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/Timeline.tsx', 'src/ui/orb.tsx', 'src/lib/orb.ts', 'src/lib/timeline.ts', 'src/lib/theme.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => spec.endsWith('.js') ? m : `${a}${spec}.js${z}`));
}
// The DOM has no 2D canvas, and says so once per orb; the orbs are counted
// here, not drawn.
const quiet = new VirtualConsole();
quiet.on('jsdomError', (e) => { if (!/getContext/.test(String(e?.message))) console.error(e); });
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/', virtualConsole: quiet });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement, localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });

const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const O = await import(pathToFileURL(join(out, 'src/lib/orb.js')));
const { Timeline } = await import(pathToFileURL(join(out, 'src/components/Timeline.js')));
const { AgentOrb } = await import(pathToFileURL(join(out, 'src/ui/orb.js')));
const { apply } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')));
const { setThemeChoice } = await import(pathToFileURL(join(out, 'src/lib/theme.js')));

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

console.log('── the table');
ok('all nine of the library\'s states', O.ORB_STATES.length === 9 && new Set(O.ORB_STATES).size === 9);
const step = (tool, input = {}) => ({ kind: 'tool', id: 'x', ts: 0, tool, input, running: true });
const of = (tool, input) => O.orbOfStep(step(tool, input));
ok('thinking is `solving`', O.orbOfStep({ kind: 'thinking', id: 't', ts: 0, text: 'hm' }) === 'solving');
ok('searching the code and the web, and reading a page, are `searching`',
  ['Grep', 'Glob', 'WebSearch', 'WebFetch', 'ToolSearch'].every((t) => of(t) === 'searching'));
ok('a design or a document is `shaping`', of('DesignSync') === 'shaping' && of('mcp__google_docs__create') === 'shaping');
ok('a helper agent is `weaving`', of('Agent') === 'weaving' && of('Task') === 'weaving');
ok('running a tool is `working`', ['Read', 'Edit'].every((t) => of(t) === 'working') && of('Bash', { command: 'npm test' }) === 'working');
ok('one agent at work is `working`, several `weaving`', O.orbOfCount(1) === 'working' && O.orbOfCount(2) === 'weaving');
ok('waiting on the model is `solving`, writing the answer `composing`',
  O.orbOfWaiting(false) === 'solving' && O.orbOfWaiting(true) === 'composing');
ok('queued is `breathing`, reconnecting `connecting`', O.ORB_QUEUED === 'breathing' && O.ORB_CONNECTING === 'connecting');

console.log('── the conversation');
const root = createRoot(document.getElementById('root'));
const now = Date.now() / 1000;
let seq = 0;
const ev = (event, data) => ({ seq: ++seq, chat_id: 'c', event, data, ts: now - 60 + seq });
const fold = (evs) => evs.reduce(apply, []);
const show = (evs, busy = true) => act(async () => root.render(h(Timeline, { hostKey: 't', items: fold(evs), busy, onRespond: async () => {} })));
const drawn = () => [...document.querySelectorAll('canvas[data-orb]')].map((c) => `${c.dataset.orb}-${c.dataset.orbSize}`);
const said = () => [...document.querySelectorAll('canvas[data-orb]')].map((c) => c.getAttribute('aria-label'));
const ask = ev('message.user', { text: 'look into it' });

await show([ask]);
ok('a turn with nothing to show yet: "Thinking…" with a 20 `solving` orb',
  drawn().join() === 'solving-20' && said()[0] === 'Thinking…', `${drawn()} ${said()}`);
await show([ask, ev('thinking.delta', { text: 'The keyframes may be missing.' })]);
ok('the model thinking is `solving`', drawn().join() === 'solving-20', drawn().join());
for (const [tool, input, want] of [
  ['Bash', { command: 'npm run build' }, 'working-20'],
  ['WebSearch', { query: 'thinking orbs' }, 'searching-20'],
  ['WebFetch', { url: 'https://libraries.dev/orbs' }, 'searching-20'],
  ['Grep', { pattern: 'Spinner' }, 'searching-20'],
  ['DesignSync', {}, 'shaping-20'],
  ['Agent', { prompt: 'look' }, 'weaving-20'],
]) {
  await show([ask, ev('tool.use', { id: `u${seq}`, tool, input })]);
  ok(`a running ${tool} is \`${want.split('-')[0]}\``, drawn().join() === want, drawn().join());
}
{
  // The step's own row, opened: the running one carries the same orb.
  await show([ask, ev('tool.use', { id: 'w1', tool: 'WebSearch', input: { query: 'x' } })]);
  await act(async () => document.querySelector('[data-steps] > button').click());
  ok('the running step\'s own row is the same orb', drawn().join() === 'searching-20,searching-20', drawn().join());
}
await show([ask, ev('text.delta', { text: 'Here is what I', segment: 0 })]);
ok('the answer being written: "Writing…" with a `composing` orb',
  drawn().join() === 'composing-20' && document.querySelector('[data-waiting="writing"]')
  && said()[0] === 'Writing…', `${drawn()} ${said()}`);
await show([ask, ev('message.assistant', { text: 'Done.', segment: 0, attachments: [] }), ev('turn.done', {})], false);
ok('a finished turn draws no orb at all', drawn().length === 0, drawn().join());
{
  const items = fold([ask, ev('tool.use', { id: 'q1', tool: 'Bash', input: { command: 'ls' } })]);
  items.push({ kind: 'user', id: 'q', ts: now, text: 'and then this', attachments: [], queued: true });
  await act(async () => root.render(h(Timeline, { hostKey: 't', items, busy: true, onRespond: async () => {} })));
  ok('a message waiting its turn is `breathing`', drawn().join() === 'working-20,breathing-20', drawn().join());
}
await act(async () => root.unmount());

console.log('── the theme');
{
  // The library's `auto` reads the nearest `data-theme`, which is what the
  // panel's switch sets on the document; an orb on an ink fill has its own.
  // That the ink really turns over is seen in a browser (test-orb-ui.mjs).
  const box = document.createElement('div');
  document.body.appendChild(box);
  const r = createRoot(box);
  const themeOf = async (scheme, onInk = false) => {
    await act(async () => setThemeChoice(scheme));
    await act(async () => r.render(h(AgentOrb, { state: 'working', onInk })));
    const c = box.querySelector('canvas');
    return `${c.getAttribute('theme') ?? 'auto'}:${c.closest('[data-theme]')?.dataset.theme}`;
  };
  ok('the orb follows the panel\'s theme: the library\'s auto, under the document\'s data-theme',
    await themeOf('dark') === 'auto:dark' && await themeOf('light') === 'auto:light',
    `${await themeOf('dark')} ${await themeOf('light')}`);
  ok('and turns over on an ink fill (a selected pill)',
    await themeOf('dark', true) === 'auto:light' && await themeOf('light', true) === 'auto:dark');
  await act(async () => r.unmount());
}

console.log('── the screens');
const src = (f) => readFileSync(join(web, f), 'utf8');
const PLACES = [
  ['src/components/ChatView.tsx', /<AgentOrb state="working" label=\{t\('chatViewRunning'\)\} \/>/],
  ['src/components/Sidebar.tsx', /running \? <AgentOrb state="working"/, /<AgentOrb state=\{ORB_CONNECTING\}/,
    /<AgentOrb state=\{orbOfCount\(bgWhat\(chat\)\.count\)\}/],
  ['src/components/Palette.tsx', /r\.running && <AgentOrb state="working" \/>/],
  ['src/screens/Fleet.tsx', /<AgentOrb state="working" label=\{doing\} \/>/, /<AgentOrb state=\{ORB_CONNECTING\}/],
  ['src/screens/Terminal.tsx', /t\.phase === 'working'\s*\? <AgentOrb state="working"/, /<AgentOrb state=\{orbOfCount\(counts\.working\)\}/],
  ['src/screens/Dashboard.tsx', /<AgentOrb state=\{orbOfCount\(s\.n\)\}/, /<AgentOrb state="working" label=\{tl\('dashboarWorking'\)\} \/>/],
  ['src/components/RunLog.tsx', /<AgentOrb state="working" label=\{t\('runLogWorking'\)\} \/>/],
  ['src/components/TicketChat.tsx', /step\.state === 'running' \? <AgentOrb state="working"/],
];
for (const [file, ...want] of PLACES) ok(`${file}: draws its orb`, want.every((re) => re.test(src(file))));
// The old marks of an agent at work are gone from every one of them.
for (const [file] of PLACES) {
  const s = src(file);
  ok(`${file}: no Pulse, no pixel Loader`, !/<Pulse\b|<Loader\b/.test(s));
}
ok('the chat list\'s background work is an orb, not a breathing dot (the row itself is rendered in test-drive.mjs)',
  !/rac-breathe/.test(src('src/components/Sidebar.tsx')));
ok('the pixel Loader is gone from the kit', !/export function Loader/.test(src('src/ui/kit.tsx')));
ok('RunLog\'s live line and TicketChat\'s running step no longer turn a Spinner',
  !/<Spinner size=\{11\} \/>\s*<span[^>]*>(working…|\{t\('runLogWorking'\)\})/.test(src('src/components/RunLog.tsx'))
  && !/step\.state === 'running' \? <Spinner/.test(src('src/components/TicketChat.tsx')));

// Loading that is not an agent keeps its Spinner, place for place. Each place
// is found by what it waits on (the state it shows for, or the words beside
// it) with a Spinner within a few lines of it, so a Spinner that goes missing
// is noticed, while one moved into a variable next to its words, or a new one
// elsewhere in the file, is not a failure here. The chat box's send disc, with
// its spinner, is `SendButton` now.
const NEAR = 300;
const KEPT = [
  ['src/components/ChatComposer.tsx', 'the attachment tray while busy', '{busy &&'],
  ['src/components/ChatComposer.tsx', 'dictation installing', "t('micFetchingTheSpeechModel'"],
  ['src/components/SendButton.tsx', 'a message being sent', "mode === 'sending' ?"],
  ['src/components/ChatView.tsx', 'the chat loading', 'log.loading && !log.items.length'],
  ['src/components/Mic.tsx', 'the mic opening', "mic.state === 'opening'"],
  ['src/components/Mic.tsx', 'dictation installing', "t('micFetchingTheSpeechModel'"],
  ['src/components/RunLog.tsx', 'a run starting', 'run.loading && !run.turns.length'],
  ['src/components/RunLog.tsx', 'a tool call with no answer yet', '{running ?'],
  ['src/components/TicketChat.tsx', 'a reply being sent', '{busy ?'],
  ['src/screens/Fleet.tsx', 'a refresh in progress', "t('fleetEveryFigureHereWas')"],
  ['src/screens/Onboarding.tsx', 'the daemon being checked', "probe.state === 'checking' ?"],
  ['src/screens/Onboarding.tsx', 'the connection being made', "s3 === 'active' ?"],
  ['src/screens/Preferences.tsx', 'a sign-in sheet waiting', 'function Waiting('],
  ['src/screens/Preferences.tsx', 'the sign-in finishing', "t('preferenWaitingForYouTo')"],
  ['src/screens/Preferences.tsx', 'the sign-in being prepared', "t('preferenPreparingTheSignIn')"],
  ['src/screens/Preferences.tsx', 'the accounts loading', 'slot.loading.accounts &&'],
  ['src/screens/Screen.tsx', 'the first frame of a shared screen', 'live && !slots[front] && !error &&'],
  ['src/screens/Update.tsx', 'the machines being read', "t('updateEachCardWasRead')"],
  ['src/screens/Ustabasi.tsx', 'the queue being read', "tl('ustabasiReadingTheQueue')"],
];
/** Whether some place of `marker` in `text` has a Spinner within NEAR characters of it. */
function spinnerNear(text, marker) {
  for (let at = text.indexOf(marker); at >= 0; at = text.indexOf(marker, at + 1)) {
    if (/<Spinner\b/.test(text.slice(Math.max(0, at - NEAR), at + marker.length + NEAR))) return true;
  }
  return false;
}
for (const [file, what, marker] of KEPT) {
  const text = src(file);
  const kept = text.includes(marker) && spinnerNear(text, marker);
  ok(`${file}: keeps its Spinner for ${what}`, kept,
    kept ? '' : text.includes(marker) ? `no Spinner near ${marker}` : `${marker} is not in the file`);
}
ok('the kit\'s Spinner itself is unchanged', /export function Spinner\(\{ size = 14, color = C\.accent \}/.test(src('src/ui/kit.tsx'))
  && /animation: 'rac-spin 0\.8s linear infinite'/.test(src('src/ui/kit.tsx')));

rmSync(out, { recursive: true, force: true });
assert.equal(failures, 0, `${failures} check(s) failed`);
console.log('ok: agent activity is drawn with Thinking orbs');
