/** A ticket in a chat as a capsule row, checked without a phone.
 *
 *  The chip under the call that filed a ticket and the notice that it ended are
 *  one row (`src/components/task-row.tsx`): a status slot drawn from the
 *  ticket's real state (`src/task-row.ts`), the title, `#n`, a pill and a
 *  chevron, opening into a dropdown. Three layers are checked:
 *
 *   1 · the pure choice of state, from the board card and the queue's snapshot;
 *   2 · each state drawn — ring, spinning ring with its round, badges, pills —
 *       and the movements started with the reference's timings: rows fading up
 *       80 ms apart, the dropdown in 300 ms, its lines one after another;
 *   3 · Reduce Motion: nothing spins, nothing waits, the dropdown just opens.
 *
 *  Run: node scripts/test-task-rows.cjs
 */
const path = require('path');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated/.test(String(a[0]))) real(...a); };
}

const S = require(path.join(root, 'src/task-row.ts'));
const checks = [];

// ── 1 · the state, from what the board and the queue say ────────────────────
{
  const card = (ustabasi_id, column, agent_status = null) => ({ ustabasi_id, column, agent_status });
  const snap = (...tickets) => ({ tickets });
  const st = (cards, snapshot, id = 5) => S.filedStatus(id, cards, snapshot);

  checks.push(['state: a card\'s agent status wins over its column, and over the queue',
    st([card(5, 'in_progress', 'asking')], snap({ id: 5, status: 'running', round: 2 })).state === 'blocked'
    && st([card(5, 'in_progress', 'failed')], null).state === 'failed'
    && st([card(5, 'in_progress', 'verified')], null).state === 'done'
    && st([card(5, 'queued', 'running')], null).state === 'running']);
  checks.push(['state: a card with no agent status is its column',
    st([card(5, 'done')], null).state === 'done' && st([card(5, 'in_progress')], null).state === 'running'
    && st([card(5, 'ice_box')], null).state === 'queued' && st([card(5, 'queued')], null).state === 'queued']);
  const own = ['queued', 'running', 'done', 'blocked', 'failed', 'cancelled']
    .map((s) => st([], snap({ id: 5, status: s, round: 1 })).state);
  checks.push([`state: no card, the ticket's own status in the queue — ${own}`,
    own.join() === 'queued,running,done,blocked,failed,cancelled']);
  checks.push(['state: in neither, unknown — never a queued nobody read',
    st([], null).state === 'unknown' && st([], snap({ id: 4, status: 'running' })).state === 'unknown'
    && st([card(6, 'done')], null).state === 'unknown']);
  checks.push(['state: the round is the queue\'s, and only on a running ticket',
    st([], snap({ id: 5, status: 'running', round: 3 })).round === 3
    && st([card(5, 'in_progress', 'running')], snap({ id: 5, status: 'running', round: 2 })).round === 2
    && st([], snap({ id: 5, status: 'done', round: 3 })).round === null
    && st([card(5, 'in_progress')], null).round === null]);
  checks.push(['state: a notice\'s state is its own', S.NOTICE_ROW.done === 'done'
    && S.NOTICE_ROW.failed === 'failed' && S.NOTICE_ROW.blocked === 'blocked']);
  const board = (detail, o = {}) => [{ ustabasi_id: 5, column: 'in_progress', agent_status: 'running', title: 'T',
    agent_detail: detail, summary: 'S', ...o }, { ustabasi_id: null, column: 'queued', title: 'not a ticket', agent_detail: 'x' }];
  checks.push(['the chat redraws a row when only its card\'s latest detail changes, and not for a card with no ticket',
    S.cardWords(board('Writing tests')) !== S.cardWords(board('Running checks'))
    && S.cardWords(board('')) !== S.cardWords(board('', { summary: 'Other' }))
    && S.cardWords(board('Writing tests')) === S.cardWords(board('Writing tests', {}))
    && S.cardWords(board('a', { title: 'T2' })) !== S.cardWords(board('a'))
    && !S.cardWords(board('a')).includes('not a ticket')]);
  const m = S.motion(false);
  const still = S.motion(true);
  checks.push(['motion: the reference\'s timings, and none of them under Reduce Motion',
    m.spins && m.enterDelay(2) === 160 && m.lineDelay(0) === 120 && m.lineDelay(2) === 320 && m.ms(300) === 300
    && !still.spins && still.enterDelay(2) === 0 && still.lineDelay(2) === 0 && still.ms(300) === 0
    && S.MOTION.drop === 300 && S.MOTION.stagger === 80 && S.EASE.join() === '0.23,1,0.32,1']);
}

