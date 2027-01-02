/** Thinking orbs on the phone: every place that shows an agent at work draws
 *  the library's port in the state that work maps to, in the app's theme, and
 *  the port itself draws the library's own frames, still under reduced motion.
 *
 *     node scripts/test-orb.cjs
 *
 *  Three parts:
 *  · `src/orb.ts`, the table: which tool, phase or count is which orb.
 *  · the rows, rendered (`render-divan.cjs`, where the port is a box named by
 *    its state and size): thinking is `solving`, a tool `working` or what the
 *    tool is, the answer being written `composing`, a queued message
 *    `breathing`, reconnecting `connecting`, several at once `weaving`. And
 *    the places that are not an agent keep their `Spinner`.
 *  · the vendored port itself (`vendor/thinking-orbs-native`), loaded for real
 *    over a stand-in Skia that records what it is asked to draw: the dots are
 *    `thinking-orbs/engine`'s own frame, light ink on dark and dark on light,
 *    and with reduced motion one frame at the library's fixed instant and no
 *    animation loop at all.
 */
const Module = require('module');
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
// The chat's stand-ins (markdown, lists) on top of the Divan parts'.
const { R } = require('./render-chat.cjs');
const h = R.React.createElement;
const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}

const checks = [];
const ok = (name, cond, detail = '') => checks.push([name + (detail ? ` (${detail})` : ''), !!cond]);

// ── the table ───────────────────────────────────────────────────────────────
const O = require('../src/orb.ts');
ok('every state the library ships is in the table', O.ORB_STATES.length === 9
  && new Set(O.ORB_STATES).size === 9);
ok('searching the code and the web is `searching`',
  ['Grep', 'Glob', 'LS', 'ToolSearch', 'WebSearch', 'WebFetch'].every((t) => O.orbOfTool(t) === 'searching'));
ok('a design or a document is `shaping`', O.orbOfTool('DesignSync') === 'shaping'
  && O.orbOfTool('mcp__google_docs__create') === 'shaping' && O.orbOfTool('mcp__notion__search') === 'shaping'
  && O.orbOfTool('mcp__chrome_devtools__take_screenshot') === 'working');
ok('a helper agent is `weaving`', ['Agent', 'Task', 'Workflow'].every((t) => O.orbOfTool(t) === 'weaving'));
ok('any other tool is `working`', ['Bash', 'Edit', 'Read', 'Write', 'mcp__x__y'].every((t) => O.orbOfTool(t) === 'working'));
ok('a turn with no tool running is thinking: `solving`', O.orbOfTurn(null) === 'solving' && O.orbOfTurn('Bash') === 'working');
ok('one at work is `working`, several `weaving`', O.orbOfCount(1) === 'working' && O.orbOfCount(3) === 'weaving');
ok('a call: hearing you is `listening`, thinking `solving`, reconnecting `connecting`, ended none',
  O.orbOfTalk('hearing') === 'listening' && O.orbOfTalk('thinking') === 'solving'
  && O.orbOfTalk('reconnecting') === 'connecting' && O.orbOfTalk('connecting') === 'connecting'
  && O.orbOfTalk('ended') === null);
ok('writing is `composing`, queued `breathing`, reconnecting `connecting`',
  O.ORB_WRITING === 'composing' && O.ORB_QUEUED === 'breathing' && O.ORB_CONNECTING === 'connecting');

// ── the rows ────────────────────────────────────────────────────────────────
const chat = require('../src/components/chat.tsx');
const { AssistantText } = require('../src/components/markdown.tsx');
const { ToolCard } = require('../src/components/tool-card.tsx');
const orbs = (markup) => [...markup.matchAll(/data-orb="([^"]+)"/g)].map((m) => m[1]);
const spinners = (markup) => (markup.match(/border-top-color|borderTopColor/g) || []).length;

