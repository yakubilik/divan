/** The company board's item screen, and how the phone reads that board: who may
 *  press what, what the activity says and where it stands, and the requests the
 *  store really makes. No phone; the screens are stood up in `render-divan.cjs`
 *  and pressed through react-test-renderer, where a sheet can open.
 *
 *  Run: node scripts/test-board-item.cjs
 */
const path = require('path');
const { R } = require('./render-chat.cjs');
const F = require('./board-fixture.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const RN = require('react-native');
const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}

/** A scroll view that says where it was sent: nothing here has a height. */
const SENT = [];
const Box = RN.ScrollView;
RN.ScrollView = R.React.forwardRef(function ScrollView(props, ref) {
  R.React.useImperativeHandle(ref, () => ({
    scrollToEnd: () => SENT.push([props.accessibilityLabel ?? 'page', 'end']),
    scrollTo: ({ y }) => SENT.push([props.accessibilityLabel ?? 'page', y]),
  }));
  return h(Box, props);
});

// The app's own dialogs, kept so they can be answered.
const overlay = require('../src/components/overlay');
const ASKED = [];
overlay.prompt = (o) => ASKED.push(o);
overlay.alert = (title) => ASKED.push({ title });

const B = require(path.join(root, 'src/board.ts'));
const I = require(path.join(root, 'src/i18n.ts'));
const K = require(path.join(root, 'src/tokens.ts'));
const Item = require(path.join(root, 'app/board-item/[id].tsx')).default;
const Board = require(path.join(root, 'app/board.tsx')).default;

const checks = [];
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const flush = async () => { await act(async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); }); };
const words = (n) => (typeof n === 'string' ? n : (n?.children ?? []).map(words).join(''));

/** A screen that can be pressed, and what is on it. */
async function open(Screen, over, params = {}) {
  const made = F.store(over);
  // A store that redraws the screen when it is written to, as the app's does.
  let tree;
  const redraw = () => act(() => { tree.update(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Screen, { key: 's' }))); });
  R.store.reset();
  R.params.reset();
  R.menus.reset();
  ASKED.length = 0;
  SENT.length = 0;
  R.store.set({ ...made.state, setDraft: (key, d) => { R.store.set({ drafts: { ...R.state().drafts, [key]: d } }); } });
  R.params.set(params);
  await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Screen, { key: 's' }))); });
  const all = (test) => tree.root.findAll((n) => typeof n.type !== 'string' && test(n.props));
  return {
    calls: made.calls, tree, redraw,
    text: () => words(tree.root),
    labels: () => all((p) => typeof p.onPress === 'function' && typeof p.accessibilityLabel === 'string').map((n) => n.props.accessibilityLabel),
    /** What can be pressed with these words on it, by its label or by its text. */
    find: (name) => tree.root.findAll((n) => n.type === RN.Pressable && (n.props.accessibilityLabel === name || words(n) === name)),
    async press(name) {
      const [p] = this.find(name);
      if (!p) throw new Error(`nothing to press called ${name}`);
      await act(async () => { p.props.onPress(); });
      await flush();
    },
    field: (name) => tree.root.findAll((n) => n.type === RN.TextInput && n.props.accessibilityLabel === name)[0] ?? null,
    async type(name, text) { await act(async () => { this.field(name).props.onChangeText(text); }); redraw(); },
    scroller: (name) => tree.root.findAll((n) => n.type === Box && n.props.accessibilityLabel === name)[0],
    async choose(label) { await act(async () => { R.menus.last().items.find((i) => i.label === label).onPress(); }); await flush(); },
    close() { act(() => tree.unmount()); },
  };
}
const ITEM = (detail) => ({ id: detail.item.id, host: 'h1' });

