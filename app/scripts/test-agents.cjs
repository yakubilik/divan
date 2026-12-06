/** A computer's resident agents on the phone (docs/RESIDENTS.md): the strip
 *  under the computer card, an agent's home chat, and an agent's own page.
 *
 *   · the strip draws every agent with its state, in the order the panel's
 *     roster stands them (worst news first, then by name): a '?' and an amber
 *     edge when it waits on the person, a green light for news, a Thinking orb while
 *     it works, its picture from the computer's looks; and the agents' home
 *     chats are left out of the list under it, as the panel's sidebar does;
 *   · a card tap opens the agent's home chat, at the question it waits on (or
 *     at the first thing it said since the chat was last read), and the chat
 *     really scrolls to that message rather than to the bottom;
 *   · an agent's home chat is headed by the agent: its picture in the pose of
 *     its state, its name and its line; a tap on it opens the agent's page, and
 *     what it said on its own carries '<routine> · on its own';
 *   · the agent page makes the panel's requests: routine.list, routine.run,
 *     routine.update, routine.remove, resident.set, agent.remove_resident;
 *   · nothing anywhere on the phone makes or edits an agent (the owner's call):
 *     no New agent, no Edit, and no agent.create or agent.update in the app.
 *
 *  Run: node scripts/test-agents.cjs
 */
const Module = require('module');
const fs = require('fs');
const path = require('path');

// The native half of a call, which only a phone has (as test-handover-machine).
const beneath = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request.endsWith('/modules/talk') || request === '../modules/talk') {
    return { talkAvailable: false, onTalk: () => ({ remove() {} }), startTalk: async () => 1, stopTalk: async () => {},
             setTalkMuted() {}, setTalkSpeaker() {}, setTalkUrl() {}, confirmTalk() {} };
  }
  return beneath.call(this, request, parent, isMain);
};

const { R, scrolls } = require('./render-chat.cjs');
const C = require('../src/compose.ts');
const K = require('../src/tokens.ts');
const roster = require('../src/roster.ts');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
// A phone has frames; node does not.
globalThis.requestAnimationFrame ??= (fn) => setTimeout(() => fn(Date.now()), 0);
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}
const flush = async () => { await act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0)); }); };

const Conversation = require(path.join(root, 'app/chat/[id].tsx')).Conversation;
const ChatPlace = require(path.join(root, 'app/chat/index.tsx')).default;
const AgentPage = require(path.join(root, 'app/agent.tsx')).default;

const NOW = Math.floor(Date.now() / 1000);
const dark = K.tokensFor('dark');

// ── a computer with four agents and their looks ─────────────────────────────
const LOOKS = { version: 'v7', looks: [
  { id: 'doctor', label: 'Doctor', posed: true, head: 'head-doctor.png',
    poses: { face: 'doctor-face.png', front: 'doctor-front.png', back: 'doctor-back.png', 'walk-front': 'doctor-walk-front.png' } },
  { id: 'engineer', label: 'Engineer', posed: true, head: 'head-engineer.png',
    poses: { face: 'engineer-face.png', front: 'engineer-front.png', back: 'engineer-back.png', 'walk-front': 'engineer-walk-front.png' } },
  // One a pack on that computer added.
  { id: 'pirate', label: 'Pirate', posed: false, head: 'head-pirate.png', poses: { face: 'pirate.png' } },
] };
const presence = (agent_id, state, o = {}) => ({ agent_id, state, detail: o.detail ?? '', since: o.since ?? NOW - 60,
  home_chat_id: `${agent_id}-home`, ...(o.step ? { step: o.step } : {}) });
const resident = (agent_id, label, character, state, o = {}) => ({
  agent_id, label, character, home_chat_id: `${agent_id}-home`, provider: 'claude', account_id: null,
  proactivity: 'normal', quiet_hours: '22:00-08:00', paused: false, routines: 2,
  description: o.description ?? '', last: o.last ?? '', presence: presence(agent_id, state, o) });
// Given in an order the strip must not keep.
const RESIDENTS = [
  resident('ops', 'Ops', 'engineer', 'working', { detail: 'Server health', step: 'Reading server.py',
    description: 'Keeps my servers and deploys healthy', last: 'Done, fly-2 is at 62% now.' }),
  resident('sage', 'Sage', 'pirate', 'idle', { last: 'Nothing new on the tax forms.' }),
  resident('coach', 'Coach', 'doctor', 'news', { last: '3 things moved today' }),
  resident('hermes', 'Hermes', 'doctor', 'needs_you', { detail: 'Dependency bump' }),
];

