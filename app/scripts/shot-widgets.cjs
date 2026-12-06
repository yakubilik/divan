/** Pictures of every widget card, in both themes, from `fixtures/widgets.json`.
 *
 *     CHROME=/path/to/chrome node scripts/shot-widgets.cjs <out-dir> [fixture-key]
 *
 *  With a fixture key (`recipe_display_v0`), that card alone, in both themes.
 *
 *  The cards are rendered as `test-widgets.cjs` renders them and photographed
 *  the way `shot-dashboard.cjs` photographs the Dashboard, with one change: the
 *  SVG is drawn for real (the harness stubs it out), so a chart is a chart.
 *  Remote pictures are not fetched. Not a check, and in no npm script. */
const Module = require('module');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { R } = require('./render-chat.cjs');
const { photograph } = require('./shot-dashboard.cjs');

const root = path.join(__dirname, '..');
const dir = path.resolve(process.argv[2] || os.tmpdir());
const h = R.React.createElement;

// Real SVG elements in place of the harness's stubs, and the components loaded
// again so they pick them up.
const SVG = Object.fromEntries(['Svg', 'Path', 'Circle', 'Rect', 'G', 'Line', 'Polyline', 'Text']
  .map((k) => [k, (props) => h(k === 'Svg' ? 'svg' : k.toLowerCase(), props)]));
const beneath = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request === 'react-native-svg') return { __esModule: true, default: SVG.Svg, ...SVG };
  return beneath.call(this, request, parent, isMain);
};
for (const k of Object.keys(require.cache)) if (k.includes(`${path.sep}src${path.sep}components${path.sep}`)) delete require.cache[k];
const { Widget } = require(path.join(root, 'src/components/widget.tsx'));
const { View } = require('react-native');

const F = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/widgets.json'), 'utf8'));
const tool = (k) => `mcp__divan-widgets__${k.startsWith('chart_') ? 'chart_display_v0' : k}`;
const only = process.argv[3];
const PAGES = only ? { [only.replace(/_display_v\d$|_v\d$/, '')]: [only] } : {
  'recipe-quiz': ['recipe_display_v0', 'quiz_display_v0'],
  'charts-compose': ['chart_line', 'chart_pie', 'message_compose_v1'],
  'weather-options-steps': ['weather_display_v0', 'options_card_display_v0', 'step_card_display_v0', 'link_preview_display_v0'],
  'compare-plan-places': ['comparison_card_display_v0', 'itinerary_display_v0', 'places_list_display_v0', 'translation_display_v0'],
};
fs.mkdirSync(dir, { recursive: true });
R.words.real();
for (const [page, keys] of Object.entries(PAGES)) {
  for (const scheme of ['light', 'dark']) {
    const markup = R.render(scheme, h(View, { style: { padding: 14, gap: 18 } },
      keys.map((k) => h(Widget, { key: k, tool: tool(k), input: F[k], shown: true, onSend: () => {} }))));
    // A line break in a card's text is a line break on the phone; HTML folds it.
    console.log(photograph(markup.replace(/\n/g, '<br/>'), scheme, path.join(dir, `app-${page}-${scheme}.png`), only ? 1400 : 1700));
  }
}
process.exit(0);