// ── 1 · what is under the title, and what is behind the dots ────────────────
async function head() {
  for (const scheme of ['dark', 'light']) {
    R.store.reset();
    R.store.set(F.store({ detail: F.ASKING }).state);
    R.params.set(ITEM(F.ASKING));
    const page = R.render(scheme, h(Item));
    const under = page.slice(page.indexOf(`>${F.ASKING.item.title}<`), page.indexOf('>Activity<'));
    checks.push([`${scheme}: under the title there is the state and nothing else about the item`,
      under.includes('>In progress<') && !/>(Coder|High|identity|Quire|Assignee|Priority)</.test(under)
      && page.includes('>QUI-66<') && page.includes(`>${F.ASKING.summary}<`)
      && R.styles(page).filter((s) => s.borderColor === K.tokensFor(scheme).amberRing && s.padding === 15).length === 1]);
  }
  const s = await open(Item, { detail: F.ASKING }, ITEM(F.ASKING));
  await s.press('Details');
  const sheet = s.text();
  const rows = s.labels();
  checks.push(['the three dots open the assignee, priority, labels and project, each a control where the daemon takes it',
    ['Assignee', 'Coder', 'Priority', 'High', 'Labels', 'identity', 'Project', 'Quire'].every((w) => sheet.includes(w))
    && rows.includes('Priority: High') && rows.includes('Labels: identity')
    // A ticket in the queue stays the agent's, and no request moves an item to another product.
    && !rows.some((l) => /^(Assignee|Project)/.test(l))]);
  await s.press('Priority: High');
  await s.choose('Low');
  checks.push(['…and a change there is the request for it', eq(s.calls, [{ host: 'h1', type: 'board.item.update', data: { item_id: 'i66', priority: 'low' } }])]);
  s.close();

  const sam = await open(Item, { who: 'sam', detail: F.ASKING }, ITEM(F.ASKING));
  await sam.press('Details');
  checks.push(['somebody who may not change it reads the same sheet with no control in it',
    sam.text().includes('Assignee') && !sam.labels().some((l) => /^(Assignee|Priority|Labels)/.test(l))]);
  sam.close();
}

// ── 2 · the agent's question, and a request ─────────────────────────────────
async function deciding() {
  const s = await open(Item, { detail: F.ASKING }, ITEM(F.ASKING));
  const said = [s.find('Merge it by hand').length, s.find('Wait').length];
  await s.press('Merge it by hand');
  await s.type('Reply…', 'After lunch');
  await act(async () => { s.tree.root.findAll((n) => n.type === RN.Pressable && n.props.accessibilityLabel === 'Send')[0].props.onPress(); });
  await flush();
  checks.push(['the admin answers the agent with the words found in its question, or their own',
    eq(said, [1, 1]) && !s.text().includes('Waiting for') && eq(s.calls.map((c) => [c.type, c.data.text]),
      [['board.answer', 'Merge it by hand'], ['board.answer', 'After lunch']])]);
  s.close();

  const r = await open(Item, { detail: F.REQUEST }, ITEM(F.REQUEST));
  const page = r.text();
  await r.press('Approve');
  await r.press('Reject');
  const empty = await ASKED[0].submit('  ');
  await act(async () => { await ASKED[0].submit('Not with made-up text'); });
  checks.push(['the admin reads a request in the person’s words and approves it, or rejects it with a reason',
    page.includes(F.REQUEST.request.what_and_why) && page.includes(F.REQUEST.request.preview_note) && !!empty
    && eq(r.calls.map((c) => c.data), [{ item_id: 'i69', decision: 'approve' },
      { item_id: 'i69', decision: 'reject', note: 'Not with made-up text' }])]);
  r.close();

  // The request as it is now, with the repository and branch it goes into,
  // is what is approved: its digest goes with the approval. Before the
  // request itself has been read there is nothing to decide.
  const now = { ...F.REQUEST, request: { ...F.REQUEST.request, title: 'Dark mode, and a new font', digest: 'a'.repeat(64) } };
  const d = await open(Item, { detail: now }, ITEM(now));
  const shown = d.text();
  await d.press('Approve');
  d.close();
  const unread = await open(Item, { detail: null }, ITEM(F.REQUEST));
  checks.push(['the admin approves the request as it is shown, its title, repository and branch, and nothing before it is read',
    shown.includes('Dark mode, and a new font') && shown.includes('quire · dark')
    && eq(d.calls.map((c) => c.data), [{ item_id: 'i69', decision: 'approve', digest: 'a'.repeat(64) }])
    && !unread.find('Approve').length && !unread.find('Reject').length]);
  unread.close();

  for (const [name, detail] of [['a question', F.ASKING], ['a request', F.REQUEST]]) {
    const w = await open(Item, { who: 'sam', detail }, ITEM(detail));
    checks.push([`anybody else reads "Waiting for Yakup" under ${name}, and no button`,
      w.text().split('Waiting for Yakup').length === 2 && !w.field('Reply…')
      && ['Approve', 'Reject', 'Merge it by hand', 'Wait'].every((b) => !w.find(b).length)]);
    w.close();
  }
  const admin = F.snapshot();
  const decided = { ...F.REQUEST.item, request_state: 'approved' };
  checks.push(['a request that is decided is not decided again, and an answered question stays while a reply to it is being typed',
    !B.controls(admin, decided).decide && B.questionShown(null, 'q?', 'half a sen') === 'q?' && B.questionShown(null, 'q?', ' ') === null]);
}

