// Transfer uses the paired connection; verified imports retry only cleanup.
// All transport and storage are in-memory fixtures.
const assert = require('node:assert/strict');
const Module = require('module');
const R = require('./render-divan.cjs');
const TR = require('react-test-renderer');
global.IS_REACT_ACT_ENVIRONMENT = true;
const saved = new Map(), calls = [], notices = [];
let forgetFails = false, verified = true, bridgeFails = false, port = 43210;
const source = { id: 'source', name: 'Source', host: 'relay.example.invalid', port: 443,
  token: 'dummy-device-token', link: { fp: 'dummy-pin' } };
const target = { id: 'target', name: 'Target', host: '192.0.2.2', port: 8790, token: 'dummy-target' };
const account = { id: 'source-account', provider: 'claude', label: 'Example', logged_in: true };
const previous = Module._load;
let secureStore;
Module._load = function (name, parent, main) {
  if (name === 'expo-secure-store') return secureStore;
  if (name === './ExpoSecureStore') return { __esModule: true, default: {
    getValueWithKeyAsync: async (key) => saved.get(key) ?? null,
    setValueWithKeyAsync: async (value, key) => saved.set(key, value),
    deleteValueWithKeyAsync: async (key) => saved.delete(key),
  } };
  if (name === '../modules/link') return { openLink: async () => {
    if (bridgeFails) throw Error('Bridge unavailable');
    return port;
  } };
  if (name === './ws') return { callOnce: async (host, at, token, type, data) => {
    calls.push({ host, port: at, token, type, data });
    if (type === 'account.list') return { accounts: [account] };
    if (type === 'account.export') return { credentials: { dummy: 'fixture' } };
    if (type === 'account.forget' && forgetFails) throw Error('Source offline');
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
const button = () => view.root.findByType('Button');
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
    sourceAccountId: 'source-account', targetAccountId: 'target-account' });
  assert(calls.every((c) => c.host === '127.0.0.1' && c.port === 43210 && c.token === source.token));
  assert.deepEqual(calls.map((c) => c.type), ['account.list', 'account.export', 'account.forget']);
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
  assert.equal(calls.at(-1).type, 'account.forget');
  assert.equal(calls.at(-1).token, replacement.token);
  assert.equal(imports, 1);
  assert.equal(creates, 1);
  assert.equal(saved.size, 0);
  assert.equal(notices.at(-1)[0], 'moveDone');
  await unmount();
  verified = false;
  const before = calls.filter((c) => c.type === 'account.forget').length;
  await mount();
  await move();
  assert.equal(calls.filter((c) => c.type === 'account.forget').length, before);
  assert.equal(saved.size, 0);
  assert.equal(button().props.title, 'moveButton');
  await unmount();

  const pending = { sourceHostId: source.id, sourceHostName: source.name,
    sourceComputer: cleanupComputer(source), sourceAccountId: account.id, targetAccountId: 'target-account' };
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
  saved.set('rac.signin-cleanup.target', JSON.stringify(legacy));
  assert.deepEqual(await readCleanup('target'), legacy);
  assert(!saved.has('rac.signin-cleanup.target'));
  const upgraded = await readCleanup('target', [source]);
  assert.deepEqual(upgraded.sourceComputer, { fp: 'dummy-pin' });
  assert.equal(cleanupSource(upgraded, [replacement]), replacement);
  await assert.rejects(finishCleanup('target', legacy, source), /Source offline/);
  assert.deepEqual((await readCleanup('target')).sourceComputer, { fp: 'dummy-pin' });
  forgetFails = false;
  await finishCleanup('target', await readCleanup('target'), replacement);
  assert.equal(await readCleanup('target'), null);
  assert.equal(saved.size, 0);
  await callHost(target, 'account.list', {});
  assert.equal(calls.at(-1).host, target.host);
  assert.equal(calls.at(-1).port, target.port);
  bridgeFails = true;
  const count = calls.length;
  await assert.rejects(callHost(source, 'account.export', {}), /Bridge unavailable/);
  assert.equal(calls.length, count);
  console.log('PASS transfer routing, re-pair cleanup, manual/migrated targets, key migration/isolation, and failed verification');
})().catch((e) => { console.error(e); process.exitCode = 1; });
