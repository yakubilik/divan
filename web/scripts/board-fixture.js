/** A company board and the daemon behind it, made up: what `board.*` answers,
 *  for the panel `walk-harness.tsx` mounts. Only the rules a page can see are
 *  here — who may move what, where a new item lands, which refusals come back —
 *  and a check changes the board the way the queue or another person would,
 *  with `put`.
 *
 *  Ada is the admin and Bora is not; `you` says which of them is looking. */

const AGENT = { kind: 'agent' };
const ADA = { kind: 'person', key: 'ada', name: 'Ada' };
const BORA = { kind: 'person', key: 'bora', name: 'Bora' };

/** A title nobody wrote in English, which the queue will not file. */
// audit: language-data — a card title in the language a person writes in, for the English title rule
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

const refuse = (code, message) => { throw Object.assign(new Error(message), { code }); };
const english = (s) => !/[\u00e7\u011f\u0131\u00f6\u015f\u00fc\u00c7\u011e\u0130\u00d6\u015e\u00dc]/.test(s);

export function company({ you = 'ada', at = 0, extra = 0 } = {}) {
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
  const titles = {};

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
    /** Every move from here on is refused, as one that came too late is. */
    refusing: false,
    async answer(type, data) {
      switch (type) {
        case 'board.snapshot':
          if (data.since === rev) return { rev, same: true };
          return structuredClone({
            rev, home: 'studio', admin: { key: 'ada', name: 'Ada' }, you: { key: you, name: admin ? 'Ada' : 'Bora', admin },
            people: [{ key: 'ada', name: 'Ada' }, { key: 'bora', name: 'Bora' }],
            projects: [{ id: 'b-quire', key: 'QUI', name: 'Quire', slug: 'quire', hidden: false },
              { id: 'b-hush', key: 'HUS', name: 'Hush', slug: 'hush', hidden: false },
              { id: 'b-none', key: 'UNF', name: 'Unfiled', slug: 'unfiled', hidden: true }],
            items,
          });
        case 'board.item.create': {
          const who = data.assignee?.kind === 'agent' ? AGENT : [ADA, BORA].find((p) => p.key === data.assignee?.key) ?? null;
          const made = { ...item([admin ? data.column ?? 'ice_box' : 'ice_box', seq, data.title, data.labels ?? [], data.priority ?? 'none', who]),
            project_id: data.project_id, created_by: you, created_at: at, updated_at: at };
          seq += 1;
          items = [...items, made];
          place(made, made.column, 0);
          if (data.ticket_title) titles[made.id] = data.ticket_title;
          rev += 1;
          return { item: structuredClone(find(made.id)) };
        }
        case 'board.item.update':
          titles[find(data.item_id).id] = data.ticket_title;
          rev += 1;
          return { item: structuredClone(find(data.item_id)) };
        case 'board.item.move': {
          const i = find(data.item_id);
          if (this.refusing || !may(i)) refuse('not_allowed', 'that is not yours to move');
          const starts = data.column === 'in_progress' && i.assignee?.kind === 'agent' && !i.ticket;
          if (starts && !english(titles[i.id] ?? i.title)) refuse('needs_english_title', 'the title is not English');
          place(i, data.column, data.position);
          if (starts) items = items.map((x) => (x.id === i.id ? { ...x, status: 'queued', ticket: i.seq } : x));
          rev += 1;
          return { item: structuredClone(find(i.id)), error: null };
        }
        default: return {};
      }
    },
  };
}
