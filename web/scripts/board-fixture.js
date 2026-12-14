/** A company board and the daemon behind it, made up: what `board.*` answers,
 *  for the panel `walk-harness.tsx` mounts. Only the rules a page can see are
 *  here — who may move what, where a new item lands, which refusals come back —
 *  and a check changes the board the way the queue or another person would,
 *  with `put` and `happen`.
 *
 *  Ada is the admin and Bora is not; `you` says which of them is looking. */

const AGENT = { kind: 'agent' };
const ADA = { kind: 'person', key: 'ada', name: 'Ada' };
const BORA = { kind: 'person', key: 'bora', name: 'Bora' };

/** A title in the language a person writes in, filed as it is. */
// audit: language-data — a card title in the language a person writes in
export const TURKISH = '\u00d6deme ekran\u0131n\u0131 sadele\u015ftir';
// audit: end-language-data

const ROWS = [
  // column, number, title, label(s), priority, who, and whatever else is true of it
  ['ice_box', 69, 'Dark mode for the reading app', ['go live'], 'medium', BORA, { waiting_approval: true, request_state: 'new' }],
  ['ice_box', 67, 'Pick the domain for the school portal', ['portal'], 'medium', BORA],
  ['ice_box', 65, 'Write the launch letter', [], 'none', null, { created_by: 'bora' }],
  ['ice_box', 64, 'Order the new desks', ['office', 'money', 'spring', 'furniture'], 'urgent', ADA],
  ['ice_box', 63, TURKISH, ['billing'], 'high', AGENT],
  ['queued', 62, 'Coverage test for the tenant context', ['tests'], 'medium', AGENT, { status: 'queued', ticket: 62 }],
  ['queued', 61, 'A merge gate in CI', ['ci'], 'high', AGENT, { status: 'queued', ticket: 61 }],
  ['queued', 60, 'The phone credential path and the skeleton of the phone app', ['mobile'], 'medium', AGENT, { status: 'queued', ticket: 60 }],
  ['queued', 59, 'Rate limit helper', ['api'], 'low', AGENT, { status: 'queued', ticket: 59 }],
  ['in_progress', 66, 'Harden the identity layer: cookie prefix, CSRF check, MFA proof', ['identity'], 'high', AGENT, { status: 'asking', ticket: 66, asking: true }],
  ['in_progress', 68, 'Bind the central sign-in to the browser that receives it', ['identity'], 'high', AGENT, { status: 'running', ticket: 68 }],
  ['review', 58, 'Import the old invoices', ['billing'], 'medium', AGENT, { status: 'running', ticket: 58 }],
  ['done', 49, 'Default tenant bootstrap and self sign-up', ['tenants'], 'medium', AGENT, { status: 'verified', ticket: 49 }],
  ['done', 48, 'Host resolution and central login with hand-off', ['identity'], 'high', AGENT, { status: 'verified', ticket: 48 }],
  ['done', 50, 'A second login page', ['identity'], 'low', AGENT, { status: 'cancelled', ticket: 50, cancelled: true }],
];

/** What is under the two items somebody waits for and one the agent is working
 *  on: the words, the two faces, and what happened, in minutes before `at`. */
