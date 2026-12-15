// A permission that spends money is put as the agent's own sentence with the
// amount marked, never the command (web/scripts/test-approval.mjs draws it).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { transform } = require('sucrase');
function load(file) {
  const module = { exports: {} };
  new Function('module', 'exports', transform(fs.readFileSync(path.join(__dirname, '..', file), 'utf8'), { transforms: ['typescript', 'imports'] }).code)(module, module.exports);
  return module.exports;
}
for (const file of ['src/money.ts', '../web/src/lib/money.ts']) {
  const { isMoney, moneyWhy, marked } = load(file);
  const reason = 'spends money: a paid API call to api.elevenlabs.io';
  assert.equal(isMoney(reason), true);
  assert.equal(isMoney('can destroy the machine or your data: rm -rf'), false);
  assert.equal(isMoney(null), false);
  assert.equal(moneyWhy({ command: 'curl …', description: ' Voice test, about $3 ' }, reason), 'Voice test, about $3');
  assert.equal(moneyWhy({ command: 'curl …' }, reason), 'a paid API call to api.elevenlabs.io');
  const hot = (s) => marked(s).filter((p) => p.hot).map((p) => p.text);
  assert.deepEqual(hot('Voice test, about $3 and ~2.50 USD'), ['$3', '~2.50 USD']);
  assert.deepEqual(hot('100 TL or €5, not 3 files'), ['100 TL', '€5']);
  assert.deepEqual(hot('100 lira or ₺50, v12345'), ['100 lira', '₺50']);
  assert.deepEqual(marked('Heads up! This agent will **spend money**!', true).filter((p) => p.hot).map((p) => p.text), ['spend money']);
  // Only the string table's own stars mark; the agent's text cannot.
  assert.deepEqual(hot('copy **/*.mp3, **free**'), []);
  assert.equal(marked('a $3 b').map((p) => p.text).join(''), 'a $3 b');
}
console.log('Money approval text: all good');
