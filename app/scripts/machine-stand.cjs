/** Shared fleet, conversation and native-module stand-ins for phone screen checks. */
const Module = require('module');
const path = require('path');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');

// Native modules that only a phone build provides.
const TALK = { started: [] };
const beneath = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request.endsWith('/modules/talk') || request === '../modules/talk') {
    return {
      talkAvailable: true, onTalk: () => ({ remove() {} }),
      startTalk: async (o) => { TALK.started.push(o); return 1; }, stopTalk: async () => {},
      setTalkMuted() {}, setTalkSpeaker() {}, setTalkUrl() {}, confirmTalk() {},
    };
  }
  if (request === 'expo-screen-orientation') {
    return { lockAsync: () => Promise.resolve(), OrientationLock: { DEFAULT: 0, LANDSCAPE: 1, PORTRAIT_UP: 2 } };
  }
  return beneath.call(this, request, parent, isMain);
};

const C = require(path.join(root, 'src/compose.ts'));

const NOW = Math.floor(Date.now() / 1000);
const HOUR = 3600;

// ── a fleet: studio answering with one agent at work, mini silent for 3h ────
const branch = (kind, name, o = {}) => ({ id: `${kind}-id`, kind, name, summary: o.summary ?? '',
  summary_at: o.at ?? null, cards: o.cards ?? {}, open: o.open ?? 0 });
const project = (o = {}) => ({ id: 'quire-id', name: 'Quire', slug: 'quire', summary: '', kind: 'web',
  repos: ['/r/quire'], sort: 0, archived: false, created_at: 0, updated_at: NOW - 60, counts: { in_progress: 1 },
  running: 1, waiting: 0, summary_line: '',
  branches: [branch('engineering', 'Engineering', { summary: 'Bulk invite is three checks in.', at: NOW - 600,
                                                     cards: { in_progress: 1, done: 2 }, open: 3 }),
             branch('seo', 'SEO')], ...o });
const card = (id, o = {}) => ({ id, project_id: 'quire-id', branch_id: 'engineering-id', branch: 'engineering',
  column: o.column ?? 'in_progress', position: 0, title: o.title ?? id, summary: '', executor: 'coding_agent',
  machine: null, repo: '/r/quire', ustabasi_id: o.ticket ?? null, agent_status: o.status ?? 'running',
  agent_status_at: NOW - 300, agent_detail: o.detail ?? '', created_at: NOW - 86400, updated_at: NOW - 300,
  moved_at: NOW - 600 });
const quota = (left) => ({ enabled: true, accounts: 1, blocked: 0, spent: false, left, resets_at: NOW + 2 * HOUR, unknown: false });
const studio = (left = 0.64) => ({ at: NOW, reachable: true, error: null, old: false, snapshot: {
  machine: 'studio', os: 'Darwin', at: NOW, quota: quota(left), queue: {}, activity: {},
  projects: [project()],
  cards: [card('k1', { ticket: 41, title: 'Webhook retry policy', detail: 'Wrote the retry table.' })],
  agents: [{ card_id: 'k1', project_id: 'quire-id', project: 'Quire', branch: 'engineering', title: 'Webhook retry policy',
             executor: 'coding_agent', machine: 'studio', status: 'running', detail: '', since: NOW - 300, ustabasi_id: 41 }] } });
const mini = () => ({ at: NOW - 3 * HOUR, reachable: false, error: 'connection refused', old: false, snapshot: {
  machine: 'mini', os: 'Darwin', at: NOW - 3 * HOUR, quota: null, queue: {}, activity: {}, projects: [], cards: [], agents: [] } });

// ── a conversation: filed under Quire, two tickets filed, an approval open ──
const CHAT = (id, o = {}) => ({ id, group_id: null, title: o.title ?? 'Refunds', provider: 'claude', model: 'opus',
  effort: 'high', perm_mode: 'default', cwd: '/r/quire', provider_session_id: 's', account_id: null,
  status: o.status ?? 'idle', last_preview: o.preview ?? 'ok', max_turns: null, max_budget_usd: null, total_cost_usd: 0,
  pinned: 0, archived: 0, created_at: NOW - HOUR, updated_at: o.at ?? NOW - 60, project_id: o.project ?? null });
const ev = (seq, event, data) => ({ event, chat_id: 'c1', seq, ts: NOW - 600 + seq, data });
const TURN = [
  ev(1, 'message.user', { text: 'Students keep asking about refunds.',
    attachments: [{ path: '/tmp/refunds.png', name: 'refunds.png', kind: 'image' },
                  { path: '/tmp/note.m4a', name: 'note.m4a', kind: 'audio', duration: 4, transcript: 'about refunds' }] }),
  ev(2, 'message.assistant', { text: 'Agreed. I put it in Ice Box.' }),
  ev(3, 'tool.use', { id: 't1', tool: 'Bash', input: { command: 'ustabasi add retry.json' } }),
  ev(4, 'tool.result', { id: 't1', output: '#41 queued: Webhook retry policy  (worker opus, verifier opus)' }),
  ev(5, 'tool.use', { id: 't2', tool: 'Write', input: { file_path: '/tmp/x' } }),
  ev(6, 'tool.use', { id: 't3', tool: 'Bash', input: { command: 'ustabasi add refund.json' } }),
  ev(7, 'tool.result', { id: 't3', output: '#99 queued: Refund policy page  (worker opus, verifier opus)' }),
  ev(8, 'approval.request', { request_id: 'r9', tool: 'Bash', input: { command: 'git push' }, preview: 'git push', danger: false }),
];

