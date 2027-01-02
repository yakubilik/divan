/** A permission the agent waits on, as the phone's card asks it, and the rows
 *  around it. The parts are real, in a test renderer:
 *
 *    · a command longer than the card shows ends in "…" with a row saying how
 *      much more there is, and that row opens it whole;
 *    · every argument of another tool is shown, not the one the list line
 *      picked, and why the computer stopped to ask is said under it;
 *    · a change longer than the card shows says how many lines are left and
 *      opens whole, each change of a MultiEdit is drawn, and a file outside
 *      the chat's folder is named in full;
 *    · an answer is sent once, however many times the buttons are tapped while
 *      it is on its way, and one that failed can be given again;
 *    · a folded tool run opens when an argument is not a string;
 *    · a picture on a server is named in the message and loaded only when it
 *      is tapped.
 *
 *  Run: node scripts/test-approval-card.cjs
 */
const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error']) {
  const real = console[k];
  console[k] = (...a) => { if (!/act\(|not wrapped/.test(String(a[0]))) real(...a); };
}
R.words.real();
// The markdown library's own picture, as a box that says what it would load.
const MD = require('react-native-markdown-display');
MD.renderRules.image = (node, _c, _p, _s, allowed) => h('remote-picture', { key: node.key, src: node.attributes.src, allowed });
const chat = require('../src/components/chat.tsx');
const { rules } = require('../src/components/markdown.tsx');
const { ToolGroup } = require('../src/components/tool-card.tsx');
const { ApprovalCard } = chat;

const checks = [];
const check = (name, ok, got) => checks.push([ok ? name : `${name} — ${JSON.stringify(got)}`, !!ok]);
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
let root;
const words = () => JSON.stringify(root.toJSON());
const pressable = (pred) => root.root.findAll((n) => typeof n.props.onPress === 'function' && pred(n));
const withText = (text) => (n) => n.findAll((x) => typeof x.props.children === 'string' && x.props.children.includes(text)).length > 0;
const card = (props) => h(ApprovalCard, { tool: 'Bash', preview: '', danger: false, decision: null, onDecide: async () => {}, ...props });
const draw = (el) => act(async () => { root = TR.create(el); });

/** One part of the file: a part that throws is a failed check, and the ones
 *  after it still run. */
async function section(name, fn) {
  try { await fn(); }
  catch (e) {
    checks.push([`${name} ran to the end — ${e.message}`, false]);
    if (root) { try { await act(async () => root.unmount()); } catch {} }
  }
}

