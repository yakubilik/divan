#!/usr/bin/env node
/** The QR code that puts a computer on a phone (components/PhonePair.tsx).
 *
 *     cd web && npm test
 *
 *  A pairing code is good once and for ten minutes, so the dialog must never
 *  hold one for long: it asks for the next a minute before the last runs out,
 *  on its own clock; a refused ask is tried again ten seconds later, then twice
 *  as long each time (no way to the door yet among them: the network may come),
 *  except a refusal that asking again cannot change (the door is off, the
 *  computer does not know the request), which is said once and left; a
 *  `phone.paired` from its
 *  computer (and from no other) turns it into "connected" and closes it; and
 *  closing it stops the asking. The chat message a computer leaves to say how
 *  (origin `pair_phone`) carries the button that opens it, and no other
 *  message does. The long waits are held here and let go by hand, so nothing
 *  waits ten minutes.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { JSDOM } from 'jsdom';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(web, '.test-build', 'phone-pair');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
execFileSync(join(web, 'node_modules/.bin/tsc'), [
  'src/components/PhonePair.tsx', 'src/components/Timeline.tsx', 'src/lib/timeline.ts', 'src/vite-env.d.ts',
  '--outDir', out, '--rootDir', '.', '--target', 'ES2022', '--module', 'ESNext',
  '--moduleResolution', 'bundler', '--jsx', 'react-jsx', '--strict', '--skipLibCheck',
], { cwd: web, stdio: 'inherit' });
for (const f of readdirSync(out, { recursive: true, withFileTypes: true })) {
  if (!f.name.endsWith('.js')) continue;
  const path = join(f.parentPath ?? f.path, f.name);
  writeFileSync(path, readFileSync(path, 'utf8').replace(/(from\s+['"])(\.[^'"]*?)(['"])/g,
    (m, a, spec, z) => (spec.endsWith('.js') ? m : `${a}${spec}.js${z}`)));
}
mkdirSync(join(out, 'src', 'assets'), { recursive: true });
for (const f of readdirSync(join(web, 'src', 'assets'))) {
  if (f.endsWith('.png')) writeFileSync(join(out, 'src', 'assets', `${f}.js`), `export default ${JSON.stringify(`/assets/${f}`)};\n`);
}

const dom = new JSDOM('<div id="root"></div>', { url: 'http://127.0.0.1:5177/', pretendToBeVisual: true });
for (const name of Object.getOwnPropertyNames(dom.window)) {
  if (name in globalThis) continue;
  try { globalThis[name] = dom.window[name]; } catch { /* not ours */ }
}
for (const name of ['window', 'document', 'location', 'history', 'localStorage', 'sessionStorage',
                    'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame']) {
  try { globalThis[name] = dom.window[name]; } catch { /* as above */ }
}
try { Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true }); } catch { /* fine */ }
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const load = (p) => import(pathToFileURL(join(out, p)).href);
const { createElement: h, act } = await import('react');
const { createRoot } = await import('react-dom/client');
const { PhonePairDialog, RENEW_EARLY_S, RETRY_S, RETRY_MAX_S, DONE_MS } = await load('src/components/PhonePair.js');
const { Timeline } = await load('src/components/Timeline.js');
const { apply } = await load('src/lib/timeline.js');
const { useFleet, clientFor, hostKey } = await load('src/lib/fleet.js');
const { RacClient } = await load('src/lib/ws.js');

// Waits of a second or more are the dialog's own: held, to be let go by hand.
const held = [];
const realSet = globalThis.setTimeout;
const realClear = globalThis.clearTimeout;
globalThis.setTimeout = (fn, ms = 0, ...a) => (ms >= 1000 ? held.push({ fn, ms, gone: false }) : realSet(fn, ms, ...a));
globalThis.clearTimeout = (id) => (typeof id === 'number' ? held[id - 1] && (held[id - 1].gone = true) : realClear(id));
const waiting = () => held.filter((t) => !t.gone);
const fire = async (ms) => {
  const t = waiting().find((x) => x.ms === ms);
  assert.ok(t, `a wait of ${ms} ms is held (held: ${waiting().map((x) => x.ms)})`);
  t.gone = true;
  await act(async () => { t.fn(); });
  await settle();
};
const settle = () => act(async () => { for (let i = 0; i < 4; i++) await new Promise((r) => realSet(r, 2)); });

RacClient.prototype.connect = function () {};
const cfg = { host: '127.0.0.1', port: 8790, token: 't', name: 'studio' };
const other = { host: '127.0.0.1', port: 8791, token: 't', name: 'mini' };
useFleet.getState().addHost(cfg);
useFleet.getState().addHost(other);
const KEY = hostKey(cfg);
const tell = async (key, event) => {
  await act(async () => {
    clientFor(key).handle(JSON.stringify({ type: 'event', event, chat_id: null, seq: null, ts: 1, data: {} }));
  });
  await settle();
};

/** What `pair.phone` does next: a code, or a refusal with this code. */
const answers = [];
const asked = [];
useFleet.setState({
  call: async (key, type) => {
    asked.push({ key, type });
    const next = answers.shift() ?? { svg: 'last' };
    if (next.old) throw new Error('unknown type: pair.phone');
    if (next.refuse) throw Object.assign(new Error('no'), { code: next.refuse });
    return { link: 'divan://link?v=2', svg: `<svg>${next.svg}</svg>`, expires_in: 600, expires_at: 0 };
  },
});

