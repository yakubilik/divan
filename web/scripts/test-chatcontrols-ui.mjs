#!/usr/bin/env node
/** A chat's settings under its message box, measured in a real browser at a
 *  desk's width and a phone's.
 *
 *     CHROME=/path/to/chrome node scripts/test-chatcontrols-ui.mjs
 *
 *  The head holds the chat's name, Details and the menu and nothing of the
 *  settings. Under the box, at 1440 pixels, one button saying the model and
 *  the plan's ring are one line, right-aligned under the box, words without a
 *  frame — with the question windows open beside the chat and with them
 *  closed. A press on the button lists the sign-in, the model, the effort, the
 *  permission mode and the folder above it, bypass in the warning colour, and
 *  a real press on each row opens its editor; the ring's card opens upwards
 *  inside the window. While a
 *  dictation runs, the line says so at its left and the settings keep their
 *  place. At 390 pixels the row wraps inside the box and nothing runs out of
 *  it. The small box of a question's window has no line under it.
 *
 *  Pictures go to $USTABASI_SHOTS when it is set, else .test-build/chatcontrols-ui/shots. */
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('chatcontrols-ui');
const shots = process.env.USTABASI_SHOTS || join(b.build, 'shots');
mkdirSync(shots, { recursive: true });
const CHAT = '/chats/c1';
const ORDER = 'model,limits';
const LABEL = { account_id: 'Account', model: 'Model', effort: 'Effort', perm_mode: 'Permission mode', cwd: 'Project folder' };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// A speech engine that starts when asked and hears nothing: enough for the
// panel to be dictating, in a browser with no microphone.
await b.page('Page.addScriptToEvaluateOnNewDocument', { source: `
  window.SpeechRecognition = class {
    start() { setTimeout(() => this.onstart && this.onstart(), 0); }
    stop() { setTimeout(() => this.onend && this.onend(), 0); }
    abort() { setTimeout(() => this.onend && this.onend(), 0); }
  };` });

/** Where the box, the row and each of its settings are, and the head's buttons. */
const layout = () => b.evaluate(`
  const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height }; };
  const field = document.querySelector('[data-chat-column] textarea[name="composer"], [data-project-chat] textarea[name="composer"]');
  const composer = field?.closest('.dv-composer');
  const row = composer?.parentElement.querySelector('[data-chat-controls]');
  const head = document.querySelector('.dv-chathead:not([data-draft-head])');
  const items = [...(row?.querySelectorAll('[data-chat-setting]') ?? [])].map((el) => {
    const button = el.tagName === 'BUTTON' ? el : el.querySelector('button');
    const cs = getComputedStyle(button);
    const text = button.firstElementChild;
    return { f: el.dataset.chatSetting, text: el.textContent.trim(), box: box(el),
      border: parseFloat(cs.borderTopWidth) + parseFloat(cs.borderLeftWidth), fill: cs.backgroundColor, colour: cs.color,
      cut: !!text && text.scrollWidth > text.clientWidth + 0.5 };
  });
  const recording = composer?.parentElement.querySelector('[data-composer-recording]');
  return {
    box: box(composer), row: box(row), items, recording: recording ? { text: recording.textContent, box: box(recording) } : null,
    hints: !!composer?.parentElement.querySelector('[data-composer-hints]'),
    foot: box(composer?.parentElement.querySelector('[data-composer-foot]')),
    head: head && [...head.querySelectorAll('button')].map((el) => el.getAttribute('aria-label') || el.textContent.trim() || el.title),
    headSettings: !!head?.querySelector('[data-chat-setting], [data-limits-ring]'),
    page: document.documentElement.scrollWidth, width: innerWidth, height: innerHeight,
  };`);
