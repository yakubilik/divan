#!/usr/bin/env node
/** A widget tool call is drawn in the panel as its card (`components/Widget.tsx`).
 *
 *  Every card renders through the real Timeline from the phone's fixtures; a
 *  call not answered yet, refused, or whose input (an optional field included)
 *  has the wrong shape stays a step, and so does a card that throws; a link
 *  that is not http(s) is text; an option clicked is sent through the screen's
 *  send, held only until it is accepted, and an answered card stays closed. */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';
const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'widgets');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), ['src/components/Timeline.tsx', 'src/components/Widget.tsx', 'src/lib/timeline.ts', 'src/vite-env.d.ts', '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck'], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => spec.endsWith('.js') ? m : `${a}${spec}.js${z}`));
}
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement, localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true });
const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const { Timeline } = await import(pathToFileURL(join(out, 'src/components/Timeline.js')));
const { Widget } = await import(pathToFileURL(join(out, 'src/components/Widget.js')));
const { apply } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')));
const root = createRoot(document.getElementById('root'));
const F = JSON.parse(readFileSync(join(web, '..', 'app', 'scripts', 'fixtures', 'widgets.json'), 'utf8'));

let seq = 0;
const ev = (event, data) => ({ event, seq: ++seq, ts: seq, chat_id: 'c', data });
const call = (tool, input, bad = false) => {
  const id = `x${seq}`;
  return [ev('tool.use', { id, tool, input }), ev('tool.result', { id, output: bad ? 'Not shown' : 'Shown', is_error: bad })];
};
const P = 'mcp__divan-widgets__';
const keys = Object.keys(F);
const events = keys.flatMap((k) => call(P + (k.startsWith('chart_') ? 'chart_display_v0' : k), F[k]));
let items = events.reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {} })));
const cards = document.querySelectorAll('[data-widget]').length;
const text = document.getElementById('root').textContent;
// Every card names itself, frame or not (links, pictures).
assert.equal(cards, keys.length, `cards drawn: ${cards}`);
for (const word of ['Shakshuka', 'Capitals of Europe', 'Monthly visitors', 'Moving Thursday', 'Lisbon', 'PostgreSQL',
                    'Pair the phone', 'Download Python', 'Which plan', 'Porto', 'Coffee nearby', 'Onde fica', 'A placeholder from a url']) {
  assert.ok(text.includes(word), word);
}
assert.ok(document.querySelectorAll('svg path').length >= 4, 'the donut is drawn');

// Not drawable, or refused: a step like any other tool call.
items = [...call(P + 'recipe_display_v0', { title: 'x', ingredients: [], steps: [] }),
         ...call(P + 'message_compose_v1', { body: 'Refused draft' }, true)].reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {} })));
assert.equal(document.querySelectorAll('[data-widget]').length, 0);
assert.ok(!document.getElementById('root').textContent.includes('Refused draft'));

// Not answered yet: a step until the server has checked the input.
items = [ev('tool.use', { id: 'r', tool: P + 'recipe_display_v0', input: F.recipe_display_v0 })].reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {} })));
assert.equal(document.querySelectorAll('[data-widget]').length, 0, 'a running call is not a card yet');

// A wrong-typed optional field: a step, and the panel still standing.
const quiet = console.error; console.error = () => {};
items = [...call(P + 'message_compose_v1', { body: 'Typed wrong', to: 'sam@example.com' }),
         ...call(P + 'weather_display_v0', { location: 'Oslo', current: { temp: 3 }, hourly: 'sunny' })].reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {} })));
assert.equal(document.querySelectorAll('[data-widget]').length, 0, 'malformed optional fields are steps');
// …and a card that throws anyway is its step, not "The panel stopped".
const { CardBoundary } = await import(pathToFileURL(join(out, 'src/components/Widget.js')));
const Throws = () => { throw new Error('unforeseen'); };
await act(async () => root.render(h(CardBoundary, { fallback: h('p', null, 'the step') }, h(Throws))));
assert.equal(document.getElementById('root').textContent, 'the step');
console.error = quiet;

// A link that is not http(s) is text: nothing the panel's origin would run.
await act(async () => root.render(h(Widget, { tool: P + 'link_preview_display_v0', shown: true, hostKey: 'h',
  input: { links: [{ url: 'javascript:alert(document.cookie)', title: 'Bad' }, { url: 'https://example.org/ok', title: 'Good' }] } })));
