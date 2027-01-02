/** Module boundaries for the store slices, chat composer, and transcript row
 *  components:
 *
 *    1. `src/timeline.ts` folds chat events without loading `src/store.ts`,
 *       `src/ws.ts`, or `src/outbox.ts`.
 *    2. `src/components/report.tsx` loads `src/components/markdown.tsx` without
 *       loading `src/components/chat.tsx`, `src/components/tool-card.tsx`, or
 *       `src/components/approval-card.tsx`, and `src/transcript.ts` is the
 *       single home of `tilde` and `shortPath`.
 *    3. Typing in `ChatComposer` does not re-render `Conversation`'s transcript
 *       list, while outbox discard and file drops still reach the composer.
 *    4. `scripts/sources.cjs` enumerates every split module, and the original
 *       entry files keep no forwarding copies of moved exports.
 *
 *  Run: node scripts/test-chat-modules.cjs
 */
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const Module = require('node:module');
const path = require('node:path');

const root = path.join(__dirname, '..');

// 1 & 2. Subprocess module-graph checks in clean CommonJS caches.
{
  const probe = `
    const assert = require('node:assert/strict');
    const fs = require('node:fs');
    const path = require('node:path');
    const { transform } = require('sucrase');
    for (const ext of ['.ts', '.tsx']) {
      require.extensions[ext] = (mod, filename) => {
        const code = transform(fs.readFileSync(filename, 'utf8'), {
          transforms: ['typescript', 'jsx', 'imports'],
          filePath: filename,
        }).code;
        mod._compile(code, filename);
      };
    }
    const root = process.cwd();
    const loaded = () => Object.keys(require.cache).map((f) => path.relative(root, f).replace(/\\\\/g, '/'));

    const T = require(path.join(root, 'src/timeline.ts'));
    const items = T.buildTimeline([
      { seq: 1, ts: 1, event: 'message.user', data: { text: 'hi' } },
      { seq: 2, ts: 2, event: 'tool.use', data: { id: 't1', tool: 'Read', input: { file_path: '/a' } } },
      { seq: 3, ts: 3, event: 'tool.result', data: { id: 't1', output: 'ok', is_error: false } },
    ]);
    assert.equal(items.length, 2);
    for (const forbidden of ['src/store.ts', 'src/ws.ts', 'src/outbox.ts']) {
      assert(!loaded().includes(forbidden), 'timeline.ts unexpectedly loaded ' + forbidden);
    }

    const tr = require(path.join(root, 'src/transcript.ts'));
    assert.equal(tr.tilde('/Users/you/work/file.ts'), '~/work/file.ts');
    assert.equal(tr.shortPath('/Users/you/a/b/c.ts'), '~/…/b/c.ts');
  `;
  execFileSync(process.execPath, ['-e', probe], { cwd: root, stdio: 'pipe' });
}

let dropHandler = null;
const beneath = Module._load;
Module._load = function (request, parent, isMain) {
  if (request.endsWith('/modules/drop-target')) {
    return { useFileDrop: (_active, actions) => { dropHandler = actions.onDrop; } };
  }
  return beneath.call(this, request, parent, isMain);
};

const { R } = require('./render-chat.cjs');
const React = R.React, { act } = React, h = React.createElement;
const TR = require('react-test-renderer');
const RN = require('react-native');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

// Check 2: requiring report.tsx after render-chat (which no longer loads store.ts or chat.tsx).
{
  const loadedRel = () => Object.keys(require.cache).map((f) => path.relative(root, f).replace(/\\/g, '/'));
  for (const pre of ['src/components/chat.tsx', 'src/components/tool-card.tsx', 'src/components/approval-card.tsx']) {
    assert(!loadedRel().includes(pre), `render-chat preloaded ${pre}`);
  }
  const { Report } = require(path.join(root, 'src/components/report.tsx'));
  assert.equal(typeof Report, 'function');
  const afterReport = loadedRel();
  assert(afterReport.includes('src/components/markdown.tsx'), 'report.tsx must load components/markdown.tsx');
  for (const forbidden of ['src/components/chat.tsx', 'src/components/tool-card.tsx', 'src/components/approval-card.tsx']) {
    assert(!afterReport.includes(forbidden), `report.tsx unexpectedly loaded ${forbidden}`);
  }
}

