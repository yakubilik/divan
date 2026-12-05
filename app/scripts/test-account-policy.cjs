// Quota belongs to the provider that reported it.
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');

(async () => {
  try {
    useStore.setState({ chats: { c: { id: 'c', provider: 'claude', account_id: 'new' } }, limits: {} });
    const report = (data) => client.handle(JSON.stringify({ type: 'event', event: 'limits', chat_id: 'c',
      seq: null, data: { window: 'five_hour', status: 'allowed', utilization: 0.4, ...data } }));
    report({ account_id: 'old', provider: 'claude' });
    assert.equal(useStore.getState().limits.old[0].utilization, 0.4);
    assert.equal(useStore.getState().limits.new, undefined);
    report({});
    assert.equal(useStore.getState().limits.new[0].utilization, 0.4, 'Older daemons still work');

    console.log('PASS provider-owned quota on the phone');
  } finally {
    client.__unbind?.();
    client.disconnect();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
