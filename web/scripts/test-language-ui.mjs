#!/usr/bin/env node
/** Every page of the panel in another language, read in a real browser.
 *
 *     CHROME=/path/to/chrome node scripts/test-language-ui.mjs
 *
 *  The panel is opened over the walk's made-up computers (`walk-harness.tsx`)
 *  with a marker pack: every key of the string table, its English wrapped in
 *  `«…»`. With that pack chosen, everything the panel itself writes is marked,
 *  so any visible text left without a marker is English written into a screen
 *  rather than read from the table. What the computers said (project names,
 *  ticket titles, chat titles, what a daemon reported) is data and stays as
 *  it came; it is told apart by being in the fixtures.
 *
 *  It also reads the pages with English chosen, and with the other language
 *  chosen but no pack, where not one marker may show: the English is the
 *  table's, exactly as it was.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch, web } from './walk-browser.mjs';

const { ok, done } = checker();

// ── the marker pack ─────────────────────────────────────────────────────────

const src = readFileSync(join(web, 'src/lib/i18n.ts'), 'utf8');
const a = src.indexOf('const en = {');
const z = src.indexOf('\n};', a);
// eslint-disable-next-line no-new-func
const en = new Function(`return ${src.slice(a + 'const en = '.length, z + 2)}`)();
const strings = Object.fromEntries(Object.entries(en).map(([k, v]) => [k, `«${v}»`]));
const MARKED = { tr: { 'web/i18n': { strings } } };

// ── what is data ────────────────────────────────────────────────────────────

/** Every string the fixtures hold that a person could have written: a title,
 *  a name, a sentence. A lone lowercase word is not taken from here — that is
 *  what a status looks like (`'running'`), and a status is the panel's to say. */
const FIXTURES = ['divan-fixture.js', 'panel-fixture.js', 'ticket-fixture.js', 'walk-harness.tsx']
  .map((f) => readFileSync(join(web, 'scripts', f), 'utf8'))
  // The step strip speaks the conversation's language, not the panel's
  // (`lib/steps.ts`, pack `web/steps`): an English chat's steps stay English.
  .concat(readFileSync(join(web, 'src/lib/steps.ts'), 'utf8')).join('\n');
