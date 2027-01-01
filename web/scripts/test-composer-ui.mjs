#!/usr/bin/env node
/** A chat's own box, typed into in a real browser, and the keys that are the
 *  browser's rather than the panel's.
 *
 *     CHROME=/path/to/chrome node scripts/test-composer-ui.mjs
 *
 *  jsdom has no layout, so it cannot say where one line of text sits between
 *  the two discs, or whether a long message grows the box and then scrolls. And
 *  a key dispatched from a script is not the key a person presses: these go in
 *  through the browser's own input pipeline (`Input.dispatchKeyEvent`), and what
 *  is read back is whether the page cancelled them.
 *
 *  The + at the box's left is a menu (`components/PlusMenu.tsx`), and what it
 *  promises is all about layout, motion and the real file dialog, so it is
 *  checked here too: one check for each thing the menu was asked to do.
 *
 *  So is what the box draws around a send and a dictation
 *  (`components/SendButton.tsx`, `components/Voice.tsx`): the send disc lit
 *  only when there is something to send, and while a dictation runs a
 *  waveform under the words that follows the voice, and a glow.
 *
 *  With USTABASI_SHOTS set it leaves `chat-composer.png`,
 *  `chat-composer-multiline.png`, `chat-composer-narrow.png`,
 *  `chat-window-composer.png`, the menu open in `chat-plus-menu.png`,
 *  `chat-plus-menu-light.png` and `chat-window-plus-menu.png`, the send disc
 *  lit in `chat-composer-send-dark.png` and `chat-composer-send-light.png`,
 *  a dictation in `chat-composer-dictating.png` and `composer-dictating.png`,
 *  and the box holding only what was typed while a send was on its way in
 *  `chat-composer-after-send.png` there.
 *
 *  And what the box keeps of keys pressed between Enter and the computer's
 *  acknowledgement of the send (`lib/drafts.ts`, `unsent`).
 */
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch, web } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('composer');
const shots = process.env.USTABASI_SHOTS;

const FIELD = `document.querySelector('textarea[name="composer"]')`;
const CTRL = 2;
const META = 4;

/** Where the box, its one line and its discs are. `line` is the text's own
 *  line box: the field's top, its padding, and one line-height under that. */
const measure = () => b.evaluate(`
  const el = ${FIELD};
  if (!el) return null;
  const cs = getComputedStyle(el);
  const r = el.getBoundingClientRect();
  const lh = parseFloat(cs.lineHeight);
  const top = r.top + parseFloat(cs.paddingTop);
  const box = el.parentElement.getBoundingClientRect();
  const discs = [...el.parentElement.querySelectorAll('button')].map((x) => {
    const d = x.getBoundingClientRect();
    return { label: x.getAttribute('aria-label') || x.title, left: d.left, right: d.right, top: d.top, bottom: d.bottom,
             mid: (d.top + d.bottom) / 2 };
  });
  return { value: el.value, left: r.left, right: r.right, top: r.top, bottom: r.bottom, height: r.height,
           line: (top + top + lh) / 2, lineHeight: lh, client: el.clientHeight, scroll: el.scrollHeight,
           scrollTop: el.scrollTop, box: { top: box.top, bottom: box.bottom, mid: (box.top + box.bottom) / 2,
           left: box.left, right: box.right }, discs, vw: innerWidth };`);

