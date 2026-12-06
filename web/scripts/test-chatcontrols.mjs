#!/usr/bin/env node
/** A chat's settings live under its message box, not in its head.
 *
 *     cd web && npm test
 *
 *  The panel mounted into jsdom the way `test-chatproject.mjs` mounts it. The
 *  chat's head keeps its name and the line under it, the agent answering it,
 *  Details, the menu and (inside a product's page) the X — and nothing else.
 *  What runs the chat is one row on the line under the box, in this order:
 *  the sign-in, the model, the effort, the permission mode, the folder and the
 *  plan's ring. They are words, not chips, bypass is written in the warning
 *  colour, and each opens the editor it opened from the head. The ring's card
 *  opens upwards. The keyboard hints give their line up to the row, but what a
 *  dictation says while it runs is still written there. New chat, which has no
 *  settings under its box, keeps its hints, and the small box of a question's
 *  window draws no line under it at all.
 *
 *  Nothing is laid out here: `test-chatcontrols-ui.mjs` measures the same row
 *  in a real browser, at 1440 and 390 pixels wide.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'chatcontrols');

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
  '--outDir', '.test-build/chatcontrols', '--rootDir', '.',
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

// ── a document, with a speech engine that hears nothing ─────────────────────

const { JSDOM } = await import('jsdom');
const dom = new JSDOM('<!doctype html><html><head></head><body><div id="root"></div></body></html>', {
  url: 'http://127.0.0.1:5177/', pretendToBeVisual: true,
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
// The browser's own speech engine, as far as the panel can tell: it starts when
// asked and says so. Cloud speech is allowed, so nothing asks first.
const recognizers = [];
class Recognizer {
  constructor() { recognizers.push(this); }
  start() { setTimeout(() => this.onstart?.(), 0); }
  stop() { setTimeout(() => this.onend?.(), 0); }
  abort() { setTimeout(() => this.onend?.(), 0); }
}
w.SpeechRecognition = Recognizer;
w.localStorage.setItem('rac.cloud-speech', 'allowed');
w.localStorage.setItem('rac.dictate.engine', 'browser');
process.on('unhandledRejection', () => {});

// ── the panel ───────────────────────────────────────────────────────────────

const load = (p) => import(pathToFileURL(join(out, p)).href);
const { App } = await load('src/App.js');
const { ChatComposer } = await load('src/components/ChatComposer.js');
const { useFleet } = await load('src/lib/fleet.js');
const { FIELD_LABEL } = await load('src/lib/fields.js');
const { C, setThemeChoice } = await load('src/lib/theme.js');
const { host: fixtureHost, chat: fakeChat } = await import(pathToFileURL(join(web, 'scripts', 'panel-fixture.js')).href);

const at = Date.now() / 1000 - 60;
const host = () => ({
  ...fixtureHost(),
  chats: [
    fakeChat({ id: 'c1', updated_at: at }),
    fakeChat({ id: 'c4', title: 'Without effort', effort: null, updated_at: at - 5 }),
    fakeChat({ id: 'c5', title: 'Morning brief', agent_id: 'hermes', updated_at: at - 10 }),
  ],
  agentMarks: { hermes: { glyph: '☤', color: '#c96', label: 'Hermes' } },
});

const React = await import('react');
const { createRoot } = await import('react-dom/client');
const act = React.act ?? (await import('react-dom/test-utils')).act;
const seed = (store, patch) => { Object.assign(store.getInitialState(), patch); store.setState(patch); };

seed(useFleet, {
  hosts: { studio: host() }, order: ['studio'], focus: 'studio', ready: true, allHosts: false,
  call: async (key, type) => {
    if (type === 'divan.snapshot') throw new Error('That computer did not answer');
    if (type === 'agent.list') return { agents: [] };
    return {};
  },
});
setThemeChoice('dark');

const root = createRoot(w.document.getElementById('root'));
await act(async () => { root.render(React.createElement(App)); });

const doc = w.document;
const tick = (ms = 0) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const settle = async () => { for (let i = 0; i < 5; i++) await tick(10); };
const nav = (label) => [...(doc.querySelector('header')?.querySelectorAll('button') ?? [])]
  .find((b) => (b.textContent ?? '').trim().startsWith(label)) ?? null;
const rowOf = (id) => doc.querySelector(`.dv-chatpane [data-chat-title="${id}"]`)?.closest('button') ?? null;
const head = () => doc.querySelector('.dv-chathead:not([data-draft-head])');
const field = () => doc.querySelector('textarea[name="composer"]');
/** The chat's own box: the column the box and the line under it are drawn in. */
const composer = () => field()?.closest('.dv-composer')?.parentElement ?? null;
const row = () => composer()?.querySelector('[data-chat-controls]') ?? null;
const settings = () => [...(row()?.querySelectorAll('[data-chat-setting]') ?? [])];
const setting = (f) => row()?.querySelector(`[data-chat-setting="${f}"]`) ?? null;
const words = (el) => (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
const click = async (el) => {
  await act(async () => {
    el.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  });
};
const escape = async () => {
  await act(async () => { doc.body.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); });
};
/** The heading of the sheet that is open, if one is. */
const sheet = () => {
  // A sheet's head (`ModalHead`): its title over its subtitle, and its X.
  const close = [...doc.querySelectorAll('button[aria-label="Close"]')]
    .find((b) => b.previousElementSibling?.firstElementChild?.textContent);
  return close ? { title: close.previousElementSibling.firstElementChild.textContent, close } : null;
};

