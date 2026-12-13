#!/usr/bin/env node
/** Codex's `::browser-complete{title="…"}` directive stays out of chat prose on
 *  the web panel, both while streaming token-by-token and when replaying stored
 *  history (`src/components/Bubble.tsx`, `src/components/Timeline.tsx`).
 *
 *     cd web && npm test
 */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM, VirtualConsole } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'browser-complete');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/Timeline.tsx', 'src/components/Bubble.tsx', 'src/lib/timeline.ts', 'src/lib/fleet.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}

const quiet = new VirtualConsole();
quiet.on('jsdomError', (e) => { if (!/getContext/.test(String(e?.message))) console.error(e); });
const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/', virtualConsole: quiet });
Object.assign(globalThis, {
  window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
  localStorage: dom.window.localStorage, IS_REACT_ACT_ENVIRONMENT: true,
});

const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const { Timeline } = await import(pathToFileURL(join(out, 'src/components/Timeline.js')).href);
const { Bubble, Prose, browserComplete } = await import(pathToFileURL(join(out, 'src/components/Bubble.js')).href);
const { apply, useLogs, logKey } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')).href);
const { RacClient } = await import(pathToFileURL(join(out, 'src/lib/ws.js')).href);
RacClient.prototype.connect = function () {};
const { useFleet, clientFor, hostKey } = await import(pathToFileURL(join(out, 'src/lib/fleet.js')).href);

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}

const rootEl = document.getElementById('root');
const root = createRoot(rootEl);
const renderTimeline = (items, busy = false) =>
  act(async () => root.render(h(Timeline, { hostKey: 'studio', chatId: 'c1', items, busy, onRespond: async () => {} })));

