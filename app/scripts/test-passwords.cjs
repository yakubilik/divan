/** Settings › more › Passwords (`app/passwords.tsx`, `app/password.tsx`,
 *  `app/password-edit.tsx`, `src/vault.ts`), against a daemon that is a
 *  recorder of `client.call` answering as docs/PROTOCOL.md "Passwords" says.
 *
 *   · the list draws every item's name and username, and a shared one's mark
 *     with its collection, and no password — not even one the daemon sent by
 *     mistake — and asks for none; the search finds by name, username and
 *     address; items that did not decrypt are one quiet line;
 *   · Show asks `vault.reveal` for that item and draws the password and the
 *     notes; Hide drops them, and so does the clock after thirty seconds; Copy
 *     puts the password on the clipboard without drawing it;
 *   · a new item is saved with `collection_id` when a collection was picked
 *     (read-only ones are not offered) and without it for Only me; Generate
 *     fills in twenty characters of every kind;
 *   · a change with the password box left empty sends no `password`, and
 *     notes it read and nobody touched are not sent back;
 *   · `vault_not_set_up` is a plain empty page, and a phone that is offline
 *     shows the last list read only;
 *   · nothing is drawn or asked for before the phone's own lock is opened; it
 *     opens all three screens for ten minutes, then covers what is on them and
 *     keeps what was typed;
 *   · the generator draws from the secure source only, the UUID one on a phone.
 *
 *  Run: node scripts/test-passwords.cjs
 */
const Module = require('module');
const path = require('path');
const nodeCrypto = require('crypto');
const { R } = require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const React = R.React;
const h = React.createElement;
const { act } = React;

// ── the clipboard, and the native UUID a phone draws random bytes from ──────
let clipboard = '';
let uuids = 0;
const beneath = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request === 'expo-modules-core') {
    return {
      requireNativeModule: (name) => {
        if (name !== 'SecretClipboard') throw Error('unavailable fixture module');
        return { copy: async (value) => { clipboard = value; } };
      },
      requireOptionalNativeModule: () => null,
      uuid: { v4: () => { uuids++; return nodeCrypto.randomUUID(); } },
    };
  }
  return beneath.call(this, request, parent, isMain);
};
// A screen comes into view once, when it is mounted: what `useFocusEffect` is
// on a phone for the first focus, and all a test needs of it.
require('expo-router').useFocusEffect = (cb) => React.useEffect(() => cb(), [cb]);

// ── our clock ───────────────────────────────────────────────────────────────
let now = 0;
let timers = [];
let nextTimer = 1;
global.setTimeout = (fn, ms = 0) => { const id = nextTimer++; timers.push({ id, at: now + ms, fn }); return id; };
global.clearTimeout = (id) => { timers = timers.filter((x) => x.id !== id); };
async function tick(ms) {
  const until = now + ms;
  for (;;) {
    const due = timers.filter((x) => x.at <= until).sort((a, b) => a.at - b.at)[0];
    if (!due) break;
    timers = timers.filter((x) => x !== due);
    now = due.at;
    await act(async () => { due.fn(); });
  }
  now = until;
}
const settle = async () => { await act(async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); }); };

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
for (const k of ['error', 'warn']) {
  const real = console[k];
  console[k] = (...a) => { if (!/react-test-renderer is deprecated|not wrapped in act/.test(String(a[0]))) real(...a); };
}
const TR = require('react-test-renderer');
const { ForceScheme } = require(path.join(root, 'src/theme.ts'));
const WS = require(path.join(root, 'src/ws.ts'));
const V = require(path.join(root, 'src/vault.ts'));
const { FieldRow, RowButton, ListRow } = require(path.join(root, 'src/components/divan.tsx'));
const Passwords = require(path.join(root, 'app/passwords.tsx')).default;
const Password = require(path.join(root, 'app/password.tsx')).default;
const PasswordEdit = require(path.join(root, 'app/password-edit.tsx')).default;

