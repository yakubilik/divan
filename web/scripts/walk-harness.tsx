/** The whole panel, as `main.tsx` mounts it, over a made-up computer.
 *
 *  Built and driven by `scripts/test-walk-ui.mjs`. The address decides the page,
 *  exactly as it does in the shipped panel, so a reload and a cold open of any
 *  path are the panel's own. `sessionStorage['walk.fixture'] = 'empty'` swaps the
 *  busy computer for one that has nothing on it yet; `'running'` and `'done'` put
 *  a ticket with runs behind the card at `/p/quire/c/k1`, and `window.__runEnds()`
 *  ends the run that is going. `'states'` is the busy computer with an agent
 *  living on it in every state the roster draws, and a product with one agent
 *  running that the daemon counted but sent no row for; its first chat's last
 *  turn finished with its figures, and a fourth chat's finished with none.
 *  Every request a screen makes of the computer is
 *  answered here and recorded on `window.__asked`.
 *
 *  The company board (`board-fixture.js`) is the admin's, with `'member'`
 *  somebody else's, with `'long'` one longer than the window, with `'planned'`
 *  one with a sprint running and an epic, and with `'old-board'` a daemon that
 *  has never heard of one; `window.__board` is the computer's side of it.
 *  `window.__hear(level)` says how loud a microphone that is not there is, for
 *  the composers' waveform and glow. With `window.__holdSends` set, no
 *  `chat.send` is answered until `window.__releaseSends()`, as over a slow road
 *  to the computer.
 */
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { App } from '../src/App';
import { Fallback } from '../src/components/Fallback';
import { answered, silent, useDivanStore } from '../src/lib/divan';
import { useFleet } from '../src/lib/fleet';
import { hear } from '../src/lib/dictate';
import { useLogs } from '../src/lib/timeline';
import { OPEN, company } from './board-fixture.js';
import { empty, mini, studio } from './divan-fixture.js';
import { chat, host, items } from './panel-fixture.js';
import { ticket, wall } from './ticket-fixture.js';

const fixture = sessionStorage.getItem('walk.fixture');
const bare = fixture === 'empty';
const at = Date.now() / 1000;

/** The ticket behind k1 and what its runs used: a worker and a check behind it
 *  and, until it ends, a second worker going — whose figures arrive with its
 *  closing line and not before. The ticket was opened a day ago. */
let runEnded: number | null = fixture === 'done' ? at - 600 : null;
(window as any).__runEnds = () => { runEnded = Date.now() / 1000; };
const SECOND_RUN = at - 600 - 125;
const usageNow = () => {
  const first = { input: 100, output: 1000, cache_read: 50000, cache_write: 2000 };
  const second = { input: 40, output: 2500, cache_read: 30000, cache_write: 500 };
  const over = runEnded != null;
  return {
    runs: [
      { run: 'r1-worker-1', stage: 'worker', round: 1, started_at: at - 7200, ended_at: at - 6600, live: false,
        model: true, tokens: first, cost_usd: 1 },
      { run: 'r1-check-2', stage: 'check', round: 1, started_at: at - 6590, ended_at: at - 6560, live: false,
        model: false, tokens: null, cost_usd: null },
      { run: 'r2-worker-3', stage: 'worker', round: 2, started_at: fixture === 'done' ? SECOND_RUN : at - 125,
        ended_at: runEnded, live: !over, model: true, tokens: over ? second : null, cost_usd: over ? 0.5 : null },
    ],
    active_seconds: 630 + (over ? runEnded! - (fixture === 'done' ? SECOND_RUN : at - 125) : 0),
    tokens: over ? { input: 140, output: 3500, cache_read: 80000, cache_write: 2500 } : first,
    cost_usd: over ? 1.5 : 1, cost_basis: 'estimate', unreported: 0,
  };
};
const withRuns = fixture === 'running' || fixture === 'done';
const asked: { key: string; type: string; data: any }[] = [];
(window as any).__asked = asked;
let heldSends: (() => void)[] = [];
(window as any).__releaseSends = () => { const go = heldSends; heldSends = []; for (const f of go) f(); };

const base = host();
const studioSlot = bare
  ? { ...base, chats: [], groups: [], limits: {} }
  : { ...base, chats: [chat({ project_id: 'p-quire', updated_at: at - 60 }),
                      chat({ id: 'c2', title: 'Safari login', status: 'running', updated_at: at - 120 }),
                      chat({ id: 'c3', title: 'Invoice PDF', status: 'awaiting_approval', updated_at: at - 180 }),
                      ...(fixture === 'states' ? [chat({ id: 'c4', title: 'Release notes', updated_at: at - 240 })] : [])] };