const step = (stage, outcome) => ['step', '', { stage, round: 1, outcome }];
const OPENED = {
  i66: {
    summary: 'Session cookies get the __Host- prefix, every form post carries a CSRF token, and a session only counts as signed in after the MFA proof.',
    agent: { goal: 'Make the identity layer refuse a forged form post and a half-finished sign-in.',
             done_criteria: ['Every session cookie is sent with the __Host- prefix', 'A form post without its token is refused with 403'] },
    question: 'This is finished and passed its check, but it could not be merged: another ticket touched the same lines. Merge it by hand, or run it again?',
    activity: [[300, 'created', 'ada', { column: 'ice_box' }], [296, 'priority', 'ada', { from: 'none', to: 'high' }],
      [290, 'comment', 'bora', { text: 'Do the phone and the web both get this?' }], [281, 'comment', 'ada', { text: 'Both. They share the same identity layer.' }],
      [270, 'moved', 'ada', { from: 'ice_box', to: 'in_progress' }], [120, ...step('worker', 'ok')], [112, ...step('check', 'ok')],
      [104, ...step('verifier', 'ok')], [86, ...step('worker', 'blocked')],
      [73, 'comment', 'bora', { text: 'QUI-68 rewrote the session middleware this morning, so that is probably the overlap.' }],
      [61, 'comment', 'ada', { text: 'Looking at the diff now.' }]],
  },
  i69: {
    request: { ref: 'bora/dark-mode', person: 'bora', id: 'dark-mode', repo: 'quire', branch: 'dark-mode', title: 'Dark mode for the reading app',
               what_and_why: 'Reading at night is hard on the eyes, so I made a dark page.\nIt follows the phone\u2019s own setting. <b>Nothing</b> else **changes**.',
               preview_note: 'Both pages, dark and light: https://preview.example.com/dark?page=2. The old one is at http://old.example.com.',
               state: 'new', note: '', ticket: null },
    activity: [[40, 'created', 'bora', { column: 'ice_box' }], [40, 'request', 'bora', { state: 'new', note: '', ticket: null }]],
  },
  i68: {
    summary: 'A sign-in started in one browser cannot be finished in another.',
    agent: { goal: 'Bind the hand-off to the browser that asked for it.', done_criteria: ['A hand-off opened elsewhere is refused'] },
    activity: [[200, 'created', 'ada', { column: 'ice_box' }], [190, 'moved', 'ada', { from: 'ice_box', to: 'in_progress' }]],
  },
};

/** What a product is waiting on, as the computer keeps it (`divan.project.open`);
 *  the board's snapshot carries the line, the state and whose it is. */
export const OPEN = [
  { id: 'o1', project_id: 'b-quire', title: 'Payment provider token', body: 'The live key has to be made in the provider console.',
    state: 'blocked', owner: 'ada', area: 'payments', sort: 0, comments: [{ at: 1, who: 'you', text: 'Asked for access.' }],
    created_at: 0, updated_at: 0, closed_at: null },
  { id: 'o2', project_id: 'b-quire', title: 'Domain transfer', body: '', state: 'waiting', owner: 'the registrar', area: '',
    sort: 1, comments: [], created_at: 0, updated_at: 0, closed_at: null },
];

const refuse = (code, message) => { throw Object.assign(new Error(message), { code }); };

/** What a planned product has: a sprint that runs now, an epic with its days
 *  across today, and the Quire cards the sprint holds. */
const planned = (at, items) => {
  const day = 86400;
  const sprint = { id: 's1', project_id: 'b-quire', seq: 1, name: 'Sprint 1', goal: 'Plan a project inside the board', state: 'active',
    start_at: at - 3 * day, end_at: at + 11 * day, done: 2, doing: 3, total: 9, carried: null, started_at: at - 3 * day, closed_at: null };
  const epic = { id: 'e1', ref: 'QUI-80', seq: 80, project_id: 'b-quire', title: 'Multi-user Quire', column: 'ice_box', position: 99, priority: 'none',
    labels: [], assignee: null, created_by: 'ada', status: null, ticket: null, asking: false, waiting_approval: false, request_state: null,
    cancelled: false, created_at: at - 9000, updated_at: at - 90, moved_at: null, kind: 'epic', epic_id: '', sprint_id: '', rank: null,
    // Its bar ends a day before today, so that its count is where the line for today passes.
    start_at: at - 20 * day, due_at: at - day, progress: { done: 4, total: 5 } };
  return { sprints: [sprint], items: [...items.map((i) => (['i66', 'i68', 'i58', 'i62', 'i61', 'i49', 'i48', 'i60', 'i59'].includes(i.id)
    ? { ...i, sprint_id: 's1', kind: 'task' } : i)), epic] };
};

