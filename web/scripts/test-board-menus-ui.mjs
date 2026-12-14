#!/usr/bin/env node
/** Every menu and chip on the company board stays inside the window and inside
 *  its panel, whatever the length of its labels:
 *
 *      CHROME=/path/to/a/browser node scripts/test-board-menus-ui.mjs
 *
 *  Checks:
 *    1. With a long non-ASCII epic title (ticket #182) and item peek open at
 *       1440x900 and 1024x768, the Epic menu opens inside 0..innerWidth and
 *       0..innerHeight, long labels end in an ellipsis, and show full text on
 *       hover (`title`).
 *    2. In the peek's Details column, Epic, Parent and Project chips/values
 *       with long names end in an ellipsis and never extend past the Details
 *       box's right edge.
 *    3. Every other board menu (Filters + every subpage, Display, New item
 *       dialog chips, Backlog/Sprints/Roadmap/Meetings menus, top-bar popovers)
 *       opened at 1440x900 and 390x844 — including next to the right and bottom
 *       edges of the window — stays strictly inside 0..innerWidth and
 *       0..innerHeight.
 *    4. `walk-audit.js` passes across dark/light at 1440x900 and 390x844.
 */
import { AUDIT } from './walk-audit.js';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('board-menus-ui');
const say = (v) => JSON.stringify(v);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// audit: language-data — long epic title from ticket #182
const LONG_EPIC = 'Pilot ilk s\u00fcr\u00fcm (14 Ara toplant\u0131s\u0131) ve \u00e7ok daha uzun bir ba\u015fl\u0131k';
// audit: end-language-data
const LONG_PARENT = 'Synchronize multi-region billing webhooks across every workspace tenant without dropping retries';
const LONG_PROJECT = 'Enterprise Navigation and Autonomous Operations Platform';