const root = createRoot(document.getElementById('root'));
const shown = () => document.querySelector('[data-phone-pair]')?.getAttribute('data-phone-pair');
const qr = () => decodeURIComponent(document.querySelector('[data-phone-qr]')?.getAttribute('src') ?? '');
const words = () => document.querySelector('[data-phone-pair]')?.textContent ?? '';
const RENEW = (600 - RENEW_EARLY_S) * 1000;

let closed = 0;
answers.push({ svg: 'one' }, { svg: 'two' }, { refuse: 'offline' }, { refuse: 'offline' }, { refuse: 'offline' },
  { svg: 'three' });
await act(async () => root.render(h(PhonePairDialog, { hostKey: KEY, onClose: () => { closed++; } })));
await settle();
assert.equal(shown(), 'code');
assert.ok(qr().startsWith('data:image/svg+xml') && qr().endsWith('<svg>one</svg>'), 'the code is drawn as an image of the SVG');
assert.ok(!document.querySelector('[data-phone-pair] svg'), 'never as markup in the page');
assert.deepEqual(asked.map((a) => [a.key, a.type]), [[KEY, 'pair.phone']], 'asked of its own computer');
assert.match(words(), /App Store/);
assert.equal(document.querySelector('[data-phone-pair] a')?.getAttribute('href'), 'https://apps.apple.com/app/id6815430115');

await fire(RENEW);
assert.ok(qr().endsWith('<svg>two</svg>'), 'a new code a minute before the last one runs out');
await fire(RENEW);
assert.equal(shown(), 'failed', 'a refused ask is said');
assert.match(words(), /trying again/);
await fire(RETRY_S * 1000);
assert.equal(shown(), 'failed', 'asked again ten seconds later, and refused again');
await fire(RETRY_S * 2000);
await fire(RETRY_S * 4000);
assert.ok(qr().endsWith('<svg>three</svg>'), 'each wait twice the last, until it is answered');
assert.equal(asked.length, 6);
assert.ok(waiting().some((t) => t.ms === RENEW), 'and then it goes on renewing');
assert.ok(RETRY_MAX_S * 1000 >= RETRY_S * 4000 && RETRY_MAX_S <= 600, 'the wait has a ceiling');

await tell(hostKey(other), 'phone.paired');
assert.equal(shown(), 'code', 'a phone paired with another computer is not this one');
await tell(KEY, 'phone.paired');
assert.equal(shown(), 'done');
assert.match(words(), /connected/);
assert.equal(closed, 0);
assert.ok(!waiting().some((t) => t.ms === RENEW), 'no new code once a phone paired');
await fire(DONE_MS);
assert.equal(closed, 1, 'and it closes by itself');

// Closing it stops the asking.
await act(async () => root.render(h('div')));
await settle();
assert.equal(waiting().length, 0, 'nothing is left waiting once it is closed');

// No way to the door yet is asked again, as the network may come.
answers.length = 0;
asked.length = 0;
answers.push({ refuse: 'link_unreachable' }, { svg: 'networked' });
await act(async () => root.render(h(PhonePairDialog, { hostKey: KEY, onClose: () => {} })));
await settle();
assert.equal(shown(), 'failed', 'no way to the door yet is said, and asked again');
await fire(RETRY_S * 1000);
assert.ok(qr().endsWith('<svg>networked</svg>'));
await act(async () => root.render(h('div')));

// A door that is off, or a computer from before the request: said once, not
// asked again.
for (const [why, answer] of [['off', { refuse: 'link_off' }], ['an older computer', { old: true }]]) {
  answers.length = 0;
  asked.length = 0;
  answers.push(answer);
  await act(async () => root.render(h(PhonePairDialog, { hostKey: KEY, onClose: () => {} })));
  await settle();
  assert.equal(shown(), 'off', why);
  assert.match(words(), /off on this computer/);
  assert.equal(waiting().length, 0, `nothing more is asked: ${why}`);
  assert.equal(asked.length, 1);
  await act(async () => root.render(h('div')));
}

// The chat a computer opens to say how: its message carries the button.
let seq = 0;
const items = [
  { event: 'message.assistant', data: { segment: 1000000, text: '1. Download it.', origin: { kind: 'pair_phone' } } },
  { event: 'message.assistant', data: { segment: 1000001, text: 'A report.', origin: { kind: 'routine', title: 'x' } } },
].reduce((list, e) => apply(list, { seq: ++seq, ts: 1000 + seq, chat_id: 'c1', ...e }), []);
await act(async () => root.render(h(Timeline, { items, hostKey: KEY, onRespond: () => {} })));
const buttons = document.querySelectorAll('[data-phone-pair-open]');
assert.equal(buttons.length, 1, 'one button, under the one message with that origin');
assert.equal(buttons[0].textContent, 'Show QR code');
answers.push({ svg: 'from the chat' });
await act(async () => { buttons[0].click(); });
await settle();
assert.ok(qr().endsWith('<svg>from the chat</svg>'), 'the button opens the code of the chat\'s computer');

await act(async () => root.unmount());
console.log('phone pairing dialog: ok');
process.exit(0);