const hrefs = [...document.querySelectorAll('a')].map((a) => a.getAttribute('href'));
assert.deepEqual(hrefs, ['https://example.org/ok']);
assert.ok(document.getElementById('root').textContent.includes('Bad'), 'the bad one is still shown, as text');

// An option clicked is the person's next message, through the screen's send.
const opts = F.options_card_display_v0;
const OPT = P + 'options_card_display_v0';
const sent = [];
let fail = false;
const onSend = async (t) => { sent.push(t); if (fail) throw Object.assign(new Error('offline'), { code: 'not_connected' }); };
await act(async () => root.render(h(Widget, { tool: P + 'options_card_display_v0', input: opts, shown: true, hostKey: 'h', onSend })));
fail = true;
await act(async () => document.querySelector('[data-option="1"]').click());
assert.deepEqual(sent, ['SQLite']);
assert.ok(document.querySelector('[role="alert"]'), 'a failed send says so');
assert.ok(!document.querySelector('[data-option="0"]').disabled, 'and the card is open again');
fail = false;
await act(async () => document.querySelector('[data-option="1"]').click());
assert.deepEqual(sent, ['SQLite', 'SQLite']);
assert.ok(document.querySelector('[data-option="0"]').disabled, 'one choice only, once accepted');
// Answered in the conversation (a reload): closed, with the answer marked.
items = [...call(P + 'options_card_display_v0', opts), ev('message.user', { text: 'SQLite', attachments: [] })]
  .reduce((acc, e) => apply(acc, e), []);
sent.length = 0;
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {}, onSend })));
assert.ok([...document.querySelectorAll('[data-option]')].every((b) => b.disabled), 'an answered card stays closed');
await act(async () => document.querySelector('[data-option="0"]').click());
assert.deepEqual(sent, []);
// Two cards, one reply: it answers the later card only; the earlier is closed, nothing picked.
items = [...call(OPT, opts), ...call(OPT, opts), ev('message.user', { text: 'SQLite', attachments: [] })]
  .reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {}, onSend })));
const cardsNow = [...document.querySelectorAll('[data-widget]')];
assert.equal(cardsNow.length, 2);
assert.ok([...document.querySelectorAll('[data-option]')].every((b) => b.disabled), 'both closed');
const marked = (card) => [...card.querySelectorAll('[data-option]')].map((b) => b.hasAttribute('data-picked'));
assert.ok(!marked(cardsNow[0]).some(Boolean), 'the earlier card has nothing picked');
assert.deepEqual(marked(cardsNow[1]), [false, true, false], 'the later card shows the reply');
// Not answered yet: open.
items = call(P + 'options_card_display_v0', opts).reduce((acc, e) => apply(acc, e), []);
await act(async () => root.render(h(Timeline, { hostKey: 'h', items, onRespond: async () => {}, onSend })));
assert.ok(!document.querySelector('[data-option="0"]').disabled);