const hasRawDirective = (s) => /(?<![A-Za-z0-9_])::br|browser-complete|\{title=/.test(s);

console.log('── standalone streaming split across chunks');
{
  const raw = '::browser-complete{title="Checked deployment status"}';
  const now = 1_760_000_000;
  let badSplit = null;
  for (let cut = 1; cut < raw.length; cut++) {
    const first = raw.slice(0, cut);
    const second = raw.slice(cut);
    let items = apply([], { seq: 1, chat_id: 'c1', event: 'message.user', ts: now, data: { text: 'Check deploy' } });
    items = apply(items, { seq: null, chat_id: 'c1', event: 'text.delta', ts: now + 1, data: { segment: 0, text: first } });
    await renderTimeline(items, true);
    const midText = rootEl.textContent || '';
    if (hasRawDirective(midText) || /[{}]/.test(midText)) {
      badSplit = `cut=${cut} (${JSON.stringify(first)}): rendered ${JSON.stringify(midText)}`;
      break;
    }
    items = apply(items, { seq: null, chat_id: 'c1', event: 'text.delta', ts: now + 1, data: { segment: 0, text: second } });
    await renderTimeline(items, true);
    const fullDeltaText = rootEl.textContent || '';
    if (hasRawDirective(fullDeltaText) || !fullDeltaText.includes('Checked deployment status')) {
      badSplit = `cut=${cut} after second delta: rendered ${JSON.stringify(fullDeltaText)}`;
      break;
    }
  }
  ok('every two-chunk split of a standalone directive hides control syntax while streaming', badSplit === null, badSplit);

  // Full multi-chunk streaming replay through completion (`message.assistant` + `turn.done`).
  const chunks = [':', ':brow', 'ser-complete{ti', 'tle="Checked ', 'deployment status"}'];
  let items = apply([], { seq: 1, chat_id: 'c1', event: 'message.user', ts: now, data: { text: 'Check deploy' } });
  let leaked = null;
  for (const chunk of chunks) {
    items = apply(items, { seq: null, chat_id: 'c1', event: 'text.delta', ts: now + 1, data: { segment: 0, text: chunk } });
    await renderTimeline(items, true);
    const text = rootEl.textContent || '';
    if (hasRawDirective(text)) { leaked = `${chunk} -> ${text}`; break; }
  }
  ok('multi-chunk streaming replay never exposes raw control syntax', leaked === null, leaked);

  items = apply(items, { seq: 2, chat_id: 'c1', event: 'message.assistant', ts: now + 2, data: { segment: 0, text: raw, attachments: [] } });
  items = apply(items, { seq: 3, chat_id: 'c1', event: 'turn.done', ts: now + 3, data: { duration_ms: 900 } });
  await renderTimeline(items, false);
  const doneText = rootEl.textContent || '';
  ok('completion preserves the human-readable title and leaves a non-empty answer',
    doneText.includes('Checked deployment status') && !hasRawDirective(doneText), doneText);
}

console.log('── standalone directive without title never leaves an empty bubble');
{
  const now = 1_760_000_100;
  for (const raw of ['::browser-complete{}', '::browser-complete', '::browser-complete{title=""}', '::browser-complete{status="ok"}']) {
    let items = apply([], { seq: 1, chat_id: 'c1', event: 'message.user', ts: now, data: { text: 'Finish browser task' } });
    items = apply(items, { seq: null, chat_id: 'c1', event: 'text.delta', ts: now + 1, data: { segment: 0, text: raw.slice(0, 7) } });
    await renderTimeline(items, true);
    const streamingText = rootEl.textContent || '';
    items = apply(items, { seq: 2, chat_id: 'c1', event: 'message.assistant', ts: now + 2, data: { segment: 0, text: raw, attachments: [] } });
    items = apply(items, { seq: 3, chat_id: 'c1', event: 'turn.done', ts: now + 3, data: {} });
    await renderTimeline(items, false);
    const completedText = rootEl.textContent || '';
    ok(`${JSON.stringify(raw)} settles to readable non-empty fallback without raw syntax`,
      !hasRawDirective(streamingText) && !hasRawDirective(completedText) && completedText.includes('Completed'),
      `streaming=${JSON.stringify(streamingText)} done=${JSON.stringify(completedText)}`);
  }
}

console.log('── stored history load and reload (prose, links, code, user text)');
{
  const now = 1_760_000_200;
  const userLiteral = 'Why did ::browser-complete{title="user literal"} appear earlier?';
  const storedAssistant = [
    'Checked the rollout on [staging status](https://status.example.com/staging) and https://logs.example.com/build/9.',
    '',
    '::browser-complete{title="Verified staging rollout"}',
    '',
    'Inline syntax like `::browser-complete{title="inline code"}` and ``::browser-complete{title="`double`"}`` stays literal:',
    '',
    '```md',
    '::browser-complete{title="fenced code"}',
    '```',
    '',
    'All checks are green.',
  ].join('\n');

  const storedEvents = [
    { seq: 1, chat_id: 'hist-1', event: 'message.user', ts: now, data: { text: userLiteral, attachments: [] } },
    { seq: 2, chat_id: 'hist-1', event: 'message.assistant', ts: now + 2, data: { segment: 0, text: storedAssistant, attachments: [] } },
    { seq: 3, chat_id: 'hist-1', event: 'turn.done', ts: now + 3, data: { duration_ms: 1200 } },
  ];

  let calls = 0;
  const cfg = { host: 'fixture.invalid', port: 9, token: 'dummy', name: 'Fixture' };
  useFleet.getState().addHost(cfg);
  const host = hostKey(cfg);
  const client = clientFor(host);
  client.call = async (method, params) => {
    if (method === 'chat.get' && params.chat_id === 'hist-1') {
      calls++;
      return { events: storedEvents, busy: false, truncated: false, more: false, pending_approvals: [] };
    }
    throw new Error(`unexpected RPC ${method}`);
  };

  const release = useLogs.getState().retain(host, 'hist-1');
  await useLogs.getState().open(host, 'hist-1');
  // Simulate a cold reload by forgetting and reopening from stored daemon history.
  release();
  useLogs.getState().forget(host, 'hist-1');
  const releaseReloaded = useLogs.getState().retain(host, 'hist-1');
  await useLogs.getState().open(host, 'hist-1');

  const loaded = useLogs.getState().logs[logKey(host, 'hist-1')];
  await renderTimeline(loaded.items, loaded.busy);
  releaseReloaded();

  const fullText = rootEl.textContent || '';
  const codes = [...rootEl.querySelectorAll('code')].map((el) => el.textContent);
  const pres = [...rootEl.querySelectorAll('pre')].map((el) => el.textContent);
  const links = [...rootEl.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')]);

  ok('history opened and reloaded from chat.get', calls === 2 && loaded.items.length === 3, `calls=${calls}`);
  ok('user-authored directive text stays intact in the user bubble', fullText.includes(userLiteral), fullText);
  ok('assistant directive is normalized to its human title', fullText.includes('Verified staging rollout'), fullText);
  ok('surrounding prose before and after the directive stays intact',
    fullText.includes('Checked the rollout on') && fullText.includes('All checks are green.'), fullText);
  ok('Markdown and bare links stay intact and clickable',
    links.some(([label, href]) => label === 'staging status' && href === 'https://status.example.com/staging')
    && links.some(([label, href]) => label === 'https://logs.example.com/build/9' && href === 'https://logs.example.com/build/9'),
    JSON.stringify(links));
  ok('inline and fenced code examples retain literal directive syntax',
    codes.includes('::browser-complete{title="inline code"}')
    && pres.some((p) => p.includes('::browser-complete{title="fenced code"}')),
    JSON.stringify({ codes, pres }));

  // Verify no raw directive leaked into non-code assistant prose.
  const assistantClone = rootEl.cloneNode(true);
  for (const el of assistantClone.querySelectorAll('code, pre')) el.remove();
  const nonCodeWithoutUser = (assistantClone.textContent || '').replace(userLiteral, '').replace('``::browser-complete{title=""}``', '');
  // Note: web `inline()` matches single-backtick `...`; double-backtick span is protected in `browserComplete()`.
  const proseOnly = browserComplete([
    'Before.',
    '::browser-complete{title="Verified staging rollout"}',
    'After.',
  ].join('\n'), false);
  ok('non-code assistant prose has no raw control syntax',
    !hasRawDirective(proseOnly) && proseOnly === 'Before.\nVerified staging rollout\nAfter.',
    JSON.stringify({ proseOnly, nonCodeWithoutUser }));

  // Also check `<Bubble><Prose .../></Bubble>` (used for user notes on ticket threads).
  await act(async () => root.render(h(Bubble, null, h(Prose, { text: userLiteral }))));
  ok('Prose inside a user Bubble also leaves user-authored text untouched',
    (rootEl.textContent || '') === userLiteral, rootEl.textContent);
}

console.log('── missing or partial syntax stays bounded without swallowing later prose');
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
    ok(name, actual === expected && !hasRawDirective(actual), `got ${JSON.stringify(actual)}, expected ${JSON.stringify(expected)}`);
  }
}