const CHAT = (id, title, o = {}) => ({ id, group_id: null, title, provider: 'claude', model: 'opus', effort: 'high',
  perm_mode: 'default', cwd: '/r/infra', provider_session_id: 's', account_id: null, status: o.status ?? 'idle',
  last_preview: o.preview ?? 'ok', max_turns: null, max_budget_usd: null, total_cost_usd: 0, pinned: 0, archived: 0,
  created_at: NOW - 86400, updated_at: o.at ?? NOW - 60, project_id: null, seen_at: o.seen ?? null, owner: 'Yakup' });
const CHATS = {
  'hermes-home': CHAT('hermes-home', 'Hermes home', { status: 'awaiting_approval', at: NOW - 30 }),
  'coach-home': CHAT('coach-home', 'Coach home', { seen: NOW - 5000, at: NOW - 40 }),
  'ops-home': CHAT('ops-home', 'Ops home', { at: NOW - 50 }),
  'sage-home': CHAT('sage-home', 'Sage home', { at: NOW - 70 }),
  c1: CHAT('c1', 'Fix the reconnect loop', { at: NOW - 20 }),
};

// A long home chat: old talk, then the question it is waiting on, then more
// below it, so "at the bottom" and "at the question" are different places.
const ev = (chat, seq, event, data, ts) => ({ event, chat_id: chat, seq, ts: ts ?? NOW - 9000 + seq * 10, data });
const HERMES = [];
for (let i = 1; i <= 12; i++) HERMES.push(ev('hermes-home', i, i % 2 ? 'message.user' : 'message.assistant', { text: `Earlier line ${i}` }));
HERMES.push(ev('hermes-home', 13, 'tool.use', { id: 't1', tool: 'Bash', input: { command: 'npm i left-pad@2' } }));
HERMES.push(ev('hermes-home', 14, 'approval.request', { request_id: 'r1', tool: 'Bash', input: { command: 'npm i left-pad@2' },
  preview: 'npm i left-pad@2', danger: false }));
for (let i = 15; i <= 22; i++) HERMES.push(ev('hermes-home', i, 'message.assistant', { text: `While you were away ${i}` }));
// Coach: read up to NOW-5000; three things said on its own after that.
const COACH = [
  ev('coach-home', 1, 'message.user', { text: 'Tell me what moves.' }, NOW - 9000),
  ev('coach-home', 2, 'message.assistant', { text: 'I will.' }, NOW - 8990),
  ev('coach-home', 3, 'message.assistant', { text: 'Old news you have read.' }, NOW - 6000),
  ev('coach-home', 4, 'message.assistant', { text: 'First new thing.',
    origin: { kind: 'routine', title: 'Morning sweep', run_id: 9 } }, NOW - 3000),
  ev('coach-home', 5, 'message.assistant', { text: 'Second new thing.' }, NOW - 2000),
  ev('coach-home', 6, 'message.assistant', { text: 'Third new thing.' }, NOW - 1000),
];
const OPS = [
  ev('ops-home', 1, 'message.assistant', { text: 'Week in short: four deploys.',
    origin: { kind: 'routine', title: 'Monday infra summary', run_id: 3 } }),
  ev('ops-home', 2, 'message.user', { text: 'Keep an eye on the disk too.' }),
  ev('ops-home', 3, 'message.assistant', { text: 'Will do.' }),
  ev('ops-home', 4, 'message.assistant', { text: 'Deploy check failed.',
    origin: { kind: 'routine', title: 'Deploys', status: 'failed', run_id: 4 } }),
];

const ROUTINES = [
  { id: 'rt1', agent_id: 'ops', title: 'Server health', schedule: 'every 2h', kind: 'check', enabled: true,
    next_run_at: NOW + 3600, last_run_at: NOW - 600, last_status: 'reported', fail_streak: 0, created_by: 'user' },
  { id: 'rt2', agent_id: 'ops', title: 'Deploys on fly.io', schedule: 'every 15m', kind: 'check', enabled: true,
    next_run_at: NOW + 600, last_run_at: NOW - 300, last_status: 'quiet', fail_streak: 0, created_by: 'self' },
];
const RUNS = [
  { id: 41, routine_id: 'rt1', status: 'running', started_at: NOW - 30, ended_at: null, chat_id: 'run-41', note: null, delivered: 0, title: 'Server health' },
  { id: 40, routine_id: 'rt1', status: 'reported', started_at: NOW - 7200, ended_at: NOW - 7100, chat_id: 'run-40', note: null, delivered: 1, title: 'Server health' },
];

