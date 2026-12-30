#!/usr/bin/env node
/** The Passwords page (Machine › Settings › Passwords, screens/Passwords.tsx)
 *  against a made-up vault.
 *
 *     cd web && npm test
 *
 *  The screen mounted into jsdom on its own, with the fleet's `call` answering
 *  `vault.*` the way docs/PROTOCOL.md says the daemon does (a refusal worded
 *  through the error table, as the socket words it), and every request
 *  recorded. Then the whole panel, to reach it. Checked:
 *
 *   · the list draws names, usernames and a shared item's collections, and no
 *     password: none is in the page and none was asked for;
 *   · the search narrows by name, username and address;
 *   · an item's password is dots until the eye is pressed, which asks
 *     `vault.reveal` and shows it with the notes; it is dropped after thirty
 *     seconds, and when the item is closed;
 *   · copying the password asks `vault.reveal` and puts the value on the
 *     clipboard;
 *   · only an http or https address is a link;
 *   · New sends `vault.save` with `collection_id` for a collection and without
 *     one for Only me, never offers a read-only collection, and reads the list
 *     again; Generate writes twenty characters of every kind;
 *   · Edit sends only what changed: no `password` when the field is left empty,
 *     and the notes it read are not sent back unchanged;
 *   · an item whose collection hides its password offers no Show and no Copy
 *     for it, asks nothing, and is edited without its notes; so is one whose
 *     notes could not be read;
 *   · Move to trash asks first, then sends `vault.delete`; an item this account
 *     may only read offers neither;
 *   · `vault_not_set_up` is a plain empty state, any other refusal its
 *     sentence from the error table, with Try again;
 *   · a computer that asks for a code shows nothing of the vault before it: the
 *     code is mailed on a press, never by coming to the page, sent on its sixth
 *     digit, and what it opened goes with every request after, a reload's too;
 *     ten minutes later, or after a sleep that long, the page is locked again,
 *     an open item closed, a form out of sight until the next code;
 *   · the page is `/machine/passwords`, or `/machine/on/<computer>/passwords`,
 *     a page of the Machine place under Settings, opened from the `more` row
 *     at Settings' foot, about the computer the picker holds, and not on the
 *     top line.
 *
 *  Compiled with the panel's own TypeScript, the way `test-accounts-refetch.mjs`
 *  does.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'passwords');

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log(`  ✓ ${name}`); return; }
  failures++;
  console.error(`  ✗ ${name}${detail ? `\n    ${detail}` : ''}`);
}
function group(name) { console.log(`── ${name}`); }

// ── build ───────────────────────────────────────────────────────────────────

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules', '.bin', 'tsc'), [
  'src/App.tsx', 'src/vite-env.d.ts',
  '--outDir', '.test-build/passwords', '--rootDir', '.',
  '--target', 'ES2022', '--module', 'ESNext', '--moduleResolution', 'bundler',
  '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });

for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8')
    .replace(/(from\s+['"])(\.[^'"]*?)(['"])/g, (m, a, spec, z) => (
      spec.endsWith('.js') ? m : `${a}${spec}.js${z}`
    )));
}
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

// ── a document ──────────────────────────────────────────────────────────────

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root" class="dv-root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/passwords', pretendToBeVisual: true,
});
const w = dom.window;
for (const name of Object.getOwnPropertyNames(w)) {
  if (name in globalThis) continue;
  try { globalThis[name] = w[name]; } catch { /* not ours */ }
}
for (const name of ['window', 'document', 'location', 'history', 'localStorage',
                    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame',
                    'Node', 'Element', 'HTMLElement', 'Event', 'KeyboardEvent', 'MouseEvent']) {
  try { globalThis[name] = w[name]; } catch { /* as above */ }
}
try {
  Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true });
} catch { /* node's own is good enough */ }
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const name of ['ResizeObserver', 'IntersectionObserver']) {
  if (!globalThis[name]) {
    globalThis[name] = class { observe() {} unobserve() {} disconnect() {} };
    w[name] = globalThis[name];
  }
}
if (!w.Element.prototype.scrollIntoView) w.Element.prototype.scrollIntoView = function scrollIntoView() {};
process.on('unhandledRejection', () => {});

