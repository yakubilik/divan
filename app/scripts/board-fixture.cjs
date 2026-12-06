/** A company board as the daemon answers it (`board.snapshot`, `board.item.get`,
 *  docs/PROTOCOL.md), small enough to read and with one item in every state the
 *  phone draws. Shared by `test-board.cjs` and `test-board-item.cjs`; not a
 *  check of its own.
 *
 *  Yakup is the admin. Sam is everybody else: a person with a daemon of their
 *  own that relays to this board, and no products on it. */
const NOW = Math.floor(Date.now() / 1000);
const MIN = 60;
const DAY = 86400;

const YAKUP = { key: 'yakup', name: 'Yakup' };
const SAM = { key: 'sam', name: 'Sam' };
const AGENT = { kind: 'agent' };
const person = (p) => ({ kind: 'person', ...p });

const item = (seq, title, o = {}) => ({
  id: `i${seq}`, ref: `QUI-${seq}`, seq, project_id: o.project ?? 'p1', title,
  column: o.column ?? 'in_progress', position: o.position ?? 0, priority: o.priority ?? 'none', labels: o.labels ?? [],
  assignee: o.assignee === undefined ? AGENT : o.assignee, created_by: o.by ?? 'yakup',
  status: o.status ?? null, ticket: o.ticket ?? null, asking: o.status === 'asking',
  waiting_approval: o.request === 'new' || o.request === 'approved', request_state: o.request ?? null,
  cancelled: o.status === 'cancelled' || o.request === 'rejected',
  created_at: NOW - 5 * DAY, updated_at: NOW - MIN, moved_at: o.moved ?? NOW - DAY,
});

const ITEMS = [
  item(66, 'Harden the sign-in: cookie prefix, CSRF check, MFA proof',
       { status: 'asking', ticket: 41, priority: 'high', labels: ['identity'], position: 0 }),
  item(68, 'Bind the hand-off to the browser that receives it',
       { status: 'running', ticket: 43, priority: 'high', labels: ['identity'], position: 1 }),
  item(65, 'Retry a failed webhook', { column: 'review', status: 'running', ticket: 40, position: 0, labels: ['api'] }),
  item(69, 'Dark mode for the reader', { column: 'ice_box', request: 'new', assignee: null, by: 'sam', labels: ['go live'] }),
  item(67, 'Pick the domain for the portal',
       { column: 'ice_box', assignee: person(SAM), by: 'sam', priority: 'medium', labels: ['portal'], position: 1 }),
  item(64, 'Write the welcome mail', { column: 'ice_box', assignee: null, by: 'sam', position: 2 }),
  item(62, 'Cover the tenant context', { column: 'queued', status: 'queued', priority: 'low', position: 0 }),
  item(49, 'Default tenant', { column: 'done', status: 'verified', ticket: 30, moved: NOW - 3 * DAY, position: 0 }),
  item(48, 'Host names', { column: 'done', status: 'verified', ticket: 29, moved: NOW - DAY, position: 1 }),
  item(47, 'The old importer', { column: 'queued', status: 'cancelled', ticket: 28, position: 3 }),
  item(12, 'Another product', { project: 'p2', status: 'running', ticket: 44 }),
];

const PROJECTS = [
  { id: 'p1', key: 'QUI', name: 'Quire', slug: 'quire', hidden: false },
  { id: 'p2', key: 'HUS', name: 'Hush', slug: 'hush', hidden: false },
  { id: 'p0', key: 'UNF', name: 'Unfiled', slug: 'unfiled', hidden: true },
];

/** The board as `who` reads it: the request is there for its sender and the admin. */
const snapshot = (who = 'yakup', o = {}) => ({
  rev: o.rev ?? 7, home: 'studio', you: who === 'yakup' ? { ...YAKUP, admin: true } : { ...SAM, admin: false },
  admin: YAKUP, people: [YAKUP, SAM], projects: PROJECTS, items: o.items ?? ITEMS,
});

