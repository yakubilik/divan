/** Agent work on the phone is a pulsing avatar, not step rows (ticket 732).
 *
 *  While a turn runs, the agent's mark under the pending reply breathes and no
 *  tool card, tool group or thinking line is drawn; when the turn ends the
 *  mark goes and the reply is what is left. Approvals, turn errors and the
 *  agent's attachments still show, and an old chat full of tool events draws
 *  none of them. The events in the store are untouched: this is display only.
 *
 *  Run: node scripts/test-working-avatar.cjs  (cd app && npm test runs it.)
 */
const path = require('path');
const assert = require('assert/strict');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const Conversation = require(path.join(root, 'app/chat/[id].tsx')).Conversation;

const NOW = Math.floor(Date.now() / 1000);
const ev = (seq, event, data) => ({ event, chat_id: 'c1', seq, ts: NOW - 600 + seq, data });
const CHAT = { id: 'c1', group_id: null, title: 'Repo size', provider: 'claude', model: 'opus', effort: 'high',
  perm_mode: 'default', cwd: '/r/quire', provider_session_id: 's', account_id: null, status: 'idle', last_preview: '',
  max_turns: null, max_budget_usd: null, total_cost_usd: 0, pinned: 0, archived: 0, created_at: NOW - 3600,
  updated_at: NOW - 60, project_id: null, agent_id: 'hermes' };
const HERMES = { glyph: 'H', color: '#334455', label: 'Hermes' };

function show(events, o = {}) {
  R.store.reset();
  R.params.reset();
  R.nav.reset();
  R.store.set({
    hosts: [{ id: 'h1', name: 'studio', host: '100.64.0.1', port: 8790 }], ready: true, locked: false,
    activeHostId: 'h1', host: { id: 'h1', name: 'studio' }, conn: 'online', divan: {}, ustabasi: null,
    chats: { c1: { ...CHAT, status: o.busy ? 'running' : 'idle' } }, agentMarks: { hermes: HERMES },
    events: { c1: events }, live: { c1: o.live ?? null }, thinking: { c1: o.thinking ?? '' },
    progress: { c1: o.busy ? { open_tools: 1, output_tokens: 1200 } : null }, busy: { c1: !!o.busy },
    agentActivity: {}, loadedChats: { c1: true }, limits: {}, groups: [], prefs: { chatView: 'flat' }, accounts: [], accountsLoaded: true,
    hostInfo: { name: 'studio', os: 'Darwin', roots: ['/r'] }, catalog: null, defaults: null,
    openChat() {}, settleLive() {}, loadAccounts: async () => {}, refresh: async () => {},
    send: async () => {}, interrupt: async () => {}, respond: async () => {}, updateChat: async () => {},
    deleteChat: async () => {}, uploadAttachment: async () => null, drafts: {}, setDraft() {},
  });
  return R.render('dark', h(Conversation, { id: 'c1' }));
}

const pulsing = (page) => (page.match(/data-label="working"/g) ?? []).length;
// What a tool, a run of tools or a thought used to be drawn as.
const stepWords = /du -sh|Ran \d+ command|Ran \d+ tool|Ran \d+ search|count the files|\bBash\b|INPUT|OUTPUT|\d+m \d+s/;

const turn = [
  ev(1, 'message.user', { text: 'How big is the repo?' }),
  ev(2, 'tool.use', { id: 't1', tool: 'Bash', input: { command: 'du -sh .' } }),
];

R.words.real();
try {
  // While the turn runs: the agent's mark pulses, no tool row, no thought.
  let page = show(turn, { busy: true, thinking: 'I should count the files' });
  assert.equal(pulsing(page), 1, 'one working avatar while the tool runs');
  assert.ok(page.includes('>H<'), "the avatar is the chat's agent mark (Hermes)");
  assert.ok(!stepWords.test(page), `no step row while the turn runs: ${page.match(stepWords)}`);

  // The reply streaming in: the avatar sits right under it.
  page = show([...turn, ev(3, 'tool.result', { id: 't1', output: '42M\t.' })],
    { busy: true, live: { text: 'It is 42 MB.', segment: 0, final: false } });
  assert.equal(pulsing(page), 1, 'still one working avatar while the reply streams');
  // The transcript is an inverted list: the newest row comes first in the markup.
  assert.ok(page.indexOf('data-label="working"') < page.indexOf('How big is the repo?'), 'the avatar is the newest row, by the pending reply');
  assert.ok(!stepWords.test(page), 'no step row beside the streaming reply');

  // After turn.done: the pulse is gone, the reply is what is left.
  const done = [...turn, ev(3, 'tool.result', { id: 't1', output: '42M\t.' }),
    ev(4, 'message.assistant', { text: 'It is 42 MB.' }), ev(5, 'turn.done', { duration_ms: 3000 })];
  page = show(done);
  assert.equal(pulsing(page), 0, 'the animation stops when the turn ends');
  assert.ok(page.includes('It is 42 MB.'), 'the reply is shown');
  assert.ok(!stepWords.test(page), 'nothing of the tool is left');

  // An approval request still appears, answerable, and the turn is not "working".
  page = show([...turn, ev(3, 'approval.request', { request_id: 'r1', tool: 'Bash', input: { command: 'git push' }, preview: 'git push', danger: false })],
    { busy: true });
  assert.ok(page.includes('git push') && R.presses().some((p) => p.text === 'Allow'), 'the approval card is drawn');
  assert.equal(pulsing(page), 0, 'a turn waiting on the owner is not shown as working');

  // A turn error still appears.
  page = show([...turn, ev(3, 'turn.error', { message: 'The model is overloaded' })]);
  assert.ok(page.includes('The model is overloaded'), 'the turn error is drawn');
  assert.equal(pulsing(page), 0, 'no pulse after an error');

  // The agent's attachments still show.
  page = show([...turn, ev(3, 'tool.result', { id: 't1', output: 'ok' }),
    ev(4, 'message.assistant', { text: 'Here is the report.', attachments: [{ path: '/tmp/report.pdf', name: 'report.pdf', kind: 'file', size: 1200 }] }),
    ev(5, 'turn.done', {})]);
  assert.ok(page.includes('report.pdf'), 'the attachment is drawn');

  // An old chat with many tool runs (grouped and single): no step rows.
  const old = [];
  let seq = 1;
  for (let t = 0; t < 4; t++) {
    old.push(ev(seq++, 'message.user', { text: `question ${t}` }));
    const n = t % 2 ? 1 : 3;
    for (let k = 0; k < n; k++) {
      old.push(ev(seq++, 'tool.use', { id: `${t}-${k}`, tool: 'Bash', input: { command: `du -sh f${k}` } }));
      old.push(ev(seq++, 'tool.result', { id: `${t}-${k}`, output: 'done', is_error: k === 2 }));
    }
    old.push(ev(seq++, 'message.assistant', { text: `answer ${t}` }));
    old.push(ev(seq++, 'turn.done', {}));
  }
  page = show(old);
  for (let t = 0; t < 4; t++) assert.ok(page.includes(`answer ${t}`), `answer ${t} is shown`);
  assert.ok(!stepWords.test(page), `an old chat draws no step rows: ${page.match(stepWords)}`);
  assert.equal(pulsing(page), 0, 'an idle old chat does not pulse');
  assert.equal(old.filter((e) => e.event === 'tool.use').length, 8, 'drawing the chat leaves its tool events as they were');
} finally {
  R.words.keys();
  R.store.reset();
  R.params.reset();
}
console.log('ok: agent work on the phone is a pulsing avatar, never step rows');