/** One resident in each state a roster line can be in (`'states'` only). */
const PRESENCE = ['paused', 'needs_you', 'thinking', 'working', 'failed', 'news', 'resting', 'idle'];
const FACES = ['Ada Mellow', 'Bora Finch', 'Cem Lark', 'Deniz Wren', 'Ece Robin', 'Fuat Heron', 'Gaye Swift', 'Halil Crane'];
const residents = PRESENCE.map((state, i) => ({
  agent_id: `r${i}`, home_chat_id: `h${i}`, provider: 'claude', account_id: null, proactivity: 'normal',
  quiet_hours: null, paused: state === 'paused', routines: 0, label: FACES[i], character: `avatar-${i + 1}`,
  last: 'Filed the March invoices', presence: { agent_id: `r${i}`, state, since: at - 60, home_chat_id: `h${i}`,
    detail: state === 'idle' || state === 'news' ? '' : 'Rotate the staging keys' },
}));
if (fixture === 'states') (studioSlot as any).residents = residents;
const miniSlot = { ...host(), cfg: { ...base.cfg, port: 8766, name: 'mini' }, status: 'offline', chats: [], info: null };
// Four computers, two of them with the long names real ones have (`'fleet'` only).
const fleet = fixture === 'fleet' ? ['Navi-MacBook-Pro', 'Windows-Render-PC'] : [];
const fleetSlots = Object.fromEntries(fleet.map((name, i) =>
  [name, { ...host(), cfg: { ...base.cfg, port: 8767 + i, name }, status: 'offline', chats: [], info: null }]));
const snapshot: any = bare ? empty() : studio();
// A running figure with no agent row behind it, which the project page says
// without naming an agent.
if (fixture === 'states') snapshot.agents = [];

const board = company({ you: fixture === 'member' ? 'bora' : 'ada', at, extra: fixture === 'long' ? 24 : 0, planning: fixture === 'planned' });
(window as any).__board = board;

const answer = async (key: string, type: string, data: any = {}) => {
  asked.push({ key, type, data });
  if (key === 'mini') throw new Error('That computer did not answer');
  if (type.startsWith('board.')) {
    if (fixture === 'old-board') throw new Error(`unknown type: ${type}`);
    return board.answer(type, data);
  }
  switch (type) {
    case 'chat.send':
      if ((window as any).__holdSends) await new Promise<void>((go) => heldSends.push(go));
      return { accepted: true, queued: false, client_id: data.client_id };
    case 'divan.snapshot': return snapshot;
    case 'account.list': return { accounts: base.accounts };
    case 'agent.list': return { agents: [{ id: 'hermes', name: 'hermes', label: 'Hermes', installed: true, scope: 'account' },
      { id: 'user:reviewer', name: 'reviewer', label: 'Reviewer', installed: true, scope: 'user', path: '/Users/x/.claude/agents/reviewer.md' }] };
    case 'agent.store': return { agents: [] };
    case 'ustabasi.list': return { available: !bare, tickets: bare ? [] : wall(), queue: { last_tick: at - 30 } };
    case 'ustabasi.run': return { available: true, reason: '', run: 'r-1', events: [], cursor: null, reset: true, live: false, caught_up: true, shots: [] };
    // What the queue sent and what a ticket came back with, as the daemon reads them back.
    case 'ustabasi.notifications': return { available: !bare, last: bare ? 0 : 3, items: bare || data.after >= 3 ? [] : [
      { id: 3, ticket: 41, ts: at - 600, kind: 'done', headline: '', body: 'Retries survive a restart now.',
        title: 'Webhook retry policy', status: 'done', project: 'Quire' }] };
    case 'ustabasi.report': return { id: data.id, title: '', status: '', verdict: 'pass',
      summary: 'Retries are written to the table before the first attempt, so a restart picks them up.',
      verdict_summary: 'Both criteria hold on a restarted worker.',
      files: [{ path: 'docs/retries.md', name: 'retries.md', size: 96, cut: false,
                text: '## Retry schedule\n\n| Attempt | Wait |\n|---|---|\n| 1 | 30 s |\n| 2 | 5 min |\n| 3 | 1 h |' }] };
    case 'pool.get': case 'pool.set':
      return { settings: { enabled: false, threshold: 0.9, thresholds: {}, use_overage: 'account', overage_by_account: {}, reserve: 0.05, order: {}, max_hops: 3 }, accounts: [] };
    case 'daemon.status':
      return { started_at: at - 1000, uptime_s: 1000, restarts: 0, pending: [], draining: null, last_restart: null, supervisor: { supervised: true, how: 'launchd', detail: null } };
    case 'update.status': return { repo: true, auto: false, behind: 2, ahead: 0, busy: false, checked_at: at - 60,
      local: { commit: 'a1b2c3d', subject: 'the running build' }, remote: { commit: 'e4f5a6b', subject: 'two newer commits' } };
    case 'tool.status': return { tools: [{ provider: 'claude', version: '1.2.3', path: '/usr/local/bin/claude',
      // As the daemon lists them (accounts.py LOGIN_METHODS): the token first,
      // the subscription asks for the address before it can start.
      login_methods: [{ id: 'token', needs_code: true }, { id: 'subscription', wants_email: true, needs_code: true }] }], npm: true };
    case 'screen.info': return { view: true, control: true, enabled: false, os: 'darwin', displays: [] };
    case 'account.create':
      return { id: 'new1', provider: data.provider, label: data.label, logged_in: false, detail: '', is_default: false };
    case 'account.login':
      // A key is settled inside the request: the daemon sends `account.login.done`
      // down the socket and only then answers. `window.__settled` plays that order.
      if ((window as any).__settled) {
        (window as any).__emit('account.login.done', { account_id: data.account_id, ok: true, detail: 'api key' });
        return { started: true, needs_code: false };
      }
      return { needs_code: true };
    case 'screen.enable': return { enabled: !!data.enabled };
    case 'daemon.restart': return { draining: true, pending: [{ chat_id: 'c2', busy: true, queued: 0 }] };
    case 'divan.card.get': {
      const card = snapshot.cards.find((c: any) => c.id === data.card_id) ?? null;
      if (!withRuns || data.card_id !== 'k1') return { card };
      return { card, usage: usageNow(), ticket: ticket({
        id: 41, title: 'Webhook retry policy', status: runEnded != null ? 'done' : 'running', escalation: '',
        notes: [], note_count: 0, verdict: null, last_event: null, created_at: at - 86400, updated_at: at - 60,
        started_at: at - 7200, round_started_at: at - 125 }) };
    }
    case 'divan.project.open': {
      // What a product is waiting on: a state or a line under one, then the list.
      const o = OPEN.find((x) => x.id === data.item_id);
      if (o && data.set) Object.assign(o, data.set);
      if (o && data.comment) o.comments.push({ at: Date.now() / 1000, who: data.who ?? 'you', text: data.comment });
      return { items: [], project_id: data.project_id, open_items: structuredClone(OPEN.filter((x) => x.project_id === data.project_id)) };
    }
    case 'host.git': return { repos: [] };
    default: return {};
  }
};