// A clipboard that keeps what it is given, on a page that may use it.
const clipboard = [];
Object.defineProperty(w, 'isSecureContext', { value: true, configurable: true });
Object.defineProperty(w.navigator, 'clipboard', {
  value: { writeText: async (text) => { clipboard.push(text); } }, configurable: true,
});

// The view's timers, caught: the thirty seconds a revealed password is kept,
// and the minute a copied one stays on the clipboard, are run by hand rather
// than waited for.
const held = [];
const clears = [];
const looks = new Set();
const realTimeout = w.setTimeout.bind(w);
w.setTimeout = (fn, ms, ...rest) => {
  if (ms === 30_000) { held.push(fn); return realTimeout(() => {}, 0); }
  if (ms === 60_000) { clears.push(fn); return realTimeout(() => {}, 0); }
  return realTimeout(fn, ms, ...rest);
};
// The page looks at its unlock once a second; here, when it is told to.
const realInterval = w.setInterval.bind(w);
w.setInterval = (fn, ms, ...rest) => {
  if (ms === 1000) { looks.add(fn); return fn; }
  return realInterval(fn, ms, ...rest);
};
const realClear = w.clearInterval.bind(w);
w.clearInterval = (h) => (looks.delete(h) ? undefined : realClear(h));
/** The ten minutes are over. */
const timeIsUp = async () => {
  // The bare name, as the page says it: a newer Node has one of its own.
  const key = `divan.vault.${asked.at(-1).key}`;
  sessionStorage.setItem(key, JSON.stringify({ ...JSON.parse(sessionStorage.getItem(key)), until: Date.now() - 1 }));
  await act(async () => { for (const look of looks) look(); });
  await settle();
};

// ── the vault ───────────────────────────────────────────────────────────────

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { Passwords } = await load('src/screens/Passwords.js');
const { App } = await load('src/App.js');
const nav = await load('src/lib/nav.js');
const shell = await load('src/lib/shell.js');
const { errText } = await load('src/lib/i18n.js');
const { useFleet } = await load('src/lib/fleet.js');
const { useDivanStore, answered } = await load('src/lib/divan.js');
const fixture = await import(pathToFileURL(join(web, 'scripts', 'divan-fixture.js')).href);
const { host: fixtureHost } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

const SECRET = { password: 'Sup3r-secret!pw', notes: 'Recovery codes in the safe' };
const SHARED_SECRET = { password: 'team-only-9Q', notes: '' };
const ITEMS = [
  { id: 'i1', name: 'Bank', username: 'ada@example.com', uri: 'https://bank.example', has_password: true,
    has_notes: true, shared: false, collections: [], edit: true, view_password: true, revised: '2026-12-01T10:00:00Z' },
  { id: 'i2', name: 'Deploy key', username: 'deploy', uri: 'javascript:alert(1)', has_password: true,
    has_notes: false, shared: true, collections: ['Ops'], edit: true, view_password: true, revised: '2026-12-02T10:00:00Z' },
  { id: 'i3', name: 'Shop', username: 'ada', uri: 'https://shop.example/login', has_password: true,
    has_notes: false, shared: true, collections: ['Family'], edit: false, view_password: true, revised: '2026-12-03T10:00:00Z' },
  { id: 'i4', name: 'Team router', username: 'netadmin', uri: '', has_password: true,
    has_notes: true, shared: true, collections: ['Ops'], edit: true, view_password: false, revised: '2026-12-04T10:00:00Z' },
];
const COLLECTIONS = [
  { id: 'c-ops', name: 'Ops', org: 'Acme', read_only: false },
  { id: 'c-family', name: 'Family', org: 'Home', read_only: true },
];