// ── 3 · the activity and the comment box ────────────────────────────────────
async function reading() {
  const rows = B.activity(F.snapshot('sam'), F.ASKING, (k) => I.t(k));
  const lines = rows.map((r) => (r.kind === 'comment' ? `${r.who}: ${r.text}`
    : `${typeof r.who === 'string' ? r.who : I.t(r.who.key)} · ${I.t(r.what.key, r.what.params)}`));
  checks.push(['the activity is oldest first in plain phrases, and going to be checked is not a move', eq(lines, [
    'Yakup · created the item', 'Yakup · assigned it to Coder', 'Coder · moved it to In progress',
    'Sam: Does this cover the admin panel too?', 'Yakup: Both. They share one layer.', 'Yakup · set the priority to High',
    'Coder · finished the build', 'Verifier · passed the tests', 'Verifier · passed the check', 'Coder · asked a question',
    'Sam: The overlap is probably the session file.', 'Yakup: Looking at the diff now.'])
    && eq(rows.filter((r) => r.mine).length, 2)]);

  // A step that is still going, and then ends between two lines already read.
  const going = { ...F.ASKING, activity: [...F.ASKING.activity, F.step('worker', 3, 0)] };
  checks.push(['a step is said once it has ended, so a line already read never changes place',
    B.activity(F.snapshot(), going, (k) => I.t(k)).length === rows.length]);

  // Planning changes and limit-stopped steps carry their phrase and reason.
  const snapWithPlan = { ...F.snapshot('sam'),
    sprints: [{ id: 's1', project_id: 'p1', name: 'Sprint 4', state: 'active', seq: 1 }],
    items: [...F.snapshot('sam').items, { id: 'ep1', ref: 'Q-10', title: 'Billing', project_id: 'p1', column: 'in_progress' }] };
  const planRows = B.activity(snapWithPlan, { request: null, activity: [
    F.ev(20, 40, 'kind', 'yakup', { to: 'bug' }),
    F.ev(21, 35, 'sprint', 'yakup', { to: 's1' }),
    F.ev(22, 30, 'sprint', 'yakup', { to: '' }),
    F.ev(23, 25, 'epic', 'yakup', { to: 'ep1' }),
    F.ev(24, 20, 'epic', 'yakup', { to: '' }),
    F.ev(25, 15, 'parent', 'yakup', { to: 'ep1' }),
    { kind: 'step', who: '', at: F.NOW - 10, data: { stage: 'worker', round: 1, outcome: 'limited', ended_at: F.NOW - 10, note: '5h window exhausted' } },
  ] }, (k) => I.t(k));
  const planLines = planRows.map((r) => `${typeof r.who === 'string' ? r.who : I.t(r.who.key)} · ${I.t(r.what.key, r.what.params)}${r.note ? ` (${r.note})` : ''}`);
  checks.push(['planning events and limit-stopped steps show their phrase and reason', eq(planLines, [
    'Yakup · set the type to Bug',
    'Yakup · moved it to Sprint 4',
    'Yakup · moved it to the backlog',
    'Yakup · added it to Q-10 Billing',
    'Yakup · took it out of its epic',
    'Yakup · made it a subtask of Q-10 Billing',
    'Coder · hit the usage limit (5h window exhausted)',
  ])]);

  const s = await open(Item, { who: 'sam', detail: F.ASKING }, ITEM(F.ASKING));
  const list = () => s.scroller('Activity');
  const size = (height) => act(() => { list().props.onContentSizeChange(390, height); });
  const lay = (height) => act(() => { list().props.onLayout({ nativeEvent: { layout: { height } } }); });
  const style = R.flatten(list().props.style);
  lay(240); size(900);
  const opened = SENT.slice();
  SENT.length = 0;
  // Somebody else's comment, brought by a poll.
  const more = { ...F.ASKING, activity: [...F.ASKING.activity, F.ev(10, 5, 'comment', 'yakup', { text: 'Yes, merge it.' })] };
  R.store.set({ boardItem: { host: 'h1', id: 'i66', detail: more, error: null, gone: false } });
  s.redraw(); size(980);
  const polled = SENT.slice();
  act(() => { list().props.onScroll({ nativeEvent: { contentOffset: { y: 660 } } }); });
  lay(140);                                           // the keyboard came up
  const typing = SENT.slice();
  SENT.length = 0;
  // …and this person's own.
  await s.type('Leave a comment', 'Thanks');
  await s.press('Send');
  R.store.set({ boardItem: { host: 'h1', id: 'i66', error: null, gone: false,
    detail: { ...more, activity: [...more.activity, F.ev(11, 1, 'comment', 'sam', { text: 'Thanks' })] } } });
  s.redraw(); size(1060);
  checks.push(
    ['with eleven entries the activity has a height of its own and scrolls inside it, opened at the newest',
      B.ACTIVITY_MIN === 160 && style.position === 'absolute' && style.top === 0 && style.bottom === 0
      && R.styles(R.render('dark', h(Item))).some((x) => x.minHeight === B.ACTIVITY_MIN && x.flexGrow === 1)
      && opened.length > 0 && opened.every(([, to]) => to === 'end')],
    ['a comment somebody else wrote scrolls nothing, the keyboard keeps the last lines in view, and one’s own goes to the newest',
      eq(polled, []) && eq(typing, [['Activity', 760]]) && eq(s.calls.map((c) => [c.type, c.data.text]), [['board.comment', 'Thanks']])
      && eq(SENT, [['Activity', 'end']])],
  );
  // Words typed while a comment is on its way stay in the box once it has gone.
  let arrived;
  R.store.set({ writeBoard: (host, type, data) => { s.calls.push({ host, type, data });
    return new Promise((done) => { arrived = () => done({ event: null }); }); } });
  s.redraw();
  await s.type('Leave a comment', 'On it');
  await s.press('Send');
  await s.type('Leave a comment', 'On it and one more thing');
  await act(async () => { arrived(); });
  await flush();
  checks.push(['words typed while a comment is being sent stay in the box after it has gone',
    R.state().drafts['board-comment:h1:i66']?.text === 'and one more thing']);
  // The foot is outside every scroll view and inside the view the keyboard lifts.
  const above = [];
  for (let n = s.field('Leave a comment').parent; n; n = n.parent) above.push(n.type);
  checks.push(['the comment box is pinned under the page, on the keyboard',
    above.includes(RN.KeyboardAvoidingView) && !above.includes(Box) && s.tree.root.findByType(RN.KeyboardAvoidingView).props.behavior === 'padding']);
  s.close();
}