await click(nav('Chats'));
await settle();
await click(rowOf('c1'));
await settle();

// ── the head ────────────────────────────────────────────────────────────────

group('the chat’s head is its name, Details and the menu');
ok('the chat is open', location.pathname === '/chats/c1' && !!head(), location.pathname);
const headButtons = () => [...head().querySelectorAll('button')]
  .map((b) => b.getAttribute('aria-label') || words(b) || b.title);
ok('the head’s buttons are the name, Details and the menu, and nothing else',
  JSON.stringify(headButtons()) === JSON.stringify(['Webhook retry policy', 'Details', 'Chat menu']),
  JSON.stringify(headButtons()));
ok('no setting, no ring and no chip of one is left in it',
  !head().querySelector('[data-chat-setting], [data-limits-ring], .dv-chip-shrink')
    && !/claude-opus-5|projects\/quire|This computer/.test(head().textContent ?? ''),
  head().textContent);
ok('the line under the name is still there', /quire · \d+ messages?/.test(head().querySelector('.dv-chatname')?.textContent ?? ''),
  head().querySelector('.dv-chatname')?.textContent);

// ── the row under the box ───────────────────────────────────────────────────

group('under the box: one button that says the model, and the ring');
ok('one row, after the box, in the chat’s own composer',
  !!row() && !!(composer().querySelector('.dv-composer').compareDocumentPosition(row()) & w.Node.DOCUMENT_POSITION_FOLLOWING));
ok('the model button, then the ring, and nothing else',
  settings().map((el) => el.getAttribute('data-chat-setting')).join(',') === 'model,limits',
  settings().map((el) => el.getAttribute('data-chat-setting')).join(','));
ok('it says the model by its catalog name, and nothing else of the chat',
  words(setting('model')) === 'Opus 5' && !/This computer|high|default|quire/.test(words(row())),
  words(row()));
ok('it is at the right of its line', row().style.marginLeft === 'auto' && row().style.justifyContent === 'flex-end');
ok('…and gives the screen reader a name', row().getAttribute('role') === 'group' && row().getAttribute('aria-label') === 'Chat settings');
ok('it is words, not a chip: no frame, no fill of its own, lit only under the pointer',
  setting('model').classList.contains('dv-chatsetting') && setting('model').style.borderStyle === 'none' && !setting('model').style.background);