const asked = [];
/** A refusal as the socket hands it over (`ws.ts`, rpcError): the daemon's
 *  code, and the sentence the error table has for it. */
const refusal = (code, message) => Object.assign(new Error(errText(code, message)), { code });
/** What `vault.list` does next: answer, or refuse with this code and text. */
let refuse = null;
/** `vault.reveal` cannot be answered just now. */
let revealFails = false;
/** A computer that mails a code: what an unlock is now, or null for one that asks nothing. */
let door = null;
const answer = async (key, type, data) => {
  asked.push({ key, type, data });
  await new Promise((r) => realTimeout(r, 1));
  if (type === 'vault.code') return { to: 'a•••a@example.com', resend_in: 60 };
  if (type === 'vault.unlock') {
    if (data.code !== '482913') throw refusal('vault_code_wrong', 'that is not the code that was mailed');
    return { unlock: door, seconds: 600 };
  }
  if (door && type.startsWith('vault.') && data.unlock !== door) throw refusal('vault_locked', 'the passwords are locked');
  if (type === 'vault.list') {
    if (refuse) throw refusal(refuse.code, refuse.message);
    return { items: ITEMS, collections: COLLECTIONS, unreadable: 2 };
  }
  if (type === 'vault.reveal') {
    if (data.id === 'i4') throw refusal('vault_hidden', "this item's password is hidden from this account");
    if (revealFails) throw refusal('vault_unreachable', 'the vault server does not answer (timed out)');
    return data.id === 'i1' ? SECRET : SHARED_SECRET;
  }
  if (type === 'vault.save') return { id: data.id ?? 'new-1' };
  if (type === 'vault.delete') return {};
  // The rest of the panel, once it is mounted around the page.
  if (type === 'divan.snapshot') throw new Error('That computer did not answer');
  if (type === 'agent.list') return { agents: [] };
  if (type === 'account.list') return { accounts: [] };
  return {};
};
useFleet.setState({ call: answer });

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act ?? (await import('react-dom/test-utils')).act;
const doc = w.document;
const tick = (ms = 0) => act(async () => { await new Promise((r) => realTimeout(r, ms)); });
const settle = async () => { for (let i = 0; i < 6; i++) await tick(5); };
const click = async (el) => {
  await act(async () => {
    el.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    el.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  });
  await settle();
};
const type = async (el, value) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value').set.call(el, value);
    el.dispatchEvent(new w.Event(el.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }));
  });
};
const $ = (sel) => doc.querySelector(sel);
const text = () => doc.body.textContent.replace(/\s+/g, ' ');
/** An item's row: a button of the list that names it (after its monogram). */
const rowOf = (name) => [...doc.querySelectorAll('[data-passwords] button:not([data-vault-add])')]
  .find((b) => b.textContent.includes(name)) ?? null;
const of = (t) => asked.filter((a) => a.type === t);
/** Two requests' data, field by field in any order. */
const same = (a, b) => JSON.stringify(Object.entries(a ?? {}).sort()) === JSON.stringify(Object.entries(b).sort());
const escape = () => act(async () => {
  w.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
});

const root = createRoot(doc.getElementById('root'));
const mount = async () => {
  await act(async () => { root.render(React.createElement(Passwords, { key: String(Math.random()), hostKey: 'studio' })); });
  await settle();
};
await mount();

// ── the list ────────────────────────────────────────────────────────────────

group('the list');
ok('it asks the computer for vault.list', of('vault.list').length === 1 && of('vault.list')[0].key === 'studio');
ok('every item is a row with its name and its username',
  ITEMS.every((i) => rowOf(i.name)?.textContent.includes(i.username)), text().slice(0, 400));
ok('a shared item carries its collection’s name', /Ops/.test(rowOf('Deploy key')?.textContent ?? '')
  && /Family/.test(rowOf('Shop')?.textContent ?? '') && !rowOf('Bank')?.querySelector('[data-vault-shared]'));
