#!/usr/bin/env node
/** The company board in a real browser (`src/screens/Board.tsx`): the panel as it
 *  ships, over the made-up computer in `walk-harness.tsx` and its board in
 *  `board-fixture.js`. One check for each thing the board promises; what needs
 *  no page is in `test-board.mjs`.
 *
 *      CHROME=/path/to/a/browser node scripts/test-board-ui.mjs
 *
 *  Pictures go to `USTABASI_SHOTS`, or beside the build. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { TURKISH } from './board-fixture.js';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('board-ui');
const shots = process.env.USTABASI_SHOTS || join(b.build, 'shots');
mkdirSync(shots, { recursive: true });
const picture = async (name) => {
  const { data } = await b.page('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(shots, `${name}.png`), Buffer.from(data, 'base64'));
};
const say = (v) => JSON.stringify(v);
const same = (a, c) => say(a) === say(c);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// ── reading the page, and a hand on it ──────────────────────────────────────

/** Where everything on the board stands: each item's number and box, and the
 *  boxes of what is over it. */
const places = () => b.evaluate(`
  const box = (el) => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round).join(' '); };
  const out = {};
  for (const el of document.querySelectorAll('[data-item]')) out[el.dataset.item] = box(el);
  for (const el of document.querySelectorAll('.dv-cb-projects, .dv-cb-top h1, .dv-cb-toggle, .dv-cb-slot, .dv-cb-add, .dv-cb-head')) out[el.className + el.textContent.replace(/\\d+$/, '')] = box(el);
  return out;`);
const columns = () => b.evaluate(`return Object.fromEntries([...document.querySelectorAll('section[data-state]')]
  .map((s) => [s.dataset.state, [...s.querySelectorAll('[data-stack] > [data-item]')].map((el) => el.dataset.item)]));`);
const moved = (was, now) => Object.keys(was).filter((k) => now[k] && now[k] !== was[k]);
const asked = (type) => b.evaluate(`return window.__asked.filter((a) => a.type === ${say(type)}).map((a) => a.data);`);
const click = async (selector) => {
  const at = await b.evaluate(`const el = document.querySelector(${say(selector)}); const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };`);
  for (const type of ['mousePressed', 'mouseReleased']) await b.page('Input.dispatchMouseEvent', { type, ...at, button: 'left', clickCount: 1 });
};
const type = (text) => b.page('Input.insertText', { text });
const key = async (name, code) => {
  for (const t of ['keyDown', 'keyUp']) await b.page('Input.dispatchKeyEvent', { type: t, key: name, code: name, windowsVirtualKeyCode: code, text: name === 'Enter' && t === 'keyDown' ? '\r' : undefined });
};
/** Pick an item up with the mouse and let it go over `to`: the point a given
 *  part of the way down another element. False if it could not be picked up. */
const drag = async (id, to, part = 0.2) => {
  await b.page('Input.setInterceptDrags', { enabled: true });
  const spot = (selector, y) => b.evaluate(`const r = document.querySelector(${say(selector)}).getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height * ${y} };`);
  const from = await spot(`[data-item="${id}"]`, 0.3);
  const target = await spot(to, part);
  const lifted = b.next('Input.dragIntercepted', 800);
  await b.page('Input.dispatchMouseEvent', { type: 'mousePressed', ...from, button: 'left', clickCount: 1 });
  for (const d of [6, 14, 24]) await b.page('Input.dispatchMouseEvent', { type: 'mouseMoved', x: from.x + d, y: from.y + d, button: 'left', buttons: 1 });
  const held = await lifted;
  if (held) {
    for (const t of ['dragEnter', 'dragOver', 'dragOver']) { await b.page('Input.dispatchDragEvent', { type: t, ...target, data: held.data }); await wait(60); }
    drag.over = { places: await places(), aim: await b.evaluate(`return !!document.querySelector('[data-aim]');`) };
    await b.page('Input.dispatchDragEvent', { type: 'drop', ...target, data: held.data });
  }
  await b.page('Input.dispatchMouseEvent', { type: 'mouseReleased', ...target, button: 'left', clickCount: 1 });
  await b.page('Input.setInterceptDrags', { enabled: false });
  await wait(150);
  return !!held;
};
/** What a control's liquid does in the half second after a press: the box of its
 *  silhouette at every frame. */