// ── 4 · moving it ───────────────────────────────────────────────────────────
async function moving() {
  const s = await open(Item, { who: 'sam', detail: F.MINE }, ITEM(F.MINE));
  await s.press('State: Backlog');
  const offered = R.menus.last().items.map((i) => i.label);
  await s.choose('In progress');
  checks.push(['the state pill of an item that is yours moves it',
    eq(offered, ['Backlog', 'Queued', 'In progress', 'Done'])
    && eq(s.calls, [{ host: 'h1', type: 'board.item.move', data: { item_id: 'i67', column: 'in_progress' } }])]);
  s.close();

  const pill = async (who, detail) => {
    const p = await open(Item, { who, detail }, ITEM(detail));
    const can = p.labels().some((l) => l.startsWith('State: '));
    p.close();
    return can;
  };
  const sam = F.snapshot('sam').you, admin = F.snapshot().you;
  const of = (seq) => F.ITEMS.find((i) => i.seq === seq);
  checks.push(['…and is only a word on one that is not: the agent’s, a request, somebody else’s; the admin may move any',
    !(await pill('sam', F.ASKING)) && !(await pill('sam', F.REQUEST)) && await pill('yakup', F.ASKING)
    && B.mayChange(sam, of(64)) && !B.mayChange(sam, { ...of(64), assignee: F.person(F.YAKUP) })
    && F.ITEMS.every((i) => B.mayChange(admin, i)) && !B.controls(F.snapshot(), of(47)).move]);

  // A title in the owner's language is filed as it is: the move goes straight through.
  const turkish = { ...F.ASKING, item: { ...of(62), title: `Mail${String.fromCharCode(0x131)}` }, question: null, activity: [] };
  const t = await open(Item, { detail: turkish }, ITEM(turkish));
  const asked = [];
  R.store.set({ writeBoard: async (_h, type, data) => {
    asked.push([type, data]);
    return { item: turkish.item, error: null };
  } });
  t.redraw();
  const before = ASKED.length;
  await t.press('State: Queued');
  await t.choose('In progress');
  await t.press('Details');
  checks.push(['an item in the owner\u2019s language handed to the agent moves without asking for an English title',
    ASKED.length === before && eq(asked, [['board.item.move', { item_id: 'i62', column: 'in_progress' }]])
    && !t.field('English title')]);
  t.close();
}

