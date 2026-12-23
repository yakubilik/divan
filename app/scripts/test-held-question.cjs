/** A question Hermes still has is waiting on nobody, on the phone as installed.
 *
 *  When a ticket stops on a question it goes to a hidden queue chat first, and
 *  until Hermes hands it to the owner the daemon writes the board's card
 *  `agent_status: running` and the wall's ticket `status: running` with
 *  `held: true` (daemon/divan/server.py `_holds`, `_held_for_clients`). The
 *  owner, 23 Dec 2026: "if I am not really needed, I do not want to see it".
 *
 *  `running` is the value every build of this app already reads as work going
 *  on, never as waiting: `divan.waiting` counts `asking`, `blocked` and
 *  `failed`; `tickets.answerable` takes `blocked` and `failed`; and Hermes is
 *  in fact at work on it. Nothing in this app changes for it, so the checks
 *  here run the code paths an installed build has, fed what the daemon now
 *  sends — and, beside it, the same card once handed over, which is waiting.
 *  The inbox's notification of a held question is not given to this app at
 *  all (`ustabasi.notifications` without `held`, daemon/tests/
 *  test_held_questions.py).
 *
 *  Run: node scripts/test-held-question.cjs
 */
const path = require('path');
require('./render-divan.cjs');               // the TypeScript loader and the stubs

const root = path.join(__dirname, '..');
const M = require(path.join(root, 'src/divan.ts'));
const W = require(path.join(root, 'src/waiting.ts'));
const D = require(path.join(root, 'src/dashboard.ts'));
const B = require(path.join(root, 'src/board.ts'));
const C = require(path.join(root, 'src/card.ts'));
const T = require(path.join(root, 'src/tickets.ts'));
const S = require(path.join(root, 'src/shell.ts'));
const R = require(path.join(root, 'src/task-row.ts'));

const NOW = Math.floor(Date.now() / 1000);
const QUESTION = 'Sound in tests: lid open, headphones, or a virtual output?';

const project = (o = {}) => ({
  id: 'quire-id', name: 'Quire', slug: 'quire', summary: '', repos: ['/r/quire'], sort: 0, archived: false,
  created_at: 0, updated_at: NOW - 60, branches: [{ id: 'e', kind: 'engineering', name: 'engineering',
    summary: '', summary_at: null, cards: {}, open: 0 }], counts: {}, summary_line: '',
  running: o.running ?? 0, waiting: o.waiting ?? 0,
});
const card = (status, detail) => ({
  id: 'k7', project_id: 'quire-id', branch_id: 'e', branch: 'engineering', column: 'in_progress',
  position: 0, title: 'Sound in tests', summary: '', executor: 'coding_agent', machine: 'studio', repo: null,
  ustabasi_id: 7, agent_status: status, agent_status_at: NOW - 60, agent_detail: detail,
  created_at: 0, updated_at: 0, moved_at: null,
});
const ticket = (o) => ({
  id: 7, title: 'Sound in tests', stage: 'worker', round: 1, repo: '/r/quire', branch: null,
  created_at: NOW - 900, updated_at: NOW, started_at: NOW - 800, finished_at: NOW - 60, goal: 'g',
  done_criteria: [], escalation: `- ${QUESTION}`, ask: QUESTION, verdict: null, notes: [], note_count: 0,
  last_event: null, ...o,
});
// One computer, as the daemon answers `divan.snapshot`: the project's own
// `waiting` is the daemon's count (`divan._waiting`), which reads the same card.
const fleet = (c, waiting, running) => M.merge([{ id: 'h1', name: 'studio', state: {
  snapshot: { machine: 'studio', os: 'Darwin', at: NOW - 5, projects: [project({ waiting, running })],
    cards: [c], agents: [], quota: null, activity: {}, queue: {} },
  at: NOW - 5, reachable: true, error: null, old: false } }], NOW);

// What the daemon sends while Hermes has the question…
const heldCard = card('running', '');
const heldTicket = ticket({ status: 'running', held: true });
const held = fleet(heldCard, 0, 1);
// …and once it is handed to the owner.
const handedCard = card('asking', QUESTION);
const handedTicket = ticket({ status: 'blocked' });
const handed = fleet(handedCard, 1, 0);

const of = (view) => view.cards.find((c) => c.id === 'k7');
const needsYou = (view) => D.counters(view).find((x) => x.key === 'cNeedsYou').value;
const checks = [
  ['held: the card waits on nobody (divan.waiting), and is on no list of what does (waiting.kindOf, waiting.items)',
    !M.waiting(of(held)) && W.kindOf(of(held)) === null && W.items(held).length === 0],
  ['…the Dashboard counts nothing for it under Needs you, asks nothing, and the morning is calm',
    needsYou(held) === 0 && held.totals.needsYou === 0 && D.asks(held).length === 0 && D.calm(held)],
  ['…the product chip and the All chip are not amber',
    S.projectState(held.projects[0]) !== 'asking' && S.allState(held) !== 'asking'],
  ['…the board says it is running, and its card page asks nothing',
    B.status(of(held))?.kind === 'run' && C.asking(of(held), heldTicket, []) === null
      && !C.answered(of(held), [])],
  ['…the queue wall badges nothing for its ticket, and offers no answer box on it',
    T.redCount([heldTicket]) === 0 && !T.answerable(heldTicket.status)],
  ['…and the chat it was filed from draws its row as running, not stopped',
    R.filedStatus(7, [of(held)], { tickets: [heldTicket] }).state === 'running'],
  ['handed over: the same card is a question waiting on him, counted, asked, badged and stopped',
    M.waiting(of(handed)) && W.kindOf(of(handed)) === 'question' && needsYou(handed) === 1
      && D.asks(handed).length === 1 && S.allState(handed) === 'asking'
      && C.asking(of(handed), handedTicket, [])?.text === QUESTION && T.redCount([handedTicket]) === 1
      && R.filedStatus(7, [of(handed)], { tickets: [handedTicket] }).state === 'blocked'],
];

module.exports = { checks };

if (require.main === module) {
  let bad = 0;
  for (const [name, ok] of checks) {
    console.log((ok ? '  ok    ' : '  FAIL  ') + name);
    if (!ok) bad++;
  }
  console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
  process.exit(bad ? 1 : 0);
}
