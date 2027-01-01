// Every picker asks for the sign-ins again as it opens. Asks that overlap
// share one `account.list` (each one runs every tool's CLI on the computer),
// a picker opened a moment after an answer takes that answer, and a plain ask,
// the one made after a sign-in changed, still asks.
const assert = require('node:assert/strict');
require('./render-chat.cjs');
const { useStore } = require('../src/store.ts');
const { client } = require('../src/ws.ts');
// A wait nobody ends would let the loop drain and node leave with 0, so the
// file fails unless it reaches its last line.
process.exitCode = 1;
let asked = 0;
const waiting = [];
client.call = (type) => {
  assert.equal(type, 'account.list');
  asked++;
  return new Promise((resolve) => {
    waiting.push(() => resolve({ accounts: [{ id: 'default-claude', provider: 'claude', logged_in: true }] }));
  });
};
/** Every ask still out gets its answer, so a second one cannot hang the file. */
const answer = () => { for (const go of waiting.splice(0)) go(); };
(async () => {
  const { loadAccounts } = useStore.getState();
  const first = loadAccounts();
  const second = loadAccounts({ recent: true });
  assert.equal(asked, 1, 'two overlapping asks are one account.list');
  answer();
  await Promise.all([first, second]);
  assert.equal(useStore.getState().accounts.length, 1);
  const recent = loadAccounts({ recent: true });
  assert.equal(asked, 1, 'a picker opened a moment after an answer takes it');
  answer();
  await recent;
  const plain = loadAccounts();
  assert.equal(asked, 2, 'a plain ask still asks');
  answer();
  await plain;
  console.log('PASS overlapping sign-in reads share one account.list, and a fresh answer stands for a picker');
  process.exitCode = 0;
})().catch((e) => { console.error(e); process.exitCode = 1; });