let calls = [];
function stand(o = {}) {
  R.store.reset();
  R.params.reset();
  R.nav.reset();
  R.menus.reset();
  scrolls.reset();
  calls = [];
  R.store.set({
    hosts: [{ id: 'h1', name: 'navi-mac', host: '100.64.0.1', port: 8765 }, { id: 'h2', name: 'air', host: '100.64.0.2', port: 8765 }],
    ready: true, locked: false, authAvailable: true, activeHostId: 'h1', host: { id: 'h1', name: 'navi-mac', token: 't' }, conn: 'online',
    divan: {}, loadDivan() {}, ustabasi: null, ustabasiOld: false, loadUstabasi() {},
    chats: CHATS, events: { 'hermes-home': HERMES, 'coach-home': COACH, 'ops-home': OPS, c1: [] },
    agentActivity: {}, live: {}, thinking: {}, progress: {}, busy: {}, loadedChats: { 'hermes-home': true, 'coach-home': true, 'ops-home': true, c1: true },
    limits: {}, groups: [], people: { names: ['Yakup'], me: 'Yakup' }, showArchived: false, chatsLoaded: true, switching: false,
    prefs: { chatView: 'flat', voiceIds: {} },
    hostInfo: { name: 'navi-mac', talk: false, os: 'Darwin', os_version: '25', daemon_version: '1', versions: { claude: '1' },
      roots: ['/r'], uptime_s: 1, active_sessions: 1, transcription: true },
    catalog: { claude: { models: [{ id: 'opus', label: 'Opus 5', hint: '' }], efforts: ['high'], perm_modes: ['default'] } },
    defaults: { provider: 'claude', model: 'opus', effort: 'high', perm_mode: 'default', cwd: '/r/infra',
      byProvider: { claude: { model: 'opus', effort: 'high', perm_mode: 'default', account_id: '' } } },
    accounts: [{ id: 'default-claude', provider: 'claude', label: 'own', logged_in: true, is_default: true, detail: '' }],
    accountsLoaded: true, loadAccounts: async () => {}, projects: [], pool: null, device: null, updateStatus: null,
    openChat: async () => {}, settleLive() {}, refresh: async () => {}, loadProjects: async () => {},
    send: async () => {}, interrupt: async () => {}, respond: async () => {}, uploadAttachment: async () => null,
    updateChat: async () => {}, deleteChat: async () => {}, setShowArchived() {}, setPrefs: async () => {},
    switchHost: async () => {}, createChat: async () => ({ id: 'n1' }), listAgents: async () => [],
    compose: { ...C.NO_DRAFT, picks: {} }, setCompose() {}, drafts: {}, setDraft() {},
    residents: RESIDENTS, looks: LOOKS, loadResidents: async () => {},
    residentHome: async (id) => { calls.push(['resident.home', { agent_id: id }]); return `${id}-home`; },
    agentCall: async (type, data) => {
      calls.push([type, data]);
      return type === 'routine.list' ? { routines: ROUTINES, runs: RUNS } : {};
    },
    ...o,
  });
}

/** Every string a live tree draws, in order. */
const strings = (node, out = []) => {
  if (node == null) return out;
  if (typeof node === 'string') { out.push(node); return out; }
  if (Array.isArray(node)) { node.forEach((n) => strings(n, out)); return out; }
  (node.children ?? []).forEach((n) => strings(n, out));
  return out;
};
const press = (label) => {
  const found = R.presses().filter((p) => p.label === label);
  if (found.length !== 1) throw new Error(`press(${label}): ${found.length} of them`);
  return found[0].press();
};
/** Every `{ uri }` an Image in the markup was given. */
const pictures = (tree) => tree.root.findAll((n) => n.props?.source?.uri).map((n) => n.props.source);

