/** A widget tool call is drawn as its card (`src/components/widget.tsx`).
 *
 *   · the decision is one pure file kept twice, byte for byte, for the phone
 *     and the panel (`src/widgets.ts`, `web/src/lib/widgets.ts`);
 *   · a call is a card only once the server answered it without an error and
 *     every field it reads has the type it reads (an optional one included);
 *     otherwise it is the ordinary tool row, and a card that throws anyway is
 *     the tool row too;
 *   · a link opens only over http(s);
 *   · an options card's answer is read from the conversation, not kept by it;
 *   · every card renders from its minimal input, in both themes, and says what
 *     it was given;
 *   · a tap on an option is sent as the person's message, its label as the text;
 *   · a card is never folded into "Ran 3 tools" with the steps around it;
 *   · the sums: servings scale amounts, a draft opens in Mail addressed.
 *
 *  Run: node scripts/test-widgets.cjs
 */
const fs = require('fs');
const path = require('path');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const W = require(path.join(root, 'src/widgets.ts'));
const F = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/widgets.json'), 'utf8'));
const { Widget } = require(path.join(root, 'src/components/widget.tsx'));
const { buildTimeline } = require(path.join(root, 'src/timeline.ts'));

let failed = 0;
const check = (name, ok, detail = '') => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok || !detail ? '' : `\n     ${detail}`}`);
  if (!ok) failed++;
};

// ── one file, two copies ─────────────────────────────────────────────────────
const web = path.join(root, '..', 'web', 'src', 'lib', 'widgets.ts');
check('the phone and the panel decide with the same file',
  fs.readFileSync(path.join(root, 'src/widgets.ts'), 'utf8') === fs.readFileSync(web, 'utf8'));

// ── the smallest input each card takes ──────────────────────────────────────
const P = W.WIDGET_PREFIX;
const MINIMAL = {
  chart_display_v0: [{ type: 'bar', labels: ['Jan', 'Feb'], series: [{ name: 'Sales', values: [3, 5] }] }, 'Sales'],
  quiz_display_v0: [{ questions: [{ question: 'Two plus two?', options: ['3', '4'], answer: 1 }] }, 'Two plus two?'],
  recipe_display_v0: [{ title: 'Menemen', ingredients: [{ name: 'egg' }], steps: [{ text: 'Cook it.' }] }, 'Menemen'],
  message_compose_v1: [{ body: 'See you at five.' }, 'See you at five.'],
  weather_display_v0: [{ location: 'Izmir', current: { temp: 21 } }, 'Izmir'],
  link_preview_display_v0: [{ links: [{ url: 'https://example.org/a' }] }, 'example.org'],
  step_card_display_v0: [{ steps: [{ title: 'Unplug it' }] }, 'Unplug it'],
  options_card_display_v0: [{ options: [{ label: 'Tea' }, { label: 'Coffee' }] }, 'Coffee'],
  comparison_card_display_v0: [{ criteria: ['Price'], items: [{ name: 'A', values: ['1'] }, { name: 'B', values: ['2'] }] }, 'Price'],
  itinerary_display_v0: [{ days: [{ label: 'Day 1', items: [{ title: 'Museum' }] }] }, 'Museum'],
  places_list_display_v0: [{ places: [{ name: 'Kordon' }] }, 'Kordon'],
  image_display_v0: [{ images: [{ src: 'https://example.org/a.png', caption: 'A cat' }] }, 'A cat'],
  translation_display_v0: [{ source_text: 'Hello', translated_text: 'Bonjour' }, 'Bonjour'],
};
const names = Object.keys(MINIMAL);
// The daemon's own list of the cards it offers, read off its `TOOLS` table.
const served = (() => {
  const py = fs.readFileSync(path.join(root, '..', 'daemon', 'divan', 'widgets.py'), 'utf8');
  const start = py.indexOf('TOOLS: dict');
  return [...py.slice(start, py.indexOf('\n}\n', start)).matchAll(/^    "(\w+)": \(/gm)].map((m) => m[1]);
})();
check('every widget the server offers has a card',
  served.length > 0 && JSON.stringify([...names].sort()) === JSON.stringify([...served].sort())
  && names.every((n) => W.widgetName(P + n) === n),
  `server: ${served.join(' ')}\n     cards: ${names.join(' ')}`);

for (const [name, [input, word]] of Object.entries(MINIMAL)) {
  check(`${name}: drawable from its minimal input`, W.widgetOf(P + name, input, true) === name);
  for (const scheme of ['light', 'dark']) {
    let markup = '';
    try { markup = R.render(scheme, h(Widget, { tool: P + name, input, shown: true, onSend: () => {} })); }
    catch (e) { markup = `threw: ${e && e.stack}`; }
    check(`${name}: renders in ${scheme}`, markup.includes(word), markup.slice(0, 300));
  }
}

// ── not a card: the tool row ────────────────────────────────────────────────
const recipe = MINIMAL.recipe_display_v0[0];
check('another tool is not a card', W.widgetOf('Bash', { body: 'x' }, true) === null && W.widgetOf('mcp__widgets__recipe_display_v0', recipe, true) === null);
check('a call the server has not answered yet, or refused, is the tool row',
  W.widgetOf(P + 'recipe_display_v0', recipe, false) === null);
check('half an input is the tool row', [
  [P + 'recipe_display_v0', { title: 'x', ingredients: [] , steps: [{ text: 'a' }] }],
  [P + 'chart_display_v0', { type: 'line', labels: ['a', 'b'], series: [{ values: [1] }] }],
  [P + 'quiz_display_v0', { questions: [{ question: 'q', options: ['a', 'b'], answer: 5 }] }],
  [P + 'weather_display_v0', { location: 'x', current: {} }],
  [P + 'options_card_display_v0', { options: 'Tea' }],
  [P + 'message_compose_v1', null],
].every(([t, i]) => W.widgetOf(t, i, true) === null));
check('the chat screen draws nothing for a call that is not a card',
  R.render('light', h(Widget, { tool: P + 'message_compose_v1', input: {}, shown: true })) === '');
// The optional fields a card reads without asking again: a wrong type is the row, not a crash.
const malformed = [
  [P + 'message_compose_v1', { body: 'hi', to: 'sam@example.com' }],
  [P + 'weather_display_v0', { location: 'x', current: { temp: 3 }, hourly: 'sunny all day' }],
  [P + 'recipe_display_v0', { ...recipe, title: { text: 'Menemen' } }],
  [P + 'recipe_display_v0', { ...recipe, images: 'https://example.org/a.png' }],
  [P + 'step_card_display_v0', { steps: [{ title: 'a', detail: { x: 1 } }] }],
  [P + 'link_preview_display_v0', { links: [{ url: 'https://a.b', title: ['x'] }] }],
  [P + 'places_list_display_v0', { places: [{ name: 'a', rating: 'great' }] }],
];
check('a wrong-typed optional field is the tool row', malformed.every(([t, i]) => W.widgetOf(t, i, true) === null),
  JSON.stringify(malformed.filter(([t, i]) => W.widgetOf(t, i, true) !== null)));
let markups = '';
for (const [t, i] of malformed) {
  try { markups += R.render('light', h(Widget, { tool: t, input: i, shown: true })); } catch (e) { markups += 'THREW'; }
}
check('…and draws nothing, without throwing', markups === '', markups.slice(0, 200));
// A card that throws for a reason the checks did not foresee: the boundary's
// fallback, under the test renderer (static rendering has no boundaries).
const { CardBoundary } = require(path.join(root, 'src/components/widget.tsx'));
const RN = require('react-native');
function Throws() { throw new Error('a field the checks did not foresee'); }
const TR = require('react-test-renderer');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const [quiet, quietWarn] = [console.error, console.warn]; console.error = console.warn = () => {};
let tree;
R.React.act(() => { tree = TR.create(h(CardBoundary, { fallback: h(RN.Text, null, 'tool row') }, h(Throws))); });
console.error = quiet; console.warn = quietWarn;
check('a card that throws anyway falls back to the tool row', JSON.stringify(tree.toJSON()).includes('tool row'), JSON.stringify(tree.toJSON()));

// ── links open over http(s) only ────────────────────────────────────────────
const opened = [];
RN.Linking.openURL = (u) => { opened.push(u); return Promise.resolve(); };
R.render('light', h(Widget, { tool: P + 'link_preview_display_v0', shown: true,
  input: { links: [{ url: 'javascript:alert(document.cookie)', title: 'Bad' }, { url: 'https://example.org/ok', title: 'Good' }] } }));
for (const x of R.presses()) x.press();
check('a javascript: link opens nothing, an https one opens', JSON.stringify(opened) === '["https://example.org/ok"]', JSON.stringify(opened));
check('safeUrl takes http(s) only', W.safeUrl('https://a.b/c') === 'https://a.b/c' && W.safeUrl('javascript:x') === null
  && W.safeUrl('file:///etc/passwd') === null && W.safeUrl('  HTTP://a.b ') === 'HTTP://a.b' && W.safeUrl(3) === null);

// ── an option tapped is the person's next message ───────────────────────────
const options = MINIMAL.options_card_display_v0[0];
const sent = [];
R.render('light', h(Widget, { tool: P + 'options_card_display_v0', input: options, shown: true,
                               onSend: (t) => { sent.push(t); return Promise.resolve(); } }));
R.pressOn('Coffee');
check('tapping an option sends its label as the message', JSON.stringify(sent) === '["Coffee"]', JSON.stringify(sent));
// Answered in the conversation (a reload, or the card scrolled back to): closed, the answer marked.
sent.length = 0;
const answered = R.render('light', h(Widget, { tool: P + 'options_card_display_v0', input: options, shown: true,
                                                answer: 'Coffee', onSend: (t) => { sent.push(t); } }));
for (const x of R.presses()) x.press();
check('an answered card cannot be tapped again', sent.length === 0, JSON.stringify(sent));
check('…and shows the option that was said', W.optionsAnswer(options.options, 'Coffee').picked === 1
  && W.optionsAnswer(options.options, 'something else').picked === -1 && !W.optionsAnswer(options.options, 'x').open
  && W.optionsAnswer(options.options, undefined).open && answered.includes('Coffee'));

// ── whose answer a reply is ─────────────────────────────────────────────────
const { chatOptionAnswers } = require(path.join(root, 'src/option-answers.ts'));
const OPT = P + 'options_card_display_v0';
const tl = (evs) => buildTimeline(evs.map((e, k) => ({ seq: k + 1, ts: k + 1, ...e })));
const asked = (id) => [{ event: 'tool.use', data: { id, tool: OPT, input: options } },
                       { event: 'tool.result', data: { id, output: 'Shown', is_error: false } }];
// Two cards, then one reply: it answers the later one; the earlier is closed with nothing picked.
let evs = [...asked('o1'), ...asked('o2'), { event: 'message.user', data: { text: 'Tea' } }];
let got = chatOptionAnswers(tl(evs), [], evs);
check('a reply answers only the latest options card before it',
  got.get('o2') === 'Tea' && got.get('o1') === null && W.optionsAnswer(options.options, got.get('o1')).open === false
  && W.optionsAnswer(options.options, got.get('o1')).picked === -1, JSON.stringify([...got]));
// A tap made offline is still in the outbox: the card stays answered when the chat is opened again.
evs = asked('o3');
const waiting = [{ client_id: 'c1', chat_id: 'x', text: 'Coffee', state: 'pending', attachments: [] }];
got = chatOptionAnswers(tl(evs), waiting, evs);
check('a reply still in the outbox answers the card', got.get('o3') === 'Coffee', JSON.stringify([...got]));
check('…and is counted once it is delivered, not twice',
  chatOptionAnswers(tl([...evs, { event: 'message.user', data: { text: 'Coffee', client_id: 'c1' } }]), waiting,
                    [...evs, { event: 'message.user', data: { text: 'Coffee', client_id: 'c1' } }]).get('o3') === 'Coffee');
check('a card nothing was said after is open', !chatOptionAnswers(tl(evs), [], evs).has('o3'));

// ── a card stays out in the open ────────────────────────────────────────────
const ev = (seq, event, data) => ({ seq, event, data, ts: seq });
const rows = buildTimeline([
  ev(1, 'tool.use', { id: 'a', tool: 'Bash', input: { command: 'ls' } }), ev(2, 'tool.result', { id: 'a', output: '', is_error: false }),
  ev(3, 'tool.use', { id: 'b', tool: P + 'recipe_display_v0', input: MINIMAL.recipe_display_v0[0] }),
  ev(4, 'tool.result', { id: 'b', output: 'Shown', is_error: false }),
  ev(5, 'tool.use', { id: 'c', tool: 'Bash', input: { command: 'pwd' } }), ev(6, 'tool.result', { id: 'c', output: '', is_error: false }),
]);
check('a card is never folded with the tool calls around it',
  rows.map((r) => r.kind).join(',') === 'tools,tool,tools' && rows[1].data.tool === P + 'recipe_display_v0',
  rows.map((r) => r.kind).join(','));

// ── the sums ────────────────────────────────────────────────────────────────
check('servings scale an amount', W.scaled(3, 2, 4) === '6' && W.scaled(0.25, 2, 3) === '0.38' && W.scaled(undefined, 2, 4) === '');
check('a draft opens in Mail addressed',
  W.composeUrl({ to: ['a@b.c'], subject: 'Hi there', body: 'x&y' }) === 'mailto:a@b.c?subject=Hi%20there&body=x%26y');
check('a text opens in Messages', W.composeUrl({ kind: 'text', to: ['+90555'], body: 'hi' }) === 'sms:+90555&body=hi');
check('a quiz is also its flashcards', JSON.stringify(W.flashcards({ questions: [{ question: 'q', options: ['a', 'b'], answer: 1 }] }))
  === JSON.stringify([{ front: 'q', back: 'b' }]));
check('a place with no link opens a maps search', W.mapsUrl({ name: 'Kordon', address: 'Izmir' }) === 'https://maps.apple.com/?q=Kordon%2C%20Izmir');
check('a local picture goes through the file route, a bare name nowhere',
  W.imageSource('/Users/x/a.png', (p) => `F${p}`) === 'F/Users/x/a.png' && W.imageSource('a.png', () => 'F') === null);
check('a remote picture source is omitted by default and returned only once requested',
  W.imageSource('https://pics.example.org/a.png', () => 'F') === null
  && W.imageSource('https://pics.example.org/a.png', () => 'F', true) === 'https://pics.example.org/a.png');
const axis = W.axisOf([3, 17]);
check('the value axis holds every value from zero', axis.min === 0 && axis.max >= 17 && axis.ticks[0] === 0);
const many = { type: 'line', labels: Array.from({ length: 500 }, (_, k) => `d${k}`), series: [{ values: Array.from({ length: 500 }, (_, k) => k) }] };
const cut = W.chartData(many);
check('a long series is cut to what a card draws', cut.labels.length === W.CHART_POINTS && cut.series[0].values.at(-1) === 499);
const pie = W.chartData({ type: 'pie', labels: 'abcdefghijkl'.split(''), series: [{ values: [9, 1, 8, 1, 7, 1, 6, 1, 5, 1, 4, 1] }] }, 'Rest');
check('a pie keeps its biggest slices and sums the rest', pie.labels.length === W.PIE_SLICES && pie.labels.at(-1) === 'Rest'
  && pie.series[0].values.reduce((a, v) => a + v, 0) === 45);
// ── a step timer is read off the clock ──────────────────────────────────────
{
  const t0 = 1_000_000;
  let s = W.timerIdle(300);
  check('an idle timer says its length', W.timerStatus(s, 300, t0) === 'idle' && W.timerLeft(s, t0) === 300);
  s = W.timerPress(s, 300, t0);
  // No ticks for two minutes (a background tab, a pocket): the clock still knows.
  check('a running timer is where the clock says, ticks or not', W.timerStatus(s, 300, t0 + 125_000) === 'running'
    && W.timerLeft(s, t0 + 125_000) === 175);
  s = W.timerPress(s, 300, t0 + 125_000);
  check('a paused one keeps what was left however long it waits', W.timerStatus(s, 300, t0 + 9e6) === 'paused'
    && W.timerLeft(s, t0 + 9e6) === 175);
  s = W.timerPress(s, 300, t0 + 200_000);
  check('…and resumes from there', W.timerLeft(s, t0 + 200_000) === 175 && W.timerLeft(s, t0 + 300_000) === 75);
  check('it is done when its end has passed', W.timerStatus(s, 300, t0 + 375_000) === 'done'
    && JSON.stringify(W.timerSettle(s, t0 + 400_000)) === JSON.stringify({ leftMs: 0, endsAt: null }));
  const again = W.timerPress(W.timerSettle(s, t0 + 400_000), 300, t0 + 400_000);
  check('a press on a done one starts it again', W.timerStatus(again, 300, t0 + 400_000) === 'running' && W.timerLeft(again, t0 + 401_000) === 299);
}

{
  // Paused and resumed every 400 ms for a minute: no second is gained or lost.
  let s = W.timerPress(W.timerIdle(300), 300, 0);
  let at = 0;
  for (let k = 0; k < 150; k++) { at += 400; s = W.timerPress(s, 300, at); at += 1; s = W.timerPress(s, 300, at); }
  // 60 s run, 150 ms stood still: 240 s left, not 240 minus up to 150 rounding seconds
  check('pausing and resuming neither gains nor loses time', W.timerLeft(s, at) === 240 && W.timerLeft(s, at + 239_500) === 1
    && W.timerStatus(s, 300, at + 240_000) === 'done', String(W.timerLeft(s, at)));
}

// ── figures and days in the person's language, and only real dates ──────────
{
  const compact = (v, loc) => new Intl.NumberFormat(loc, { notation: 'compact', maximumFractionDigits: 1 }).format(v);
  check('a big figure is short the way the language shortens it',
    W.shortNumber(12000, 'tr-TR') === compact(12000, 'tr-TR') && W.shortNumber(12000, 'en-GB') === compact(12000, 'en-GB')
    && W.shortNumber(2500000, 'en-GB') === compact(2500000, 'en-GB') && W.shortNumber(950, 'en-GB') === '950',
    `${W.shortNumber(12000, 'tr-TR')} ${W.shortNumber(12000, 'en-GB')}`);
  check('a date with words after it is a label, kept whole', W.whenText('2026-12-05 · Arrive in Rome', 'en-GB', 'date') === '2026-12-05 · Arrive in Rome');
  check('a date the calendar has not is not rolled over', W.whenText('2026-02-30', 'en-GB', 'day') === '2026-02-30'
    && W.whenText('2026-12-05T25:00', 'en-GB', 'time') === '2026-12-05T25:00' && W.whenText('2026-13-01', 'en-GB', 'day') === '2026-13-01');
  check('a real one is written out', W.whenText('2026-12-07', 'en-GB', 'day') === new Date(2026, 11, 7, 12).toLocaleDateString('en-GB', { weekday: 'short' })
    && W.whenText('2026-12-07T14:00:00', 'en-GB', 'time') === new Date(2026, 11, 7, 14).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }));
}

// ── the recipe keeps its timers: the list and cooking mode share them ────────
{
  R.words.real();
  const realNow = Date.now;
  let NOW = 5_000_000;
  Date.now = () => NOW;
  const { RecipeCard } = require(path.join(root, 'src/components/widget-recipe.tsx'));
  const TRr = require('react-test-renderer');
  let tree;
  const [q1, q2] = [console.error, console.warn]; console.error = console.warn = () => {};
  R.React.act(() => { tree = TRr.create(h(RecipeCard, { input: { title: 'Soup', ingredients: [{ name: 'water' }],
    steps: [{ text: 'Boil.', timer_seconds: 300 }, { text: 'Stir.', timer_seconds: 60 }] } })); });
  const timers = () => tree.root.findAll((n) => n.props.testID === 'step-timer' && typeof n.props.onPress === 'function'
    && typeof n.type !== 'string');
  const label = (i = 0) => timers()[i].props.accessibilityLabel;
  const tap = (node) => R.React.act(() => node.props.onPress());
  const said = (n) => n.children.map((x) => (typeof x === 'string' ? x : said(x))).join('');
  const byLabel = (text) => tree.root.findAll((n) => typeof n.props.onPress === 'function' && typeof n.type !== 'string'
    && (n.props.accessibilityLabel === text || said(n) === text))[0];
  tap(timers()[0]);
  check('a recipe timer starts', label() === 'Pause the timer, 5:00 left', label());
  tap(byLabel('Start cooking'));
  check('cooking mode shows the running timer, not a fresh one', label() === 'Pause the timer, 5:00 left', label());
  tap(byLabel('Next'));
  check('…the next step its own', label() === 'Start a 1:00 timer', label());
  tap(byLabel('Back'));
  tap(byLabel('Leave cooking mode'));
  // Two minutes away (a pocket): the next read of the clock, on its tick, is where it is.
  NOW += 125_000;
  R.React.act(() => { tap(timers()[0]); });
  check('…and the list shows it, paused where the clock says', label() === 'Resume the timer, 2:55 left', label());
  console.error = q1; console.warn = q2;
  Date.now = realNow;
}

// ── remote pictures stay held until asked for, across image, link and recipe cards
{
  R.words.real();
  const TRp = require('react-test-renderer');
  const [q1, q2] = [console.error, console.warn]; console.error = console.warn = () => {};
  const said = (n) => n.children.map((x) => (typeof x === 'string' ? x : said(x))).join('');
  const uris = (tree) => tree.root.findAll((n) => n.props && n.props.source && typeof n.props.source.uri === 'string')
    .map((n) => n.props.source.uri);
  const held = (tree, host) => tree.root.findAll((n) => n.props && n.props.testID === `picture-held-${host}`);
  const askBtn = (tree, host) => tree.root.findAll((n) => typeof n.props.onPress === 'function'
    && typeof n.type !== 'string' && said(n).includes(`Show pictures from ${host}`))[0];

  for (const [tool, host, url, input] of [
    ['image_display_v0', 'img.example.org', 'https://img.example.org/fjord.jpg',
      { images: [{ src: 'https://img.example.org/fjord.jpg', caption: 'Fjord' }] }],
    ['link_preview_display_v0', 'cdn.example.com', 'https://cdn.example.com/thumb.png',
      { links: [{ url: 'https://news.example.com/story', title: 'Story', image: 'https://cdn.example.com/thumb.png' }] }],
    ['recipe_display_v0', 'chef.example.org', 'https://chef.example.org/soup.jpg',
      { title: 'Soup', images: ['https://chef.example.org/soup.jpg'], ingredients: [{ name: 'water' }], steps: [{ text: 'Boil.' }] }],
  ]) {
    let tree;
    R.React.act(() => { tree = TRp.create(h(Widget, { tool: P + tool, input, shown: true })); });
    check(`${tool}: remote picture waits behind a host placeholder`,
      !uris(tree).includes(url) && held(tree, host).length > 0 && !!askBtn(tree, host),
      JSON.stringify(uris(tree)));
    R.React.act(() => { askBtn(tree, host).props.onPress(); });
    check(`${tool}: remote picture loads once asked for`,
      uris(tree).includes(url) && held(tree, host).length === 0,
      JSON.stringify(uris(tree)));
  }
  console.error = q1; console.warn = q2;
}

// ── in the person's language ────────────────────────────────────────────────
// Every word through the app's table and its pack, English where the pack has
// none; figures and days in the language. The pack is a stand-in (its words
// are marked, not translated): what is checked is that the cards ask for them.
{
  const I18N = require(path.join(root, 'src/i18n.ts'));
  const LANG = require(path.join(root, 'src/lang.ts'));
  LANG.resetPacks({ tr: { 'app/i18n': { strings: {
    wgServings: 'XX-Servings', wgIngredients: 'XX-Ingredients', wgStartCooking: 'XX-Start', wgTimerStart: 'XX-start {t}',
    wgQuiz: 'XX-Quiz', wgFlashcards: 'XX-Cards', wgCopy: 'XX-Copy', wgOpenMail: 'XX-Mail',
  } } } });
  I18N.setLangPref('tr');
  const recipe = R.render('light', h(Widget, { tool: P + 'recipe_display_v0', input: F.recipe_display_v0, shown: true }));
  check('a recipe card speaks the person’s language', ['XX-Servings', 'XX-Start', 'XX-start 5:00'].every((w) => recipe.includes(w)),
    recipe.slice(0, 300));
  // Turkish capitals keep the dot on an i: not what `toUpperCase` does.
  check('…in capitals as that language writes them', recipe.includes('XX-Ingredients'.toLocaleUpperCase('tr-TR'))
    && !recipe.includes('XX-INGREDIENTS'));
  check('…English where the pack has no word', recipe.includes('STEPS'));
  const half = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 2 }).format(0.5);
  check('…and its figures', recipe.includes(`${half} tsp`), half);
  const quiz = R.render('light', h(Widget, { tool: P + 'quiz_display_v0', input: MINIMAL.quiz_display_v0[0], shown: true }));
  check('a quiz card too', quiz.includes('XX-Quiz') && quiz.includes('XX-Cards'));
  const mail = R.render('light', h(Widget, { tool: P + 'message_compose_v1', input: { body: 'hi', to: ['a@b.c'] }, shown: true }));
  check('a draft too', mail.includes('XX-Copy') && mail.includes('XX-Mail'));
  const weather = R.render('light', h(Widget, { tool: P + 'weather_display_v0', shown: true,
    input: { location: 'Oslo', current: { temp: 3 }, hourly: [{ time: '2026-12-07T14:00', temp: 2 }], daily: [{ day: '2026-12-07' }] } }));
  const wd = new Date(2026, 11, 7, 12).toLocaleDateString('tr-TR', { weekday: 'short' });
  const hr = new Date(2026, 11, 7, 14).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' });
  check('an ISO day and hour are written in the language', weather.includes(wd) && weather.includes(hr), `${wd} ${hr}`);
  I18N.setLangPref('en');
  LANG.resetPacks({});
}
check('a free-written day stays as written', W.whenText('Sat', 'en-GB', 'day') === 'Sat' && W.whenText(undefined, 'en-GB', 'time') === '');

check('a weather code is a sky', W.skyOf(0) === 'clear' && W.skyOf(63) === 'rain' && W.skyOf(95) === 'storm' && W.skyOf(undefined) === null);

console.log(failed ? `\n${failed} check(s) failed` : '\nall widget checks passed');
process.exit(failed ? 1 : 0);