for (const scheme of ['light', 'dark']) {
  const m = R.render(scheme, h(chat.ThinkingRow, { text: 'the keyframes are missing' }));
  ok(`${scheme}: the model thinking is a 20 \`solving\` orb`, orbs(m).join() === 'solving-20', orbs(m).join());
}
{
  const m = R.render('light', h(chat.ConnectionBanner, { text: 'Reconnecting…' }));
  ok('reconnecting to the computer is `connecting`', orbs(m).join() === 'connecting-20', orbs(m).join());
}
for (const [orb, want] of [[undefined, 'working-20'], ['searching', 'searching-20'], ['solving', 'solving-20'], ['shaping', 'shaping-20']]) {
  const m = R.render('light', h(chat.WorkingRow, { phase: 'working', orb, since: Date.now() }));
  ok(`the working row draws the turn's orb (${orb ?? 'default'})`, orbs(m).join() === want, orbs(m).join());
}
{
  const m = R.render('light', h(AssistantText, { text: 'Here is', streaming: true }));
  const done = R.render('light', h(AssistantText, { text: 'Here is the answer.' }));
  ok('an answer still being written is `composing`; a finished one has no orb',
    orbs(m).join() === 'composing-20' && orbs(done).length === 0, `${orbs(m)} / ${orbs(done)}`);
}
{
  const m = R.render('light', h(chat.UserBubble, { text: 'and then this', queued: true }));
  ok('a message waiting its turn is `breathing`', orbs(m).join() === 'breathing-20', orbs(m).join());
}
{
  const m = R.render('light', h(ToolCard, { tool: 'Bash', input: { command: 'ls' } }));
  ok('a tool call\'s pending mark keeps its Spinner', orbs(m).length === 0 && /data-rn="View"/.test(m));
}

// The roster's line: thinking and working, and nothing for the rest.
{
  const { AgentLine } = require('../src/components/agents.tsx');
  const line = (state) => orbs(R.render('light', h(AgentLine, { r: { id: 'a', label: 'Ops', presence: { state, step: 'Reading' } } }))).join();
  ok('an agent thinking is `solving`, working `working`, idle nothing',
    line('thinking') === 'solving-20' && line('working') === 'working-20' && line('idle') === '',
    `${line('thinking')} ${line('working')} ${line('idle')}`);
}

// The dashboard's greeting counts the agents at work under one orb: one is
// `working`, several at once `weaving`, none no orb at all.
{
  const { Greeting } = require('../src/components/dashboard.tsx');
  const greet = (n) => orbs(R.render('light', h(Greeting, { hello: 'Good evening.', said: [
    { key: 'working', n, text: `${n} working` }, { key: 'stuck', n: 1, text: '1 stuck' },
  ] }))).join();
  ok('the dashboard greeting: one at work is `working`, several `weaving`, none no orb',
    greet(1) === 'working-20' && greet(3) === 'weaving-20' && greet(0) === '',
    `${greet(1)} ${greet(3)} ${greet(0)}`);
}

// The fixture chat (`app/orb-chat.tsx`) is the development build's: a release
// build opening `divan://orb-chat` is sent home and the live store is left as
// it was, connection state and chat list included.
{
  const { useStore } = require('../src/store');
  const OrbChat = require('../app/orb-chat.tsx').default;
  require('react-native').LogBox = { ignoreAllLogs() {} };
  const KEYS = ['conn', 'chats', 'events', 'busy', 'thinking', 'loadedChats'];
  const snap = () => Object.fromEntries(KEYS.map((k) => [k, useStore.getState()[k]]));
  const before = snap();
  const open = (dev) => {
    R.nav.reset();
    const was = global.__DEV__;
    global.__DEV__ = dev;
    let tree;
    try { act(() => { tree = TR.create(h(OrbChat)); }); } finally { global.__DEV__ = was; }
    act(() => tree.unmount());
    return R.nav.replaced();
  };
  const release = open(false);
  const after = snap();
  ok('a release build: /orb-chat turns home and seeds nothing into the store',
    release.join() === '/' && KEYS.every((k) => after[k] === before[k]),
    `${release} · ${KEYS.filter((k) => after[k] !== before[k])}`);
  const dev = open(true);
  const seeded = useStore.getState();
  ok('…while a development build seeds the fixture chat and opens it',
    dev.includes('/chat/orb-fixture') && !!seeded.chats['orb-fixture'] && seeded.conn === 'connecting', dev.join());
  useStore.setState(before);
  R.nav.reset();
}

// The orb is drawn in the app's own theme, which a screen may force, and not
// the phone's: the port's `auto` would miss that.
{
  const { AgentOrb } = require('../src/components/orb.tsx');
  let tree;
  const themeOf = (scheme) => {
    act(() => { tree = TR.create(h(R.theme.ForceScheme, { scheme }, h(AgentOrb, { state: 'working' }))); });
    const port = tree.root.findAll((n) => n.props && n.props.state === 'working' && 'theme' in n.props)[0];
    const got = port?.props.theme;
    act(() => tree.unmount());
    return got;
  };
  ok('the orb follows the app\'s theme, light and dark', themeOf('light') === 'light' && themeOf('dark') === 'dark',
    `${themeOf('light')} ${themeOf('dark')}`);
}

