#!/usr/bin/env node
/** The Machine drawer's eight pages: Web15 W11–W18 and Web14 W10.
 *
 *     cd web && npm test
 *
 *  Each page against its frame, with nothing paired and with a machine that
 *  cannot be reached; a sign-in seen expiring before it expires; the two
 *  thresholds edited, remembered and taking effect. Both themes and the five
 *  states of the fleet are `test-shell.mjs`, which draws every one of these
 *  pages in all of them; the drag a threshold refuses is `test-drive.mjs`.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'machine');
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
  'src/lib/machine.ts', 'src/lib/drafts.ts', 'src/lib/fields.ts', 'src/screens/Machine.tsx', 'src/vite-env.d.ts',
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
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── a browser, as far as a static render needs one ──────────────────────────

const html = { dataset: {} };
const query = { matches: false, addEventListener() {}, removeEventListener() {} };
const store = new Map();
let refuses = false;
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem(k, v) { if (refuses) throw new Error('private mode'); store.set(k, String(v)); },
  removeItem: (k) => { store.delete(k); },
};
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
const M = await load('src/lib/machine.js');
const F = await load('src/lib/fields.js');
const { useFleet } = await load('src/lib/fleet.js');
const shell = await load('src/lib/shell.js');
const MachineUI = await load('src/screens/Machine.js');
const MachinesUI = await load('src/screens/Machines.js');
const { createElement: h } = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const fixture = await import(pathToFileURL(join(web, 'scripts', 'divan-fixture.js')).href);
const { host: fakeHost, NOW } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

const entry = (key, name, state) => ({ key, name, state });
const WORLDS = {
  alone: () => [],
  fresh: () => [
    entry('studio', 'studio', D.answered(fixture.studio(), NOW)),
    entry('mini', 'mini', D.answered(fixture.mini(), NOW)),
  ],
  unreachable: () => [
    entry('studio', 'studio', D.answered(fixture.studio(), NOW)),
    entry('mini', 'mini', D.silent(D.answered(fixture.mini(), NOW - 600), 'connection refused')),
  ],
};
const view = (world) => D.merge(WORLDS[world](), NOW);

function seed(patch) {
  Object.assign(useFleet.getInitialState(), patch);
  useFleet.setState(patch);
}
const paired = { hosts: { studio: fakeHost() }, order: ['studio'], focus: 'studio', ready: true };
const nothing = { hosts: {}, order: [], focus: null, ready: true };
/** Paired, online, and not yet asked what sign-ins it has. */
const cold = {
  hosts: { studio: { ...fakeHost(), accounts: [], loading: {} } },
  order: ['studio'], focus: 'studio', ready: true,
};

/** One page of the place, without its tabs: the tabs and the row of pages
 *  under them come first, and the page is the box marked as one. */
function page(name, world = 'fresh', fleet = paired) {
  seed(world === 'alone' ? nothing : fleet);
  const markup = renderToStaticMarkup(h(MachineUI.Machine, {
    view: name, fleet: view(world), onView() {}, onOpenChat() {}, onNewChat() {},
    onNewChatIn() {}, onPeek() {},
  }));
  const cut = markup.indexOf('data-machine-page');
  return { drawer: markup.slice(0, cut), body: markup.slice(cut) };
}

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
const v = (n) => `var(--dv-${n})`;
const words = (markup) => markup.replace(/<[^>]*>/g, ' ').replace(/&amp;/g, '&')
  .replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ');
const has = (markup, ...all) => all.every((w) => words(markup).includes(w));

// ── 1 · the eight pages are the frames' pages ──────────────────────────────

