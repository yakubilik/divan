#!/usr/bin/env node
/** Retried `text.delta` events carrying `reset: true` clear or replace an open
 *  streaming assistant bubble in `web/src/lib/timeline.ts` without touching
 *  completed segments or mutating `items` when nothing was open.
 *
 *     cd web && node scripts/test-stream-reset.mjs
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM, VirtualConsole } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'stream-reset');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

try {
  execFileSync(join(web, 'node_modules/.bin/tsc'), [
    'src/components/Timeline.tsx', 'src/lib/timeline.ts', 'src/lib/fleet.ts', 'src/vite-env.d.ts',
    '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
    '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
  ], { cwd: web, stdio: 'inherit' });
  for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
    if (!f.name.endsWith('.js')) continue;
    const file = join(f.parentPath ?? f.path, f.name);
    writeFileSync(file, readFileSync(file, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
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
  const { apply, useLogs, logKey } = await import(pathToFileURL(join(out, 'src/lib/timeline.js')).href);
  const { RacClient } = await import(pathToFileURL(join(out, 'src/lib/ws.js')).href);
  RacClient.prototype.connect = function () {};
  const { useFleet, clientFor, hostKey } = await import(pathToFileURL(join(out, 'src/lib/fleet.js')).href);

  const rootEl = document.getElementById('root');
  const root = createRoot(rootEl);
  const renderTimeline = (items, busy = true) =>
    act(async () => root.render(h(Timeline, { hostKey: 'studio', chatId: 'c1', items, busy, onRespond: async () => {} })));

  const now = 1_765_000_000;
  const ev = (event, data, seq = null, tsOffset = 0) => ({
    seq, chat_id: 'c1', event, data, ts: now + tsOffset,
  });

  // 1. Normal text.delta without reset behaves identically.
  {
    let items = apply([], ev('message.user', { text: 'Hello' }, 1, 0));
    items = apply(items, ev('text.delta', { segment: 0, text: 'First ' }, null, 1));
    items = apply(items, ev('text.delta', { segment: 0, text: 'part.' }, null, 2));
    assert.equal(items.length, 2);
    assert.equal(items[1].kind, 'assistant');
    assert.equal(items[1].text, 'First part.');
    assert.equal(items[1].done, false);
    items = apply(items, ev('message.assistant', { segment: 0, text: 'First part.' }, 2, 3));
    assert.equal(items[1].done, true);
  }

  // 2. Clear-only reset removes an aborted open bubble before thinking.delta and retried answer.
  {
    let items = apply([], ev('message.user', { text: 'Check microphone' }, 1, 0));
    items = apply(items, ev('text.delta', { segment: 0, text: 'Checking micro' }, null, 1));
    items = apply(items, ev('text.delta', { segment: 0, text: 'phone ac' }, null, 2));
    await renderTimeline(items, true);
    assert.ok((rootEl.textContent || '').includes('Checking microphone ac'));

    items = apply(items, ev('text.delta', { segment: 0, text: '', reset: true }, null, 3));
    assert.deepEqual(items.map((i) => i.kind), ['user']);
    items = apply(items, ev('thinking.delta', { text: 'Retrying after stalled stream...' }, null, 4));
    assert.deepEqual(items.map((i) => i.kind), ['user', 'thinking']);
    await renderTimeline(items, true);
    assert.ok(!(rootEl.textContent || '').includes('Checking microphone ac'));

    items = apply(items, ev('text.delta', { segment: 0, text: 'Microphone access is enabled.' }, null, 5));
    items = apply(items, ev('message.assistant', { segment: 0, text: 'Microphone access is enabled.' }, 2, 6));
    assert.deepEqual(items.map((i) => i.kind), ['user', 'thinking', 'assistant']);
    assert.equal(items[2].text, 'Microphone access is enabled.');
    assert.equal(items[2].done, true);
    await renderTimeline(items, false);
    assert.ok((rootEl.textContent || '').includes('Microphone access is enabled.'));
    assert.ok(!(rootEl.textContent || '').includes('Checking microphone ac'));
  }

  // 3. Clear-only reset when no open bubble exists for the segment returns the exact original items reference.
  {
    const base = apply([], ev('message.user', { text: 'No open bubble' }, 1, 0));
    const after = apply(base, ev('text.delta', { segment: 0, text: '', reset: true }, null, 1));
    assert.equal(after, base);
  }

  // 4. Reset with replacement text replaces the open bubble and allows subsequent chunks to append.
  {
    let items = apply([], ev('message.user', { text: 'Explain status' }, 1, 0));
    items = apply(items, ev('text.delta', { segment: 0, text: 'Truncated old ' }, null, 1));
    items = apply(items, ev('text.delta', { segment: 0, text: 'Fresh replacement ', reset: true }, null, 2));
    items = apply(items, ev('text.delta', { segment: 0, text: 'text.' }, null, 3));
    assert.equal(items.length, 2);
    assert.equal(items[1].kind, 'assistant');
    assert.equal(items[1].done, false);
    assert.equal(items[1].text, 'Fresh replacement text.');
  }

  // 5. Completed earlier segments stay intact when a later open segment resets.
  {
    let items = apply([], ev('message.user', { text: 'Run job' }, 1, 0));
    items = apply(items, ev('message.assistant', { segment: 0, text: 'Interim status saved.' }, 2, 1));
    items = apply(items, ev('text.delta', { segment: 1, text: 'Aborted second bubble' }, null, 2));
    items = apply(items, ev('text.delta', { segment: 1, text: '', reset: true }, null, 3));
    assert.equal(items.length, 2);
    assert.equal(items[1].kind, 'assistant');
    assert.equal(items[1].segment, 0);
    assert.equal(items[1].done, true);
    assert.equal(items[1].text, 'Interim status saved.');
  }

  // 6. Live useLogs.feed() propagates a clear-only reset into store state.
  {
    const cfg = { host: 'reset-fixture.invalid', port: 9, token: 'dummy', name: 'ResetFixture' };
    useFleet.getState().addHost(cfg);
    const host = hostKey(cfg);
    const client = clientFor(host);
    client.call = async (method) => {
      if (method === 'chat.get') {
        return {
          events: [ev('message.user', { text: 'Live test' }, 1, 0)],
          busy: true, truncated: false, more: false, pending_approvals: [],
        };
      }
      throw new Error(`unexpected RPC ${method}`);
    };
    const release = useLogs.getState().retain(host, 'c1');
    await useLogs.getState().open(host, 'c1');
    useLogs.getState().feed(host, ev('text.delta', { segment: 0, text: 'Dangling fragment' }, null, 1));
    const key = logKey(host, 'c1');
    assert.equal(useLogs.getState().logs[key].items.length, 2);
    useLogs.getState().feed(host, ev('text.delta', { segment: 0, text: '', reset: true }, null, 2));
    assert.equal(useLogs.getState().logs[key].items.length, 1);
    assert.equal(useLogs.getState().logs[key].items[0].kind, 'user');
    release();
  }

  await act(async () => root.unmount());
  console.log('ok: web timeline resets open streaming bubbles cleanly');
} finally {
  rmSync(out, { recursive: true, force: true });
}
