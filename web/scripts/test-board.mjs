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
 *  of its that needs no document; `test-board-ui.mjs` drives the page itself.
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
const ANY = { state: [], assignee: [], priority: [], labels: [] };
const of = (ref, snap = CB.admin) => snap.items.find((i) => i.ref === ref);
const refs = (items) => items.map((i) => i.seq);
const grouped = (filter = ANY, order = 'manual') => B.groupsOf(CB.admin.items, 'b-quire', { ...ANY, ...filter }, order);
const inColumns = (g) => g.groups.map((x) => refs(x.items));

group('the company board: what is in which column, in what order, behind which icon');
{
  ok('what the queue is checking stands in In progress, and what is cancelled is put away under Done',
    eq(inColumns(grouped()), [[69, 67, 65, 64, 63], [62, 61, 60, 59], [58, 66, 68], [49, 48]]) && eq(refs(grouped().cancelled), [50]),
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
    && eq(inColumns(grouped({ assignee: [B.AGENT], labels: ['identity'], priority: ['high'] })), [[], [], [66, 68], [48]])
    && eq(inColumns(grouped({ state: ['queued'] })).map((c) => c.length), [0, 4, 0, 0]));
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
        // In In progress a card keeps to its half, so the neighbour counts there.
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
  ok('only the letters the queue refuses make a title ask for an English one',
    !B.isEnglish(of('QUI-63').title) && B.isEnglish('Café menú, 2nd try') && B.isEnglish(''));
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

console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