group('title computer picker, underline tabs, and moved sections');
{
  ok('MACHINE_TABS holds Accounts, Terminal and Settings and no Computers',
    eq(shell.MACHINE_TABS.map((t) => t.key), ['accounts', 'terminal', 'settings'])
    && eq(shell.MACHINE_TABS.map((t) => t.label), ['Accounts', 'Terminal', 'Settings']));

  const machines = page('machines');
  ok('the Machine place title is the focused computer name with an Add button beside it, and underline tabs (not dv-seg)',
    /data-machine-picker[^>]*>[\s\S]*?<span class="dv-mpick-title">studio<\/span>/.test(machines.drawer)
    && has(machines.drawer, 'studio', 'Add', 'Accounts', 'Terminal', 'Settings')
    && !has(machines.drawer, 'Computers')
    && machines.drawer.includes('class="dv-mtabs"')
    && !machines.drawer.includes('dv-seg'),
    words(machines.drawer).slice(0, 200));
  ok('old /machine/machines opens Accounts: quota ring above the sign-ins',
    has(machines.body, 'Quota', 'warn 20%', 'stop 5%', 'Change', 'Plan limits', 'Accounts', 'Add Claude account'),
    words(machines.body).slice(0, 240));

  const executors = page('executors');
  ok('Executors is W13’s table without the column its `···` stood in, and everyone who can do work is on it',
    anyStyle(executors.body, (d) => d['grid-template-columns']
      === '30px 110px minmax(0, 1.3fr) 90px minmax(0, 1.2fr) 110px')
    && has(executors.body, 'executor', 'what it is for', 'doing now', 'state')
    && has(executors.body, 'Coder', 'You'),
    words(executors.body).slice(0, 240));

  const accounts = page('accounts');
  const bodyWords = words(accounts.body);
  ok('Accounts shows the quota ring above the chosen computer’s sign-ins, with no executors list',
    has(accounts.body, 'Quota', 'warn 20%', 'stop 5%', 'Accounts', 'Add Claude account',
      'Rename', 'Sign out', 'plan:', 'left', 'more', 'Account pool', 'Move a sign-in from another computer')
    && !bodyWords.includes('Executors')
    && bodyWords.indexOf('Quota') < bodyWords.indexOf('Add Claude account'),
    bodyWords.slice(0, 260));

  const quota = page('quota');
  const sliders = [...quota.body.matchAll(/role="slider"[^>]*/g)].map((m) => m[0]);
  ok('Quota thresholds is W11’s three sliders, the two that are settings settable',
    sliders.length === 3 && sliders.filter((s) => s.includes('tabindex="0"')).length === 2
    && sliders.filter((s) => s.includes('aria-disabled="true"')).length === 1
    && has(quota.body, 'Warn on the system line at', 'Stop starting new tickets at',
      'Pause running agents at'),
    sliders.join('\n    '));

  const admin = page('admin');
  ok('Admin is W17’s list: a fact, where it stands, and one button',
    has(admin.body, 'Admin', 'Update', 'Agent logs', 'Sign-ins and keys', 'Folders',
      'What an agent may open', 'What this has cost')
    && (admin.body.match(/<button/g) ?? []).length >= 6,
    words(admin.body).slice(0, 240));

  const settings = page('settings');
  const sw = words(settings.body);
  ok('Settings shows, in order, the focused computer’s own settings (with Screen and Folders), General, and More (without Update when up to date)',
    has(settings.body, 'This computer', 'Screen', 'Folders', 'Default folder', 'Archive idle chats', 'Installed',
      'General', 'new chats start with', 'Agent', 'Account', 'Model', 'This browser', 'Theme', 'system', 'light', 'dark',
      'more', 'Passwords', 'Update')
    && !has(settings.body, 'Add a computer') && !has(settings.body, 'origin/main')
    && sw.indexOf('This computer') < sw.indexOf('General')
    && sw.indexOf('General') < sw.lastIndexOf('more')
    && (settings.body.match(/<select/g) ?? []).length >= 4,
    sw.slice(0, 260));

  const waitingHost = {
    hosts: { studio: { ...fakeHost(), info: { ...fakeHost().info, update: { behind: 2, ahead: 0, auto: false, repo: true } } } },
    order: ['studio'], focus: 'studio', ready: true,
  };
  const settingsWithUpdate = page('settings', 'fresh', waitingHost);
  const suw = words(settingsWithUpdate.body);
  ok('…and when an update is waiting on the focused computer, Update sits between its settings and General, and Settings tab carries an amber dot',
    has(settingsWithUpdate.body, 'origin/main')
    && suw.indexOf('Default folder') < suw.indexOf('origin/main')
    && suw.indexOf('origin/main') < suw.indexOf('General')
    && /Settings<i class="dv-dot dv-dot--ask"/.test(settingsWithUpdate.drawer),
    suw.slice(0, 300));
}