const ev = (id, ago, kind, who, data) => ({ id, at: NOW - ago, kind, who, data });
const step = (stage, round, ago, outcome) => ({ id: null, at: NOW - ago - 10 * MIN, kind: 'step', who: '',
  data: { stage, round, at: NOW - ago - 10 * MIN, ...(outcome ? { ended_at: NOW - ago, outcome } : {}) } });

const QUESTION = 'It passed its check but another ticket touched the same lines. Merge it by hand or wait?';

/** The item that is asking, opened: eleven things happened to it. */
const ASKING = {
  item: ITEMS[0], summary: 'Every form post carries a token, and a session counts after the proof.', ticket_title: '',
  agent: { goal: 'g', done_criteria: [] }, question: { text: QUESTION, since: NOW - 30 * MIN }, request: null,
  activity: [
    ev(1, 5 * DAY, 'created', 'yakup', { column: 'ice_box' }),
    ev(2, 5 * DAY - 1, 'assignee', 'yakup', { from: { kind: 'person', key: '' }, to: AGENT }),
    ev(3, 4 * DAY, 'moved', '', { from: 'queued', to: 'in_progress' }),
    ev(4, 4 * DAY - 60, 'comment', 'sam', { text: 'Does this cover the admin panel too?' }),
    ev(5, 4 * DAY - 120, 'comment', 'yakup', { text: 'Both. They share one layer.' }),
    ev(6, 3 * DAY, 'priority', 'yakup', { from: 'none', to: 'high' }),
    step('worker', 1, 90 * MIN, 'ok'),
    ev(7, 89 * MIN, 'moved', '', { from: 'in_progress', to: 'review' }),
    step('check', 1, 80 * MIN, 'ok'),
    step('verifier', 1, 60 * MIN, 'ok'),
    step('worker', 2, 30 * MIN, 'blocked'),
    ev(8, 20 * MIN, 'comment', 'sam', { text: 'The overlap is probably the session file.' }),
    ev(9, 10 * MIN, 'comment', 'yakup', { text: 'Looking at the diff now.' }),
  ].sort((a, b) => a.at - b.at),
};

/** A person's request to put their prototype live. */
const REQUEST = {
  item: ITEMS[3], summary: 'Reading at night.', ticket_title: '', agent: null, question: null,
  request: { ref: 'sam/r1', person: 'sam', id: 'r1', repo: 'quire', branch: 'dark', title: 'Dark mode for the reader',
             what_and_why: 'I read at night and the page is too bright.', preview_note: 'The preview shows three pages with made-up text.',
             state: 'new', note: '', ticket: null },
  activity: [ev(21, DAY, 'request', '', { state: 'new', note: '', ticket: null })],
};

/** A person's own item, with nothing the queue knows about. */
const MINE = { item: ITEMS[4], summary: '', ticket_title: '', agent: null, question: null, request: null,
               activity: [ev(31, DAY, 'created', 'sam', { column: 'ice_box' })] };

/** What the store of a phone paired with one computer holds, the board read
 *  through it. `call` is every write, in the order it was made. */
function store({ who = 'yakup', snap = snapshot(who), detail = null, door = 'home', hosts = [{ id: 'h1', name: 'studio' }] } = {}) {
  const calls = [];
  return {
    calls,
    state: {
      hosts, host: hosts[0], activeHostId: 'h1', conn: 'online', divan: {}, loadDivan() {},
      boardDoors: door ? { h1: door } : {}, boards: snap ? { h1: { snap, error: null } } : {},
      boardAt: { host: null, project: null }, setBoardAt() {}, loadBoard: async () => {},
      boardItem: detail && { host: 'h1', id: detail.item.id, detail, error: null, gone: false }, loadBoardItem: async () => {},
      writeBoard: async (host, type, data) => { calls.push({ host, type, data }); return { item: detail?.item ?? snap?.items[0], error: null }; },
      drafts: {}, setDraft() {},
    },
  };
}

module.exports = { NOW, MIN, DAY, YAKUP, SAM, AGENT, person, item, ITEMS, PROJECTS, snapshot, ev, step, QUESTION, ASKING, REQUEST, MINE, store };
