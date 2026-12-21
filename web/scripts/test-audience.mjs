#!/usr/bin/env node
/** Who the company board tells a product is there, as the two clients read it.
 *
 *     cd web && npm test
 *
 *  A product can be set for admins only (`admins_only`), and the panel's and
 *  the phone's page for it each draw one switch for that. Whether they draw it,
 *  and what it says, is one judgement kept twice (`audience` in
 *  `web/src/lib/project.ts` and `app/src/project.ts`), so both are compiled and
 *  handed the same boards:
 *
 *   · the switch exists only on a computer that keeps a door for the people of
 *     a shared Mac (`door`), and only for a product that is its own rather than
 *     a copy of the company's (`company`) — anywhere else it would change
 *     nothing, and a switch that changes nothing is a lie;
 *   · it reads "admins only" only when every computer that has one says so;
 *   · a daemon from before the field has no switch, and a view built by hand
 *     without the map does not throw;
 *   · the panel's page draws the switch where there is one, saying which of the
 *     two it is on, and draws nothing where there is none.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'audience');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) return;
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// ── build: both clients into one tree, as `test-overview.mjs` does ───────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'web/src/lib/divan.ts', 'web/src/lib/project.ts', 'web/src/screens/Project.tsx', 'web/src/vite-env.d.ts',
  'app/src/divan.ts', 'app/src/project.ts',
  '--outDir', out, '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: resolve(web, '..'), stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
      spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
    )));
}

// A picture is a URL to the bundler; to node it is a module that says which.
mkdirSync(join(out, 'web', 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'web', 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
const query = { matches: false, addEventListener() {}, removeEventListener() {} };
globalThis.document = { documentElement: { dataset: {} }, hidden: false, addEventListener() {}, removeEventListener() {},
                        getElementById: () => null, querySelectorAll: () => [] };
globalThis.window = { matchMedia: () => query, addEventListener() {}, removeEventListener() {},
                      location: { pathname: '/', search: '', hash: '' } };
globalThis.matchMedia = globalThis.window.matchMedia;
globalThis.location = globalThis.window.location;

const load = (p) => import(pathToFileURL(join(out, p)).href);
const D = await load('web/src/lib/divan.js');
const PR = await load('web/src/lib/project.js');
const PD = await load('app/src/divan.js');
const PP = await load('app/src/project.js');
const { boards } = await import(pathToFileURL(join(web, 'scripts', 'overview-fixture.js')).href);

const NOW = 1_790_600_000;
const studio = boards(NOW).busy[0].snap;

/** The studio's first product, said by a computer as it would say it. */
function said({ door, adminsOnly, company }) {
  const [first, ...rest] = studio.projects;
  return {
    ...studio,
    ...(door === undefined ? {} : { door }),
    projects: [{ ...first, ...(adminsOnly === undefined ? {} : { admins_only: adminsOnly }),
                 ...(company ? { company: true } : {}) }, ...rest],
  };
}

/** Both clients' reading of one product across the computers given, as
 *  `{key: said(...)}`. */
function read(machines) {
  const web_ = D.merge(Object.entries(machines).map(([key, snap]) => (
    { key, name: key, state: D.answered(snap, NOW) })), NOW);
  const app_ = PD.merge(Object.entries(machines).map(([id, snap]) => (
    { id, name: id, state: PD.answered(snap, NOW) })), NOW);
  const first = (view) => view.projects.find((p) => p.slug === studio.projects[0].slug);
  return [PR.audience(first(web_)), PP.audience(first(app_)), first(web_), first(app_)];
}

function both(name, machines, want) {
  const [w, a] = read(machines);
  ok(`${name}: the panel`, eq(w, want), JSON.stringify(w));
  ok(`${name}: the phone`, eq(a, want), JSON.stringify(a));
}

both('a door, for everybody', { a: said({ door: true, adminsOnly: false }) },
  { hosts: ['a'], adminsOnly: false });
both('a door, for admins only', { a: said({ door: true, adminsOnly: true }) },
  { hosts: ['a'], adminsOnly: true });
both('no door: nothing to change', { a: said({ door: false, adminsOnly: true }) }, null);
both('a daemon from before the field', { a: said({}) }, null);
both('a copy of the company\'s product', { a: said({ door: true, adminsOnly: true, company: true }) }, null);
both('two doors that disagree read as not hidden',
  { a: said({ door: true, adminsOnly: true }), b: said({ door: true, adminsOnly: false }) },
  { hosts: ['a', 'b'], adminsOnly: false });
both('two doors that agree',
  { a: said({ door: true, adminsOnly: true }), b: said({ door: true, adminsOnly: true }) },
  { hosts: ['a', 'b'], adminsOnly: true });
both('a computer with no door is not written to',
  { a: said({ door: true, adminsOnly: true }), b: said({ door: false, adminsOnly: false }) },
  { hosts: ['a'], adminsOnly: true });

// A product made by hand, as a fixture does, has no map and must not throw.
for (const audience of [PR.audience, PP.audience]) {
  let got;
  try { got = audience({ hosts: ['a'], ids: { a: 'x' } }); } catch (e) { got = String(e); }
  ok('a view built without the map has no switch', got === null, String(got));
}

// ── the panel's page ────────────────────────────────────────────────────────

const ProjectUI = await load('web/src/screens/Project.js');
const { createElement: h } = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const page = (snap) => {
  const [, , project, , ] = read({ a: snap });
  const view = D.merge([{ key: 'a', name: 'a', state: D.answered(snap, NOW) }], NOW);
  return renderToStaticMarkup(h(ProjectUI.Project, { view, project: view.projects.find((p) => p.slug === project.slug), today: [] }));
};
const on = page(said({ door: true, adminsOnly: true }));
ok('the page draws the switch where there is a door', on.includes('data-audience=""'));
ok('…on "admins only" when it is', /aria-checked="true"[^>]*>Admins only</.test(on) && /aria-checked="false"[^>]*>Everyone</.test(on));
ok('…and says what that does', on.includes('data-audience-note'));
const off = page(said({ door: true, adminsOnly: false }));
ok('…on "everyone" when it is not', /aria-checked="true"[^>]*>Everyone</.test(off) && /aria-checked="false"[^>]*>Admins only</.test(off));
for (const [name, snap] of [['no door', said({ door: false, adminsOnly: true })], ['an old daemon', said({})],
                            ['a company copy', said({ door: true, company: true })]]) {
  ok(`the page draws no switch with ${name}`, !page(snap).includes('data-audience'));
}

console.log(failures ? `\n${failures} failed` : 'all good');
process.exit(failures ? 1 : 0);