group('with nothing paired, one computer, unreachable focused computer, and old views');
{
  for (const name of ['machines', 'executors', 'accounts', 'admin', 'settings']) {
    const alone = page(name, 'alone');
    ok(`${name} with nothing paired shows the pairing card rather than an empty table`,
      !alone.drawer.includes('dv-mhead')
      && !alone.drawer.includes('dv-mtabs')
      && !anyStyle(alone.body, (d) => !!d['grid-template-columns']?.includes('minmax'))
      && has(alone.body, 'No computer is paired yet.', 'divan pair --name Panel', 'Pair'),
      words(alone.body).slice(0, 160));
  }
  const alone = page('quota', 'alone');
  ok('quota thresholds are still settable with nothing paired, and say nothing was measured',
    [...alone.body.matchAll(/role="slider"/g)].length === 3
    && has(alone.body, 'No computer is paired yet.', 'no window has been measured yet'),
    words(alone.body).slice(-160));

  const one = renderToStaticMarkup(h(MachineUI.Machine, {
    view: 'settings', fleet: D.merge([entry('studio', 'studio', D.answered(fixture.studio(), NOW))], NOW),
    onView() {}, onOpenChat() {}, onNewChat() {}, onNewChatIn() {}, onPeek() {},
  }));
  ok('one computer paired renders its name as the title without error',
    /<span class="dv-mpick-title">studio<\/span>/.test(one));

  const unreachableFocused = page('settings', 'unreachable', {
    hosts: {
      studio: fakeHost(),
      mini: { ...fakeHost(), cfg: { ...fakeHost().cfg, name: 'mini' }, info: { ...fakeHost().info, name: 'mini' }, status: 'offline' },
    },
    order: ['studio', 'mini'], focus: 'mini', ready: true,
  });
  ok('an unreachable focused computer shows its name and red mark on the title without error',
    /data-machine-picker[\s\S]*?dv-dot--stuck[\s\S]*?<span class="dv-hidden">unreachable<\/span><span class="dv-mpick-title">mini<\/span>/.test(unreachableFocused.drawer),
    words(unreachableFocused.drawer).slice(0, 160));

  const oldViews = ['machines', 'screen', 'projects', 'fleet', 'quota', 'executors', 'preferences', 'update', 'about', 'tools', 'security'];
  ok('every old view opens a non-empty page',
    oldViews.every((v) => words(page(v).body).trim().length > 20),
    oldViews.filter((v) => words(page(v).body).trim().length <= 20).join(', '));

  const pickerRow = renderToStaticMarkup(h(MachinesUI.PickerRow, {
    machine: { key: 'mini', name: 'mini', reachable: false, never: false, seen: 'last seen 10m ago' },
    selected: false, confirming: false, removing: false, confirmNote: '',
    onPick() {}, onRetry() {}, onRemove() {},
  }));
  ok('PickerRow: unreachable computer says unreachable, shows last seen, and offers Try again and Remove',
    has(pickerRow, 'mini', 'unreachable', 'last seen 10m ago', 'Try again', 'Remove'),
    words(pickerRow).slice(0, 240));

  const talkHost = {
    hosts: { studio: { ...fakeHost(), info: { ...fakeHost().info, talk: true } } },
    order: ['studio'], focus: 'studio', ready: true,
  };
  const talkPage = page('machines', 'fresh', talkHost);
  ok('Machine header draws the general call button when the focused computer takes calls',
    talkPage.drawer.includes('data-call-button="general"') && has(talkPage.drawer, 'Call'),
    words(talkPage.drawer).slice(0, 240));
}

// ── 2 · a sign-in that is about to stop working ────────────────────────────