// ── 5 · the board's own sheets ──────────────────────────────────────────────
async function sheets() {
  const two = [{ id: 'h1', name: 'studio' }, { id: 'h2', name: 'mini' }];
  const s = await open(Board, { who: 'sam', hosts: two });
  R.store.set({ boardDoors: { h1: 'home', h2: 'relay' }, boards: { ...R.state().boards, h2: { snap: F.snapshot('sam', { items: [] }), error: null } } });
  s.redraw();
  await s.press('Project: Quire');
  const listed = s.text();
  await s.press('HHush');
  const hush = s.labels().includes('Project: Hush') && !s.find('HHush').length;
  await s.press('Project: Hush');
  await s.press('mini');
  checks.push(['the name opens the products, and the computers where more than one has a board',
    ['studio', 'mini', 'Quire', 'Hush'].every((w) => listed.includes(w)) && hush && s.labels().includes('In progress 0')]);
  s.close();

  const f = await open(Board, {});
  await f.press('Filters');
  const groups = ['State', 'Assignee', 'Priority', 'Labels'].every((g) => f.text().includes(g));
  await f.press('identity');
  checks.push(['the filter has the state, the assignee, the priority and the labels, and the board behind it follows',
    groups && f.labels().includes('In progress 2') && f.labels().includes('Backlog 0')]);
  await f.press('Clear');
  await f.press('Backlog');
  checks.push(['…one on the state leaves its column open', f.labels().includes('Backlog 3') && !f.labels().includes('In progress 3')]);
  f.close();

  const c = await open(Board, { who: 'sam' });
  await c.press('New item');
  await c.type('Title', 'Order the badges');
  await c.press('Agent');
  await c.press('Create');
  checks.push(['+ writes one down: for the agent, by somebody who is not the admin, in the backlog with no other choice',
    eq(c.calls, [{ host: 'h1', type: 'board.item.create', data: { project_id: 'p1', title: 'Order the badges', summary: '', priority: 'medium',
      labels: [], column: 'ice_box', assignee: { kind: 'agent' } } }]) && !c.labels().some((l) => l.startsWith('State: '))]);
  c.close();
}

// ── 6 · the store, over a socket of the test's own ──────────────────────────
async function asking() {
  const { useStore } = require('../src/store.ts');
  const { client } = require('../src/ws.ts');
  const state = () => useStore.getState();
  const calls = [];
  let board = F.snapshot();
  client.call = async (type, data) => {
    if (type.startsWith('board.')) calls.push([type, data]);
    if (type === 'board.snapshot') return data.since === board.rev ? { rev: board.rev, same: true } : board;
    if (type === 'board.item.get') return F.MINE;
    if (type === 'board.item.move') {
      board = { ...board, rev: 8, items: board.items.map((i) => (i.id === 'i67' ? { ...i, column: 'queued' } : i)) };
      return { item: board.items.find((i) => i.id === 'i67'), error: null };
    }
    return {};
  };
  useStore.setState({ hosts: [{ id: 'h1', name: 'own', host: 'x', port: 1, token: 't' }], activeHostId: 'h1',
                      host: { id: 'h1', name: 'own', host: 'x', port: 1, token: 't' }, conn: 'online' });
  const status = (data) => client.handle(JSON.stringify({ type: 'event', event: 'host.status', data }));
  status({ name: 'own', board: 'relay' });
  const said = state().boardDoors.h1;
  status({ name: 'own' });
  const unsaid = state().boardDoors.h1;
  status({ name: 'own', board: 'relay' });
  checks.push(['a computer’s status is what says it has a board', said === 'relay' && unsaid === undefined && B.doorOf({ board: 'x' }) === null]);

  await state().loadBoard('h1');
  const first = state().boards;
  await state().loadBoard('h1');
  const still = state().boards === first;
  await state().loadBoardItem('h1', 'i67');
  calls.length = 0;
  await state().writeBoard('h1', 'board.item.move', { item_id: 'i67', column: 'queued' });
  checks.push(['an open board is asked only for what changed, draws nothing when nothing did, and reads a write back at once',
    B.BOARD_POLL_MS === 4000 && still && eq(calls, [['board.item.move', { item_id: 'i67', column: 'queued' }],
      ['board.snapshot', { since: 7 }], ['board.item.get', { item_id: 'i67' }]])
    && state().boards.h1.snap.items.find((i) => i.id === 'i67').column === 'queued']);
}