ok('no password and no note is anywhere on the page, and none was asked for',
  ![SECRET.password, SECRET.notes, SHARED_SECRET.password].some((s) => doc.body.innerHTML.includes(s))
  && of('vault.reveal').length === 0);
ok('the items that did not decrypt are one quiet line', /2 items could not be read/.test($('[data-vault-unreadable]')?.textContent ?? ''));

group('the search');
await type($('[data-vault-search]'), 'deploy');
ok('by name', !!rowOf('Deploy key') && !rowOf('Bank') && !rowOf('Shop'));
await type($('[data-vault-search]'), 'ADA@EXAMPLE');
ok('by username, whatever the case', !!rowOf('Bank') && !rowOf('Shop'));
await type($('[data-vault-search]'), 'shop.example');
ok('by address', !!rowOf('Shop') && !rowOf('Bank'));
await type($('[data-vault-search]'), 'nothing-like-it');
ok('nothing found says so', /Nothing matches/.test(text()));
await type($('[data-vault-search]'), '');

// ── one item ────────────────────────────────────────────────────────────────

group('an item, read');
await click(rowOf('Bank'));
ok('it opens with its username', $('[data-vault-item="i1"] [data-vault-username]')?.textContent === 'ada@example.com');
ok('…its password as dots, not asked for yet',
  $('[data-vault-password]')?.dataset.vaultPassword === 'hidden' && !doc.body.innerHTML.includes(SECRET.password)
  && of('vault.reveal').length === 0);
ok('…and its notes not shown', !doc.body.innerHTML.includes(SECRET.notes));
ok('an https address is a link that opens elsewhere',
  $('[data-vault-link]')?.getAttribute('href') === 'https://bank.example/' && $('[data-vault-link]')?.target === '_blank'
  && /noopener/.test($('[data-vault-link]')?.rel ?? ''));
await click($('[data-vault-reveal]'));
ok('the eye asks vault.reveal for this item',
  of('vault.reveal').length === 1 && of('vault.reveal')[0].data.id === 'i1' && of('vault.reveal')[0].key === 'studio');
ok('…and shows the password', $('[data-vault-password]')?.textContent === SECRET.password);
ok('…and the notes with it', $('[data-vault-notes]')?.textContent === SECRET.notes);
ok('thirty seconds are being counted', held.length >= 1);
await act(async () => { for (const fn of held.splice(0)) fn(); });
ok('…after which the password is dots again', $('[data-vault-password]')?.dataset.vaultPassword === 'hidden'
  && !doc.body.innerHTML.includes(SECRET.password) && !doc.body.innerHTML.includes(SECRET.notes));

group('copying');
await click($('[data-vault-copy="username"]'));
ok('the username is copied without asking for anything', clipboard.at(-1) === 'ada@example.com'
  && of('vault.reveal').length === 1);
await click($('[data-vault-copy="password"]'));
ok('the password is asked for and copied', of('vault.reveal').length === 2 && clipboard.at(-1) === SECRET.password);
ok('…and not shown', $('[data-vault-password]')?.dataset.vaultPassword === 'hidden');
ok('the copy is said', /Copied/.test(text()));
// A minute on, the panel having kept the focus and nothing copied in it, the
// next press in the panel empties the clipboard: Safari and Firefox let a
// page write it only then.
const minute = () => act(async () => { for (const fn of clears.splice(0)) fn(); });
await minute();
ok('a minute later the password is still there until the next press', clipboard.at(-1) === SECRET.password);
await click($('[data-vault-username]'));
ok('…which takes it off the clipboard', clipboard.at(-1) === '');
await click($('[data-vault-copy="password"]'));
doc.dispatchEvent(new w.Event('copy', { bubbles: true }));
await minute();
await click($('[data-vault-username]'));
ok('…unless something was copied over it since', clipboard.at(-1) === SECRET.password);