// What each screen hands the orb, read off its source: a call is drawn at 64
// from its phase, the rest at 20. These screens need a socket or a call to
// render, which the checks above stand in for part by part.
const { chatComponentFiles } = require('./sources.cjs');
const src = (f) => fs.readFileSync(path.join(root, f), 'utf8');
const PLACES = [
  ['app/talk.tsx', /<AgentOrb state=\{orb\} size=\{64\}/, /const orb = orbOfTalk\(phase\)/],
  ['app/chat/[id].tsx', /orb=\{item\.data\.orb\}/, /orbOfTool\(lastTool\.data\.tool\)/],
  ['app/chat/index.tsx', /<AgentOrb state=\{orbOfCount\(bg\.count\)\}/, /<AgentOrb state="working" label=\{statusLine\(chat, T\)\}/],
  ['app/dashboard.tsx', /<AgentOrb state=\{orbOfCount\(rows\.length\)\} label=\{T\('cmWorkingNow'\)\}/],
  ['app/terminal.tsx', /<AgentOrb state=\{orbOfCount\(working\)\}/, /c\.status === 'running' \? <AgentOrb state="working"/],
  ['app/agent.tsx', /\{running && <AgentOrb state="working" \/>\}/],
  ['app/ticket/[id].tsx', /<AgentOrb state="working" label=\{T\('runLive'\)\}/],
  ['app/ticket-about/[id].tsx', /mark === 'now' \? <AgentOrb state="working"/],
  ['src/components/ticket.tsx', /t\.status === 'running' \? <AgentOrb state="working"/],
  ['src/components/dashboard.tsx', /s\.key === 'working' && s\.n > 0 && <AgentOrb state=\{orbOfCount\(s\.n\)\}/],
];
for (const [file, ...want] of PLACES) {
  const s = src(file);
  ok(`${file}: draws its orb`, want.every((re) => re.test(s)));
}
// …and none of the agent places still turns a Spinner: the lines that said
// what an agent is doing no longer carry one.
const OLD = [
  ...chatComponentFiles().flatMap((f) => [
    [f, /<Spinner \/>\s*<\/View>\s*<Text numberOfLines=\{3\}/],
    [f, /<Spinner size=\{11\} color=\{c\.warn\}/],
  ]),
  ['src/components/agents.tsx', /<Spinner/],
  ['app/agent.tsx', /<Spinner/],
  ['src/components/ticket.tsx', /<Spinner/],
  ['app/chat/index.tsx', /<BreathingDot|<Spinner size=\{11\} \/>/],
  ['app/ticket/[id].tsx', /<Spinner size=\{11\} color=\{c\.ink\} \/>/],
  ['app/ticket-about/[id].tsx', /mark === 'now' \? <Spinner/],
  ['src/components/dashboard.tsx', /s\.key === 'working' && s\.n > 0 && <StatusDot/],
];
for (const [file, re] of OLD) ok(`${file}: no Spinner where an agent works`, !re.test(src(file)));