// A step's timer, read off the clock: the clock here is ours. Its name says
// what a press does; a hidden tab gets no ticks and the timer still ends on
// time; its state is the recipe's, so cooking mode and the list share it; its
// end is said once to a screen reader.
const realNow = Date.now;
let NOW = 1_800_000_000_000;
Date.now = () => NOW;
const showTab = async () => act(async () => { document.dispatchEvent(new window.Event('visibilitychange')); });
await act(async () => root.render(h(Widget, { tool: P + 'recipe_display_v0', input: F.recipe_display_v0, shown: true, hostKey: 'h' })));
const tb = (i = 0) => document.querySelectorAll('.dv-wg-timer')[i];
assert.equal(tb().getAttribute('data-state'), 'idle');
assert.equal(tb().getAttribute('aria-label'), 'Start a 5:00 timer');
assert.ok(!document.querySelector('.dv-wg-reset'), 'nothing to reset yet');
await act(async () => tb().click());
assert.equal(tb().getAttribute('data-state'), 'running');
assert.equal(tb().getAttribute('aria-label'), 'Pause the timer, 5:00 left');
assert.ok(tb().querySelector('svg circle'), 'a ring of what is left');
// Two minutes in a background tab, not one tick: shown again, it is where the clock says.
NOW += 125_000;
await showTab();
assert.equal(tb().getAttribute('aria-label'), 'Pause the timer, 2:55 left');
// Into cooking mode and around it: the same timer, still running.
const press = async (label) => {
  const b = [...document.querySelectorAll('button')].find((x) => x.textContent === label || x.getAttribute('aria-label') === label);
  assert.ok(b, label);
  await act(async () => b.click());
};
await press('Start cooking');
assert.equal(tb().getAttribute('data-state'), 'running', 'cooking mode shows the running timer');
assert.ok(tb().classList.contains('dv-wg-timer--big'));
await press('Next');
assert.equal(tb().getAttribute('data-state'), 'idle', 'step 2 has its own');
await press('Back');
assert.equal(tb().getAttribute('aria-label'), 'Pause the timer, 2:55 left');
await press('Leave cooking mode');
assert.equal(tb(0).getAttribute('data-state'), 'running', 'and the list shows it running too');
// Paused, it keeps what was left however long it waits.
await act(async () => tb().click());
NOW += 600_000;
await showTab();
assert.equal(tb().getAttribute('aria-label'), 'Resume the timer, 2:55 left');
await act(async () => tb().click());
NOW += 176_000;
await showTab();
assert.equal(tb().getAttribute('data-state'), 'done');
assert.equal(tb().getAttribute('aria-label'), 'Timer done. Start it again');
// Said a moment later, after the region was emptied: heard even when it is
// the same words as last time.
await act(async () => { await new Promise((r) => setTimeout(r, 120)); });
assert.equal([...document.querySelectorAll('[role="status"]')].map((x) => x.textContent).join(''), 'Step 1: timer finished');
await act(async () => document.querySelector('.dv-wg-reset').click());
assert.equal(tb().getAttribute('data-state'), 'idle');
// Not monospace: the card's own type with figures that do not jump.
assert.ok(!/monospace|Mono/.test(tb().getAttribute('style') ?? ''));
Date.now = realNow;

// The quiz keeps its place when the flashcards are looked at.
await act(async () => root.render(h(Widget, { tool: P + 'quiz_display_v0', input: F.quiz_display_v0, shown: true, hostKey: 'h' })));
await act(async () => document.querySelector('[data-option="1"]').click());
await press('Next');
assert.ok(document.getElementById('root').textContent.includes('Question 2 of 2'));
await press('Flashcards');
await press('Next');
assert.ok(document.getElementById('root').textContent.includes('2 / 2'));
await press('Quiz');
assert.ok(document.getElementById('root').textContent.includes('Question 2 of 2'), 'the quiz is where it was');
await press('Flashcards');
assert.ok(document.getElementById('root').textContent.includes('2 / 2'), 'and so are the cards');

// Start cooking: one step at a time, its timer with it, and back to the card.
await act(async () => root.render(h(Widget, { tool: P + 'recipe_display_v0', input: F.recipe_display_v0, shown: true, hostKey: 'h' })));
await press('Start cooking');
assert.ok(document.getElementById('root').textContent.includes('Step 1 of 4'));
assert.equal(document.activeElement?.textContent, 'Step 1 of 4', 'focus moves to the step');
assert.ok(document.querySelector('.dv-wg-timer--big'), 'the step has its timer');
for (let k = 0; k < 3; k++) await press('Next');
assert.ok(document.getElementById('root').textContent.includes('Step 4 of 4'));
await press('Done');
assert.ok(document.getElementById('root').textContent.includes('Ingredients'), 'back to the card');
await press('Start cooking');
await press('Leave cooking mode');
assert.ok(document.getElementById('root').textContent.includes('Ingredients'));
assert.equal(document.activeElement?.textContent, 'Start cooking', 'and back to where it was');

// The quiz is checked here.
await act(async () => root.render(h(Widget, { tool: P + 'quiz_display_v0', input: F.quiz_display_v0, shown: true, hostKey: 'h' })));
await act(async () => document.querySelector('[data-option="1"]').click());
assert.ok(document.getElementById('root').textContent.includes('Lisbon has been the capital'), 'explanation after an answer');

