/** Two paired computers behind a pretend socket, for a cold load of the panel.
 *
 *  The walk's harness (`walk-harness.tsx`) fills the stores before the panel is
 *  drawn, so every page there opens with its data already in hand. A refresh
 *  is not like that: the panel boots with nothing but the pairing in storage,
 *  dials each computer, greets it, and the chat list, the roster, the limits,
 *  the board's snapshot and the sign-ins come back one by one, each in a frame
 *  of its own. This plays a daemon doing that, on the wire the panel speaks
 *  (`lib/ws.ts`), so that what `test-load-steady-ui.mjs` measures is the
 *  panel's own way in, request by request.
 *
 *  `studio` answers every request after the delay `LATE` gives its type —
 *  spread out on purpose, so that a region drawn before its data and then
 *  redrawn is a frame the browser can see. `mini` is paired and switched off:
 *  its socket closes before it opens, every time it is dialled.
 *
 *  Imported before `src/main.tsx` (see `load-harness.tsx`): the socket and the
 *  storage have to be in place before the panel's modules read them.
 */
import { chat, host, NOW } from './panel-fixture.js';
import { studio } from './divan-fixture.js';

const STUDIO = { host: '127.0.0.1', port: 8765, token: 's'.repeat(32), name: 'studio' };
const MINI = { host: '127.0.0.1', port: 8766, token: 'm'.repeat(32), name: 'mini' };
export const STUDIO_KEY = `${STUDIO.host}:${STUDIO.port}`;

/** A third computer, in the studio's directory and reached through it, when a
 *  check asks for one by setting `load.far` (`test-load-remembered-ui.mjs`):
 *  the steady load keeps its two. It answers with chats and an agent of its
 *  own, so a list drawn from the studio's is told apart from its own. */
const FAR = localStorage.getItem('load.far') === '1';
let failResidents = Number(localStorage.getItem('load.failResidents') || '0');
const FAR_PEER = { id: 'far', name: 'far.local', host: '10.0.0.9', port: 8765, addr: '10.0.0.9:8765' };

/** What a person who has used the panel has kept in this browser: the two
 *  pairings, and the panes they left open. Nothing the computers say is kept,
 *  so everything else arrives over the socket. */
if (!localStorage.getItem('rac.hosts')) {
  localStorage.setItem('rac.hosts', JSON.stringify([STUDIO, MINI]));
  localStorage.setItem('rac.panes', JSON.stringify({ root: {
    kind: 'split', dir: 'row', sizes: [0.5, 0.5], kids: [
      { kind: 'pane', host: STUDIO_KEY, chat: 'c1' }, { kind: 'pane', host: STUDIO_KEY, chat: 'c2' }],
  }, max: null }));
}

/** How long the studio takes over each request, in ms. The order is the
 *  order a real one tends to answer in: the greeting and the lists at once,
 *  the roster and the limits a little later, the board's snapshot later still
 *  (it reads every product), and the sign-ins last (they shell out to the CLIs). */
const LATE: Record<string, number> = {
  hello: 40, 'lang.get': 30, 'brand.get': 30, 'fleet.list': 60,
  'chat.list': 120, 'host.projects': 90, 'host.info': 160, 'chat.get': 260,
  'resident.list': 320, 'agent.looks': 380, 'limits.get': 450,
  'ustabasi.notifications': 520, 'divan.snapshot': 640, 'account.list': 1100, files: 200,
};
const OPEN_MS = 80;

const at = Date.now() / 1000;
const base = host();
const info = { ...base.info, name: 'studio', owner_name: 'Ada' };
const chats = [
  chat({ project_id: 'p-quire', updated_at: at - 60, account_id: 'default-claude' }),
  chat({ id: 'c2', title: 'Safari login', status: 'running', updated_at: at - 120 }),
  // Waiting to be allowed something: the Chats place's light on the top line,
  // and a window of its own in the corner.
  chat({ id: 'c3', title: 'Invoice PDF', status: 'awaiting_approval', updated_at: at - 180 }),
  ...Array.from({ length: 9 }, (_, i) => chat({ id: `c${i + 4}`, title: `Older thread ${i + 1}`,
    updated_at: at - 3600 * (i + 1), last_preview: 'Done.' })),
];
const residents = [
  { agent_id: 'hermes', home_chat_id: 'h1', provider: 'claude', account_id: null, proactivity: 'normal',
    quiet_hours: null, paused: false, routines: 2, label: 'Hermes', character: 'avatar-1',
    last: 'Filed the March invoices', presence: { agent_id: 'hermes', state: 'working', since: at - 60,
      home_chat_id: 'h1', detail: 'Rotate the staging keys' } },
  { agent_id: 'iris', home_chat_id: 'h2', provider: 'claude', account_id: null, proactivity: 'low',
    quiet_hours: null, paused: false, routines: 1, label: 'Iris', character: 'avatar-2',
    last: 'Nothing new on the board', presence: { agent_id: 'iris', state: 'idle', since: at - 600,
      home_chat_id: 'h2', detail: '' } },
];

const farInfo = { ...base.info, name: 'far', owner_name: 'Ada' };
const farChats = Array.from({ length: 4 }, (_, i) => chat({ id: `f${i + 1}`, title: `Far thread ${i + 1}`,
  updated_at: at - 600 * (i + 1), last_preview: 'Done.' }));
const farResidents = [{ ...residents[0], home_chat_id: 'fh1', label: 'Hermes on far' }];

/** A conversation long enough to scroll: what a chat that has been used for a
 *  while reads back as, oldest first. */