// The loading that is not an agent keeps its Spinner, place for place. Each
// place is found by what it waits on (the state it shows for, or the words
// beside it) with a Spinner within a few lines of it, so a Spinner that goes
// missing is noticed, while one moved into a variable next to its words, or a
// new one elsewhere in the file, is not a failure here.
const NEAR = 300;
const KEPT = [
  ['app/chat/[id].tsx', 'older messages loading', 'loadingEarlier ?'],
  ['src/components/chat-composer.tsx', 'an attachment uploading', 'length: uploading'],
  ['src/components/chat-composer.tsx', 'the mic while dictation opens or finishes', "dictation.phase === 'opening' || dictation.phase === 'finishing'"],
  ['app/chat/index.tsx', 'a new chat starting', 'starting ?'],
  ['app/login-web.tsx', 'the sign-in page loading', 'renderLoading='],
  ['app/login-web.tsx', 'the caught code being sent', "T('loginCodeCaught')"],
  ['app/move-signin.tsx', 'the source machine being read', "T('moveLoadingHost')"],
  ['app/move-signin.tsx', 'the step in progress', "state === 'now' ?"],
  ['app/office.tsx', 'the office page loading', 'loading && ('],
  ['app/screen.tsx', 'screen sharing turning on', "T('scrTurnOn')"],
  ['app/ticket/[id].tsx', 'the ticket loading', "state === 'loading' ?"],
  ['app/ticket/[id].tsx', 'a reply being sent', 'name="arrow_upward"'],
  ['app/ticket/[id].tsx', 'a run starting', "T('wsStarting')"],
  ['app/ticket-about/[id].tsx', 'the page loading', "state === 'loading' ?"],
  ['src/components/chat.tsx', 'a message being sent', "T('outSending')"],
  ['src/components/tool-card.tsx', 'a tool that has not answered', 'pending ?'],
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

// ── the vendored copy is upstream's ─────────────────────────────────────────
// Each file against its SHA-256 at the vendored commit (VENDORED.md), with the
// one import that differs put back the way upstream writes it.
{
  const crypto = require('crypto');
  const UPSTREAM = {
    'src/ThinkingOrb.tsx': 'cf6139d527a949e7263f64ddcb8189005a15086807c8d098d1f6e00cc1d93828',
    'src/index.ts': '366639a1fef30b9bb4e7bfa4f25bc2b24fdca3df9e3e128708a53c9013875e9e',
    'src/theme.ts': '86c462c7e078636b476bd2569fa6c479df4f6f2c6fbc53d8c4c971c2da4e6e13',
    'src/types.ts': '9ec6fe72078cc6d698d508e50f0786fcf5b8d02ffab6fc7d3f3d0534ba219819',
    'README.md': '7fba9d6e2c9c0034cd99bdfa2b5a545bd3e09bbc5f27b4d383c438072db3149c',
    'package.json': '50d344c9016a5a4e61c51b742ff1930fd1bb406ed287d581ff8c6c29dae50cdc',
    'tsconfig.json': '37386e5426689cede8f1c4170773205aa8f746c2159b2b41a01a1747bbf7cb6a',
    'LICENSE': '915a283980628a0ca9e7b423ebafc6f3a0fa1e630ff17d34e59034808d92011c',
  };
  const OURS = "from '../../../src/orb-engine';";
  for (const [file, sum] of Object.entries(UPSTREAM)) {
    const text = src(`vendor/thinking-orbs-native/${file}`);
    const back = file === 'src/ThinkingOrb.tsx' ? text.replace(OURS, "from 'thinking-orbs/engine';") : text;
    ok(`vendor: ${file} is upstream's${file === 'src/ThinkingOrb.tsx' ? ', but for its one engine import' : ''}`,
      crypto.createHash('sha256').update(back).digest('hex') === sum
      && (file !== 'src/ThinkingOrb.tsx' || text.split(OURS).length === 2));
  }
}

// ── the port itself ─────────────────────────────────────────────────────────
// A stand-in Skia that records each picture's circles, and a stand-in
// Reanimated whose shared value is a plain box. Animation frames are queued by
// hand, so a check decides when time passes.
const pictures = [];
const SKIA = {
  Canvas: (p) => h('canvas', null, p.children), Picture: () => null,
  PaintStyle: { Fill: 0, Stroke: 1 },
  Skia: {
    Paint: () => { const p = { c: null }; p.setAntiAlias = () => {}; p.setStyle = () => {}; p.setStrokeWidth = () => {};
      p.setColor = (rgba) => { p.c = Array.from(rgba); }; return p; },
    XYWHRect: (x, y, w, hh) => ({ x, y, w, h: hh }),
  },
  createPicture: (draw) => {
    const dots = [];
    draw({ scale() {}, drawLine() {}, drawCircle: (x, y, r, paint) => dots.push({ x, y, r, c: paint.c }) });
    pictures.push(dots);
    return { dots };
  },
};
const REANIMATED = { useSharedValue: (v) => R.React.useRef({ value: v }).current };
const port = path.join(root, 'vendor/thinking-orbs-native/src');
const below = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === '@shopify/react-native-skia') return SKIA;
  if (request === 'react-native-reanimated') return REANIMATED;
  return below.call(this, request, parent, isMain);
};
let frames = new Map();
let nextFrame = 0;
globalThis.requestAnimationFrame = (fn) => { frames.set(++nextFrame, fn); return nextFrame; };
globalThis.cancelAnimationFrame = (id) => { frames.delete(id); };
const RN = require('react-native');
let reduce = false;
RN.AccessibilityInfo = { isReduceMotionEnabled: () => Promise.resolve(reduce), addEventListener: () => ({ remove() {} }) };
RN.AppState = { currentState: 'active', addEventListener: () => ({ remove() {} }) };
const { ThinkingOrb } = require(port);            // absolute: the real port, not render-divan's box
const { MODE_FRAMES, resolvePreset } = require('thinking-orbs/engine');

