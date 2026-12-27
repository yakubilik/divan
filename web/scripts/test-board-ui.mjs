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
/** How far apart two computed colours are: the smallest step of the three
 *  channels, so every one of them has moved at least that far. */
const apart = (a, c) => {
  const [x, y] = [a, c].map((v) => (String(v).match(/[\d.]+/g) ?? []).map(Number));
  return Math.min(...[0, 1, 2].map((i) => Math.abs(x[i] - y[i])));
};
/** A step a person sees between two surfaces of the board, on either theme. */
const STEP = 8;
/** How much lighter one computed colour is than another: the smallest rise of
 *  the three channels, below zero where any of them is darker. */
const above = (a, c) => {
  const [x, y] = [a, c].map((v) => (String(v).match(/[\d.]+/g) ?? []).map(Number));
  return Math.min(...[0, 1, 2].map((i) => x[i] - y[i]));
};

// ── reading the page, and a hand on it ──────────────────────────────────────

/** Where everything on the board stands: each item's number and box, and the
 *  boxes of what is over it. */
const places = () => b.evaluate(`
  const box = (el) => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round).join(' '); };
  const out = {};
  for (const el of document.querySelectorAll('[data-item]')) out[el.dataset.item] = box(el);
  for (const el of document.querySelectorAll('.dv-cb-crumbs, .dv-cb-top h1, .dv-cb-toggle, .dv-cb-slot, .dv-cb-add, .dv-cb-head')) out[el.className + el.textContent.replace(/\\d+$/, '')] = box(el);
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
    drag.over = { places: await places(), aim: await b.evaluate(`return !!document.querySelector('[data-aim]');`),
      // The aim line, and the lane it is drawn on.
      line: await b.evaluate(`const el = document.querySelector('[data-aim]');
        if (!el) return null;
        const line = getComputedStyle(el, el.dataset.aim === 'after' ? '::after' : '::before');
        return { colour: line.backgroundColor, height: line.height, lane: getComputedStyle(el.closest('section')).backgroundColor };`) };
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
  ok('a computer whose daemon has no board says so, under the breadcrumb that still picks the computer',
    await b.evaluate(`return document.body.innerText.includes('No board on studio') && !!document.querySelector('.dv-cb-crumbs [data-chip=Computer] button');`));

  console.log('── laid out like Jira');
  /** Where the lanes stand on the page: whether there is a column of anything on the left, how far the
   *  lanes are from each edge and from the foot, whether they are equal, and whether the page scrolls sideways. */
  const across = () => b.evaluate(`
    const lanes = [...document.querySelectorAll('.dv-cb-col')].map((el) => el.getBoundingClientRect()), widths = lanes.map((l) => Math.round(l.width));
    const k = document.querySelector('.dv-cb-kanban');
    return { column: !!document.querySelector('.dv-cb-projects, [data-whose]'), n: lanes.length, from: Math.round(lanes[0].left), to: Math.round(innerWidth - lanes.at(-1).right),
      equal: Math.max(...widths) - Math.min(...widths) <= 1, narrowest: Math.min(...widths), foot: Math.round(innerHeight - Math.max(...lanes.map((l) => l.bottom))),
      scrolls: k.scrollWidth > k.clientWidth + 1 };`);
  const spans = {};
  for (const width of [1863, 1440, 1280]) {
    await b.size(width, false);
    await b.cold('/board', { fixture: 'fleet' });
    spans[width] = await across();
  }
  await b.size(1100, false);
  await b.cold('/board');
  const tight = await across();
  await b.size(1440, false);
  const tabsAcross = {};
  for (const [tab, panel] of [['Summary', '.dv-cb-summary .dv-cb-panel'], ['Backlog', '.dv-cb-sprint .stack'], ['Sprints', '.dv-cb-table'], ['Roadmap', '.dv-cb-roadmap']]) {
    await b.cold('/board', { fixture: 'planned' });
    await b.evaluate(`[...document.querySelectorAll('.dv-cb-tabs button')].find((x) => x.textContent === ${say(tab)}).click(); await new Promise((r) => setTimeout(r, 500));`);
    tabsAcross[tab] = await b.evaluate(`const all = [...document.querySelectorAll(${say(panel)})].map((el) => el.getBoundingClientRect());
      return [Math.round(Math.min(...all.map((r) => r.left))), Math.round(innerWidth - Math.max(...all.map((r) => r.right)))];`);
  }
  const edge = (x) => !x.column && x.n === 5 && x.from === 24 && x.to === 24 && x.equal && x.foot === 16 && !x.scrolls;
  ok('the board page has no column on its left: the five lanes are equal, 24px from each edge and 16px from the foot of the window, at 1863, 1440 and 1280 wide; below 224px a lane they scroll sideways, and every other tab uses the width too',
    Object.values(spans).every(edge) && tight.scrolls && tight.narrowest >= 224 && !tight.column && Object.values(tabsAcross).every(([l]) => l === 24)
    // …to the right edge, less the room of a scrollbar where the page has one.
    && Object.values(tabsAcross).every(([, r]) => r >= 24 && r <= 40), say({ spans, tight, tabsAcross }));

  // 14 Dec 2026: four computers, two with long names, wrapped over three lines and out of the picker,
  // across the product's title. They are a menu now, and the line they are on stays one line.
  const fleet = async (width) => {
    await b.size(width, width < 600);
    await b.cold('/board', { fixture: 'fleet' });
    await b.evaluate(`document.querySelector('.dv-cb-crumbs [data-chip=Computer] button').click(); await new Promise((r) => setTimeout(r, 150));`);
    return b.evaluate(`
      const line = document.querySelector('.dv-cb-crumbs').getBoundingClientRect(), title = document.querySelector('.dv-cb-top h1').getBoundingClientRect();
      const menu = document.querySelector('.dv-menu'), at = menu.getBoundingClientRect(), items = [...menu.querySelectorAll('button')];
      return { names: items.map((el) => el.textContent.trim()), tallest: Math.max(...items.map((el) => Math.round(el.getBoundingClientRect().height))),
        oneLine: line.height <= 48 && line.bottom <= title.top + 1 && document.querySelector('.dv-cb-crumbs').scrollWidth <= line.width + 1,
        inside: at.left >= 0 && at.right <= innerWidth && at.bottom <= innerHeight, online: menu.querySelectorAll('.dv-dot--run').length };`);
  };
  const four = { many: await fleet(1440), few: await fleet(390) };
  // …and a hostname as long as the real ones: cut short with an ellipsis on the button and in its row, never over the product beside it.
  const long = async (width) => {
    await b.size(width, width < 600);
    await b.cold('/board', { fixture: 'fleet' });
    return b.evaluate(`
      const f = window.__fleet, s = f.getState(), slot = s.hosts.studio;
      f.setState({ hosts: { ...s.hosts, studio: { ...slot, info: { ...slot.info, name: 'Second-Build-Server-Office-Workstation-Pro-Two.local' } } } });
      await new Promise((r) => setTimeout(r, 200));
      const chips = [...document.querySelectorAll('.dv-cb-crumbs > * > button')].map((el) => el.getBoundingClientRect()), line = document.querySelector('.dv-cb-crumbs').getBoundingClientRect();
      document.querySelector('.dv-cb-crumbs [data-chip=Computer] button').click(); await new Promise((r) => setTimeout(r, 150));
      const row = document.querySelector('.dv-menu button .t'), menu = document.querySelector('.dv-menu').getBoundingClientRect();
      return { two: chips.length === 2, apart: chips[0].right <= chips[1].left + 1, inLine: chips[1].right <= line.right + 1,
        cut: row.scrollWidth > row.clientWidth, inside: menu.right <= innerWidth && menu.left >= 0 };`);
  };
  four.long = { many: await long(1440), few: await long(390) };
  const names = ['studio', 'mini', 'Navi-MacBook-Pro', 'Windows-Render-PC'];
  ok('four computers with long names are a menu on the breadcrumb, one to a line, the line itself staying one line over the title',
    [four.many, four.few].every((x) => same(x.names, names) && x.tallest <= 44 && x.oneLine && x.inside && x.online === 1)
    && [four.long.many, four.long.few].every((x) => x.two && x.apart && x.inLine && x.cut && x.inside), say(four));
  await b.size(1440, false);

  /** Pick `name` from the breadcrumb's list; whether the button of that list has the focus afterwards. */
  const pick = (chip, name) => b.evaluate(`document.querySelector('.dv-cb-crumbs [data-chip=${chip}] button').click(); await new Promise((r) => setTimeout(r, 100));
    [...document.querySelectorAll('.dv-menu button')].find((x) => x.querySelector('.t').textContent.trim() === ${say(name)}).click(); await new Promise((r) => setTimeout(r, 700));
    return document.activeElement === document.querySelector('.dv-cb-crumbs [data-chip=${chip}] button');`);
  await b.cold('/board', { fixture: 'fleet' });
  const computerFocus = await pick('Computer', 'Windows-Render-PC');
  const computer = await b.evaluate(`return { focus: window.__fleet.getState().focus, chip: document.querySelector('.dv-cb-crumbs [data-chip=Computer] button').textContent.trim(),
    says: document.body.innerText.includes('No answer from Windows-Render-PC') };`);
  computer.kept = computerFocus;
  await b.cold('/board');
  const was = await b.evaluate(`return document.querySelector('.dv-cb-top h1').textContent;`);
  const projectFocus = await pick('Project', 'Hush');
  const project = { was, focus: projectFocus, now: await b.evaluate(`return document.querySelector('.dv-cb-top h1').textContent;`),
    kept: await b.evaluate(`return JSON.parse(localStorage.getItem('rac.board')).studio.project;`) };
  await b.reload();
  project.after = await b.evaluate(`return document.querySelector('.dv-cb-top h1').textContent;`);
  // From the keyboard: Enter on the button opens the list, Esc puts it away and gives the button its focus back.
  await b.evaluate(`document.querySelector('.dv-cb-crumbs [data-chip=Project] button').focus();`);
  await key('Enter', 13);
  await wait(150);
  const opened = await b.evaluate(`return !!document.querySelector('.dv-menu');`);
  await key('Escape', 27);
  await wait(150);
  const keys = { opened, shut: await b.evaluate(`return !document.querySelector('.dv-menu');`),
    back: await b.evaluate(`return document.activeElement === document.querySelector('.dv-cb-crumbs [data-chip=Project] button');`) };
  ok('both selectors switch, and the focus stays on their button: the computer from its list, the product from its list and remembered after a reload; either opens from the keyboard and Esc puts it away with the focus back on its button',
    same(computer, { focus: 'Windows-Render-PC', chip: 'Windows-Render-PC', says: true, kept: true }) && same(project, { was: 'Quire', focus: true, now: 'Hush', kept: 'b-hush', after: 'Hush' })
    && same(keys, { opened: true, shut: true, back: true }), say({ computer, project, keys }));


  // A computer that stays "connecting" has no board to draw and nothing to say, and the breadcrumb is still the way back.
  await b.cold('/board', { fixture: 'fleet' });
  await b.evaluate(`const f = window.__fleet, s = f.getState();
    f.setState({ hosts: { ...s.hosts, 'Windows-Render-PC': { ...s.hosts['Windows-Render-PC'], status: 'connecting' } } }); await new Promise((r) => setTimeout(r, 100));`);
  await pick('Computer', 'Windows-Render-PC');
  const stuck = await b.evaluate(`return { loading: !!document.querySelector('[data-board=loading]'), crumbs: !!document.querySelector('.dv-cb-crumbs'),
    chip: document.querySelector('.dv-cb-crumbs [data-chip=Computer] button')?.textContent.trim() };`);
  await pick('Computer', 'studio');
  stuck.back = await b.evaluate(`return !document.querySelector('[data-board=loading]') && document.querySelector('.dv-cb-top h1')?.textContent === 'Quire';`);
  ok('a computer that stays connecting leaves a blank page with the breadcrumb on it, and studio can be picked again from it',
    same(stuck, { loading: true, crumbs: true, chip: 'Windows-Render-PC', back: true }), say(stuck));

  console.log('── the drawing');
  const drawn = [];
  for (const theme of ['light', 'dark']) {
    for (const layout of ['kanban', 'list']) {
      await b.cold('/board', { theme });
      if (layout === 'list') { await click('.dv-cb-tab:last-child'); await wait(900); }
      if (theme === 'light' || layout === 'list') await picture(`board-${layout === 'list' ? 'list-' : ''}${theme}`);
      drawn.push(...await b.evaluate(`
        const bad = [];
        // A state's mark is the glyph alone, 16px, with no circle or ring round it: on a card and in a row.
        const marks = [...document.querySelectorAll(${say(layout === 'list' ? '.dv-cb-row .dv-cb-mark' : '.dv-cb-card .dv-cb-mark')})];
        if (marks.length < ${layout === 'list' ? 14 : 28}) bad.push('only ' + marks.length + ' marks');
        for (const el of marks) {
          const s = getComputedStyle(el), r = el.getBoundingClientRect();
          if (s.boxShadow !== 'none' || s.borderTopStyle !== 'none' || s.backgroundColor !== 'rgba(0, 0, 0, 0)' || !el.querySelector('svg')) bad.push('a mark is drawn in a ring: ' + s.boxShadow);
          if (r.width !== 16 || r.height !== 16) bad.push('a mark is ' + r.width + 'x' + r.height);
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
        // A card is a step up from its lane; the list's box of rows is the plain card surface.
        const face = document.querySelector('.dv-cb-card, .dv-cb-list .stack');
        if (getComputedStyle(face).backgroundColor !== token(${say(layout === 'kanban' ? '--lane-card' : '--panel')})) bad.push('a card is not the token');
        if (getComputedStyle(document.getElementById('root')).backgroundColor !== token('--board-page')) bad.push('the page is not the token');
        return bad.map((x) => ${say(`${theme} ${layout}: `)} + x);`));
    }
  }
  ok('both ways of reading it, in both themes: bare 16px marks on a card and in a row, and no edge cut off', !drawn.length, drawn.slice(0, 8).join('\n    '));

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
      review: !!document.querySelector('section[data-state=review] [data-item=i58] [aria-label="In review"]'),
      heads: [...document.querySelectorAll('.dv-cb-head')].map((h) => h.innerText.replace(/\\s+/g, ' ')) };`);
  ok('a card says its title, its labels and its ref; what asks or waits is amber; Cancelled is folded under Done; what is being checked has its own In review column',
    same(says, { words: ['Harden the identity layer: cookie prefix, CSRF check, MFA proof', 'identity', 'QUI-66'],
      asks: [true, 1], waits: [true, 1], runs: [false, 0], before: false, after: true, review: true,
      heads: ['Backlog 5', 'Queued 4', 'In progress 2', 'In review 1', 'Done 2'] }), say(says));

  console.log('── a card, as Jira draws one');
  /** What is wrong with each card's layout: its title first; under it one grey
   *  line of labels, where it has any; and a foot with the state's glyph and the
   *  ref on the left and what waits, the priority and the assignee on the right. */
  const layout = () => b.evaluate(`
    const box = (el) => el.getBoundingClientRect();
    const token = (name) => { const i = document.createElement('i'); i.style.color = 'var(' + name + ')'; document.querySelector('.dv-cb').append(i); const c = getComputedStyle(i).color; i.remove(); return c; };
    const grey = token('--ink-3'), bad = [], all = document.querySelectorAll('.dv-cb-kanban .dv-cb-card');
    if (all.length < 12) bad.push('only ' + all.length + ' cards');
    for (const card of all) {
      const id = card.dataset.item, kids = [...card.children];
      const h3 = kids[0], labels = card.querySelector(':scope > .labels'), foot = card.querySelector(':scope > .foot');
      if (h3?.tagName !== 'H3') { bad.push(id + ': the title is not first'); continue; }
      if (!foot || kids.at(-1) !== foot || kids.length !== (labels ? 3 : 2)) { bad.push(id + ': ' + kids.map((k) => k.className || k.tagName).join(' ')); continue; }
      const title = parseFloat(getComputedStyle(h3).fontSize);
      if (title !== 14) bad.push(id + ': a title of ' + title + 'px');
      if (labels) {
        const s = getComputedStyle(labels), r = box(labels);
        if (s.color !== grey || parseFloat(s.fontSize) >= title || r.height > parseFloat(s.lineHeight) + 0.5 || r.top < box(h3).bottom - 0.5) bad.push(id + ': labels ' + s.color + ' ' + s.fontSize + ' ' + r.height);
      }
      const [mark, ref] = [foot.querySelector(':scope > .dv-cb-mark'), foot.querySelector(':scope > .ref')];
      const end = foot.querySelector(':scope > .end');
      const pri = end?.querySelector('.dv-cb-mark'), who = end?.querySelector('[data-who]');
      if (!mark || mark !== foot.firstElementChild || !ref || !end) { bad.push(id + ': the foot is ' + foot.innerHTML.slice(0, 80)); continue; }
      const rs = getComputedStyle(ref);
      if (rs.color !== grey || parseFloat(rs.fontSize) >= title) bad.push(id + ': a ref of ' + rs.color + ' ' + rs.fontSize);
      if (box(ref).top < box(labels ?? h3).bottom || box(mark).right > box(ref).left) bad.push(id + ': the ref is not beside the state, under the rest');
      if (!pri || box(pri).left < box(ref).right + 20 || (who && box(who).left < box(pri).right)) bad.push(id + ': priority and assignee are not on the right');
      if (Math.abs(box(end).right - (box(card).right - parseFloat(getComputedStyle(card).paddingRight))) > 1) bad.push(id + ': the right of the foot is not at the card’s edge');
    }
    return bad;`);
  const cards = [];
  for (const theme of ['dark', 'light']) {
    await b.cold('/board', { theme });
    cards.push(...(await layout()).map((x) => theme + ' ' + x));
  }
  const agentFoot = await b.evaluate(`const f = document.querySelector('[data-item=i66] .foot');
    return [f.querySelector('.ref').textContent, [...f.querySelector('.end').children].map((x) => x.className || x.dataset.who)];`);
  ok('title first, one grey line of labels, and a foot with the kind and the ref on the left, the amber dot, state, priority and assignee on the right',
    !cards.length && same(agentFoot, ['QUI-66', ['needs', 'dv-cb-mark', 'dv-cb-mark', 'agent']]), cards.slice(0, 8).concat(say(agentFoot)).join('\n    '));

  /** The Backlog of the longer board as the window shows it: how many cards
   *  are whole in it, how far apart they are, and how much room is in one. */
  await b.cold('/board', { fixture: 'long' });
  const dense = await b.evaluate(`
    const scroller = document.querySelector('section[data-state=ice_box] .cards'), view = scroller.getBoundingClientRect();
    const all = [...scroller.querySelectorAll('[data-stack] > .dv-cb-card')].map((el) => el.getBoundingClientRect());
    const s = getComputedStyle(scroller.querySelector('.dv-cb-card'));
    return { whole: all.filter((r) => r.top >= view.top - 0.5 && r.bottom <= view.bottom + 0.5).length,
      gaps: [...new Set(all.slice(1, 8).map((r, i) => Math.round(r.top - all[i].bottom)))],
      padding: [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft].map(parseFloat) };`);
  ok('at 1440x900 the Backlog shows six whole cards or more, 8 px apart, with no more than 12 px of room inside each',
    dense.whole >= 6 && dense.gaps.length === 1 && dense.gaps[0] === 8 && dense.padding.every((x) => x <= 12), say(dense));

  console.log('── who has it, and who it waits for');
  await b.cold('/board');
  const faces = await b.evaluate(`
    const face = (id) => {
      const w = document.querySelector('[data-item="' + id + '"] [data-who]'), a = w.firstElementChild, s = getComputedStyle(a);
      return { name: w.getAttribute('aria-label'), kind: w.dataset.who, round: s.borderRadius === '50%' || s.borderRadius === '999px', size: [a.offsetWidth, a.offsetHeight],
        glyph: a.querySelector('path')?.getAttribute('d')?.slice(0, 9) ?? '', letter: a.textContent, filled: s.backgroundColor !== 'rgba(0, 0, 0, 0)',
        ring: s.boxShadow !== 'none' || s.borderTopStyle === 'dashed' };
    };
    return { coder: face('i66'), verifier: face('i58'), person: face('i64'), nobody: face('i65') };`);
  ok('the agent is a quiet ring with a glyph (</> for the Coder, a tick for the Verifier), a person a filled disc with a letter, and nobody a dashed ring: all round and 22px',
    same(faces, {
      coder: { name: 'Coder', kind: 'agent', round: true, size: [22, 22], glyph: 'M5.5 4L2 ', letter: '', filled: false, ring: true },
      verifier: { name: 'Verifier', kind: 'agent', round: true, size: [22, 22], glyph: 'M3 8.5l3.', letter: '', filled: false, ring: true },
      person: { name: 'Ada', kind: 'person', round: true, size: [22, 22], glyph: '', letter: 'A', filled: true, ring: false },
      nobody: { name: 'Nobody', kind: 'nobody', round: true, size: [22, 22], glyph: '', letter: '', filled: false, ring: true },
    }), say(faces));
  const quiet = await b.evaluate(`
    const card = document.querySelector('[data-item=i49]'), open = document.querySelector('[data-item=i62]');
    return { ground: getComputedStyle(card).backgroundColor, weight: getComputedStyle(card.querySelector('h3')).fontWeight, openWeight: getComputedStyle(open.querySelector('h3')).fontWeight,
      marks: card.querySelectorAll('.end .dv-cb-mark').length, openMarks: open.querySelectorAll('.end .dv-cb-mark').length };`);
  ok('a finished card is quieter than an open one: no ground, a lighter title, and no priority',
    same(quiet, { ground: 'rgba(0, 0, 0, 0)', weight: '400', openWeight: '500', marks: 1, openMarks: 2 }), say(quiet));
  const waiting = {};
  for (const [name, fixture] of [['admin', 'busy'], ['member', 'member']]) {
    await b.cold('/board', { fixture });
    const onCard = await b.evaluate(`const c = document.querySelector('[data-item=i66]'); return { dot: c.querySelectorAll('.needs').length, words: c.querySelectorAll('.waiting').length };`);
    await click('.dv-cb-tab:last-child');
    await wait(900);
    waiting[name] = { onCard, onRow: await b.evaluate(`
      const amber = (() => { const i = document.createElement('i'); i.style.color = 'var(--amber)'; document.querySelector('.dv-cb').append(i); const c = getComputedStyle(i).color; i.remove(); return c; })();
      const rows = [...document.querySelectorAll('.dv-cb-row')].filter((r) => r.querySelector('.waiting'));
      return { rows: rows.map((r) => r.dataset.item), words: [...new Set(rows.map((r) => r.querySelector('.waiting').textContent))],
        amber: rows.every((r) => getComputedStyle(r.querySelector('.waiting')).color === amber && r.querySelector('.waiting .needs')) };`) };
  }
  ok('what an agent is asking is the amber dot and edge on a card, and “Waiting for you” in amber on a row: for the admin, who answers, and as who it waits for, for anybody else',
    same(waiting, {
      admin: { onCard: { dot: 1, words: 0 }, onRow: { rows: ['i66', 'i69'], words: ['Waiting for you'], amber: true } },
      member: { onCard: { dot: 1, words: 0 }, onRow: { rows: ['i66', 'i69'], words: ['Waiting for Ada'], amber: true } },
    }), say(waiting));

  console.log('── the column heads');
  const heads = {};
  for (const theme of ['dark', 'light']) {
    await b.cold('/board', { theme });
    heads[theme] = await b.evaluate(`
      const token = (name) => { const i = document.createElement('i'); i.style.color = 'var(' + name + ')'; document.querySelector('.dv-cb').append(i); const c = getComputedStyle(i).color; i.remove(); return c; };
      const lane = document.querySelector('.dv-cb-col');
      return [...document.querySelectorAll('.dv-cb-col .dv-cb-head')].map((h) => {
        const name = getComputedStyle(h.querySelector('h2')), n = h.querySelector('.n'), c = getComputedStyle(n);
        const add = h.querySelector('button[aria-label^="Add to"]'), review = h.closest('section').dataset.state === 'review';
        return name.textTransform === 'none' && name.color === token('--ink') && parseFloat(name.fontSize) === 14 && name.fontWeight === '600'
          && [...h.children].indexOf(h.querySelector('h2')) === 0 && n.previousElementSibling === h.querySelector('h2')
          && parseFloat(c.fontSize) === 12 && c.color === token('--ink-3') && (review ? !add : !!add && add.getBoundingClientRect().width === 32);
      });`);
  }
  ok('a lane’s head reads Backlog 5: its name in 14px semibold with nothing before it, the count in 12px grey beside it, and its + (In review has none: the queue puts items there)',
    same(heads, { dark: [true, true, true, true, true], light: [true, true, true, true, true] }), say(heads));

  console.log('── the lanes');
  /** Every kanban column: its colour against the page and against its cards,
   *  whether it is the board's whole height, and whether its head and cards are
   *  inside it. */
  const lanes = () => b.evaluate(`
    const box = (el) => el.getBoundingClientRect();
    const cols = box(document.querySelector('.dv-cb-kanban .cols'));
    return [...document.querySelectorAll('.dv-cb-col')].map((s) => {
      const r = box(s), st = getComputedStyle(s), head = box(s.querySelector('.dv-cb-head')), cards = box(s.querySelector('.cards'));
      const inside = (x) => x.left >= r.left && x.right <= r.right && x.top >= r.top && x.bottom <= r.bottom + 0.5;
      return {
        state: s.dataset.state, colour: st.backgroundColor, round: parseFloat(st.borderTopLeftRadius),
        tall: Math.abs(r.top - cols.top) < 1 && Math.abs(r.bottom - cols.bottom) < 1 && r.height > 300,
        head: inside(head) && head.top - r.top < 12 && box(s.querySelector('.dv-cb-head > :first-child')).left - r.left >= 8,
        cards: inside(cards) && [...s.querySelectorAll('.dv-cb-card')].every((c) => { const x = box(c); return x.left >= r.left + 8 && x.right <= r.right - 8; }),
        card: [...s.querySelectorAll('.dv-cb-card')].map((c) => getComputedStyle(c).backgroundColor),
        // Corners and outlines as the readability pass draws them: the lane's
        // --radius-md and a 1px ring of --glass-edge, a card's --radius-sm and the same ring.
        kept: (() => {
          const px = (name) => { const i = document.createElement('i'); i.style.cssText = 'display:block;width:var(' + name + ')'; s.append(i); const w = getComputedStyle(i).width; i.remove(); return w; };
          const edge = (() => { const i = document.createElement('i'); i.style.color = 'var(--glass-edge)'; s.append(i); const c = getComputedStyle(i).color; i.remove(); return c; })();
          return st.borderTopLeftRadius === px('--radius-md') && st.boxShadow === edge + ' 0px 0px 0px 1px' && st.borderTopStyle === 'none'
            && [...s.querySelectorAll('.dv-cb-card:not([data-needs])')].every((c) => { const x = getComputedStyle(c); return x.borderTopLeftRadius === px('--radius-sm') && x.boxShadow === edge + ' 0px 0px 0px 1px'; });
        })(),
      };
    });`);
  const page = () => b.evaluate(`return getComputedStyle(document.getElementById('root')).backgroundColor;`);
  /** What is wrong with the lanes as drawn: each a rounded panel a clear step
   *  off the page, the board's whole height, with its head and its cards inside
   *  it, and its cards a clear step off it. */
  const laneFaults = async (where) => {
    const [all, ground] = [await lanes(), await page()];
    const bad = all.length === 5 ? [] : [`${all.length} lanes`];
    for (const l of all) {
      if (!/^rgb\(/.test(l.colour) || above(l.colour, ground) < STEP) bad.push(`${l.state} is ${l.colour} on a page of ${ground}`);
      if (!l.kept) bad.push(`${l.state}: its corners or outlines are not the design's`);
      if (l.round < 12) bad.push(`${l.state} has square corners`);
      if (!l.tall) bad.push(`${l.state} is not the board's height`);
      if (!l.head || !l.cards) bad.push(`${l.state}: ${l.head ? '' : 'the head'} ${l.cards ? '' : 'the cards'} outside it`);
      // An open card is a step lighter than its lane; a finished one has no ground of its own.
      for (const c of l.card) if (/^rgb\(/.test(c) && above(c, l.colour) < 4) bad.push(`${l.state}: a card of ${c} on ${l.colour}`);
    }
    return bad.map((x) => `${where}: ${x}`);
  };
  /** A card under the pointer, against its lane and against how it was. */
  const hover = async (id) => {
    const at = await b.evaluate(`const r = document.querySelector('[data-item="${id}"]').getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + 12 };`);
    const read = `const el = document.querySelector('[data-item="${id}"]'); return [getComputedStyle(el).backgroundColor, getComputedStyle(el.closest('section')).backgroundColor];`;
    const [rest] = await b.evaluate(read);
    await b.page('Input.dispatchMouseEvent', { type: 'mouseMoved', ...at });
    await wait(120);
    const [under, lane] = await b.evaluate(read);
    await b.page('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 4, y: 4 });
    await wait(60);
    return { fromLane: apart(under, lane), changed: under !== rest };
  };
  const laneBad = [];
  const looks = {};
  for (const theme of ['dark', 'light']) {
    await b.cold('/board', { theme });
    laneBad.push(...await laneFaults(theme));
    looks[theme] = await b.evaluate(`
      const amber = (() => { const i = document.createElement('i'); i.style.color = 'var(--amber)'; document.querySelector('.dv-cb').append(i); const c = getComputedStyle(i).color; i.remove(); return c; })();
      const el = document.querySelector('[data-item=i66]');
      return { amber, edge: getComputedStyle(el).boxShadow, lane: getComputedStyle(el.closest('section')).backgroundColor };`);
    looks[theme].hover = await hover('i62');
  }
  const edges = Object.entries(looks).filter(([, l]) => !l.edge.includes(l.amber) || apart(l.amber, l.lane) < 40 || l.hover.fromLane < 4 || !l.hover.changed);
  ok('every column is a lane, a rounded panel a clear step lighter than the page in both themes, the board’s whole height, with its head and cards inside it, and the design’s corners and outlines',
    !laneBad.length, laneBad.join('\n    '));
  ok('…and the open cards on it are a step lighter (whiter by day) than it: at rest, under the pointer, and with the amber edge of one that needs somebody',
    !edges.length, say(looks));

  /** The colours the window shows at these points, read off a screenshot:
   *  what is painted there, with anything laid over a surface's own colour
   *  (the page's light at the top), which getComputedStyle does not see. */
  const painted = async (points) => {
    const { data } = await b.page('Page.captureScreenshot', { format: 'png' });
    return b.evaluate(`
      const img = new Image(); img.src = 'data:image/png;base64,${data}'; await img.decode();
      const c = document.createElement('canvas'); c.width = img.width; c.height = img.height;
      const g = c.getContext('2d', { willReadFrequently: true }); g.drawImage(img, 0, 0);
      return ${say(points)}.map(([x, y]) => [...g.getImageData(Math.round(x), Math.round(y), 1, 1).data.slice(0, 3)]);`);
  };
  /** The page in the gap between the two middle lanes, and each of those lanes
   *  beside it, near the top of the lanes (10 and 40 px down) and near their
   *  foot, as painted. */
  const gapAndLanes = async () => {
    const rows = await b.evaluate(`
      const q = document.querySelector('section[data-state=queued]').getBoundingClientRect();
      const p = document.querySelector('section[data-state=in_progress]').getBoundingClientRect();
      const gap = (q.right + p.left) / 2;
      return [['top+10', q.top + 10], ['top+40', q.top + 40], ['foot-24', q.bottom - 24]]
        .map(([at, y]) => ({ at, points: [[gap, y], [q.right - 7, y], [p.left + 7, y]] }));`);
    const colours = await painted(rows.flatMap((r) => r.points));
    return rows.map((r, i) => {
      const [page, queued, progress] = colours.slice(i * 3, i * 3 + 3);
      const rise = (lane) => Math.min(...[0, 1, 2].map((c) => lane[c] - page[c]));
      return { at: r.at, page, queued, progress, step: Math.min(rise(queued), rise(progress)) };
    });
  };
  const sampled = {};
  for (const theme of ['dark', 'light']) {
    await b.cold('/board', { theme });
    sampled[theme] = await gapAndLanes();
  }
  await b.cold('/p/quire/board', { theme: 'light' });
  const elsewhere = await b.evaluate(`return getComputedStyle(document.getElementById('root'), '::before').display !== 'none';`);
  const flat = Object.entries(sampled).flatMap(([theme, rows]) => rows.filter((r) => r.step < STEP).map((r) => `${theme} ${r.at}: ${say(r)}`));
  ok('as painted, from the top of the middle lanes to their foot, each lane is a clear step lighter than the page beside it in every channel, in both themes, while other screens keep the page’s top light',
    !flat.length && elsewhere, flat.join('\n    ') || say({ sampled, elsewhere }));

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
  const aimed = drag.over?.line;
  ok('…and their own goes where it is let go, with nothing moving until it is, along a line that stands out from the lane',
    lifted && drag.over.aim && !!aimed && apart(aimed.colour, aimed.lane) >= 40 && aimed.height === '2px' && !moved(start, drag.over.places).length && same(landed.queued, ['i62', 'i61', 'i67', 'i60', 'i59'])
    && same(await asked('board.item.move'), [{ item_id: 'i67', column: 'queued', position: 2 }]),
    say({ lifted, aimed, over: moved(start, drag.over?.places ?? {}), queued: landed.queued, sent: await asked('board.item.move') }));
  await wait(400);
  const [stood, order] = [await places(), await columns()];
  await b.evaluate('window.__board.refusing = true;');
  await drag('i67', '[data-item="i49"]');
  await wait(500);
  ok('a refused drop puts the card back where it was, and moves nothing else',
    (await asked('board.item.move')).length === 2 && same(await columns(), order) && !moved(stood, await places()).length,
    say({ now: await columns(), moved: moved(stood, await places()) }));

  // A lane with nothing in it is still a lane, and a card let go anywhere in it,
  // far below where its first card would be, lands there.
  await b.cold('/board', { theme: 'light' });
  await b.evaluate(`for (const ref of ['QUI-66', 'QUI-68', 'QUI-58']) window.__board.put(ref, { column: 'done' });`);
  const emptied = await b.evaluate(`const t0 = performance.now(), any = () => document.querySelector('section[data-state=in_progress] [data-item]');
    while (performance.now() - t0 < 6000 && any()) await new Promise((r) => setTimeout(r, 50));
    return !any();`);
  const bare = (await lanes()).find((l) => l.state === 'in_progress');
  const bareBad = await laneFaults('empty');
  await picture('board-empty-lane-light');
  const into = await drag('i67', 'section[data-state=in_progress]', 0.75);
  const inEmpty = drag.over?.line;
  await wait(300);
  ok('an empty column is still a lane the board’s whole height, and a card let go low down in it lands in it',
    emptied && bare?.tall && !bareBad.length && into && !!inEmpty && apart(inEmpty.colour, inEmpty.lane) >= 40
    && same((await columns()).in_progress, ['i67'])
    && same((await asked('board.item.move')), [{ item_id: 'i67', column: 'in_progress', position: 0 }]),
    say({ emptied, bare, bareBad, into, inEmpty, now: await columns(), sent: await asked('board.item.move') }));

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
    same(chips, ['Q Quire', 'Person Agent', 'A Ada', 'Backlog', 'Task', 'Medium', 'Labels']) && top === 'i70' && !moved(read, await places()).length,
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

  // A title in the owner's language is filed as it is: no second, English one is asked for.
  await b.cold('/board');
  await click('.dv-cb-add');
  await wait(200);
  await type(TURKISH);
  await click('.dv-cb-new .who button:last-child');
  await wait(60);
  const fields = await b.evaluate(`return document.querySelectorAll('.dv-cb-new input').length;`);
  await click('.dv-cb-new .dv-btn--ghost');
  await drag('i63', '[data-item="i68"]');
  await wait(500);
  ok('the agent’s item with a title in the owner’s language is made and dragged to it without asking for an English one',
    fields === 1 && same(await asked('board.item.update'), [])
    && (await asked('board.item.move')).some((m) => m.item_id === 'i63' && m.column === 'in_progress')
    && (await columns()).in_progress.includes('i63'), say({ fields, now: await columns() }));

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
    const out = { liquid: document.querySelectorAll('.dv-cb-tools [data-gooey-svg]').length };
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
    same(chosen, { ice_box: ['i63'], queued: ['i61'], in_progress: ['i66', 'i68'], review: [], done: ['i48'], labels: 0, set: true })
    && same(await shows(), chosen), say({ chosen, after: await shows() }));

  console.log('── the summary');
  const tabTo = async (name) => {
    await b.evaluate(`[...document.querySelectorAll('.dv-cb-tabs button')].find((x) => x.textContent === ${say(name)}).click();`);
    await wait(500);
  };
  const shown = () => b.evaluate(`return { tab: document.querySelector('.dv-cb-tabs [aria-current=page]')?.textContent,
    rows: [...document.querySelectorAll('.dv-cb-plan-row')].map((r) => r.dataset.item).sort(),
    dot: !!document.querySelector('[data-menu=filters] .dv-cb-set') };`);
  for (const theme of ['light', 'dark']) {
    await b.cold('/board', { theme });
    await tabTo('Backlog');
    const all = (await shown()).rows;
    await tabTo('Summary');
    await click('.dv-cb-summary [data-type-row=task]');
    await wait(500);
    const tasks = await shown();
    await picture(`backlog-tasks-${theme}`);
    await tabTo('Summary');
    // Only the types there are: this board has no epics, so there is no row of zeros for them.
    const types = await b.evaluate(`return [...document.querySelectorAll('.dv-cb-summary [data-type-row]')].map((r) => r.dataset.typeRow);`);
    ok(`${theme}: a type on the summary opens the backlog with only that type, and a type there is none of has no row`,
      tasks.tab === 'Backlog' && tasks.dot && all.length > 0 && same(tasks.rows, all) && same(types, ['task']), say({ tasks, types }));

    await tabTo('Summary');
    await click('.dv-cb-summary [data-open-item=o1]');
    await wait(700);
    const peek = () => b.evaluate(`const p = document.querySelector('[data-open-peek]');
      return p && { id: p.dataset.openPeek, title: p.querySelector('h1')?.textContent, body: p.querySelector('.said')?.textContent,
        said: [...p.querySelectorAll('.lines li .text')].map((x) => x.textContent), box: !!p.querySelector('textarea'),
        state: p.querySelector('.state .t')?.textContent };`);
    const o1 = await peek();
    await picture(`open-item-${theme}`);
    ok(`${theme}: an open item on the summary opens over the board, with its words, its thread and a box to say something`,
      o1?.id === 'o1' && o1.title === 'Payment provider token' && /provider console/.test(o1.body ?? '')
      && same(o1.said, ['Asked for access.']) && o1.box && o1.state === 'blocked', say(o1));
    await key('Escape', 27);
    await wait(300);
    ok(`${theme}: Esc closes it`, !(await peek()));
  }
  await b.cold('/board', { fixture: 'member' });
  await tabTo('Summary');
  await click('.dv-cb-summary [data-open-item=o2]');
  await wait(700);
  const theirs = await b.evaluate(`const p = document.querySelector('[data-open-peek]');
    return p && { title: p.querySelector('h1')?.textContent, box: !!p.querySelector('textarea'), chip: !!p.querySelector('.state button') };`);
  ok('somebody who is not the admin reads an open item and has nothing to press', same(theirs, { title: 'Domain transfer', box: false, chip: false }), say(theirs));

  console.log('── what has something in it');
  await b.cold('/board', { fixture: 'planned' });
  await tabTo('Summary');
  const planned = await b.evaluate(`
    const p = document.querySelector('.dv-cb-panel.sprint');
    return { sprint: p?.querySelector('h2')?.textContent, progress: p?.querySelector('.progress b')?.textContent,
      legend: [...(p?.querySelectorAll('.legend span') ?? [])].map((x) => x.textContent),
      types: [...document.querySelectorAll('[data-type-row]')].map((x) => x.dataset.typeRow + ' ' + x.querySelector('.num').textContent) };`);
  ok('the summary says the sprint that is running, how far it is and what is left, and a type only where there is one',
    same(planned, { sprint: 'Sprint 1', progress: '2 of 9 done', legend: ['4 to do', '3 in progress', '2 done'], types: ['epic 1', 'task 15'] }), say(planned));
  await tabTo('Backlog');
  const counted = await b.evaluate(`return [...document.querySelectorAll('.dv-cb-sprint > header')].map((h) => h.querySelector('h2').textContent + ': ' + (h.querySelector('.counts')?.textContent ?? ''));`);
  ok('a section of the backlog says what is in it in words, not in bare numbers',
    same(counted, ['Sprint 1: 4 to do · 3 in progress · 2 done', 'Backlog: 5 to do']), say(counted));
  await tabTo('Roadmap');
  const road = await b.evaluate(`
    const count = document.querySelector('.dv-cb-roadmap .count'), line = document.querySelector('.dv-cb-roadmap .today');
    const c = count.getBoundingClientRect(), l = line.getBoundingClientRect();
    const at = document.elementFromPoint(l.left + l.width / 2, c.top + c.height / 2);
    return { text: count.textContent, across: l.left >= c.left && l.left <= c.right, readable: count.contains(at),
      high: +getComputedStyle(count).zIndex > +getComputedStyle(line).zIndex };`);
  ok('on the roadmap the line for today passes behind a bar’s count and not over it',
    same(road, { text: '4/5', across: true, readable: true, high: true }), say(road));
  await b.cold('/board');
  const empties = {};
  for (const tab of ['Sprints', 'Roadmap', 'Meetings']) {
    await tabTo(tab);
    empties[tab] = await b.evaluate(`const box = document.querySelector('.dv-cb-empty');
      return { box: !!box, title: box?.querySelector('h2')?.textContent, action: box?.querySelector('.dv-cb-add')?.textContent, head: !!document.querySelector('.dv-cb-top .dv-cb-add') };`);
  }
  await click('.dv-cb-empty .dv-cb-add');
  await wait(200);
  empties.opens = await b.evaluate(`return document.querySelector('[role=dialog]')?.getAttribute('aria-label');`);
  ok('a tab with nothing in it says so in one box the size of the rest of the page, with the one thing to do there and none in the head',
    same(empties, { Sprints: { box: true, title: 'No sprints yet', action: 'New sprint', head: false },
      Roadmap: { box: true, title: 'No epics yet', action: 'Epic', head: false },
      Meetings: { box: true, title: 'No meetings yet', action: 'New meeting', head: false }, opens: 'New meeting' }), say(empties));

  console.log('── the type');
  /** The smallest text on the page, among what a person can see. */
  const smallest = () => b.evaluate(`
    let min = Infinity, where = '';
    for (const el of document.querySelectorAll('#root *')) {
      const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
      const r = el.getBoundingClientRect();
      if (!own || r.width <= 1 || r.height <= 1 || getComputedStyle(el).visibility === 'hidden') continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (size < min) { min = size; where = el.className || el.tagName; }
    }
    return { min, where };`);
  const sizes = [];
  for (const theme of ['dark', 'light']) {
    for (const [name, open] of [['kanban', null], ['list', () => click('.dv-cb-tab:last-child')], ['summary', () => tabTo('Summary')], ['backlog', () => tabTo('Backlog')],
      ['roadmap', () => tabTo('Roadmap')], ['sprints', () => tabTo('Sprints')], ['meetings', () => tabTo('Meetings')]]) {
      await b.cold('/board', { theme, fixture: 'planned' });
      if (open) { await open(); await wait(800); }
      const { min, where } = await smallest();
      if (min < 12) sizes.push(`${theme} ${name}: ${min}px in ${where}`);
    }
  }
  await b.size(390, true);
  for (const [name, open] of [['kanban', null], ['backlog', () => tabTo('Backlog')], ['summary', () => tabTo('Summary')]]) {
    await b.cold('/board', { fixture: 'planned' });
    if (open) { await open(); await wait(800); }
    const { min, where } = await smallest();
    if (min < 12) sizes.push(`phone ${name}: ${min}px in ${where}`);
  }
  await b.size(1440, false);
  ok('nothing on the board, in either theme, on any tab and on a phone, is set below 12px', !sizes.length, sizes.join('\n    '));

  console.log('── the phone');
  await b.size(390, true);
  const narrow = [];
  for (const theme of ['dark', 'light']) {
    await b.cold('/board', { theme });
    narrow.push(...await laneFaults(`${theme} phone`));
    await picture(`board-phone-${theme}`);
  }
  await click('.dv-cb-tab:last-child');
  await wait(900);
  const rows = await b.evaluate(`return { rows: document.querySelectorAll('.dv-cb-list .dv-cb-row').length, lanes: document.querySelectorAll('.dv-cb-col').length,
    wide: document.querySelector('.dv-cb-list').scrollWidth > innerWidth };`);
  await picture('board-list-phone-light');
  await b.cold('/board');
  const phone = await b.evaluate(`
    const box = (el) => el.getBoundingClientRect(), one = (s) => box(document.querySelector(s));
    const head = one('header'), back = one('.dv-back'), machines = one('[data-sys=machines]'), menu = one('.dv-menu-btn');
    const crumbs = one('.dv-cb-crumbs'), chips = [...document.querySelectorAll('.dv-cb-crumbs button')].map(box), title = one('.dv-cb-top'), add = one('.dv-cb-top .dv-cb-add');
    const tabs = document.querySelector('.dv-cb-tabs'), bar = box(tabs), tools = [...document.querySelectorAll('.dv-cb-tools .dv-cb-slot, .dv-cb-tools .dv-cb-chipslot, .dv-cb-tools .dv-cb-toggle')].map(box);
    const toolbar = one('.dv-cb-tools'), lane = one('.dv-cb-col');
    return { topLine: head.height <= 60 && back.right <= machines.left + 1 && machines.right <= menu.left + 1,
      order: crumbs.bottom <= title.top + 1 && title.bottom <= bar.top + 1 && bar.bottom <= toolbar.top + 1 && toolbar.bottom <= lane.top,
      crumbsRow: chips.length === 2 && chips.every((c) => Math.abs(c.top - chips[0].top) <= 1) && crumbs.right <= innerWidth,
      titleRow: add.right <= innerWidth && add.left > one('.dv-cb-top h1').right - 1,
      tabsRow: [...tabs.children].every((t) => box(t).height === 44 && box(t).top === box(tabs.children[0]).top) && tabs.scrollWidth > tabs.clientWidth,
      toolsRow: tools.length >= 3 && tools.every((t) => Math.abs(t.top + t.height / 2 - (tools[0].top + tools[0].height / 2)) <= 1) && tools.at(-1).right <= innerWidth,
      high: lane.top < 280 };`);
  ok('on a phone the order is the same and compact: the line on top, the breadcrumb on one line, the title with its button, the tabs scrolling along in one row, the tools in one row of 44px buttons, and the board starting high',
    same(phone, { topLine: true, order: true, crumbsRow: true, titleRow: true, tabsRow: true, toolsRow: true, high: true }), say(phone));
  await b.size(1440, false);
  ok('at a phone’s width the lanes are the same lanes, scrolled sideways, and the list is still rows',
    !narrow.length && same(rows, { rows: 14, lanes: 0, wide: true }), narrow.concat(say(rows)).join('\n    '));

  const problems = b.drain();
  ok('no console errors on the way', !problems.length, problems.join('\n    '));
} finally {
  b.close();
}
process.exit(done());
