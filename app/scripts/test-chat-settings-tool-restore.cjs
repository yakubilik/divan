/** Switching away from a chat's tool and back in ChatSettings restores its saved selection. */
const assert = require('node:assert/strict');
const TR = require('react-test-renderer');
const { R } = require('./render-chat.cjs');
const Settings = require('../app/chat-settings.tsx').default;

const h = R.React.createElement;
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const key of ['error', 'warn']) {
  const original = console[key];
  console[key] = (...args) => {
    if (!/multiple renderers|react-test-renderer is deprecated/.test(String(args[0]))) original(...args);
  };
}

const catalog = {
  claude: {
    models: [
      { id: 'sonnet', label: 'Sonnet', efforts: ['low', 'high'] },
      { id: 'opus', label: 'Opus', efforts: ['low', 'high'] },
    ],
    efforts: ['low', 'high'],
    perm_modes: ['bypass', 'accept-edits', 'ask', 'plan'],
  },
  codex: {
    models: [{ id: 'gpt-5.2-codex', label: 'Codex', efforts: ['minimal', 'high'], default_effort: 'minimal' }],
    efforts: ['minimal', 'high'],
    perm_modes: ['bypass', 'full-auto', 'auto-edit', 'suggest'],
  },
};

async function main() {
  R.words.real();
  const sent = [];
  let tree;
  try {
    const chat = {
      id: 'chat-restore',
      provider: 'claude',
      model: 'opus',
      effort: 'low',
      perm_mode: 'ask',
      cwd: '/dummy',
      title: 'Careful work',
      total_cost_usd: 0,
    };
    R.store.set({
      conn: 'online',
      catalog,
      defaults: { provider: 'claude', model: 'sonnet', effort: 'high', perm_mode: 'bypass', lastAgent: null },
      chats: { 'chat-restore': chat },
      projects: [],
      projectsLoaded: true,
      groups: [],
      accounts: [],
      accountsLoaded: true,
      hostInfo: { versions: {}, default_cwd: '/dummy', roots: ['/dummy'] },
      prefs: {},
      pool: null,
      updateChat: async (_id, patch) => sent.push(patch),
      setDefaults: () => {},
      loadProjects: async () => {},
      loadAccounts: async () => {},
    });
    R.params.set({ id: 'chat-restore' });

    await act(async () => {
      tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Settings)));
    });

    const tap = async (label) => {
      const target = tree.root.findAll(
        (n) => typeof n.props?.onPress === 'function'
          && n.findAll((c) => typeof c.children?.[0] === 'string' && c.children.join('') === label).length > 0
      ).at(-1);
      assert.ok(target, `button ${label} is rendered`);
      await act(async () => { await target.props.onPress(); });
    };

    // Switch to Codex (applies Codex's first model and mode), then back to Claude.
    await tap('Codex');
    await tap('Claude');
    await tap('Save');
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

    assert.equal(sent.length, 1);
    assert.equal(sent[0].provider, 'claude');
    assert.equal(sent[0].model, 'opus');
    assert.equal(sent[0].effort, 'low');
    assert.equal(sent[0].perm_mode, 'ask');
    console.log('Chat settings tool restore: passed');
  } finally {
    if (tree) await act(async () => { tree.unmount(); });
    R.store.reset();
    R.params.reset();
  }
}

main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