group('closing drops it');
await click($('[data-vault-reveal]'));
ok('shown again (from what the copy fetched)', $('[data-vault-password]')?.textContent === SECRET.password);
await escape();
await settle();
ok('the item closes', !$('[data-vault-item]'));
ok('…and the password is nowhere in the page', !doc.body.innerHTML.includes(SECRET.password));
await click(rowOf('Bank'));
ok('opened again, it is dots', $('[data-vault-password]')?.dataset.vaultPassword === 'hidden');
await click($('[data-vault-reveal]'));
ok('…and the eye asks the computer again', of('vault.reveal').length === 3);
await escape();
await settle();

group('an address that is not http or https');
await click(rowOf('Deploy key'));
ok('is text, not a link', !$('[data-vault-link]') && /javascript:alert/.test($('[data-vault-item]')?.textContent ?? ''));
ok('a shared item says where it is shared', /Shared · Ops/.test(text()));
await escape();
await settle();

group('an item this account may only read');
await click(rowOf('Shop'));
ok('offers neither Edit nor Move to trash', !$('[data-vault-edit]') && !$('[data-vault-delete]'));
await escape();
await settle();

group('an item whose collection hides its password');
const hiddenReveals = of('vault.reveal').length;
await click(rowOf('Team router'));
ok('its password is dots, with no Show and no Copy for it',
  $('[data-vault-password]')?.dataset.vaultPassword === 'hidden' && !$('[data-vault-reveal]')
  && !$('[data-vault-copy="password"]') && !!$('[data-vault-copy="username"]'));
ok('…its notes, which come only with the password, are not offered', !$('[data-vault-notes]') && !/Shown with the password/.test(text()));
ok('…and it says why', $('[data-vault-hidden]')?.textContent === "This item's password is hidden from you.");
await click($('[data-vault-edit]'));
ok('Edit asks nothing of the vault', of('vault.reveal').length === hiddenReveals);
ok('…and leaves the notes out of the form, saying they stay', !$('#vault-notes') && !!$('[data-vault-notes-kept]'));
await type($('#vault-name'), 'Team router 2');
await click($('[data-vault-save]'));
const renamed = of('vault.save').at(-1)?.data;
ok('vault.save sends the new name and no notes', same(renamed, { id: 'i4', name: 'Team router 2' }), JSON.stringify(renamed));

// ── a new item ──────────────────────────────────────────────────────────────

group('a new item, shared');
const lists = of('vault.list').length;
await click($('[data-vault-add]'));
ok('the form opens', $('[data-vault-form]')?.dataset.vaultForm === 'add');
ok('Save waits for a name', $('[data-vault-save]')?.disabled === true);
const share = $('[data-vault-share] select');
const offered = [...share.options].map((o) => [o.value, o.textContent]);
ok('Share with offers Only me and every collection this account may write into, as org / collection',
  JSON.stringify(offered) === JSON.stringify([['', 'Only me'], ['c-ops', 'Acme / Ops']]), JSON.stringify(offered));
await click($('[data-vault-generate]'));
const made = $('#vault-password').value;
ok('Generate writes twenty characters: upper, lower, digit and symbol',
  made.length === 20 && /[A-Z]/.test(made) && /[a-z]/.test(made) && /\d/.test(made) && /[^A-Za-z0-9]/.test(made), made);
ok('…and shows them', $('#vault-password').type === 'text');
await click($('[data-vault-generate]'));
ok('…and another press another', $('#vault-password').value !== made);
await type($('#vault-name'), 'Router');
await type($('#vault-username'), 'admin');
await type($('#vault-password'), 'r0uter-pw');
await type($('#vault-uri'), 'http://192.168.1.1');
await type(share, 'c-ops');
await click($('[data-vault-save]'));
const added = of('vault.save').at(-1)?.data;
ok('vault.save carries the fields and the collection',
  same(added, { name: 'Router', username: 'admin', uri: 'http://192.168.1.1', password: 'r0uter-pw',
    collection_id: 'c-ops' }), JSON.stringify(added));