export function company({ you = 'ada', at = 0, extra = 0, planning = false } = {}) {
  const admin = you === 'ada';
  let rev = 1;
  let seq = 70;
  const places = {};
  const item = ([column, n, title, labels, priority, assignee, more = {}]) => ({
    id: `i${n}`, ref: `QUI-${n}`, seq: n, project_id: 'b-quire', title, column,
    position: (places[column] = (places[column] ?? -1) + 1), priority, labels, assignee,
    created_by: assignee?.key ?? 'ada', status: null, ticket: null, asking: false, waiting_approval: false,
    request_state: null, cancelled: false, created_at: at - 9000, updated_at: at - 90 * n, moved_at: null, ...more,
  });
  // `extra` older thoughts, for a column longer than the window.
  let items = [...ROWS, ...Array.from({ length: extra }, (_, i) => (
    ['ice_box', i + 1, `An older thought ${i + 1}`, ['later'], 'low', ADA]))].map(item);
  items.push({ ...item(['ice_box', 7, 'A quieter alarm', ['sound'], 'low', BORA]), id: 'h7', ref: 'HUS-7', project_id: 'b-hush', position: 0 });
  const plan = planning ? planned(at, items) : null;
  if (plan) items = plan.items;
  const titles = {};
  let events = 0;
  const event = (kind, who, data, when = at) => (kind === 'step'
    ? { id: null, at: when, kind, who, data: { ...data, at: when - 300, ended_at: when } }
    : { id: (events += 1), at: when, kind, who, data });
  const opened = Object.fromEntries(items.map((i) => {
    const o = OPENED[i.id] ?? { activity: [[300, 'created', i.created_by, { column: 'ice_box' }]] };
    return [i.id, { summary: '', agent: i.assignee?.kind === 'agent' ? { goal: '', done_criteria: [] } : null, question: null, request: null, ...structuredClone(o),
      activity: o.activity.map(([ago, kind, who, data]) => event(kind, who, data, at - ago * 60)) }];
  }));
  /** Now, for what somebody does here. */
  const now = () => Date.now() / 1000;
  const note = (id, kind, who, data) => { const e = event(kind, who, data, now()); opened[id].activity.push(e); return e; };
  const change = (id, fields) => { items = items.map((x) => (x.id === id ? { ...x, ...fields } : x)); rev += 1; };

  const there = (i, column) => items.filter((x) => x.project_id === i.project_id && x.column === column && x.id !== i.id)
    .sort((a, b) => a.position - b.position);
  const place = (i, column, position) => {
    const left = there(i, i.column);
    const list = column === i.column ? left : there(i, column);
    if (column !== i.column) left.forEach((x, n) => { items = items.map((y) => (y.id === x.id ? { ...y, position: n } : y)); });
    list.splice(position ?? list.length, 0, i);
    const at_ = new Map(list.map((x, n) => [x.id, n]));
    items = items.map((x) => (at_.has(x.id) ? { ...x, column, position: at_.get(x.id) } : x));
  };
  const find = (id) => items.find((i) => i.id === id) ?? refuse('no_such_item', 'no such item');
  const may = (i) => admin || (i.assignee?.kind !== 'agent' && i.request_state == null
    && (i.assignee ? i.assignee.key === you : i.created_by === you));

  return {
    /** The board as the computer has it, whatever the page shows. */
    get items() { return items; },
    /** Somebody else's hand, or the queue's: change one item, and let the next
     *  poll carry it. A new column puts it at the end of that one. */
    put(ref, { column, ...change }) {
      const i = items.find((x) => x.ref === ref);
      if (column) place(i, column);
      items = items.map((x) => (x.id === i.id ? { ...x, ...change } : x));
      rev += 1;
    },
    /** Something in an item's activity that nobody here did. */
    happen(ref, kind, who, data) { note(items.find((x) => x.ref === ref).id, kind, who, data); },
    /** Every move from here on is refused, as one that came too late is. */
    refusing: false,
    /** Nothing that is written reaches the computer. */
    down: false,
    /** How long a decision takes, in ms. */
    slow: 0,
    async answer(type, data) {
      if (this.down && !['board.snapshot', 'board.item.get'].includes(type)) throw new Error('That computer did not answer');
      switch (type) {
        case 'board.snapshot':
          if (data.since === rev) return { rev, same: true };
          return structuredClone({
            rev, home: 'studio', admin: { key: 'ada', name: 'Ada' }, you: { key: you, name: admin ? 'Ada' : 'Bora', admin },
            people: [{ key: 'ada', name: 'Ada' }, { key: 'bora', name: 'Bora' }],
            projects: [{ id: 'b-quire', key: 'QUI', name: 'Quire', slug: 'quire', hidden: false },
              { id: 'b-hush', key: 'HUS', name: 'Hush', slug: 'hush', hidden: false },
              { id: 'b-none', key: 'UNF', name: 'Unfiled', slug: 'unfiled', hidden: true }],
            items, ...(plan ? { sprints: plan.sprints } : null),
            open_items: OPEN.map(({ id, project_id, title, state, owner }) => ({ id, project_id, title, state, owner })),
          });
        case 'board.item.create': {
          const who = data.assignee?.kind === 'agent' ? AGENT : [ADA, BORA].find((p) => p.key === data.assignee?.key) ?? null;
          const made = { ...item([admin ? data.column ?? 'ice_box' : 'ice_box', seq, data.title, data.labels ?? [], data.priority ?? 'none', who]),
            project_id: data.project_id, created_by: you, created_at: at, updated_at: at };
          seq += 1;
          items = [...items, made];
          opened[made.id] = { summary: data.summary ?? '', agent: who === AGENT ? { goal: '', done_criteria: [] } : null, question: null, request: null, activity: [] };
          note(made.id, 'created', you, { column: made.column });
          place(made, made.column, 0);
          if (data.ticket_title) titles[made.id] = data.ticket_title;
          rev += 1;
          return { item: structuredClone(find(made.id)) };
        }
        case 'board.item.get': {
          const i = find(data.item_id);
          const { question, ...rest } = opened[i.id];
          return structuredClone({ item: i, ticket_title: titles[i.id] ?? '', ...rest,
            question: i.asking && question ? { text: question, since: at - 5000 } : null });
        }
        case 'board.item.update': {
          const { item_id, ticket_title, assignee, ...fields } = data;
          const i = find(item_id);
          if (!may(i)) refuse('not_allowed', 'that is not yours to change');
          if (ticket_title != null) titles[i.id] = ticket_title;
          if (assignee) fields.assignee = assignee.kind === 'agent' ? AGENT : [ADA, BORA].find((p) => p.key === assignee.key) ?? null;
          for (const [kind, to] of Object.entries(fields)) note(i.id, kind, you, { from: i[kind], to });
          change(i.id, fields);
          if (assignee?.kind === 'agent') {
            opened[i.id].agent = { goal: '', done_criteria: [] };
            if (!admin) place(find(i.id), 'ice_box', 0);
          }
          return { item: structuredClone(find(i.id)) };
        }
        case 'board.comment':
          if (!data.text.trim()) refuse('bad_card', 'there is nothing in it');
          return { event: structuredClone(note(find(data.item_id).id, 'comment', you, { text: data.text })) };
        case 'board.answer': {
          const i = find(data.item_id);
          if (!admin) refuse('not_allowed', 'only the admin answers the agent');
          if (!i.asking) refuse('not_asking', 'it is not asking');
          // The queue takes it up at its next turn: until then the item asks.
          return structuredClone({ item: i, event: note(i.id, 'answer', you, { text: data.text }) });
        }
        case 'board.request.decide': {
          const i = find(data.item_id);
          if (!admin) refuse('not_allowed', 'only the admin decides a request');
          if (data.decision === 'reject' && !data.note) refuse('bad_card', 'a rejection needs a note');
          if (this.slow) await new Promise((r) => setTimeout(r, this.slow));
          const yes = data.decision === 'approve';
          const state = yes ? 'queued' : 'rejected';
          Object.assign(opened[i.id].request, { state, note: data.note ?? '', ticket: yes ? i.seq : null });
          place(i, yes ? 'queued' : 'done', yes ? undefined : 0);
          change(i.id, { request_state: state, waiting_approval: false, ...(yes ? { status: 'queued', ticket: i.seq, assignee: AGENT } : { cancelled: true }) });
          note(i.id, 'request', you, { state: yes ? 'approved' : 'rejected', note: data.note ?? '', ticket: null });
          return { item: structuredClone(find(i.id)) };
        }
        case 'board.item.move': {
          const i = find(data.item_id);
          if (this.refusing || !may(i)) refuse('not_allowed', 'that is not yours to move');
          const starts = data.column === 'in_progress' && i.assignee?.kind === 'agent' && !i.ticket;
          place(i, data.column, data.position);
          if (data.column !== i.column) note(i.id, 'moved', you, { from: i.column, to: data.column });
          if (starts) items = items.map((x) => (x.id === i.id ? { ...x, status: 'queued', ticket: i.seq } : x));
          rev += 1;
          return { item: structuredClone(find(i.id)), error: null };
        }
        default: return {};
      }
    },
  };
}
