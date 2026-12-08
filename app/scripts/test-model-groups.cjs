/** The model pickers' groups (`modelGroups`), which the panel and the phone
 *  both draw: each tool's first rows are the daemon's `top`, More opens the
 *  rest in `ranked` order (the older versions only a picker reads among them)
 *  with what it left unranked last, the chat's own
 *  model stays in sight, a daemon that ranked nothing still shows rows, and a
 *  tool with no signed-in account is not offered, by the same rule New chat's
 *  tool cards use (`signedInTools`).
 *  The panel keeps its own copy of the file; the two must be the same code, or
 *  the two clients would put different models first. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
require('./render-chat.cjs');   // the app's module resolution, for the .ts it requires
const { modelGroups, signedInTools } = require('../src/model-settings.ts');

const row = (id) => ({ id, label: id, hint: '' });
const catalog = {
  codex: {
    models: ['sol-2', 'astra-2', 'luna-1', 'odd'].map(row), older_models: [row('sol-1')], efforts: [], perm_modes: [],
    ranked: ['astra-2', 'sol-2', 'sol-1', 'luna-1'], top: ['astra-2', 'sol-2', 'luna-1'],
  },
  claude: { models: ['a', 'b', 'c', 'd', 'e'].map(row), efforts: [], perm_modes: [] },
};
const ids = (g) => g.shown.map((m) => m.id);

const [claude, codex] = modelGroups(catalog, null);
assert.deepEqual([claude.provider, codex.provider], ['claude', 'codex'], 'tools come in the app\'s own order');
assert.deepEqual(ids(codex), ['astra-2', 'sol-2', 'luna-1'], 'a tool shows its top');
assert.equal(codex.more, 2, '…and More counts the rest');
assert.deepEqual(ids(claude), ['a', 'b', 'c', 'd'], 'a daemon that ranked nothing shows its first four');

const [mine] = modelGroups(catalog, { provider: 'codex', model: 'sol-1' }, [], 'codex');
assert.deepEqual(ids(mine), ['astra-2', 'sol-2', 'luna-1', 'sol-1'], 'the chosen model stays in sight');
assert.equal(mine.more, 1);

const [all] = modelGroups(catalog, null, ['codex'], 'codex');
assert.deepEqual(ids(all), ['astra-2', 'sol-2', 'sol-1', 'luna-1', 'odd'],
  'More opens every model, an older version in its place and the unranked last');
assert.equal(all.more, 0, '…and leaves no More');

// A tool nobody is signed in to cannot answer, so it is left out; the chat's own
// tool stays, and with no sign-in at all (or none read yet) every tool does.
const signIns = [{ provider: 'claude', logged_in: true }, { provider: 'codex', logged_in: false }];
const tools = (chosen, accounts) => modelGroups(catalog, chosen, [], undefined, accounts).map((g) => g.provider);
assert.deepEqual(tools(null, signIns), ['claude'], 'a tool with no sign-in is not offered');
assert.deepEqual(tools({ provider: 'codex', model: 'odd' }, signIns), ['claude', 'codex'], '…unless the chat is on it');
assert.deepEqual(tools(null, [signIns[1]]), ['claude', 'codex'], 'nobody signed in leaves every tool');
assert.deepEqual(signedInTools(['claude', 'codex', 'gemini'], signIns, 'gemini'), ['claude', 'gemini'],
  'New chat\'s tool cards keep the signed-in tools and the one already chosen');

const root = path.join(__dirname, '..', '..');
assert.equal(fs.readFileSync(path.join(root, 'web/src/lib/model-settings.ts'), 'utf8'),
  fs.readFileSync(path.join(root, 'app/src/model-settings.ts'), 'utf8'), 'the panel and the phone group with one code');

console.log('Model groups: top, More, the chosen model, an unranked daemon, signed-out tools (and tool cards) and one code on both clients passed');
