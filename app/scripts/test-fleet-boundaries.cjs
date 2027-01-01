/** Multi-computer boundaries: unfiled board cards, host-scoped ticket chips,
 *  general error wording, per-host bounded language packs, limit parsing and
 *  endpoint proof checks before sending a device token.
 *
 *  Run: node scripts/test-fleet-boundaries.cjs
 */
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { transform } = require('sucrase');
const { R } = require('./render-chat.cjs');
const M = require('./test-handover-machine.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;

const D = require(path.join(root, 'src/divan.ts'));
const W = require(path.join(root, 'src/waiting.ts'));
const C = require(path.join(root, 'src/card.ts'));
const F = require(path.join(root, 'src/filed.ts'));
const { filedStatus } = require(path.join(root, 'src/task-row.ts'));
const I18N = require(path.join(root, 'src/i18n.ts'));
const L = require(path.join(root, 'src/lang.ts'));
const { chatLimits } = require(path.join(root, 'src/model-settings.ts'));
const { Conversation } = require(path.join(root, 'app/chat/[id].tsx'));

const checks = [];
const check = (name, ok, detail) => checks.push([ok ? name : `${name} — ${JSON.stringify(detail)}`, !!ok]);
const flush = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); };

function wsSandbox() {
  let now = 1_000_000, next = 1;
  const pending = new Map();
  const add = (f, ms, every) => { const id = next++; pending.set(id, { at: now + ms, f, every }); return id; };
  const advance = async (ms) => {
    const until = now + ms;
    for (;;) {
      const due = [...pending.entries()].filter(([, t]) => t.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      const [id, t] = due;
      now = t.at;
      if (t.every) t.at += t.every; else pending.delete(id);
      t.f();
      await flush();
    }
    now = until;
    await flush();
  };
  const sockets = [];
  const fetches = [];
  const lan = { answer: () => Promise.reject(new Error('no proof')) };
  class FakeSocket {
    static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
    constructor(url) { this.url = url; this.readyState = 0; this.sent = []; this.closed = false; sockets.push(this); }
    send(raw) { this.sent.push(JSON.parse(raw)); }
    close() { this.closed = true; this.readyState = 3; }
    open() { this.readyState = 1; this.onopen?.(); }
    drop(code = 1006) { this.readyState = 3; this.onclose?.({ code }); }
    failHandshake() { this.onerror?.(); }
    reply(id, data = {}) { this.onmessage?.({ data: JSON.stringify({ id, type: 'ok', data }) }); }
  }
  const RealDate = Date;
  const FakeDate = class extends RealDate { static now() { return now; } };
  const ctx = vm.createContext({
    setTimeout: (f, ms = 0) => add(f, ms, 0),
    setInterval: (f, ms) => add(f, ms, ms),
    clearTimeout: (id) => { pending.delete(id); },
    clearInterval: (id) => { pending.delete(id); },
    WebSocket: FakeSocket, Date: FakeDate, console: { warn() {}, log() {}, error() {} },
    encodeURIComponent, JSON, Math, Map, Set, Promise, Error,
    fetch: (url) => { fetches.push(url); return lan.answer(url); },
  });
  const file = path.join(root, 'src/ws.ts');
  const js = transform(fs.readFileSync(file, 'utf8'), { transforms: ['typescript', 'imports'], filePath: file }).code;
  const mod = { exports: {} };
  const req = (name) => require(name.startsWith('.') ? path.join(root, 'src', name + '.ts') : name);
  vm.runInContext(`(function (exports, require, module) {${js}\n})`, ctx)(mod.exports, req, mod);
  return {
    sockets, fetches, lan, advance,
    RacClient: mod.exports.RacClient,
    callOnce: mod.exports.callOnce,
    rememberDevice: mod.exports.rememberDevice,
  };
}

const sha = (x) => crypto.createHash('sha256').update(x).digest('hex');
const proofFor = (tok) => (url) => {
  const nonce = new URL(url).searchParams.get('nonce');
  return Promise.resolve({ ok: true, json: async () => ({ proof: sha(`${sha(tok)}:${nonce}`) }) });
};

async function main() {
  await M.ready;
  const now = Math.floor(Date.now() / 1000);

  // 1. Unfiled board cards and hidden projects in merge, waiting and card lookup.
  {
    const rawSnap = {
      machine: 'studio', os: 'Darwin', at: now - 5,
      projects: [
        { id: 'p-vis', name: 'Quire', slug: 'quire', summary: '', repos: ['/r/quire'], sort: 0, archived: false,
          created_at: 0, updated_at: now, branches: [], counts: {}, running: 0, waiting: 0, summary_line: '' },
        { id: 'p-hid', name: 'Scratch', slug: 'scratch', summary: '', repos: [], sort: 1, archived: false, hidden: true,
          created_at: 0, updated_at: now, branches: [], counts: {}, running: 0, waiting: 0, summary_line: '' },
      ],
      cards: [],
      unfiled: [
        { id: 'u-ask', project_id: '', branch_id: '', branch: 'engineering', column: 'in_progress', position: 0,
          title: 'Rotate staging certificate', summary: '', executor: 'coding_agent', machine: 'studio',
          repo: '/srv/quire-ops', ustabasi_id: 51, agent_status: 'asking', agent_status_at: now - 60,
          agent_detail: 'Rotate now, or wait until midnight?', created_at: now - 120, updated_at: now - 60, moved_at: now - 90 },
        { id: 'u-fail', project_id: '', branch_id: '', branch: 'engineering', column: 'in_progress', position: 1,
          title: 'Sync DNS', summary: '', executor: 'coding_agent', machine: 'studio',
          repo: '/srv/quire-ops', ustabasi_id: 52, agent_status: 'failed', agent_status_at: now - 30,
          agent_detail: 'Timed out.', created_at: now - 100, updated_at: now - 30, moved_at: now - 80 },
      ],
      agents: [], quota: null, activity: {}, queue: {},
    };
    const hostState = D.answered(rawSnap, now);
    const view = D.merge([{ id: 'h1', name: 'studio', state: hostState }], now);
    const waitingItems = W.items(view);
    check('divan: unfiled cards stay in the snapshot, skip hidden projects and count toward needsYou and stuck',
      view.projects.length === 1 && view.projects[0].name === 'Quire'
      && view.unfiled.length === 2 && view.totals.needsYou === 2 && view.totals.stuck === 1,
      { projects: view.projects.map((p) => p.name), unfiled: view.unfiled.length, totals: view.totals });
    check('divan: waiting.items and card lookups include unfiled cards',
      waitingItems.length === 2 && waitingItems[0].project === 'quire-ops'
      && C.find(view, 'u-ask', 'h1')?.title === 'Rotate staging certificate'
      && C.cardForTicket(view, 51, 'h1')?.id === 'u-ask',
      { waiting: waitingItems.map((i) => [i.card.id, i.project]), found: C.find(view, 'u-ask', 'h1')?.id });
  }

  // 2. Host-scoped ticket lookup across filedLabel, ticketRoute, filedStatus and Conversation.
  {
    const cards = [
      { id: 'c-h1', host: 'h1', ustabasi_id: 41, column: 'in_progress' },
      { id: 'c-h2', host: 'h2', ustabasi_id: 41, column: 'done' },
      { id: 'c-only-h2', host: 'h2', ustabasi_id: 88, column: 'in_progress' },
    ];
    const snap = { available: true, tickets: [{ id: 88, status: 'cancelled' }], queue: {} };
    check('filed: ticketRoute, filedLabel and filedStatus match only cards on the chat computer',
      F.ticketRoute(cards, 41, 'h1') === '/card/c-h1?host=h1&from=chat'
      && F.ticketRoute(cards, 88, 'h1') === '/ticket/88?from=chat'
      && F.filedLabel(41, cards, snap, I18N.t, 'h1') === 'In Progress'
      && F.filedLabel(88, cards, snap, I18N.t, 'h1') === 'cancelled'
      && filedStatus(88, cards, { available: true, tickets: [{ id: 88, status: 'done' }], queue: {} }, 'h1').state === 'done',
      { r41: F.ticketRoute(cards, 41, 'h1'), r88: F.ticketRoute(cards, 88, 'h1'), l41: F.filedLabel(41, cards, snap, I18N.t, 'h1'), l88: F.filedLabel(88, cards, snap, I18N.t, 'h1') });

    M.stand({});
    const h1Snap = {
      machine: 'studio', os: 'Darwin', at: now,
      projects: [{ id: 'quire-id', name: 'Quire', slug: 'quire', summary: '', repos: ['/r/quire'], sort: 0, archived: false,
                   created_at: 0, updated_at: now, branches: [], counts: { in_progress: 1 }, running: 1, waiting: 0, summary_line: '' }],
      cards: [{ id: 'k1', project_id: 'quire-id', branch_id: 'e', branch: 'engineering', column: 'in_progress', position: 0,
                title: 'Webhook retry policy', summary: '', executor: 'coding_agent', machine: 'studio', repo: '/r/quire',
                ustabasi_id: 41, agent_status: 'running', agent_status_at: now, agent_detail: '',
                created_at: now, updated_at: now, moved_at: now }],
      agents: [], quota: null, activity: {}, queue: {},
    };
    const otherSnap = {
      machine: 'mini', os: 'Darwin', at: now,
      projects: [{ id: 'p-mini', name: 'Quire', slug: 'quire', summary: '', repos: [], sort: 0, archived: false,
                   created_at: 0, updated_at: now, branches: [], counts: {}, running: 0, waiting: 0, summary_line: '' }],
      cards: [{ id: 'other-41', project_id: 'p-mini', branch_id: 'e', branch: 'engineering', column: 'done', position: 0,
                title: 'Other computer ticket 41', summary: '', executor: 'coding_agent', machine: 'mini', repo: null,
                ustabasi_id: 41, agent_status: null, agent_status_at: null, agent_detail: '',
                created_at: now, updated_at: now, moved_at: now }],
      agents: [], quota: null, activity: {}, queue: {},
    };
    R.store.set({
      hosts: [{ id: 'h-mini', name: 'mini' }, { id: 'h1', name: 'studio' }],
      divan: {
        'h-mini': { snapshot: otherSnap, at: now, reachable: true, error: null, old: false },
        h1: { snapshot: h1Snap, at: now, reachable: true, error: null, old: false },
      },
      ustabasi: { available: true, tickets: [{ id: 41, status: 'running' }], queue: {} },
    });
    R.words.real();
    const page = R.render('dark', h(Conversation, { id: 'c1' }));
    R.words.keys();
    R.store.reset();
    check('chat: ticket chip reads the card on the chat computer even when an earlier host shares the ticket number',
      page.includes('In Progress: Webhook retry policy') && !page.includes('Other computer ticket 41'),
      page.match(/.{0,120}Webhook retry policy.{0,120}/)?.[0] ?? page.slice(0, 300));
  }

  // 3. General busy and cleanup_failed error strings preserve daemon details and use general copy.
  {
    L.resetPacks({});
    I18N.setLangPref('en');
    const enBusy = I18N.errText('busy', 'A voice turn is already running.');
    const enCleanup = I18N.errText('cleanup_failed', 'Worktree still has untracked files.');
    const enBusyBare = I18N.errText('busy');
    const enCleanupBare = I18N.errText('cleanup_failed');
    L.resetPacks({ tr: { 'app/i18n': { strings: { errBusy: 'XX-Busy', errCleanupFailed: 'XX-Clean' } } } });
    I18N.setLangPref('tr');
    const trBusy = I18N.errText('busy', 'A voice turn is already running.');
    const trCleanup = I18N.errText('cleanup_failed', 'Worktree still has untracked files.');
    I18N.setLangPref('en');
    L.resetPacks({});
    check('i18n: busy and cleanup_failed keep daemon details in English and use general strings',
      enBusy === 'A voice turn is already running.'
      && enCleanup === 'Worktree still has untracked files.'
      && !/account/i.test(enBusyBare) && !/account/i.test(enCleanupBare)
      && trBusy === 'XX-Busy' && trCleanup === 'XX-Clean',
      { enBusy, enCleanup, enBusyBare, enCleanupBare, trBusy, trCleanup });
  }

  // 4. Per-host language packs, bounds, safe regex checks and single-line waiting answers.
  {
    L.resetPacks({});
    L.setPacks('tr', {
      'app/call': { greeting: 'From-H1' },
      'app/unknown': { x: 'ignored' },
      'app/i18n': { strings: { ok: 'Short', huge: 'x'.repeat(5000) } },
      'app/waiting': { yes: 'Approve-H1', yes_no: 'release$' },
    }, 'h1');
    L.setPacks('tr', {
      'app/call': { greeting: 'From-H2' },
      'app/waiting': { yes: 'Line1\nLine2', yes_no: 'release$' },
    }, 'h2');

    L.setPackHost('h1');
    const h1Call = L.pack('tr', 'app/call')?.greeting;
    const h1Unknown = L.pack('tr', 'app/unknown');
    const h1Strings = L.pack('tr', 'app/i18n')?.strings;
    L.setPackHost('h2');
    const h2Call = L.pack('tr', 'app/call')?.greeting;

    const ansH1 = W.answers('Ship the release?', 'h1');
    const ansH2Multiline = W.answers('Ship the release?', 'h2');
    L.setPacks('tr', {
      'app/waiting': { yes: 'y'.repeat(49), yes_no: 'release$' },
    }, 'h3');
    const ansH3Long = W.answers('Ship the release?', 'h3');

    L.forgetPacks('h1');
    L.setPackHost('h1');
    const h1AfterForget = L.pack('tr', 'app/call');
    L.setPackHost('h2');
    const h2StillThere = L.pack('tr', 'app/call')?.greeting;

    const safeRe = L.packRegex('\\bswitch\\b', 'i');
    const nestedRe = L.packRegex('(a+)+$', '');
    const altQuantRe = L.packRegex('(a|aa)+$', '');
    const backrefRe = L.packRegex('(a+)\\1+$', '');

    // Persistent storage across a restart keeps per-host isolation after forgetPacks.
    let persisted = null;
    const disk = { read: async () => persisted, write: (raw) => { persisted = raw; } };
    L.resetPacks({});
    await L.keepPacksIn(disk);
    L.setPacks('tr', { 'app/call': { greeting: 'Disk-H1' } }, 'h1');
    L.setPacks('tr', { 'app/call': { greeting: 'Disk-H2' } }, 'h2');
    L.forgetPacks('h1');
    L.resetPacks({});
    await L.keepPacksIn(disk);
    const diskH1AfterRestart = L.pack('tr', 'app/call', 'h1');
    const diskH2AfterRestart = L.pack('tr', 'app/call', 'h2')?.greeting;
    await L.keepPacksIn({ read: async () => null, write() {} });

    L.resetPacks({});
    check('lang: packs are isolated per host, bounded by name and size, and forgotten across restarts',
      h1Call === 'From-H1' && !h1Unknown && h1Strings?.ok === 'Short' && h1Strings?.huge === undefined
      && h2Call === 'From-H2' && !h1AfterForget && h2StillThere === 'From-H2'
      && !diskH1AfterRestart && diskH2AfterRestart === 'Disk-H2',
      { h1Call, h1Unknown, h1Strings, h2Call, h1AfterForget, h2StillThere, diskH1AfterRestart, diskH2AfterRestart });
    check('lang & waiting: packRegex refuses backtracking patterns and waiting.answers bounds pills per host',
      safeRe instanceof RegExp && nestedRe === null && altQuantRe === null && backrefRe === null
      && JSON.stringify(ansH1) === JSON.stringify(['Approve-H1'])
      && ansH2Multiline.length === 0 && ansH3Long.length === 0,
      { safe: !!safeRe, nestedRe, altQuantRe, backrefRe, ansH1, ansH2Multiline, ansH3Long });
  }

  // 5. chatLimits accepts comma decimals and throws on invalid non-empty numbers.
  {
    const comma = chatLimits('claude', '3', '2,50');
    const dollarComma = chatLimits('claude', '4', '$1,25');
    const badInputs = [
      ['claude', '3', '.'],
      ['claude', '3', ','],
      ['claude', '3', '0'],
      ['claude', '3', '-2'],
      ['claude', '3', 'abc'],
      ['claude', '0', '2.5'],
      ['claude', '1.5', '2.5'],
      ['claude', 'abc', ''],
    ];
    const allThrow = badInputs.every(([p, t, b]) => {
      try { chatLimits(p, t, b); return false; } catch { return true; }
    });
    check('model-settings: chatLimits parses comma decimals and rejects invalid limit strings',
      comma.max_turns === 3 && comma.max_budget_usd === 2.5
      && dollarComma.max_turns === 4 && dollarComma.max_budget_usd === 1.25
      && allThrow,
      { comma, dollarComma, allThrow });
  }

  // 6. ws.ts verifies /lan/proof before sending a token to private LAN or paired device addresses.
  {
    // Private LAN address without a registered deviceId: refused without opening a socket.
    const s1 = wsSandbox();
    const c1 = new s1.RacClient();
    c1.connect('192.168.1.50', 8790, 'tok-lan');
    await flush();
    const noIdBlocked = s1.sockets.length === 0;

    // Private LAN address with wrong proof: refused without sending tok-lan.
    const s2 = wsSandbox();
    s2.rememberDevice('tok-lan', 'dev-lan');
    s2.lan.answer = proofFor('wrong-tok');
    const c2 = new s2.RacClient();
    c2.connect('192.168.1.50', 8790, 'tok-lan');
    await flush();
    const badProofBlocked = s2.fetches.length === 1 && s2.sockets.length === 0;

    // Private LAN address with valid proof: socket opens after proof.
    s2.lan.answer = proofFor('tok-lan');
    c2.poke(null);
    await flush();
    const goodLanOpened = s2.sockets.length === 1 && s2.sockets[0].url.startsWith('ws://192.168.1.50:8790/ws?token=tok-lan');
    c2.disconnect();

    // Paired tailnet address with a registered deviceId: requires proof before opening socket.
    const s3 = wsSandbox();
    s3.rememberDevice('tok-peer', 'dev-peer');
    s3.lan.answer = proofFor('other-daemon');
    const c3 = new s3.RacClient();
    c3.connect('100.64.0.9', 8803, 'tok-peer');
    await flush();
    const peerBlockedOnMismatch = s3.fetches.length === 1
      && s3.fetches[0].startsWith('http://100.64.0.9:8803/lan/proof?device=dev-peer&nonce=')
      && s3.sockets.length === 0;
    s3.lan.answer = proofFor('tok-peer');
    c3.poke(null);
    await flush();
    const peerOpenedOnMatch = s3.sockets.length === 1 && s3.sockets[0].url.startsWith('ws://100.64.0.9:8803/ws?token=tok-peer');
    c3.disconnect();

    // callOnce applies the same proof check before opening its one-shot socket.
    const s4 = wsSandbox();
    s4.rememberDevice('tok-once', 'dev-once');
    s4.lan.answer = proofFor('wrong-once');
    let onceRejected = false;
    try { await s4.callOnce('100.64.0.9', 8803, 'tok-once', 'divan.snapshot'); }
    catch { onceRejected = true; }
    const onceSkippedSocket = onceRejected && s4.sockets.length === 0;

    s4.lan.answer = proofFor('tok-once');
    const onceProm = s4.callOnce('100.64.0.9', 8803, 'tok-once', 'divan.snapshot');
    await flush();
    s4.sockets[0].open();
    await flush();
    s4.sockets[0].reply(s4.sockets[0].sent[0].id, { ok: 1 });
    const onceGot = await onceProm;

    check('ws: RacClient and callOnce verify /lan/proof before sending a token to private LAN or paired device addresses',
      noIdBlocked && badProofBlocked && goodLanOpened
      && peerBlockedOnMismatch && peerOpenedOnMatch
      && onceSkippedSocket && onceGot?.ok === 1,
      { noIdBlocked, badProofBlocked, goodLanOpened, peerBlockedOnMismatch, peerOpenedOnMatch, onceSkippedSocket, onceGot });

    // Primary private LAN target whose WebSocket handshake fails after /lan/proof
    // backs off via scheduleRetry() instead of re-dialling in a tight loop.
    const s5 = wsSandbox();
    s5.rememberDevice('tok-lan-primary', 'dev-lan-primary');
    s5.lan.answer = proofFor('tok-lan-primary');
    const c5 = new s5.RacClient();
    c5.connect('192.168.1.77', 8790, 'tok-lan-primary');
    await flush();
    s5.sockets[0].failHandshake();
    await flush();
    const backedOff = s5.sockets.length === 1 && s5.fetches.length === 1 && c5.status === 'offline';
    await s5.advance(249);
    const stillWaiting = s5.sockets.length === 1 && s5.fetches.length === 1;
    await s5.advance(2);
    const retriedAfterBackoff = s5.fetches.length === 2 && s5.sockets.length === 2;
    c5.disconnect();
    check('ws: a primary private LAN target backs off with scheduleRetry when its WebSocket handshake fails',
      backedOff && stillWaiting && retriedAfterBackoff,
      { backedOff, stillWaiting, retriedAfterBackoff, fetches: s5.fetches.length, sockets: s5.sockets.length });

    // Older tailnet pairing without an initial deviceId picks up rememberDevice()
    // learned from hello and verifies /lan/proof on reconnect.
    const s6 = wsSandbox();
    const c6 = new s6.RacClient();
    c6.connect('100.64.0.12', 8803, 'tok-legacy');
    await flush();
    const initialDialWithoutId = s6.fetches.length === 0 && s6.sockets.length === 1;
    s6.sockets[0].open();
    await flush();
    s6.rememberDevice('tok-legacy', 'dev-learned');
    s6.lan.answer = proofFor('other-service');
    s6.sockets[0].drop(1006);
    await s6.advance(260);
    const reconnectCheckedAndRefused = s6.fetches.length === 1
      && s6.fetches[0].startsWith('http://100.64.0.12:8803/lan/proof?device=dev-learned&nonce=')
      && s6.sockets.length === 1;
    s6.lan.answer = proofFor('tok-legacy');
    await s6.advance(510);
    const reconnectOpenedOnceVerified = s6.fetches.length === 2
      && s6.sockets.length === 2
      && s6.sockets[1].url.startsWith('ws://100.64.0.12:8803/ws?token=tok-legacy');
    c6.disconnect();
    check('ws: a tailnet connection that learns its deviceId after connect verifies /lan/proof on reconnect',
      initialDialWithoutId && reconnectCheckedAndRefused && reconnectOpenedOnceVerified,
      { initialDialWithoutId, reconnectCheckedAndRefused, reconnectOpenedOnceVerified });
  }
}

main().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) {
    console.log(`${ok ? '  ok  ' : '  FAIL'}  ${name}`);
    if (!ok) failed++;
  }
  console.log(failed ? `${failed} of ${checks.length} failed` : `all ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
}).catch((e) => { console.error(e); process.exit(1); });
