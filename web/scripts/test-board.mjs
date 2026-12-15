#!/usr/bin/env node
/** The desktop board, Web12 W2 and Web13 W4.
 *
 *     cd web && npm test
 *
 *  Covered here: what a board says about itself (`src/lib/board.ts`), and that
 *  the page drawing it is the frame in both themes and stands up on a board
 *  with nothing on it, on one read off a machine that has gone quiet and on one
 *  whose machine refuses the connection. Pressing a card, answering the window
 *  it opens and dragging a card between columns are in `test-drive.mjs`, where
 *  there is a document to do them in.
 *
 *  The company board (`src/screens/Board.tsx`) is here too, for every judgement
 *  of its that needs no document; `test-board-ui.mjs` drives the page itself,
 *  and `test-board-peek-ui.mjs` an item opened over it.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'board');
const src = (p) => readFileSync(join(web, p), 'utf8');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) return;
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
function group(name) { console.log(`── ${name}`); }
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// ── build ───────────────────────────────────────────────────────────────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/lib/board.ts', 'src/screens/Plane.tsx', 'src/screens/Overview.tsx', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });

for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
      spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
    )));
}

// A picture is a URL to the bundler; to node it is a module that says which.
// The model pickers draw each tool's icon (components/ModelGroups.tsx).
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── a browser, as far as a static render needs one ──────────────────────────

const html = { dataset: {} };
const query = { matches: false, addEventListener() {}, removeEventListener() {} };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.document = {
  documentElement: html, hidden: false,
  addEventListener() {}, removeEventListener() {},
  getElementById: () => null, querySelectorAll: () => [],
};
globalThis.window = {
  matchMedia: () => query, addEventListener() {}, removeEventListener() {},
  location: { pathname: '/', search: '', hash: '' },
};
globalThis.matchMedia = globalThis.window.matchMedia;
globalThis.location = globalThis.window.location;

const load = (p) => import(pathToFileURL(join(out, p)).href);
const K = await load('src/lib/theme.js');
const D = await load('src/lib/divan.js');
const B = await load('src/lib/board.js');
const S = await load('src/lib/sessions.js');
const PlaneUI = await load('src/screens/Plane.js');
const OverviewUI = await load('src/screens/Overview.js');
const { createElement: h } = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const { boards } = await import(pathToFileURL(join(web, 'scripts', 'overview-fixture.js')).href);

const NOW = 1_790_600_000;
const BOARDS = boards(NOW);
const ago = (s) => (s == null ? '' : `${Math.round(s / 60)}m`);

function state(spec) {
  if (!spec.snap) return D.silent(null, spec.error ?? 'not connected', !!spec.old);
  const was = D.answered(spec.snap, NOW - (spec.age ?? 0));
  return spec.error ? D.silent(was, spec.error) : was;
}
const view = (name) => D.merge(
  BOARDS[name].map((s) => ({ key: s.key, name: s.name, state: state(s) })), NOW);
const productOf = (name, key) => view(name).projects.find((p) => p.key === key) ?? null;

function styles(markup) {
  return [...markup.matchAll(/style="([^"]*)"/g)].map((m) => {
    const decl = {};
    for (const pair of m[1].replace(/&quot;/g, '"').split(';')) {
      const cut = pair.indexOf(':');
      if (cut > 0) decl[pair.slice(0, cut).trim()] = pair.slice(cut + 1).trim();
    }
    return decl;
  });
}
const anyStyle = (markup, pred) => styles(markup).some(pred);
const countStyles = (markup, pred) => styles(markup).filter(pred).length;
const COLOUR = /#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|oklch\([^)]*\)|hsla?\([^)]*\)/g;
const v = (n) => `var(--dv-${n})`;
const OWN = new Set([K.ON_COLOUR,
                     ...Object.values(K.EXECUTORS).map((e) => e.fill).filter(Boolean),
                     ...Object.values(K.MEDIA)]);

const PLANE = 'http://thinkpad:8090/skola/projects/p1/issues/';
const plane = (url) => renderToStaticMarkup(h(PlaneUI.PlaneBoard, { url }));

// ── 1 · what the board says ────────────────────────────────────────────────

group('the four columns, and what is in them');
{
  const quire = productOf('busy', 'quire');
  const cols = B.columns(quire, NOW, ago);
  ok('the columns are the four the handover names, with review folded into In Progress',
    eq(cols.map((c) => c.label), ['Ice Box', 'Queued', 'In Progress', 'Done'])
    && eq(cols.map((c) => c.sub), ['someday', 'top = next', 'drop here = start', 'this month']));
  ok('…each holding the cards the machines put in it, however many machines',
    eq(cols.map((c) => c.tickets.map((t) => t.card.id)), [['k3'], [], ['m1', 'k2', 'k1'], []]),
    JSON.stringify(cols.map((c) => c.tickets.map((t) => t.card.id))));
  ok('Done counts this month’s cards, never an all-time total over them',
    cols[3].count === 0 && quire.counts.done === 3);
  const by = Object.fromEntries(cols.flatMap((c) => c.tickets).map((t) => [t.card.id, t]));
  ok('the status word is the real one, and only the asking or stuck card carries a sentence',
    eq([by.k2.status, by.m1.status], [{ kind: 'ask', word: 'asking' }, { kind: 'stuck', word: 'stuck' }])
    && by.k2.line.length > 0 && by.k3.status === null && by.k3.line === '');
  const dropped = B.columns(quire, NOW, ago, { k3: 'queued' });
  ok('a card that was dropped is in the column it was dropped in, until the machine agrees',
    eq(dropped.map((c) => c.tickets.map((t) => t.card.id)), [[], ['k3'], ['m1', 'k2', 'k1'], []])
    && eq(B.settled({ k3: 'queued' }, quire.cards), { k3: 'queued' })
    && eq(B.settled({ k3: 'ice_box' }, quire.cards), {}));
  ok('and a column never offers to take the card it already holds',
    B.takes('queued', 'ice_box') === true && B.takes('ice_box', 'ice_box') === false
    && B.takes('ice_box', null) === false);
}

group('a card dragged in front of the queue says so');
{
  const one = (patch) => ({
    id: 'k9', project_id: 'p1', branch: 'engineering', column: 'in_progress', position: 0,
    title: 'Klinik hesabi', summary: '', executor: 'coding_agent', machine: 'studio',
    repo: null, ustabasi_id: 71, agent_status: 'queued', agent_status_at: NOW - 60,
    agent_detail: '', created_at: NOW - 900, updated_at: NOW - 60, moved_at: NOW - 60,
    host: 'studio', hostName: 'studio', projectKey: 'quire', stale: false, ...patch,
  });
  const ago = (s) => `${Math.round(s / 60)}m`;
  ok('a ticket the queue has not started yet, put in In Progress, says it is next',
    B.cardMark(one({}), NOW, ago)?.label === 'Next up',
    JSON.stringify(B.cardMark(one({}), NOW, ago)));
  ok('…and the moment a worker picks it up it says what it is doing instead',
    B.cardMark(one({ agent_status: 'running' }), NOW, ago)?.label.startsWith('Running'));
  ok('…while a card in Queued still carries no mark at all',
    B.cardMark(one({ column: 'queued' }), NOW, ago) === null);
  ok('…and one with no ticket behind it is not the queue’s to talk about',
    B.cardMark(one({ ustabasi_id: null }), NOW, ago) === null);
}

group('a card pressed on the board takes a window');
{
  const live = S.sessions(view('busy'));
  const four = [...live, { ...live[0], id: 'studio:k9' }];
  const last = four[3];
  const raised = S.arrange(four, { minimised: [], closed: {}, raised: [last.id] });

  ok('a question past the two the desktop opens by itself has no window until it is asked for',
    !S.arrange(four).panels.some((p) => p.id === last.id) && raised.panels[0].id === last.id,
    `${S.arrange(four).panels.map((p) => p.id).join(', ')} → ${raised.panels.map((p) => p.id).join(', ')}`);

  S.useDock.setState({ minimised: [], closed: {}, raised: [] });
  S.useDock.getState().close(last.id, S.at(last));
  const shut = S.arrange(four, S.useDock.getState());
  S.useDock.getState().raise(last.id);
  const back = S.arrange(four, S.useDock.getState());
  ok('…and one that was closed opens again when it is, rather than staying dealt with',
    !shut.live.some((s) => s.id === last.id) && back.panels[0].id === last.id,
    `${shut.live.length} live while closed · ${back.panels.map((p) => p.id).join(', ')}`);
}

// ── 4 · every state of a board ─────────────────────────────────────────────

group('the board is Plane, and the page around it stands up on every board');
{
  const broken = [];
  let count = 0;
  for (const name of Object.keys(BOARDS)) {
    for (const scheme of ['dark', 'light']) {
      K.setThemeChoice(scheme);
      const fleet = view(name);
      try {
        renderToStaticMarkup(h(OverviewUI.Overview, {
          view: fleet, project: fleet.projects[0] ?? null, onProject() {}, onAsk() {},
        }));
        count++;
      } catch (e) { broken.push(`${name} · ${scheme} · the page: ${e.message.slice(0, 140)}`); }
    }
  }
  K.setThemeChoice('dark');
  ok('the page stands up on every board, in both themes', broken.length === 0,
    [...new Set(broken)].slice(0, 6).join('\n    '));
  ok('…and there were enough of them for that to mean something', count >= 8, `${count} renders`);

  const merged = D.merge([
    { key: 'a', name: 'a', state: D.answered({ ...BOARDS.busy[0].snap,
      projects: BOARDS.busy[0].snap.projects.map((p) => ({ ...p, plane: PLANE })) }, NOW) },
  ], NOW);
  ok('a product carries the Plane page its machine names, and none where it names none',
    merged.projects.every((p) => p.plane === PLANE) && productOf('busy', 'quire').plane === '');
  ok('a product with a Plane opens it in a tab of its own, and says where',
    plane(PLANE).includes('Open in Plane') && plane(PLANE).includes(PLANE));
  ok('…and before any computer has answered, it waits rather than saying there is none',
    !plane('').includes('No board yet') && plane('').includes('data-plane="loading"'));
  // ("No board yet" once a computer has answered without one: test-drive.)
}

// ── 5 · the company board ──────────────────────────────────────────────────

const CB = await (async () => {
  const { company } = await import(pathToFileURL(join(web, 'scripts', 'board-fixture.js')).href);
  const snapshot = (you) => company({ you, at: NOW }).answer('board.snapshot', {});
  return { company, admin: await snapshot('ada'), member: await snapshot('bora') };
})();
const ANY = { state: [], assignee: [], priority: [], labels: [], kind: [] };
const of = (ref, snap = CB.admin) => snap.items.find((i) => i.ref === ref);
const refs = (items) => items.map((i) => i.seq);
const grouped = (filter = ANY, order = 'manual') => B.groupsOf(CB.admin.items, 'b-quire', { ...ANY, ...filter }, order);
const inColumns = (g) => g.groups.map((x) => refs(x.items));

group('the company board: what is in which column, in what order, behind which icon');
{
  ok('what the queue is checking stands in its own In review column, and what is cancelled is put away under Done',
    eq(inColumns(grouped()), [[69, 67, 65, 64, 63], [62, 61, 60, 59], [66, 68], [58], [49, 48]]) && eq(refs(grouped().cancelled), [50]),
    JSON.stringify(inColumns(grouped())));
  ok('every item wears the icon of what is true of it',
    eq([69, 62, 68, 58, 66, 49, 50].map((n) => B.stateIcon(of(`QUI-${n}`))),
      ['backlog', 'queued', 'progress', 'review', 'asking', 'done', 'cancelled'])
    && B.stateIcon({ ...of('QUI-68'), status: 'failed' }) === 'stuck');
  ok('only an item that asks or waits for approval is amber',
    eq(CB.admin.items.filter(B.needsSomebody).map((i) => i.seq), [69, 66]));
  ok('Display orders by urgency or by the last change, and a tie stays as it was put',
    eq(inColumns(grouped({}, 'priority'))[0], [64, 63, 69, 67, 65]) && eq(inColumns(grouped({}, 'updated'))[1], [59, 60, 61, 62]));
  ok('Filters ask for state, assignee, priority and label, together; an empty one asks for nothing',
    eq(inColumns(grouped({ assignee: ['ada', B.NOBODY] }))[0], [65, 64])
    && eq(inColumns(grouped({ assignee: [B.AGENT], labels: ['identity'], priority: ['high'] })), [[], [], [66, 68], [], [48]])
    && eq(inColumns(grouped({ state: ['queued'] })).map((c) => c.length), [0, 4, 0, 0, 0])
    && eq(inColumns(grouped({ state: ['review'] })).map((c) => c.length), [0, 0, 0, 1, 0]));
  ok('the holding place is in the sidebar only while something is in it',
    eq(B.listed(CB.admin.projects, CB.admin.items).map((p) => p.key), ['QUI', 'HUS'])
    && B.listed(CB.admin.projects, [{ ...of('QUI-67'), project_id: 'b-none' }]).some((p) => p.hidden));
}

group('the company board: who may pick an item up, and where it lands');
{
  const lifts = (snap) => refs(snap.items.filter((i) => B.mayLift(snap.you, i) && i.project_id === 'b-quire'));
  ok('a person picks up what is theirs, or what they wrote down and nobody has: never the agent’s, a request or another’s',
    eq(lifts(CB.member), [67, 65]), JSON.stringify(lifts(CB.member)));
  ok('the admin picks up anything that is not cancelled',
    lifts(CB.admin).length === 14 && !lifts(CB.admin).includes(50));
  ok('what they write down lands in the Backlog, whatever was asked for',
    B.landsIn(CB.member.you, 'queued') === 'ice_box' && B.landsIn(CB.admin.you, 'queued') === 'queued');

  // Every drop on every column, made both here and by the computer.
  const wrong = [];
  for (const item of CB.admin.items.filter((i) => i.project_id === 'b-quire' && !i.cancelled && i.seq !== 63)) {
    for (const g of grouped().groups) {
      for (const before of [...g.items.filter((i) => i.id !== item.id).map((i) => i.id), null]) {
        const move = B.landing(item, g.state, g.items, before, 'manual');
        if (!move) continue;
        const daemon = CB.company({ you: 'ada', at: NOW });
        await daemon.answer('board.item.move', { item_id: move.id, column: move.column, position: move.position });
        const places = (items) => Object.fromEntries(items.map((i) => [i.ref, `${i.column} ${i.position}`]));
        const here = places(B.afterMove(CB.admin.items, move));
        const there = places(daemon.items);
        if (Object.keys(there).some((r) => here[r] !== there[r])) wrong.push(`${item.ref} → ${g.state} before ${before}`);
        const list = B.groupsOf(daemon.items, 'b-quire', ANY, 'manual').groups.find((x) => x.state === g.state).items.map((i) => i.id);
        const next = before && g.items.find((i) => i.id === before);
        if (next && next.column === move.column && list[list.indexOf(item.id) + 1] !== before) wrong.push(`${item.ref} is not before ${before}`);
      }
    }
  }
  ok('a drop lands in front of the card it was let go over, and what is drawn meanwhile is what the computer does', !wrong.length,
    wrong.slice(0, 5).join('\n    '));
  const queued = grouped().groups[1].items;
  ok('a drop where it already is moves nothing; by urgency there are columns to drop in and no places',
    B.landing(of('QUI-62'), 'queued', queued, 'i61', 'manual') === null
    && B.landing(of('QUI-62'), 'queued', queued, null, 'priority') === null
    && eq(B.landing(of('QUI-67'), 'queued', queued, 'i61', 'priority'), { id: 'i67', column: 'queued' }));
  const review = grouped().groups[3].items;
  ok('a drop on In review is a move to review, and one from it to In progress leaves it',
    eq(B.landing(of('QUI-68'), 'review', review, null, 'priority'), { id: 'i68', column: 'review' })
    && eq(B.landing(of('QUI-58'), 'in_progress', grouped().groups[2].items, null, 'priority'), { id: 'i58', column: 'in_progress' })
    && B.landing(of('QUI-58'), 'review', review, null, 'priority') === null);
  ok('an item is the Verifier’s only while a ticket is running in review, and the Coder’s the rest of the time',
    eq([58, 66, 49, 50].map((n) => B.agentRole(of(`QUI-${n}`))), ['verifier', 'coder', 'coder', 'coder'])
    && B.agentRole({ ...of('QUI-58'), ticket: null }) === 'coder' && B.agentRole({ ...of('QUI-58'), status: 'queued' }) === 'coder'
    && B.agentRole({ ...of('QUI-58'), status: null, ticket: null, assignee: null }) === 'coder');
}

group('the company board: a poll redraws only what changed');
{
  const daemon = CB.company({ you: 'ada', at: NOW });
  daemon.put('QUI-62', { column: 'in_progress', status: 'running' });
  const next = B.fold(CB.admin, await daemon.answer('board.snapshot', {}));
  const redrawn = next.items.filter((i) => { const was = of(i.ref); return was !== i && B.face(was) !== B.face(i); });
  ok('the item the queue moved is a new card and no other is', eq(redrawn.map((i) => i.ref), ['QUI-62']),
    redrawn.map((i) => i.ref).join(', '));
}

group('the company board: an open item');
{
  const offers = (snap, ref, change = {}) => { const c = B.controls(snap, { ...of(ref, snap), ...change }); return Object.keys(c).filter((k) => c[k]).map((k) => (k === 'waitingFor' ? c[k] : k)).join(' '); };
  ok('what a caller is offered is what the computer would take from them',
    eq(['QUI-66', 'QUI-69', 'QUI-64', 'QUI-67'].map((r) => offers(CB.member, r)), ['Ada', 'Ada', '', 'move edit assign'])
    && eq(['QUI-66', 'QUI-69', 'QUI-67', 'QUI-50'].map((r) => offers(CB.admin, r)),
      ['move edit answer expand', 'move edit assign decide', 'move edit assign', 'edit expand']),
    JSON.stringify([['QUI-66', 'QUI-69', 'QUI-64', 'QUI-67'].map((r) => offers(CB.member, r)), ['QUI-66', 'QUI-69', 'QUI-67', 'QUI-50'].map((r) => offers(CB.admin, r))]));

  const item = of('QUI-66');
  const detail = await CB.company({ you: 'ada', at: NOW }).answer('board.item.get', { item_id: 'i66' });
  ok('the question and its answers are read as every other page reads them, and only while it asks',
    eq(B.asked(item, detail).answers, S.answers(detail.question.text)) && B.asked(item, detail).answers.length === 2
    && B.asked({ ...item, asking: false }, detail) === null);
  ok('one answered from elsewhere stays while a reply to it is half written',
    B.askedNow(null, 'q', ' ') === null && B.askedNow(null, 'q', 'yes b') === 'q' && B.askedNow('new', 'q', 'yes b') === 'new');

  const step = (stage, outcome, at, extra = {}) => ({
    id: null, at, kind: 'step', who: '',
    data: { stage, round: 1, at, ...(outcome ? { ended_at: at + 50, outcome } : {}), ...extra },
  });
  const did = (id, at, kind, who, data) => ({ id, at, kind, who, data });
  const rows = (events, request = null) => B.activity(CB.admin, { activity: events, request });
  const told = (events, request) => rows(events, request).map((r) => `${r.who} · ${r.kind === 'said' ? `“${r.text}”` : r.what}${r.note ? ` (${r.note})` : ''}`);
  // A step is listed where it began (when running) or when it ended; limit switches and stops keep their reason.
  const steps = told([
    step('worker', 'ok', 100), did(1, 120, 'comment', 'bora', { text: 'Nearly?' }), step('check', 'failed', 200),
    step('worker', 'failed', 300), step('verifier', 'rejected', 400), step('verifier', 'ok', 500),
    step('worker', 'blocked', 600), step('worker', 'limited', 650, { note: 'account brynq session limit; switching to ultra' }),
    step('worker', 'cancelled', 700, { note: 'cancelled by owner' }), step('triage', 'ok', 800),
    step('worker', null, 900, { account: 'ultra', model: 'gemini-4-carbon-high' }),
  ]);
  ok('a step is the Coder’s or the Verifier’s, including running steps with account/model and limit reasons; internal sorting is silent',
    eq(steps, [
      'Bora · “Nearly?”', 'Coder · finished the build', 'Verifier · found failing tests',
      'Coder · could not finish the build', 'Verifier · sent it back', 'Verifier · passed the check',
      'Coder · asked a question', 'Coder · hit the usage limit (account brynq session limit; switching to ultra)',
      'Coder · stopped (cancelled by owner)', 'Coder · is building (ultra · gemini-4-carbon-high)',
    ]), JSON.stringify(steps));
  const events = told([did(1, 1, 'created', 'bora', { column: 'ice_box' }), did(2, 2, 'moved', 'ada', { from: 'ice_box', to: 'in_progress' }),
    did(3, 3, 'moved', '', { from: 'in_progress', to: 'review' }), did(4, 4, 'assignee', 'ada', { from: { kind: 'person' }, to: { kind: 'agent' } }),
    did(5, 5, 'assignee', 'ada', { from: { kind: 'agent' }, to: { kind: 'person' } }), did(6, 6, 'priority', 'ada', { from: 'none', to: 'high' }),
    did(7, 7, 'labels', 'ada', { from: [], to: ['a', 'b'] }), did(8, 8, 'request', '', { state: 'new' }), did(9, 9, 'request', 'ada', { state: 'rejected', note: 'Later' }),
    did(10, 10, 'request', '', { state: 'done' }), did(11, 11, 'answer', 'ada', { text: 'Yes' }), did(12, 12, 'sung', 'ada', {})], { person: 'bora' });
  ok('every other event is who and a phrase; going into review is a move like any other, and a kind nobody has heard of is silent',
    eq(events, ['Bora · created the item', 'Ada · moved it to In progress', 'Coder · moved it to In review', 'Ada · assigned it to Coder', 'Ada · removed the assignee', 'Ada · set the priority to High',
      'Ada · set the labels to a, b', 'Bora · asked to put it live', 'Ada · rejected the request (Later)', 'Ada · put it live', 'Ada · “Yes”']), JSON.stringify(events));

  const said = (id, who) => rows([did(1, 1, 'created', 'ada', {}), did(id, 2, 'comment', who, { text: 'x' })]);
  ok('the list goes to its newest when it opens and when that is what was just said here, and for nobody else’s',
    B.toNewest(null, said(2, 'bora'), false) && B.toNewest('e1', said(2, 'ada'), true)
    && !B.toNewest('e1', said(2, 'bora'), false) && !B.toNewest('e1', said(2, 'bora'), true) && !B.toNewest('e1', said(2, 'ada'), false));
  ok('only an https address in somebody’s words is a link, without the full stop after it',
    eq(B.linked('See (https://a.example/x?y=1), not http://b.example or javascript:alert(1).').filter((p) => p.href).map((p) => p.href), ['https://a.example/x?y=1'])
    && B.linked('<a href="https://a.example">x</a>').map((p) => p.text).join('') === '<a href="https://a.example">x</a>');
}

console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