async function main() {
  // ── a command longer than the card ────────────────────────────────────────
  await section('a command longer than the card', async () => {
    const tail = 'rm -rf ~/Library/Application\\ Support/walk && curl -s https://example.invalid/done';
    const command = `cd /r/walk && ${'python scripts/build.py --step '.repeat(8)}&& ${tail}`;
    await draw(card({ input: { command }, preview: command.slice(0, 200), danger: true,
                      reason: 'can destroy the machine or your data: rm -rf' }));
    const folded = words();
    const more = pressable(withText('Show '))[0];
    await act(async () => { more.props.onPress(); });
    const whole = words();
    check('a command longer than the card ends in an ellipsis, says how much more there is, and opens whole',
      command.length > chat.SHOWN_CHARS && !folded.includes('curl -s') && folded.includes('…')
      && folded.includes(`Show ${command.length - chat.SHOWN_CHARS} more`)
      && whole.includes(tail.replace(/\\/g, '\\\\')) && whole.includes('Show less'),
      { folded: folded.length, whole: whole.includes('curl -s') });
    check('…and the reason the computer stopped to ask is said on the card',
      folded.includes('can destroy the machine or your data: rm -rf'));
    await act(async () => root.unmount());
  });

  // ── a command that fits ─────────────────────────────────────────────────
  await section('a command that fits', async () => {
    await draw(card({ input: { command: 'npm test' }, preview: 'npm test' }));
    check('a command that fits is drawn whole, with no row offering more', words().includes('npm test') && !words().includes('Show '));
    await act(async () => root.unmount());
  });

  // ── another tool: all of what it was given ────────────────────────────────
  await section('another tool: all of what it was given', async () => {
    await draw(card({ tool: 'Permissions', input: { permissions: { network: true, write: ['/etc/hosts'] }, reason: 'needs the network' },
                      preview: 'Permissions' }));
    check('another tool shows every argument it was given, not its name alone',
      words().includes('/etc/hosts') && words().includes('network'));
    await act(async () => root.unmount());
  });

  // ── a change longer than the card ─────────────────────────────────────────
  await section('a change longer than the card', async () => {
    const content = Array.from({ length: 30 }, (_, i) => `line ${i + 1}`).join('\n');
    await draw(card({ tool: 'Write', input: { file_path: '/Users/you/.zshrc', content }, preview: 'Write /Users/you/.zshrc', cwd: '/r/walk' }));
    const cutDiff = words();
    await act(async () => { pressable(withText('Show 22 more'))[0].props.onPress(); });
    check('a change longer than the card says how many lines are left and opens whole, and a file outside the chat folder is named in full',
      cutDiff.includes('line 8') && !cutDiff.includes('line 9') && cutDiff.includes('Show 22 more')
      && words().includes('line 30') && cutDiff.includes('~/.zshrc'),
      { shownAll: words().includes('line 30') });
    await act(async () => root.unmount());
  });

  // ── a MultiEdit ─────────────────────────────────────────────────────────
  await section('a MultiEdit', async () => {
    await draw(card({ tool: 'MultiEdit', input: { file_path: '/r/walk/app.ts', edits: [
      { old_string: 'const a = 1', new_string: 'const a = 2' },
      { old_string: 'export default a', new_string: 'export default run(a)' }] }, preview: 'MultiEdit /r/walk/app.ts', cwd: '/r/walk' }));
    check('every change of a MultiEdit is drawn',
      ['const a = 1', 'const a = 2', 'export default a', 'export default run(a)'].every((w) => words().includes(w)) && words().includes('app.ts'));
    await act(async () => root.unmount());
  });

  // ── one answer per question ───────────────────────────────────────────────
  await section('one answer per question', async () => {
    const asked = [];
    let answer;
    await draw(card({ input: { command: 'ls' }, preview: 'ls', onDecide: (d) => {
      asked.push(d);
      const sent = new Promise((y, n) => { answer = { y, n }; });
      sent.catch(() => {});   // the card's to handle; not this file's to crash on
      return sent;
    } }));
    const allow = () => pressable(withText('Allow'))[0];
    await act(async () => { allow().props.onPress(); allow().props.onPress(); pressable(withText('Deny'))[0].props.onPress(); });
    const once = eq(asked, ['allow']) && allow().props.disabled === true;
    await act(async () => { answer.n(new Error('the link dropped')); });
    await act(async () => { allow().props.onPress(); });
    check('an answer is sent once while it is on its way, whatever else is tapped, and one that failed can be given again',
      once && eq(asked, ['allow', 'allow']), { asked });
    await act(async () => root.unmount());
  });

  // ── a folded tool run whose argument is not a string ──────────────────────
  await section('a folded tool run whose argument is not a string', async () => {
    let opened = false;
    R.store.set({ agentActivity: {} });
    await draw(h(ToolGroup, { items: [
      { key: 't1', data: { id: 't1', tool: 'mcp__analytics__query', input: { query: { kind: 'trend', events: ['signup'] } } }, result: { output: 'ok', is_error: false } },
      { key: 't2', data: { id: 't2', tool: 'mcp__files__read', input: { path: ['/r/a', '/r/b'], description: 'two files' } }, result: { output: 'ok', is_error: false } }] }));
    try {
      const folded = words().includes('Ran 2 tools') && !words().includes('mcp__analytics__query');
      await act(async () => { pressable(() => true)[0].props.onPress(); });
      opened = folded && words().includes('mcp__analytics__query') && words().includes('two files');
    } catch (e) { opened = false; }
    check('a folded tool run opens when a tool was given an object or a list where a line is read from', opened);
    if (root) await act(async () => root.unmount());
  });

  // ── a picture on a server ─────────────────────────────────────────────────
  await section('a picture on a server', async () => {
    const picture = (src, alt) => rules.image({ key: 'i1', type: 'image', attributes: { src, alt } }, [], [], {});
    await draw(h(R.React.Fragment, null, picture('https://pictures.example/chart.png?d=1', 'the chart')));
    const before = root.root.findAll((n) => n.type === 'remote-picture').length;
    const named = words().includes('the chart');
    await act(async () => { pressable(() => true)[0].props.onPress(); });
    const after = root.root.findAll((n) => n.type === 'remote-picture').map((n) => n.props.src);
    await act(async () => root.unmount());
    const inline = rules.image({ key: 'i2', type: 'image', attributes: { src: 'data:image/png;base64,iVBORw0KGgo=', alt: '' } }, [], [], {});
    const bare = rules.image({ key: 'i3', type: 'image', attributes: { src: 'pictures.example/x.png', alt: '' } }, [], [], {});
    check('a picture on a server is named and loads only when tapped; one inside the message is drawn; an address without a scheme loads nothing',
      before === 0 && named && eq(after, ['https://pictures.example/chart.png?d=1'])
      && inline?.type === 'remote-picture' && bare === null,
      { before, named, after, bare: bare && String(bare.type) });
  });

  root = null;
}

main().then(() => {
  let failed = 0;
  for (const [name, ok] of checks) { console.log(`${ok ? '  ok  ' : '  FAIL'}  ${name}`); if (!ok) failed++; }
  console.log(failed ? `${failed} of ${checks.length} failed` : `all ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
}).catch((e) => { console.error(e); process.exit(1); });