ok('the form closes and the list is read again', !$('[data-vault-form]') && of('vault.list').length === lists + 1);

group('a new item, only mine');
await click($('[data-vault-add]'));
await type($('#vault-name'), 'Diary');
await type($('#vault-password'), 'mine-only');
await click($('[data-vault-save]'));
const mine = of('vault.save').at(-1)?.data;
ok('vault.save has no collection_id', same(mine, { name: 'Diary', password: 'mine-only' }),
  JSON.stringify(mine));

// ── a change ────────────────────────────────────────────────────────────────

group('an item changed, its password left alone');
await click(rowOf('Bank'));
const reveals = of('vault.reveal').length;
await click($('[data-vault-edit]'));
ok('Edit reads the notes it is about to show', of('vault.reveal').length === reveals + 1
  && $('#vault-notes')?.value === SECRET.notes);
ok('…prefills the rest', $('#vault-name')?.value === 'Bank' && $('#vault-username')?.value === 'ada@example.com'
  && $('#vault-uri')?.value === 'https://bank.example');
ok('…leaves the password empty', $('#vault-password')?.value === '');
ok('…and shows where it is shared without letting it move', $('[data-vault-share] select')?.disabled === true
  && $('[data-vault-share] select')?.textContent === 'Only me');
await type($('#vault-username'), 'ada@bank.example');
await click($('[data-vault-save]'));
const changed = of('vault.save').at(-1)?.data;
ok('vault.save sends the id and the one change, and no password',
  same(changed, { id: 'i1', username: 'ada@bank.example' }), JSON.stringify(changed));

group('an item changed whose notes cannot be read just now');
revealFails = true;
await click(rowOf('Bank'));
await click($('[data-vault-edit]'));
revealFails = false;
ok('the form opens without the notes, saying they stay', $('[data-vault-form]')?.dataset.vaultForm === 'edit'
  && !$('#vault-notes') && !!$('[data-vault-notes-kept]'));
await type($('#vault-uri'), 'https://bank.example/login');
await click($('[data-vault-save]'));
const unread = of('vault.save').at(-1)?.data;
ok('vault.save sends the change and no notes', same(unread, { id: 'i1', uri: 'https://bank.example/login' }), JSON.stringify(unread));

group('an item changed, with a new password');
await click(rowOf('Deploy key'));
await click($('[data-vault-edit]'));
ok('an item with no notes is edited without asking for anything', $('[data-vault-form]')?.dataset.vaultForm === 'edit');
ok('a shared item shows its collection, fixed', /Shared · Ops/.test($('[data-vault-share] select')?.textContent ?? ''));
await type($('#vault-password'), 'n3w-deploy');
await click($('[data-vault-save]'));
const repass = of('vault.save').at(-1)?.data;
ok('vault.save sends the new password and nothing else',
  same(repass, { id: 'i2', password: 'n3w-deploy' }), JSON.stringify(repass));

// ── the trash ───────────────────────────────────────────────────────────────

group('Move to trash');
await click(rowOf('Deploy key'));
await click($('[data-vault-delete]'));
ok('asks first', !!$('[data-vault-delete="confirm"]') && of('vault.delete').length === 0);
const before = of('vault.list').length;
await click($('[data-vault-delete="confirm"]'));
ok('then sends vault.delete for the item', of('vault.delete').length === 1 && of('vault.delete')[0].data.id === 'i2');
ok('…closes it and reads the list again', !$('[data-vault-item]') && of('vault.list').length === before + 1);

// ── when there is no list ───────────────────────────────────────────────────

group('no vault on this computer');
refuse = { code: 'vault_not_set_up', message: 'there is no password vault on this computer' };
await mount();
ok('a plain empty state', /No password vault on this computer/.test(text()) && !$('[data-vault-retry]')
  && !$('[data-vault-add]'));

