#!/usr/bin/env node
/** Independent panel modules share storage, never their in-memory state. */
import assert from 'node:assert/strict';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build/delivery-tabs');
const dom = new JSDOM('', { url: 'https://panel.invalid/', storageQuota: 5 * 1024 * 1024 });
globalThis.localStorage = dom.window.localStorage;
let generation = 0;
const tab = () => import(`${pathToFileURL(join(out, 'delivery.mjs')).href}?tab=${++generation}`);
mkdirSync(out, { recursive: true });
try {
  await build({ entryPoints: [join(web, 'src/lib/delivery.ts')], bundle: true,
    format: 'esm', platform: 'browser', outfile: join(out, 'delivery.mjs') });
  const first = await tab();
  const second = await tab();
  const lost = first.beginDelivery('studio/first', 'Lost acknowledgement', []);
  first.saveDelivery(lost, { uploaded: [{ path: '/dummy/note.txt' }] });
  const other = second.beginDelivery('studio/second', 'Another chat', []);
  let reloaded = await tab();
  assert.equal(reloaded.beginDelivery('studio/first', 'Lost acknowledgement', []), lost,
    'a previously opened tab must not erase the first tab\'s retry identity');
  assert.deepEqual(reloaded.delivery(lost).uploaded, [{ path: '/dummy/note.txt' }]);

  second.saveDelivery(other, { ack: { accepted: true, queued: false } });
  first.saveDelivery(lost, { project: 'Demo' });
  reloaded = await tab();
  assert.equal(reloaded.delivery(other).ack.accepted, true, 'unrelated updates retain acknowledgements');
  second.finishDelivery(other);
  first.saveDelivery(other, { project: 'Late callback' });
  first.saveDelivery(lost, { project: 'Updated' });
  reloaded = await tab();
  assert.equal(reloaded.delivery(other), undefined, 'late callbacks never revive completed records');
  second.supersedeDeliveries('studio/second');
  assert.equal(reloaded.beginDelivery('studio/first', 'Lost acknowledgement', []), lost);

  const legacy = { id: 'legacy-id', key: 'studio/legacy', signature: JSON.stringify(['Old draft', []]),
    told: { host: 'studio', chatId: 'old-chat', title: 'Old draft', at: 1 },
    uploaded: [{ path: '/dummy/old.txt' }] };
  localStorage.setItem('rac.deliveries.v1', JSON.stringify({ [legacy.id]: legacy }));
  const legacyTab = await tab();
  const staleLegacyTab = await tab();
  assert.equal(legacyTab.beginDelivery(legacy.key, 'Old draft', []), legacy.id);
  legacyTab.saveDelivery(legacy.id, { ack: { accepted: true, queued: false } });
  staleLegacyTab.saveDelivery(lost, { project: 'Still pending' });
  reloaded = await tab();
  assert.deepEqual(reloaded.delivery(legacy.id), { ...legacy, ack: { accepted: true, queued: false } });
  legacyTab.finishDelivery(legacy.id);
  staleLegacyTab.saveDelivery(legacy.id, { project: 'Too late' });
  staleLegacyTab.beginDelivery('studio/third', 'Third request', []);
  reloaded = await tab();
  assert.equal(reloaded.delivery(legacy.id), undefined, 'v1 fallback cannot resurrect a finished record');

  const setItem = dom.window.Storage.prototype.setItem;
  try {
    dom.window.Storage.prototype.setItem = () => { throw new Error('Storage unavailable'); };
    assert.throws(() => first.beginDelivery('studio/blocked', 'Cannot persist', []), /Storage unavailable/,
      'a new identity must be durable before a caller can send it');
    assert.throws(() => first.beginDelivery('studio/blocked', 'Cannot persist', []), /Storage unavailable/,
      'a failed write must not become a memory-only retry');
    assert.equal(first.beginDelivery('studio/first', 'Lost acknowledgement', []), lost,
      'an already durable pending identity remains safe to retry');
  } finally { dom.window.Storage.prototype.setItem = setItem; }
  console.log('superseded sends release quota without evicting uncertain requests');
  const pending = first.beginDelivery('studio/pending', 'Still uncertain', []);
  for (let n = 0; n < 500; n++) {
    const abandoned = first.beginDelivery('studio/abandoned', `${n}:` + 'x'.repeat(12_000), []);
    first.releaseDelivery(abandoned); // The failed transport has settled.
    first.supersedeDeliveries('studio/abandoned');
  }
  reloaded = await tab();
  assert.equal(reloaded.beginDelivery('studio/pending', 'Still uncertain', []), pending);
  assert.ok(localStorage.length < 20, 'abandoned records do not accumulate');
  const fresh = first.beginDelivery('studio/fresh', 'A new durable request', []);
  assert.equal((await tab()).beginDelivery('studio/fresh', 'A new durable request', []), fresh);

  console.log('another tab can retire a send while its upload callback is still running');
  const active = first.beginDelivery('studio/active', 'Both uploads', []);
  const told = { host: 'studio', chatId: 'active-chat', title: 'Both uploads', at: 1 };
  first.saveDelivery(active, { told, uploaded: [{ path: '/dummy/first.png' }] });
  second.supersedeDeliveries('studio/active');
  assert.equal((await tab()).delivery(active), undefined);
  assert.deepEqual(first.delivery(active).told, told, 'the running callback retains its destination');
  assert.deepEqual(first.delivery(active).uploaded, [{ path: '/dummy/first.png' }]);
  first.saveDelivery(active, { uploaded: [{ path: '/dummy/first.png' }, { path: '/dummy/second.png' }] });
  assert.equal(first.delivery(active).uploaded.length, 2);
  const replacement = second.beginDelivery('studio/active', 'Both uploads', []);
  assert.notEqual(replacement, active);
  first.releaseDelivery(active);
  assert.equal(first.delivery(active), undefined, 'settled callbacks release their retired payload');
  assert.equal((await tab()).delivery(active), undefined, 'late checkpoints cannot revive retired sends');
  assert.equal((await tab()).beginDelivery('studio/active', 'Both uploads', []), replacement);

  console.log('a checkpoint preempted by retirement cannot recreate its registration');
  const raced = first.beginDelivery('studio/raced', 'Retire during checkpoint', []);
  let preempt = true;
  try {
    dom.window.Storage.prototype.setItem = function (key, value) {
      if (preempt && key.endsWith(raced)) {
        preempt = false;
        second.supersedeDeliveries('studio/raced');
      }
      return setItem.call(this, key, value);
    };
    first.saveDelivery(raced, { told });
  } finally { dom.window.Storage.prototype.setItem = setItem; }
  assert.equal((await tab()).delivery(raced), undefined, 'late writes cannot recreate a retired retry ID');
  first.releaseDelivery(raced);
  second.beginDelivery('studio/collect-orphans', 'Collect obsolete checkpoints', []);
  assert.equal(Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i))
    .some((key) => key.endsWith(raced)), false, 'orphan checkpoints are reclaimed');

  console.log('legacy compaction keeps terminal tombstones and uncertain requests');
  const legacySnapshot = JSON.parse(localStorage.getItem('rac.deliveries.v1') || '{}');
  const oldPending = { ...legacy, id: 'legacy-pending', key: 'studio/old-pending' };
  legacySnapshot[oldPending.id] = oldPending;
  for (let n = 0; n < 430; n++) {
    const id = `old-retired-${n}`;
    legacySnapshot[id] = { id, key: 'old', signature: 'x'.repeat(12_000), superseded: true };
  }
  localStorage.setItem('rac.deliveries.v1', JSON.stringify(legacySnapshot));
  const beforeCompaction = Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i))
    .reduce((n, key) => n + key.length + localStorage.getItem(key).length, 0);
  localStorage.setItem('legacy-filler', 'z'.repeat(5 * 1024 * 1024 - beforeCompaction - 'legacy-filler'.length));
  (await tab()).beginDelivery('studio/after-legacy', 'After compaction', []);
  localStorage.removeItem('legacy-filler');
  assert.ok(localStorage.getItem('rac.deliveries.v1').length < 1000);
  assert.equal((await tab()).beginDelivery(oldPending.key, 'Old draft', []), oldPending.id);
  // An older compactor can have read v1 before another tab completed this send.
  localStorage.setItem('rac.deliveries.v1', JSON.stringify({ [legacy.id]: legacy, [oldPending.id]: oldPending }));
  staleLegacyTab.finishDelivery(legacy.id);
  staleLegacyTab.saveDelivery(legacy.id, { project: 'Must not revive' });
  assert.equal((await tab()).delivery(legacy.id), undefined);

  console.log('real quota failures leave both new IDs and checkpoint retries safe');
  const checkpoint = first.beginDelivery('studio/checkpoint', 'Checkpoint', []);
  const quota = 5 * 1024 * 1024;
  const used = Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i))
    .reduce((n, key) => n + key.length + localStorage.getItem(key).length, 0);
  localStorage.setItem('unrelated', 'z'.repeat(quota - used - 'unrelated'.length));
  assert.throws(() => first.beginDelivery('studio/full', 'No room', []), { name: 'QuotaExceededError' });
  assert.throws(() => first.saveDelivery(checkpoint, { told }), { name: 'QuotaExceededError' });
  assert.equal((await tab()).beginDelivery('studio/checkpoint', 'Checkpoint', []), checkpoint);
  assert.equal((await tab()).delivery(checkpoint).told, undefined, 'failed checkpoints are never claimed durable');
  assert.equal((await tab()).beginDelivery('studio/pending', 'Still uncertain', []), pending);
  localStorage.removeItem('unrelated');
  first.saveDelivery(checkpoint, { told });
  assert.deepEqual((await tab()).delivery(checkpoint).told, told);

  console.log('independent tabs preserve retry identities, acknowledgements and v1 records');
} finally {
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
