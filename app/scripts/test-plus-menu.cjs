/** The + menu's droplets (src/components/plus-menu.tsx) are the chat's ways
 *  to attach: one press each, named for screen readers, and each hands its
 *  own action back; the x closes the menu. Drawn without a phone
 *  (render-divan.cjs), where the goo is tags and the droplets sit still.
 *
 *  Run: node scripts/test-plus-menu.cjs  (in the app's `npm test`.)
 */
const path = require('path');
const R = require('./render-divan.cjs');

const h = R.React.createElement;
const { PlusMenu } = require(path.join(__dirname, '..', 'src/components/plus-menu.tsx'));

const ACTIONS = ['Photos', 'Camera', 'Video', 'File', 'Secret'].map((label) => ({ key: label.toLowerCase(), label, icon: 'add', run() {} }));
const picked = [];
let closed = 0;
R.render('dark', h(PlusMenu, {
  at: { x: 20, y: 600 }, open: true, actions: ACTIONS, closeLabel: 'Close',
  onClose: () => { closed++; }, onClosed() {}, onPick: (a) => picked.push(a.key),
}));
const presses = R.presses();
const byLabel = (l) => presses.find((p) => p.label === l);

const checks = [];
checks.push(['every way to attach is a press named for it', ACTIONS.every((a) => byLabel(a.label))]);
byLabel('Camera')?.press();
byLabel('File')?.press();
checks.push(['a droplet hands back its own action', JSON.stringify(picked) === '["camera","file"]']);
byLabel('Close')?.press();
checks.push(['the x closes the menu', closed === 1]);

let failed = 0;
for (const [name, ok] of checks) {
  console.log(`${ok ? '  ok  ' : '  FAIL'}  ${name}`);
  if (!ok) failed++;
}
console.log(failed ? `${failed} failed` : `all ${checks.length} checks passed`);
process.exit(failed ? 1 : 0);
