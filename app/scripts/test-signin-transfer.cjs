// Transfer uses the paired connection; verified imports retry only cleanup.
// All transport and storage are in-memory fixtures.
const assert = require('node:assert/strict');
const Module = require('module');
const R = require('./render-divan.cjs');
const TR = require('react-test-renderer');
global.IS_REACT_ACT_ENVIRONMENT = true;
const saved = new Map(), calls = [], notices = [];
let forgetFails = false, verified = true, bridgeFails = false, port = 43210;
let guardedExport = true, oldDaemon = false, loseAck = false, receiptDone = false, invalidAck = false;
let sourceCredential = 'original', readFails = false, deleteFails = false, deleteGate = null;
const cleanupToken = 'a'.repeat(64);
const source = { id: 'source', name: 'Source', host: 'relay.example.invalid', port: 443,
  token: 'dummy-device-token', link: { fp: 'dummy-pin' } };
const target = { id: 'target', name: 'Target', host: '192.0.2.2', port: 8790, token: 'dummy-target' };
const account = { id: 'source-account', provider: 'claude', label: 'Example', logged_in: true };
const previous = Module._load;
let secureStore;
Module._load = function (name, parent, main) {
  if (name === 'expo-secure-store') return secureStore;
  if (name === './ExpoSecureStore') return { __esModule: true, default: {
    getValueWithKeyAsync: async (key) => { if (readFails) throw Error('Storage locked'); return saved.get(key) ?? null; },
    setValueWithKeyAsync: async (value, key) => saved.set(key, value),
    deleteValueWithKeyAsync: async (key) => { if (deleteGate) await deleteGate; if (deleteFails) throw Error('Storage locked'); return saved.delete(key); },
  } };
  if (name === '../modules/link') return { openLink: async () => {
    if (bridgeFails) throw Error('Bridge unavailable');
    return port;
  } };
  if (name === './ws') return { callOnce: async (host, at, token, type, data) => {
    calls.push({ host, port: at, token, type, data });
    if (type === 'account.list') return { accounts: [account] };
    if (type === 'account.export') {
      receiptDone = false;
      return { credentials: { dummy: 'fixture' },
        ...(guardedExport ? { cleanup_protocol: 1, cleanup_token: cleanupToken } : {}) };
    }
    if (type === 'account.forget') {
      sourceCredential = null;
      throw Error('Unguarded cleanup must never be sent');
    }
    if (type === 'account.transfer_cleanup') {
      if (oldDaemon) throw Error('unknown type: account.transfer_cleanup');
      if (invalidAck) return {};
      assert.equal(data.cleanup_token, cleanupToken);
      if (forgetFails) throw Error('Source offline');
      if (!receiptDone) { sourceCredential = null; receiptDone = true; }
      if (loseAck) throw Error('Lost cleanup ACK');
      return { cleaned: true };
    }
    return {};
  } };
  if (name === '../src/components/overlay') return { alert: (...args) => notices.push(args) };
  if (name === '../src/components/ui') return new Proxy({}, { get: (_, key) => key });
  return previous.call(this, name, parent, main);
};
// Exercise the installed Expo key validator, with only native storage replaced.
secureStore = require('expo-secure-store/src/SecureStore.ts');
const Move = require('../app/move-signin.tsx').default;
const { callHost } = require('../src/reach.ts');
const { readCleanup, finishCleanup, cleanupSource, cleanupComputer } = require('../src/signin-cleanup.ts');
let imports = 0, creates = 0;
R.store.set({ hosts: [source, target], activeHostId: target.id, host: target,
  createAccount: async () => { creates++; return { id: 'target-account' }; },
  importSignIn: async () => { imports++; return { verified }; }, loadAccounts: async () => {} });
