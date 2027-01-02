/** Pictures of tickets in a phone chat as capsule task rows: one per state —
 *  queued, running, done, failed, blocked — one opened, and all of them in
 *  one chat.
 *
 *     node scripts/shot-task-rows.cjs <out-dir> [dark|light]
 *
 *  The rows are mounted live as in `test-task-rows.cjs`, with Reduce Motion on
 *  so that every frame is the settled one, and photographed the way
 *  `shot-notice.cjs` photographs notices — except that here the shapes are
 *  drawn: the badges, rings and chevron are the design, so `react-native-svg`
 *  becomes real SVG. Not a check, and in no npm script. */
const os = require('os');
const fs = require('fs');
const path = require('path');
const { renderToStaticMarkup } = require('react-dom/server');
const { R } = require('./render-chat.cjs');
const { photograph } = require('./shot-dashboard.cjs');

const root = path.join(__dirname, '..');
const dir = path.resolve(process.argv[2] || os.tmpdir());
const scheme = process.argv[3] === 'light' ? 'light' : 'dark';
const h = R.React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated/.test(String(a[0]))) real(...a); };
}

// The shapes, as SVG a browser draws.
const SVG = require('react-native-svg');
const svgProps = (p) => {
  const out = {};
  for (const [k, v] of Object.entries(p)) {
    if (k === 'children' || k === 'style' || v == null) continue;
    out[k] = Array.isArray(v) ? v.join(' ') : v;
  }
  return out;
};
SVG.default = SVG.Svg = (p) => h('svg', { ...svgProps(p), style: { display: 'block', overflow: 'visible' } }, p.children);
SVG.Path = (p) => h('path', svgProps(p));
SVG.Circle = (p) => h('circle', svgProps(p));

// Reduce Motion on: each picture is the state, not a frame of its arrival.
RN.AccessibilityInfo = { isReduceMotionEnabled: () => Promise.resolve(true), addEventListener: () => ({ remove() {} }) };

/** The live tree as markup: one-line text cut with an ellipsis, a turned
 *  chevron turned. */
function markup(node) {
  if (node == null || typeof node === 'string') return node;
  if (Array.isArray(node)) return node.map(markup);
  const props = { ...node.props };
  if (props['data-style']) {
    // Added in front: the photographer's quoted font family closes the style
    // attribute, and anything after it is lost.
    const st = JSON.parse(props['data-style']);
    const lead = props['data-lines'] === '1' ? { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } : {};
    if (Array.isArray(st.transform)) {
      lead.transform = st.transform.map((t) => Object.entries(t).map(([k, v]) => `${k}(${v})`).join(' ')).join(' ');
      delete st.transform;
    }
    props['data-style'] = JSON.stringify({ ...lead, ...st });
  }
  return h(node.type, props, ...(node.children ?? []).map(markup));
}

(async () => {
  R.words.real();
  const { CardLink, TaskStack, TicketNoticeRow } = require(path.join(root, 'src/components/chat.tsx'));
  const { AssistantText } = require(path.join(root, 'src/components/markdown.tsx'));
  const { View } = RN;
  const { act } = R.React;
  // Let the hook hear the setting before anything is photographed.
  const { useReducedMotion } = require(path.join(root, 'src/reduced-motion.ts'));
  await act(async () => { TR.create(h(function Probe() { useReducedMotion(); return null; })).unmount(); });
  const notice = (state, ticket, title, report, facts = []) => ({ ticket, state, title, report, facts, after: '' });
  const ROWS = {
    queued: () => h(CardLink, { ticket: 184, column: 'Queued', status: { state: 'queued', round: null },
      title: 'Draft the onboarding email sequence', onPress() {} }),
    running: () => h(CardLink, { ticket: 183, column: 'In Progress', status: { state: 'running', round: 2 },
      title: 'Show pending agent questions as a floating chat on the dashboard', onPress() {},
      detail: 'Round 2: the verifier asked for a narrower layout under 360 pt.' }),
    done: () => h(TicketNoticeRow, { notice: notice('done', 157, 'Match mobile chat grouping to the web',
      'Merged. The phone groups a run of tool calls the way the panel does.',
      ['🔀 merged into main (1664073)', 'branch ustabasi/157-match-mobile-chat-grouping · 1 commit']), onTicket() {} }),
    failed: () => h(TicketNoticeRow, { notice: notice('failed', 161, 'Rebuild the panel bundle',
      'npm test exited 1: 3 failing.'), onTicket() {} }),
    blocked: () => h(TicketNoticeRow, { notice: notice('blocked', 139, 'Private notes and personal paths out of the public tree',
      'Two files under docs/ name a home folder. Should I move them to the private notes, or delete them?'), onTicket() {} }),
  };
  const frame = (kids) => h(R.theme.ForceScheme, { scheme },
    h(View, { style: { paddingHorizontal: 16, paddingVertical: 18, gap: 14 } }, kids));
  let page;
  const shot = async (name, kids, height, press) => {
    await act(async () => { page = TR.create(frame(kids)); });
    await act(async () => {});
    if (press) {
      const rows = page.root.findAll((n) => typeof n.props.onPress === 'function' && n.props.accessibilityRole === 'button'
        && typeof n.type !== 'string');
      for (const i of press) await act(async () => { rows[i].props.onPress(); });
    }
    const html = renderToStaticMarkup(h('div', { 'data-rn': 'View', 'data-style': JSON.stringify({ width: 390 }) }, markup(page.toJSON())));
    console.log(photograph(html, scheme, path.join(dir, name), height));
    await act(async () => page.unmount());
  };
  fs.mkdirSync(dir, { recursive: true });
  for (const state of Object.keys(ROWS)) {
    await shot(`phone-task-row-${state}.png`, [h(View, { key: 'r' }, ROWS[state]())], 82);
  }
  await shot('phone-task-row-open.png', [ROWS.done(), ROWS.running()].map((r, i) => h(View, { key: i }, r)), 520, [0, 1]);
  await shot('phone-task-rows.png', [
    h(AssistantText, { key: 'a', text: 'Filed both. I will tell you here when they end.' }),
    h(TaskStack, { key: 's' }, [ROWS.running(), ROWS.queued()].map((r, i) => h(View, { key: i }, r))),
    h(View, { key: 'd' }, ROWS.done()), h(View, { key: 'f' }, ROWS.failed()), h(View, { key: 'b' }, ROWS.blocked()),
  ], 470);
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
