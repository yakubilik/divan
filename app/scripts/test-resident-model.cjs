/** A resident agent's model and effort, from its home chat's settings on the
 *  phone; dummy RPCs only, no device or network.
 *
 *  The chat an agent lives in shows what its routine runs start on. Picking a
 *  model there sends one `resident.set` with it, picking an effort sends the
 *  pair, and the screen opened again shows what the computer kept. A chat no
 *  agent lives in shows no such section. */
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const { client } = require('../src/ws.ts');
const { Segmented } = require('../src/components/ui');
const TR = require('react-test-renderer');
const h = R.React.createElement;
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const key of ['error', 'warn']) {
  const original = console[key];
  console[key] = (...args) => {
    if (!/multiple renderers|react-test-renderer is deprecated/.test(String(args[0]))) original(...args);
  };
}
const Settings = require('../app/chat-settings.tsx').default;
R.words.real();

const catalog = {
  claude: { models: [{ id: 'sonnet', label: 'Sonnet' }, { id: 'opus', label: 'Opus' }],
    efforts: ['low', 'medium', 'high'], perm_modes: ['bypass', 'safe'] },
};
const chat = (id) => ({ id, provider: 'claude', model: 'sonnet', effort: 'low', perm_mode: 'bypass',
  cwd: '/dummy', title: 'Health coach', total_cost_usd: 0 });
let row = { agent_id: 'user:health-coach', home_chat_id: 'home', provider: 'claude', model: 'sonnet', effort: 'low' };
const sent = [];
client.call = async (type, data) => {
  sent.push({ type, data });
  if (type === 'resident.list') return { residents: [row] };
  if (type === 'resident.set') {
    if (data.model === 'nonsense') throw new Error('That model is not in this tool\'s catalog.');
    row = { ...row, model: data.model, effort: data.effort ?? 'high' };
    return { resident: row };
  }
  throw new Error(`unexpected ${type}`);
};
R.store.set({ catalog, defaults: { provider: 'claude', model: 'sonnet', effort: 'high', perm_mode: 'bypass', lastAgent: null },
  chats: { home: chat('home'), other: chat('other') }, projects: [], projectsLoaded: true, groups: [], accounts: [],
  accountsLoaded: true, hostInfo: { versions: {}, default_cwd: '/dummy', roots: ['/dummy'] }, prefs: {}, pool: null,
  updateChat: async () => {}, setDefaults: () => {}, loadProjects: async () => {}, loadAccounts: async () => {} });

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
async function open(id) {
  R.params.set({ id });
  let tree;
  await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Settings))); });
  await settle();
  return tree;
}

async function main() {
  let tree = await open('home');
  // The chat's own model picker lists the same models; the agent's is the one after it.
  const both = tree.root.findAllByType(Segmented).filter((n) => n.props.options.includes('opus'));
  assert.equal(both.length, 2, 'the chat and its agent each have a model picker');
  const agentModels = both[1];
  assert.equal(agentModels.props.value, 'sonnet');
  await act(async () => { agentModels.props.onChange('opus'); });
  await settle();
  const set1 = sent.filter((s) => s.type === 'resident.set');
  assert.deepEqual(set1.map((s) => s.data), [{ agent_id: 'user:health-coach', model: 'opus' }]);

  const efforts = tree.root.findAllByType(Segmented).filter((n) => n.props.options.includes('medium')).at(-1);
  assert.equal(efforts.props.value, 'high', 'the effort the computer chose for the new model');
  await act(async () => { efforts.props.onChange('medium'); });
  await settle();
  assert.deepEqual(sent.filter((s) => s.type === 'resident.set').at(-1).data,
    { agent_id: 'user:health-coach', model: 'opus', effort: 'medium' });
  await act(async () => tree.unmount());

  // Opened again: read back from the computer.
  tree = await open('home');
  const again = tree.root.findAllByType(Segmented).filter((n) => n.props.options.includes('opus'));
  assert.equal(again[1].props.value, 'opus');
  assert.equal(tree.root.findAllByType(Segmented).filter((n) => n.props.options.includes('medium')).at(-1).props.value, 'medium');
  await act(async () => tree.unmount());

  tree = await open('other');
  assert.equal(tree.root.findAllByType(Segmented).filter((n) => n.props.options.includes('opus')).length, 1,
    'a chat no agent lives in has only its own model picker');
  await act(async () => tree.unmount());
  console.log('resident model on the phone: ok');
}
main().then(() => process.exit(0), (e) => { process.stderr.write(String(e?.stack ?? e) + "\n"); process.exit(1); });