group('a vault that refuses');
refuse = { code: 'vault_unreachable', message: 'the vault server does not answer (timed out)' };
await mount();
ok('its sentence from the error table, with Try again', /The password vault cannot be reached\./.test(text())
  && !/timed out/.test(text()) && !!$('[data-vault-retry]'));
refuse = null;
const retried = of('vault.list').length;
await click($('[data-vault-retry]'));
ok('Try again reads the list again, and draws it', of('vault.list').length === retried + 1 && !!rowOf('Bank'));

// ── the mailed code ─────────────────────────────────────────────────────────

group('a computer that asks for a code');
door = 'key-1';
asked.length = 0;
await mount();
ok('the page is locked: no item is on it, and it says a code is mailed', $('[data-passwords]').dataset.passwords === 'locked'
  && !rowOf('Bank') && !$('[data-vault-add]') && /A 6-digit code is sent to your e-mail/.test(text()), text().slice(0, 300));
ok('coming to the page mails nothing', of('vault.code').length === 0);
await click($('[data-vault-send]'));
ok('a press does, in the panel’s language, and says where to', of('vault.code').length === 1 && of('vault.code')[0].data.lang === 'en' && /sent to a•••a@example\.com/.test(text()));
ok('…with a box that is ready for it', doc.activeElement === $('#vault-code') && $('#vault-code').autocomplete === 'one-time-code');
ok('another cannot be sent at once', $('[data-vault-send]').disabled && /Send again \(\d+\)/.test($('[data-vault-send]').textContent));
await type($('#vault-code'), '48 29');
ok('four digits are not sent', of('vault.unlock').length === 0 && $('#vault-code').value === '4829');
await type($('#vault-code'), '111111');
await settle();
ok('a wrong code says so and empties the box', /That is not the code that was mailed\./.test(text()) && $('#vault-code').value === ''
  && !rowOf('Bank'));
await type($('#vault-code'), ' 482 913 ');
await settle();
ok('the right one is sent as its sixth digit is in, and opens the list', of('vault.unlock').at(-1).data.code === '482913'
  && !!rowOf('Bank') && !$('[data-vault-unlock]'), text().slice(0, 300));
await click(rowOf('Bank'));
await click($('[data-vault-reveal]'));
ok('what it opened goes with every request', $('[data-vault-password]')?.textContent === SECRET.password
  && of('vault.reveal').at(-1).data.unlock === 'key-1');
await escape();
await settle();
await mount();
ok('a reload inside the ten minutes asks for no second code', !!rowOf('Bank') && of('vault.code').length === 1);

group('ten minutes later');
await click(rowOf('Bank'));
await click($('[data-vault-reveal]'));
door = 'key-2';
await act(async () => { for (const look of looks) look(); });
ok('nothing closes before its time', looks.size === 1 && !!$('[data-vault-item]'));
await timeIsUp();
ok('the item is closed, its password gone and the page locked', !$('[data-vault-item]')
  && !doc.body.innerHTML.includes(SECRET.password) && $('[data-passwords]').dataset.passwords === 'locked' && !rowOf('Bank'));
await click($('[data-vault-send]'));
await type($('#vault-code'), '482913');
await settle();
await click($('[data-vault-add]'));
await type($('#vault-name'), 'Half written');
door = 'key-3';
await click($('[data-vault-save]'));
ok('a form that finds it locked is out of sight, and kept', $('#vault-name')?.value === 'Half written'
  && !!$('[data-vault-form]').closest('[hidden]') && !!$('[data-vault-unlock]') && !$('[data-vault-unlock]').closest('[hidden]'));
await click($('[data-vault-send]'));
await type($('#vault-code'), '482913');
await settle();
ok('…and is there to be saved once the code is in', $('#vault-name')?.value === 'Half written'
  && !$('[data-vault-form]').closest('[hidden]') && $('[data-vault-share] select').options.length === 2 && !$('[data-vault-unlock]'));