const viewport = async (width, height, mobile = false) => {
  await b.page('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile });
  await wait(150);
};

const click = async (selector, text) => {
  const pt = await b.evaluate(`
    const want = ${say(text ?? null)};
    const all = [...document.querySelectorAll(${say(selector)})];
    const el = want == null ? all[0] : all.find((x) => x.textContent.trim() === want || x.textContent.includes(want));
    if (!el) return null;
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };`);
  if (!pt) throw new Error(`missing ${selector}${text ? ` (${text})` : ''}`);
  for (const type of ['mousePressed', 'mouseReleased']) {
    await b.page('Input.dispatchMouseEvent', { type, x: pt.x, y: pt.y, button: 'left', clickCount: 1 });
  }
  await wait(200);
};

const esc = async () => {
  await b.page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await b.page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await wait(160);
};

/** Install a rich planning board with the long epic, long parent, sprints, and a meeting. */
const seedBoard = async ({ longProject = false } = {}) => {
  await b.evaluate(`
    const orig = window.__board.answer.bind(window.__board);
    const now = Date.now() / 1000;
    const day = 86400;
    const extraMeetings = [{
      id: 'm1', project_id: 'b-quire', title: 'Weekly planning', at: now - day, created_by: 'ada',
      sprint_id: 's1', attendees: ['ada', 'bora'],
      points: [{ id: 'a1', text: 'Review long-title menu boundaries across viewports', who: 'ada', done: false }],
      decisions: [{ id: 'd1', text: 'Clamp dropdowns once in the shared hook', item_id: 'i66' }],
    }];
    window.__board.answer = async (type, data) => {
      const res = await orig(type, data);
      if (type === 'board.snapshot' && !res.same) {
        res.meetings = extraMeetings;
        if (${say(longProject)}) {
          res.projects = res.projects.map((p) => (p.id === 'b-quire' ? { ...p, name: ${say(LONG_PROJECT)} } : p));
        }
      }
      return res;
    };
    window.__board.put('QUI-80', { title: ${say(LONG_EPIC)} });
    window.__board.put('QUI-68', { title: ${say(LONG_PARENT)} });
    window.__board.put('QUI-66', { epic_id: 'e1', parent_id: 'i68', kind: 'subtask' });
    document.dispatchEvent(new Event('visibilitychange'));
  `);
  await wait(300);
};

/** Check that the currently open menu matching `sel` sits strictly within 0..innerWidth and 0..innerHeight. */
const checkInside = async (sel) => b.evaluate(`
  const el = document.querySelector(${say(sel)});
  if (!el) return { ok: false, why: 'not found: ' + ${say(sel)} };
  const r = el.getBoundingClientRect();
  const vw = window.innerWidth, vh = window.innerHeight;
  const inside = r.width > 0 && r.height > 0 && r.left >= 0 && r.top >= 0 && r.right <= vw + 0.5 && r.bottom <= vh + 0.5;
  return { ok: inside, rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)], viewport: [vw, vh] };
`);

try {
  console.log('\u2500\u2500 1. Epic menu in item peek at 1440x900, 1024x768 and 390x844');
  for (const [w, h, mobile] of [[1440, 900, false], [1024, 768, false], [390, 844, true]]) {
    await viewport(w, h, mobile);
    await b.cold('/board/i66', { fixture: 'planned' });
    await seedBoard();
    await click('.dv-cb-peek [data-property=Epic] button.dv-cb-chip');
    const res = await b.evaluate(`
      const menu = document.querySelector('.dv-cb-peek [data-property=Epic] .dv-menu');
      const r = menu.getBoundingClientRect();
      const buttons = [...menu.querySelectorAll('[role=menuitemradio]')];
      const longBtn = buttons.find((x) => x.textContent.includes('Pilot ilk'));
      const t = longBtn?.querySelector('.t');
      const ts = t ? getComputedStyle(t) : null;
      return {
        inside: r.left >= 0 && r.top >= 0 && r.right <= innerWidth + 0.5 && r.bottom <= innerHeight + 0.5,
        rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)],
        vw: innerWidth, vh: innerHeight,
        ellipsized: !!t && ts.textOverflow === 'ellipsis' && ts.overflow === 'hidden' && t.scrollWidth > t.clientWidth,
        hoverTitle: longBtn?.title ?? null,
        spanTitle: t?.title ?? null,
      };
    `);
    ok(`Epic menu at ${w}x${h} stays inside 0..${w} and 0..${h}, ellipsizes long epic title, and sets full hover title`,
      res.inside && res.ellipsized && res.hoverTitle === LONG_EPIC && res.spanTitle === LONG_EPIC,
      say(res));
    await esc();
  }

  console.log('\u2500\u2500 2. Details column Epic, Parent and Project chips ellipsize inside Details box');
  for (const [w, h] of [[1440, 900], [1024, 768]]) {
    await viewport(w, h, false);
    await b.cold('/board/i66', { fixture: 'planned' });
    await seedBoard({ longProject: true });
    const details = await b.evaluate(`
      const box = document.querySelector('.dv-cb-peek .details').getBoundingClientRect();
      const body = document.querySelector('.dv-cb-peek .body');
      const check = (prop) => {
        const row = document.querySelector('.dv-cb-peek [data-property=' + prop + ']');
        const ctrl = row.querySelector('button.dv-cb-chip, .value');
        const t = row.querySelector('.t');
        const cr = ctrl.getBoundingClientRect();
        const s = getComputedStyle(t);
        return {
          inBox: cr.right <= box.right + 0.5 && cr.left >= box.left,
          ellipsized: s.textOverflow === 'ellipsis' && s.overflow === 'hidden' && t.scrollWidth > t.clientWidth,
          titleOk: t.title.length > 30,
          chipRight: Math.round(cr.right),
          boxRight: Math.round(box.right),
        };
      };
      return {
        noBodyHScroll: body.scrollWidth <= body.clientWidth + 1,
        epic: check('Epic'),
        parent: check('Parent'),
        project: check('Project'),
      };
    `);
    ok(`at ${w}x${h} Epic, Parent and Project ellipsize and stay inside Details right edge`,
      details.noBodyHScroll
      && details.epic.inBox && details.epic.ellipsized && details.epic.titleOk
      && details.parent.inBox && details.parent.ellipsized && details.parent.titleOk
      && details.project.inBox && details.project.ellipsized && details.project.titleOk,
      say(details));
  }

  console.log('\u2500\u2500 3. Every other board menu at 1440x900 and 390x844 (including right and bottom edges)');
  for (const [w, h, mobile] of [[1440, 900, false], [390, 844, true]]) {
    await viewport(w, h, mobile);
    await b.cold('/board', { fixture: 'planned' });
    await seedBoard();
    const bad = [];
    const record = async (label, sel) => {
      const r = await checkInside(sel);
      if (!r.ok) bad.push(`${label}: ${say(r)}`);
    };

    // Board toolbar: SprintPicker, Filters + all 5 subpages, Display
    await click('.dv-cb-tools [data-chip=Sprint] button.dv-cb-chip');
    await record('Board SprintPicker', '.dv-cb-tools [data-chip=Sprint] .dv-menu');
    await esc();

    await click('[data-menu=filters] .dv-cb-box .dv-cb-pill');
    await wait(250);
    await record('Filters root', '[data-menu=filters] .dv-cb-box[data-open]');
    for (const page of ['Type', 'State', 'Assignee', 'Priority', 'Labels']) {
      await click('[data-menu=filters] .dv-cb-menu .dv-cb-option', page);
      await wait(160);
      await record(`Filters/${page}`, '[data-menu=filters] .dv-cb-box[data-open]');
      await click('[data-menu=filters] .dv-cb-menu .dv-cb-back');
      await wait(160);
    }
    await esc();

    await click('[data-menu=display] .dv-cb-box .dv-cb-pill');
    await wait(250);
    await record('Display', '[data-menu=display] .dv-cb-box[data-open]');
    await esc();

    // New item dialog chips (including Epic with long title)
    await click('.dv-cb-top .dv-cb-add');
    await wait(200);
    for (const chip of ['Project', 'Assignee', 'State', 'Type', 'Priority', 'Labels']) {
      const has = await b.evaluate(`return !!document.querySelector('.dv-cb-new [data-chip=${say(chip)}] button.dv-cb-chip');`);
      if (!has) continue;
      await click(`.dv-cb-new [data-chip=${chip}] button.dv-cb-chip`);
      await record(`NewItem/${chip}`, `.dv-cb-new [data-chip=${chip}] .dv-menu`);
      await esc();
    }
    await esc();

    // Backlog menus: Filters (on phone anchored right next to +), Epic filter (desktop), Sprint More
    await click('.dv-cb-tabs button', 'Backlog');
    await wait(200);
    await click('[data-menu=filters] .dv-cb-box .dv-cb-pill');
    await wait(250);
    await record('Backlog Filters', '[data-menu=filters] .dv-cb-box[data-open]');
    await esc();
    if (!mobile) {
      await click('.dv-cb-bar [data-chip=Epic] button.dv-cb-chip');
      await record('Backlog Epic chip', '.dv-cb-bar [data-chip=Epic] .dv-menu');
      await esc();
    }
    const moreSel = mobile ? '.dv-cb-sprint .right .narrow button.dv-cb-chip' : '.dv-cb-sprint .right .wide button.dv-cb-chip';
    await click(moreSel);
    await record('Backlog Sprint More', `${moreSel.replace(' button.dv-cb-chip', '')} .dv-menu`);
    await esc();

    // Sprints table More menu (rightmost column)
    await click('.dv-cb-tabs button', 'Sprints');
    await wait(200);
    await click('.dv-cb-table .more button.dv-cb-chip');
    await record('Sprints More', '.dv-cb-table .more .dv-menu');
    await esc();

    // Roadmap New Epic dialog with long title / dates
    await click('.dv-cb-tabs button', 'Roadmap');
    await wait(200);
    await click('.dv-cb-top .dv-cb-add');
    await wait(200);
    await record('Roadmap Epic dialog', '[role=dialog]');
    await esc();

    // Meetings menus: More, Attendees, Sprint, and top-bar popovers
    await click('.dv-cb-tabs button', 'Meetings');
    await wait(200);
    await click('.dv-cb-meeting > header .right button.dv-cb-chip');
    await record('Meetings More', '.dv-cb-meeting > header .right .dv-menu');
    await esc();
    await click('.dv-cb-meeting .facts [data-chip=Attendees] button.dv-cb-chip');
    await record('Meetings Attendees', '.dv-cb-meeting .facts [data-chip=Attendees] .dv-menu');
    await esc();
    await click('.dv-cb-meeting .facts [data-chip=Sprint] button.dv-cb-chip');
    await record('Meetings Sprint', '.dv-cb-meeting .facts [data-chip=Sprint] .dv-menu');
    await esc();

    // Top-bar Machines popover (and phone menu button / Inbox)
    await click('[data-sys=machines]');
    await record('TopBar Machines', '[role=dialog][aria-label=Machines]');
    await esc();
    if (!mobile) {
      await click('[data-inbox]');
      await record('TopBar Inbox', '[role=dialog][aria-label*=Inbox]');
      await esc();
    } else {
      await click('.dv-topline .dv-menu-btn');
      await record('Phone TopBar Menu', '.dv-topline .sys[data-menu] .nav');
      await click('.dv-topline .dv-menu-btn');
    }

    // Right-and-bottom corner stress check: pin toolbar to bottom-right corner and open Filters, Display, and SprintPicker
    await click('.dv-cb-tabs button', 'Board');
    await wait(200);
    await b.evaluate(`
      const tools = document.querySelector('.dv-cb-tools');
      tools.dataset.origStyle = tools.getAttribute('style') || '';
      Object.assign(tools.style, { position: 'fixed', right: '8px', bottom: '8px', top: 'auto', left: 'auto', zIndex: '50' });
    `);
    await wait(100);
    for (const [label, trigger, target] of [
      ['BottomRight Filters', '[data-menu=filters] .dv-cb-box .dv-cb-pill', '[data-menu=filters] .dv-cb-box[data-open]'],
      ['BottomRight Display', '[data-menu=display] .dv-cb-box .dv-cb-pill', '[data-menu=display] .dv-cb-box[data-open]'],
      ['BottomRight SprintPicker', '.dv-cb-tools [data-chip=Sprint] button.dv-cb-chip', '.dv-cb-tools [data-chip=Sprint] .dv-menu'],
    ]) {
      await click(trigger);
      await wait(250);
      await record(label, target);
      await esc();
    }
    await b.evaluate(`
      const tools = document.querySelector('.dv-cb-tools');
      tools.setAttribute('style', tools.dataset.origStyle || '');
    `);

    ok(`all board menus at ${w}x${h} (including right and bottom edges) stay strictly inside the window`,
      !bad.length, bad.join('\n    '));
  }

  console.log('\u2500\u2500 4. Readability & hit-target audit across dark and light at 1440x900 and 390x844');
  const auditFaults = [];
  for (const [w, h, mobile] of [[1440, 900, false], [390, 844, true]]) {
    await viewport(w, h, mobile);
    for (const theme of ['dark', 'light']) {
      await b.cold('/board', { theme, fixture: 'planned' });
      const res = await b.evaluate(AUDIT.replace('__PHONE__', String(mobile)));
      for (const [k, list] of Object.entries(res)) {
        if (list.length) auditFaults.push(`${w}x${h} ${theme} ${k}: ${list.join(', ')}`);
      }
    }
  }
  ok('walk-audit contrast, 44px phone hit targets, labels, blur and emoji checks pass on /board',
    !auditFaults.length, auditFaults.join('\n    '));

  console.log('\u2500\u2500 5. Summary tab with 4 computers never exceeds viewport width at 1863x720, 1440x900 and 1280x800');
  for (const [w, h] of [[1863, 720], [1440, 900], [1280, 800]]) {
    await viewport(w, h, false);
    await b.cold('/board', { fixture: 'planned' });
    await click('.dv-cb-tabs button', 'Summary');
    const fit = await b.evaluate(`
      const add = document.querySelector('.dv-cb-top .dv-cb-add').getBoundingClientRect();
      const panels = [...document.querySelectorAll('.dv-cb-summary .dv-cb-panel')].map((p) => p.getBoundingClientRect());
      return {
        scrollW: document.documentElement.scrollWidth,
        vw: innerWidth,
        addInside: add.right <= innerWidth + 0.5,
        panelsInside: panels.every((r) => r.right <= innerWidth + 0.5),
      };
    `);
    ok(`Summary at ${w}x${h} keeps scrollWidth <= innerWidth and + New / panels inside viewport`,
      fit.scrollW <= fit.vw && fit.addInside && fit.panelsInside, say(fit));
  }

  const problems = b.drain();
  ok('no console errors on the way', !problems.length, problems.join('\n    '));
} finally {
  b.close();
}
process.exit(done());
