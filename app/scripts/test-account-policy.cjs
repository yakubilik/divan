// Quota belongs to the provider that reported it; metered fallback needs a choice.
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
const Pool = require('../app/pool.tsx').default;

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

    const writes = [];
    R.words.real();
    R.store.reset();
    R.store.set({ pool: { enabled: false, allow_api_fallback: false }, poolAccounts: [], conn: 'offline', loadPool: async () => {},
      setPool: async patch => { writes.push(patch); } });
    const markup = R.render('dark', R.React.createElement(Pool));
    assert.match(markup, /Allow automatic API-key fallback/);
    assert.match(markup, /API accounts bill usage separately/);
    const toggles = R.presses().filter(p => !p.text && !p.label);
    assert.equal(toggles.length, 2);
    await toggles[1].press();
    assert.deepEqual(writes, [{ allow_api_fallback: true }]);
    R.store.set({ pool: { enabled: false, allow_api_fallback: true } });
    R.render('dark', R.React.createElement(Pool));
    await R.presses().filter(p => !p.text && !p.label)[1].press();
    assert.deepEqual(writes.at(-1), { allow_api_fallback: false });
    R.store.set({ pool: { enabled: false } });
    const legacy = R.render('dark', R.React.createElement(Pool));
    assert.match(legacy, /Update this computer to control automatic API-key fallback/);
    assert.equal(R.presses().filter(p => !p.text && !p.label).length, 1, 'An unknown policy is not shown as off');
    assert.equal(writes.length, 2);
    console.log('PASS provider-owned quota and explicit API fallback on the phone');
  } finally {
    client.__unbind?.();
    client.disconnect();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