const poured = (group, press) => b.evaluate(`
  const sil = document.querySelector(${say(group)}).querySelector('[id$="-sil"]');
  if (!sil) return null;
  const read = () => {
    const boxes = [...sil.children].map((el) => el.getBoundingClientRect()).filter((r) => r.width > 1);
    return { left: Math.min(...boxes.map((r) => r.left)), top: Math.min(...boxes.map((r) => r.top)),
      right: Math.max(...boxes.map((r) => r.right)), bottom: Math.max(...boxes.map((r) => r.bottom)) };
  };
  const frames = [read()];
  document.querySelector(${say(press)}).click();
  const until = performance.now() + 1400;
  while (performance.now() < until) { await new Promise(requestAnimationFrame); frames.push(read()); }
  return frames;`);
/** A motion is seen in the frames between its two ends, and a browser drawing
 *  without a GPU can miss them all: look again, a few times, before saying there
 *  was none. `look` answers what it saw and whether it was on its way. */
const watch = async (look, undo) => {
  for (let i = 0; ; i++) {
    const seen = await look();
    if (seen.between || i === 3) return seen;
    await undo();
  }
};

try {
  await b.size(1440, false);

  console.log('── the page');
  await b.cold('/board');
  await picture('board-dark');
  const own = await b.evaluate(`return { board: !!document.querySelector('[data-board=""]'), frames: document.querySelectorAll('iframe').length };`);
  await b.cold('/p/quire/board');
  const tab = await b.evaluate(`return { board: !!document.querySelector('[data-board]'), plane: document.body.innerText.includes('has no Plane') };`);
  ok('Board on the line is Divan’s own, with no frame; a product’s Board tab is still Plane',
    own.board && !own.frames && !tab.board && tab.plane, say({ own, tab }));
  await b.cold('/board', { fixture: 'old-board' });
  ok('a computer whose daemon has no board says so, under the computer picker',
    await b.evaluate(`return document.body.innerText.includes('No board on studio') && !!document.querySelector('[data-whose] button');`));

  console.log('── the drawing');
  const drawn = [];
  for (const theme of ['light', 'dark']) {
    for (const layout of ['kanban', 'list']) {
      await b.cold('/board', { theme });
      if (layout === 'list') { await click('.dv-cb-tab:last-child'); await wait(900); }
      if (theme === 'light' || layout === 'list') await picture(`board-${layout === 'list' ? 'list-' : ''}${theme}`);
      drawn.push(...await b.evaluate(`
        const size = ${layout === 'list' ? 22 : 26}, bad = [];
        const discs = [...document.querySelectorAll('.dv-cb-disc')];
        if (discs.length < 14) bad.push('only ' + discs.length + ' icon chips');
        for (const el of discs) {
          const r = el.getBoundingClientRect();
          if (r.width !== size || r.height !== size || getComputedStyle(el).borderRadius !== '50%') bad.push('a chip is ' + r.width + 'x' + r.height);
        }
        // Every edge, which is a ring 1px outside its box, inside whatever clips it.
        for (const el of document.querySelectorAll('.dv-cb-card, .dv-cb-list .stack:not(:empty)')) {
          const r = el.getBoundingClientRect();
          for (let up = el.parentElement; up; up = up.parentElement) {
            if (getComputedStyle(up).overflowX === 'visible') continue;
            const c = up.getBoundingClientRect();
            if (r.left - 1 < c.left || r.right + 1 > c.left + up.clientWidth) bad.push((el.dataset.item ?? 'a group') + ' is clipped by ' + up.className);
          }
        }
        const token = (name) => { const i = document.createElement('i'); i.style.color = 'var(' + name + ')'; document.querySelector('.dv-cb').append(i); const c = getComputedStyle(i).color; i.remove(); return c; };
        const face = document.querySelector('.dv-cb-card, .dv-cb-list .stack');
        if (getComputedStyle(face).backgroundColor !== token('--glass-1')) bad.push('a card is not the token');
        if (getComputedStyle(document.getElementById('root')).backgroundColor !== token('--canvas')) bad.push('the page is not the token');
        return bad.map((x) => ${say(`${theme} ${layout}: `)} + x);`));
    }
  }
  ok('both ways of reading it, in both themes: round icon chips of 26 and 22, and no edge cut off', !drawn.length, drawn.slice(0, 8).join('\n    '));

  await b.cold('/board');
  const says = await b.evaluate(`
    const words = (id) => document.querySelector('[data-item="' + id + '"]').innerText.split('\\n').map((s) => s.trim()).filter(Boolean);
    const amber = (id) => { const el = document.querySelector('[data-item="' + id + '"]'); const i = document.createElement('i'); i.style.color = 'var(--amber)'; el.append(i);
      const c = getComputedStyle(i).color; i.remove(); return [getComputedStyle(el).boxShadow.includes(c), el.querySelectorAll('.needs').length]; };
    const fold = document.querySelector('section[data-state=done] .dv-cb-cancelled');
    const before = !!document.querySelector('[data-item=i50]');
    fold.click(); await new Promise((r) => setTimeout(r, 60));
    return { words: words('i66'), asks: amber('i66'), waits: amber('i69'), runs: amber('i68'), before,
      after: !!fold.closest('section').querySelector('[data-item=i50]'),
      review: !!document.querySelector('section[data-state=in_progress] [data-item=i58] [aria-label="In review"]'),
      heads: [...document.querySelectorAll('.dv-cb-head')].map((h) => h.innerText.replace(/\\s+/g, ' ')) };`);
  ok('a card says its ref, its title and one row; what asks or waits is amber; Cancelled is folded under Done; review is in In progress',
    same(says, { words: ['QUI-66', 'Harden the identity layer: cookie prefix, CSRF check, MFA proof', 'identity', '</>'],
      asks: [true, 1], waits: [true, 1], runs: [false, 0], before: false, after: true, review: true,
      heads: ['Backlog 5', 'Queued 4', 'In progress 3', 'Done 2'] }), say(says));

  console.log('── the queue moves an item');
  await b.cold('/board');
  const before = await places();
  await b.evaluate(`
    window.__nodes = new Map([...document.querySelectorAll('[data-item]')].map((el) => [el.dataset.item, el]));
    window.__touched = [];
    new MutationObserver((list) => { for (const m of list) { const el = m.target.nodeType === 1 ? m.target : m.target.parentElement; const i = el.closest('[data-item]'); if (i) window.__touched.push(i.dataset.item); } })
      .observe(document.querySelector('.dv-cb-kanban'), { subtree: true, childList: true, attributes: true, characterData: true });
    window.__board.put('QUI-59', { column: 'in_progress', status: 'running' });`);
  const took = await b.evaluate(`const t0 = performance.now();
    while (performance.now() - t0 < 6000 && !document.querySelector('section[data-state=in_progress] [data-item=i59]')) await new Promise((r) => setTimeout(r, 50));
    return performance.now() - t0;`);
  const shifted = moved(before, await places());
  const redrawn = await b.evaluate(`return [...window.__touched, ...[...window.__nodes].filter(([id, el]) => id !== 'i59' && !el.isConnected).map(([id]) => id)];`);
  ok('it changes column within one poll, and nothing else moves or is drawn again',
    took < 5000 && same(shifted, ['i59']) && !redrawn.length, say({ took: Math.round(took), shifted, redrawn }));
  const polls = await b.evaluate(`
    const n = () => window.__asked.filter((a) => a.type === 'board.snapshot').length;
    const hide = (on) => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => on }); document.dispatchEvent(new Event('visibilitychange')); };
    hide(true); const at = n(); await new Promise((r) => setTimeout(r, 4600)); const hidden = n() - at;
    hide(false); await new Promise((r) => setTimeout(r, 100));
    return { hidden, back: n() - at, since: window.__asked.filter((a) => a.type === 'board.snapshot').at(-1).data.since };`);
  ok('a tab that is not in front asks nothing, and asks at once when it is again, with the rev it has',
    same(polls, { hidden: 0, back: 1, since: 2 }), say(polls));

  console.log('── the drag');
  await b.cold('/board', { fixture: 'member' });
  const start = await places();
  const liftable = await b.evaluate(`return [...document.querySelectorAll('[data-item][draggable]')].map((el) => el.dataset.item);`);
  const others = [await drag('i62', 'section[data-state=done]'), await drag('i64', 'section[data-state=done]')];
  ok('somebody who is not the admin cannot pick up the agent’s items or another person’s',
    same(liftable, ['i67', 'i65']) && same(others, [false, false]) && !(await asked('board.item.move')).length, say({ liftable, others }));
  const lifted = await drag('i67', '[data-item="i60"]');
  const landed = await columns();
  ok('…and their own goes where it is let go, with nothing moving until it is',
    lifted && drag.over.aim && !moved(start, drag.over.places).length && same(landed.queued, ['i62', 'i61', 'i67', 'i60', 'i59'])
    && same(await asked('board.item.move'), [{ item_id: 'i67', column: 'queued', position: 2 }]),
    say({ lifted, over: moved(start, drag.over?.places ?? {}), queued: landed.queued, sent: await asked('board.item.move') }));
  await wait(400);
  const [stood, order] = [await places(), await columns()];
  await b.evaluate('window.__board.refusing = true;');
  await drag('i67', '[data-item="i49"]');
  await wait(500);
  ok('a refused drop puts the card back where it was, and moves nothing else',
    (await asked('board.item.move')).length === 2 && same(await columns(), order) && !moved(stood, await places()).length,
    say({ now: await columns(), moved: moved(stood, await places()) }));

  console.log('── quick create');
  await b.cold('/board', { theme: 'light', fixture: 'long' });
  await b.evaluate(`document.querySelector('section[data-state=ice_box] .cards').scrollTop = 900; await new Promise((r) => setTimeout(r, 200));`);
  const read = await places();
  await click('section[data-state=ice_box] .dv-cb-head button');
  await wait(200);
  await type('Pick the colour of the door');
  await picture('board-create-light');
  const chips = await b.evaluate(`return [...document.querySelectorAll('.dv-cb-new .chips > *')].map((el) => el.innerText.replace(/\\s+/g, ' ').trim());`);
  await key('Enter', 13);
  await wait(500);
  const top = (await columns()).ice_box[0];
  // Only the column it went to grew, and above what is being read of it.
  ok('Enter puts it at the top of its column, and what was being read stays where it was',
    same(chips, ['Q Quire', 'Person Agent', 'A Ada', 'Backlog', 'Medium', 'Labels']) && top === 'i70' && !moved(read, await places()).length,
    say({ chips, top, moved: moved(read, await places()).slice(0, 6) }));
  await b.cold('/board', { fixture: 'member' });
  await click('section[data-state=done] .dv-cb-head button');
  await wait(200);
  await type('A quiet corner');
  const backlog = await b.evaluate(`const c = document.querySelector('[data-chip=State]'); return [c.innerText.trim(), c.tagName, c.querySelectorAll('button').length];`);
  await key('Enter', 13);
  await wait(400);
  ok('somebody who is not the admin writes into the Backlog and nowhere else',
    same(backlog, ['Backlog', 'SPAN', 0]) && (await asked('board.item.create'))[0]?.column === 'ice_box' && (await columns()).ice_box[0] === 'i70', say(backlog));

  // A title the queue will not file: one more field, only there.
  await b.cold('/board');
  await click('.dv-cb-add');
  await wait(200);
  await type(TURKISH);
  const field = () => b.evaluate(`return !!document.querySelector('[name=ticket_title]');`);
  const person = await field();
  await click('.dv-cb-new .who button:last-child');
  await wait(60);
  const agent = await field();
  await key('Escape', 27); // what is written is not thrown away
  const kept = await field();
  await click('.dv-cb-new .dv-btn--ghost');
  await drag('i63', '[data-item="i68"]');
  await wait(300);
  const asks = await b.evaluate(`return document.activeElement?.name;`);
  await type('Simplify the payment page');
  await key('Enter', 13);
  await wait(500);
  ok('the agent’s item with a title that is not English asks for an English one, when it is made and when it is dragged to it',
    same([person, agent, kept], [false, true, true]) && asks === 'ticket_title'
    && same(await asked('board.item.update'), [{ item_id: 'i63', ticket_title: 'Simplify the payment page' }])
    && (await columns()).in_progress.includes('i63'), say({ person, agent, kept, asks, now: await columns() }));

  console.log('── the liquid');
  await b.cold('/board');
  const still = await places();
  const other = async () => { await click('.dv-cb-tab[aria-pressed=false]'); await wait(900); };
  const slid = await watch(async () => {
    const f = await poured('.dv-cb-toggle', '.dv-cb-tab:last-child');
    const [from, to] = [f[0], f.at(-1)];
    return { there: to.left > from.left + 40, between: f.some((x) => x.left > from.left + 4 && x.right < to.right - 4) };
  }, other);
  await other();
  const grown = {};
  const under = [];
  for (const name of ['filters', 'display']) {
    const shut = () => b.evaluate(`document.querySelector('[data-menu=${name}] button').click(); await new Promise((r) => setTimeout(r, 900));`);
    grown[name] = await watch(async () => {
      const f = await poured(`[data-menu=${name}]`, `[data-menu=${name}] button`);
      const [pill, menu] = [f[0], f.at(-1)];
      return {
        // Down and right from the pill's own corner, through sizes between the two.
        corner: f.every((x) => Math.abs(x.left - pill.left) < 3 && Math.abs(x.top - pill.top) < 3),
        between: f.some((x) => x.bottom > pill.bottom + 8 && x.bottom < menu.bottom - 8),
        open: menu.bottom - menu.top > 120 && menu.right - menu.left > 200,
      };
    }, shut);
    under.push(...moved(still, await places()));
    await picture(`board-${name}-dark`);
    await shut();
  }
  const all = { corner: true, between: true, open: true };
  ok('the toggle’s ground slides, and Filters and Display grow out of their pills with nothing under them moving',
    same(slid, { there: true, between: true }) && same(grown, { filters: all, display: all }) && !under.length,
    say({ slid, grown, under }));
  await b.page('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await b.cold('/board');
  const calm = await b.evaluate(`
    const two = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const at = (s) => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left, r.width, r.height].map(Math.round).join(' '); };
    const out = { liquid: document.querySelectorAll('.dv-cb-top [data-gooey-svg]').length };
    document.querySelector('.dv-cb-tab:last-child').click(); await two();
    const left = (s) => document.querySelector(s).getBoundingClientRect().left;
    out.slid = Math.abs(left('.dv-cb-ground') - left('.dv-cb-tab:last-child')) < 1;
    document.querySelector('[data-menu=filters] button').click(); await two();
    const menu = document.querySelector('[data-menu=filters] .dv-cb-menu');
    const box = at('[data-menu=filters] .dv-cb-box');
    out.shown = getComputedStyle(menu).opacity === '1' && menu.getBoundingClientRect().height > 100;
    await new Promise((r) => setTimeout(r, 400));
    out.settled = box === at('[data-menu=filters] .dv-cb-box');
    return out;`);
  await b.page('Emulation.setEmulatedMedia', { features: [] });
  ok('with motion turned down they switch at once', same(calm, { liquid: 0, slid: true, shown: true, settled: true }), say(calm));

  console.log('── what is remembered');
  await b.cold('/board');
  const press = (menu, text) => b.evaluate(`[...document.querySelectorAll('[data-menu=${menu}] .dv-cb-menu button')].find((x) => x.innerText.trim().startsWith(${say(text)})).click(); await new Promise((r) => setTimeout(r, 60));`);
  await click('[data-menu=filters] button');
  await press('filters', 'Priority');
  await press('filters', 'High');
  await click('[data-menu=filters] button');
  await wait(900);
  await click('[data-menu=display] button');
  await press('display', 'Last updated');
  await press('display', 'Labels');
  const shows = async () => ({ ...await columns(), labels: await b.evaluate(`return document.querySelectorAll('.dv-cb .label').length;`),
    set: await b.evaluate(`return !!document.querySelector('[data-menu=filters] .dv-cb-box .dv-cb-set');`) });
  const chosen = await shows();
  await b.reload();
  ok('Filters and Display are as they were after a reload',
    same(chosen, { ice_box: ['i63'], queued: ['i61'], in_progress: ['i66', 'i68'], done: ['i48'], labels: 0, set: true })
    && same(await shows(), chosen), say({ chosen, after: await shows() }));

  const problems = b.drain();
  ok('no console errors on the way', !problems.length, problems.join('\n    '));
} finally {
  b.close();
}
process.exit(done());