group('a sign-in is seen expiring before it expires');
{
  const acc = (over) => ({
    id: 'a', provider: 'claude', label: 'yakup@…', logged_in: true,
    detail: 'subscription', is_default: false, ...over,
  });
  const day = 86_400;
  const inDays = (s) => `${Math.floor(s / day)} days`;
  const said = (over) => M.signInWords(acc(over), NOW, inDays);

  ok('a fortnight out it is expiring, with how long is left and what to do',
    M.signInState(acc({ expires_at: NOW + 12 * day }), NOW) === 'expiring'
    && said({ expires_at: NOW + 12 * day }) === 'expires in 12 days',
    said({ expires_at: NOW + 12 * day }));
  ok('…further out than that it is simply connected',
    M.signInState(acc({ expires_at: NOW + 15 * day }), NOW) === 'connected');
  // The computer's own answer outranks the account's words: a tool that is not
  // on the machine wants an installer, not a login, and the row says so.
  ok('a sign-in to a tool the computer does not have is a tool to install',
    M.signInState(acc({ logged_in: true }), NOW, false) === 'missing'
    && M.signInWords(acc({ logged_in: true }), NOW, inDays, false) === 'the CLI is not installed');
  ok('…and it is counted among the rows that want a person, because now one can fix it',
    M.signIns([{
      hostKey: 'studio', machine: 'studio', online: true,
      accounts: [acc({ id: 'cx', provider: 'codex', logged_in: false })],
      limits: {}, chats: [], versions: { claude: '1.2.3', codex: null },
    }], NOW, inDays, (t) => String(t))[0].action === 'Install');
  ok('…past its date, and signed out, both say what to do about it',
    said({ expires_at: NOW - day }) === 'expired · sign in again'
    && said({ logged_in: false }) === 'signed out'
    && said({ logged_in: false, detail: 'the claude CLI is not installed' })
      === 'the CLI is not installed');

  const rows = M.signIns([{
    hostKey: 'studio', machine: 'studio', online: true, chats: [], limits: {},
    accounts: [acc({ id: 'ok' }), acc({ id: 'soon', expires_at: NOW + 12 * day })],
  }], NOW, inDays, () => '');
  ok('the one that is expiring is above the one that is fine, and asks to be renewed',
    eq(rows.map((r) => [r.accountId, r.action]), [['soon', 'Renew'], ['ok', 'Manage']])
    && rows[0].tone === 'amber' && M.signInsWanting(rows) === 1,
    JSON.stringify(rows.map((r) => [r.accountId, r.says, r.action])));

  const unasked = page('admin', 'fresh', cold);
  ok('a computer that has not answered about its sign-ins is not reported as having none',
    has(unasked.body, 'not read yet') && !has(unasked.body, '0 connected')
    && !/Sign-ins<\/span><span/.test(unasked.drawer),
    words(unasked.body).slice(0, 200));

  const drawn = page('accounts');
  ok('the page draws it in amber with the button on its row',
    has(drawn.body, 'expires in 12 days', 'Renew')
    && anyStyle(drawn.body, (d) => d.background === v('amberBg')),
    words(drawn.body).slice(300, 1200));
  ok('…and the Accounts tab carries that it wants a person',
    /Accounts<i class="dv-dot dv-dot--ask"/.test(drawn.drawer),
    words(drawn.drawer).slice(0, 200));
}

// ── 3 · the thresholds ─────────────────────────────────────────────────────

group('the thresholds are editable, remembered, and change what the panel does');
{
  const { setThreshold } = M.useThresholds.getState();
  const at = () => M.useThresholds.getState().thresholds;

  setThreshold({ warn: 0.333 });
  ok('a threshold is a whole percent', eq(at(), { warn: 0.33, stop: 0.05 }), JSON.stringify(at()));
  setThreshold({ stop: 0.5 });
  ok('…and stopping new work can never sit above warning about it',
    eq(at(), { warn: 0.5, stop: 0.5 }), JSON.stringify(at()));
  setThreshold({ warn: 0.2 });
  ok('…whichever of the two was moved being the one that wins',
    eq(at(), { warn: 0.2, stop: 0.2 }), JSON.stringify(at()));
  setThreshold({ stop: 0.05 });
  ok('…and what was set is remembered, because a setting that resets is not one',
    eq(JSON.parse(store.get('rac.quota')), { warn: 0.2, stop: 0.05 }), store.get('rac.quota'));

  refuses = true;
  setThreshold({ warn: 0.3 });
  refuses = false;
  ok('a browser that refuses to remember still moves it', at().warn === 0.3);

  const fleet = view('fresh');
  const studio = fleet.hosts.find((x) => x.key === 'studio');
  ok('the fleet’s standing is read against the number that was set',
    M.quotaVerdict(fleet.quota, { warn: 0.3, stop: 0.05 }).state === 'ok'
    && M.quotaVerdict(fleet.quota, { warn: 0.7, stop: 0.05 }).state === 'warn'
    && M.quotaVerdict(fleet.quota, { warn: 0.8, stop: 0.7 }).state === 'stop',
    JSON.stringify(M.quotaVerdict(fleet.quota, { warn: 0.7, stop: 0.05 })));
  ok('…and so is whether the panel would start a ticket on a machine',
    M.startsWork(studio, { warn: 0.3, stop: 0.05 }) === true
    && M.startsWork(studio, { warn: 0.8, stop: 0.7 }) === false
    && M.refusedWords(studio, { warn: 0.8, stop: 0.7 }).includes('under the 70% you set'),
    M.refusedWords(studio, { warn: 0.8, stop: 0.7 }));
  ok('…while a machine whose answer is a memory is never refused on the strength of it',
    M.startsWork(view('unreachable').hosts.find((x) => x.key === 'mini'),
      { warn: 1, stop: 1 }) === true);

  setThreshold({ warn: 0.2, stop: 0.05 });
  const drawn = page('machines');
  ok('the machines page and the drawer read that one verdict',
    has(drawn.body, 'warn 20%', 'stop 5%'),
    words(drawn.body).slice(0, 200));
}

