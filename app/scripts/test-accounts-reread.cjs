// Every picker asks for the sign-ins again as it opens. Asks that overlap
// share one `account.list` (each one runs every tool's CLI on the computer),
// a picker opened a moment after an answer takes that answer, and a plain ask,
// the one made after a sign-in changed, still asks.
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
let asked = 0;
let answer = () => {};
client.call = (type) => {
  assert.equal(type, 'account.list');
  asked++;
  return new Promise((resolve) => {
    answer = () => resolve({ accounts: [{ id: 'default-claude', provider: 'claude', logged_in: true }] });
  });
};
(async () => {
  const { loadAccounts } = useStore.getState();
  const first = loadAccounts();
  const second = loadAccounts({ recent: true });
  answer();
  await Promise.all([first, second]);
  assert.equal(asked, 1, 'two overlapping asks are one account.list');
  assert.equal(useStore.getState().accounts.length, 1);
  await loadAccounts({ recent: true });
  assert.equal(asked, 1, 'a picker opened a moment after an answer takes it');
  const plain = loadAccounts();
  answer();
  await plain;
  assert.equal(asked, 2, 'a plain ask still asks');
  console.log('PASS overlapping sign-in reads share one account.list, and a fresh answer stands for a picker');
})().catch((e) => { console.error(e); process.exitCode = 1; });