// ── the daemon ──────────────────────────────────────────────────────────────
const REVEALED = 'hunter2-FAKE-0123';
const NOTES = 'recovery codes are in the safe';
const LEAK = 'LEAKED-in-the-list-9876';
const LIST = {
  items: [
    { id: 'i1', name: 'GitHub', username: 'yakup@example.com', uri: 'https://github.com/login', has_password: true,
      has_notes: true, shared: false, collections: [], edit: true, revised: '2026-12-01T00:00:00Z' },
    // A daemon that put a password in the list by mistake: the screen still draws none.
    { id: 'i2', name: 'Router', username: 'admin', uri: 'http://192.168.1.1', has_password: true, has_notes: false,
      shared: true, collections: ['Home'], edit: false, revised: '', password: LEAK, notes: LEAK },
    { id: 'i3', name: 'Mail', username: 'yakup', uri: 'javascript:alert(1)', has_password: true, has_notes: false,
      shared: false, collections: [], edit: true, revised: '' },
    // Its collection hides the password from this account.
    { id: 'i4', name: 'Payroll', username: 'finance', uri: 'https://pay.example', has_password: true, has_notes: true,
      shared: true, collections: ['Office'], edit: false, view_password: false, revised: '' },
  ],
  collections: [
    { id: 'c1', name: 'Home', org: 'Family', read_only: false },
    { id: 'c2', name: 'Archive', org: 'Family', read_only: true },
  ],
  unreadable: 1,
};
let asked = [];
let answers = {};
WS.client.call = async (type, data) => {
  asked.push([type, data]);
  const a = answers[type];
  if (a instanceof Error) throw a;
  return typeof a === 'function' ? a(data) : a;
};
function daemon(o = {}) {
  asked = [];
  answers = { 'vault.list': LIST, 'vault.reveal': { password: REVEALED, notes: NOTES }, 'vault.save': { id: 'new1' },
              'vault.delete': {}, ...o };
}
const fail = (code, message) => Object.assign(new Error(message), { code });

// The store a screen reads: the fixtures' own default is a phone that is not
// connected, and these pages ask nothing of a computer that is not there.
function stand(o = {}) {
  R.store.reset();
  R.params.reset();
  R.nav.reset();
  R.menus.reset();
  R.store.set({ conn: 'online', activeHostId: 'h1', host: { id: 'h1', name: 'studio' }, hostInfo: { name: 'studio' },
                hosts: [{ id: 'h1', name: 'studio', host: '100.64.0.1', port: 8790 }], divan: {},
                authenticate: async (reason) => { looks.push(reason); return look; }, ...o });
}

// The phone's own lock: what each question said, and what it answers.
let look = true;
const looks = [];

const checks = [];
const check = (name, ok, detail = '') => checks.push([name, !!ok, detail]);
async function mount(el) {
  let r;
  await act(async () => { r = TR.create(h(ForceScheme, { scheme: 'dark' }, el)); });
  await settle();
  return r;
}
const words = (r) => {
  const out = [];
  const walk = (n) => { if (typeof n === 'string') out.push(n); else if (n && n.children) n.children.forEach(walk); };
  walk(r.toJSON());
  return out.join(' | ');
};
const button = (r, label) => r.root.findAll((n) => n.type === RowButton && n.props.label === label);
const field = (r, label) => r.root.findAll((n) => n.type === FieldRow && n.props.label === label)[0];
const press = async (fn) => { await act(async () => { await fn(); }); await settle(); };
const saved = () => asked.filter(([type]) => type === 'vault.save').map(([, data]) => data);