console.log('── CodexProvider._notification/_item split-chunk emission into Timeline');
{
  const repo = resolve(web, '..');
  let mainRepo = repo;
  try {
    const common = execFileSync('git', ['-C', repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'], { encoding: 'utf8' }).trim();
    if (common) mainRepo = dirname(common);
  } catch {}
  const candidates = [
    process.env.PYTHON,
    process.env.PY,
    join(repo, 'daemon/.venv312/bin/python'),
    join(repo, 'daemon/.venv/bin/python'),
    join(mainRepo, 'daemon/.venv312/bin/python'),
    join(mainRepo, 'daemon/.venv/bin/python'),
  ].filter(Boolean);
  const py = candidates.find((p) => existsSync(p)) || null;

  if (!py) {
    console.log('  SKIP  CodexProvider live emission check: no daemon Python (set PYTHON)');
    if (process.argv.includes('--require-daemon')) ok('daemon Python available for CodexProvider check', false);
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
      env: { ...process.env, PYTHONPATH: join(repo, 'daemon') },
      encoding: 'utf8',
    }));
    ok('CodexProvider emits two split text.delta chunks and persisted message.assistant',
      emitted.length === 3
      && emitted[0].event === 'text.delta'
      && emitted[1].event === 'text.delta'
      && emitted[2].event === 'message.assistant'
      && emitted[2].persist === true,
      JSON.stringify(emitted));

    const now = 1_760_000_300;
    let items = apply([], { seq: 1, chat_id: 'c1', event: 'message.user', ts: now, data: { text: 'Check deploy' } });
    items = apply(items, { seq: null, chat_id: 'c1', event: emitted[0].event, ts: now + 1, data: emitted[0].data });
    await renderTimeline(items, true);
    const firstChunkText = rootEl.textContent || '';
    ok('first CodexProvider split delta hides raw control syntax in Timeline',
      !hasRawDirective(firstChunkText), firstChunkText);

    items = apply(items, { seq: null, chat_id: 'c1', event: emitted[1].event, ts: now + 1, data: emitted[1].data });
    await renderTimeline(items, true);
    const secondChunkText = rootEl.textContent || '';
    ok('second CodexProvider split delta reveals readable title without control syntax',
      secondChunkText.includes('Checked deployment status') && !hasRawDirective(secondChunkText), secondChunkText);

    items = apply(items, { seq: 2, chat_id: 'c1', event: emitted[2].event, ts: now + 2, data: { ...emitted[2].data, attachments: [] } });
    items = apply(items, { seq: 3, chat_id: 'c1', event: 'turn.done', ts: now + 3, data: { duration_ms: 400 } });
    await renderTimeline(items, false);
    const finalText = rootEl.textContent || '';
    ok('CodexProvider item/completed message.assistant settles cleanly in Timeline',
      finalText.includes('Checked deployment status') && !hasRawDirective(finalText), finalText);
  }
}

await act(async () => root.unmount());
rmSync(out, { recursive: true, force: true });
if (failures) { console.error(`\n${failures} failed`); process.exit(1); }
console.log('\nall browser-complete web checks passed');