// ── 2 and 3 · drawn, and moving ─────────────────────────────────────────────
/** Every animation the rows start, by kind and with its settings. */
const started = [];
const A = RN.Animated;
const real = { timing: A.timing, loop: A.loop };
/** React Native's own rule, which the stand-in would let through: a value a
 *  native animation drives takes every value that shares a style with it to the
 *  native side, and a JS-driven animation of one of those throws — on the phone,
 *  in a tap, that closes the app. */
let page;
const native = new Set();
const valuesIn = (style) => {
  const s = RN.StyleSheet.flatten(style) ?? {};
  return [...Object.values(s), ...(Array.isArray(s.transform) ? s.transform.flatMap(Object.values) : [])]
    .filter((v) => v instanceof A.Value);
};
const drive = (value, { useNativeDriver }) => {
  if (useNativeDriver) { native.add(value); return; }
  const boxes = page.root.findAll((n) => n.type === A.View).map((n) => valuesIn(n.props.style));
  for (let size = -1; size !== native.size;) {
    size = native.size;
    for (const box of boxes) if (box.some((v) => native.has(v))) box.forEach((v) => native.add(v));
  }
  if (native.has(value)) throw new Error('JS-driven animation on a value moved to the native driver');
};
A.timing = (value, config) => ({ start(cb) { drive(value, config); started.push({ kind: 'timing', ...config }); cb && cb({ finished: true }); }, stop() {} });
A.loop = (inner) => ({ start() { started.push({ kind: 'loop', inner }); }, stop() {} });
/** The system's notice that Reduce Motion was switched, as the hook hears it. */
let switched = () => {};
RN.AccessibilityInfo = {
  isReduceMotionEnabled: () => Promise.resolve(false),
  addEventListener: (name, fn) => { if (name === 'reduceMotionChanged') switched = fn; return { remove() {} }; },
};