(async () => {
  // ── 0 · the phone's own lock ──────────────────────────────────────────────
  {
    const unlockBtn = (r) => r.root.findAll((n) => n.props.label === 'unlockBtn' && typeof n.props.onPress === 'function')[0];
    stand({ locked: true });
    daemon();
    look = false;
    const behind = await mount(h(Passwords));
    check('behind the app\'s own lock screen nothing is asked yet', looks.length === 0 && asked.length === 0);
    behind.unmount();

    stand();
    for (const Screen of [Passwords, Password, PasswordEdit]) {
      R.params.set({ id: 'i1' });
      const r = await mount(h(Screen));
      check(`a face it does not know opens nothing: no list is asked for, and it offers to try again (${looks.length})`,
        looks.at(-1) === 'pwUnlockReason' && asked.length === 0 && words(r).includes('pwLocked') && !!unlockBtn(r), words(r));
      r.unmount();
    }
    look = true;
    const r = await mount(h(PasswordEdit));
    check('the phone\'s lock opens it', !words(r).includes('pwLocked') && field(r, 'pwName').props.value === 'GitHub', words(r));
    const before = looks.length;
    const next = await mount(h(Passwords));
    check('…and the other screens with it, for ten minutes', looks.length === before && words(next).includes('GitHub'));
    next.unmount();
    await act(async () => { field(r, 'pwUsername').props.onChange('half-typed'); });
    await tick(599_000);
    const still = !words(r).includes('pwLocked');
    await tick(1_100);
    const cover = r.root.findAll((n) => n.props.accessibilityElementsHidden === true);
    check('after ten minutes it is covered, and hidden from a screen reader', still && words(r).includes('pwLocked') && cover.length > 0);
    await press(() => unlockBtn(r).props.onPress());
    check('…and opened again, what was typed is still there', looks.length === before + 1 && !words(r).includes('pwLocked')
      && field(r, 'pwUsername').props.value === 'half-typed');
    r.unmount();
  }

  // ── 1 · the list ──────────────────────────────────────────────────────────
  {
    stand();
    daemon();
    const r = await mount(h(Passwords));
    const w = words(r);
    const json = JSON.stringify(r.toJSON());
    check('the list asks the computer for the list and for nothing else',
      asked.length === 1 && asked[0][0] === 'vault.list', JSON.stringify(asked));
    check('every item is a row with its name and its username',
      ['GitHub', 'yakup@example.com', 'Router', 'admin', 'Mail'].every((s) => w.includes(s)), w);
    check('a shared item carries the mark with its collection; an own one does not',
      w.includes('pwShared · Home') && w.includes('pwShared · Office') && (w.match(/pwShared/g) || []).length === 2, w);
    check('no password and no notes are drawn, not even ones the daemon sent in the list',
      !json.includes(LEAK) && !json.includes(REVEALED) && !json.includes(NOTES) && !w.includes('pwPassword'), json.slice(0, 200));
    check('the items that did not decrypt are one quiet line', w.includes('pwUnreadable'), w);
    check('the page head offers Add', w.includes('pwAdd'));

    const search = r.root.findAll((n) => n.props.placeholder === 'pwSearch' && typeof n.props.onChangeText === 'function')[0];
    const rows = () => r.root.findAll((n) => n.type === ListRow).map((n) => n.props.title);
    const found = {};
    for (const q of ['git', 'ADMIN', '192.168', 'nothing-like-it']) {
      await act(async () => { search.props.onChangeText(q); });
      found[q] = rows().join(',');
    }
    check(`the search finds by name, username and address, whatever the case (${JSON.stringify(found)})`,
      found.git === 'GitHub' && found.ADMIN === 'Router' && found['192.168'] === 'Router' && found['nothing-like-it'] === ''
      && words(r).includes('pwNoMatch'));
    await act(async () => { search.props.onChangeText(''); });
    const row = r.root.findAll((n) => n.type === ListRow && n.props.title === 'GitHub')[0];
    await act(async () => { row.props.onPress(); });
    check('a row opens that item', JSON.stringify(R.nav.pushed()) === JSON.stringify([{ pathname: '/password', params: { id: 'i1' } }]),
      JSON.stringify(R.nav.pushed()));
    r.unmount();
  }

  // ── 2 · not set up, failing, offline ──────────────────────────────────────
  {
    stand({ activeHostId: 'h9' });
    daemon({ 'vault.list': fail('vault_not_set_up', 'there is no password vault on this computer') });
    let r = await mount(h(Passwords));
    check('no vault on the computer is a plain empty page, with no retry and no Add',
      words(r).includes('pwNotSetUp') && !words(r).includes('tryAgain') && !words(r).includes('pwAdd'), words(r));
    r.unmount();

    daemon({ 'vault.list': fail('vault_unreachable', 'the vault server does not answer (refused)') });
    r = await mount(h(Passwords));
    const retry = r.root.findAll((n) => n.props.label === 'tryAgain' && typeof n.props.onPress === 'function')[0];
    check('any other error says its message in plain words, from the app\'s error table, and offers to try again',
      words(r).includes('The password vault cannot be reached.') && !!retry, words(r));
    r.unmount();
    daemon({ 'vault.list': fail('vault_from_the_future', 'something new went wrong') });
    r = await mount(h(Passwords));
    check('a code the app does not know shows the daemon\'s own message', words(r).includes('something new went wrong'), words(r));
    r.unmount();
    daemon({ 'vault.list': fail('vault_unreachable', 'the vault server does not answer (refused)') });
    r = await mount(h(Passwords));
    daemon();
    await press(() => r.root.findAll((n) => n.props.label === 'tryAgain' && typeof n.props.onPress === 'function')[0].props.onPress());
    check('…and trying again draws the list', words(r).includes('GitHub'), words(r));
    r.unmount();

    stand({ activeHostId: 'h9', conn: 'offline' });
    daemon();
    r = await mount(h(Passwords));
    check('offline, the last list is shown read only: said so, no Add, and nothing asked',
      words(r).includes('GitHub') && words(r).includes('pwOfflineCopy') && !words(r).includes('pwAdd') && asked.length === 0,
      words(r));
    r.unmount();

    stand({ activeHostId: 'h8', conn: 'offline' });
    r = await mount(h(Passwords));
    check('offline with no list ever read, it says the computer is not answering',
      words(r).includes('cantConnect') && !words(r).includes('acLoading'), words(r));
    r.unmount();
  }

  // ── 3 · one item: reveal, hide, copy ──────────────────────────────────────
  {
    stand();
    daemon();
    R.params.set({ id: 'i1' });
    const r = await mount(h(Password));
    let w = words(r);
    check('an item shows its name, username and address, the password as dots, the notes not yet',
      w.includes('GitHub') && w.includes('yakup@example.com') && w.includes('https://github.com/login')
      && w.includes('••••') && !w.includes(REVEALED) && !w.includes(NOTES) && w.includes('pwNotesHidden'), w);
    check('nothing is revealed by opening it', !asked.some(([type]) => type === 'vault.reveal'));

    await press(() => button(r, 'pwShow')[0].props.onPress());
    w = words(r);
    const reveals = asked.filter(([type]) => type === 'vault.reveal');
    check('Show asks vault.reveal for this item and draws the password and the notes',
      reveals.length === 1 && reveals[0][1].id === 'i1' && w.includes(REVEALED) && w.includes(NOTES), w);
    await press(() => button(r, 'pwHide')[0].props.onPress());
    check('Hide drops them', !words(r).includes(REVEALED) && !words(r).includes(NOTES));

    await press(() => button(r, 'pwShow')[0].props.onPress());
    await tick(29_000);
    const still = words(r).includes(REVEALED);
    await tick(1_500);
    check('a shown password is hidden again after thirty seconds', still && !words(r).includes(REVEALED), words(r));

    asked = [];
    clipboard = '';
    const copies = button(r, 'pwCopy');
    await press(() => copies[1].props.onPress());
    check('Copy asks for the password and puts it on the clipboard without drawing it',
      clipboard === REVEALED && asked.some(([type]) => type === 'vault.reveal') && !words(r).includes(REVEALED)
      && words(r).includes('copied'), words(r));
    await tick(2_000);
    await press(() => button(r, 'pwCopy')[0].props.onPress());
    check('the username copies from what is on the screen, asking nothing', clipboard === 'yakup@example.com'
      && asked.filter(([type]) => type === 'vault.reveal').length === 1);
    check('an item this account may change offers Edit and Move to trash',
      button(r, 'pwEdit').length === 1 && button(r, 'pwTrash').length === 1);
    r.unmount();

    R.params.set({ id: 'i2' });
    const ro = await mount(h(Password));
    check('a read-only item offers neither', button(ro, 'pwEdit').length === 0 && button(ro, 'pwTrash').length === 0
      && words(ro).includes('pwShared · Home'));
    const opens = ro.root.findAll((n) => n.props.label === 'pwOpenAddress' && typeof n.props.onPress === 'function');
    ro.unmount();
    R.params.set({ id: 'i3' });
    const js = await mount(h(Password));
    const noOpen = js.root.findAll((n) => n.props.label === 'pwOpenAddress' && typeof n.props.onPress === 'function');
    check('an http(s) address opens; any other is text', opens.length === 1 && noOpen.length === 0
      && words(js).includes('javascript:alert(1)'));
    js.unmount();

    R.params.set({ id: 'i4' });
    asked = [];
    const hid = await mount(h(Password));
    check('an item whose password its collection hides offers no Show and no Copy for it, says so, and asks nothing',
      button(hid, 'pwShow').length === 0 && button(hid, 'pwCopy').length === 1 && words(hid).includes('errVaultHidden')
      && !words(hid).includes('••••') && !asked.some(([type]) => type === 'vault.reveal'), words(hid));
    hid.unmount();

    stand({ conn: 'offline' });
    daemon();
    R.params.set({ id: 'i1' });
    const off = await mount(h(Password));
    check('offline, an item asks nothing and offers nothing that needs the computer',
      button(off, 'pwShow').length === 0 && button(off, 'pwEdit').length === 0 && asked.length === 0
      && words(off).includes('yakup@example.com'), words(off));
    off.unmount();
  }

  // ── 4 · a new item ────────────────────────────────────────────────────────
  {
    stand();
    daemon();
    const r = await mount(h(PasswordEdit));
    await act(async () => { field(r, 'pwName').props.onChange('  Bank  '); });
    await act(async () => { field(r, 'pwUsername').props.onChange('yakup'); });
    await act(async () => { button(r, 'pwGenerate')[0].props.onPress(); });
    const made = field(r, 'pwPassword').props.value;
    check(`Generate fills in twenty characters of every kind, and shows them (${made.length})`,
      made.length === 20 && /[a-z]/.test(made) && /[A-Z]/.test(made) && /\d/.test(made) && /[^A-Za-z0-9]/.test(made)
      && field(r, 'pwPassword').props.shown === true);
    const share = r.root.findAll((n) => n.type === ListRow && n.props.title === 'pwShareWith')[0];
    await press(() => share.props.onPress());
    const menu = R.menus.last();
    const labels = (menu?.items ?? []).map((i) => i.label);
    check(`Share with offers Only me and the collections that can be written, as org / collection (${labels.join(', ')})`,
      JSON.stringify(labels) === JSON.stringify(['pwOnlyMe', 'Family / Home']));
    await act(async () => { menu.items[1].onPress(); });
    await press(() => r.root.findAll((n) => n.props.label === 'save' && typeof n.props.onPress === 'function')[0].props.onPress());
    check('saved into a collection, vault.save carries its collection_id',
      JSON.stringify(saved()) === JSON.stringify([{ name: 'Bank', username: 'yakup', password: made, collection_id: 'c1' }]),
      JSON.stringify(saved()));
    check('…and the form goes back to the page it came from, which asks for the list again as it comes back',
      R.nav.replaced().includes('/passwords'));
    r.unmount();

    stand();
    daemon();
    const own = await mount(h(PasswordEdit));
    await act(async () => { field(own, 'pwName').props.onChange('Notes app'); });
    await act(async () => { field(own, 'pwPassword').props.onChange('typed-by-hand'); });
    await press(() => own.root.findAll((n) => n.props.label === 'save' && typeof n.props.onPress === 'function')[0].props.onPress());
    check('saved for Only me, vault.save carries no collection_id',
      saved().length === 1 && !('collection_id' in saved()[0]) && saved()[0].name === 'Notes app'
      && saved()[0].password === 'typed-by-hand', JSON.stringify(saved()));
    own.unmount();

    stand();
    daemon();
    const empty = await mount(h(PasswordEdit));
    await press(() => empty.root.findAll((n) => n.props.label === 'save' && typeof n.props.onPress === 'function')[0].props.onPress());
    check('without a name nothing is sent', saved().length === 0);
    empty.unmount();
  }

  // ── 5 · a change ──────────────────────────────────────────────────────────
  {
    stand();
    daemon();
    R.params.set({ id: 'i1' });
    const r = await mount(h(PasswordEdit));
    check('the form opens filled in, the password box empty, the notes read for it',
      field(r, 'pwName').props.value === 'GitHub' && field(r, 'pwUsername').props.value === 'yakup@example.com'
      && field(r, 'pwPassword').props.value === '' && field(r, 'pwNotes')?.props.value === NOTES
      && asked.some(([type, d]) => type === 'vault.reveal' && d.id === 'i1'));
    check('…and the share is shown but cannot be changed',
      r.root.findAll((n) => n.type === ListRow && n.props.title === 'pwShareWith')[0].props.onPress === undefined);
    await act(async () => { field(r, 'pwUsername').props.onChange('yakup@work.example'); });
    await press(() => r.root.findAll((n) => n.props.label === 'save' && typeof n.props.onPress === 'function')[0].props.onPress());
    check('a change with the password box left empty sends no password, and the untouched notes not at all',
      JSON.stringify(saved()) === JSON.stringify([{ id: 'i1', username: 'yakup@work.example' }]), JSON.stringify(saved()));
    r.unmount();

    daemon({ 'vault.reveal': fail('vault_unreachable', 'down') });
    const nonotes = await mount(h(PasswordEdit));
    await act(async () => { field(nonotes, 'pwPassword').props.onChange('new-one'); });
    await press(() => nonotes.root.findAll((n) => n.props.label === 'save' && typeof n.props.onPress === 'function')[0].props.onPress());
    check('notes that could not be read are not written over; a new password is sent',
      !field(nonotes, 'pwNotes') && words(nonotes).includes('pwNotesKept')
      && JSON.stringify(saved()) === JSON.stringify([{ id: 'i1', password: 'new-one' }]), JSON.stringify(saved()));
    nonotes.unmount();

    // Renamed on another device since the list this phone holds: the form
    // opens on the old list and the new one comes in under it.
    const renamed = LIST.items.map((it) => (it.id === 'i1' ? { ...it, name: 'GitHub (work)', revised: '2026-12-02T00:00:00Z' } : it));
    daemon({ 'vault.list': { ...LIST, items: renamed } });
    const stale = await mount(h(PasswordEdit));
    await act(async () => { field(stale, 'pwUsername').props.onChange('yakup@work.example'); });
    await press(() => stale.root.findAll((n) => n.props.label === 'save' && typeof n.props.onPress === 'function')[0].props.onPress());
    check('a name changed elsewhere since the form opened is not written back',
      JSON.stringify(saved()) === JSON.stringify([{ id: 'i1', username: 'yakup@work.example' }]), JSON.stringify(saved()));
    stale.unmount();
  }

  // ── 6 · the generator's randomness ────────────────────────────────────────
  {
    // A phone: no crypto.getRandomValues, and Math.random is never the answer.
    const real = Object.getOwnPropertyDescriptor(globalThis, 'crypto');
    const mathRandom = Math.random;
    Object.defineProperty(globalThis, 'crypto', { value: undefined, configurable: true, writable: true });
    Math.random = () => { throw new Error('Math.random must not be used'); };
    uuids = 0;
    let bytes = null, made = '', err = null;
    try { bytes = V.secureBytes(40); for (let i = 0; i < 50; i++) made = V.generatePassword(); }
    catch (e) { err = e; }
    finally { Object.defineProperty(globalThis, 'crypto', real); Math.random = mathRandom; }
    check(`with no crypto.getRandomValues (a phone), the bytes come from the native UUID v4 and never Math.random (${uuids} drawn)`,
      !err && bytes.length === 40 && uuids >= 3 && made.length === 20, String(err));
    // A byte at or over 240 (three times the alphabet's 80) is thrown away.
    let draws = 0;
    const seq = [250, 0, 30, 55, 70];
    const fixed = V.generatePassword(4, (n) => { draws++; return Uint8Array.from({ length: n }, (_, i) => seq[i % seq.length]); });
    check(`a draw keeps only the bytes under the largest multiple of the alphabet's size (${fixed})`,
      fixed === 'aE3-' && draws === 1);
  }

  let failed = 0;
  for (const [name, ok, detail] of checks) {
    console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok || !detail ? '' : `\n     ${detail}`}`);
    if (!ok) failed++;
  }
  console.log(`\n${checks.length - failed}/${checks.length} password checks passed`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
