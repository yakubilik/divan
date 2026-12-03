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
const dom = new JSDOM('', { url: 'https://panel.invalid/' });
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
  console.log('independent tabs preserve retry identities, acknowledgements and v1 records');
} finally {
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