function history(id: string) {
  const events: any[] = [];
  let seq = 0;
  const ev = (event: string, data: object, ts: number) =>
    events.push({ event, chat_id: id, seq: ++seq, data, ts });
  for (let i = 0; i < 6; i++) {
    const ts = at - 3000 + i * 400;
    ev('message.user', { text: `Step ${i + 1}: look at the retry queue again and tell me what changed.` }, ts);
    ev('message.assistant', { segment: 0, text: 'I read the queue. Two jobs were retried twice, '
      + 'the third waits for its window. Nothing was lost; the table has every attempt in it.' }, ts + 20);
    ev('tool.use', { id: `${i}`, tool: 'Bash', input: { command: 'npm test' } }, ts + 30);
    ev('tool.result', { id: `${i}`, output: 'all good', is_error: false }, ts + 40);
    ev('turn.done', { cost_usd: 0.04, duration_ms: 12000, num_turns: 2 }, ts + 50);
  }
  return events;
}

function answer(type: string, data: any, far = false): any {
  if (far) {
    switch (type) {
      case 'hello': return { host: farInfo, catalog: base.catalog, device: { id: 'd2', name: 'panel' } };
      case 'host.info': return farInfo;
      case 'chat.list': return { chats: farChats, groups: [], agent_marks: {}, project_marks: {}, people: { names: [], me: null } };
      case 'resident.list': return { residents: farResidents };
      case 'fleet.list': return { peers: [] };
    }
  }
  switch (type) {
    case 'hello': return { host: info, catalog: base.catalog, device: { id: 'd1', name: 'panel' } };
    case 'lang.get': return { packs: {} };
    case 'brand.get': return { version: '', brand: {}, assets: {} };
    case 'fleet.list': return { peers: FAR ? [FAR_PEER] : [] };
    case 'chat.list': return { chats, groups: base.groups, agent_marks: {}, project_marks: {}, people: { names: [], me: null } };
    case 'host.projects': return { projects: base.projects };
    case 'host.info': return info;
    case 'resident.list': return { residents };
    case 'agent.looks': return { version: '', looks: [] };
    case 'limits.get': return { accounts: base.limits };
    case 'account.list': return { accounts: base.accounts };
    case 'divan.snapshot': return studio();
    case 'chat.get': return { events: data.since_seq ? [] : history(data.chat_id), more: false, truncated: false,
      busy: data.chat_id === 'c2', pending_approvals: [] };
    case 'ustabasi.notifications': return { available: true, last: 3, items: data.after >= 3 ? [] : [
      { id: 3, ticket: 41, ts: NOW - 600, kind: 'done', headline: '', body: 'Retries survive a restart now.',
        title: 'Webhook retry policy', status: 'done', project: 'Quire' }] };
    case 'agent.list': return { agents: [{ id: 'hermes', name: 'hermes', label: 'Hermes', installed: true, scope: 'account' }] };
    case 'routine.list': return { routines: [] };
    case 'ustabasi.list': return { available: true, tickets: [], queue: { last_tick: at - 30 } };
    case 'pool.get': return { settings: { enabled: false, threshold: 0.9, thresholds: {}, use_overage: 'account',
      overage_by_account: {}, reserve: 0.05, order: {}, max_hops: 3 }, accounts: [] };
    default: return {};
  }
}

/** Every request asked, by type, in the order asked: what the test prints
 *  when a page waits on something it was never answered. */
const asked: string[] = [];
(window as any).__asked = asked;

class FakeSocket {
  static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  private off: boolean;
  private far: boolean;
  constructor(public url: string) {
    this.off = url.includes(`:${MINI.port}/`);
    this.far = url.includes(`/peer/${FAR_PEER.id}/`);
    if (this.off) {
      setTimeout(() => { this.readyState = 3; this.onclose?.({ code: 1006, reason: '' }); }, 60);
      return;
    }
    setTimeout(() => { if (this.readyState === 0) { this.readyState = 1; this.onopen?.(); } }, OPEN_MS);
  }
  send(raw: string) {
    const { id, type, data } = JSON.parse(raw);
    asked.push(type);
    setTimeout(() => {
      if (this.readyState !== 1) return;
      if (type === 'resident.list' && !this.far && failResidents > 0) {
        failResidents -= 1;
        this.onmessage?.({ data: JSON.stringify({
          type: 'error', id, data: { message: 'bad parameter or other API misuse', code: null },
        }) });
        return;
      }
      this.onmessage?.({ data: JSON.stringify({ type: 'ok', id, data: answer(type, data ?? {}, this.far) }) });
    }, LATE[type] ?? 100);
  }
  close() { this.readyState = 3; }
}
(window as any).WebSocket = FakeSocket;

/** …and the files the panel reads over plain HTTP (`/files`, the tool pool's
 *  snapshot among them), answered the same way: the studio has a small pool,
 *  the switched-off one answers nothing. Without this they went to the real
 *  ports and the browser logged every refusal. */
const POOL = { generated_at: at - 3600, tools: [
  { id: 'figma', name: 'Figma', group: 'design', status: 'verified' },
  { id: 'ffmpeg', name: 'ffmpeg', group: 'media', status: 'installed' },
  { id: 'playwright', name: 'Playwright', group: 'testing', status: 'catalogued' },
] };
const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input instanceof Request ? input.url : input);
  if (url.startsWith(`http://${MINI.host}:${MINI.port}/`)) throw new TypeError('Failed to fetch');
  if (!url.startsWith(`http://${STUDIO_KEY}/`)) return realFetch(input, init);
  asked.push(`GET ${new URL(url).pathname}`);
  await new Promise((done) => setTimeout(done, LATE.files));
  return /havuz\.json/.test(decodeURIComponent(url))
    ? new Response(JSON.stringify(POOL), { status: 200, headers: { 'content-type': 'application/json' } })
    : new Response('', { status: 404 });
};