let calls = [];
let defaults;

function stand(o = {}) {
  R.store.reset();
  R.params.reset();
  R.nav.reset();
  R.menus.reset();
  calls = [];
  defaults = o.defaults ?? { provider: 'claude', model: 'opus', effort: 'high', perm_mode: 'default', cwd: '/r/quire',
    byProvider: { claude: { model: 'opus', effort: 'high', perm_mode: 'default', account_id: '' } } };
  R.store.set({
    hosts: [{ id: 'h1', name: 'studio', host: '100.64.0.1', port: 8790 }, { id: 'h2', name: 'mini', host: '100.64.0.2', port: 8790 }],
    ready: true, locked: false, authAvailable: true, activeHostId: 'h1', host: { id: 'h1', name: 'studio' }, conn: 'online',
    divan: { h1: o.studio ?? studio(), h2: mini() }, loadDivan() {}, ustabasi: null, ustabasiOld: false, loadUstabasi() {},
    chats: o.chats ?? { c1: CHAT('c1', { project: 'quire-id', at: NOW - 10 }), c2: CHAT('c2', { title: 'Safari login', at: NOW - 900 }) },
    events: { c1: TURN, c2: [] }, agentActivity: {}, live: {}, thinking: {}, progress: {}, busy: { c1: !!o.busy }, loadedChats: { c1: true, c2: true },
    limits: {}, groups: [], showArchived: false, chatsLoaded: true, switching: false,
    prefs: { chatView: 'flat' }, hostInfo: { name: 'studio', talk: true, os: 'Darwin', os_version: '25', daemon_version: '1',
      versions: { claude: '1' }, roots: ['/r'], uptime_s: 1, active_sessions: 1, transcription: true },
    catalog: { claude: { models: [{ id: 'opus', label: 'Opus 5', hint: '' }, { id: 'sonnet', label: 'Sonnet 5', hint: '' }],
                         efforts: ['low', 'high'], perm_modes: ['default', 'bypass'] } },
    defaults,
    accounts: [{ id: 'default-claude', provider: 'claude', label: 'own', logged_in: true, is_default: true, detail: '' },
               { id: 'a2', provider: 'claude', label: 'yakup@', logged_in: true, is_default: false, detail: '' }],
    accountsLoaded: true, loadAccounts: async () => {}, projects: [{ path: '/r/quire', name: 'quire', is_git: true }],
    pool: null, device: null, pushToken: null, updateStatus: null, tools: [], loginPrompt: null, loginDone: null,
    loginSubmitting: false,
    openChat() {}, settleLive() {}, refresh: async () => {}, loadProjects: async () => {}, refreshHost: async () => {},
    checkUpdate: async () => {}, applyUpdate: async () => ({ ok: true }),
    send: async (id, text) => { calls.push(['chat.send', { id, text }]); },
    interrupt: async (id) => { calls.push(['chat.interrupt', { id }]); },
    respond: async (id, request_id, decision) => { calls.push(['approval.respond', { id, request_id, decision }]); },
    uploadAttachment: async () => null, updateChat: async () => {}, deleteChat: async () => {},
    createGroup: async () => ({ id: 'g' }), renameGroup: async () => {}, deleteGroup: async () => {},
    createChat: async (d) => { calls.push(['chat.create', d]); return { id: 'n1' }; },
    setShowArchived() {}, setPrefs: async () => {}, setDevicePrefs: async () => {},
    switchHost: async () => {}, removeHost: async () => {}, authenticate: async () => true,
    setDefaults: async (patch) => { defaults = { ...defaults, ...patch }; calls.push(['setDefaults', patch]); R.store.set({ defaults }); },
    addHost: async (cfg) => { calls.push(['addHost', cfg]); },
    startLogin: async (id, d) => { calls.push(['account.login', { account_id: id, ...d }]); },
    submitLoginCode: async () => {}, cancelLogin: async () => {},
    listAgents: async () => [{ id: 'hermes', name: 'hermes', label: 'Hermes', installed: true }],
    compose: { ...C.NO_DRAFT, picks: {} }, setCompose() {}, drafts: {}, setDraft() {},
    createCard: async () => {}, answerCard: async () => {}, moveCard: async () => ({ error: null }),
  });
  if (o.params) R.params.set(o.params);
}

module.exports = {
  NOW, HOUR, TALK, studio, mini, CHAT, TURN, stand,
  get calls() { return calls; },
  set calls(v) { calls = v; },
  get defaults() { return defaults; },
  set defaults(v) { defaults = v; },
};