const ready = (async () => {
  R.words.real();
  const { CardLink, TaskStack, TicketNoticeRow } = require(path.join(root, 'src/components/chat.tsx'));
  const { View } = RN;
  const mount = async (node) => {
    started.length = 0;
    await act(async () => { page = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(View, null, node))); });
    await act(async () => {});
    return page;
  };
  const find = (id) => page.root.findAll((n) => n.props.testID === id && typeof n.type !== 'string');
  const text = () => JSON.stringify(page.toJSON());
  const wordsIn = (inst) => inst.findAll((n) => typeof n.props.children === 'string').map((n) => n.props.children).join(' ');
  const styleOf = (n) => RN.StyleSheet.flatten(n.props.style) ?? {};
  const row = () => page.root.findAll((n) => typeof n.props.onPress === 'function' && n.props.accessibilityRole === 'button'
    && typeof n.type !== 'string')[0];
  const link = (state, o = {}) => h(CardLink, { ticket: 177, column: o.column ?? 'Queued', status: { state, round: o.round ?? null },
    title: 'Show pending agent questions as a floating chat on the dashboard', onPress: o.onPress ?? (() => {}), index: o.index });

  try {
    // Each state.
    await mount(link('queued'));
    const q = { ring: find('task-ring').length, spin: find('task-ring-running').length, pills: page.root.findAll((n) => /^task-pill-/.test(n.props.testID ?? '')).length };
    checks.push([`queued: a still ring, no pill — ${JSON.stringify(q)}`, q.ring === 1 && q.spin === 0 && q.pills === 0
      && !started.some((s) => s.kind === 'loop')]);

    await mount(link('running', { round: 2 }));
    const loop = started.find((s) => s.kind === 'loop');
    checks.push(['running: a turning ring with round 2 inside, one turn every 1.1 s',
      find('task-ring-running').length === 1 && /"2"/.test(text()) && !!loop]);

    for (const [state, word] of [['done', 'Completed'], ['failed', 'Failed'], ['blocked', 'Needs an answer'], ['cancelled', 'Cancelled']]) {
      await mount(link(state));
      const badge = find(`task-badge-${state}`).length;
      const pill = find(`task-pill-${state}`)[0];
      const pops = started.some((s) => s.kind === 'timing' && s.duration === 300 && s.useNativeDriver);
      checks.push([`${state}: ${state === 'cancelled' ? 'a still ring' : 'its badge, popping in,'} and a "${word}" pill`,
        (state === 'cancelled' ? find('task-ring').length === 1 && badge === 0 : badge === 1 && pops)
        && !!pill && wordsIn(pill).includes(word)]);
    }
    await mount(link('failed'));
    const retry = find('task-pill-failed')[0].findAll((n) => n.props.d && /2\.64-6\.36/.test(n.props.d)).length;
    checks.push(['failed: the pill carries a retry glyph', retry >= 1]);

    // The capsule, closed.
    await mount(link('queued', { column: 'Queued' }));
    const capsule = find('task-row')[0];
    const pressable = row();
    const head = styleOf({ props: { style: pressable.props.style({ pressed: false }) } });
    checks.push([`closed: a 44 pt capsule, title on one line, #177 beside it — ${JSON.stringify(head)}`,
      head.height === 44 && /#177/.test(text())
      && page.root.findAll((n) => n.props.numberOfLines === 1 && /floating chat/.test(String(n.props.children))).length >= 1
      && pressable.props.accessibilityState.expanded === false && find('task-rail').length === 0
      && JSON.stringify(styleOf(capsule).boxShadow ?? '') !== '""']);

    // Rows filed together arrive one after another, 8 pt apart.
    await mount(h(TaskStack, null, [0, 1, 2].map((i) => h(CardLink, { key: i, index: i, ticket: 170 + i, column: 'Queued',
      status: { state: 'queued', round: null }, title: `Ticket ${i}`, onPress() {} }))));
    const enters = started.filter((s) => s.kind === 'timing' && s.duration === 450).map((s) => s.delay);
    const stack = page.root.findAll((n) => typeof n.type !== 'string' && styleOf(n).gap === 8 && n.props.children && Array.isArray(n.props.children));
    checks.push([`three filed in one turn fade up 80 ms apart (${enters}), stacked 8 pt apart`,
      enters.join() === '0,80,160' && stack.length >= 1]);

    // Opening.
    let went = [];
    await mount(link('done', { onPress: () => went.push(177), column: 'Done' }));
    started.length = 0;
    await act(async () => { row().props.onPress(); });
    const drop = started.find((s) => s.kind === 'timing' && s.duration === 300 && s.useNativeDriver === false);
    const lines = started.filter((s) => s.kind === 'timing' && s.duration === 300 && s.useNativeDriver === true).map((s) => s.delay);
    checks.push([`open: the dropdown drops in 300 ms on the reference's curve, its lines 100 ms apart (${lines})`,
      !!drop && drop.toValue === 1 && row().props.accessibilityState.expanded === true
      && find('task-rail').length === 1 && lines.slice(0, 3).join() === '120,220,320']);
    const go = page.root.findAll((n) => n.props.accessibilityRole === 'link' && typeof n.props.onPress === 'function')[0];
    await act(async () => { go.props.onPress(); });
    checks.push(['open: it shows where the ticket is and its number, and Go details asks for #177',
      /Done/.test(text()) && /#177/.test(text()) && JSON.stringify(went) === '[177]']);
    started.length = 0;
    await act(async () => { row().props.onPress(); });
    checks.push(['close: the dropdown goes back in 300 ms and is gone',
      started.some((s) => s.kind === 'timing' && s.toValue === 0 && s.duration === 300) && find('task-rail').length === 0
      && row().props.accessibilityState.expanded === false]);

    // Open, and the card's latest detail changes under it: the open row says the new one.
    const said = (detail) => h(R.theme.ForceScheme, { scheme: 'dark' }, h(View, null,
      h(CardLink, { ticket: 178, column: 'In Progress', status: { state: 'running', round: 1 }, title: 'A floating chat', detail, onPress() {} })));
    await act(async () => { page = TR.create(said('Writing the tests')); });
    await act(async () => { row().props.onPress(); });
    const firstSaid = /Writing the tests/.test(text());
    await act(async () => { page.update(said('Running the browser checks')); });
    checks.push(['open: the card\'s latest detail is a line, and when only it changes the open row shows the new one',
      firstSaid && /Running the browser checks/.test(text()) && !/Writing the tests/.test(text())
      && row().props.accessibilityState.expanded === true]);
    await act(async () => page.unmount());

    // A notice, opened.
    const notice = { ticket: 157, state: 'done', title: 'Match mobile chat grouping to the web', report: 'It is merged.',
                     facts: ['🔀 merged into main (1664073)'], after: '' };
    went = [];
    await mount(h(TicketNoticeRow, { notice, onTicket: (n) => went.push(n) }));
    checks.push(['notice: a done badge and pill, closed', find('task-badge-done').length === 1 && find('task-pill-done').length === 1
      && !/It is merged/.test(text())]);
    await act(async () => { row().props.onPress(); });
    const go2 = page.root.findAll((n) => n.props.accessibilityRole === 'link' && typeof n.props.onPress === 'function')[0];
    await act(async () => { go2.props.onPress(); });
    checks.push(['notice: opened, the report, the fact line, and Go details for #157',
      /It is merged/.test(text()) && /merged into main \(1664073\)/.test(text()) && JSON.stringify(went) === '[157]']);

    // The box it opens in starts at height 0, and a child in the flow is measured within that.
    const measured = () => page.root.findAll((n) => n.type === View && typeof n.props.onLayout === 'function')[0];
    checks.push(['open: the dropdown is measured outside its clipping box\'s height, so all of it shows',
      styleOf(measured()).position === 'absolute']);

    // Reduce Motion.
    // Switched on in Settings while the app runs; the next rows know it from their first frame.
    await act(async () => { switched(true); });
    await mount(h(TaskStack, null, [0, 1].map((i) => h(CardLink, { key: i, index: i, ticket: 180 + i, column: 'In Progress',
      status: { state: i ? 'done' : 'running', round: 1 }, title: `Ticket ${i}`, onPress() {} }))));
    const before = started.slice();
    checks.push([`reduce motion: the running ring holds still and nothing fades in or pops (${JSON.stringify(before)})`,
      find('task-ring-running').length === 1 && before.length === 0]);
    started.length = 0;
    await act(async () => { row().props.onPress(); });
    const capsule2 = find('task-row')[0];
    const chevron = find('task-chevron')[0];
    checks.push([`reduce motion: the dropdown is simply open — no animation, square-ish corners, chevron turned (${JSON.stringify(started)})`,
      started.length === 0 && find('task-rail').length === 1 && styleOf(capsule2).borderRadius === 14
      && styleOf(measured()).position === undefined
      && JSON.stringify(styleOf(chevron).transform) === '[{"rotate":"180deg"}]']);
    await act(async () => { row().props.onPress(); });
    checks.push(['reduce motion: and simply shut', started.length === 0 && find('task-rail').length === 0
      && styleOf(find('task-row')[0]).borderRadius === 22]);
  } finally {
    A.timing = real.timing;
    A.loop = real.loop;
    R.words.keys();
    if (page) await act(async () => page.unmount());
  }
})();

module.exports = { checks, ready };

if (require.main === module) {
  ready.then(() => {
    let bad = 0;
    for (const [name, ok] of checks) {
      console.log((ok ? '  ok    ' : '  FAIL  ') + name);
      if (!ok) bad++;
    }
    console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
    process.exit(bad ? 1 : 0);
  }, (e) => { console.error(e); process.exit(1); });
}
