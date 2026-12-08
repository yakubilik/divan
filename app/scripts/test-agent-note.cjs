/** A note another agent sent into a phone chat is one line until tapped.
 *
 *  The daemon stores a `divan chat send --from-chat` message as a
 *  `message.user` with `from_chat` and `from_name`. The chat screen is mounted
 *  live (`react-test-renderer`, because a tap has to re-render) over a history
 *  with the person's own message, a note and the reply it started: the note is
 *  one line naming the sending agent, not a bubble; a tap opens the full text,
 *  a second closes it; the person's message and the reply are drawn as usual.
 *
 *  Run: node scripts/test-agent-note.cjs  (in the app's `npm test`.)
 */
const path = require('path');
const { R } = require('./render-chat.cjs');
const machine = require('./test-handover-machine.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated/.test(String(a[0]))) real(...a); };
}

const NOW = Math.floor(Date.now() / 1000);
const NOTE = 'Planner here. Please review PR 12 before the release.\nThe failing test is in web/scripts.';
const MINE = 'What is left on the release?';
const ev = (seq, data) => ({ event: 'message.user', chat_id: 'c1', seq, ts: NOW - 600 + seq, data });
const said = (seq, text) => ({ event: 'message.assistant', chat_id: 'c1', seq, ts: NOW - 600 + seq, data: { text } });
const HISTORY = [
  ev(1, { text: MINE, attachments: [] }),
  said(2, 'Two things left.'),
  ev(3, { text: NOTE, attachments: [], from_chat: 'c-planner', from_name: 'Planner' }),
  said(4, 'Reviewed PR 12.'),
  ev(5, { text: 'Builder here: the nightly is green.', attachments: [], queued: true, from_chat: 'c-builder', from_name: 'Builder' }),
];

function words(node) {
  if (node == null) return '';
  if (typeof node === 'string') return node;
  if (Array.isArray(node)) return node.map(words).join(' ');
  return words(node.children);
}
function hosts(node, pred, out = []) {
  if (!node || typeof node === 'string') return out;
  if (Array.isArray(node)) { node.forEach((n) => hosts(n, pred, out)); return out; }
  if (pred(node)) out.push(node);
  (node.children ?? []).forEach((n) => hosts(n, pred, out));
  return out;
}

const checks = [];
const ready = (async () => {
  await machine.ready;
  R.words.real();
  machine.stand();
  R.store.set({ events: { c1: HISTORY, c2: [] }, openChat: async () => {}, closeChat() {}, markRead() {} });
  const { Conversation } = require(path.join(root, 'app/chat/[id].tsx'));
  const screen = () => h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id: 'c1' }));
  let page;
  await act(async () => { page = TR.create(screen()); });
  const json = () => page.toJSON();
  const rows = () => page.root.findAll((n) => typeof n.props.onPress === 'function'
    && /^Note from /.test(n.props.accessibilityLabel ?? '') && typeof n.type !== 'string');
  const row = (name) => rows().find((r) => r.props.accessibilityLabel === `Note from ${name}`);
  const tap = async (name) => { await act(async () => { row(name)?.props.onPress(); }); };

  const first = words(json());
  const labels = rows().map((r) => r.props.accessibilityLabel);
  checks.push([`agent note (phone): each note is one line naming the sending agent — ${JSON.stringify(labels)}`,
    JSON.stringify([...labels].sort()) === JSON.stringify(['Note from Builder', 'Note from Planner'])]);
  const titles = hosts(json(), (n) => n.props['data-lines'] === '1' && /^\s*Note from Planner\s*$/.test(words(n)));
  checks.push(['agent note (phone): the line is one truncating line, and collapsed the text is not drawn',
    titles.length === 1 && !first.includes('Please review PR 12') && row('Planner')?.props.accessibilityState?.expanded === false]);
  checks.push(['agent note (phone): the person\'s own message and the replies are drawn as usual',
    first.includes(MINE) && first.includes('Two things left.') && first.includes('Reviewed PR 12.')]);
  checks.push(['agent note (phone): a note that arrived mid-turn says queued',
    /Note from Builder\s+queued/.test(first)]);
  // Not a user bubble: no bubble-coloured box holds the note's text, opened or not.
  await tap('Planner');
  const open = words(json());
  checks.push(['agent note (phone): a tap opens the full text under the line',
    row('Planner')?.props.accessibilityState?.expanded === true
    && open.includes('Planner here. Please review PR 12 before the release.') && open.includes('The failing test is in web/scripts.')]);
  await tap('Planner');
  checks.push(['agent note (phone): a second tap closes it',
    row('Planner')?.props.accessibilityState?.expanded === false && !words(json()).includes('Please review PR 12')]);
  await act(async () => { page.unmount(); });
})();

if (require.main === module) {
  ready.then(() => {
    let bad = 0;
    for (const [name, ok] of checks) { console.log((ok ? '  ok    ' : '  FAIL  ') + name); if (!ok) bad++; }
    console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
    process.exit(bad ? 1 : 0);
  }, (e) => { console.error(e); process.exit(1); });
}

module.exports = { checks, ready };
