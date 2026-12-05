// A list refresh cannot erase the result of a verified import.
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
let refreshed = 0;
const result = { id: 'dummy-account', verified: true, verify_error: null };
client.call = async (type, data) => {
  assert.equal(type, 'account.import');
  assert.equal(data.account_id, 'dummy-account');
  return result;
};
useStore.setState({ loadAccounts: async () => { refreshed++; throw Error('List unavailable'); } });
(async () => {
  assert.equal(await useStore.getState().importSignIn('dummy-account', { dummy: 'fixture' }), result);
  assert.equal(refreshed, 1);
  console.log('PASS verified import survives a failed account-list refresh');
})().catch((e) => { console.error(e); process.exitCode = 1; });
