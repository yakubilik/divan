// Viewers get local copies; only the internal download carries authorization.
// Network, filesystem, native sharing and the link bridge are dummy fixtures.
const assert = require('node:assert/strict');
const Module = require('module');
require('./render-divan.cjs');
const opened = [], shared = [], downloads = [], attachments = [], copies = [];
const cached = new Map(), timers = new Map();
const setTimer = global.setTimeout, clearTimer = global.clearTimeout;
global.setTimeout = (fn, delay) => { const timer = {}; timers.set(timer, { fn, delay }); return timer; };
global.clearTimeout = (timer) => timers.delete(timer);
let shareGate = null, downloadGate = null;
let failed = false, bridgeFailed = false, sharingFailed = false, copyFailed = false, removed = 0;
const platform = { OS: 'ios' };
class Directory {
  constructor(...parts) { this.uri = parts.map(p => typeof p === 'string' ? p : p.uri).join('/'); }
  get name() { return this.uri.split('/').at(-1); }
  get exists() { return cached.has(this.uri) || [...cached.keys()].some(uri => uri.startsWith(this.uri + '/')); }
  create() { cached.set(this.uri, this); }
  list() { return [...cached.values()].filter(dir => dir.uri.startsWith(this.uri + '/')); }
  delete() { removed++; cached.delete(this.uri); }
}
class File {
  constructor(dir, name) { this.uri = name === undefined ? dir : `${dir.uri}/${name}`; }
  get type() { return this.uri.endsWith('.pdf') ? 'application/pdf' : this.uri.endsWith('.jpg') ? 'image/jpeg' : ''; }
  copy(file) { if (copyFailed) throw Error('Copy unavailable'); copies.push({ from: this.uri, to: file.uri }); }
  static async downloadFileAsync(url, file, options) {
    downloads.push({ url, options });
    if (downloadGate) await downloadGate;
    if (failed) throw Error('Download unavailable');
    return file;
  }
}
const previous = Module._load;
Module._load = function (name, parent, main) {
  if (name === 'react-native') return { Platform: platform,
    Linking: { openURL: async (uri) => opened.push(uri) },
    Share: { share: async (data) => { shared.push(data); if (shareGate) await shareGate; } } };
  if (name === 'expo-file-system') return { File, Directory, Paths: { cache: 'file:///cache' } };
  if (name === 'expo-sharing') return { shareAsync: async (uri, options) => {
    if (sharingFailed) throw Error('Sharing unavailable');
    assert(uri.startsWith('file://'));
    attachments.push({ uri, options });
  } };
  if (name === '../modules/link') return { openLink: async () => {
    if (bridgeFailed) throw Error('Bridge unavailable');
    return 43210;
  } };
  return previous.call(this, name, parent, main);
};
const { openFile, clearExternalFiles } = require('../src/open-file.ts');
const document = { path: '/dummy/report.pdf', name: 'report.pdf' };
const host = { host: '192.0.2.1', port: 8790, token: 'dummy-device-token', device_id: 'host-a' };
(async () => {
  await openFile({ ...document, localUri: 'file:///dummy/local.pdf' }, null);
  assert.deepEqual(opened, ['file:///dummy/local.pdf']);
  assert.equal(downloads.length, 0);
  await openFile(document, host);
  assert.equal(cached.size, 0, 'Completed iOS handoffs release the downloaded copy');
  assert.equal(downloads[0].url, 'http://192.0.2.1:8790/files?path=%2Fdummy%2Freport.pdf');
  assert.deepEqual(downloads[0].options, { headers: { Authorization: 'Bearer dummy-device-token' } });
  assert(shared[0].url.startsWith('file:///cache/external-files/'));
  const linked = { ...host, host: 'relay.example.invalid', link: { fp: 'dummy-pin' } };
  await openFile(document, linked);
  assert(downloads[1].url.startsWith('http://127.0.0.1:43210/files?'));
  assert.notEqual(shared[0].url, shared[1].url);
  await openFile({ ...document, localUri: 'file:///dummy/photo.jpg' }, null, true);
  assert.equal(shared.at(-1).url, 'file:///dummy/photo.jpg');
  failed = true;
  const count = shared.length;
  await assert.rejects(openFile(document, linked), /Download unavailable/);
  assert.equal(shared.length, count);
  assert.equal(cached.size, 0);
  bridgeFailed = true;
  const attempts = downloads.length;
  await assert.rejects(openFile(document, linked), /Bridge unavailable/);
  assert.equal(downloads.length, attempts);
  assert([...opened, ...shared.map((s) => s.url)].every((url) => !url.includes(host.token)));
  failed = bridgeFailed = false;
  platform.OS = 'android';
  const linkCount = opened.length, textCount = shared.length, downloadCount = downloads.length;
  await openFile(document, host);
  await openFile(document, linked, true);
  assert(downloads.at(-1).url.startsWith('http://127.0.0.1:43210/files?'));
  assert.deepEqual(downloads.at(-1).options.headers, { Authorization: 'Bearer dummy-device-token' });
  await openFile({ ...document, localUri: 'file:///dummy/local.pdf' }, null);
  await openFile({ ...document, localUri: 'file:///dummy/photo.jpg' }, null, true);
  await openFile({ ...document, localUri: 'content://dummy-provider/report' }, null);
  await openFile({ ...document, localUri: 'content://dummy-provider/report' }, null, true);
  assert.equal(copies.length, 2);
  assert(copies.every((c) => c.from === 'content://dummy-provider/report' && c.to.endsWith('/report.pdf')));
  assert.equal(downloads.length, downloadCount + 2);
  assert.equal(opened.length, linkCount);
  assert.equal(shared.length, textCount);
  assert.equal(attachments.length, 6);
  assert.deepEqual(attachments.map((a) => a.options.mimeType),
    ['application/pdf', 'application/pdf', 'application/pdf', 'image/jpeg', 'application/pdf', 'application/pdf']);
  assert(attachments.every((a) => !JSON.stringify(a).includes(host.token)));
  await openFile({ ...document, localUri: 'file:///dummy/unknown' }, null);
  assert.equal(attachments.at(-1).options.mimeType, 'application/octet-stream');
  const handoffs = attachments.length;
  sharingFailed = true;
  await assert.rejects(openFile(document, linked), /Sharing unavailable/);
  sharingFailed = false;
  copyFailed = true;
  await assert.rejects(openFile({ ...document, localUri: 'content://dummy-provider/report' }, null), /Copy unavailable/);
  assert.equal(attachments.length, handoffs);
  clearExternalFiles();
  assert.equal(cached.size, 0);
  copyFailed = false;
  await openFile(document, host);
  assert.equal(cached.size, 1, 'Android keeps the file through the external handoff');
  const previousCopy = [...cached.keys()][0];
  await openFile(document, host);
  assert.equal(cached.size, 2);
  assert(cached.has(previousCopy), 'A second open cannot delete a recipient handoff still in progress');
  assert([...timers.values()].every(t => t.delay === 60000));
  for (const { fn } of [...timers.values()]) fn();
  assert.equal(cached.size, 0, 'Completed handoffs expire without another open');
  clearExternalFiles();
  assert.equal(cached.size, 0, 'Startup and host removal clear old external copies');
  platform.OS = 'ios';
  let releaseShare;
  shareGate = new Promise(resolve => { releaseShare = resolve; });
  const inUse = openFile(document, host);
  await new Promise(setImmediate);
  assert.equal(cached.size, 1);
  clearExternalFiles();
  assert.equal(cached.size, 1, 'An active share keeps its file until native completion');
  releaseShare(); await inUse; shareGate = null;
  assert.equal(cached.size, 0);
  let releaseDownload;
  downloadGate = new Promise(resolve => { releaseDownload = resolve; });
  const downloading = openFile(document, host);
  await new Promise(setImmediate);
  const beforeRemoval = shared.length;
  clearExternalFiles('unrelated-host');
  assert.equal(cached.size, 1, 'Unpairing another host preserves this download');
  clearExternalFiles('host-a');
  releaseDownload();
  await assert.rejects(downloading, /file could not be opened/);
  downloadGate = null;
  assert.equal(shared.length, beforeRemoval, 'Removed-host downloads cannot open after cleanup');
  assert.equal(cached.size, 0);
  const otherHost = { ...host, device_id: 'host-b' };
  let releaseOther;
  downloadGate = new Promise(resolve => { releaseOther = resolve; });
  const otherDownload = openFile(document, otherHost);
  await new Promise(setImmediate);
  clearExternalFiles('host-a');
  releaseOther(); await otherDownload; downloadGate = null;
  assert.equal(cached.size, 0, 'The other host download can still finish and release its copy');
  platform.OS = 'android';
  await openFile(document, host);
  await openFile(document, otherHost);
  assert.equal(cached.size, 2);
  clearExternalFiles('host-a');
  assert.equal(cached.size, 1, 'Unpairing removes only copies belonging to that host');
  clearExternalFiles();
  assert.equal(cached.size, 0);
  assert.equal(timers.size, 0);
  global.setTimeout = setTimer; global.clearTimeout = clearTimer;
  platform.OS = 'web';
  global.fetch = async (url, options) => {
    assert(!url.includes(host.token));
    assert.equal(options.headers.Authorization, 'Bearer dummy-device-token');
    return { ok: true, blob: async () => ({}) };
  };
  const revoked = [];
  URL.createObjectURL = () => 'blob:dummy-document';
  URL.revokeObjectURL = (uri) => revoked.push(uri);
  global.setTimeout = (fn) => fn();
  await openFile(document, host);
  assert.equal(opened.at(-1), 'blob:dummy-document');
  assert.deepEqual(revoked, ['blob:dummy-document']);
  console.log('PASS iOS/web opening and Android file attachments, MIME types, provider copies, pinned downloads, and failures');
})().catch((e) => { console.error(e); process.exitCode = 1; });
