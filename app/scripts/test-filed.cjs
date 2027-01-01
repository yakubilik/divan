/** The word on a filed ticket's chip in the chat, checked without a phone.
 *
 *  A tool output like `#5 queued: <title>` becomes a chip in the conversation.
 *  Its word is the board card's column where a card exists, the ticket's own
 *  status in the queue's snapshot where none does, and a neutral "Ticket #5"
 *  where the snapshot does not have it — never a "Queued" nobody read.
 *
 *  Three layers: the pure choice (`filedLabel`, src/filed.ts), the one hook
 *  that keeps the snapshot fresh while a chat has filed something
 *  (`useQueueWhile`, src/queue.ts), and the chat screen drawing the chips with
 *  both, polling once for the screen however many chips it has.
 *
 *  Run: node scripts/test-filed.cjs
 */
const path = require('path');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;

const F = require(path.join(root, 'src/filed.ts'));
const Q = require(path.join(root, 'src/queue.ts'));
const { POLL_MS } = require(path.join(root, 'src/tickets.ts'));
const { t } = require(path.join(root, 'src/i18n.ts'));
const router = require('expo-router');
const M = require('./test-handover-machine.cjs');

const checks = [];
const card = (ustabasi_id, column) => ({ ustabasi_id, column });
const ticket = (id, status) => ({ id, status });
const snap = (...tickets) => ({ available: true, tickets, queue: {} });

// ── 1 · the pure choice ─────────────────────────────────────────────────────
{
  const L = (cards, snapshot, id = 5) => F.filedLabel(id, cards, snapshot, t);

  checks.push(['a board card wins: its column, whatever the snapshot says',
    L([card(5, 'in_progress')], snap(ticket(5, 'done'))) === 'In Progress'
    && L([card(5, 'done')], null) === 'Done'
    && L([card(5, 'queued')], snap(ticket(5, 'running'))) === 'Queued']);

  checks.push(['a card under review reads In Progress, the column it is drawn in',
    L([card(5, 'review')], snap(ticket(5, 'running'))) === 'In Progress']);

  const words = {
    queued: 'queued', running: 'working', done: 'done', cancelled: 'cancelled', blocked: 'waiting on you',
  };
  const got = Object.fromEntries(Object.keys(words).map((s) => [s, L([], snap(ticket(4, 'done'), ticket(5, s)))]));
  checks.push([`no card: the ticket's own status from the snapshot — ${JSON.stringify(got)}`,
    Object.keys(words).every((s) => got[s] === words[s])]);

  checks.push(['no card, and a card for another ticket does not count',
    L([card(6, 'in_progress')], snap(ticket(5, 'cancelled'))) === 'cancelled']);

  const missing = L([], snap(ticket(4, 'running')));
  const none = L([], null);
  const notYet = L([], undefined);
  const unavailable = L([], { available: false, tickets: [], queue: {} });
  checks.push([`not in the snapshot / no snapshot / a queue-less computer: a neutral word, never Queued — ${JSON.stringify([missing, none, notYet, unavailable])}`,
    [missing, none, notYet, unavailable].every((w) => w === 'Ticket #5')]);

  checks.push(['an unknown status or column falls through rather than claiming one',
    L([], snap(ticket(5, 'something-new'))) === 'Ticket #5'
    && L([card(5, 'someday')], snap(ticket(5, 'running'))) === 'working'
    && L([card(5, 'someday')], null) === 'Ticket #5']);
}

// ── 2 · the hook, and 3 · the screen ────────────────────────────────────────
// The harness's useFocusEffect does nothing; here it runs the queue's effect
// once, as focusing the screen does, and the timers it starts are caught, not
// started.
const timers = [];
const realSetInterval = global.setInterval;
const realClearInterval = global.clearInterval;
const realFocus = router.useFocusEffect;
let loads = 0;

function base(o = {}) {
  R.store.reset();
  R.store.set({ conn: 'online', ustabasi: null, ustabasiOld: false, loadUstabasi: async () => { loads++; }, ...o });
  loads = 0;
  timers.length = 0;
}
/** Run every timer the render started once, as the first tick would. */
const tick = () => { for (const f of timers.slice()) f.fn(); };

const ready = (async () => {
  // Only the effects that ask the queue: the chat's other focus effects set
  // state, which a one-pass render cannot take, and are not what is checked.
  router.useFocusEffect = (cb) => { if (/loadUstabasi/.test(String(cb))) cb(); };
  global.setInterval = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
  global.clearInterval = () => {};
  try {
    function Probe({ on }) { const s = Q.useQueueWhile(on); return h('div', null, s ? `n=${s.tickets.length}` : 'none'); }

    base({ ustabasi: snap(ticket(5, 'done')) });
    const shown = R.render('dark', h(Probe, { on: true }));
    const first = loads;
    tick();
    checks.push([`useQueueWhile(true): hands back the store's snapshot, asks the store's loader at once and on one ${POLL_MS} ms timer (${timers.map((x) => x.ms)})`,
      shown.includes('n=1') && first === 1 && loads === 2 && timers.length === 1 && timers[0].ms === POLL_MS]);

    const quiet = [];
    for (const [on, o] of [[false, {}], [true, { conn: 'offline' }], [true, { ustabasiOld: true }]]) {
      base(o);
      R.render('dark', h(Probe, { on }));
      quiet.push(loads + timers.length);
    }
    checks.push([`useQueueWhile: asks nothing with no filed chip, offline, or of a computer too old to be asked (${quiet})`,
      quiet.every((n) => n === 0)]);

    // The chat screen.
    const Conversation = require(path.join(root, 'app/chat/[id].tsx')).Conversation;
    const screen = (ustabasi, o = {}) => {
      M.stand(o);
      R.store.set({ ustabasi, loadUstabasi: async () => { loads++; } });
      R.words.real();
      loads = 0;
      timers.length = 0;
      const page = R.render('dark', h(Conversation, { id: o.id ?? 'c1' }));
      R.words.keys();
      return page;
    };

    const done = screen(snap(ticket(41, 'running'), ticket(99, 'done')));
    const first99 = loads;
    tick();
    checks.push([`chat: #41 has a board card and says its column, #99 has none and says its status in the queue; one queue poll for two chips (${first99} + ${loads - first99} on tick)`,
      done.includes('In Progress: Webhook retry policy') && done.includes('done: Refund policy page')
      && !done.includes('Queued: Refund policy page') && first99 === 1 && loads === 2]);

    const cancelled = screen(snap(ticket(99, 'cancelled')));
    checks.push(['chat: a cancelled ticket with no card says cancelled',
      cancelled.includes('cancelled: Refund policy page')]);

    const unknown = screen(null);
    checks.push(['chat: with no snapshot, the chip says only which ticket it is, never Queued',
      unknown.includes('Ticket #99: Refund policy page') && !unknown.includes('Queued: Refund policy page')]);

    screen(null, { id: 'c2' });
    tick();
    checks.push([`chat: a conversation that filed nothing does not ask the queue (${loads})`, loads === 0]);
  } finally {
    router.useFocusEffect = realFocus;
    global.setInterval = realSetInterval;
    global.clearInterval = realClearInterval;
    R.words.keys();
    R.store.reset();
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
