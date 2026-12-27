#!/usr/bin/env node
/** Every route of the panel in a real browser, Night and Day, desktop and phone
 *  width; Back, reload and cold open for every page type; the HANDOVER §2 rules
 *  read off the built pages; and the panel over a computer with nothing on it.
 *
 *     CHROME=/path/to/chrome node scripts/test-walk-ui.mjs
 *
 *  Pictures go to $USTABASI_SHOTS when it is set, else .test-build/walk/shots. */
import { mkdirSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { checker, launch, web } from './walk-browser.mjs';
import { AUDIT } from './walk-audit.js';

const { ok, done } = checker();
const b = await launch('walk');
const shots = process.env.USTABASI_SHOTS || join(b.build, 'shots');
mkdirSync(shots, { recursive: true });

const ROUTES = [
  ['dashboard', '/'], ['waiting', '/waiting'],
  ['project', '/p/quire'], ['project-dormant', '/p/hush'], ['board', '/p/quire/board'],
  ['project-chat', '/p/quire/chat/c1'], ['ticket', '/p/quire/c/k1'],
  ['chat', '/chats'], ['company-board', '/board'], ['company-board-item', '/board/i66'],
  ...['machines', 'executors', 'terminal', 'settings', 'screen', 'accounts', 'quota', 'admin', 'fleet',
      'projects', 'update', 'preferences'].map((v) => [`machine-${v}`, `/machine/${v}`]),
];
/** Things that open over a page and are not a route of their own. */
const OVER = [
  ['dashboard-picker', '/', `[...document.querySelectorAll('button')].find((e) => e.getAttribute('aria-label') === 'Agent: Hermes').click();`],
  ['dashboard-palette', '/', `window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true }));`],
  ['company-board-new', '/board', `document.querySelector('.dv-cb-add').click();`],
];
const THEMES = [['dark', 'night'], ['light', 'day']];
const WIDTHS = [1440, 390];
const audit = (phone) => b.evaluate(AUDIT.replace('__PHONE__', String(phone)));
const found = { blur: [], contrast: [], small: [], unlabelled: [], emoji: [] };
const keep = (where, res) => { for (const k of Object.keys(found)) for (const x of res[k]) found[k].push(`${where}: ${x}`); };

try {
  console.log('── every route, Night and Day, 1440 and 390 wide');
  const problems = [];
  const missing = [];
  let pictures = 0;
  for (const width of WIDTHS) {
    const phone = width < 600;
    await b.size(width, phone);
    for (const [theme, word] of THEMES) {
      for (const [name, path, act] of [...ROUTES, ...OVER]) {
        await b.cold(path, { theme });
        if (act) { await b.evaluate(act); await new Promise((r) => setTimeout(r, 400)); }
        const drawn = await b.evaluate(`return document.getElementById('root').dataset.theme === ${JSON.stringify(theme)}
          && !!document.querySelector('.dv-topline') && !document.body.textContent.includes('Something went wrong');`);
        if (!drawn) missing.push(`${name} ${word} ${width}`);
        // The picture first: the audit scrolls every press into view to hit-test it.
        await b.shot(join(shots, `web-${name}-${word}-${width}.png`), width, phone);
        keep(`${name} ${word} ${width}`, await audit(phone));
        pictures++;
        for (const p of b.drain()) problems.push(`${name} ${word} ${width}: ${p}`);
      }
    }
  }
  ok(`${ROUTES.length} routes and ${OVER.length} overlays drew in both themes at both widths, ${pictures} pictures saved`,
    !missing.length && pictures === (ROUTES.length + OVER.length) * 4, missing.join('\n    '));
  ok('zero console errors and zero uncaught exceptions on the walk', !problems.length, problems.slice(0, 20).join('\n    '));

  console.log('── Back, reload and cold open, for every page type');
  await b.size(1440, false);
  const at = () => b.evaluate('return location.pathname;');
  const mark = (js) => b.evaluate(`return !!(${js});`);
  /** A press on the first `css` match whose name starts with `text`. A link the
   *  panel does not catch is a real navigation, and is waited out like one. */
  const press = async (css, text) => {
    const found = await b.evaluate(`
      const el = [...document.querySelectorAll(${JSON.stringify(css)})].find((e) =>
        (e.getAttribute('aria-label') || e.textContent).trim().startsWith(${JSON.stringify(text)}));
      if (!el) return false; setTimeout(() => el.click(), 0); return true;`);
    await new Promise((r) => setTimeout(r, 500));
    await b.settle();
    return found;
  };
  const back = async () => { await b.evaluate('setTimeout(() => history.back(), 0);'); await new Promise((r) => setTimeout(r, 500)); await b.settle(); };
  const machineTab = (label) => `[...document.querySelectorAll('[aria-label="Machine"] [aria-pressed="true"]')].some((e) => e.textContent.trim().startsWith(${JSON.stringify(label)}))`;
  const PAGES = [
    // type, where it is, what says it is there, how it is reached, from where
    ['dashboard', '/', `document.querySelector('h1.dv-greet')`, null, null],
    ['project', '/p/quire', `document.querySelector('h1')?.textContent.trim() === 'Quire' && !!document.querySelector('[data-counts]') && !!document.querySelector('[data-project-page] .dv-chatlist')`, ['a[data-tile]', 'Q'], '/'],
    ['board', '/p/quire/board', `document.body.textContent.includes('No board yet')`, ['a[href="/p/quire/board"]', 'Open board'], '/p/quire'],
    ['ticket', '/p/quire/c/k1', `document.querySelector('h1')?.textContent.trim() === 'Webhook retry policy'`, ['[data-row="k1"]', ''], '/p/quire'],
    ['chat', '/chats/c1', `document.querySelector('textarea[name="composer"]')`, ['.dv-topline button', 'Chats'], '/'],
    ['waiting', '/waiting', `/answer|task|Nothing/.test(document.querySelector('h1')?.textContent ?? '')`, ['a[href="/waiting"]', 'See all'], '/'],
    // The line's machine count opens a box of them; Machines is its foot.
    ['machine › machines', '/machine/machines', machineTab('Accounts'), async () => (await press('[data-sys="machines"]', ''))
      && press('[data-all-machines]', 'All machines'), '/'],
    ['machine › accounts', '/machine/accounts', machineTab('Accounts'), ['[aria-label="Machine"] button', 'Accounts'], '/machine/machines'],
    ['machine › terminal', '/machine/terminal', machineTab('Terminal'), ['[aria-label="Machine"] button', 'Terminal'], '/machine/machines'],
    ['machine › settings', '/machine/settings', machineTab('Settings'), ['[aria-label="Machine"] button', 'Settings'], '/machine/machines'],
  ];
  const where = Object.fromEntries(PAGES.map(([, path, js]) => [path, js]));
  // With two computers paired, a page about one of them names it:
  // /machine/terminal is written back as /machine/on/<name>/terminal.
  const lands = (path, got) => got === path
    || (path.startsWith('/machine/') && new RegExp(`^/machine/on/[^/]+/${path.slice(9)}$`).test(got));
  for (const [type, path, js, via, from] of PAGES) {
    await b.cold(path);
    const coldOk = lands(path, await at()) && await mark(js);
    await b.reload();
    const reloadOk = lands(path, await at()) && await mark(js);
    let backOk = true;
    let detail = '';
    if (via) {
      await b.cold(from);
      const pressed = typeof via === 'function' ? await via() : await press(...via);
      const arrived = pressed && lands(path, await at()) && await mark(js);
      await back();
      const returned = (await at()) === from && await mark(where[from]);
      backOk = arrived && returned;
      detail = `pressed ${pressed}, arrived ${arrived}, back to ${await at()}`;
    }
    ok(`${type}: cold open and reload land on ${path}${via ? `, and Back from it returns to ${from}` : ''}`,
      coldOk && reloadOk && backOk, `cold ${coldOk}, reload ${reloadOk}, ${detail}`);
  }
  // Branches are gone from the panel (ustabasi #147). The product page names
  // none of Quire's branches and links to no branch page, its repositories
  // are on it, and an address kept to the old branch tab or a branch's page
  // opens the product instead — cold, on reload, and with Back behind it.
  const noBranch = `!document.querySelector('a[href*="/branches"], a[href*="/b/"], [data-branch], [title^="Everything on"]')
    && !document.body.innerText.includes('Branches')
    && ![...document.querySelectorAll('a')].some((a) => a.textContent.trim() === 'Repositories')`;
  const product = `${where['/p/quire']} && document.querySelectorAll('aside [data-repos] [data-repo]').length > 0
    && document.querySelector('aside').innerText.includes('Still open') && ${noBranch}`;
  await b.cold('/p/quire');
  ok('the product page draws no branch section, link or picker, and keeps its board, chats, Still open and repositories',
    await mark(product));
  for (const old of ['/p/quire/branches', '/p/quire/b/Engineering', '/p/quire/b/SEO']) {
    await b.cold(old);
    const coldOk = (await at()) === '/p/quire' && await mark(product);
    await b.reload();
    const reloadOk = (await at()) === '/p/quire' && await mark(product);
    ok(`an old branch address ${old} opens the product page, and a reload keeps it there`,
      coldOk && reloadOk, `cold ${coldOk}, reload ${reloadOk}, at ${await at()}`);
  }
  // …and from it, the board and a task in progress are reached and left as before.
  // Pressed as a person presses (`userGesture`): Chrome skips, on Back, an
  // entry whose page pushed history with nobody touching it, so presses made
  // by script alone would walk Back past the product page.
  const tap = async (css, text) => {
    const r = await b.page('Runtime.evaluate', { userGesture: true, returnByValue: true, expression: `(() => {
      const el = [...document.querySelectorAll(${JSON.stringify(css)})].find((e) =>
        (e.getAttribute('aria-label') || e.textContent).trim().startsWith(${JSON.stringify(text)}));
      if (!el) return false; el.click(); return true; })()` });
    await new Promise((res) => setTimeout(res, 500));
    await b.settle();
    return r.result?.value === true;
  };
  await b.cold('/p/quire/b/Engineering');
  const toBoard = await tap('a[href="/p/quire/board"]', 'Open board') && (await at()) === '/p/quire/board'
    && await mark(where['/p/quire/board']);
  await back();
  const backBoard = (await at()) === '/p/quire';
  const toTask = await tap('[data-row="k1"]', '') && (await at()) === '/p/quire/c/k1'
    && await mark(where['/p/quire/c/k1']);
  await back();
  const backAt = await at();
  const backProduct = backAt === '/p/quire' && await mark(product);
  ok('from an old branch link: product → board (Plane) and back, product → task and back to the product page',
    toBoard && toTask && backBoard && backProduct, JSON.stringify({ toBoard, toTask, backBoard, backProduct, backAt }));

  const bad = b.drain();
  ok('no console errors while going back and forth', !bad.length, bad.join('\n    '));

  console.log('── HANDOVER §2 over every built page, both themes');
  ok('no element has a backdrop-filter', !found.blur.length, found.blur.slice(0, 10).join('\n    '));
  ok('no text is under 4.5:1 against its surface', !found.contrast.length, found.contrast.slice(0, 15).join('\n    '));
  ok('no interactive element is under 44px on the phone layout', !found.small.length, found.small.slice(0, 15).join('\n    '));
  ok('every icon-only button and every field has an accessible name', !found.unlabelled.length, found.unlabelled.slice(0, 10).join('\n    '));
  ok('no emoji in what the panel says', !found.emoji.length, found.emoji.slice(0, 10).join('\n    '));
  const sheets = readdirSync(b.build).filter((f) => f.endsWith('.css')).map((f) => readFileSync(join(b.build, f), 'utf8')).join('');
  const declared = (sheets.match(/backdrop-filter\s*:\s*[^;}]+/g) ?? []).filter((d) => !/:\s*none/.test(d));
  ok('…and no stylesheet declares one', !declared.length, declared.join(' '));

  console.log('── no sample figure from the handover, and the empty sentences');
  const SAMPLE = ['mac-studio', 'macbook-air', '4 Jan 2026', 'Exam info pages', 'resets in 2d', 'Safari 17', '12 open',
    '6 done this month', 'Show 4 more', '2 answers, 1 task', 'Quiet for 5 weeks', 'Quiet for 2 months', '14m ago',
    'isghocam', 'babysee', 'Lesson search', 'Paywall copy', 'Certificate PDF', 'safari-e2e', '12 passed', '#112',
    'resume 05:03', 'testing 3/4', '3/4 checks'];
  const code = (file) => readFileSync(file, 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`])\/\/.*$/gm, '$1').replace(/\{\s*\}/g, '');
  const files = [];
  const walk = (dir) => { for (const f of readdirSync(dir)) { const p = join(dir, f); if (statSync(p).isDirectory()) walk(p); else if (/\.(tsx?|css)$/.test(f)) files.push(p); } };
  // The phone's design gallery is a development route that turns away in a
  // release build; it holds the parts' names, not data.
  for (const dir of ['src', '../app/src', '../app/app']) walk(join(web, dir));
  const hits = files.filter((f) => !f.endsWith('divan-gallery.tsx'))
    .flatMap((f) => SAMPLE.filter((s) => code(f).includes(s)).map((s) => `${relative(web, f)}: ${s}`));
  ok(`none of ${SAMPLE.length} sample values from the frames is in the code of either client`, !hits.length, hits.join('\n    '));

  const empty = async (path) => { await b.cold(path, { fixture: 'empty' }); return b.evaluate('return document.body.innerText;'); };
  const dash = await empty('/');
  ok('an empty computer: the Dashboard says nothing waits and draws no Needs you, and no figure of its own',
    /Nothing needs you|nothing is stuck/i.test(dash) && !/Needs you\n/.test(dash) && !/\b\d+\s+working\b/.test(dash), dash.slice(0, 400));
  const wait = await empty('/waiting');
  ok('…Waiting on you says so in one sentence', /Nothing is waiting on you|Nothing waits/i.test(wait), wait.slice(0, 300));
  // The Terminal opens on a shell; its wall of chats is one press away.
  await b.cold('/machine/terminal', { fixture: 'empty' });
  const term = await b.evaluate(`[...document.querySelectorAll('[role="radio"]')].find((r) => r.textContent === 'Chats')?.click();
    await new Promise((r) => setTimeout(r, 300)); return document.body.innerText;`);
  ok('…the Terminal’s wall of chats says no chat has been started', /No chat has been started anywhere/.test(term), term.slice(0, 300));
  const chats = await empty('/chats');
  const box = await b.evaluate(`return !!document.querySelector('[data-first-word] textarea[name="composer"]');`);
  ok('…and the Chat place opens a chat’s own box to write in, with no conversation invented', /(What's up|What are we building today|Where were we|What's on your mind|Ready when you are|Where do we start)/.test(chats) && box && !/Webhook retry policy/.test(chats), chats.slice(0, 300));
  const emptyBad = b.drain();
  ok('…with no console errors', !emptyBad.length, emptyBad.join('\n    '));
} finally {
  b.close();
}
process.exit(done());
