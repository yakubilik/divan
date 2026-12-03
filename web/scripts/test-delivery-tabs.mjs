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
const windows = [];
globalThis.window = dom.window;
let generation = 0;
async function tab(previous) {
  const page = previous ?? new JSDOM('', { url: 'https://panel.invalid/' }).window;
  if (!previous) windows.push(page);
  globalThis.window = page;
  const module = await import(`${pathToFileURL(join(out, 'delivery.mjs')).href}?tab=${++generation}`);
  return { ...module, page };
}
mkdirSync(out, { recursive: true });
try {
  await build({ stdin: { contents: "export * from './src/lib/delivery'; export * from './src/lib/drafts';",
      resolveDir: web }, bundle: true,
    format: 'esm', platform: 'browser', outfile: join(out, 'delivery.mjs') });
  console.log("same-chat edits and sends cannot erase another tab's uncertain request");
  const a = await tab(), b = await tab();
  a.useDrafts.getState().setText('studio/shared', 'Accepted X');
  const accepted = a.beginDelivery('studio/shared', 'Accepted X', []);
  a.saveDelivery(accepted, { uploaded: [{ path: '/dummy/shared.txt' }] });
  a.releaseDelivery(accepted);
  b.useDrafts.getState().setText('studio/shared', 'Different Y');
  b.useDrafts.getState().setChoices('studio/shared', { effort: 'high' });
  assert.equal(a.beginDelivery('studio/shared', 'Accepted X', []), accepted, 'editing alone preserves the other intent');
  b.beginDelivery('studio/shared', 'Different Y', []);
  assert.equal(a.beginDelivery('studio/shared', 'Accepted X', []), accepted);
  const restored = await tab(a.page);
  assert.equal(restored.useDrafts.getState().text['studio/shared'], 'Accepted X');
  assert.deepEqual(restored.draftChoices(restored.useDrafts.getState(), 'studio/shared'), {});
  assert.equal(restored.beginDelivery('studio/shared', 'Accepted X', []), accepted);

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
  assert.ok(first.page.sessionStorage.getItem('rac.delivery.recovery.v1/studio/abandoned').length < 100,
    "explicit retirement also releases this tab's snapshot payload");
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

  console.log('duplicated tab snapshots survive sibling edits, callbacks and reloads');
  const original = await tab();
  const sharedKey = 'studio/duplicated';
  const file = { name: 'photo.png', size: 12, type: 'image/png', lastModified: 1, missingFile: true };
  original.useDrafts.getState().setText(sharedKey, 'Copied draft');
  original.useDrafts.getState().setAttached(sharedKey, [file]);
  const copiedId = original.beginDelivery(sharedKey, 'Copied draft', [file]);
  original.saveDelivery(copiedId, { told, uploaded: [{ path: '/dummy/copied.png' }] });
  const clonePage = new JSDOM('', { url: 'https://panel.invalid/' }).window;
  windows.push(clonePage);
  for (let i = 0; i < original.page.sessionStorage.length; i++) {
    const key = original.page.sessionStorage.key(i);
    clonePage.sessionStorage.setItem(key, original.page.sessionStorage.getItem(key));
  }
  const clone = await tab(clonePage);
  clone.useDrafts.getState().setAttached(sharedKey, []);
  clone.useDrafts.getState().setAttached(sharedKey, [file]);
  const cloneId = clone.beginDelivery(sharedKey, 'Copied draft', [file]);
  assert.notEqual(cloneId, copiedId, 'an attachment edit away and back starts a new intent');
  original.saveDelivery(copiedId, { project: 'Completed while its sibling edited' });
  original.releaseDelivery(copiedId);
  const originalReload = await tab(original.page);
  assert.deepEqual(originalReload.useDrafts.getState().attached[sharedKey], [file]);
  assert.equal(originalReload.beginDelivery(sharedKey, 'Copied draft', [file]), copiedId);
  assert.equal(originalReload.delivery(copiedId).project, 'Completed while its sibling edited');
  assert.deepEqual(originalReload.delivery(copiedId).uploaded, [{ path: '/dummy/copied.png' }]);
  originalReload.releaseDelivery(copiedId);
  clone.supersedeDeliveries(sharedKey);
  assert.notEqual((await tab(original.page)).beginDelivery(sharedKey, 'Copied draft', [file]), copiedId,
    'explicit global retirement revokes all tab snapshots');

  console.log('same-tab text and choice edits remain new after reload');
  const edited = await tab();
  for (const kind of ['text', 'choices']) {
    const key = `studio/edit-${kind}`;
    edited.useDrafts.getState().setText(key, 'Original');
    const id = edited.beginDelivery(key, 'Original', []);
    edited.releaseDelivery(id);
    if (kind === 'text') {
      edited.useDrafts.getState().setText(key, 'Changed');
      edited.useDrafts.getState().setText(key, 'Original');
    } else {
      edited.useDrafts.getState().setChoices(key, { effort: 'high' });
      edited.useDrafts.getState().setChoices(key, {});
    }
    assert.notEqual((await tab(edited.page)).beginDelivery(key, 'Original', []), id);
  }

  console.log('legacy identities survive another tab adopting then editing them');
  const unscoped = { id: 'unscoped-v2', key: 'studio/unscoped', signature: JSON.stringify(['Uncertain', []]) };
  localStorage.setItem('rac.delivery.v2/' + unscoped.id, JSON.stringify(unscoped));
  const adopting = await tab();
  assert.equal(adopting.beginDelivery(unscoped.key, 'Uncertain', []), unscoped.id);
  adopting.releaseDelivery(unscoped.id);
  adopting.useDrafts.getState().setText(unscoped.key, 'Changed');
  assert.equal((await tab()).beginDelivery(unscoped.key, 'Uncertain', []), unscoped.id);
  assert.notEqual(adopting.beginDelivery(unscoped.key, 'Uncertain', []), unscoped.id);

  console.log('session quota and corrupt snapshots fail closed without breaking startup');
  const limited = await tab();
  const session = limited.page.sessionStorage;
  const sessionUsed = Array.from({ length: session.length }, (_, i) => session.key(i))
    .reduce((n, key) => n + key.length + session.getItem(key).length, 0);
  session.setItem('filler', 'z'.repeat(5_000_000 - sessionUsed - 'filler'.length));
  assert.throws(() => limited.beginDelivery('studio/session-full', 'Never sent', []), { name: 'QuotaExceededError' });
  assert.equal(Array.from({ length: localStorage.length }, (_, i) => localStorage.getItem(localStorage.key(i)))
    .some((value) => value.includes('Never sent')), false, 'failed snapshots do not leave sendable registrations');
  session.removeItem('filler');
  session.setItem('rac.delivery.recovery.v1/studio/corrupt', '{bad');
  const corrupt = await tab(limited.page);
  assert.throws(() => corrupt.beginDelivery('studio/corrupt', 'Unknown', []), /unconfirmed target/);
  corrupt.useDrafts.getState().setText('studio/corrupt', 'Deliberately changed');
  assert.ok(corrupt.beginDelivery('studio/corrupt', 'Deliberately changed', []));
  const restrictedPage = new JSDOM('', { url: 'https://panel.invalid/' }).window;
  windows.push(restrictedPage);
  Object.defineProperty(restrictedPage, 'sessionStorage', { get() { throw new DOMException('Denied', 'SecurityError'); } });
  const restricted = await tab(restrictedPage);
  assert.doesNotThrow(() => restricted.useDrafts.getState().setText('studio/restricted', 'Still editable'));
  assert.equal(restricted.useDrafts.getState().text['studio/restricted'], 'Still editable');
  assert.match(restricted.useDrafts.getState().choiceErrors['studio/restricted'], /save/);
  assert.doesNotThrow(() => restricted.useDrafts.getState().setAttached('studio/restricted', [file]));
  assert.equal(restricted.useDrafts.getState().attached['studio/restricted'].length, 1);
  assert.throws(() => restricted.beginDelivery('studio/restricted', 'Never send ambiguously', []), /save/);

  const temporary = await tab();
  temporary.useDrafts.getState().setText('studio/temporary', 'Original');
  const beforeFailure = temporary.beginDelivery('studio/temporary', 'Original', []);
  temporary.releaseDelivery(beforeFailure);
  const sessionSet = temporary.page.Storage.prototype.setItem;
  try {
    temporary.page.Storage.prototype.setItem = function (key, value) {
      if (key.startsWith('rac.delivery.recovery.')) throw new Error('Temporary session failure');
      return sessionSet.call(this, key, value);
    };
    temporary.useDrafts.getState().setText('studio/temporary', 'Changed');
    temporary.useDrafts.getState().setText('studio/temporary', 'Original');
    assert.equal(temporary.useDrafts.getState().text['studio/temporary'], 'Original');
    assert.match(temporary.useDrafts.getState().choiceErrors['studio/temporary'], /Temporary session failure/);
    assert.throws(() => temporary.beginDelivery('studio/temporary', 'Original', []), /Temporary session failure/);
  } finally { temporary.page.Storage.prototype.setItem = sessionSet; }
  assert.notEqual(temporary.beginDelivery('studio/temporary', 'Original', []), beforeFailure,
    'recovering storage does not forget an edit away and back');

  console.log('independent tabs preserve retry identities, acknowledgements and v1 records');
} finally {
  for (const page of windows) page.close();
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
