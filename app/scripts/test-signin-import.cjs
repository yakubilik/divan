// A list refresh cannot erase the result of a verified import.
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
let refreshed = 0;
const result = { id: 'dummy-account', verified: true, verify_error: null };
client.call = async (type, data, timeoutMs) => {
  assert.equal(type, 'account.import');
  assert.equal(data.account_id, 'dummy-account');
  // The computer proves the sign-in with a turn of up to 90 s before it answers.
  assert.ok(timeoutMs > 90_000, 'the import is waited for longer than the computer proves it');
  return result;
};
useStore.setState({ loadAccounts: async () => { refreshed++; throw Error('List unavailable'); } });
(async () => {
  assert.equal(await useStore.getState().importSignIn('dummy-account', { dummy: 'fixture' }), result);
  assert.equal(refreshed, 1);
  console.log('PASS verified import survives a failed account-list refresh, and is waited for past the proving turn');
})().catch((e) => { console.error(e); process.exitCode = 1; });