const focus = () => b.evaluate(`${FIELD}.focus(); return document.activeElement === ${FIELD};`);
const typeIn = async (text) => {
  await b.page('Input.insertText', { text });
  await new Promise((r) => setTimeout(r, 200));
};
/** One real key, down and up. */
const key = async (k, { modifiers = 0, code, vk, text } = {}) => {
  const base = { key: k, code: code ?? `Key${k.toUpperCase()}`, modifiers,
                 windowsVirtualKeyCode: vk ?? k.toUpperCase().charCodeAt(0) };
  await b.page('Input.dispatchKeyEvent', { type: text ? 'keyDown' : 'rawKeyDown', ...base, ...(text ? { text } : {}) });
  await b.page('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
  await new Promise((r) => setTimeout(r, 250));
};
const digit = (n, modifiers) => key(String(n), { modifiers, code: `Digit${n}`, vk: 48 + n });
/** Every keydown the page saw, and whether anything on it cancelled the
 *  browser's own answer — read a tick later, after every listener has run. */
const watch = () => b.evaluate(`
  window.__keys = [];
  if (!window.__watching) {
    window.__watching = true;
    window.addEventListener('keydown', (e) => {
      const seen = { key: e.key, ctrl: e.ctrlKey, meta: e.metaKey, trusted: e.isTrusted };
      window.__keys.push(seen);
      setTimeout(() => { seen.prevented = e.defaultPrevented; }, 0);
    }, true);
  }`);
const keys = () => b.evaluate('return window.__keys;');
const where = () => b.evaluate('return location.pathname + location.search;');
/** The Dashboard's chat window for c3, opened from its tab in the dock. */
const openWindow = () => b.evaluate(`
  if (!${FIELD}) document.querySelector('[data-asking-tab="chat:studio:c3"]')?.firstElementChild?.click();
  for (let i = 0; i < 40 && !${FIELD}; i++) await new Promise((r) => setTimeout(r, 100));
  await new Promise((r) => setTimeout(r, 400));`);
const asked = () => b.evaluate('return window.__asked.map((a) => ({ type: a.type, data: a.data }));');

/** The single line sits on the discs' centre and in the middle of the box. */
function centred(m) {
  const off = Math.max(...m.discs.map((d) => Math.abs(d.mid - m.line)), Math.abs(m.box.mid - m.line));
  return { off, good: off <= 1 };
}
/** The field ends before the first disc after it starts, and every disc is
 *  inside the box and the window. */
function clear(m) {
  const after = m.discs.filter((d) => d.left >= m.left);
  const before = m.discs.filter((d) => d.left < m.left);
  return after.every((d) => d.left >= m.right - 0.5) && before.every((d) => d.right <= m.left + 0.5)
    && m.discs.every((d) => d.top >= m.box.top && d.bottom <= m.box.bottom + 0.5 && d.right <= m.vw)
    && m.box.right <= m.vw;
}

try {
  // The chat screen's box, and the same box one size down in the window a chat
  // opens in on the Dashboard — which is opened here from its tab in the dock.
  for (const [name, width, mobile, small] of [['standard', 1440, false, false], ['narrow', 390, true, false],
                                               ['window', 1440, false, true], ['window-narrow', 390, true, true]]) {
    console.log(`── ${small ? 'the chat window\'s box' : 'the chat\'s box'} at ${width}`);
    const tallest = small ? 120 : 200;
    await b.size(width, mobile);
    await b.cold(small ? '/' : '/chats/c1');
    if (small) await openWindow();
    const empty = await measure();
    ok('the box is on the page with its discs', !!empty && empty.discs.length >= 2, JSON.stringify(empty));
    if (!empty) continue;
    ok('…and its placeholder line is level with them', centred(empty).good, `off by ${centred(empty).off}px`);

    await focus();
    await typeIn('Ship the beta tonight');
    const one = await measure();
    ok('one typed line sits on the centre of the discs and of the box',
      one.value === 'Ship the beta tonight' && centred(one).good && one.client === one.scroll,
      `off by ${centred(one).off}px · ${JSON.stringify({ line: one.line, box: one.box.mid, discs: one.discs.map((d) => d.mid) })}`);
    ok('…and does not run under a control', clear(one), JSON.stringify(one));
    if (shots && name !== 'window-narrow') {
      await b.shot(join(shots, { standard: 'chat-composer.png', narrow: 'chat-composer-narrow.png',
                                 window: 'chat-window-composer.png' }[name]), width, mobile);
    }

    await b.evaluate(`${FIELD}.select();`);
    await typeIn('one\ntwo\nthree');
    const three = await measure();
    ok('three lines make the box three lines tall, with nothing to scroll',
      Math.abs(three.height - one.height - 2 * one.lineHeight) <= 1 && three.scroll <= three.client + 1,
      `${one.height} → ${three.height} · ${three.scroll}/${three.client}`);
    ok('…the discs stay at its foot and the text clear of them',
      clear(three) && three.discs.every((d) => Math.abs(d.bottom - three.bottom) <= 1),
      JSON.stringify(three));
    if (shots && name === 'standard') await b.shot(join(shots, 'chat-composer-multiline.png'), width, mobile);

    await b.evaluate(`${FIELD}.select();`);
    await typeIn(Array.from({ length: 40 }, (_, i) => `line ${i + 1}`).join('\n'));
    const many = await measure();
    ok('forty lines stop the box at its tallest and scroll inside it',
      many.height === tallest && many.scroll > many.client + 100 && clear(many),
      `${many.height} · ${many.scroll}/${many.client}`);
    const scrolled = await b.evaluate(`${FIELD}.scrollTop = 0; ${FIELD}.scrollTop = 120; return ${FIELD}.scrollTop;`);
    ok('…and it does scroll', scrolled === 120, String(scrolled));

    await b.evaluate(`${FIELD}.select();`);
    await typeIn(`Ship it from ${name}`);
    await focus();
    await key('Enter', { code: 'Enter', vk: 13, text: '\r' });
    const said = (await asked()).filter((a) => a.type === 'chat.send' && a.data?.text === `Ship it from ${name}`).pop();
    const after = await measure();
    ok('Enter sends what was typed, and the box is one centred line again',
      said?.data?.text === `Ship it from ${name}` && after.value === '' && after.height === empty.height
      && centred(after).good, `${JSON.stringify(said?.data)} · ${after.value} · ${after.height}`);
  }

  console.log('── the keys that are the browser\'s');
  await b.size(1440, false);
  for (const from of ['the box', 'the page']) {
    await b.cold('/chats/c1');
    await watch();
    if (from === 'the box') { await focus(); await typeIn('half a thought'); }
    else await b.evaluate(`document.activeElement?.blur(); document.body.focus();`);
    const start = await where();
    for (const mod of [CTRL, META]) for (let n = 0; n <= 9; n++) await digit(n, mod);
    const seen = await keys();
    const at = await where();
    const value = await b.evaluate(`return ${FIELD}?.value ?? null;`);
    ok(`from ${from}, Ctrl and ⌘ with 0–9 reach the page as real keys`,
      seen.length === 20 && seen.every((k) => k.trusted && (k.ctrl || k.meta)), JSON.stringify(seen.slice(0, 3)));
    ok('…none of them is cancelled, so the browser still switches its tab',
      seen.every((k) => k.prevented === false), JSON.stringify(seen.filter((k) => k.prevented !== false)));
    ok('…and none of them moves the panel or the words in the box',
      at === start && value === (from === 'the box' ? 'half a thought' : ''), `${start} → ${at} · ${value}`);
  }

  console.log('── the keys that are still the panel\'s');
  await b.cold('/chats/c1');
  await watch();
  await focus();
  await typeIn('still typing');
  await key('k', { modifiers: CTRL });
  const palette = await b.evaluate(`return !!document.querySelector('input[placeholder^="folder, chat, command"]');`);
  const taken = (await keys()).pop();
  ok('Ctrl K still opens the palette over a focused box', palette && taken?.prevented === true,
    JSON.stringify({ palette, taken }));
  await key('k', { modifiers: CTRL });
  await key(',', { modifiers: META, code: 'Comma', vk: 188 });
  // With several computers paired, Settings is the one this chat is on.
  ok('⌘, still opens Settings', /^\/machine\/(on\/studio\/)?settings$/.test(await where()), await where());
  await b.cold('/chats/c1');
  await key('f', { modifiers: META });
  ok('⌘F still puts the cursor in the chat search',
    await b.evaluate(`return document.activeElement?.name === 'chat-search';`));
  await focus();
  await key('a', { text: 'a' });
  await key('1', { code: 'Digit1', vk: 49, text: '1' });
  ok('a letter and a bare digit are typed into the box',
    (await b.evaluate(`return ${FIELD}.value;`)) === 'a1', await b.evaluate(`return ${FIELD}.value;`));
  // ── the + menu ─────────────────────────────────────────────────────────────
  // Pressed with the browser's own mouse, so that what the page sees is a
  // person's press: a file dialog opens for nothing less.
  const press = async ({ x, y }) => {
    await b.page('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
    await b.page('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  };
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  /** Long enough for the slowest move: 560 ms out, after a 45 ms stagger. */
  const SETTLE = 900;
  const WINDOW = `${FIELD}.closest('section[data-panel]')`;
  /** The menu as it is drawn in `scope`: the +, each droplet's place and
   *  whether a press there lands on it, and the liquid under them. */
  const menu = (scope = 'document') => b.evaluate(`
    const root = ${scope}.querySelector('[data-plus-menu]');
    const plus = root.querySelector('[data-plus-menu-toggle]');
    const rect = (el) => { const r = el.getBoundingClientRect();
      return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2 }; };
    const m = new DOMMatrix(getComputedStyle(root.querySelector('.dv-plus-menu-plus')).transform);
    const items = [...root.querySelectorAll('[data-plus-menu-item]')].map((el) => {
      const r = rect(el);
      const hit = document.elementFromPoint(r.x, r.y);
      return { key: el.dataset.plusMenuItem, label: el.getAttribute('aria-label'), disabled: el.disabled,
               hidden: el.getAttribute('aria-hidden') === 'true', pressable: !!hit && el.contains(hit),
               face: getComputedStyle(el).backgroundColor, ...r };
    });
    const liquid = root.querySelector('svg[data-gooey-svg] g[filter]');
    const filter = document.getElementById(liquid?.getAttribute('filter')?.match(/#([^)]+)/)?.[1] ?? '');
    return { state: root.dataset.plusMenu, expanded: plus.getAttribute('aria-expanded'), label: plus.getAttribute('aria-label'),
             turn: Math.round(Math.atan2(m.b, m.a) * 180 / Math.PI), plus: rect(plus),
             focused: document.activeElement === plus, items, blobs: liquid ? liquid.children.length : 0,
             goo: !!filter?.querySelector('feGaussianBlur') && !!filter?.querySelector('feColorMatrix') };`);
  /** Presses the + from the page and follows the Photo droplet frame by frame:
   *  every distinct place it was drawn at, in order. */
  const follow = (ms = SETTLE) => b.evaluate(`
    const root = document.querySelector('[data-plus-menu]');
    const sat = root.querySelector('[data-plus-menu-item="photo"]');
    const at = () => { const r = sat.getBoundingClientRect(); return Math.round(r.left) + ',' + Math.round(r.top); };
    const seen = [at()];
    root.querySelector('[data-plus-menu-toggle]').click();
    for (const t0 = performance.now(); performance.now() - t0 < ${ms};) {
      await new Promise((r) => requestAnimationFrame(r));
      if (at() !== seen[seen.length - 1]) seen.push(at());
    }
    return { seen, state: root.dataset.plusMenu,
             icon: getComputedStyle(sat.querySelector('.dv-plus-menu-icon')).transitionDuration,
             glyph: getComputedStyle(root.querySelector('.dv-plus-menu-plus')).transitionDuration };`);
  /** Every element of the page outside the menu, where layout put it and how
   *  far it is scrolled: what opening and closing the menu must leave alone. */
  const layout = () => b.evaluate(`
    return [...document.querySelectorAll('#root *')]
      .filter((el) => el instanceof HTMLElement && !el.closest('[data-plus-menu]'))
      .map((el) => [el.tagName + (el.getAttribute('aria-label') ? '[' + el.getAttribute('aria-label') + ']' : '')
                      + (el.getAttribute('name') ? '[name=' + el.getAttribute('name') + ']' : ''),
                    [el.offsetLeft, el.offsetTop, el.offsetWidth, el.offsetHeight, el.scrollTop, el.scrollLeft].join(',')]);`);
  const moved = (was, now) => (was.length !== now.length ? [`${was.length} elements became ${now.length}`]
    : was.flatMap(([name, at], i) => (at === now[i][1] ? [] : [`${name}: ${at} → ${now[i][1]}`])));
  /** Closed: every droplet back under the +, put away. */
  const home = (m) => m.state === 'closed' && m.expanded === 'false' && m.turn === 0
    && m.items.every((d) => Math.abs(d.x - m.plus.x) < 0.5 && Math.abs(d.y - m.plus.y) < 0.5 && d.disabled && d.hidden);
  /** Open: every droplet clear of the + and pressable where it is drawn. */
  const out = (m) => m.state === 'open' && m.expanded === 'true' && m.turn === 45
    && m.items.map((d) => d.label).join() === 'Attach file,Photo,Secret'
    && m.items.every((d) => !d.disabled && !d.hidden && d.pressable
      && Math.hypot(d.x - m.plus.x, d.y - m.plus.y) >= 1.2 * (m.plus.right - m.plus.left));
  const shifts = [];

  console.log('── the + menu: two droplets split off the +, and merge back');
  await b.size(1440, false);
  await b.cold('/chats/c1');
  const shut = await menu();
  const before = await layout();
  const opening = await follow();
  const opened = await menu();
  shifts.push(...moved(before, await layout()).map((m) => `chat, open: ${m}`));
  await press(opened.plus);
  await wait(SETTLE);
  const second = await menu();
  shifts.push(...moved(before, await layout()).map((m) => `chat, closed: ${m}`));
  await press(opened.plus);
  await wait(SETTLE);
  await key('Tab', { code: 'Tab', vk: 9 });
  const tabbed = await b.evaluate('return document.activeElement?.dataset?.plusMenuItem ?? null;');
  await key('Escape', { code: 'Escape', vk: 27 });
  await wait(SETTLE);
  const escaped = await menu();
  await press(opened.plus);
  await wait(SETTLE);
  await press(await b.evaluate(`const r = ${FIELD}.parentElement.getBoundingClientRect();
    return { x: r.right - 24, y: r.top - 40 };`));
  await wait(SETTLE);
  const elsewhere = await menu();
  ok('1 · pressing + splits Attach file, Photo and Secret off it as liquid droplets; a second press, Esc or a press elsewhere merges them back',
    home(shut) && out(opened) && opening.seen.length > 4
    && opened.blobs === 4 && opened.goo && opened.items.every((d) => d.face === 'rgba(0, 0, 0, 0)')
    && home(second) && tabbed === 'file' && home(escaped) && escaped.focused && home(elsewhere),
    JSON.stringify({ shut, opened, frames: opening.seen.length, second, tabbed, escaped, elsewhere }));

  console.log('── what each droplet opens');
  await b.cold('/chats/new');
  await b.page('Page.setInterceptFileChooserDialog', { enabled: true });
  writeFileSync(join(b.build, 'notes.txt'), 'ship the beta tonight\n');
  const picks = [];
  for (const [which, file] of [['file', join(b.build, 'notes.txt')], ['photo', join(web, 'public', 'favicon-32.png')]]) {
    await press((await menu()).plus);
    await wait(SETTLE);
    const chooser = b.next('Page.fileChooserOpened');
    await press((await menu()).items.find((d) => d.key === which));
    const dialog = await chooser;
    let input = null;
    if (dialog) {
      const { object } = await b.page('DOM.resolveNode', { backendNodeId: dialog.backendNodeId });
      input = (await b.page('Runtime.callFunctionOn', { objectId: object.objectId, returnByValue: true,
        functionDeclaration: 'function () { return { name: this.name, accept: this.accept }; }' })).result.value;
      await b.page('DOM.setFileInputFiles', { files: [file], backendNodeId: dialog.backendNodeId });
    }
    await wait(SETTLE);
    picks.push({ which, mode: dialog?.mode ?? null, input, after: (await menu()).state });
  }
  await b.page('Page.setInterceptFileChooserDialog', { enabled: false });
  // The New chat box holds what is attached in the browser until the chat
  // exists: the tray is where addFiles puts it.
  const tray = await b.evaluate(`
    return [...document.querySelectorAll('[data-first-word] button[title="Remove"]')]
      .map((x) => ({ text: x.parentElement.textContent, picture: !!x.parentElement.querySelector('img') }));`);
  ok('2 · Attach file opens the box\'s file picker and Photo one for images only; what either picks lands in the tray',
    picks[0].input?.name === 'attachments' && picks[0].input.accept === '' && picks[0].mode === 'selectMultiple'
    && picks[1].input?.name === 'photos' && picks[1].input.accept === 'image/*' && picks[1].mode === 'selectMultiple'
    && picks.every((p) => p.after === 'closed')
    && tray.length === 2 && tray[0].text.includes('notes.txt') && !tray[0].picture && tray[1].picture,
    JSON.stringify({ picks, tray }));

  // Secret droplet opens the masked dialog, and `/secret <label>` + Enter does too.
  await press((await menu()).plus);
  await wait(SETTLE);
  await press((await menu()).items.find((d) => d.key === 'secret'));
  const modalFromPlus = await b.evaluate(`
    const m = document.querySelector('[data-secret-modal]');
    const input = m?.querySelector('input[name="secret-value"]');
    return { open: !!m, type: input?.type ?? null };`);
  await key('Escape', { code: 'Escape', vk: 27 });
  await b.evaluate(`${FIELD}.focus();`);
  await b.page('Input.insertText', { text: '/secret GitHub' });
  const slashPill = await b.evaluate(`return !!document.querySelector('[data-secret-slash]');`);
  await key('Enter', { code: 'Enter', vk: 13 });
  const modalFromSlash = await b.evaluate(`
    const m = document.querySelector('[data-secret-modal]');
    const label = m?.querySelector('input[name="secret-label"]')?.value ?? null;
    const type = m?.querySelector('input[name="secret-value"]')?.type ?? null;
    const field = ${FIELD}.value;
    return { open: !!m, label, type, field };`);
  await key('Escape', { code: 'Escape', vk: 27 });
  ok('2b · Secret droplet and /secret <label> open the masked password dialog without leaving the slash command in the box',
    modalFromPlus.open && modalFromPlus.type === 'password'
    && slashPill && modalFromSlash.open && modalFromSlash.label === 'GitHub'
    && modalFromSlash.type === 'password' && modalFromSlash.field === '',
    JSON.stringify({ modalFromPlus, slashPill, modalFromSlash }));

  console.log('── the same menu in the Dashboard\'s chat window');
  const windows = [];
  for (const [width, mobile] of [[1440, false], [390, true]]) {
    await b.size(width, mobile);
    await b.cold('/');
    await openWindow();
    const was = await layout();
    await press((await menu(WINDOW)).plus);
    await wait(SETTLE);
    const open = await menu(WINDOW);
    const frame = await b.evaluate(`const r = ${WINDOW}.getBoundingClientRect();
      return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };`);
    if (width === 1440) shifts.push(...moved(was, await layout()).map((m) => `window, open: ${m}`));
    if (shots && width === 1440) await b.shot(join(shots, 'chat-window-plus-menu.png'), width, mobile);
    await press(open.plus);
    await wait(SETTLE);
    if (width === 1440) shifts.push(...moved(was, await layout()).map((m) => `window, closed: ${m}`));
    windows.push({ width, frame, open, closed: await menu(WINDOW) });
  }
  const within = (d, f) => d.left >= f.left && d.right <= f.right && d.top >= f.top && d.bottom <= f.bottom;
  ok('3 · the Dashboard\'s chat window has the same menu, and it opens inside the window',
    windows.every(({ frame, open, closed }) => out(open) && open.items.every((d) => within(d, frame)) && home(closed)),
    JSON.stringify(windows.map(({ width, frame, open }) => ({ width, frame, open }))));

  ok('4 · opening and closing it moves nothing else: the field, the mic, send and the message list stay put',
    shifts.length === 0, shifts.slice(0, 12).join('\n    '));

  console.log('── with prefers-reduced-motion');
  await b.page('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await b.size(1440, false);
  await b.cold('/chats/c1');
  const still = [await follow(), await follow()];
  await b.page('Emulation.setEmulatedMedia', { features: [] });
  ok('5 · with prefers-reduced-motion it opens and closes in one step, with nothing drawn in between',
    still[0].state === 'open' && still[1].state === 'closed'
    && still.every((f) => f.seen.length === 2 && f.icon === '0s' && f.glyph === '0s'),
    JSON.stringify(still));

  console.log('── in light and in dark');
  const looks = {};
  for (const theme of ['dark', 'light']) {
    await b.cold('/chats/c1', { theme });
    await press((await menu()).plus);
    await wait(SETTLE);
    looks[theme] = await b.evaluate(`
      const root = document.querySelector('[data-plus-menu]');
      const probe = document.getElementById('root').appendChild(document.createElement('i'));
      const token = (name) => { probe.style.color = 'var(' + name + ')'; return getComputedStyle(probe).color; };
      const want = { fill: token('--dv-s2'), edge: token('--dv-line'), ink: token('--dv-ink') };
      probe.remove();
      return { want, fill: getComputedStyle(root.querySelector('svg[data-gooey-svg] g[filter]')).fill,
               edge: [...root.querySelectorAll('feFlood')].map((f) => getComputedStyle(f).floodColor),
               glyphs: [...root.querySelectorAll('button svg')].map((g) => getComputedStyle(g).stroke) };`);
    if (shots) await b.shot(join(shots, theme === 'dark' ? 'chat-plus-menu.png' : 'chat-plus-menu-light.png'), 1440, false);
  }
  ok('6 · the liquid, its edge and the glyphs are the theme\'s own colours, in light and in dark',
    ['dark', 'light'].every((theme) => {
      const l = looks[theme];
      return l.fill === l.want.fill && l.edge.join() === l.want.edge && l.glyphs.length === 4
        && l.glyphs.every((g) => g === l.want.ink);
    }) && looks.dark.fill !== looks.light.fill && looks.dark.edge.join() !== looks.light.edge.join(),
    JSON.stringify(looks));

  // ── the send disc, and what a dictation draws ─────────────────────────────
  // A speech engine that starts when asked and hears only what the test says
  // (`__sr.onresult`), and stops when told — after `__srDelay`, the time the
  // last words take to come back. How loud the voice is goes in through
  // `__hear`, which is what the microphone's samples call.
  await b.page('Page.addScriptToEvaluateOnNewDocument', { source: `
    localStorage.setItem('rac.cloud-speech', 'allowed');
    localStorage.setItem('rac.dictate.engine', 'browser');
    window.SpeechRecognition = class {
      start() { window.__sr = this; setTimeout(() => this.onstart && this.onstart(), 0); }
      stop() { setTimeout(() => this.onend && this.onend(), window.__srDelay || 0); }
      abort() { setTimeout(() => this.onend && this.onend(), 0); }
    };` });
  const BOX = (field) => `${field}.closest('.dv-composer')`;
  /** The send disc, the microphone, the waveform and the glow of the box
   *  `field` is in, and the colours the disc should wear. */
  const voice = (field = FIELD) => b.evaluate(`
    const el = ${field};
    const box = ${BOX(field)};
    const send = box.querySelector('button.dv-send');
    const wrap = send.closest('.dv-send-metal');
    const mic = box.querySelector('button[aria-pressed]');
    const wave = box.querySelector('canvas[data-waveform]');
    const glow = box.querySelector('[data-voice-glow]');
    const probe = document.getElementById('root').appendChild(document.createElement('i'));
    const token = (name) => { probe.style.color = 'var(' + name + ')'; return getComputedStyle(probe).color; };
    const want = { bg: token('--dv-bg'), ink: token('--dv-ink'), s2: token('--dv-s2'), line2: token('--dv-line2') };
    probe.remove();
    const rect = (x) => { const r = x.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, bottom: r.bottom }; };
    let bars = null;
    if (wave && wave.width > 8) {
      // The tallest lit run of pixels in each tenth of the canvas.
      const g = wave.getContext('2d'); const W = wave.width, H = wave.height;
      const d = g.getImageData(0, 0, W, H).data;
      bars = Array.from({ length: 10 }, (_, k) => {
        let tall = 0;
        for (let x = Math.floor(k * W / 10); x < Math.floor((k + 1) * W / 10); x++) {
          let n = 0;
          for (let y = 0; y < H; y++) if (d[(y * W + x) * 4 + 3] > 16) n++;
          tall = Math.max(tall, n);
        }
        return tall / H;
      });
    }
    return {
      mode: send.dataset.send, disabled: send.disabled, metal: !!wrap.querySelector('.metal-fx-root'),
      lit: wrap.classList.contains('is-lit'), face: getComputedStyle(wrap).backgroundColor,
      shown: getComputedStyle(send).visibility !== 'hidden', want,
      mic: mic && { pressed: mic.getAttribute('aria-pressed'), face: getComputedStyle(mic).backgroundColor },
      wave: wave && { mode: wave.dataset.waveform, at: rect(wave), bars }, glow: glow?.dataset.voiceGlow ?? null,
      field: rect(el), text: el.value, placeholder: el.placeholder, box: rect(box), webgl: !!document.createElement('canvas').getContext('webgl2'),
    };`);
  const altSpace = () => key(' ', { modifiers: 1, code: 'Space', vk: 32 });

  console.log('── the send disc: quiet with nothing to send, dark with its metal ring once there is');
  const discs = {};
  for (const theme of ['dark', 'light']) {
    await b.size(1440, false);
    await b.cold('/chats/c1', { theme });
    const empty = await voice();
    await focus();
    await typeIn('Ship the beta tonight');
    await wait(400);
    const typed = await voice();
    discs[theme] = { empty, typed };
    if (shots) await b.shot(join(shots, `chat-composer-send-${theme}.png`), 1440, false);
  }
  ok('7 · with nothing to send the disc is the quiet fill and cannot be pressed; with text it is lit, dark in both themes, with metal-fx round it where WebGL2 is',
    ['dark', 'light'].every((theme) => {
      const { empty, typed } = discs[theme];
      const dark = theme === 'dark' ? typed.want.bg : typed.want.ink;
      return empty.mode === 'idle' && empty.disabled && !empty.lit && !empty.metal && empty.face === empty.want.line2
        && typed.mode === 'send' && !typed.disabled && typed.lit && typed.face === dark
        && typed.metal === typed.webgl && typed.shown;
    }), JSON.stringify(discs));

  console.log('── a dictation: a waveform in the box and a glow from its foot');
  await b.cold('/chats/c1');
  const resting = await voice();
  await focus();
  await altSpace();
  await b.evaluate(`window.__talking = setInterval(() => window.__hear(0.35 + 0.6 * Math.abs(Math.sin(performance.now() / 160))), 8);`);
  await wait(1500);
  const live = await voice();
  if (shots) await b.shot(join(shots, 'chat-composer-dictating.png'), 1440, false);
  await b.evaluate(`window.__sr.onresult({ resultIndex: 0, results: [Object.assign([{ transcript: 'ship the beta' }], { isFinal: false })] });`);
  await wait(400);
  const words = await voice();
  const mid = (bars) => Math.max(bars[4], bars[5]);
  ok('8 · ⌥Space starts it, and the box draws a live waveform under the words: taller at the centre than at the edges',
    live.mic?.pressed === 'true' && live.placeholder === 'Listening…' && live.wave?.mode === 'live'
    && !!live.wave.bars && mid(live.wave.bars) > 0.3 && mid(live.wave.bars) > 1.5 * Math.max(live.wave.bars[0], live.wave.bars[9])
    && live.wave.at.left >= live.field.left && live.wave.at.right <= live.field.right + 0.5
    && live.wave.at.top >= live.field.top && live.wave.at.bottom <= live.field.bottom + 0.5
    && words.text === 'ship the beta' && words.wave?.mode === 'live',
    JSON.stringify({ live, words: { text: words.text, wave: words.wave?.mode } }));
  ok('9 · the glow rises from the box\'s foot while it listens, and the microphone stays the quiet disc',
    live.glow === 'on' && live.mic?.face === resting.mic?.face && resting.mic?.face === live.want.s2,
    JSON.stringify({ glow: live.glow, mic: live.mic, resting: resting.mic }));
  await b.evaluate(`clearInterval(window.__talking); window.__hear(0);`);
  await b.evaluate(`window.__srDelay = 1500;`);
  await altSpace();
  await wait(200);
  const thinking = await voice();
  await wait(2600);
  const after = await voice();
  ok('10 · stopping it waves while the last words come back, then the waveform and the glow go and the box is its own height again',
    thinking.wave?.mode === 'processing' && thinking.glow === 'off'
    && !after.wave && after.glow === 'off' && after.mic?.pressed === 'false'
    && Math.abs((after.box.bottom - after.box.top) - (resting.box.bottom - resting.box.top)) < 1,
    JSON.stringify({ thinking: thinking.wave, after: { wave: after.wave, glow: after.glow, box: after.box }, resting: resting.box }));
  await b.evaluate(`window.__srDelay = 0;`);

  await focus();
  await altSpace();
  await wait(400);
  const going = await voice();
  await key('Escape', { code: 'Escape', vk: 27 });
  await wait(1500);
  const discarded = await voice();
  ok('11 · Esc still gives a dictation up, and takes the waveform with it',
    going.wave?.mode === 'live' && discarded.mic?.pressed === 'false' && !discarded.wave,
    JSON.stringify({ going: going.wave?.mode, discarded: { mic: discarded.mic, wave: discarded.wave } }));

  console.log('── the Dashboard\'s Composer draws the same');
  const HOME = `document.querySelector('#composer-in')`;
  await b.cold('/');
  const quiet = await voice(HOME);
  await b.evaluate(`${HOME}.focus();`);
  await typeIn('Ship the beta tonight');
  await wait(400);
  const ready = await voice(HOME);
  await b.evaluate(`${HOME}.select();`);
  await key('Backspace', { code: 'Backspace', vk: 8 });
  await b.evaluate(`${BOX(HOME)}.querySelector('button[aria-pressed]').click();
    window.__talking = setInterval(() => window.__hear(0.35 + 0.6 * Math.abs(Math.sin(performance.now() / 160))), 8);`);
  await wait(1500);
  const homeLive = await voice(HOME);
  if (shots) await b.shot(join(shots, 'composer-dictating.png'), 1440, false);
  await b.evaluate(`clearInterval(window.__talking); window.__hear(0); ${BOX(HOME)}.querySelector('button[aria-pressed]').click();`);
  await wait(1800);
  ok('12 · on the Dashboard the send disc lights with text, and a dictation draws the waveform and the glow',
    quiet.mode === 'idle' && quiet.disabled && ready.mode === 'send' && ready.lit && ready.face === ready.want.bg
    && homeLive.wave?.mode === 'live' && homeLive.glow === 'on' && mid(homeLive.wave.bars) > 0.3,
    JSON.stringify({ quiet, ready, homeLive }));

  // ── keys pressed while a send is on its way ──────────────────────────────
  // The computer's acknowledgement takes a moment, and the box stays editable
  // while it comes. It used to be cleared only if it still held exactly what
  // was sent, so one key in that moment kept the sent words, and the next
  // Enter sent them twice. The acknowledgement is held here
  // (`window.__holdSends`) while real keys go in.
  console.log('── keys pressed while a send is on its way');
  const SENT = 'Ship the beta tonight';
  const letters = async (word) => {
    for (const ch of word) {
      await key(ch, ch === ' ' ? { code: 'Space', vk: 32, text: ' ' } : { text: ch });
    }
  };
  const field = () => b.evaluate(`return ${FIELD}.value;`);
  const sends = async () => (await asked()).filter((a) => a.type === 'chat.send').map((a) => a.data?.text);
  const enter = () => key('Enter', { code: 'Enter', vk: 13, text: '\r' });
  const flights = [
    ['characters typed after Enter', () => letters(' next'), `${SENT} next`, 'next'],
    ['Backspace on the sent words', () => key('Backspace', { code: 'Backspace', vk: 8 }), SENT.slice(0, -1), ''],
    ['Shift, the arrows and ⌘, which type nothing', async () => {
      await key('Shift', { code: 'ShiftLeft', vk: 16, modifiers: 8 });
      await key('ArrowLeft', { code: 'ArrowLeft', vk: 37 });
      await key('ArrowRight', { code: 'ArrowRight', vk: 39 });
      await key('Meta', { code: 'MetaLeft', vk: 91, modifiers: META });
    }, SENT, ''],
    ['the words rewritten into others', async () => { await b.evaluate(`${FIELD}.select();`); await letters('Other'); },
      'Other', 'Other'],
  ];
  const flown = [];
  for (const [what, during, typed, left] of flights) {
    await b.size(1440, false);
    await b.cold('/chats/c1');
    await focus();
    await typeIn(SENT);
    await b.evaluate('window.__holdSends = true;');
    await enter();
    const sent = await sends();
    await during();
    const meanwhile = await field();
    await b.evaluate('window.__holdSends = false; window.__releaseSends();');
    await wait(400);
    const acknowledged = await field();
    if (shots && left === 'next') await b.shot(join(shots, 'chat-composer-after-send.png'), 1440, false);
    await enter();
    await wait(400);
    flown.push({ what, sent, meanwhile, typed, acknowledged, left, then: await sends(), after: await field() });
  }
  ok('13 · keys pressed after Enter, before the computer acknowledges the send, go into the box, and once it does the box holds only those',
    flown.every((f) => f.sent.length === 1 && f.sent[0] === SENT && f.meanwhile === f.typed && f.acknowledged === f.left),
    JSON.stringify(flown));
  ok('…so the next Enter sends only what was typed after the first, never the sent words a second time',
    flown.every((f) => f.then.filter((t) => t === SENT).length === 1
      && f.then.length === (f.left ? 2 : 1) && (!f.left || f.then[1] === f.left) && f.after === ''),
    JSON.stringify(flown.map(({ what, then, after }) => ({ what, then, after }))));

  const errors = b.drain();
  ok('nothing was logged as an error on the way', errors.length === 0, errors.join('\n'));
} finally { b.close(); }
process.exit(done());