// ── 7 · long epic title in Details and right-edge MenuHost clamping ─────────
async function longTitles() {
  // audit: language-data — long epic title from ticket #182
  const LONG_EPIC = 'Pilot ilk s\u00fcr\u00fcm (14 Ara toplant\u0131s\u0131) ve \u00e7ok daha uzun bir ba\u015fl\u0131k';
  // audit: end-language-data
  const epic = {
    ...F.ITEMS[0], id: 'e99', ref: 'QUI-99', seq: 99, title: LONG_EPIC, kind: 'epic', epic_id: '', sprint_id: '',
  };
  const card = { ...F.MINE.item, epic_id: 'e99' };
  const snap = F.snapshot('yakup', { items: [...F.ITEMS.map((i) => (i.id === card.id ? card : i)), epic] });
  const s = await open(Item, { who: 'yakup', snap, detail: { ...F.MINE, item: card } }, ITEM({ ...F.MINE, item: card }));
  await s.press('Details');
  const epicText = s.tree.root.findAll((n) => n.props?.['data-rn'] === 'Text' && n.children?.includes(LONG_EPIC))[0];
  const textStyle = epicText ? JSON.parse(epicText.props['data-style']) : {};
  let rowBody = epicText?.parent;
  while (rowBody && !(rowBody.props?.['data-rn'] === 'View' && JSON.parse(rowBody.props['data-style']).minHeight === 52)) rowBody = rowBody.parent;
  const bodyStyle = rowBody ? JSON.parse(rowBody.props['data-style']) : {};
  let slotView = rowBody?.parent;
  while (slotView && !(slotView.props?.['data-rn'] === 'View' && JSON.parse(slotView.props['data-style']).flex === 1)) slotView = slotView.parent;
  const slotStyle = slotView ? JSON.parse(slotView.props['data-style']) : {};
  checks.push(['a long epic title in Details stays on one ellipsized line inside a non-wrapping minWidth:0 DetailRow',
    !!epicText && epicText.props['data-lines'] === '1' && textStyle.flexShrink === 1
    && bodyStyle.flexWrap === 'nowrap' && bodyStyle.minWidth === 0 && slotStyle.minWidth === 0]);
  s.close();

  const { MenuHost, openMenu, closeMenu } = require(path.join(root, 'src/components/overlay.tsx'));
  let hostTree;
  await act(async () => { hostTree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(MenuHost))); });
  await act(async () => {
    openMenu({
      anchor: { x: 340, y: 300, width: 40, height: 36 },
      width: 420,
      items: [{ label: LONG_EPIC, checked: true, onPress: () => {} }],
    });
  });
  const menuBox = hostTree.root.findAll((n) => typeof n.props?.onLayout === 'function' && n.props?.style?.position === 'absolute')[0];
  const ms = menuBox ? R.flatten(menuBox.props.style) : {};
  const winW = RN.useWindowDimensions().width;
  checks.push(['MenuHost clamps wide menus near the right edge strictly inside the phone screen',
    !!menuBox && ms.left >= 12 && ms.width <= winW - 24 && ms.left + ms.width <= winW - 12]);
  await act(async () => { closeMenu(); });
  await act(async () => { hostTree.unmount(); });
}

(async () => {
  R.words.real();
  await head();
  await deciding();
  await reading();
  await moving();
  await sheets();
  await asking();
  await longTitles();
  let bad = 0;
  for (const [name, ok] of checks) {
    console.log((ok ? '  ok    ' : '  FAIL  ') + name);
    if (!ok) bad++;
  }
  console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
  process.exit(bad ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
