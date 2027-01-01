/** Model-specific choices and the two real limit surfaces; no device or network. */
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const { chatLimits, modelEffort } = require('../src/model-settings.ts');
const h = R.React.createElement;
const catalog = {
  claude: { models: [{ id: 'haiku', model_id: 'full-haiku', label: 'Haiku', efforts: [] }, { id: 'large', label: 'Large', efforts: ['low', 'high'] }],
    efforts: ['low', 'high'], perm_modes: ['bypass', 'safe'] },
  codex: { models: [{ id: 'next', label: 'Next', efforts: ['minimal', 'high'], default_effort: 'minimal' }],
    efforts: ['high'], perm_modes: ['bypass', 'safe'] },
};
assert.equal(modelEffort(catalog.claude, 'haiku', 'high'), null);
assert.equal(modelEffort(catalog.claude, 'full-haiku', 'high'), null);
assert.equal(modelEffort(catalog.codex, 'next', null), 'minimal');
assert.equal(modelEffort(catalog.codex, 'next', 'minimal'), 'minimal');
assert.deepEqual(chatLimits('codex', '3', '2.50'), {});
assert.deepEqual(chatLimits('claude', '3', '$2.50'), { max_turns: 3, max_budget_usd: 2.5 });
assert.deepEqual(chatLimits('claude', '', '2,50'), { max_turns: null, max_budget_usd: 2.5 });
assert.deepEqual(chatLimits('claude', '', '5,50'), { max_turns: null, max_budget_usd: 5.5 });
assert.deepEqual(chatLimits('claude', '  ', '$2,50'), { max_turns: null, max_budget_usd: 2.5 });
assert.throws(() => chatLimits('claude', '1.5', ''), /integer/);
for (const [turns, budget] of [['0', ''], ['2,5', ''], ['', '.'], ['', ','], ['', '$'], ['', '0'], ['', '1,2,3']]) {
  assert.throws(() => chatLimits('claude', turns, budget), /Limits must be positive finite numbers/);
}
const NewChat = require('../app/new-chat.tsx').default;
const Settings = require('../app/chat-settings.tsx').default;
const ModelSheet = require('../app/model-sheet.tsx').default;
R.words.real();
const sent = [];
const payloadMode = process.argv.includes('--payloads');
const cwd = payloadMode ? require('node:fs').readFileSync(0, 'utf8').trim() : '/dummy';
const cases = [];
const selections = [];
const TR = require('react-test-renderer');
const { act } = R.React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const key of ['error', 'warn']) {
  const original = console[key];
  console[key] = (...args) => {
    if (!/multiple renderers|react-test-renderer is deprecated/.test(String(args[0]))) original(...args);
  };
}
async function main() {
  try {
    for (const provider of ['claude', 'codex']) {
      const model = provider === 'claude' ? 'large' : 'next';
      const chat = { id: 'dummy', provider, model, effort: 'high', perm_mode: 'bypass',
        cwd, title: 'Sample', total_cost_usd: 0, max_turns: 3, max_budget_usd: 2.5 };
      R.store.set({ conn: 'online', catalog, defaults: { provider, model, effort: 'high', perm_mode: 'bypass', lastAgent: null },
        chats: { dummy: chat }, projects: [], projectsLoaded: true, groups: [], accounts: [], accountsLoaded: true,
        hostInfo: { versions: {}, default_cwd: '/dummy', roots: ['/dummy'] }, prefs: {}, pool: null,
        updateChat: async (id, patch) => sent.push(patch), setDefaults: () => {},
        loadProjects: async () => {}, loadAccounts: async () => {},
      });
      R.params.set({ id: 'dummy' });
      const createMarkup = R.render('dark', h(NewChat));
      assert.equal(createMarkup.includes('caps apply to each request'), provider === 'claude');
      const settingsMarkup = R.render('dark', h(Settings));
      assert.equal(settingsMarkup.includes('caps apply to each request'), provider === 'claude');
      const save = R.presses().find((p) => p.text === 'Save');
      assert.ok(save, 'settings can still be saved');
      await save.press();
      await new Promise((resolve) => setTimeout(resolve, 0));
      const patch = sent.at(-1);
      assert.ok(patch);
      assert.equal('max_turns' in patch, provider === 'claude');
      assert.equal('max_budget_usd' in patch, provider === 'claude');
    }
    for (const selection of [
      { provider: 'codex', model: 'retired', effort: 'old' },
      { provider: 'claude', model: 'retired', effort: 'old' },
      { provider: 'claude', model: 'haiku', effort: 'high' },
    ]) {
      const chat = { id: 'dummy', ...selection, perm_mode: 'bypass', cwd,
        title: 'Saved chat', total_cost_usd: 0, max_turns: 3, max_budget_usd: 2.5 };
      for (const [screen, component, button] of [
        ['settings', Settings, 'Save'], ['model-sheet', ModelSheet, 'safe'],
      ]) {
        R.store.set({ chats: { dummy: chat } });
        R.render('dark', h(component));
        let tree;
        try {
          // Mount as well: opening settings must not normalize a legacy row
          // in an effect before the person presses Save.
          await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(component))); });
          const action = R.presses().filter((p) => p.text === button).at(-1);
          assert.ok(action, `${screen}: ${button} is available`);
          const count = sent.length;
          await act(async () => { await action.press(); });
          await act(async () => { await new Promise((resolve) => setTimeout(resolve, screen === 'model-sheet' ? 280 : 0)); });
          assert.equal(sent.length, count + 1);
          const patch = sent.at(-1);
          assert.equal(patch.model, chat.model);
          assert.equal(patch.effort, chat.effort);
          if (screen === 'model-sheet') assert.equal(patch.perm_mode, 'safe');
          cases.push({ screen, chat, patch });
          if (chat.provider === 'claude' && chat.model === 'retired') {
            const pick = R.presses().filter((p) => p.text === 'Haiku').at(-1);
            assert.ok(pick, 'a current model can replace the retired model');
            await act(async () => { await pick.press(); });
            if (screen === 'settings') {
              await act(async () => { await R.presses().filter((p) => p.text === 'Save').at(-1).press(); });
            }
            await act(async () => { await new Promise((resolve) => setTimeout(resolve, screen === 'model-sheet' ? 280 : 0)); });
            const selected = sent.at(-1);
            assert.equal(selected.model, 'haiku');
            assert.equal(selected.effort, null);
            selections.push({ screen, chat, patch: selected });
          }
        } finally {
          if (tree) await act(async () => { tree.unmount(); });
        }
      }
    }
    // A save that did not touch the title leaves the computer free to name the
    // chat: no title goes with it. One typed by hand does.
    {
      const chat = { id: 'dummy', provider: 'claude', model: 'large', effort: 'high', perm_mode: 'bypass', cwd,
        title: 'New chat', total_cost_usd: 0 };
      R.store.set({ chats: { dummy: chat } });
      let tree;
      await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Settings))); });
      const press = async () => {
        await act(async () => { await R.presses().filter((p) => p.text === 'Save').at(-1).press(); });
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
        return sent.at(-1);
      };
      const untouched = await press();
      assert.ok(!('title' in untouched), 'a save that did not touch the title sends none');
      const field = tree.root.findAll((n) => n.props.placeholder === 'Chat name' && typeof n.props.onChangeText === 'function')[0];
      await act(async () => { field.props.onChangeText('Picked by hand'); });
      assert.equal((await press()).title, 'Picked by hand', 'a title typed by hand is sent');
      const budgetField = tree.root.findAll((n) => n.props.keyboardType === 'decimal-pad' && typeof n.props.onChangeText === 'function')[0];
      await act(async () => { budgetField.props.onChangeText('5,50'); });
      assert.equal((await press()).max_budget_usd, 5.5, 'a decimal-comma budget saves its numeric amount');
      const beforeInvalid = sent.length;
      await act(async () => { budgetField.props.onChangeText(','); });
      await press();
      assert.equal(sent.length, beforeInvalid, 'an unparsable budget does not send a save');
      await act(async () => { tree.unmount(); });
    }
    // A tool none of the model groups is for, the demo's, still lists its model.
    R.store.set({ catalog: { demo: { models: [{ id: 'demo', label: 'Scripted replies', hint: '' }], efforts: [], perm_modes: ['ask'] } },
      chats: { dummy: { id: 'dummy', provider: 'demo', model: 'demo', effort: null, perm_mode: 'ask', cwd, title: 'Sample', total_cost_usd: 0 } } });
    R.params.set({ id: 'dummy' });
    assert.ok(R.render('dark', h(ModelSheet)).includes('Scripted replies'), 'the demo chat\'s model sheet lists its model');
    console.log(payloadMode ? JSON.stringify({ catalog, cases, selections })
      : 'Provider settings: model efforts, visible limits and six legacy mobile payloads passed');
  } finally { R.store.reset(); R.params.reset(); }
}
main().catch((e) => { console.error(e); process.exitCode = 1; });