let view;
const mount = async () => TR.act(async () => { view = TR.create(R.React.createElement(Move)); });
const unmount = async () => TR.act(async () => view.unmount());
const button = () => view.root.findAllByType('Button')[0];
const move = async () => {
  await TR.act(async () => button().props.onPress());
  await TR.act(async () => {
    notices.at(-1)[2][1].onPress();
    // Let the mocked RPC and storage promises settle inside act.
    await new Promise(setImmediate);
  });
};
(async () => {
  await mount();
  forgetFails = true;
  await move();
  assert.equal(imports, 1);
  assert.equal(creates, 1);
  assert.equal(button().props.title, 'moveRetryCleanup');
  assert.equal(notices.at(-1)[0], 'moveCleanupPending');
  assert.deepEqual(JSON.parse([...saved.values()][0]), { sourceHostId: 'source', sourceHostName: 'Source',
    sourceComputer: { fp: 'dummy-pin' },
    sourceAccountId: 'source-account', targetAccountId: 'target-account', cleanupToken });
  assert(calls.every((c) => c.host === '127.0.0.1' && c.port === 43210 && c.token === source.token));
  assert.deepEqual(calls.map((c) => c.type), ['account.list', 'account.export', 'account.transfer_cleanup']);
  assert.equal(calls.find(c => c.type === 'account.export').data.cleanup_protocol, 1);
  await unmount();
  const replacement = { ...source, id: 'source-repaired', device_id: 'source-repaired', token: 'dummy-new-token',
    host: 'different-relay.example.invalid' };
  R.store.set({ hosts: [replacement, target] });
  await mount();
  assert.equal(button().props.title, 'moveRetryCleanup');
  port = 43211;
  forgetFails = false;
  await TR.act(async () => { button().props.onPress(); await new Promise(setImmediate); });
  assert.equal(calls.at(-1).port, 43211);
  assert.equal(calls.at(-1).type, 'account.transfer_cleanup');
  assert.equal(calls.at(-1).token, replacement.token);
  assert.equal(imports, 1);
  assert.equal(creates, 1);
  assert.equal(saved.size, 0);
  assert.equal(notices.at(-1)[0], 'moveDone');
  await unmount();
  verified = false;
  const before = calls.filter((c) => c.type === 'account.transfer_cleanup').length;
  await mount();
  await move();
  assert.equal(calls.filter((c) => c.type === 'account.transfer_cleanup').length, before);
  assert.equal(saved.size, 0);
  assert.equal(button().props.title, 'moveButton');
  await unmount();

  // The import's answer is lost, and the computer went on and signed in: the
  // move is finished, the source cleaned up, not called failed.
  verified = true;
  const settled = async () => { for (let i = 0; i < 8; i++) await new Promise(setImmediate); };
  const answered = R.state().importSignIn;
  R.store.set({ accounts: [],
    importSignIn: async () => { imports++; throw Object.assign(Error('No answer in time'), { code: 'offline' }); },
    loadAccounts: async () => { R.store.set({ accounts: [{ id: 'target-account', provider: 'claude', logged_in: true, detail: 'x' }] }); } });
  const cleaned = calls.filter((c) => c.type === 'account.transfer_cleanup').length;
  await mount();
  await move();
  await TR.act(settled);
  assert.equal(notices.at(-1)[0], 'moveDone', 'a sign-in that landed without an answer is moved');
  assert.equal(calls.filter((c) => c.type === 'account.transfer_cleanup').length, cleaned + 1);
  assert.equal(saved.size, 0);
  await unmount();

  // Left while it works: its end does not close the screen gone to instead.
  const Router = require('expo-router');
  const realRouter = Router.useRouter;
  let backs = 0, land;
  Router.useRouter = () => ({ ...realRouter(), back: () => { backs += 1; } });
  R.store.set({ accounts: [], loadAccounts: async () => {},
    importSignIn: () => new Promise((done) => { land = () => done({ verified: true }); }) });
  await mount();
  await move();
  await unmount();
  await TR.act(async () => { land(); await settled(); });
  assert.equal(notices.at(-1)[0], 'moveDone');
  assert.equal(backs, 0, 'a move that ends after the screen was left goes back from nothing');
  Router.useRouter = realRouter;
  R.store.set({ importSignIn: answered });

  const pending = { sourceHostId: source.id, sourceHostName: source.name,
    sourceComputer: cleanupComputer(source), sourceAccountId: account.id, targetAccountId: 'target-account', cleanupToken };
  assert.equal(cleanupSource(pending, [{ ...source, link: { fp: 'different-pin' } }]), undefined);
  assert.equal(cleanupSource(pending, [{ ...source, link: null }]), undefined);
  assert.equal(cleanupSource(pending, [replacement]), replacement);
  const direct = { ...source, link: null, host: '192.0.2.3', port: 8790 };
  const directReplacement = { ...direct, id: 'direct-repaired', token: 'dummy-direct-token' };
  const directPending = { ...pending, sourceComputer: cleanupComputer(direct) };
  assert.equal(cleanupSource(directPending, [directReplacement]), directReplacement);
  assert.equal(cleanupSource(directPending, [{ ...directReplacement, port: 8791 }]), undefined);

  // Manual and migrated host:port targets can mount, transfer, remount and retry.
  verified = true;
  for (const targetId of ['192.0.2.2:8790', '[2001:db8::2]:8790']) {
    const manual = { ...target, id: targetId };
    R.store.set({ hosts: [directReplacement, manual], activeHostId: targetId, host: manual });
    assert.equal(await readCleanup(targetId), null);
    await mount();
    assert.equal(button().props.disabled, false);
    forgetFails = true;
    await move();
    assert.equal(button().props.title, 'moveRetryCleanup');
    await unmount();
    const imported = imports;
    await mount();
    forgetFails = false;
    await TR.act(async () => { button().props.onPress(); await new Promise(setImmediate); });
    assert.equal(imports, imported);
    assert.equal(notices.at(-1)[0], 'moveDone');
    assert.equal(await readCleanup(targetId), null);
    await unmount();
  }

  // Similar-looking IDs cannot overwrite each other's bookkeeping.
  forgetFails = true;
  const ids = ['192.0.2.2:8790', '192.0.2.2_8790', '192.0.2.2-8790'];
  for (const id of ids) await assert.rejects(finishCleanup(id, { ...pending, targetAccountId: id }, source), /Source offline/);
  for (const id of ids) assert.equal((await readCleanup(id)).targetAccountId, id);
  saved.clear();
  const legacy = { ...pending };
  delete legacy.sourceComputer;
  delete legacy.cleanupToken;
  saved.set('rac.signin-cleanup.target', JSON.stringify(legacy));
  assert.deepEqual(await readCleanup('target'), legacy);
  assert(!saved.has('rac.signin-cleanup.target'));
  const upgraded = await readCleanup('target', [source]);
  assert.deepEqual(upgraded.sourceComputer, { fp: 'dummy-pin' });
  assert.equal(cleanupSource(upgraded, [replacement]), replacement);
  const beforeLegacy = calls.length;
  await assert.rejects(finishCleanup('target', legacy, source), /no safety proof/);
  assert.equal(calls.length, beforeLegacy, 'Legacy cleanup must not contact the source');
  assert.equal((await readCleanup('target')).cleanupToken, undefined);
  saved.clear();
  forgetFails = false;

  // Cleanup applies, its ACK is lost, and the same slot signs in again.
  sourceCredential = 'original';
  receiptDone = false;
  loseAck = true;
  await assert.rejects(finishCleanup('target', pending, source), /Lost cleanup ACK/);
  assert.equal(sourceCredential, null);
  const restartedPending = await readCleanup('target');
  assert.equal(restartedPending.cleanupToken, cleanupToken);
  assert(![...saved.values()].join('').includes('fixture'));
  sourceCredential = 'new sign-in';
  loseAck = false;
  await finishCleanup('target', restartedPending, source);
  assert.equal(sourceCredential, 'new sign-in');
  assert.equal(await readCleanup('target'), null);

  // A downgrade cannot ignore a guard added to the old destructive method.
  oldDaemon = true;
  const beforeOld = calls.length;
  await assert.rejects(finishCleanup('target', pending, source), /Update the source daemon/);
  assert.deepEqual(calls.slice(beforeOld).map(c => c.type), ['account.transfer_cleanup']);
  assert.equal(sourceCredential, 'new sign-in');
  assert(await readCleanup('target'));
  saved.clear();
  oldDaemon = false;
  invalidAck = true;
  await assert.rejects(finishCleanup('target', pending, source), /Update the source daemon/);
  assert(await readCleanup('target'), 'An unrecognized success response cannot erase the receipt');
  saved.clear();
  invalidAck = false;

  // Lost pairings, legacy records and unreadable storage all have a local-only
  // escape, gated by explicit manual review rather than destructive RPC fallback.
  for (const situation of ['gone', 'fingerprint', 'address', 'legacy', 'corrupt', 'read-error']) {
    const record = situation === 'legacy' ? legacy : situation === 'address' ? directPending : pending;
    saved.set('rac.signin-cleanup.target', situation === 'corrupt' ? '{broken' : JSON.stringify(record));
    readFails = situation === 'read-error';
    const other = situation === 'fingerprint' ? { ...source, link: { fp: 'new-pin' } }
      : situation === 'address' ? { ...direct, port: 8791 } : source;
    R.store.set({ hosts: situation === 'gone' ? [target] : [other, target], activeHostId: target.id, host: target });
    await mount();
    assert.equal(button().props.disabled, false);
    if (readFails) {
      assert.equal(button().props.title, 'tryAgain');
      readFails = false;
      await TR.act(async () => { button().props.onPress(); await new Promise(setImmediate); });
      assert.equal(button().props.title, 'moveRetryCleanup');
    }
    const beforeReview = calls.length;
    const review = view.root.findAllByType('Button').find((b) => b.props.title === 'moveCleanupReview');
    assert(review);
    await TR.act(async () => review.props.onPress());
    assert(saved.size > 0, 'Showing the confirmation must retain the proof');
    const confirmReview = notices.at(-1)[2][1].onPress;
    deleteFails = true;
    await TR.act(async () => { confirmReview(); await new Promise(setImmediate); });
    assert(saved.size > 0, 'Failed deletion remains recoverable');
    deleteFails = false;
    await TR.act(async () => { confirmReview(); await new Promise(setImmediate); });
    assert.equal(saved.size, 0);
    assert.equal(button().props.title, 'moveButton');
    assert.equal(calls.length, beforeReview, 'Manual review never contacts or deletes a source login');
    assert.equal(sourceCredential, 'new sign-in');
    await unmount();
  }

  // Completing an acknowledgment on the previous target cannot hide a new
  // target's pending proof while its storage operation is in flight.
  const secondTarget = { ...target, id: 'target-two', name: 'Target two' };
  const cleanupKey = id => `rac.signin-cleanup-v2.${id.split('').map(c => c.charCodeAt(0).toString(16).padStart(4, '0')).join('')}`;
  saved.set(cleanupKey(target.id), JSON.stringify(pending));
  saved.set(cleanupKey(secondTarget.id), JSON.stringify(pending));
  R.store.set({ hosts: [source, target, secondTarget], activeHostId: target.id, host: target });
  await mount();
  await TR.act(async () => view.root.findAllByType('Button')[1].props.onPress());
  let releaseDelete;
  deleteGate = new Promise(resolve => { releaseDelete = resolve; });
  await TR.act(async () => { notices.at(-1)[2][1].onPress(); await new Promise(setImmediate); });
  await TR.act(async () => {
    R.store.set({ activeHostId: secondTarget.id, host: secondTarget });
    view.update(R.React.createElement(Move));
    await new Promise(setImmediate);
  });
  await TR.act(async () => { releaseDelete(); await new Promise(setImmediate); });
  deleteGate = null;
  assert.equal(button().props.title, 'moveRetryCleanup');
  assert(saved.has(cleanupKey(secondTarget.id)));
  assert(!saved.has(cleanupKey(target.id)));
  await unmount(); saved.clear();

  // Old export ignores request fields: detect missing response capability
  // before creating or importing anything on the destination.
  guardedExport = false;
  R.store.set({ hosts: [source, target], activeHostId: target.id, host: target });
  const beforeImports = imports, beforeCreates = creates;
  await mount();
  await move();
  assert.equal(imports, beforeImports);
  assert.equal(creates, beforeCreates);
  assert.equal(notices.at(-1)[1], 'moveCleanupUpgrade');
  assert.equal(saved.size, 0);
  await unmount();
  guardedExport = true;
  await callHost(target, 'account.list', {});
  assert.equal(calls.at(-1).host, target.host);
  assert.equal(calls.at(-1).port, target.port);
  bridgeFails = true;
  const count = calls.length;
  await assert.rejects(callHost(source, 'account.export', {}), /Bridge unavailable/);
  assert.equal(calls.length, count);
  console.log('PASS guarded transfer, lost ACK/relogin/retry, legacy and mixed-version refusal, routing, storage migration, and failed verification');
})().catch((e) => { console.error(e); process.exitCode = 1; });