const draw = async (props) => {
  pictures.length = 0; frames = new Map();
  let tree;
  await act(async () => { tree = TR.create(h(ThinkingOrb, props)); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
  // The port's first picture is its empty placeholder; the drawn ones follow.
  return { tree, first: pictures.filter((p) => p.length > 0) };
};
const grey = (dots) => dots.map((d) => d.c[0]);

(async () => {
  for (const state of O.ORB_STATES) {
    for (const size of [20, 64]) {
      const { tree, first } = await draw({ state, size, theme: 'dark' });
      const { mode, opts } = resolvePreset(state, size);
      const engine = MODE_FRAMES[mode](size, 1, opts).dots.length;
      ok(`port: ${state} at ${size} draws the engine's dots and animates`,
        first.length >= 1 && first[0].length > 0 && frames.size > 0 && engine > 0,
        `${first[0]?.length} dots, engine ${engine}`);
      act(() => tree.unmount());
    }
  }
  {
    // The same instant in both (reduced motion holds it), so dot for dot the
    // one theme's ink is the other's mirrored: what the web painter does.
    reduce = true;
    const dark = await draw({ state: 'working', size: 64, theme: 'dark' });
    const light = await draw({ state: 'working', size: 64, theme: 'light' });
    const d = dark.first[dark.first.length - 1];
    const l = light.first[light.first.length - 1];
    const mirrored = d.length === l.length && d.every((x, i) => Math.abs(x.c[0] + l[i].c[0] - 1) <= 1 / 255 + 1e-9);
    ok('port: dark is light ink, light is dark ink, mirrored dot for dot',
      mirrored && Math.max(...grey(d)) > 0.8 && Math.min(...grey(l)) < 0.2,
      `brightest on dark ${Math.max(...grey(d)).toFixed(2)}, darkest on light ${Math.min(...grey(l)).toFixed(2)}`);
    act(() => { dark.tree.unmount(); light.tree.unmount(); });
    reduce = false;
  }
  {
    reduce = true;
    const a = await draw({ state: 'searching', size: 64, theme: 'dark' });
    const last = a.first[a.first.length - 1];
    const { mode, opts } = resolvePreset('searching', 64);
    const still = MODE_FRAMES[mode](64, 0.6, opts).dots;
    const before = pictures.length;
    await act(async () => { const due = [...frames.values()]; frames.clear(); for (const f of due) f(); });
    ok('port: reduced motion draws one still frame, the library\'s own instant, and no loop',
      pictures.length === before, `${pictures.length - before} more drawn after a frame passed`);
    ok('port: that still frame is the engine\'s frame at t=0.6', last.length === still.length
      && last.every((d, i) => Math.abs(d.x - still[i].x) < 1e-9 && Math.abs(d.y - still[i].y) < 1e-9),
      `${last.length} vs ${still.length}`);
    act(() => a.tree.unmount());
    reduce = false;
  }

  {
    // The engine gives some weaving dots an opacity a hair over 1, which a
    // canvas clamps and Skia does not: the port must never hand Skia one.
    const { MODE_FRAMES: RAW } = require('thinking-orbs/engine');
    const { mode, opts, speed } = resolvePreset('weaving', 64);
    const over = [];
    for (let ms = 0; ms < 6000; ms += 50) {
      if (RAW[mode](64, ms / 1000 * speed, opts).dots.some((d) => (d.a ?? 1) > 1)) over.push(ms);
    }
    const realNow = performance.now;
    let drawnOver = 0;
    let drawn = 0;
    for (const ms of over.slice(0, 5)) {
      performance.now = () => ms;
      const w = await draw({ state: 'weaving', size: 64, theme: 'dark' });
      const dots = w.first[w.first.length - 1];
      drawn += dots.length;
      drawnOver += dots.filter((d) => d.c[3] > 1).length;
      act(() => w.tree.unmount());
    }
    performance.now = realNow;
    ok('port: an opacity over 1 from the engine reaches Skia as 1, the way a canvas reads it',
      over.length > 0 && drawn > 0 && drawnOver === 0, `${over.length} engine frames over 1, ${drawnOver} dots drawn over 1`);
  }

  let failed = 0;
  for (const [name, pass] of checks) {
    console.log(`${pass ? '  ok  ' : '  FAIL'}  ${name}`);
    if (!pass) failed++;
  }
  console.log(failed ? `\n${failed} of ${checks.length} failed` : `\nall ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