await timeIsUp();
ok('nobody has to press anything for it to go', !!$('[data-vault-form]').closest('[hidden]') && !!$('[data-vault-unlock]'));
await click($('[data-vault-send]'));
await type($('#vault-code'), '482913');
await settle();
await click($('[data-vault-save]'));
ok('…with the new unlock', same(of('vault.save').at(-1).data, { name: 'Half written', unlock: 'key-3' }) && !$('[data-vault-form]'),
  JSON.stringify(of('vault.save').at(-1).data));
door = null;
sessionStorage.clear();

// ── the way there ───────────────────────────────────────────────────────────

group('the address');
ok('/machine/passwords is the Passwords page, and the page is /machine/passwords',
  nav.readPlace('/machine/passwords').view === 'passwords'
  && nav.pathOf({ ...nav.HOME, view: 'passwords' }) === '/machine/passwords');
const onMac = nav.readPlace('/machine/on/mac/passwords');
ok('…and /machine/on/<computer>/passwords the same page about that computer',
  onMac.view === 'passwords' && onMac.machine === 'mac'
  && nav.pathOf({ ...nav.HOME, view: 'passwords', machine: 'mac' }) === '/machine/on/mac/passwords'
  && nav.samePlace(nav.canonical(onMac), onMac));
ok('a page of the Machine place, under Settings', shell.placeOf('passwords') === 'machine'
  && shell.machineTab('passwords').key === 'settings'
  && shell.MACHINE_ASIDE.some((a) => a.view === 'passwords' && a.under === 'settings'));
ok('/passwords alone is not a page', nav.readPlace('/passwords').view === 'overview');

await act(async () => { root.unmount(); });

group('in the panel, with two computers');
const named = (key) => {
  const h = fixtureHost();
  return { ...h, cfg: { ...h.cfg, name: key, host: `${key}.local` }, info: { ...h.info, name: key }, chats: [], accounts: [] };
};
useFleet.setState({
  hosts: { studio: named('studio'), mac: named('mac') }, order: ['studio', 'mac'], focus: 'mac', ready: true, call: answer,
});
useDivanStore.setState({ snaps: { studio: answered(fixture.studio(), Date.now() / 1000) } });
w.history.replaceState(null, '', '/machine/settings');
const panel = createRoot(doc.getElementById('root'));
await act(async () => { panel.render(React.createElement(App)); });
await settle();
const page = () => doc.querySelector('[data-machine-page]');
ok('the top line has no Passwords button',
  ![...doc.querySelectorAll('header button')].some((b) => b.getAttribute('aria-label') === 'Passwords'));
const more = [...(page()?.querySelectorAll('button') ?? [])].find((b) => b.textContent.startsWith('Passwords'));
ok('Settings ends on a more row for Passwords', !!more && /the password vault this computer signs in to/.test(more.textContent),
  page()?.textContent.slice(-300));
const listed = of('vault.list').length;
if (more) await click(more);
ok('…which opens /machine/on/<the picked computer>/passwords', w.location.pathname === '/machine/on/mac/passwords',
  w.location.pathname);
ok('…and asks that computer for its vault', of('vault.list').length === listed + 1 && of('vault.list').at(-1).key === 'mac');
ok('…and draws it in the Machine place', !!page()?.querySelector('[data-passwords="ok"]') && !!rowOf('Bank'));
const pickerTrigger = doc.querySelector('[data-machine-picker]');
if (pickerTrigger) await click(pickerTrigger);
const studioPick = doc.querySelector('[data-machine-picker-menu] [data-machine="studio"] .dv-mpick-pick');
if (studioPick) await click(studioPick);
ok('another computer picked is that computer’s vault, at its address',
  of('vault.list').at(-1).key === 'studio' && w.location.pathname === '/machine/on/studio/passwords', w.location.pathname);
await act(async () => { panel.unmount(); });

rmSync(out, { recursive: true, force: true });
if (failures) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log('\nPasswords: all checks passed');
process.exit(0);