const press = async (box) => {
  const x = (box.l + box.r) / 2, y = (box.t + box.b) / 2;
  await b.page('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await b.page('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await b.page('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  await sleep(250);
};
const escape = async () => {
  await b.page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await b.page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await sleep(250);
};
/** The title of the sheet that is open (`ModalHead`), if one is. */
const sheet = () => b.evaluate(`
  const close = [...document.querySelectorAll('button[aria-label="Close"]')]
    .find((el) => el.previousElementSibling?.firstElementChild?.textContent);
  return close ? close.previousElementSibling.firstElementChild.textContent : null;`);
const closeSheet = () => b.evaluate(`
  const close = [...document.querySelectorAll('button[aria-label="Close"]')]
    .find((el) => el.previousElementSibling?.firstElementChild?.textContent);
  close?.click(); await new Promise((r) => setTimeout(r, 200));`);
/** Close the question windows the fixture opens, tab by tab, so the chat has
 *  the page to itself. */
const closeAsks = () => b.evaluate(`
  for (let i = 0; i < 12; i++) {
    const x = document.querySelector('[data-asking-window] button[aria-label="Close"]');
    if (x) { x.click(); await new Promise((r) => setTimeout(r, 150)); continue; }
    const tab = document.querySelector('[data-asking-tab] button');
    if (!tab) break;
    tab.click(); await new Promise((r) => setTimeout(r, 150));
  }
  await new Promise((r) => setTimeout(r, 200));`);
const setMode = (mode) => b.evaluate(`
  window.__fleet.setState((s) => ({ hosts: { ...s.hosts, studio: { ...s.hosts.studio,
    chats: s.hosts.studio.chats.map((c) => (c.id === 'c1' ? { ...c, perm_mode: ${JSON.stringify(mode)} } : c)) } } }));
  await new Promise((r) => setTimeout(r, 200));`);

const inside = (l) => l.items.every((it) => it.box.l >= l.box.l - 0.5 && it.box.r <= l.box.r + 0.5)
  && l.row.l >= l.box.l - 0.5 && l.row.r <= l.box.r + 0.5 && l.page <= l.width;
const oneLine = (l) => Math.max(...l.items.map((it) => (it.box.t + it.box.b) / 2))
  - Math.min(...l.items.map((it) => (it.box.t + it.box.b) / 2)) < 1;
/** In reading order: along each line left to right, and the lines top to bottom. */
const leftToRight = (l) => l.items.every((it, i) => {
  if (i === 0) return true;
  const was = l.items[i - 1].box;
  return Math.abs(it.box.t - was.t) < 1 ? it.box.l >= was.r - 0.5 : it.box.t >= was.b - 0.5;
});
const brief = (l) => JSON.stringify({ box: l.box, row: l.row, items: l.items.map((it) => [it.f, it.text, Math.round(it.box.l), Math.round(it.box.r), Math.round(it.box.t)]), page: l.page, width: l.width });

try {
  for (const [width, mobile, name] of [[1440, false, 'desktop'], [390, true, 'phone']]) {
    console.log(`── a chat, ${name} (${width}px)`);
    await b.size(width, mobile);
    await b.cold(CHAT);
    if (!mobile) {
      // With the question windows open beside it, as the fixture opens them.
      const l = await layout();
      ok('with the question windows open beside it: one line, right-aligned under the box, inside it',
        l.items.map((it) => it.f).join(',') === ORDER && oneLine(l) && Math.abs(l.row.r - l.box.r) <= 1
          && l.row.t >= l.box.b && inside(l), brief(l));
    }
    await closeAsks();
    let l = await layout();

    ok('the head is the name, Details and the menu: none of the settings in it',
      JSON.stringify(l.head) === JSON.stringify(['Webhook retry policy', 'Quire', 'Details', 'Chat menu']) && !l.headSettings,
      JSON.stringify(l.head));
    ok('under the box: the model button, then the ring',
      l.items.map((it) => it.f).join(',') === ORDER && leftToRight(l) && l.row.t >= l.box.b && l.foot.t >= l.box.b,
      brief(l));
    ok('…the button saying the model by name', /^Opus 5/.test(l.items[0].text), l.items.map((it) => it.text).join(' | '));
    ok('words, not chips: no frame and no fill', l.items.filter((it) => it.f !== 'limits').every((it) => it.border === 0
      && it.fill === 'rgba(0, 0, 0, 0)') && l.items.find((it) => it.f === 'limits').border === 0,
      l.items.map((it) => `${it.f}:${it.border}/${it.fill}`).join(' | '));
    ok('no keyboard hints on the line', !l.hints);
    if (!mobile) {
      ok('one line, right-aligned under the box', oneLine(l) && Math.abs(l.row.r - l.box.r) <= 1 && inside(l), brief(l));
      ok('…and nothing in it cut short', l.items.every((it) => !it.cut), l.items.filter((it) => it.cut).map((it) => it.f).join(','));
    } else {
      ok('the row wraps inside the box, right-aligned, and nothing runs out of it or the window',
        inside(l) && Math.abs(Math.max(...l.items.map((it) => it.box.r)) - l.box.r) <= 1, brief(l));
      ok('…and each is a 44 px press, as everything is on the phone layout',
        l.items.every((it) => it.box.w >= 44 - 0.5 && it.box.h >= 44 - 0.5),
        l.items.map((it) => `${it.f} ${Math.round(it.box.w)}x${Math.round(it.box.h)}`).join(', '));
      ok('…each of its lines ends at the box’s right edge', (() => {
        const lines = new Map();
        for (const it of l.items) { const k = Math.round(it.box.t); lines.set(k, Math.max(lines.get(k) ?? 0, it.box.r)); }
        return [...lines.values()].every((r) => Math.abs(r - l.box.r) <= 1);
      })(), brief(l));
    }
    await b.shot(join(shots, mobile ? 'chat-settings-narrow.png' : 'chat-settings.png'), width, mobile);

    // The list: every setting, above the button, inside the window.
    const rowsOf = () => b.evaluate(`const m = document.querySelector('[data-chat-controls] [data-chat-settings-menu]');
      if (!m) return null; const r = m.getBoundingClientRect();
      return { box: { l: r.left, r: r.right, t: r.top, b: r.bottom },
        rows: [...m.querySelectorAll('[data-chat-field]')].map((el) => { const q = el.getBoundingClientRect();
          return { f: el.dataset.chatField, text: el.textContent, colour: getComputedStyle(el.lastElementChild).color,
            box: { l: q.left, r: q.right, t: q.top, b: q.bottom } }; }) };`);
    const openList = async () => { await press((await layout()).items.find((it) => it.f === 'model').box); return rowsOf(); };
    let list = await openList();
    const button = (await layout()).items.find((it) => it.f === 'model').box;
    ok('a press lists the sign-in, the model, the effort, the mode and the folder',
      list?.rows.map((r) => r.f).join(',') === 'account_id,model,effort,perm_mode,cwd', JSON.stringify(list?.rows.map((r) => r.f)));
    ok('…over the button, inside the window', !!list && list.box.b <= button.t + 0.5 && list.box.t >= 0 && list.box.l >= 0
      && list.box.r <= l.width, JSON.stringify({ list: list?.box, button }));
    ok('…each saying its value', /high/.test(list.rows[2].text) && /default/.test(list.rows[3].text)
      && /…\/projects\/quire/.test(list.rows[4].text), list.rows.map((r) => r.text).join(' | '));
    if (!mobile) await b.shot(join(shots, 'chat-settings-list.png'), width, mobile);
    ok('…and the default mode is not in the warning colour', list.rows[3].colour !== 'rgb(230, 178, 97)', list.rows[3].colour);
    await escape();
    await setMode('bypass');
    list = await openList();
    ok('bypass reads in the warning colour', /bypass/.test(list.rows[3].text) && list.rows[3].colour === 'rgb(230, 178, 97)',
      `${list.rows[3].text} · ${list.rows[3].colour}`);
    await escape();
    await setMode('default');

    // A real press on each row opens its editor.
    for (const f of ['account_id', 'model', 'effort', 'perm_mode', 'cwd']) {
      list = await openList();
      await press(list.rows.find((r) => r.f === f).box);
      const title = await sheet();
      ok(`${f}: a press opens the ${LABEL[f]} sheet`, title === LABEL[f], String(title));
      await closeSheet();
    }

    // The ring's card opens upwards, inside the window.
    l = await layout();
    const ring = l.items.find((it) => it.f === 'limits').box;
    await press(ring);
    const card = await b.evaluate(`const el = document.querySelector('[data-chat-controls] [data-limits-card]');
      if (!el) return null; const r = el.getBoundingClientRect();
      return { l: r.left, r: r.right, t: r.top, b: r.bottom, text: el.textContent, scroll: el.scrollHeight > el.clientHeight };`);
    ok('the ring’s card opens over the ring, not under it', !!card && card.b <= ring.t + 0.5 && /Usage limits/.test(card.text),
      JSON.stringify({ card, ring }));
    ok('…and stays inside the window', !!card && card.l >= 0 && card.r <= l.width && card.t >= 0 && card.b <= l.height,
      JSON.stringify({ card, width: l.width, height: l.height }));
    if (!mobile) await b.shot(join(shots, 'chat-settings-ring.png'), width, mobile);
    await escape();
    ok('Escape closes it', !(await b.evaluate(`return !!document.querySelector('[data-limits-card]');`)));

    // Dictating: the line says so at its left, and the settings keep their place.
    await b.evaluate(`localStorage.setItem('rac.cloud-speech', 'allowed'); localStorage.setItem('rac.dictate.engine', 'browser');`);
    await b.reload();
    await closeAsks();
    const before = await layout();
    await b.evaluate(`document.querySelector('[data-chat-column] button[aria-label="Dictate"]').click();
      await new Promise((r) => setTimeout(r, 400));`);
    l = await layout();
    ok('dictating: the line under the box says it is recording', !!l.recording && /^recording 0:0\d/.test(l.recording.text)
      && l.recording.box.t >= l.box.b && l.recording.box.l >= l.box.l - 0.5, JSON.stringify(l.recording));
    ok('…and the settings are still there, right-aligned, inside the box',
      l.items.map((it) => it.f).join(',') === ORDER && Math.abs(Math.max(...l.items.map((it) => it.box.r)) - l.box.r) <= 1 && inside(l),
      brief(l));
    if (!mobile) {
      ok('…on the same line as the recording, at 1440, to its right', oneLine(l)
        && l.recording.box.t < l.items[0].box.b && l.recording.box.b > l.items[0].box.t
        && l.recording.box.r <= l.items[0].box.l, `${JSON.stringify(l.recording)} · ${brief(l)}`);
      // Where they are under the box, not on the page: the box itself rises
      // when the line under it grows.
      const under = (x) => x.items.map((it) => [Math.round(it.box.l), Math.round(it.box.t - x.box.b)]);
      ok('…and a dictation starting did not move them along it', JSON.stringify(under(l).map((p) => p[0])) === JSON.stringify(under(before).map((p) => p[0]))
        && under(l).every((p, i) => Math.abs(p[1] - under(before)[i][1]) <= 4),
        `${JSON.stringify(under(before))} → ${JSON.stringify(under(l))}`);
      await b.shot(join(shots, 'chat-settings-dictating.png'), width, mobile);
    }
    await escape();
    l = await layout();
    ok('stopped: the recording line goes, the settings stay where they were, and no hints come back',
      !l.recording && !l.hints && JSON.stringify(l.items.map((it) => it.box)) === JSON.stringify(before.items.map((it) => it.box)),
      brief(l));
  }

  console.log('── the small box of a question’s window (1440px)');
  await b.size(1440, false);
  await b.cold(CHAT);
  await b.evaluate(`
    const box = () => document.querySelector('[data-asking-window] textarea[name="composer"]');
    if (!box()) document.querySelector('[data-asking-tab="chat:studio:c3"]')?.firstElementChild?.click();
    for (let i = 0; i < 40 && !box(); i++) await new Promise((r) => setTimeout(r, 100));
    await new Promise((r) => setTimeout(r, 300));`);
  const small = await b.evaluate(`const w = document.querySelector('[data-asking-window]');
    const field = w?.querySelector('textarea[name="composer"]');
    return { field: !!field, foot: !!w?.querySelector('[data-composer-foot], [data-chat-controls], [data-chat-setting]'),
      hint: /newline|command palette/.test(w?.textContent ?? '') };`);
  ok('it is the same small box: no line of hints or settings under it', small.field && !small.foot && !small.hint,
    JSON.stringify(small));

  const bad = b.drain();
  ok('no console errors on any of it', !bad.length, bad.join('\n    '));
} finally {
  b.close();
}
process.exit(done());