// Check 4: source groups know all split modules and entry modules leave no forwarding copies.
{
  const S = require('./sources.cjs');
  assert.deepEqual(S.storeFiles(), [
    'src/store.ts',
    'src/store-accounts.ts',
    'src/store-boards.ts',
    'src/store-chats.ts',
    'src/store-disk.ts',
  ]);
  assert.deepEqual(S.chatScreenFiles(), [
    'app/chat/[id].tsx',
    'src/components/chat-composer.tsx',
    'src/use-voice-note.ts',
  ]);
  assert.deepEqual(S.chatComponentFiles(), [
    'src/components/chat.tsx',
    'src/components/markdown.tsx',
    'src/components/tool-card.tsx',
    'src/components/approval-card.tsx',
  ]);

  for (const f of S.chatComponentFiles()) {
    const code = fs.readFileSync(path.join(root, f), 'utf8');
    assert(!/\bfunction (?:tilde|tildeAll|shortPath)\b/.test(code), `${f} duplicates path scrubbers from transcript.ts`);
  }

  const storeExports = Object.keys(require(path.join(root, 'src/store.ts')));
  for (const moved of ['buildTimeline', 'groupTools', 'OUTBOX_STORAGE', 'history', 'ARCHIVE_PAGE']) {
    assert(!storeExports.includes(moved), `src/store.ts still re-exports ${moved}`);
  }
  const chatExports = Object.keys(require(path.join(root, 'src/components/chat.tsx')));
  for (const moved of ['AssistantText', 'rules', 'browserComplete', 'ToolCard', 'ToolGroup', 'diffSides', 'ApprovalCard', 'SHOWN_CHARS', 'cut', 'askedFor']) {
    assert(!chatExports.includes(moved), `src/components/chat.tsx still re-exports ${moved}`);
  }
}

// Check 3: typing in ChatComposer does not re-render Conversation's FlatList, while restore & drop work.
async function checkComposerIsolation() {
  const alerts = [];
  require('../src/components/overlay').alert = (...args) => alerts.push(args);
  const { Conversation } = require(path.join(root, 'app/chat/[id].tsx'));

  let listRenders = 0;
  const RealFlatList = RN.FlatList;
  RN.FlatList = React.forwardRef(function CountingFlatList(props, ref) {
    listRenders += 1;
    return h(RealFlatList, { ...props, ref });
  });

  const sent = [];
  const lost = { client_id: 'lost-1', host: 'h1', chat_id: 'c1', text: 'restored draft', attachments: [], at: 1, state: 'failed', error: 'offline' };
  R.words.real();
  R.store.reset();
  R.store.set({
    ready: true, conn: 'online', linkGen: 1, accountsLoaded: true, accounts: [], limits: {}, groups: [],
    host: { id: 'h1', name: 'studio' }, activeHostId: 'h1', hostInfo: { name: 'studio', os: 'Darwin' },
    chats: { c1: { id: 'c1', title: 'Walk', status: 'idle', provider: 'claude', model: 'opus', cwd: '/r', updated_at: 1 } },
    loadedChats: { c1: true },
    events: { c1: [{ seq: 1, ts: 1, event: 'message.user', data: { text: 'hello' } }] },
    live: {}, busy: {}, thinking: {}, progress: {}, truncated: {}, earlier: {}, residents: [],
    outbox: [lost],
    openChat: async () => {}, peekChat: async () => {}, holdChat: () => () => {}, frontChat: () => {},
    loadAccounts: async () => {}, markSeen: async () => {}, loadDivan: async () => {}, settleLive: () => {},
    discardSend: async () => lost, retrySend: async () => {},
    uploadAttachment: async (_id, _uri, name) => ({ path: `/up/${name}`, name, kind: 'file' }),
    send: async (id, body, atts) => { sent.push({ id, body, atts: atts.map((a) => a.name) }); },
  });

  let tree;
  try {
    await act(async () => { tree = TR.create(h(Conversation, { id: 'c1' })); });
    const rendersAfterMount = listRenders;
    assert(rendersAfterMount >= 1);

    const field = () => tree.root.findAll((n) => typeof n.props.onChangeText === 'function' && typeof n.props.value === 'string')[0];
    await act(async () => { field().props.onChangeText('a'); });
    await act(async () => { field().props.onChangeText('ab'); });
    await act(async () => { field().props.onChangeText('abc'); });
    assert.equal(field().props.value, 'abc');
    assert.equal(listRenders, rendersAfterMount, 'typing in ChatComposer must not re-render Conversation FlatList');

    // Clear draft, discard failed outbox item -> restored into ChatComposer, drop file -> uploaded and sent together.
    await act(async () => { field().props.onChangeText(''); });
    const failedBubble = tree.root.findAll((n) => n.props.testID === 'out-failed' && typeof n.props.onPress === 'function')[0];
    await act(async () => { failedBubble.props.onPress(); });
    const discardBtn = alerts.at(-1)[2].find((b) => b.style === 'destructive');
    await act(async () => { discardBtn.onPress(); });
    assert.equal(field().props.value, 'restored draft');

    await act(async () => { dropHandler([{ uri: 'file:///tmp/spec.pdf', name: 'spec.pdf' }]); });
    const sendBtn = tree.root.findAll((n) => n.props.accessibilityLabel === 'Send' && typeof n.props.onPress === 'function')[0];
    await act(async () => { sendBtn.props.onPress(); });
    assert.deepEqual(sent, [{ id: 'c1', body: 'restored draft', atts: ['spec.pdf'] }]);
  } finally {
    RN.FlatList = RealFlatList;
    if (tree) await act(async () => tree.unmount());
    Module._load = beneath;
  }
}

checkComposerIsolation().then(() => {
  console.log('Chat modules: pure timeline, isolated report markdown, isolated composer state, and source groups passed');
}).catch((err) => {
  console.error(err);
  process.exit(1);
});
