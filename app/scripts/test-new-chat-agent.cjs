/** New chat's agent: one picked there is not dropped without a word.
 *
 *   · an agent list that could not be read says why where the list goes, and
 *     Start chat waits while the agent picked is one the list could not
 *     confirm;
 *   · an agent picked there that the folder or sign-in chosen since does not
 *     have gives way to the remembered one, and no "No agent" is kept for later
 *     chats that nobody chose.
 *
 *  Run: node scripts/test-new-chat-agent.cjs
 */
const assert = require('node:assert/strict');
const path = require('path');
const { R } = require('./render-chat.cjs');
const machine = require('./test-handover-machine.cjs');
const TR = require('react-test-renderer');
const { OptionCard } = require('../src/components/pickers');

const root = path.join(__dirname, '..');
const h = R.React.createElement;
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/multiple renderers|react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}
const flush = () => act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0)); });
const WRITER = { id: 'writer', name: 'writer', label: 'Writer', installed: true, scope: 'user' };

(async () => {
  await machine.ready;
  R.words.real();
  const NewChat = require(path.join(root, 'app/new-chat.tsx')).default;
  let answer = async () => [WRITER];
  const created = [], remembered = [];
  machine.stand({ defaults: { provider: 'claude', model: 'opus', effort: 'high', perm_mode: 'default', cwd: '/r/quire',
    lastAgent: 'hermes', byProvider: {} } });
  R.store.set({ listAgents: (...a) => answer(...a), createChat: async (d) => { created.push(d); return { id: 'n1' }; },
    setDefaults: async (d) => { remembered.push(d); } });
  let tree;
  const view = () => h(R.theme.ForceScheme, { scheme: 'dark' }, h(NewChat));
  await act(async () => { tree = TR.create(view()); });
  await flush();
  const pick = async (id) => {
    const card = tree.root.findAll((n) => n.type === OptionCard && n.props.options.some((o) => o.id === id))[0];
    await act(async () => { card.props.onChange(id); });
  };
  const start = () => tree.root.findAll((n) => n.props.title === 'Start chat' && typeof n.props.onPress === 'function')[0];
  const words = () => JSON.stringify(tree.toJSON());
  // The list is read again, as on a new folder or sign-in: here the socket
  // coming back.
  const reread = async () => {
    await act(async () => { R.store.set({ conn: 'offline' }); tree.update(view()); });
    await act(async () => { R.store.set({ conn: 'online' }); tree.update(view()); });
    await flush();
  };

  await pick('writer');
  answer = async () => { throw Object.assign(new Error('The agents could not be listed'), { code: null }); };
  await reread();
  assert.ok(words().includes('The agents could not be listed'), 'a list that failed says so');
  assert.equal(start().props.disabled, true, 'Start chat waits while the agent picked cannot be confirmed');

  answer = async () => [];
  await reread();
  assert.equal(start().props.disabled, false);
  await act(async () => { await start().props.onPress(); });
  await flush();
  assert.ok(!('agent_id' in created[0]), 'the chat opens without an agent this folder does not have');
  assert.ok(!('lastAgent' in remembered.at(-1)), 'and "No agent" is not kept for later chats');
  await act(async () => { tree.unmount(); });
  console.log('New chat agent: a failed list says so, and an agent not there is not remembered as none passed');
})().catch((e) => { console.error(e); process.exitCode = 1; });
