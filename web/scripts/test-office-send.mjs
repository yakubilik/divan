/** The shipped Office bubble, with dummy replies and no WASM or network. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';

const page = new URL('../../daemon/divan/office_page/', import.meta.url);
const dom = new JSDOM(readFileSync(new URL('index.html', page), 'utf8'), {
  url: 'http://fixture.invalid/peer/desk/office/?token=dummy-browser', runScripts: 'outside-only',
});
try {
  const pending = [];
  dom.window.fetch = (url, options) => {
    assert.match(url, /^send\?token=dummy-browser$/);
    return new Promise((resolve, reject) => pending.push({ body: JSON.parse(options.body), resolve, reject }));
  };
  dom.window.setTimeout = () => 1;
  dom.window.setInterval = () => 1;
  // The bubble's production handlers are independent of the canvas renderer.
  const src = readFileSync(new URL('office.js', page), 'utf8');
  const start = src.indexOf("const bubble = ");
  const end = src.indexOf('\nlet last = 0;', start);
  assert.ok(start > 0 && end > start);
  dom.window.eval("const token = 'dummy-browser';\n" + src.slice(start, end)
    + '\nrefresh = async () => {}; window.openChat = openBubble;');
  const input = dom.window.document.querySelector('textarea');
  const send = dom.window.document.querySelector('.b-send');
  const state = dom.window.document.querySelector('.b-state');
  const tick = () => new Promise(resolve => setImmediate(resolve));
  dom.window.openChat({ id: 'a', title: 'Chat A' });
  input.value = 'Hello';
  const keydown = (target, options = {}) => {
    target.focus();
    const event = new dom.window.KeyboardEvent('keydown', {
      key: 'Enter', bubbles: true, cancelable: true, ...options,
    });
    target.dispatchEvent(event);
    return event;
  };
  for (const selector of ['.b-close', '.b-open', '.b-send']) {
    const event = keydown(dom.window.document.querySelector(selector));
    assert.equal(event.defaultPrevented, false, `${selector} keeps native keyboard activation`);
    assert.equal(pending.length, 0, `${selector} keydown does not submit the draft`);
  }
  dom.window.document.querySelector('.b-close').click();
  assert.equal(dom.window.document.querySelector('#bubble').hidden, true);
  assert.equal(pending.length, 0, 'Close activation leaves the draft unsent');
  dom.window.openChat({ id: 'a', title: 'Chat A' });
  input.value = 'Hello';
  for (const options of [{ isComposing: true }, { shiftKey: true }]) {
    assert.equal(keydown(input, options).defaultPrevented, false);
    assert.equal(pending.length, 0, 'Composition and newlines do not send');
  }
  assert.equal(keydown(input).defaultPrevented, true, 'Plain Enter in the composer sends');
  send.click();
  send.click();
  input.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  assert.equal(pending.length, 1);
  assert.ok(input.disabled && send.disabled);
  pending[0].reject(new Error('Dummy connection lost'));
  await tick();
  assert.equal(input.value, 'Hello');
  assert.equal(state.textContent, 'not sent');
  assert.ok(!input.disabled && !send.disabled);
  send.click();
  assert.equal(pending[1].body.client_id, pending[0].body.client_id, 'Retry keeps the original command identity');
  dom.window.openChat({ id: 'b', title: 'Chat B' });
  input.value = 'New draft';
  pending[1].resolve({ ok: true });
  await tick();
  assert.equal(input.value, 'New draft', 'A late send cannot clear another chat draft');
  send.click();
  assert.equal(pending[2].body.chat, 'b');
  assert.notEqual(pending[2].body.client_id, pending[1].body.client_id);
  pending[2].resolve({ ok: true });
  await tick();
  assert.equal(input.value, '');
  input.value = 'New draft';
  send.click();
  assert.notEqual(pending[3].body.client_id, pending[2].body.client_id, 'A new deliberate send gets a new identity');
  pending[3].resolve({ ok: true });
  await tick();
  input.value = 'Unsent draft';
  const escape = keydown(input, { key: 'Escape' });
  assert.equal(escape.defaultPrevented, false);
  assert.equal(dom.window.document.querySelector('#bubble').hidden, true);
  assert.equal(pending.length, 4, 'Escape closes without sending');
  dom.window.openChat({ id: 'b', title: 'Chat B' });
  input.value = 'Retry a terminal failure';
  send.click();
  const terminal = pending.at(-1);
  terminal.resolve({ ok: false, status: 409, json: async () => ({ code: 'delivery_failed' }) });
  await tick();
  assert.equal(pending.length, 5, 'a refusal never resubmits automatically');
  assert.equal(input.value, 'Retry a terminal failure');
  send.click();
  const retry = pending.at(-1);
  assert.notEqual(retry.body.client_id, terminal.body.client_id, 'explicit terminal retry starts a new delivery');
  assert.deepEqual({ ...retry.body, client_id: terminal.body.client_id }, terminal.body);
  retry.resolve({ ok: false, status: 503, json: async () => ({ detail: 'unavailable' }) });
  await tick();
  send.click();
  const uncertain = pending.at(-1);
  assert.equal(uncertain.body.client_id, retry.body.client_id, 'unclassified HTTP failure retains the uncertain identity');
  uncertain.resolve({ ok: true }); await tick();
  input.value = 'Repeat the command';
  send.click();
  const original = pending.at(-1);
  original.reject(new Error('Lost acknowledgement')); await tick();
  for (const text of ['Changed draft', 'Repeat the command']) {
    input.value = text;
    input.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  }
  send.click();
  const edited = pending.at(-1);
  assert.notEqual(edited.body.client_id, original.body.client_id,
    'Editing back to identical text after an uncertain send starts a new command');
  edited.resolve({ ok: true }); await tick();
  const edit = text => {
    input.value = text;
    input.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  };
  const uncertainByChat = new Map();
  for (const id of ['a', 'b']) {
    dom.window.openChat({ id, title: `Chat ${id}` });
    edit('Shared command');
    send.click();
    uncertainByChat.set(id, pending.at(-1));
    pending.at(-1).reject(new Error('Lost acknowledgement')); await tick();
    send.click();
    assert.equal(pending.at(-1).body.client_id, uncertainByChat.get(id).body.client_id,
      'An unchanged retry retains its identity in each chat');
    pending.at(-1).reject(new Error('Still uncertain')); await tick();
  }
  assert.notEqual(uncertainByChat.get('a').body.client_id, uncertainByChat.get('b').body.client_id,
    'Equal text in different chats has distinct command identities');
  for (const id of ['a', 'b']) {
    dom.window.openChat({ id, title: `Chat ${id}` });
    edit('Shared command');
    send.click();
    assert.notEqual(pending.at(-1).body.client_id, uncertainByChat.get(id).body.client_id,
      'Typing a new draft after reopening a chat cannot revive its uncertain command');
    pending.at(-1).resolve({ ok: true }); await tick();
  }
  for (const outcome of ['success', 'terminal', 'lost']) {
    dom.window.openChat({ id: 'a', title: 'Chat A' });
    edit('Shared command');
    send.click();
    const late = pending.at(-1), count = pending.length;
    dom.window.openChat({ id: 'b', title: 'Chat B' });
    dom.window.openChat({ id: 'a', title: 'Chat A' });
    edit('Shared command');
    keydown(input);
    send.click();
    assert.equal(pending.length, count, 'Switching bubbles cannot bypass the in-flight send guard');
    if (outcome === 'success') late.resolve({ ok: true });
    else if (outcome === 'terminal') {
      late.resolve({ ok: false, status: 409, json: async () => ({ code: 'delivery_failed' }) });
    } else late.reject(new Error('Lost acknowledgement'));
    await tick();
    assert.equal(input.value, 'Shared command', 'A stale completion cannot clear the reopened draft');
    assert.equal(state.textContent, '', 'A stale completion cannot overwrite the reopened status');
    assert.ok(!input.disabled && !send.disabled);
    send.click();
    assert.notEqual(pending.at(-1).body.client_id, late.body.client_id,
      'A reopened and edited draft keeps its new intent after a stale completion');
    pending.at(-1).resolve({ ok: true }); await tick();
  }
  console.log('Office keyboard focus, composition, single-flight send, draft intent and stale callbacks passed');
} finally {
  dom.window.close();
}