// ── 4 · the two the frames leave alone ─────────────────────────────────────

group('Terminals and Remote screen: the frames’ chrome, today’s behaviour');
{
  const terminal = page('terminal');
  ok('Terminals stands under the page head every Divan page has, in the drawer’s own word',
    has(terminal.body, 'Terminal')
    && anyStyle(terminal.body, (d) => d['font-size'] === '28px' && d['letter-spacing'] === '-.02em'),
    words(terminal.body).slice(0, 120));

  const screen = page('screen');
  ok('Remote screen does too, and its computers are W15’s chips rather than a menu',
    has(screen.body, 'Remote screen', 'studio')
    && anyStyle(screen.body, (d) => d['border-radius'] === '999px' && d.height === '32px')
    && !/<select/.test(screen.body),
    words(screen.body).slice(0, 160));

  // The words are in the panel's string table since the panel speaks more than English.
  const source = src('src/screens/Screen.tsx') + src('src/lib/i18n.ts');
  ok('…and the line W15 draws under the picture says what the link is doing while it is live',
    ['live screen', 'latency ', 'quality auto', 'no audio'].every((w) => source.includes(w))
    && !has(screen.body, 'live screen'),
    words(screen.body).slice(-120));

  // What each of these two asks a computer for, and what it drives with, is
  // held to `main` in one place for every carried screen — `test-divan.mjs`,
  // criterion 2. What is left here is the half of "unchanged" that is only
  // true of the remote screen: the key table it speaks and the frame it asks
  // for.
  let wasScreen = null;
  try {
    wasScreen = execFileSync('git', ['show', 'main:web/src/screens/Screen.tsx'],
      { cwd: web, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
  } catch { /* no git, or no main */ }
  if (wasScreen === null) console.log('  · no git to read main from: the key table was not compared');
  else {
    const keys = (t) => t.slice(t.indexOf('const KEYS'), t.indexOf('const MAX_ZOOM'));
    ok('the keyboard the remote screen speaks is the same table it always was',
      keys(wasScreen) === keys(src('src/screens/Screen.tsx')));
  }
  // The URL is built by `screenUrl` in lib/actions.ts, which also refuses to
  // build one for a token the computer has refused (lib/refusal.ts).
  ok('the picture is the same request it was, at the same quality',
    /screen\.jpg\?token=\$\{encodeURIComponent\(cfg\.token\)\}&w=\$\{w\}&q=72/.test(src('src/lib/actions.ts'))
    && /screenUrl\(slot\.cfg, w, displayRef\.current, tick\.current\)/.test(source));

  const machine = src('src/screens/Machine.tsx');
  ok('and both are still what those two rows open',
    /view === 'terminal'\) \{\s*return \(\s*<Terminal onPeek=\{onPeek\} onNewChat=\{onNewChat\} ticket=\{props\.ticket\}/.test(machine)
    && /view === 'screen'\) return <Screen \/>/.test(machine));
}

group('what is left of a plan');
{
  const NOW_S = 1_700_000_000;
  const w = (window, utilization, over = {}) => ({
    window, utilization, status: 'allowed', resets_at: null, at: NOW_S, ...over,
  });
  // The ring draws the fullest window; the card lists them in the plan's own
  // order. Those are two different answers to one report, and reading the ring
  // off the top of the card's list is how they used to be the same wrong one.
  const use = M.planUse([w('seven_day', 0.81), w('five_hour', 0.12)], NOW_S);
  ok('the ring draws the fullest window, not the first',
    use.top.key === 'seven_day' && use.top.share === 0.81);
  ok('…and the card lists them in the order the plan names them',
    use.windows.map((x) => x.key).join() === 'five_hour,seven_day');
  ok('amber from 60, red from 90',
    [M.limitTone(0.59), M.limitTone(0.6), M.limitTone(0.89), M.limitTone(0.9)].join()
      === 'plain,warn,warn,danger');
  // A sign-in nobody has spent has no reading at all. Drawn as a dash, not as
  // a ring at zero: the second is a measurement, and nobody took one.
  ok('nothing measured is not nothing used',
    M.planUse([], NOW_S).unknown === true && M.planUse([], NOW_S).top === null);
  ok('a window that refused a send and has not reset says the plan is spent',
    M.planUse([w('five_hour', 1, { status: 'rejected', resets_at: NOW_S + 60 })], NOW_S).spent
      === true
    && M.planUse([w('five_hour', 1, { status: 'rejected', resets_at: NOW_S - 60 })], NOW_S).spent
      === false);
  // The tool only reports during a turn, so a sign-in nobody has used for a
  // week still holds the last figure anybody saw. A window past its reset has
  // refilled: `35%` on a plan that reset ten days ago is a number about a
  // window that no longer exists.
  const old = M.planUse([w('seven_day', 0.35, { resets_at: NOW_S - 86_400 })], NOW_S);
  ok('a reading from before the window refilled is not drawn as current',
    old.top === null && old.unknown === true && old.lapsed === true
    && M.planUse([], NOW_S).lapsed === false);
  // Every window of one report is measured at the same instant, so one behind
  // the newest reading is a leftover the tool has stopped reporting.
  ok('a window the newest report left out is marked stale',
    M.planUse([w('five_hour', 0.2), w('seven_day', 0.3, { at: NOW_S - 600 })], NOW_S)
      .windows.map((x) => x.stale).join() === 'false,true');
  // The account picker says the same in words. 2 Dec 2026: a sign-in idle
  // since the day before was offered as `104% used`, its five hours long reset.
  ok('the account picker does not quote a window that has reset',
    F.accountRoom([w('five_hour', 1.04, { resets_at: NOW_S - 3600 }),
      w('seven_day', 0.31, { resets_at: NOW_S + 86_400 })], NOW_S) === '31% used');
}

group('how full the conversation is');
{
  const turns = [
    { usage: { context_tokens: 120_000, context_window: 1_000_000 } },
    { usage: { input_tokens: 5 } },
  ];
  // The newest turn that says: an older daemon's turns say nothing, and one of
  // those at the end of the list must not blank a figure an earlier turn gave.
  ok('the window is read off the newest turn that reports it',
    M.contextUse(turns, null).says === '120K of 1M' && M.contextUse(turns, null).share === 0.12);
  // The request in flight is newer than any finished turn.
  ok('…and what is in flight wins while there is one',
    M.contextUse(turns, 950_000).tone === 'danger'
    && M.contextUse(turns, 950_000).says === '950K of 1M');
  ok('nothing measured is nothing drawn, and a size nobody reported is not guessed',
    M.contextUse([{ usage: { input_tokens: 5 } }], null) === null
    && M.contextUse([], 42_000).window === null && M.contextUse([], 42_000).share === null);
}

group('a draft stays with the chat it was typed in');
{
  const DR = await load('src/lib/drafts.js');
  const d = DR.useDrafts.getState();
  const a = DR.draftKey('studio', 'c1');
  const b = DR.draftKey('studio', 'c2');
  d.setText(a, 'half a thought');
  // The composer is one component that stays mounted while the chat under it
  // changes: held there, this sentence was in the next chat's box, one Enter
  // from being sent to the wrong agent.
  ok('what is typed in one chat is not in the next one opened',
    DR.draftText(DR.useDrafts.getState(), a) === 'half a thought'
    && DR.draftText(DR.useDrafts.getState(), b) === '');
  ok('…and it is still there after a reload',
    JSON.parse(localStorage.getItem('rac.drafts.v1'))[a] === 'half a thought');
  DR.useDrafts.getState().setAttached(a, [{ path: '/tmp/x.png' }]);
  DR.useDrafts.getState().clear(a);
  ok('sending it leaves nothing behind',
    DR.draftText(DR.useDrafts.getState(), a) === ''
    && DR.draftAttached(DR.useDrafts.getState(), a).length === 0
    && !(a in JSON.parse(localStorage.getItem('rac.drafts.v1'))));
}

console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
