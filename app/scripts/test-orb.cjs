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
  const m = R.render('light', h(chat.AssistantText, { text: 'Here is', streaming: true }));
  const done = R.render('light', h(chat.AssistantText, { text: 'Here is the answer.' }));
  ok('an answer still being written is `composing`; a finished one has no orb',
    orbs(m).join() === 'composing-20' && orbs(done).length === 0, `${orbs(m)} / ${orbs(done)}`);
}
{
  const m = R.render('light', h(chat.UserBubble, { text: 'and then this', queued: true }));
  ok('a message waiting its turn is `breathing`', orbs(m).join() === 'breathing-20', orbs(m).join());
}
{
  const m = R.render('light', h(chat.ToolCard, { tool: 'Bash', input: { command: 'ls' } }));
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
];
for (const [file, ...want] of PLACES) {
  const s = src(file);
  ok(`${file}: draws its orb`, want.every((re) => re.test(s)));
}
// …and none of the agent places still turns a Spinner: the lines that said
// what an agent is doing no longer carry one.
const OLD = [
  ['src/components/chat.tsx', /<Spinner \/>\s*<\/View>\s*<Text numberOfLines=\{3\}/],
  ['src/components/chat.tsx', /<Spinner size=\{11\} color=\{c\.warn\}/],
  ['src/components/agents.tsx', /<Spinner/],
  ['app/agent.tsx', /<Spinner/],
  ['src/components/ticket.tsx', /<Spinner/],
  ['app/chat/index.tsx', /<BreathingDot|<Spinner size=\{11\} \/>/],
  ['app/ticket/[id].tsx', /<Spinner size=\{11\} color=\{c\.ink\} \/>/],
  ['app/ticket-about/[id].tsx', /mark === 'now' \? <Spinner/],
];
for (const [file, re] of OLD) ok(`${file}: no Spinner where an agent works`, !re.test(src(file)));

// The loading that is not an agent keeps its Spinner, place for place.
const KEPT = {
  'app/chat/[id].tsx': 2, 'app/chat/index.tsx': 1, 'app/login-web.tsx': 2, 'app/move-signin.tsx': 2,
  'app/office.tsx': 1, 'app/screen.tsx': 1, 'app/ticket/[id].tsx': 3, 'app/ticket-about/[id].tsx': 1,
  'src/components/chat.tsx': 2, 'src/components/plane.tsx': 1,
};
for (const [file, n] of Object.entries(KEPT)) {
  const got = (src(file).match(/<Spinner\b/g) || []).length;
  ok(`${file}: its ${n} non-agent Spinner${n > 1 ? 's' : ''} unchanged`, got === n, String(got));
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

  let failed = 0;
  for (const [name, pass] of checks) {
    console.log(`${pass ? '  ok  ' : '  FAIL'}  ${name}`);
    if (!pass) failed++;
  }
  console.log(failed ? `\n${failed} of ${checks.length} failed` : `\nall ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
