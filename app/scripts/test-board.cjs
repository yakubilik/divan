/** One product's board, checked without a phone: the four columns, the mark on a
 *  card, the machine it runs on, and what Done is allowed to draw; then the
 *  company board the Board button opens (its items: test-board-item.cjs).
 *  Run: node scripts/test-board.cjs  (also folded into test-ustabasi.cjs.)
 */
const path = require('path');
const R = require('./render-divan.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;

const B = require(path.join(root, 'src/board.ts'));
const M = require(path.join(root, 'src/divan.ts'));
const K = require(path.join(root, 'src/tokens.ts'));

const checks = [];
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const NOW = Math.floor(Date.now() / 1000);
const MIN = 60;
const HOUR = 3600;
const DAY = 24 * HOUR;
const QUIET = 2 * HOUR + 14 * MIN;

const branch = (kind, name, o = {}) => ({
  id: `${kind}-id`, kind, name, summary: o.summary || '', summary_at: o.at ?? null,
  cards: o.cards || {}, open: o.open || 0,
});
const project = (name, o = {}) => ({
  id: `${name}-id`, name, slug: name.toLowerCase().replace(/[^a-z0-9]+/g, '-'),
  summary: o.summary || '', kind: o.kind || '',
  repos: o.repos || [], sort: 0, archived: false, created_at: 0, updated_at: o.updated_at || NOW - 60,
  branches: o.branches || [], counts: o.counts || {},
  running: o.running || 0, waiting: o.waiting || 0, summary_line: '',
});
const card = (id, o = {}) => ({
  id, project_id: 'Quire-id', branch_id: 'engineering-id', branch: 'engineering',
  column: o.column || 'in_progress', position: o.position || 0, title: o.title || id,
  summary: o.summary || '', executor: o.executor ?? 'coding_agent', machine: o.machine ?? null,
  repo: null, ustabasi_id: o.ustabasi ?? null, agent_status: o.status ?? null,
  agent_status_at: o.at ?? null, agent_detail: o.detail || '', created_at: 0, updated_at: o.updated ?? 0,
  moved_at: o.moved ?? null,
});
const snapshot = (machine, o) => ({ machine, os: 'Darwin', at: o.at ?? NOW, projects: o.projects || [],
  cards: o.cards || [], agents: o.agents || [], quota: null, activity: o.activity || {}, queue: {} });
const paired = (id, name, o) => ({ id, name, state: { snapshot: o.snapshot ?? null, at: o.at ?? null,
  reachable: !!o.reachable, error: null, old: false } });

const QUIRE = (o = {}) => project('Quire', {
  kind: 'SaaS', summary: 'client portals for studios', repos: ['/r/quire'],
  running: 2, waiting: 2, updated_at: o.updated_at,
  counts: o.counts || { ice_box: 11, queued: 3, in_progress: 6, done: 48 },
  branches: [branch('engineering', 'Engineering', { open: 9, cards: o.counts || { in_progress: 6 } })],
});

/** The studio, with one card in every state the board draws and two finished
 *  ones — yesterday's, and one from two hundred days ago. */
const STUDIO = paired('h1', 'studio', {
  reachable: true, at: NOW - 10,
  snapshot: snapshot('studio', { at: NOW - 10, projects: [QUIRE()],
    cards: [
      card('q1', { status: 'asking', ustabasi: 12, title: 'Webhook retry policy',
                   summary: 'Failed Stripe webhooks are dropped after 3 tries.',
                   detail: 'Retry five times, or ten?' }),
      card('r1', { column: 'review', status: 'running', at: NOW - 8 * MIN, position: 5, ustabasi: 14,
                   title: 'Payment flow with Stripe' }),
      card('q2', { status: 'failed', at: NOW - 9 * HOUR, position: 1, ustabasi: 7,
                   title: 'Price localisation for GBP' }),
      card('q3', { status: 'running', at: NOW - 12 * MIN, position: 2, ustabasi: 9,
                   title: 'Bulk invite clients from a CSV' }),
      card('q4', { status: 'verified', position: 3, title: 'Invoice PDF redesign' }),
      card('q5', { executor: 'human', position: 4, moved: NOW - DAY,
                   title: 'Write the onboarding email' }),
      card('q6', { column: 'queued', title: 'Comparison page: Quire vs Notion' }),
      card('q7', { column: 'ice_box', title: 'Zapier integration' }),
      card('d1', { column: 'done', status: 'verified', moved: NOW - 2 * DAY, title: 'Pricing page A/B test' }),
      card('d2', { column: 'done', status: 'verified', moved: NOW - 200 * DAY, title: 'Client comments on files' }),
    ],
    agents: [] }),
});

/** …and the laptop with the lid shut, with the same product on it and a worker
 *  that was stuck when it stopped answering. */
const MINI = paired('h2', 'mini', {
  at: NOW - QUIET, reachable: false,
  snapshot: snapshot('mini', { at: NOW - QUIET,
    projects: [QUIRE({ updated_at: NOW - 300, counts: { in_progress: 1 } })],
    cards: [card('m1', { status: 'blocked', at: NOW - (HOUR + 12 * MIN), ustabasi: 21,
                         title: 'Fix portal login on Safari 17' })] }),
});

const NEVER = paired('h3', 'cloud', { reachable: false, at: null, snapshot: null });

/** A product whose board has never had a card on it. */
const FRESH = paired('h1', 'studio', { reachable: true, at: NOW - 10,
  snapshot: snapshot('studio', { at: NOW - 10,
    projects: [project('Pebble', { branches: [branch('engineering', 'Engineering')] })] }) });

const ONE = M.merge([STUDIO], NOW);
const TWO = M.merge([STUDIO, MINI], NOW);
const NEW = M.merge([FRESH], NOW);
const quire = M.project(TWO, 'quire');
const alone = M.project(ONE, 'quire');
const ago = (s) => (s == null ? '' : `${Math.round(s / 3600)}h`);
const of = (col, view = TWO, p = quire) => B.items(view, p, col, ago, 'h1');
const ids = (list) => list.map((i) => i.card.id).join(',');

// ── 1 · the four columns ────────────────────────────────────────────────────

{
  const four = B.tabs(quire, NOW);
  checks.push(
    ['the four columns are the board’s own, left to right, with its counts',
      eq(four.map((c) => c.key), ['ice_box', 'queued', 'in_progress', 'done'])
      && eq(four.map((c) => c.label), ['bdIceBox', 'bdQueued', 'bdInProgress', 'bdDone'])
      && eq(four.map((c) => c.count), [11, 3, 7, 1])],
    ['…and a column with cards in it never reads zero, whatever the counts say',
      B.tabs({ ...quire, counts: {} }, NOW).find((c) => c.key === 'in_progress').count === 7],
    ['a board opens on In Progress, and every column holds the cards a person put in it',
      B.OPENS_ON === 'in_progress'
      && ids(of('in_progress')) === 'm1,q1,q2,q3,q4,q5,r1'
      && ids(of('queued')) === 'q6' && ids(of('ice_box')) === 'q7'],
  );
}

// ── 2 · the mark on a card, and the machine under it ────────────────────────

{
  const by = Object.fromEntries(of('in_progress').map((i) => [i.card.id, i]));
  const mark = (id) => ({ ...by[id].mark, params: undefined });
  checks.push(
    ['every state the board draws is a mark of its own, in its own tone',
      eq(mark('q1'), { mark: '?', key: 'bdAsking', tone: 'amber', params: undefined })
      && eq(mark('m1'), { mark: '■', key: 'bdStuck', tone: 'red', params: undefined })
      && eq(mark('q2'), { mark: '×', key: 'bdFailed', tone: 'red', params: undefined })
      && eq(mark('q3'), { mark: '●', key: 'bdRunning', tone: 'run', params: undefined })
      && eq(mark('q4'), { mark: '✓', key: 'bdReviewed', tone: 'run', params: undefined })
      && eq(mark('q5'), { mark: '○', key: 'bdYours', tone: 'ink2', params: undefined })],
    ['…and a card nobody has picked up has none rather than a chip saying so',
      of('queued')[0].mark === null && of('ice_box')[0].mark === null],
    ['a card says which computer it runs on, and only where that is a question',
      by.q3.machine.name === 'studio' && by.m1.machine.name === 'mini'
      && by.q5.machine === null
      && of('in_progress', ONE, alone).every((i) => i.machine === null)],
    ['…and the one on the machine that has gone quiet says when it was last heard from',
      by.m1.machine.seen === NOW - QUIET && by.q3.machine.seen === null],
    ['the column says which machines it is spread over',
      eq(B.spread(quire, of('in_progress').map((i) => i.card)),
            [{ name: 'studio', n: 6 }, { name: 'mini', n: 1 }])
      && eq(B.spread(alone, of('in_progress', ONE, alone).map((i) => i.card)), [])],
  );
}

// ── 3 · a worker that failed overnight ──────────────────────────────────────

{
  const failed = of('in_progress').find((i) => i.card.id === 'q2');
  checks.push(
    ['a worker that failed overnight leaves its card where it was, marked with how long',
      failed.card.column === 'in_progress'
      && eq(failed.mark, { mark: '×', key: 'bdFailed', params: { d: '9h' }, tone: 'red' })],
    ['…and in no other column, because nothing but a person moves a card',
      ['ice_box', 'queued', 'done'].every((col) => !of(col).some((i) => i.card.id === 'q2'))],
  );
}

// ── 4 · Done ────────────────────────────────────────────────────────────────

{
  checks.push(
    ['Done draws the last month, newest first, and not the card finished in March',
      ids(of('done')) === 'd1' && B.DONE_WINDOW_S === 30 * DAY],
    ['…and says how many there are in all rather than pretending to hold them',
      eq(B.foot(quire, 'done', NOW), { key: 'bdDoneNote', params: { n: 48 } })
      && eq(B.foot({ ...quire, cards: quire.cards.filter((c) => c.column !== 'done') }, 'done', NOW),
            { key: 'bdDoneNone', params: { n: 48 } })],
    ['an empty column says so, and an empty Done with nothing behind it too',
      eq(B.foot({ ...quire, cards: [], counts: {} }, 'queued', NOW), { key: 'bdNothing' })
      && eq(B.foot({ ...quire, cards: [], counts: {} }, 'done', NOW), { key: 'bdNothing' })
      && B.foot(quire, 'in_progress', NOW) === null],
  );
}

// ── 5 · the way in ──────────────────────────────────────────────────────────

const F = require('./board-fixture.cjs');
const Dashboard = require(path.join(root, 'app/dashboard.tsx')).Dashboard;
const Board = require(path.join(root, 'app/board.tsx')).default;
const { Shell } = require(path.join(root, 'src/components/shell.tsx'));

function stand(state, params = {}) {
  R.store.reset();
  R.params.reset();
  R.nav.reset();
  R.store.set(state);
  R.params.set(params);
}
const hosts = (list, doors) => ({
  hosts: list.map((e) => ({ id: e.id, name: e.name })), host: { id: list[0].id }, activeHostId: list[0].id,
  divan: Object.fromEntries(list.map((e) => [e.id, e.state])), boardDoors: doors,
  conn: 'online', loadDivan() {}, ustabasi: null, ustabasiOld: false, loadUstabasi() {},
});

{
  // A computer that only relays, with no products of its own: the button is
  // about the board, never about what is on this computer.
  const EMPTY = paired('h9', 'own', { reachable: true, at: NOW, snapshot: snapshot('own', {}) });
  const line = (doors) => { stand(hosts([EMPTY], doors)); R.render('dark', h(Shell, { place: 'chat' })); return R.presses().map((p) => p.label); };
  const none = line({});
  const there = line({ h9: 'relay' });
  R.presses().find((p) => p.label === 'bdBoard').press();
  checks.push(['one press on the line over the chat list opens the board, next to Machine, with no products on the paired computer',
    there.indexOf('bdBoard') === there.indexOf('tabMachine') - 1 && eq(R.nav.pushed(), ['/board']) && !none.includes('bdBoard')]);

  const order = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
  checks.push(['with several boards the first computer in the phone\u2019s order is read, until another is picked, and a product opens where it is',
    B.boardHost(order, { b: 'relay', c: 'home' }) === 'b' && B.boardHost(order, { b: 'relay', c: 'home' }, 'c') === 'c'
    && B.boardHost(order, {}) === null && B.boardHostFor(order, { a: 'home', c: 'home' }, { c: 'quire-on-c' }) === 'c'
    && B.boardHostFor(order, { b: 'relay' }, { a: 'x' }) === 'b']);
}

{
  /** The same studio, whose Quire has a Plane project: the board is not that page. */
  const PLANE = 'http://thinkpad:8090/skola/projects/p1/issues/';
  const PLANED = { ...STUDIO, state: { ...STUDIO.state, snapshot: { ...STUDIO.state.snapshot,
    projects: STUDIO.state.snapshot.projects.map((p) => (p.slug === 'quire' ? { ...p, plane: PLANE } : p)) } } };
  stand(hosts([PLANED, MINI], { h1: 'home' }), { project: 'quire' });
  R.render('dark', h(Dashboard));
  R.presses().filter((p) => p.text.includes('bdBoard'))[0].press();
  const pressed = R.nav.pushed();
  stand(hosts([PLANED, MINI], { h1: 'home' }), { project: 'quire', tab: 'board', col: 'queued' });
  const linked = R.render('dark', h(Dashboard));
  checks.push(['a product\u2019s Board face is the company board on that product, pressed or by its old address, and no web view',
    eq(pressed, ['/board?host=h1&project=quire']) && !linked.includes('data-webview')
    && eq(R.nav.replaced(), ['/board?host=h1&project=quire&col=queued'])]);

  // Plane is no longer opened from there, and still works where it is.
  const { PlaneBoard } = require(path.join(root, 'src/components/plane.tsx'));
  checks.push(['the merged product still carries the Plane page of whichever machine has one, and its page still draws',
    M.project(M.merge([MINI, PLANED], NOW), 'quire').plane === PLANE && M.project(M.merge([STUDIO], NOW), 'quire').plane === ''
    && R.render('dark', h(PlaneBoard, { url: PLANE })).includes(`data-webview="${PLANE}"`)]);
}

// ── 6 · the company board ───────────────────────────────────────────────────

const refs = (list) => list.map((i) => i.seq);
const board = (scheme, state, params) => { stand(state, params); return R.render(scheme, h(Board)); };

{
  const snap = F.snapshot();
  const at = (col, filter = B.NO_FILTER) => B.columnView(snap, 'p1', filter, col);
  checks.push(
    ['four columns with their counts: what is being checked is in progress, a cancelled item is folded under Done',
      eq(at('in_progress').chips.map((c) => [c.label, c.count]),
         [['boBacklog', 3], ['bdQueued', 1], ['boInProgress', 3], ['bdDone', 2]])
      && eq(refs(at('in_progress').items), [66, 68, 65]) && eq(refs(at('done').items), [48, 49])
      && eq(refs(at('done').cancelled), [47]) && !at('queued').cancelled.length],
    ['a chosen chip that is cut off is brought in whole, and a whole one moves nothing',
      B.chipInView(0, 390, { x: 342, width: 77 }) === 45 && B.chipInView(45, 390, { x: 220, width: 114 }) === 45
      && B.chipInView(45, 390, { x: 16, width: 96 }) === 0],
    ['a filter narrows the cards and the counts, and one on the state leaves only its columns',
      eq(refs(at('in_progress', { ...B.NO_FILTER, labels: ['identity'], assignee: [B.AGENT] }).items), [66, 68])
      && eq(at('in_progress', { ...B.NO_FILTER, state: ['queued'] }).chips.map((c) => c.key), ['queued'])
      && at('in_progress', { ...B.NO_FILTER, state: ['queued'] }).on === 'queued'
      && eq(refs(at('ice_box', { ...B.NO_FILTER, assignee: [B.NOBODY] }).items), [69, 64])],
    ['the switcher lists the products, and the holding place only while something waits in it',
      eq(B.products(snap).map((p) => p.id), ['p1', 'p2']) && B.productOn(snap, 'hush').id === 'p2' && B.productOn(snap, 'gone').id === 'p1'
      && eq(B.products(F.snapshot('yakup', { items: [F.item(1, 'x', { project: 'p0' })] })).map((p) => p.id), ['p1', 'p2', 'p0'])],
  );

  // The same board a poll later: 66 went to Done, 70 came in above everything.
  const moved = F.snapshot('yakup', { rev: 8, items: [F.item(70, 'New', { position: -1, status: 'running' }),
    ...F.ITEMS.map((i) => (i.seq === 66 ? { ...i, column: 'done', asking: false, status: 'verified' } : i))] });
  const now = B.tookBoard(snap, moved);
  const was = B.holding(null, 'k', at('in_progress'), snap.items);
  const next = B.columnView(now, 'p1', B.NO_FILTER, 'in_progress');
  checks.push(
    ['a poll moves no card: one that left stays where it was with its new state, one that came in goes last, until something is picked',
      eq(refs(B.heldItems(B.holding(was, 'k', next, now.items).ids, now.items)), [66, 68, 65, 70])
      && eq(refs(B.heldItems(B.holding(was, 'another column', next, now.items).ids, now.items)), [70, 68, 65])
      && B.stateIcon(now.items.find((i) => i.seq === 66)) === 'done'],
    ['and what did not change is the same object, so it is not drawn again',
      now.items.find((i) => i.seq === 68) === snap.items.find((i) => i.seq === 68) && B.tookBoard(now, { rev: 8, same: true }) === now],
  );
}

for (const scheme of ['dark', 'light']) {
  const t = K.tokensFor(scheme);
  const page = board(scheme, F.store().state);
  const styles = R.styles(page);
  const chips = R.presses().filter((p) => /^(boBacklog|bdQueued|boInProgress|bdDone) \d+$/.test(p.label ?? ''));
  const cards = R.presses().filter((p) => /^QUI-/.test(p.text));
  cards[0].press();
  const round = styles.filter((s) => s.width === 28 || (s.height === 28 && s.borderRadius === 14));
  checks.push(
    [`${scheme}: the product\u2019s name, the four chips with the open one filled, and that column\u2019s cards only`,
      page.includes('>Quire<') && eq(chips.map((c) => c.label), ['boBacklog 3', 'bdQueued 1', 'boInProgress 3', 'bdDone 2'])
      && styles.filter((s) => s.height === 36 && s.backgroundColor === t.ink).length === 1
      && eq(cards.map((c) => c.text.slice(0, 6)), ['QUI-66', 'QUI-68', 'QUI-65'])
      && eq(R.nav.pushed(), ['/board-item/i66?host=h1'])],
    [`${scheme}: the icon chips are true circles of 28, and only the item that waits for somebody has the amber edge`,
      round.length === 5 && round.every((s) => s.width === 28 && s.height === 28 && s.borderRadius === 14)
      && styles.filter((s) => s.borderColor === t.amberRing && s.padding === 15).length === 1],
  );
}

{
  // The whole of quick create, as the request it becomes.
  const admin = F.snapshot(), sam = F.snapshot('sam');
  const d = (snap, o) => ({ ...B.newItem(snap, 'p1'), title: ' Fix  the   mail ', ...o });
  const turkish = `Mail${String.fromCharCode(0x131)}`;
  checks.push(
    ['a new item is the caller\u2019s in the backlog; the agent\u2019s starts in the queue; anybody but the admin has the backlog only',
      eq(B.createOf(admin, d(admin)), { project_id: 'p1', title: 'Fix the mail', summary: '', priority: 'medium', labels: [],
        column: 'ice_box', assignee: { kind: 'person', key: 'yakup' } })
      && B.createOf(admin, d(admin, { agent: true })).column === 'queued'
      && B.createOf(sam, d(sam, { agent: true, column: 'queued' })).column === 'ice_box'
      && eq(B.landings(sam, false), ['ice_box']) && B.createOf(sam, d(sam, { title: ' ' })) === null],
    ['the agent\u2019s item with a title in the owner\u2019s language is sent as it was written, with no second title',
      B.createOf(admin, d(admin, { agent: true, title: turkish })).title === turkish
      && !('ticket_title' in B.createOf(admin, d(admin, { agent: true, title: turkish })))],
  );
  // A product planning in sprints: its board is the active sprint's.
  const planned = { ...admin, sprints: [
    { id: 's1', project_id: 'p1', name: 'Sprint 1', state: 'closed', seq: 1 },
    { id: 's2', project_id: 'p1', name: 'Sprint 2', state: 'active', seq: 2 },
    { id: 's3', project_id: 'p1', name: 'Sprint 3', state: 'planned', seq: 3 }] };
  const onBoard = B.createOf(planned, d(planned, { column: 'done' }));
  const fromBacklog = B.createOf(planned, d(planned, { column: 'done' }), 'backlog');
  const made = { ...F.snapshot().items[0], id: 'new', project_id: 'p1', kind: 'task', cancelled: false,
    column: onBoard.column, sprint_id: onBoard.sprint_id };
  checks.push(
    ['an item written on the board of a product with an active sprint goes into that sprint, and is on the board it was written on',
      onBoard.sprint_id === 's2' && onBoard.column === 'done'
      && B.columnView({ ...planned, items: [made] }, 'p1', B.NO_FILTER, 'done').items.some((i) => i.id === 'new')],
    ['…one written from the backlog goes into no sprint, and is not offered Done, which the backlog does not list',
      !('sprint_id' in fromBacklog) && fromBacklog.column === 'ice_box'
      && !B.landings(planned, false, 'backlog').includes('done')],
    ['…and one written on a product with no sprint names none',
      !('sprint_id' in B.createOf(admin, d(admin)))],
    ['a card reopened after its sprint closed is listed in the backlog section, while a done one stays in history',
      (() => {
        const reopened = { ...made, id: 'reopened', column: 'in_progress', sprint_id: 's1' };
        const finished = { ...made, id: 'finished', column: 'done', sprint_id: 's1' };
        const secs = B.backlogSections({ ...planned, items: [reopened, finished] }, 'p1');
        const backlog = secs.find((s) => s.sprint === null);
        return !!backlog && eq(backlog.items.map((i) => i.id), ['reopened']);
      })()],
  );
}

{
  // Every state the screen can be in has an answer.
  const none = board('dark', F.store({ door: null, snap: null }).state);
  const loading = board('dark', F.store({ snap: null }).state);
  const down = board('dark', { ...F.store({ snap: null }).state, boards: { h1: { snap: null, error: 'the company board cannot be reached' } } });
  checks.push(['no board, a board not read yet and one that does not answer are three different pages',
    none.includes('>plNone<') && !loading.includes('>plNone<') && down.includes('>the company board cannot be reached<')]);
}

R.store.reset();
R.params.reset();
R.nav.reset();

module.exports = { checks, HOSTS: [STUDIO, MINI] };

if (require.main === module) {
  let bad = 0;
  for (const [name, ok] of checks) {
    console.log((ok ? '  ok    ' : '  FAIL  ') + name);
    if (!ok) bad++;
  }
  console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
  process.exit(bad ? 1 : 0);
}
