/** Rejected complete phrases keep their captured PCM and context for bounded retries. */
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'dictate-admission');
const dom = new JSDOM('', { url: 'https://panel.invalid/' });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, localStorage: dom.window.localStorage });
const originalFetch = globalThis.fetch, originalTimer = globalThis.setTimeout;
const waits = [], requests = [];
let replies = [], mutate = () => {};
const response = (status, retry = null, text = '') => ({ ok: status === 200, status,
  headers: new Headers(retry == null ? {} : { 'Retry-After': retry }), json: async () => ({ text }) });
mkdirSync(out, { recursive: true });
try {
  await build({ stdin: { contents: "export { dictate } from './src/lib/actions'; export { useFleet, hostKey } from './src/lib/fleet'; export { RacClient } from './src/lib/ws';", resolveDir: web },
    outfile: join(out, 'bundle.mjs'), bundle: true, packages: 'external', platform: 'node', format: 'esm',
    define: { 'import.meta.env.DEV': 'false' }, logLevel: 'silent' });
  const { dictate, useFleet, hostKey, RacClient } = await import(pathToFileURL(join(out, 'bundle.mjs')));
  RacClient.prototype.connect = function () {};
  const cfg = { host: 'fixture.invalid', port: 8790, token: 'dummy-token', name: 'Fixture' };
  useFleet.getState().addHost(cfg);
  const key = hostKey(cfg);
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options });
    mutate();
    const next = replies.shift();
    assert(next, 'Unexpected replay');
    if (next instanceof Error) throw next;
    return next;
  };
  globalThis.setTimeout = (fn, delay) => { waits.push(delay); queueMicrotask(fn); return 0; };
  const reset = (...next) => { requests.length = 0; waits.length = 0; replies = next; mutate = () => {}; };
  const recording = new Int16Array([999, 100, -200, 999]);
  const pcm = recording.subarray(1, 3);
  reset(response(429, '1'), response(429, '2'), response(200, null, 'Fixture words'));
  mutate = () => recording.fill(7);
  assert.equal(await dictate(key, pcm, 'Fixture vocabulary', 'en', 'Earlier words'), 'Fixture words');
  assert.equal(requests.length, 3);
  assert.deepEqual(waits, [1000, 2000]);
  for (const { url, options } of requests) {
    assert.equal(url, requests[0].url);
    assert.equal(new URL(url).searchParams.get('context'), 'Earlier words');
    assert.equal(new URL(url).searchParams.get('prompt'), 'Fixture vocabulary');
    assert.equal(new URL(url).searchParams.get('lang'), 'en');
    assert.equal(options.body, requests[0].options.body);
    assert.deepEqual([...new Int16Array(options.body)], [100, -200]);
    assert.equal(options.headers.Authorization, 'Bearer dummy-token');
  }
  reset(response(429), response(429, 'invalid'), response(429, '1'));
  await assert.rejects(dictate(key, pcm, '', 'en'), /still busy.*not transcribed/i);
  assert.equal(requests.length, 3);
  assert.deepEqual(waits, [1000, 1000]);
  reset(response(429, '99999'), response(200, null, 'After bounded delay'));
  assert.equal(await dictate(key, pcm, '', 'en'), 'After bounded delay');
  assert.deepEqual(waits, [5000]);
  reset(response(429, '1'));
  await assert.rejects(dictate(key, pcm, '', 'en', '', true));
  assert.equal(requests.length, 1);
  assert.deepEqual(waits, []);
  for (const status of [413, 500, 503, 504]) {
    reset(response(status));
    await assert.rejects(dictate(key, pcm, '', 'en'), status === 504 ? /ran out of time.*shorter phrase/i : undefined);
    assert.equal(requests.length, 1);
    assert.deepEqual(waits, []);
  }
  reset(Error('Offline'));
  await assert.rejects(dictate(key, pcm, '', 'en'), /Offline/);
  assert.equal(requests.length, 1);
  reset(response(200, null, 'Once'));
  assert.equal(await dictate(key, pcm, '', 'en'), 'Once');
  assert.equal(requests.length, 1);
  assert.deepEqual(waits, []);
  reset({ ...response(200), json: async () => { throw Error('Invalid response'); } });
  await assert.rejects(dictate(key, pcm, '', 'en'), /Invalid response/);
  assert.equal(requests.length, 1, 'An admitted phrase must not replay even when decoding fails');
  reset(response(200, null, ''));
  assert.equal(await dictate(key, pcm, '', 'en', '', true), '');
  assert.equal(requests.length, 1);
  reset(response(401));
  await assert.rejects(dictate(key, pcm, '', 'en'));
  assert.equal(requests.length, 1);
  assert.deepEqual(waits, []);
  console.log('Dictation admission: captured bytes/context, bounded retry, previews, deadlines and no duplicate success passed');
} finally {
  globalThis.fetch = originalFetch;
  globalThis.setTimeout = originalTimer;
  dom.window.close();
  rmSync(out, { recursive: true, force: true });
}