// In the person's language: every word through the panel's table and its
// pack, English where the pack has none, figures and days written that way.
// The pack is a stand-in (its words are marked, not translated): what is
// checked is that the card asks for them.
const I18N = await import(pathToFileURL(join(out, 'src/lib/i18n.js')));
const LANG = await import(pathToFileURL(join(out, 'src/lib/lang.js')));
await act(async () => LANG.resetPacks({ tr: { 'web/i18n': { strings: {
  wgServings: 'XX-Servings', wgIngredients: 'XX-Ingredients', wgStartCooking: 'XX-Start', wgTimerStart: 'XX-start {t}',
  wgQuiz: 'XX-Quiz', wgFlashcards: 'XX-Cards', wgQuestionOf: 'XX {n}/{total}', copy: 'XX-Copy', wgOpenMail: 'XX-Mail',
} } } }));
await act(async () => I18N.setLangPref('tr'));
await act(async () => root.render(h(Widget, { tool: P + 'recipe_display_v0', input: F.recipe_display_v0, shown: true, hostKey: 'h' })));
let said = document.getElementById('root').textContent;
assert.ok(said.includes('XX-Servings') && said.includes('XX-Ingredients') && said.includes('XX-Start'), said.slice(0, 200));
assert.ok(said.includes('Steps'), 'a word the pack lacks is English');
assert.equal(document.querySelector('.dv-wg-timer').getAttribute('aria-label'), 'XX-start 5:00');
assert.equal(document.querySelector('[data-widget]').getAttribute('lang'), 'tr', 'casing follows the language');
const half = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 2 }).format(0.5);
assert.ok(said.includes(`${half} tsp`), `amounts in the language's figures: ${half}`);
await act(async () => root.render(h(Widget, { tool: P + 'quiz_display_v0', input: F.quiz_display_v0, shown: true, hostKey: 'h' })));
said = document.getElementById('root').textContent;
assert.ok(said.includes('XX-Quiz') && said.includes('XX-Cards') && said.includes('XX 1/2'), said.slice(0, 200));
await act(async () => root.render(h(Widget, { tool: P + 'message_compose_v1', input: F.message_compose_v1, shown: true, hostKey: 'h' })));
said = document.getElementById('root').textContent;
assert.ok(said.includes('XX-Copy') && said.includes('XX-Mail'));
const weather = { location: 'Oslo', current: { temp: 3 }, hourly: [{ time: '2026-12-07T14:00', temp: 2 }], daily: [{ day: '2026-12-07', high: 4, low: 1 }] };
await act(async () => root.render(h(Widget, { tool: P + 'weather_display_v0', input: weather, shown: true, hostKey: 'h' })));
said = document.getElementById('root').textContent;
const wd = new Date(2026, 11, 7, 12).toLocaleDateString('tr-TR', { weekday: 'short' });
const hr = new Date(2026, 11, 7, 14).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' });
assert.ok(said.includes(wd) && said.includes(hr), `an ISO day and hour in the language: ${wd} ${hr}`);
await act(async () => { I18N.setLangPref('en'); LANG.resetPacks({}); });

// Remote http(s) pictures in cards show their host first and load only when
// clicked; files on the paired computer load straight away.
const { useFleet } = await import(pathToFileURL(join(out, 'src/lib/fleet.js')));
useFleet.setState({ hosts: { h: { cfg: { host: '127.0.0.1', port: 8790, token: 't', name: 'local' } } } });
await act(async () => root.render(h(Widget, { tool: P + 'image_display_v0', shown: true, hostKey: 'h',
  input: { images: [{ src: 'https://cdn.example.org/cat.png', caption: 'Remote cat' }, { src: '/tmp/local.png', caption: 'Local cat' }] } })));
assert.equal(document.querySelectorAll('img').length, 1, 'only the computer file draws an img before a click');
const loadBtn = document.querySelector('[data-remote-image]');
assert.ok(loadBtn && loadBtn.textContent.includes('cdn.example.org'), 'the remote picture names its host');
await act(async () => loadBtn.click());
assert.equal(document.querySelectorAll('img').length, 2, 'clicking the host loads the remote picture');
await act(async () => root.render(h(Widget, { tool: P + 'link_preview_display_v0', shown: true, hostKey: 'h',
  input: { links: [{ url: 'https://example.org/post', title: 'Post', image: 'https://img.example.org/thumb.png' }] } })));
assert.equal(document.querySelectorAll('img').length, 0, 'link preview waits for a click before loading a remote thumbnail');
await act(async () => document.querySelector('[data-remote-image]').click());
assert.equal(document.querySelectorAll('img').length, 1, 'clicking the thumbnail host loads it');

await act(async () => root.unmount());
rmSync(out, { recursive: true, force: true });
console.log('widget cards: ok');
process.exit(0);