const LITERALS = [...FIXTURES.matchAll(/'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`([^`$]*)`/g)]
  .map((m) => (m[1] ?? m[2] ?? m[3]).replace(/\\'/g, "'"))
  .filter((s) => /[A-Z0-9 .,:/@~-]/.test(s));
/** The fixtures' own string literals, read with the comments taken out (a
 *  backtick or an apostrophe in a comment throws the match above off by a
 *  paragraph), cut where `unmarked` cuts a line and into their capitalised
 *  words: what a lone unmarked word has to be one of to count as data. */
const PIECES = new Set([...FIXTURES.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')
  .matchAll(/'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"/g)]
  .map((m) => m[1] ?? m[2]).filter((l) => /[A-Z0-9 .,:/@~-]/.test(l))
  .flatMap((l) => l.split(/·|, | — |[()|:]/))
  .flatMap((x) => [x.trim(), ...x.trim().split(/\s+/).filter((w) => /^[A-Z]/.test(w))])
  .filter(Boolean));

/** The fixtures' lone words that are names, not states: the computers, the
 *  repositories, the tools and the values a tool takes as they are written
 *  on its command line. Also the terminal's own label (xterm's, not ours). */
const NAMES = new Set([
  'divan', 'studio', 'mini', 'laptop', 'quire', 'quire-api', 'hush', 'claude', 'codex', 'gemini', 'darwin',
  'low', 'medium', 'high', 'default', 'bypass', 'accept-edits', 'plan', 'subscription', 'max',
  'Terminal input', 'Ustabasi',
]);

const data = (piece) => {
  const p = piece.trim();
  if (!/[A-Za-z]{2,}/.test(p)) return true;
  if (NAMES.has(p) || NAMES.has(p.toLowerCase())) return true;
  // A date or a language name the browser wrote in the chosen locale (any
  // letter only Turkish has, a language tag).
  if (/[\u00e7\u011f\u0131\u00f6\u015f\u00fc\u00c7\u011e\u0130\u00d6\u015e\u00dc]/.test(p) || /^[a-z]{2}(-[A-Z]{2})?$|^[A-Z]{2}$/.test(p)) return true;
  if (/^\d{1,2} \p{L}+\.?( \d{4})?( \d{1,2}:\d{2})?$/u.test(p)) return true;
  // …and the same date cut at its clock's colon (`6 Dec 01`, of `6 Dec 01:43`).
  if (/^\d{1,2} \p{L}+\.?( \d{4})? \d{1,2}$/u.test(p)) return true;
  // A path, a model, a version, an address, a command, `daemon 0.9.0`. A
  // sentence that merely starts with a figure (`1 agent is running…`) is not.
  if (/^[~.…/]|[/@]|^v?\d+(\.\d+)+\b|^[a-z0-9]+(-[a-z0-9.]+)+$|^[a-z]+ v?\d[\d.]*$| --/.test(p)) return true;
  const lower = p[0].toLowerCase() + p.slice(1);
  // A lone word is data only where a fixture has it as a piece of its own: a
  // state word (`working`) found inside some sentence of a fixture is still
  // the panel's to say. A step going on is its words and an ellipsis.
  if (!/\s/.test(p)) return [p, lower].some((w) => PIECES.has(w) || PIECES.has(w.replace(/…$/, '')));
  return LITERALS.some((l) => l.includes(p) || l.includes(lower));
};

/** The pieces of a line that are not marked, split where the panel joins
 *  things (` · `, `, `, ` — `, brackets). */
const unmarked = (text) => {
  // Innermost first: a marked phrase may hold another (`«Back to «Board»»`).
  let s = String(text);
  for (let was = ''; was !== s;) { was = s; s = s.replace(/«[^«»]*»/g, '\u0000'); }
  return s.replace(/[«»]/g, '\u0000')
  .split(/\u0000|·|, | — |[()|:]/).map((x) => x.trim()).filter(Boolean);
};

// ── the pages ───────────────────────────────────────────────────────────────

const ROUTES = [
  ['dashboard', '/'], ['waiting', '/waiting'], ['project', '/p/quire'], ['project-dormant', '/p/hush'],
  ['board', '/p/quire/board'], ['project-chat', '/p/quire/chat/c1'], ['ticket', '/p/quire/c/k1'],
  ['chat', '/chats'], ['work', '/work'],
  ...['machines', 'executors', 'terminal', 'settings', 'screen', 'accounts', 'quota', 'admin', 'fleet',
      'projects', 'update', 'preferences', 'about'].map((v) => [`machine-${v}`, `/machine/${v}`]),
];
const FIXTURE_KINDS = ['busy', 'empty', 'running'];
/** The states the routes above do not reach (fixture `'states'`): the
 *  roster with an agent in every state, beside the chat it is in and in its
 *  own home chat; a chat window on a product's page whose chat is working; and a
 *  product with exactly one agent running that no agent row names. */
const WINDOW = `localStorage.setItem('rac.told', ${JSON.stringify(JSON.stringify({
  chats: [{ host: 'studio', chatId: 'c2', title: 'Safari login', at: 1 }], minimised: [], places: {} }))});`;
const STATES = [
  ['roster', '/chats', ''], ['roster-chat', '/chats/c1', ''],
  ['project-window', '/p/quire', WINDOW], ['project-one-running', '/p/quire', ''],
];
/** What opens over a page: a chip's menu, the command palette. */
const OVER = [
  ['dashboard-picker', '/', `document.querySelector('[data-picker="Agent"] button').click();`],
  ['dashboard-model', '/', `document.querySelector('[data-picker="Model"] button').click();`],
  ['dashboard-palette', '/', `window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true }));`],
];

/** Every visible line under the panel's root, and the names a screen reader
 *  hears (aria-label, title, placeholder). A text node that holds only half of
 *  a marked phrase (a figure drawn bold inside it) is read with its parent. */
const READ = `
  const vis = (el) => { for (let e = el; e && e !== document.documentElement; e = e.parentElement) {
    const s = getComputedStyle(e); if (s.display === 'none' || s.visibility === 'hidden') return false; } return true; };
  const balanced = (s) => (s.match(/«/g) || []).length === (s.match(/»/g) || []).length;
  const out = [];
  const w = document.createTreeWalker(document.getElementById('root'), NodeFilter.SHOW_TEXT);
  for (let n; (n = w.nextNode());) {
    let el = n.parentElement;
    if (!el || el.closest('script,style,code,pre,.xterm,svg,textarea') || !vis(el)) continue;
    let text = n.textContent;
    for (let i = 0; i < 4 && !balanced(text) && el.parentElement; i++) { text = el.textContent; el = el.parentElement; }
    if (text.trim()) out.push(text.replace(/\\s+/g, ' ').trim());
  }
  for (const el of document.querySelectorAll('#root [aria-label], #root [title], #root [placeholder]')) {
    for (const k of ['aria-label', 'title', 'placeholder']) { const v = el.getAttribute(k); if (v) out.push(v); }
  }
  return out;`;

const b = await launch('language');
try {
  await b.size(1440, false);
  const open = async (path, fixture, setup, act) => {
    await b.page('Page.navigate', { url: `${b.origin}/__blank.html` });
    await b.evaluate(`localStorage.clear(); sessionStorage.clear(); ${setup}
      sessionStorage.setItem('walk.fixture', ${JSON.stringify(fixture)});`);
    await b.page('Page.navigate', { url: b.origin + path });
    await b.settle();
    if (act) { await b.evaluate(act); await new Promise((r) => setTimeout(r, 400)); }
    return b.evaluate(READ);
  };
  const withPack = (lang) => `localStorage.setItem('rac.lang', ${JSON.stringify(lang)});
    localStorage.setItem('rac.langPacks', ${JSON.stringify(JSON.stringify(MARKED))});`;

  console.log('── the other language chosen, with a pack that marks every key');
  const english = new Map();
  let pages = 0;
  const visits = [
    ...ROUTES.flatMap(([name, path]) => FIXTURE_KINDS.map((fixture) => [name, path, fixture, null, 1440])),
    ...OVER.map(([name, path, act]) => [name, path, 'busy', act, 1440]),
    ...ROUTES.map(([name, path]) => [`${name} (phone)`, path, 'busy', null, 390]),
    ...STATES.map(([name, path, extra]) => [name, path, 'states', null, 1440, extra]),
  ];
  for (const [name, path, fixture, act, width, extra = ''] of visits) {
    await b.size(width, width < 600);
    const lines = await open(path, fixture, withPack('tr') + extra, act);
    pages++;
    for (const line of lines) {
      for (const piece of unmarked(line)) {
        if (!data(piece) && !english.has(piece)) english.set(piece, `${name}/${fixture}: ${line.slice(0, 120)}`);
      }
    }
  }
  ok(`${pages} pages read; every word the panel writes on them comes from the string table`,
    english.size === 0, [...english.entries()].map(([p, w]) => `"${p}" in ${w}`).join('\n    '));
  b.drain();
  await b.size(1440, false);

  console.log('── English chosen, or no pack: the table\'s own English, no marker anywhere');
  const marked = [];
  for (const [name, path] of ROUTES) {
    for (const [what, setup] of [['English chosen', withPack('en')],
      ['Turkish chosen, no pack', `localStorage.setItem('rac.lang', 'tr');`]]) {
      const lines = await open(path, 'busy', setup);
      const hit = lines.find((l) => /[«»]/.test(l));
      if (hit) marked.push(`${name} (${what}): ${hit.slice(0, 120)}`);
    }
  }
  ok(`${ROUTES.length * 2} pages with English chosen or no pack show no marked word`, !marked.length,
    marked.join('\n    '));
} finally {
  b.close();
}
process.exit(done());
