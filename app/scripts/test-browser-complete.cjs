/** Codex's `::browser-complete{title="…"}` directive stays out of phone chat
 *  prose during streaming, typewriter reveal, completion and stored history
 *  replay (`src/components/chat.tsx`).
 *
 *  Run: node scripts/test-browser-complete.cjs
 */
const Module = require('module');
const { execFileSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const { transform } = require('sucrase');
const kit = require('./ws-live-kit.cjs');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const React = R.React;
const h = React.createElement;
const { act } = React;

// Use the real react-native-markdown-display pipeline, as in test-brand-markdown.cjs.
const MD_SRC = path.join(path.dirname(require.resolve('react-native-markdown-display/package.json')), 'src');
const plainJs = require.extensions['.js'];
require.extensions['.js'] = (mod, filename) => {
  if (!filename.startsWith(MD_SRC)) return plainJs(mod, filename);
  const code = transform(fs.readFileSync(filename, 'utf8'),
    { transforms: ['jsx', 'imports'], jsxRuntime: 'classic', filePath: filename }).code;
  mod._compile(code, filename);
};
const realMd = {};
for (const [req, file] of [
  ['react-native-markdown-display', 'index.js'],
  ['react-native-markdown-display/src/lib/util/cleanupTokens', 'lib/util/cleanupTokens.js'],
  ['react-native-markdown-display/src/lib/util/groupTextTokens', 'lib/util/groupTextTokens.js'],
  ['react-native-markdown-display/src/lib/util/omitListItemParagraph', 'lib/util/omitListItemParagraph.js'],
]) realMd[req] = path.join(MD_SRC, file);

const beneath = Module._load;
Module._load = function load(request, parent, isMain) {
  if (Object.prototype.hasOwnProperty.call(realMd, request)) return beneath.call(this, realMd[request], parent, isMain);
  if (request === 'react-native-webview') return { WebView: () => null };
  return beneath.call(this, request, parent, isMain);
};
const RN = require('react-native');
RN.Image = RN.Image || RN.View;
RN.TouchableWithoutFeedback = RN.TouchableWithoutFeedback || RN.Pressable;
RN.Platform = RN.Platform || { OS: 'ios', select: (o) => o.ios ?? o.default };

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const TR = require('react-test-renderer');
const { ForceScheme } = require(path.join(root, 'src/theme.ts'));
const { UserBubble } = require(path.join(root, 'src/components/chat.tsx'));
const { AssistantText } = require(path.join(root, 'src/components/markdown.tsx'));
const { browserComplete } = require(path.join(root, 'src/browser-complete.ts'));
const { CodeBlock } = require(path.join(root, 'src/components/code.tsx'));
const { buildTimeline } = require(path.join(root, 'src/timeline.ts'));

const checks = [];
const check = (name, ok, detail = '') => checks.push([name, !!ok, detail]);

function mount(el) {
  let r;
  act(() => { r = TR.create(h(ForceScheme, { scheme: 'light' }, el)); });
  return r;
}
function update(r, el) {
  act(() => { r.update(h(ForceScheme, { scheme: 'light' }, el)); });
}
function words(r) {
  const out = [];
  const walk = (n) => {
    if (typeof n === 'string') out.push(n);
    else if (n && Array.isArray(n.children)) n.children.forEach(walk);
  };
  walk(r.toJSON());
  return out.join('');
}

const hasRawDirective = (s) => /(?<![A-Za-z0-9_])::br|browser-complete|\{title=/.test(s);

(async () => {
  // ── 1. Standalone streaming across every chunk split and typewriter prefix ─
  {
    const raw = '::browser-complete{title="Checked deployment status"}';
    const r = mount(h(AssistantText, { text: '', streaming: true }));
    let leaked = null;
    for (let cut = 1; cut <= raw.length; cut++) {
      const prefix = raw.slice(0, cut);
      update(r, h(AssistantText, { text: prefix, streaming: true }));
      const shown = words(r);
      if (hasRawDirective(shown) || (cut < raw.length && /[{}]/.test(shown))) {
        leaked = `cut=${cut} (${JSON.stringify(prefix)}): ${JSON.stringify(shown)}`;
        break;
      }
    }
    check('every streaming/typewriter prefix of a standalone directive hides raw control syntax',
      leaked === null, leaked || '');

    const beforeDone = words(r);
    check('once the closing brace streams in, the human title is already readable',
      beforeDone.includes('Checked deployment status') && !hasRawDirective(beforeDone), beforeDone);

    update(r, h(AssistantText, { text: raw, streaming: false }));
    const settled = words(r);
    check('completion leaves a non-empty assistant bubble with the completion title',
      settled.trim() === 'Checked deployment status' && !hasRawDirective(settled), settled);
    r.unmount();
  }

  // ── 2. Standalone titleless directives never leave an empty assistant bubble ─
  for (const raw of ['::browser-complete{}', '::browser-complete', '::browser-complete{title=""}', '::browser-complete{status="ok"}']) {
    const r = mount(h(AssistantText, { text: raw.slice(0, 8), streaming: true }));
    const mid = words(r);
    update(r, h(AssistantText, { text: raw, streaming: false }));
    const done = words(r);
    check(`${JSON.stringify(raw)} settles to non-empty readable fallback without raw syntax`,
      !hasRawDirective(mid) && !hasRawDirective(done) && done.trim() === 'Completed',
      `mid=${JSON.stringify(mid)} done=${JSON.stringify(done)}`);
    r.unmount();
  }

  // ── 3. Stored history timeline (prose, links, inline/fenced code, user text) ─
  {
    const userLiteral = 'Please explain ::browser-complete{title="user wrote this"} in chat.';
    const storedAssistant = [
      'Checked the deploy on [staging dashboard](https://status.example.com/staging) and https://logs.example.com/run/7.',
      '',
      '::browser-complete{title="Verified staging rollout"}',
      '',
      'Inline `::browser-complete{title="inline code"}` and ``::browser-complete{title="`nested`"}`` stay literal:',
      '',
      '```md',
      '::browser-complete{title="fenced code"}',
      '```',
      '',
      'Everything passed.',
    ].join('\n');

    const timeline = buildTimeline([
      { seq: 1, chat_id: 'c1', event: 'message.user', ts: 1760000001, data: { text: userLiteral, attachments: [] } },
      { seq: 2, chat_id: 'c1', event: 'message.assistant', ts: 1760000002, data: { segment: 0, text: storedAssistant, attachments: [] } },
      { seq: 3, chat_id: 'c1', event: 'turn.done', ts: 1760000003, data: { duration_ms: 800 } },
    ]);

    const userItem = timeline.find((i) => i.kind === 'user');
    const assistantItem = timeline.find((i) => i.kind === 'assistant');

    const ur = mount(h(UserBubble, { text: userItem.data.text }));
    check('user-authored text containing the directive renders verbatim in UserBubble',
      words(ur).includes(userLiteral), words(ur));
    ur.unmount();

    const ar = mount(h(AssistantText, { text: assistantItem.data.text, chatId: 'c1', sentAt: assistantItem.ts }));
    const shown = words(ar);
    const fenced = ar.root.findAllByType(CodeBlock).map((n) => n.props.code);
    const links = ar.root.findAll((n) => typeof n.props?.onPress === 'function');

    check('stored assistant message renders the human completion title',
      shown.includes('Verified staging rollout'), shown);
    check('surrounding prose before and after the directive remains intact',
      shown.includes('Checked the deploy on') && shown.includes('Everything passed.'), shown);
    check('Markdown and bare links remain pressable',
      links.length >= 2 && shown.includes('staging dashboard') && shown.includes('https://logs.example.com/run/7'),
      `links=${links.length} shown=${shown}`);
    check('inline and fenced code examples keep literal directive syntax',
      shown.includes('::browser-complete{title="inline code"}')
      && shown.includes('::browser-complete{title="`nested`"}')
      && fenced.includes('::browser-complete{title="fenced code"}'),
      JSON.stringify({ shown, fenced }));

    // Strip the three intentional code examples and check nothing raw remains in prose.
    const withoutExamples = shown
      .replace('::browser-complete{title="inline code"}', '')
      .replace('::browser-complete{title="`nested`"}', '')
      .replace('::browser-complete{title="fenced code"}', '');
    check('no raw control syntax remains in non-code assistant prose',
      !hasRawDirective(withoutExamples), withoutExamples);
    ar.unmount();
  }

  // ── 4. Missing or partial syntax stays bounded without swallowing later prose ─
  {
    const cases = [
      [
        'missing braces followed by prose',
        'First.\n::browser-complete\nSecond line stays.',
        'First.\nSecond line stays.',
      ],
      [
        'empty braces between paragraphs',
        'First paragraph.\n\n::browser-complete{}\n\nSecond paragraph.',
        'First paragraph.\n\nSecond paragraph.',
      ],
      [
        'unclosed quote bounded by newline',
        'Intro.\n::browser-complete{title="Half written\nLater prose with {braces} and [a link](https://example.com).',
        'Intro.\nLater prose with {braces} and [a link](https://example.com).',
      ],
      [
        'unclosed quote bounded by closing brace on same line',
        'Intro. ::browser-complete{title="Half} Later prose on the same line.',
        'Intro. Later prose on the same line.',
      ],
      [
        'closed title missing closing brace before same-line prose',
        'Intro. ::browser-complete{title="Saved state" Later prose on the same line.',
        'Intro. Saved state Later prose on the same line.',
      ],
      [
        'bare opening brace before same-line prose',
        'Intro. ::browser-complete{ Later prose on the same line.',
        'Intro. Later prose on the same line.',
      ],
      [
        'truncated directive head before newline',
        'Intro.\n::browser-comp\nLater prose after interruption.',
        'Intro.\nLater prose after interruption.',
      ],
      [
        'CSS pseudo-elements, IPv6, and module paths remain untouched',
        'Use ::before and ::backdrop, dial ::1, or inspect crate::browser.',
        'Use ::before and ::backdrop, dial ::1, or inspect crate::browser.',
      ],
    ];
    for (const [name, input, expected] of cases) {
      const actual = browserComplete(input, false);
      const r = mount(h(AssistantText, { text: input }));
      const rendered = words(r);
      r.unmount();
      check(name, actual === expected && !hasRawDirective(actual) && !hasRawDirective(rendered),
        `actual=${JSON.stringify(actual)} rendered=${JSON.stringify(rendered)}`);
    }
  }

  // ── 5. CodexProvider._notification/_item split-chunk emission into AssistantText ─
  {
    const repo = path.join(root, '..');
    let py = kit.python();
    if (!py) {
      try {
        const common = execFileSync('git', ['-C', repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'], { encoding: 'utf8' }).trim();
        if (common) {
          const mainDir = path.dirname(common);
          py = [path.join(mainDir, 'daemon/.venv312/bin/python'), path.join(mainDir, 'daemon/.venv/bin/python')]
            .find((p) => fs.existsSync(p)) || null;
        }
      } catch {}
    }
    if (!py) {
      console.log('  SKIP  CodexProvider live emission check: no daemon Python (set PY)');
      if (process.argv.includes('--require-daemon')) check('daemon Python available for CodexProvider check', false);
    } else {
      const pyScript = [
        'import asyncio, json',
        'from divan.providers.codex import CodexProvider',
        'async def main():',
        '    events = []',
        '    async def emit(event, data, persist):',
        '        events.append({"event": event, "data": data, "persist": persist})',
        '    p = object.__new__(CodexProvider)',
        '    p._segment = 0',
        '    p._seg_text = []',
        '    p._streamed = 0',
        '    p._started_items = set()',
        '    p._carried = False',
        '    p.emit = emit',
        '    raw = \'::browser-complete{title="Checked deployment status"}\'',
        '    await p._notification("item/agentMessage/delta", {"itemId": "msg_1", "delta": raw[:17]})',
        '    await p._notification("item/agentMessage/delta", {"itemId": "msg_1", "delta": raw[17:]})',
        '    await p._notification("item/completed", {"item": {"id": "msg_1", "type": "agentMessage", "text": raw}})',
        '    print(json.dumps(events))',
        'asyncio.run(main())',
      ].join('\n');

      const emitted = JSON.parse(execFileSync(py, ['-c', pyScript], {
        env: { ...process.env, PYTHONPATH: path.join(repo, 'daemon') },
        encoding: 'utf8',
      }));
      check('CodexProvider emits two split text.delta chunks and persisted message.assistant',
        emitted.length === 3
        && emitted[0].event === 'text.delta'
        && emitted[1].event === 'text.delta'
        && emitted[2].event === 'message.assistant'
        && emitted[2].persist === true,
        JSON.stringify(emitted));

      let streamed = emitted[0].data.text;
      const r = mount(h(AssistantText, { text: streamed, streaming: true }));
      const mid1 = words(r);
      check('first CodexProvider split delta hides raw control syntax in AssistantText',
        !hasRawDirective(mid1), mid1);

      streamed += emitted[1].data.text;
      update(r, h(AssistantText, { text: streamed, streaming: true }));
      const mid2 = words(r);
      check('second CodexProvider split delta reveals readable title in AssistantText',
        mid2.includes('Checked deployment status') && !hasRawDirective(mid2), mid2);

      const timeline = buildTimeline([
        { seq: 1, chat_id: 'c1', event: 'message.user', ts: 1760000101, data: { text: 'Check deploy', attachments: [] } },
        { seq: 2, chat_id: 'c1', event: emitted[2].event, ts: 1760000102, data: { ...emitted[2].data, attachments: [] } },
        { seq: 3, chat_id: 'c1', event: 'turn.done', ts: 1760000103, data: { duration_ms: 400 } },
      ]);
      const assistantItem = timeline.find((i) => i.kind === 'assistant');
      update(r, h(AssistantText, { text: assistantItem.data.text, streaming: false }));
      const settled = words(r);
      check('CodexProvider item/completed message.assistant settles cleanly via buildTimeline',
        settled.trim() === 'Checked deployment status' && !hasRawDirective(settled), settled);
      r.unmount();
    }
  }

  let failed = 0;
  for (const [name, ok, detail] of checks) {
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${ok || !detail ? '' : `\n      ${detail}`}`);
    if (!ok) failed++;
  }
  console.log(`\n${checks.length - failed}/${checks.length} browser-complete app checks passed`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
