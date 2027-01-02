/** A menu opened while the keyboard is up waits for it to go, and opens from
 *  where its button is once the keyboard is down: the layer menus are drawn on
 *  sits under the iOS keyboard.
 *
 *  Run: node scripts/test-menu-keyboard.cjs
 */
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const TR = require('react-test-renderer');
const RN = require('react-native');
// The harness hands the app a stand-in overlay whose measure answers at once;
// the real one is what is tried here.
const overlay = require('../src/components/overlay');
overlay.measure = require('../src/components/overlay.tsx').measure;
const { MenuButton } = require('../src/components/board');

const h = R.React.createElement;
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.requestAnimationFrame = (f) => setTimeout(f, 0);
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}
const flush = () => act(async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0)); });

(async () => {
  // The keyboard: up, until it is dismissed and says it has gone.
  let up = true, hidden = [], dismissed = 0;
  Object.assign(RN.Keyboard, {
    isVisible: () => up,
    dismiss: () => { dismissed++; },
    addListener: (ev, fn) => { if (ev === 'keyboardDidHide') hidden.push(fn); return { remove() { hidden = hidden.filter((f) => f !== fn); } }; },
  });
  // The harness's views drop their ref; this one hands it to a host element,
  // which the renderer answers for with the chip's place.
  RN.View = R.React.forwardRef(({ children }, ref) => h('div', { ref }, children));
  // The chip sits above the keyboard while it is up, lower once it is gone.
  let chipY = 300;
  const opened = [];
  overlay.openMenu = (spec) => opened.push(spec);
  let tree;
  await act(async () => {
    tree = TR.create(h(MenuButton, { label: 'Project', items: () => [{ label: 'quire', onPress() {} }] }, h(RN.Text, null, 'Project')),
      { createNodeMock: () => ({ measureInWindow: (cb) => cb(20, chipY, 90, 28) }) });
  });
  const button = tree.root.findAll((n) => n.props.accessibilityLabel === 'Project' && typeof n.props.onPress === 'function')[0];
  await act(async () => { button.props.onPress(); });
  await flush();
  assert.equal(dismissed, 1, 'the keyboard is put away');
  assert.equal(opened.length, 0, 'no menu while the keyboard is still up');
  up = false; chipY = 610;
  await act(async () => { for (const fn of [...hidden]) fn(); });
  await flush();
  assert.equal(opened.length, 1, 'the menu opens once the keyboard has gone');
  assert.equal(opened[0].anchor.y, 610, 'from where the button is now');
  // With no keyboard up, it opens at once and nothing is dismissed.
  await act(async () => { button.props.onPress(); });
  await flush();
  assert.equal(opened.length, 2);
  assert.equal(dismissed, 1);
  await act(async () => { tree.unmount(); });
  console.log('Menu and keyboard: a menu opened over the keyboard waits for it to go and opens where its button ends up passed');
})().catch((e) => { console.error(e); process.exitCode = 1; });
