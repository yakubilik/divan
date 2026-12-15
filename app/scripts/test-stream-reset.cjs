/** Retried `text.delta` events carrying `reset: true` clear or replace the open
 *  live streaming bubble in `app/src/store.ts`, both when flushed synchronously
 *  ahead of another event (`thinking.delta`) and when coalesced inside the
 *  80 ms `pendingDeltas` buffer window.
 *
 *  Run: node scripts/test-stream-reset.cjs
 */
const path = require('path');
require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const { useStore } = require(path.join(root, 'src/store.ts'));
const { client } = require(path.join(root, 'src/ws.ts'));

client.call = async (type, data) => {
  if (type === 'chat.get') {
    return {
      chat: { id: data.chat_id, title: data.chat_id },
      events: [{ event: 'message.user', chat_id: data.chat_id, seq: 1, data: { text: 'Ask' }, ts: 1 }],
      more: false,
      busy: true,
    };
  }
  if (type === 'chat.list') return { chats: [], groups: [], people: { names: [], me: null } };
  return {};
};

const frame = (e) => client.handle(JSON.stringify({ type: 'event', ...e }));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const checks = [];
const check = (name, ok) => checks.push([name, Boolean(ok)]);

const ready = (async () => {
  client.setStatus('online');
  await useStore.getState().openChat('c-reset');

  // 1. Normal text.delta without reset appends across flushes.
  frame({ event: 'turn.started', chat_id: 'c-reset', data: {} });
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'Normal ' } });
  await sleep(100);
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'stream.' } });
  await sleep(100);
  check('normal text.delta without reset appends into live[cid]',
    useStore.getState().live['c-reset']?.text === 'Normal stream.'
    && useStore.getState().live['c-reset']?.segment === 0);

  // 2. Clear-only reset followed by thinking.delta clears live[cid] to null immediately.
  frame({ event: 'turn.started', chat_id: 'c-reset', data: {} });
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'Checking micro' } });
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'phone ac' } });
  await sleep(100);
  check('aborted fragment landed in live[cid] before retry',
    useStore.getState().live['c-reset']?.text === 'Checking microphone ac');

  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: '', reset: true } });
  frame({ event: 'thinking.delta', chat_id: 'c-reset', data: { text: 'Retrying response...' } });
  check('clear-only reset flushed before thinking.delta clears live[cid] to null',
    useStore.getState().live['c-reset'] === null
    && useStore.getState().thinking['c-reset'] === 'Retrying response...');

  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'Microphone access is enabled.' } });
  await sleep(100);
  check('retried text.delta starts cleanly without the aborted prefix',
    useStore.getState().live['c-reset']?.text === 'Microphone access is enabled.');

  // 3. Clear-only reset flushed by the 80ms delta timer alone (no following event) clears live[cid].
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: '', reset: true } });
  await sleep(110);
  check('clear-only reset flushed by timer sets live[cid] to null',
    useStore.getState().live['c-reset'] === null);

  // 4. Reset inside the 80ms buffer window discards pending aborted text and keeps reset: true
  // while subsequent deltas for the same segment append before the flush timer fires.
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'Already on screen ' } });
  await sleep(100);
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'plus buffered tail' } });
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: '', reset: true } });
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'Retried ' } });
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'in one window.' } });
  await sleep(110);
  check('buffered clear-only reset + subsequent deltas overwrite old live[cid] instead of appending',
    useStore.getState().live['c-reset']?.text === 'Retried in one window.');

  // 5. Reset carrying replacement text replaces live[cid] and appends subsequent chunks.
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'Clean replacement ', reset: true } });
  frame({ event: 'text.delta', chat_id: 'c-reset', data: { segment: 0, text: 'answer.' } });
  frame({ event: 'message.assistant', chat_id: 'c-reset', seq: 2, ts: 2,
          data: { segment: 0, text: 'Clean replacement answer.' } });
  const settled = useStore.getState().live['c-reset'];
  check('replacement-text reset replaces live[cid] and settles with message.assistant',
    settled?.text === 'Clean replacement answer.' && settled?.final === true);
})().catch((e) => checks.push([`stream-reset: ran (${e?.stack || e})`, false]));

module.exports = { checks, ready };
if (require.main === module) {
  ready.then(() => {
    let bad = 0;
    for (const [name, ok] of checks) {
      console.log((ok ? '  ok    ' : '  FAIL  ') + name);
      if (!ok) bad++;
    }
    console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
    process.exit(bad ? 1 : 0);
  });
}
