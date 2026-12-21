/** Who the company board tells a product is there, on the phone.
 *
 *  A product can be set for admins only (`admins_only`), and the product's page
 *  draws one switch for it. What this holds:
 *
 *    * the switch is on the page only for a computer that keeps a door for the
 *      people of a shared Mac (`door`) and has the product as its own — a copy
 *      of the company's product, a computer with no door and a daemon from
 *      before the field get none, because for them it would change nothing;
 *    * it says which of the two it is on, and pressing it asks every computer
 *      with a door to flip it, naming each one's own id for the product;
 *    * what a computer says about its door reaches the merged product at all
 *      (`answered` copies the fields it knows, and `door` was not one of them
 *      until a test drew this page).
 *
 *  The same judgement is the panel's (`web/scripts/test-audience.mjs` compiles
 *  both and compares them on one board).
 *
 *  Run: node scripts/test-audience.cjs
 */
const path = require('path');
const R = require('./render-divan.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const M = require(path.join(root, 'src/divan.ts'));
const P = require(path.join(root, 'src/project.ts'));
const { Dashboard } = require(path.join(root, 'app/dashboard.tsx'));

const NOW = Math.floor(Date.now() / 1000);
const checks = [];
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const product = (o = {}) => ({
  id: o.id || 'quire-id', name: 'Quire', slug: 'quire', summary: 'client portals', kind: '',
  repos: [], sort: 0, archived: false, created_at: 0, updated_at: NOW - 60,
  branches: [], counts: {}, running: 0, waiting: 0, summary_line: '', stage: '', milestones: [],
  ...(o.adminsOnly === undefined ? {} : { admins_only: o.adminsOnly }),
  ...(o.company ? { company: true } : {}),
});
/** One paired computer, as the daemon would have answered. */
const computer = (id, o = {}) => ({
  id, name: id, state: M.answered({
    machine: id, ...(o.door === undefined ? {} : { door: o.door }), at: NOW,
    projects: [product(o)], cards: [], agents: [], quota: null, queue: {},
  }, NOW),
});

/** Draw Quire's page over these computers; every write is kept. */
function draw(hosts) {
  const writes = [];
  R.store.reset();
  R.params.reset();
  R.nav.reset();
  R.store.set({
    hosts: hosts.map((e) => ({ id: e.id, name: e.name })),
    divan: Object.fromEntries(hosts.map((e) => [e.id, e.state])),
    host: { id: hosts[0].id },
    conn: 'online', loadDivan() {}, ustabasi: null, ustabasiOld: false, loadUstabasi() {},
    setAdminsOnly: async (what, next) => { writes.push([what, next]); },
  });
  R.params.set({ project: 'quire' });
  const markup = R.render('dark', h(Dashboard));
  return { markup, writes, switches: R.presses().filter((p) => p.label === 'pjAdminsOnly') };
}

// ── whether the page has the switch ─────────────────────────────────────────

for (const [name, hosts] of [
  ['a computer with no door', [computer('a', { door: false, adminsOnly: true })]],
  ['a daemon from before the field', [computer('a', {})]],
  ['a copy of the company\'s product', [computer('a', { door: true, company: true, adminsOnly: true })]],
]) {
  const page = draw(hosts);
  checks.push([`${name}: no switch, and no heading for one`,
    page.switches.length === 0 && !page.markup.includes('pjWhoSees')]);
}

// ── what it says, and what pressing it does ────────────────────────────────

/** Press the page's switch and let what it started finish. */
async function pressed(page) {
  page.switches[0].press();
  // The writes are asked for in the press itself; this lets what follows them settle.
  await new Promise((done) => setImmediate(done));
  return page.writes;
}

async function pressing() {
  {
    const page = draw([computer('a', { door: true, adminsOnly: false })]);
    checks.push(['a door, for everybody: one switch, off, with its note', page.switches.length === 1
      && page.markup.includes('pjWhoSees') && page.markup.includes('pjAdminsOnlyOff')
      && !page.markup.includes('pjAdminsOnlyOn')]);
    checks.push(['pressing it asks that computer, by its own id, for admins only',
      eq(await pressed(page), [[{ host: 'a', project: 'quire-id' }, true]])]);
  }
  {
    const page = draw([computer('a', { door: true, adminsOnly: false, id: 'x1' }),
                       computer('b', { door: true, adminsOnly: true, id: 'x2' }),
                       computer('c', { door: false, id: 'x3' })]);
    checks.push(['two doors that disagree read as not hidden', page.markup.includes('pjAdminsOnlyOff')]);
    checks.push(['…and pressing asks both, and not the computer with no door',
      eq((await pressed(page)).map(([what, next]) => [what.host, what.project, next]),
        [['a', 'x1', true], ['b', 'x2', true]])]);
  }
  {
    const page = draw([computer('a', { door: true, adminsOnly: true })]);
    checks.push(['a door, for admins only: the switch is on, with its note',
      page.switches.length === 1 && page.markup.includes('pjAdminsOnlyOn')]);
    checks.push(['…and pressing it gives the product back to everybody',
      eq(await pressed(page), [[{ host: 'a', project: 'quire-id' }, false]])]);
  }
}

// ── the judgement, and that `door` reaches it ───────────────────────────────

{
  const merged = (hosts) => M.merge(hosts.map((e) => ({ id: e.id, name: e.name, state: e.state })), NOW)
    .projects[0];
  checks.push(
    ['`answered` keeps what a computer says about its door',
      M.answered({ machine: 'a', door: true }, NOW).snapshot.door === true
      && M.answered({ machine: 'a' }, NOW).snapshot.door === undefined],
    ['each computer with a door is read by its own id',
      eq(P.audience(merged([computer('a', { door: true, adminsOnly: true, id: 'x1' }),
                            computer('b', { door: true, adminsOnly: true, id: 'x2' })])),
        { hosts: ['a', 'b'], adminsOnly: true })],
    ['a view built by hand without the map has none', P.audience({ hosts: ['a'], ids: { a: 'x' } }) === null],
  );
}

pressing().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) {
    if (!ok) { failed++; console.error(`  ✗ ${name}`); }
  }
  console.log(failed ? `\n${failed} failed` : `all good (${checks.length})`);
  process.exit(failed ? 1 : 0);
}, (e) => { console.error(e); process.exit(1); });
