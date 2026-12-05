/** A widget tool call is drawn as its card (`src/components/widget.tsx`).
 *
 *   · the decision is one pure file kept twice, byte for byte, for the phone
 *     and the panel (`src/widgets.ts`, `web/src/lib/widgets.ts`);
 *   · a call is a card only once its input can be drawn and the server did not
 *     refuse it; otherwise it is the ordinary tool row;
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
const { Widget } = require(path.join(root, 'src/components/widget.tsx'));
const { buildTimeline } = require(path.join(root, 'src/store.ts'));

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
check('every widget the server offers has a card', names.length === 13 && names.every((n) => W.widgetName(P + n) === n));

for (const [name, [input, word]] of Object.entries(MINIMAL)) {
  check(`${name}: drawable from its minimal input`, W.widgetOf(P + name, input) === name);
  for (const scheme of ['light', 'dark']) {
    let markup = '';
    try { markup = R.render(scheme, h(Widget, { tool: P + name, input, onSend: () => {} })); }
    catch (e) { markup = `threw: ${e && e.stack}`; }
    check(`${name}: renders in ${scheme}`, markup.includes(word), markup.slice(0, 300));
  }
}

// ── not a card: the tool row ────────────────────────────────────────────────
check('another tool is not a card', W.widgetOf('Bash', { body: 'x' }) === null && W.widgetOf('mcp__other__recipe_display_v0', MINIMAL.recipe_display_v0[0]) === null);
check('a refused call is the tool row', W.widgetOf(P + 'message_compose_v1', { body: 'x' }, true) === null);
check('half an input is the tool row', [
  [P + 'recipe_display_v0', { title: 'x', ingredients: [] , steps: [{ text: 'a' }] }],
  [P + 'chart_display_v0', { type: 'line', labels: ['a', 'b'], series: [{ values: [1] }] }],
  [P + 'quiz_display_v0', { questions: [{ question: 'q', options: ['a', 'b'], answer: 5 }] }],
  [P + 'weather_display_v0', { location: 'x', current: {} }],
  [P + 'options_card_display_v0', { options: 'Tea' }],
  [P + 'message_compose_v1', null],
].every(([t, i]) => W.widgetOf(t, i) === null));
check('the chat screen draws nothing for a call that is not a card',
  R.render('light', h(Widget, { tool: P + 'message_compose_v1', input: {} })) === '');

// ── an option tapped is the person's next message ───────────────────────────
const sent = [];
R.render('light', h(Widget, { tool: P + 'options_card_display_v0', input: MINIMAL.options_card_display_v0[0],
                               onSend: (t) => sent.push(t) }));
R.pressOn('Coffee');
check('tapping an option sends its label as the message', JSON.stringify(sent) === '["Coffee"]', JSON.stringify(sent));

// ── a card stays out in the open ────────────────────────────────────────────
const ev = (seq, event, data) => ({ seq, event, data, ts: seq });
const rows = buildTimeline([
  ev(1, 'tool.use', { id: 'a', tool: 'Bash', input: { command: 'ls' } }), ev(2, 'tool.result', { id: 'a', output: '', is_error: false }),
  ev(3, 'tool.use', { id: 'b', tool: P + 'recipe_display_v0', input: MINIMAL.recipe_display_v0[0] }),
  ev(4, 'tool.result', { id: 'b', output: 'Shown', is_error: false }),
  ev(5, 'tool.use', { id: 'c', tool: 'Bash', input: { command: 'pwd' } }), ev(6, 'tool.result', { id: 'c', output: '', is_error: false }),
]);
check('a card is never folded with the tool calls around it',
  rows.map((r) => r.kind).join(',') === 'tool,tool,tool' && rows[1].data.tool === P + 'recipe_display_v0',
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
const axis = W.axisOf([3, 17]);
check('the value axis holds every value from zero', axis.min === 0 && axis.max >= 17 && axis.ticks[0] === 0);
check('a weather code is a sky', W.skyOf(0) === 'clear' && W.skyOf(63) === 'rain' && W.skyOf(95) === 'storm' && W.skyOf(undefined) === null);

console.log(failed ? `\n${failed} check(s) failed` : '\nall widget checks passed');
process.exit(failed ? 1 : 0);
