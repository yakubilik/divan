/** A board document keeps its target when another tab selects a different peer. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';

const source = readFileSync(new URL('../../daemon/divan/peer_plane.py', import.meta.url), 'utf8');
const script = source.match(/script = r"""<script data-divan-peer>\n([\s\S]*?)<\/script>"""/)[1]
  .replace('PASS_VALUE', JSON.stringify('dummy-document-pass'));
const dom = new JSDOM('<a href="/workspace/">Workspace</a><form action="/login/"></form>', {
  url: 'https://board.example.test/workspace/', runScripts: 'outside-only',
});
try {
  const w = dom.window, calls = [];
  w.Request = Request; w.Headers = Headers;
  w.fetch = async (...args) => { calls.push(args); return {}; };
  w.XMLHttpRequest = class { open(...args) { calls.push(args); } };
  w.WebSocket = class { constructor(...args) { calls.push(args); } };
  w.eval(script);
  assert.equal(new URL(w.location.href).searchParams.get('divan_peer_context'), 'dummy-document-pass');
  await w.fetch('https://board.example.test/api/items/', { method: 'POST', body: 'dummy' });
  assert.equal(calls.at(-1)[0].headers.get('x-divan-board-pass'), 'dummy-document-pass');
  assert.equal(await calls.at(-1)[0].text(), 'dummy');
  await w.fetch('https://static.example.test/image.png');
  assert.equal(calls.at(-1)[0], 'https://static.example.test/image.png');
  new w.XMLHttpRequest().open('POST', '/api/items/');
  assert.equal(new URL(calls.at(-1)[1]).searchParams.get('divan_peer_context'), 'dummy-document-pass');
  new w.WebSocket('wss://board.example.test/live/');
  assert.equal(new URL(calls.at(-1)[0]).searchParams.get('divan_peer_context'), 'dummy-document-pass');
  w.history.pushState({}, '', '/workspace/projects/');
  assert.equal(new URL(w.location.href).searchParams.get('divan_peer_context'), 'dummy-document-pass');
  const form = w.document.querySelector('form');
  form.addEventListener('submit', event => event.preventDefault());
  form.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
  assert.equal(new URL(form.action).searchParams.get('divan_peer_context'), 'dummy-document-pass');
  console.log('Plane document pinning covers fetch, XHR, sockets, history and forms');
} finally { dom.window.close(); }