const checks = [];
const ready = (async () => {
  R.words.real();
  const T = require(path.join(root, 'src/i18n.ts')).t;

  // ── 1 · the strip ─────────────────────────────────────────────────────────
  {
    stand();
    const page = R.render('dark', h(ChatPlace));
    const cards = R.presses().filter((p) => RESIDENTS.some((r) => r.label === p.label)).map((p) => p.label);
    checks.push([`strip: every agent is a card, worst news first then by name, as the panel's roster (${cards.join(', ')})`,
      cards.join() === 'Hermes,Coach,Ops,Sage'
      && cards.join() === roster.rosterOrder(RESIDENTS).map((r) => r.label).join()]);
    const at = (s) => page.indexOf(s);
    checks.push([`strip: under the computer card and above the search field, headed AGENTS 4 with "? 1" for the one waiting`,
      at('8765') >= 0 && at('8765') < at('>Agents<') && at('>Agents<') < at('>Hermes<')
      && /\?\s*(<!-- -->)?1</.test(page.slice(at('>Agents<'), at('>Hermes<')))
      && page.slice(at('>Agents<'), at('>Hermes<')).includes('>4<')
      && at('>Sage<') < at(`data-placeholder="${T('searchChats')}"`)]);
    checks.push(['strip: each card says its live line (needs you on what, news, the step it is on, the last thing said)',
      page.includes('Needs you: Dependency bump') && page.includes('New: 3 things moved today')
      && page.includes('Server health · Reading server.py') && page.includes('Nothing new on the tax forms.')]);

    let tree;
    await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(ChatPlace))); });
    const card = (label) => tree.root.find((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function'
      && typeof n.type !== 'string');
    const edge = (label) => R.flatten(card(label).props.style({ pressed: false }));
    const has = (label, test) => card(label).findAll((n) => typeof n.type !== 'string' && test(n)).length > 0;
    const mark = (label) => card(label).findAll((n) => n.type?.name === 'AgentMark')[0]?.props.state;
    checks.push([`strip: the one waiting has the amber edge and a '?' (edge ${edge('Hermes').borderColor}), the others the hairline`,
      edge('Hermes').borderColor === dark.amberRing && edge('Coach').borderColor === dark.line
      && strings(card('Hermes').findAll((n) => n.type?.name === 'AgentMark')[0]).includes('?')]);
    const dot = card('Coach').findAll((n) => n.type?.name === 'AgentMark')[0];
    const orb = (n) => n.type?.name === 'AgentOrb';
    checks.push(['strip: news is a green light on the head; working is a Thinking orb before its line; idle has neither',
      mark('Coach') === 'news' && JSON.stringify(dot.children[0]?.props?.style ?? '').includes(dark.run)
      && has('Ops', (n) => orb(n) && n.props.state === 'working') && !has('Sage', orb)
      && !has('Hermes', orb) && strings(card('Sage').findAll((n) => n.type?.name === 'AgentMark')[0] ?? null).length === 0]);
    const art = pictures(tree).filter((s) => s.uri.includes('/agent-art'));
    const heads = art.map((s) => s.uri);
    checks.push([`strip: each head is the computer's picture for its look, by name and the looks' version, with the token in a header (${heads.length})`,
      heads.some((u) => u.includes('name=head-doctor.png&v=v7')) && heads.some((u) => u.includes('name=head-engineer.png'))
      && heads.some((u) => u.includes('name=head-pirate.png'))
      && art.every((s) => s.headers?.Authorization && !/token=/.test(s.uri))]);
    const list = strings(tree.toJSON());
    checks.push(['list: the agents\' home chats are left out of the chat list below, an ordinary chat is not',
      list.includes('Fix the reconnect loop') && !['Hermes home', 'Coach home', 'Ops home', 'Sage home'].some((x) => list.includes(x))]);
    await act(async () => { tree.unmount(); });

    stand({ conn: 'offline' });
    const off = R.render('dark', h(ChatPlace));
    stand({ residents: [] });
    const none = R.render('dark', h(ChatPlace));
    checks.push(['strip: drawn from the known roster while the computer is offline, none on a computer with no agents',
      off.includes('Hermes') && !none.includes('>Agents<')]);
  }

  // ── 2 · a card opens the home chat at the message ────────────────────────
  {
    stand();
    R.render('dark', h(ChatPlace));
    await press('Hermes');
    await new Promise((r) => setTimeout(r, 0));
    R.render('dark', h(ChatPlace));
    await press('Coach');
    await new Promise((r) => setTimeout(r, 0));
    const pushed = R.nav.pushed();
    checks.push([`tap: a card opens its home chat, at the question it waits on, or at what it said since it was read (${JSON.stringify(pushed)})`,
      pushed.length === 2
      && pushed[0].pathname === '/chat/[id]' && pushed[0].params.id === 'hermes-home' && pushed[0].params.at === 'approval'
      && pushed[1].params.id === 'coach-home' && pushed[1].params.at === 'news' && pushed[1].params.since === String(NOW - 5000)]);

    // A home it has none of yet is made on the computer first.
    stand({ residents: [{ ...RESIDENTS[2], home_chat_id: null }] });
    R.render('dark', h(ChatPlace));
    await press('Coach');
    await new Promise((r) => setTimeout(r, 0));
    checks.push(['tap: an agent with no home yet asks the computer for one (resident.home), then opens it',
      calls.some(([t, d]) => t === 'resident.home' && d.agent_id === 'coach') && R.nav.pushed()[0]?.params.id === 'coach-home']);

    for (const [id, at, since, want, what] of [
      ['hermes-home', 'approval', undefined, 'p14', 'the question it waits on'],
      ['coach-home', 'news', String(NOW - 5000), 'a4', 'the first thing said since it was read'],
    ]) {
      stand();
      let tree;
      await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id, at, since }))); });
      await flush();
      await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
      const went = scrolls.all();
      checks.push([`open: ${id} opened at ${at} is scrolled to ${what}, not left at the bottom (${JSON.stringify(went)})`,
        went.length === 1 && went[0].key === want && went[0].index > 0 && went[0].viewPosition === 1]);
      await act(async () => { tree.unmount(); });
    }
    stand();
    let tree;
    await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id: 'hermes-home' }))); });
    await flush();
    checks.push(['open: opened without a place, the same chat is not scrolled anywhere (the bottom)', scrolls.all().length === 0]);
    await act(async () => { tree.unmount(); });
  }

  // ── 3 · the home chat's header ───────────────────────────────────────────
  {
    stand();
    const page = R.render('dark', h(Conversation, { id: 'ops-home' }));
    checks.push(['header: an agent\'s home is headed by its name and live line, not the chat\'s title',
      page.includes('>Ops<') && page.includes('Server health · Reading server.py') && !page.includes('Ops home')]);
    {
      let tree;
      await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id: 'ops-home' }))); });
      const drawn = pictures(tree).map((s) => s.uri).filter((u) => u.includes('/agent-art'));
      checks.push([`header: its character is drawn in the pose of its state (working: back turned — ${drawn.join(', ')})`,
        drawn.length === 1 && drawn[0].includes('name=engineer-back.png&v=v7')]);
      await act(async () => { tree.unmount(); });
    }
    checks.push(['chat: what it sent on its own carries "<routine> · on its own", a failed run "did not run"; an answer carries nothing',
      page.includes('Monday infra summary · on its own') && page.includes('Deploys · did not run')
      && (page.match(/on its own|did not run/g) ?? []).length === 2]);
    R.nav.reset();
    R.render('dark', h(Conversation, { id: 'ops-home' }));
    press('About Ops');
    checks.push([`header: a tap on the character or name opens the agent's page (${JSON.stringify(R.nav.pushed())})`,
      R.nav.pushed().length === 1 && R.nav.pushed()[0].pathname === '/agent' && R.nav.pushed()[0].params.id === 'ops']);
    const plain = R.render('dark', h(Conversation, { id: 'c1' }));
    checks.push(['header: an ordinary chat keeps its own header (no agent, nothing to open)',
      !plain.includes('/agent-art') && !R.presses().some((p) => /^About /.test(p.label ?? ''))
      && !RESIDENTS.some((r) => plain.includes(`>${r.label}<`))]);
  }

  // ── 4 · the agent page ───────────────────────────────────────────────────
  {
    stand();
    R.params.set({ id: 'ops' });
    let tree;
    await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(AgentPage))); });
    await flush();
    const words = strings(tree.toJSON()).join('|');
    checks.push([`page: character, name, purpose, status, last report, home chat, routines, recent runs behind one row, speaks up, quiet hours, pause, remove`,
      ['Ops', 'Keeps my servers and deploys healthy', 'Server health · Reading server.py', 'Open home chat',
        'Last said: Done, fly-2 is at 62% now.', 'Server health', 'Deploys on fly.io', 'its own idea', 'Recent runs',
        'Speaks up', 'Sometimes', 'Quiet hours', '22:00-08:00', 'Pause Ops', 'Remove'].every((w) => words.includes(w))
      && /last report/.test(words) && !words.includes(T('agRunReported'))
      && pictures(tree).some((s) => s.uri.includes('engineer-back.png'))]);
    checks.push(['page: the routines are asked for as the panel asks (routine.list, this agent, 12)',
      calls.some(([t, d]) => t === 'routine.list' && d.agent_id === 'ops' && d.limit === 12)]);
    const rows = () => tree.root.findAll((n) => typeof n.props.onPress === 'function' && typeof n.type !== 'string');
    const tap = async (test) => { const f = rows().filter(test); if (!f.length) throw new Error('nothing to tap'); await act(async () => { f[0].props.onPress(); }); await flush(); };
    await tap((n) => n.props.title === 'Recent runs');
    const opened = strings(tree.toJSON()).join('|');
    checks.push(['page: the recent runs open from their one row', opened.includes(T('agRunReported')) && opened.includes(T('agRunRunning'))]);
    await tap((n) => n.props.accessibilityLabel === 'Routine: Server health');
    const menu = R.menus.last()?.items ?? [];
    checks.push([`page: a routine's menu is what the daemon supports (${menu.map((i) => i.label).filter(Boolean).join(', ')})`,
      menu.map((i) => i.label).filter(Boolean).join() === 'Run now,Pause,Remove routine']);
    await act(async () => { menu.find((i) => i.label === 'Run now').onPress(); });
    await act(async () => { menu.find((i) => i.label === 'Pause').onPress(); });
    await tap((n) => n.props.label === 'Pause Ops');
    await tap((n) => n.props.title === 'Open home chat');
    checks.push([`page: run now, pause a routine and pause the agent are the panel's calls; the home row opens its chat (${JSON.stringify(calls.filter(([t]) => t !== 'routine.list'))})`,
      calls.some(([t, d]) => t === 'routine.run' && d.id === 'rt1')
      && calls.some(([t, d]) => t === 'routine.update' && d.id === 'rt1' && d.enabled === false)
      && calls.some(([t, d]) => t === 'resident.set' && d.agent_id === 'ops' && d.paused === true)
      && R.nav.pushed().some((p) => p.params?.id === 'ops-home')]);
    const page = fs.readFileSync(path.join(root, 'app/agent.tsx'), 'utf8');
    checks.push(['page: removing a routine and the agent, and speaking up and quiet hours, are the panel\'s calls',
      /'routine\.remove', \{ id: x\.id \}/.test(page) && /'agent\.remove_resident', \{ agent_id: r!\.agent_id \}/.test(page)
      && /set\(\{ proactivity: p \}\)/.test(page) && /quiet_hours: `\$\{q\[0\]\}-\$\{q\[1\]\}`/.test(page) && /quiet_hours: null/.test(page)]);
    await act(async () => { tree.unmount(); });
  }

  // ── 5 · no agent is made or edited on the phone ──────────────────────────
  {
    const seen = [];
    stand();
    seen.push(R.render('dark', h(ChatPlace)));
    const stripPresses = R.presses().map((p) => p.text || p.label || '');
    seen.push(R.render('dark', h(Conversation, { id: 'ops-home' })));
    R.params.set({ id: 'ops' });
    let tree;
    await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(AgentPage))); });
    await flush();
    const pageWords = strings(tree.toJSON());
    await act(async () => { tree.unmount(); });
    const drawn = seen.join('\n') + pageWords.join('\n');
    const NOPE = /New agent|Edit agent|Make one|Create agent|\bEdit\b/;
    checks.push(['none: no New agent, no create sheet and no Edit on the chat list, the home chat or the agent page',
      !NOPE.test(drawn) && !stripPresses.some((w) => NOPE.test(w))]);
    const walk = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory()
      ? walk(path.join(dir, e.name)) : /\.(tsx?|cjs|js)$/.test(e.name) ? [path.join(dir, e.name)] : []));
    const offenders = [...walk(path.join(root, 'app')), ...walk(path.join(root, 'src'))]
      .filter((f) => /['"]agent\.(create|update)['"]/.test(fs.readFileSync(f, 'utf8')));
    checks.push([`none: the app never asks the computer to make or change an agent (agent.create, agent.update: ${offenders.length})`,
      offenders.length === 0]);
    checks.push(['none: the language packs carry no words for making or editing an agent',
      !/['"](New agent|Edit agent|Create agent|Make an agent)['"]/i.test(fs.readFileSync(path.join(root, 'src/i18n.ts'), 'utf8'))]);
  }
})();

module.exports = { ready, checks, stand };

if (require.main === module) {
  ready.then(() => {
    let bad = 0;
    for (const [what, ok] of checks) { if (!ok) bad++; console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${what}`); }
    console.log(bad ? `\n${bad} of ${checks.length} failed` : `\nall ${checks.length} passed`);
    process.exit(bad ? 1 : 0);
  }, (e) => { console.error(e); process.exit(1); });
}