const css = readFileSync(join(web, 'src', 'styles', 'divan-app.css'), 'utf8').replace(/\s+/g, ' ');
ok('…and the stylesheet lights it the way a menu row is lit',
  /\.dv-chatsetting\{background:transparent;min-width:0\}/.test(css)
    && /\.dv-chatsetting:hover,\.dv-chatsetting:focus-visible\{background:var\(--glass-2\)\}/.test(css));
ok('the ring sits in the row bare, not in a chip’s frame',
  (() => { const b = setting('limits')?.querySelector('[data-limits-ring]'); return !!b && b.classList.contains('dv-chatsetting') && b.style.borderStyle === 'none' && !b.style.background; })());

group('a press opens everything else, above the button');
const menu = () => row()?.querySelector('[data-chat-settings-menu]') ?? null;
const item = (f) => menu()?.querySelector(`[data-chat-field="${f}"]`) ?? null;
const items = () => [...(menu()?.querySelectorAll('[data-chat-field]') ?? [])].map((el) => el.getAttribute('data-chat-field')).join(',');
ok('closed until pressed', !menu());
await click(setting('model'));
ok('open: the sign-in, the model, the effort, the mode, the folder, in that order',
  items() === 'account_id,model,effort,perm_mode,cwd', items());
ok('…over the button, since this is the foot of the window', menu()?.style.bottom === 'calc(100% + 8px)' && !menu()?.style.top);
ok('each row says its value', /Opus 5/.test(words(item('model'))) && /high/.test(words(item('effort')))
  && /default/.test(words(item('perm_mode'))) && /…\/projects\/quire/.test(words(item('cwd')))
  && /(This computer's account|account)$/.test(words(item('account_id'))),
  [...menu().querySelectorAll('[data-chat-field]')].map(words).join(' | '));
ok('the folder row says the whole path on hover', item('cwd').title === '/Users/x/projects/quire');
await escape();
ok('Escape closes it', !menu());

group('bypass is written in the warning colour');
const modeValue = () => item('perm_mode')?.lastElementChild;
await click(setting('model'));
ok('the default mode is not', modeValue().style.color === C.text && C.text !== C.warn, modeValue().style.color);
await escape();
const patchChat = async (id, patch) => {
  await act(async () => {
    useFleet.setState((s) => ({ hosts: { ...s.hosts, studio: { ...s.hosts.studio,
      chats: s.hosts.studio.chats.map((c) => (c.id === id ? { ...c, ...patch } : c)) } } }));
  });
};
await patchChat('c1', { perm_mode: 'bypass' });
await click(setting('model'));
ok('bypass is', words(modeValue()) === 'bypass' && modeValue().style.color === C.warn,
  `${words(modeValue())} · ${modeValue().style.color} vs ${C.warn}`);
await escape();
await patchChat('c1', { perm_mode: 'default' });

group('each row opens the editor it always opened');
for (const f of ['account_id', 'model', 'effort', 'perm_mode', 'cwd']) {
  await click(setting('model'));
  await click(item(f));
  await settle();
  const open = sheet();
  ok(`${f}: the ${FIELD_LABEL[f]} sheet, and the list closed`, open?.title === FIELD_LABEL[f] && !menu(), JSON.stringify(open?.title));
  if (open) { await click(open.close); await settle(); }
}
ok('…and each closed again', !sheet());

group('the ring’s card opens upwards');
const ring = () => setting('limits')?.querySelector('[data-limits-ring]');
await click(ring());
const card = () => setting('limits')?.querySelector('[data-limits-card]');
ok('a press opens it, over the ring', !!card() && card().style.bottom === 'calc(100% + 8px)' && !card().style.top,
  card() && `${card().style.top} / ${card().style.bottom}`);
ok('…with the plan’s windows in it', /Usage limits/.test(card()?.textContent ?? ''), card()?.textContent);
await escape();
ok('Escape closes it', !card());

group('a chat an agent answers keeps the agent’s chip in its head');
await click(rowOf('c5'));
await settle();
ok('the name, the agent, Details and the menu',
  JSON.stringify(headButtons()) === JSON.stringify(['Morning brief', '☤Hermes', 'Details', 'Chat menu'])
    && !head().querySelector('[data-chat-setting], [data-limits-ring]'),
  JSON.stringify(headButtons()));
ok('…and its settings are under its box like any chat’s',
  settings().map((el) => el.getAttribute('data-chat-setting')).join(',') === 'model,limits');

group('a chat with no effort has no effort to show');
await click(rowOf('c4'));
await settle();
await click(setting('model'));
ok('the list skips it, and keeps the order of the rest', items() === 'account_id,model,perm_mode,cwd', items());
await escape();
await click(rowOf('c1'));
await settle();

// ── the hints and the dictation ─────────────────────────────────────────────

group('the keyboard hints give their line up; a dictation still says so there');
const foot = () => composer()?.querySelector('[data-composer-foot]');
ok('no hints under the chat’s box', !composer().querySelector('[data-composer-hints]')
  && !/newline|command palette|⏎ send/.test(foot()?.textContent ?? ''), foot()?.textContent);
const mic = () => composer().querySelector('button[aria-label="Dictate"], button[aria-label="Stop dictating"]');
ok('the microphone is there to press', !!mic(), [...composer().querySelectorAll('button')].map((b) => b.getAttribute('aria-label')).join(','));
await click(mic());
await settle();
const recording = () => foot()?.querySelector('[data-composer-recording]');
ok('dictating: the line says it is recording, and for how long', /^recording 0:0\d/.test(words(recording())), words(foot()));
ok('…with how to stop and how to throw it away beside it',
  /⏎ or ⌥Space to stop/.test(foot()?.textContent ?? '') && /esc discards/.test(foot()?.textContent ?? ''));
ok('…at the left of the same line as the settings, which stay',
  foot()?.firstElementChild?.contains(recording()) && foot()?.lastElementChild === row() && settings().length === 2);
await click(mic());
await settle();
ok('stopped: the settings have the line again, with no hints back', !recording()
  && !composer().querySelector("[data-composer-hints]") && settings().length === 2, foot()?.textContent);
ok('the speech engine was the one asked', recognizers.length >= 1, String(recognizers.length));

group('New chat has its one model button under its box too');
await click(nav('Chats'));
await settle();
const fresh = [...doc.querySelectorAll('button')].find((b) => /^New chat/.test(words(b)));
await click(fresh);
await settle();
ok('the box of a chat not made yet', !!doc.querySelector('[data-first-word]') && !!field(), location.pathname);
ok('…with the model button under it and the hints gone, as in a chat',
  !/⇧⏎ newline/.test(composer()?.textContent ?? '') && settings().map((el) => el.getAttribute('data-chat-setting')).join(',') === 'model',
  composer()?.textContent);

// ── the small box ───────────────────────────────────────────────────────────

group('the small box of a question’s window draws no line under it');
const small = doc.createElement('div');
doc.body.appendChild(small);
const smallRoot = createRoot(small);
await act(async () => {
  smallRoot.render(React.createElement(ChatComposer, {
    chat: fakeChat({ id: 'c3' }), hostKey: 'studio', busy: false, sending: false, compact: true,
    onSend: async () => {}, onInterrupt: () => {},
    controls: React.createElement('span', { 'data-would-be': '' }, 'claude-opus-5'),
  }));
});
ok('compact, nothing under the box: no hints, and no settings even when handed some',
  !!small.querySelector('textarea') && !small.querySelector('[data-composer-foot], [data-chat-controls], [data-would-be]')
    && !/newline/.test(small.textContent ?? ''), small.innerHTML.slice(0, 200));
const panel = readFileSync(join(web, 'src', 'components', 'ChatPanel.tsx'), 'utf8');
const box = panel.slice(panel.indexOf('<ChatComposer'), panel.indexOf('/>', panel.indexOf('<ChatComposer')));
ok('…and the question’s window hands its box none', !!box && !/controls/.test(box), box);
await act(async () => { smallRoot.unmount(); });

await act(async () => { root.unmount(); });
console.log(failures ? `\n${failures} failed` : '\nall good');
process.exit(failures ? 1 : 0);