/** A computer paired from the page (`window.__fleet.getState().addHost`) talks
 *  through this instead of a network: it opens at once, never answers a request
 *  (those go through `answer` above), and `window.__emit` pushes the daemon's
 *  events down it — the restart narration, a sign-in prompt. */
const sockets: FakeSocket[] = [];
class FakeSocket {
  static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    sockets.push(this);
    setTimeout(() => { this.readyState = 1; this.onopen?.(); }, 0);
  }
  send() {}
  close() { this.readyState = 3; }
}
(window as any).WebSocket = FakeSocket;
(window as any).__fleet = useFleet;
// How loud the microphone is, for a test with no microphone: what the
// composers' waveform and glow follow (`lib/dictate.ts`, `hear`).
(window as any).__hear = hear;
(window as any).__emit = (event: string, data: object) => {
  for (const s of sockets) if (s.readyState === 1) s.onmessage?.({ data: JSON.stringify({ type: 'event', event, data }) });
};

useFleet.setState({
  hosts: { studio: studioSlot as any, mini: miniSlot as any, ...fleetSlots as any },
  order: ['studio', 'mini', ...fleet], focus: 'studio', ready: true, call: answer as any,
});
// Files are read from a computer over plain HTTP (`/files`, `fileUrl` in
// `lib/actions.ts`), and nothing listens on the made-up computers' ports: the
// refused connection of the tool pool's read (`lib/havuz.ts`) was logged as an
// error on every page that makes it. Answer it the way a computer without the
// file does.
const computers = new Set([studioSlot, miniSlot, ...Object.values(fleetSlots)]
  .map(({ cfg }: any) => `${cfg.host}:${cfg.port}`));
const realFetch = window.fetch.bind(window);
window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
  const url = new URL(input instanceof Request ? input.url : String(input), location.href);
  if (computers.has(url.host) && url.pathname === '/files') {
    return Promise.resolve(new Response('not found', { status: 404 }));
  }
  return realFetch(input, init);
};
useDivanStore.setState({
  snaps: {
    studio: answered(snapshot as any, at),
    mini: bare ? silent(null, 'connection refused') : silent(answered(mini() as any, at - 3 * 3600), 'connection refused'),
  },
});
const log = (list: any[]) => ({ items: list, seq: list.length, busy: false, pending: [], loading: false, error: null, truncated: false });
/** `'states'`: a turn that ended and reported what it used, and one that
 *  ended without a figure, which is what a chat's tile says each with. */
const finished = () => [...items().filter((it) => it.kind !== 'error' && it.kind !== 'turn'),
  { kind: 'turn', id: 'i9', ts: at - 90, costUsd: 0.41, durationMs: 41000, numTurns: 3, stopReason: null,
    usage: { input_tokens: 800, output_tokens: 1240 } }];
const unfigured = () => [
  { kind: 'user', id: 'n1', ts: at - 260, text: 'Write the release notes.', attachments: [], queued: false },
  { kind: 'assistant', id: 'n2', ts: at - 250, segment: 0, text: 'They are in NOTES.md.', done: true },
  { kind: 'turn', id: 'n3', ts: at - 240, costUsd: null, durationMs: null, usage: {}, numTurns: 1, stopReason: null },
];
if (!bare) {
  useLogs.setState({
    logs: (fixture === 'states'
      ? { 'studio/c1': log(finished()), 'studio/c4': log(unfigured()) }
      : { 'studio/c1': { ...log(items()), seq: 8 } }) as any,
  });
}

createRoot(document.getElementById('root')!).render(
  <StrictMode><Fallback><App /></Fallback></StrictMode>,
);
