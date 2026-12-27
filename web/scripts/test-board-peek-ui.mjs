#!/usr/bin/env node
/** An item of the company board, opened (`src/components/BoardPeek.tsx`), in a
 *  real browser: the panel as it ships over the board in `board-fixture.js`,
 *  where Ada is the admin and Bora (`member`) is not. One check for each thing
 *  it promises; what needs no page is in `test-board.mjs`.
 *
 *      CHROME=/path/to/a/browser node scripts/test-board-peek-ui.mjs
 *
 *  Pictures go to `USTABASI_SHOTS`, or beside the build. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { TURKISH } from './board-fixture.js';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('board-peek-ui');
const shots = process.env.USTABASI_SHOTS || join(b.build, 'shots');
mkdirSync(shots, { recursive: true });
const picture = async (name) => {
  const { data } = await b.page('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(shots, `${name}.png`), Buffer.from(data, 'base64'));
};
const say = (v) => JSON.stringify(v);
const same = (a, c) => say(a) === say(c);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const POLL = 4600;

const asked = (type) => b.evaluate(`return window.__asked.filter((a) => a.type === ${say(type)}).map((a) => a.data);`);
const press = async (x, y) => {
  for (const type of ['mousePressed', 'mouseReleased']) await b.page('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
  await wait(150);
};
/** The middle of an element, or of the one among them that says `text`. */
const click = async (selector, text) => {
  const at = await b.evaluate(`const el = [...document.querySelectorAll(${say(selector)})].find((x) => ${say(text ?? null)} == null || x.textContent.trim() === ${say(text ?? '')});
    if (!el) return null; const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2];`);
  if (!at) throw new Error(`nothing to press: ${selector} ${text ?? ''}`);
  await press(...at);
};
const type = (text) => b.page('Input.insertText', { text });
const key = async (name, code) => {
  for (const t of ['keyDown', 'keyUp']) await b.page('Input.dispatchKeyEvent', { type: t, key: name, code: name, windowsVirtualKeyCode: code, text: name === 'Enter' && t === 'keyDown' ? '\r' : undefined });
  await wait(150);
};
const until = (test, ms = POLL) => b.evaluate(`const t0 = performance.now();
  while (performance.now() - t0 < ${ms} && !(${test})) await new Promise((r) => setTimeout(r, 40));
  return (${test}) ? Math.round(performance.now() - t0) : null;`);

const peek = '.dv-cb-peek';
/** What the open item says and offers. */
const reads = () => b.evaluate(`
  const el = document.querySelector('${peek}');
  if (!el) return null;
  const ask = el.querySelector('.ask');
  return { path: location.pathname, ref: el.querySelector('header .ref').textContent, title: el.querySelector('h1').textContent,
    q: ask?.querySelector('.q')?.textContent ?? null, waiting: ask?.querySelector('.waiting')?.textContent ?? null,
    buttons: [...(ask?.querySelectorAll('fieldset button') ?? [])].map((x) => x.textContent + (x.matches(':disabled') ? ' (off)' : '')),
    boxes: ask?.querySelectorAll('input, textarea').length ?? 0,
    state: el.querySelector('.side > .state').textContent };`);
/** Where everything in it stands, and how far the one scroll over the comment box is scrolled. */
const stands = () => b.evaluate(`
  const box = (s) => { const r = document.querySelector(s)?.getBoundingClientRect(); return r && [r.left, r.top, r.width, r.height].map(Math.round).join(' '); };
  const body = document.querySelector('${peek} .body'), lines = document.querySelector('${peek} .lines');
  const last = lines.lastElementChild?.getBoundingClientRect(), view = body.getBoundingClientRect();
  return { peek: box('${peek}'), say: box('${peek} .say'), side: box('${peek} .side'), page: document.scrollingElement.scrollHeight - innerHeight,
    over: body.scrollHeight > body.clientHeight, at: Math.round(body.scrollTop), end: Math.round(body.scrollHeight - body.clientHeight - body.scrollTop),
    own: getComputedStyle(lines).overflowY, seen: !!last && last.top >= view.top - 1 && last.bottom <= view.bottom + 1 };`);
const lines = () => b.evaluate(`return [...document.querySelectorAll('${peek} .lines li')].map((li) => { const c = li.cloneNode(true); for (const x of c.querySelectorAll('time, i, .dv-cb-letter')) x.remove(); return c.textContent.replace(/\\s+/g, ' ').trim(); });`);

try {
  await b.size(1440, false);

  console.log('── opening and closing');
  const wrong = [];
  for (const theme of ['dark', 'light']) {
    await b.cold('/board', { theme, fixture: 'long' });
    const scrolls = `[document.querySelector('section[data-state=ice_box] .cards').scrollTop, document.querySelector('.dv-cb-kanban').scrollLeft]`;
    await b.evaluate(`document.querySelector('section[data-state=ice_box] .cards').scrollTop = 900; await new Promise((r) => setTimeout(r, 150));`);
    const was = await b.evaluate(`return ${scrolls};`);
    const closers = { esc: () => key('Escape', 27), close: () => click(`${peek} .tool[aria-label=Close]`), beside: () => press(200, 700) };
    for (const [how, close] of Object.entries(closers)) {
      await click('[data-item="i66"] h3');
      const open = await reads();
      await close();
      const after = await b.evaluate(`return { open: !!document.querySelector('${peek}'), path: location.pathname, at: ${scrolls}, on: document.activeElement.closest('[data-item]')?.dataset.item };`);
      if (open?.path !== '/board/i66' || open.ref !== 'QUI-66' || !same(after, { open: false, path: '/board', at: was, on: 'i66' })) wrong.push(say({ theme, how, open, was, after }));
    }
    await b.cold('/board', { theme });
    await click('[data-item="i66"] .dv-cb-mark');
    await b.reload();
    const drawn = await b.evaluate(`
      const el = document.querySelector('${peek}'), s = getComputedStyle(el), r = el.getBoundingClientRect();
      const token = (name) => { const i = document.createElement('i'); i.style.color = 'var(' + name + ')'; el.append(i); const c = getComputedStyle(i).color; i.remove(); return c; };
      return { box: [r.left, r.top, r.right, r.bottom], lift: s.backgroundColor === token('--glass-strong'), round: s.borderRadius,
        amber: getComputedStyle(el.querySelector('.ask')).boxShadow.includes(token('--amber')), face: el.querySelector('.agent').open,
        tools: [...el.querySelectorAll('header button')].map((x) => x.getAttribute('aria-label')),
        properties: [...el.querySelectorAll('.property')].map((x) => x.textContent),
        // The words under a Description heading; the properties in a bordered
        // box headed Details, each a label on the left and its value on the right.
        description: [...el.querySelectorAll('.description > h2')].map((x) => x.textContent), said: !!el.querySelector('.description .words .said'),
        details: (() => {
          const d = el.querySelector('.side > .details'), s = getComputedStyle(d), b = d.getBoundingClientRect();
          const rows = [...d.querySelectorAll('.property')].map((p) => [p.querySelector('dt').getBoundingClientRect(), p.querySelector('dd').getBoundingClientRect()]);
          const token = (name) => { const i = document.createElement('i'); i.style.color = 'var(' + name + ')'; el.append(i); const c = getComputedStyle(i).color; i.remove(); return c; };
          return { head: d.firstElementChild.tagName + ' ' + d.firstElementChild.textContent,
            // Each label small, grey and medium; each value as it was.
            labels: [...d.querySelectorAll('dt')].every((t) => getComputedStyle(t).color === token('--ink-3') && getComputedStyle(t).fontWeight === '500'),
            values: [...d.querySelectorAll('dd .value .t')].every((t) => Number(getComputedStyle(t).fontWeight) < 600),
            ring: s.boxShadow.endsWith('0px 0px 0px 1px') && s.borderTopStyle === 'none' && s.borderTopLeftRadius === '16px',
            named: d.getAttribute('aria-labelledby') === d.firstElementChild.id,
            all: rows.length === el.querySelectorAll('.property').length,
            sides: rows.every(([l, v]) => l.left > b.left && l.right <= v.left && v.right < b.right && Math.abs((l.top + l.bottom) / 2 - (v.top + v.bottom) / 2) < 1) };
        })(),
        // The state is a button with a chevron at the top of the side column,
        // over the Details box, and not one of its rows.
        state: (() => {
          const side = el.querySelector('.side'), st = side.querySelector(':scope > .state'), button = st?.querySelector('button');
          const r = button?.getBoundingClientRect(), d = side.querySelector('.details').getBoundingClientRect();
          return { first: side.firstElementChild === st, says: button?.getAttribute('aria-label') ?? null, menu: button?.getAttribute('aria-haspopup') ?? null,
            chevron: button?.lastElementChild?.tagName ?? null, above: !!r && r.bottom <= d.top, left: !!r && Math.abs(r.left - d.left) < 1,
            needs: st?.querySelectorAll('.needs').length ?? 0, rows: el.querySelectorAll('.details [data-property=State], .details .needs').length };
        })(),
        // The type scale: the title, the words, a line of the activity and a label.
        sizes: [el.querySelector('h1'), el.querySelector('.said'), el.querySelector('.event'), el.querySelector('dt')].map((x) => parseFloat(getComputedStyle(x).fontSize)),
        row: Math.round(el.querySelector('.details .property').getBoundingClientRect().height) };`);
    if (!same(drawn, { box: [512, 8, 1432, 892], lift: true, round: '22px', amber: true, face: false,
      tools: ['Copy link', 'Open full page', 'More', 'Close'],
      properties: ['AssigneeCoder', 'TypeTask', 'SprintBacklog', 'EpicNone', 'ParentNone', 'PriorityHigh', 'Labelsidentity', 'ProjectQQuire'],
      description: ['Description'], said: true,
      details: { head: 'H2 Details', labels: true, values: true, ring: true, named: true, all: true, sides: true },
      state: { first: true, says: 'State: In progress', menu: 'menu', chevron: 'svg', above: true, left: true, needs: 0, rows: 0 },
      sizes: [22, 14, 14, 13], row: 36 }) || (await reads())?.ref !== 'QUI-66') wrong.push(say(drawn));
    await picture(`peek-asking-${theme}`);
  }
  ok('a press opens it over the board in both themes; Esc, close and a press beside it give the board back as it was; a reload opens it again;'
    + ' its words are under the title in 14px, and its properties in a box headed Details, labels left in grey and values right,'
    + ' in rows of 36; the state is a button with a chevron over that box and none of its rows', !wrong.length, wrong.join('\n    '));

  await b.cold('/board');
  await click('.dv-cb-tab:last-child');
  await click('[data-item="i64"] .ref');
  const row = await reads();
  await b.cold('/board/h7');
  const other = [(await reads())?.ref, await b.evaluate(`return document.querySelector('.dv-cb-top h1').textContent.trim();`)];
  await b.cold('/board/nothing');
  const gone = await b.evaluate(`return document.querySelector('${peek}')?.textContent ?? null;`);
  ok('a list row opens it too; a link to another product’s item comes with that product’s board; one to nothing says so',
    row?.ref === 'QUI-64' && same(other, ['HUS-7', 'Hush']) && !!gone, say({ row, other, gone }));

  console.log('── every block says what it is');
  const blocks = {};
  for (const [theme, id] of [['dark', 'i67'], ['light', 'i67'], ['dark', 'i69']]) {
    await b.cold(`/board/${id}`, { theme });
    await until(`document.querySelector('${peek} .description .words > *')`);
    blocks[`${theme} ${id}`] = await b.evaluate(`
      const el = document.querySelector('${peek}'), d = el.querySelector('.description'), none = d.querySelector('.none');
      const token = (name) => { const i = document.createElement('i'); i.style.color = 'var(' + name + ')'; el.append(i); const c = getComputedStyle(i).color; i.remove(); return c; };
      return { headings: [...el.querySelectorAll('h2')].map((h) => h.textContent), none: none?.textContent ?? null,
        quiet: none ? getComputedStyle(none).color === token('--ink-3') : null, said: d.querySelector('.said')?.textContent.slice(0, 24) ?? null };`);
    if (id === 'i67') await picture(`peek-no-description-${theme}`);
  }
  const headings = ['Description', 'Activity', 'Details'];
  ok('with no words, a quiet “No description” stands under the heading instead of nothing; a request’s words stand under it',
    same(blocks, { 'dark i67': { headings, none: 'No description', quiet: true, said: null },
      'light i67': { headings, none: 'No description', quiet: true, said: null },
      'dark i69': { headings, none: null, quiet: null, said: 'Reading at night is hard' } }), say(blocks));

  console.log('── the agent asks');
  const Q = 'This is finished and passed its check, but it could not be merged: another ticket touched the same lines. Merge it by hand, or run it again?';
  await b.cold('/board/i66', { fixture: 'member' });
  const member = await reads();
  await picture('peek-asking-member-dark');
  await b.cold('/board/i66');
  const admin = await reads();
  await click(`${peek} .ask fieldset button`, 'Run it again');
  const given = await reads();
  await wait(POLL);
  const still = await reads();
  await b.evaluate(`window.__board.put('QUI-66', { asking: false, status: 'running' });`);
  const taken = await until(`!document.querySelector('${peek} .ask')`, 5000);
  ok('the admin answers with the question’s own words, and the block stays until the item is no longer asking',
    same([admin.q, admin.buttons, admin.boxes, admin.waiting], [Q, ['Merge it by hand', 'Run it again'], 1, null])
    && same(await asked('board.answer'), [{ item_id: 'i66', text: 'Run it again' }])
    && given.q === Q && same(given.buttons, ['Merge it by hand (off)', 'Run it again (off)']) && still.q === Q && taken != null,
    say({ admin, given, still, taken, sent: await asked('board.answer') }));
  await b.cold('/board/i66');
  await click(`${peek} .ask input`);
  await type('By hand, and keep the new middleware');
  await key('Enter', 13);
  const replied = [await asked('board.answer'), (await lines()).at(-1)];
  ok('…or in their own; anybody else reads the same question with whose turn it is, and no button or box',
    same(replied, [[{ item_id: 'i66', text: 'By hand, and keep the new middleware' }], 'AdaBy hand, and keep the new middleware'])
    && same([member.q, member.buttons, member.boxes, member.waiting], [Q, [], 0, 'Waiting for Ada']), say({ replied, member }));

  console.log('── a request');
  await b.cold('/board/i69', { fixture: 'member' });
  const requester = await reads();
  await b.cold('/board/i69');
  await picture('peek-request-dark');
  const request = await reads();
  const words = await b.evaluate(`const el = document.querySelector('${peek} .words');
    return { said: el.querySelector('.said').textContent, made: el.querySelectorAll('b, strong, em').length,
      links: [...el.querySelectorAll('a')].map((a) => [a.textContent, a.href, a.target, a.rel]),
      repo: [...document.querySelectorAll('${peek} [data-property=Repository] dd, ${peek} [data-property=Branch] dd')].map((x) => x.textContent) };`);
  ok('a request is the person’s own plain words, its https address a link, its repository and branch',
    words.said.includes('<b>Nothing</b> else **changes**') && !words.made && same(words.repo, ['quire', 'dark-mode'])
    && same(words.links, [['https://preview.example.com/dark?page=2', 'https://preview.example.com/dark?page=2', '_blank', 'noopener noreferrer']]), say(words));
  await b.evaluate('window.__board.slow = 900;');
  await click(`${peek} .ask fieldset button`, 'Approve');
  const pending = await reads();
  const approved = await until(`document.querySelector('${peek} .side > .state').textContent === 'Queued' && !document.querySelector('${peek} .ask')`);
  const yes = await asked('board.request.decide');
  await b.cold('/board/i69');
  await click(`${peek} .ask fieldset button`, 'Reject');
  const unsaid = [(await asked('board.request.decide')).length, await b.evaluate(`return document.activeElement.placeholder;`)];
  await type('Not before the launch');
  await click(`${peek} .ask fieldset button`, 'Reject');
  const rejected = await until(`document.querySelector('${peek} .side > .state').textContent === 'Cancelled' && !document.querySelector('${peek} .ask')`);
  ok('the admin approves it, or rejects it with a reason and not without one, and its state changes within a poll',
    same(request.buttons, ['Approve', 'Reject']) && same(pending.buttons, ['Approve (off)', 'Reject (off)']) && approved != null && rejected != null
    && same(yes.map((d) => [d.item_id, d.decision]), [['i69', 'approve']]) && same(unsaid, [0, 'Reason'])
    && same((await asked('board.request.decide')).map((d) => [d.decision, d.note]), [['reject', 'Not before the launch']])
    && (await lines()).at(-1) === 'Ada rejected the requestNot before the launch',
    say({ request, pending, approved, rejected, yes, unsaid, last: (await lines()).at(-1) }));
  ok('…and the one who asked reads whose turn it is', same([requester.buttons, requester.boxes, requester.waiting], [[], 0, 'Waiting for Ada']), say(requester));

  console.log('── a comment');
  await b.cold('/board/i66', { fixture: 'member' });
  const button = `document.querySelector('${peek} .say [type=submit]')`;
  const empty = await b.evaluate(`return ${button}.disabled;`);
  await click(`${peek} textarea`);
  await type('   ');
  const blank = await b.evaluate(`return ${button}.disabled;`);
  await b.page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, modifiers: 4 });
  const sentBlank = (await asked('board.comment')).length;
  await b.evaluate('window.__board.down = true;');
  await type('I can take the session file out of mine.');
  const before = await stands();
  await click(`${peek} .say [type=submit]`);
  const failed = await b.evaluate(`return { kept: document.querySelector('${peek} textarea').value.trim(), why: document.querySelector('${peek} .say [role=alert]').textContent };`);
  await b.evaluate('window.__board.down = false;');
  await click(`${peek} .say [type=submit]`);
  await wait(700);
  const after = await stands();
  const said = { last: (await lines()).slice(-2), box: await b.evaluate(`return document.querySelector('${peek} textarea').value;`) };
  ok('anybody comments on any item: it is the last line, in view; an empty one is not sent, and one that failed is still in the box',
    empty && blank && !sentBlank && failed.kept === 'I can take the session file out of mine.' && !!failed.why
    && same(said, { last: ['AdaLooking at the diff now.', 'BoraI can take the session file out of mine.'], box: '' })
    && after.seen && same([before.peek, before.say], [after.peek, after.say]), say({ empty, blank, sentBlank, failed, said, before, after }));

  console.log('── the activity');
  await b.cold('/board/i68');
  const few = await stands();
  await b.cold('/board');
  await b.evaluate(`for (let i = 0; i < 30; i++) window.__board.happen('QUI-68', 'comment', i % 2 ? 'ada' : 'bora', { text: 'Line ' + i });`);
  await click('[data-item="i68"] h3');
  await until(`document.querySelectorAll('${peek} .lines li').length > 30`);
  const many = await stands();
  await picture('peek-activity-dark');
  // Somebody reading further up, and writing, while others go on.
  await b.evaluate(`document.querySelector('${peek} .body').scrollTop = 300; await new Promise((r) => setTimeout(r, 100));`);
  await click(`${peek} textarea`);
  await type('Half a thou');
  const top = `[...document.querySelectorAll('${peek} .lines li')].map((li) => [li.dataset.row, Math.round(li.getBoundingClientRect().top)])`;
  const [reading, rows] = [await stands(), await b.evaluate(`return ${top};`)];
  await b.evaluate(`window.__board.happen('QUI-68', 'comment', 'bora', { text: 'A new one' }); window.__board.happen('QUI-68', 'step', '', { stage: 'worker', round: 1, outcome: 'ok' });`);
  await until(`document.querySelectorAll('${peek} .lines li').length === ${rows.length + 2}`, 5000);
  await wait(300);
  const [stayed, now] = [await stands(), await b.evaluate(`return ${top};`)];
  const last = (await lines()).at(-1);
  const typing = await b.evaluate(`return [document.activeElement.tagName, document.activeElement.value];`);
  // …and where there is hardly room: the item with the most over its activity.
  await b.page('Emulation.setDeviceMetricsOverride', { width: 1100, height: 640, deviceScaleFactor: 1, mobile: false });
  await b.cold('/board/i66');
  const short = { ...await stands(), foot: await b.evaluate(`return Math.round(document.querySelector('${peek}').getBoundingClientRect().bottom - document.querySelector('${peek} .say').getBoundingClientRect().bottom);`) };
  await b.size(1440, false);
  const size = (x) => [x.peek, x.say, x.side, x.page];
  ok('with more than it can show the page over the comment box scrolls as one, opens at its top, nothing in it has a scroll of its own, and the box under it does not move',
    !few.over && many.over && many.at === 0 && many.page === 0 && many.own === 'visible' && same([few.peek, few.say], [many.peek, many.say])
    && short.over && short.at === 0 && short.page === 0 && short.foot === 0, say({ few, many, short }));
  ok('what a poll brings moves neither what is being read nor what is being written',
    same(size(reading), size(stayed)) && reading.at === 300 && stayed.at === 300 && same(now.slice(0, rows.length), rows) && now.length === rows.length + 2
    && same(typing, ['TEXTAREA', 'Half a thou']) && last === 'Coder finished the build', say({ reading, stayed, typing, last }));

  console.log('── the properties and the agent face');
  const editable = () => b.evaluate(`return Object.fromEntries([...document.querySelectorAll('${peek} [data-property]')].map((p) => [p.dataset.property, !!p.querySelector('button')]));`);
  const may = {};
  for (const [who, id] of [['member', 'i66'], ['member', 'i64'], ['member', 'i69'], ['member', 'i67'], ['busy', 'i66'], ['busy', 'i67']]) {
    await b.cold(`/board/${id}`, { fixture: who });
    may[`${who} ${id}`] = Object.entries(await editable()).filter(([, on]) => on).map(([n]) => n).join(' ');
    if (who === 'member') may[`${who} ${id}`] += await b.evaluate(`return document.querySelector('${peek} [aria-label="Open full page"]') ? ' page' : '';`);
  }
  const choose = async (property, value) => { await click(`${peek} [data-property=${property}] button`); await click(`${peek} .dv-menu .dv-cb-choice > .t`, value); await wait(250); };
  await b.cold('/board/i67', { fixture: 'member' });
  await choose('Priority', 'Urgent');
  // The state's button opens the same list of states the row did.
  await click(`${peek} .side > .state button`);
  const states = await b.evaluate(`return [...document.querySelectorAll('${peek} .dv-menu[aria-label=State] [role=menuitemradio]')].map((x) => x.textContent + (x.getAttribute('aria-checked') === 'true' ? ' *' : ''));`);
  await click(`${peek} .side > .state button`);
  await wait(150);
  await choose('State', 'Done');
  const changed = { states, sent: [await asked('board.item.update'), (await asked('board.item.move')).map((m) => [m.item_id, m.column])],
    shown: await b.evaluate(`return [document.querySelector('${peek} .side > .state').textContent, document.querySelector('${peek} [data-property=Priority] dd').textContent];`) };
  ok('a property is a choice where the computer allows it to this caller and plain text everywhere else, the state’s button opens the list of states, and a choice is written',
    same(may, { 'member i66': '', 'member i64': '', 'member i69': '', 'member i67': 'State Assignee Type Sprint Epic Parent Priority Labels',
      'busy i66': 'State Type Sprint Epic Parent Priority Labels', 'busy i67': 'State Assignee Type Sprint Epic Parent Priority Labels' })
    && same(changed, { states: ['Backlog *', 'Queued', 'In progress', 'In review', 'Done'], sent: [[{ item_id: 'i67', priority: 'urgent' }], [['i67', 'done']]], shown: ['Done', 'Urgent'] }), say({ may, changed }));
  await b.cold('/board');
  await b.evaluate(`window.__board.put('QUI-67', { title: ${say(TURKISH)} });`);
  await click('[data-item="i67"] h3');
  await until(`document.querySelector('${peek} h1')?.textContent === ${say(TURKISH)}`, 5000);
  await choose('Assignee', 'Coder');
  await wait(300);
  ok('handed to the agent, an item whose title is in the owner’s language is handed over as it is',
    same(await asked('board.item.update'), [{ item_id: 'i67', assignee: { kind: 'agent' } }]),
    say({ sent: await asked('board.item.update') }));
  await b.cold('/board/i66');
  const goal = () => b.evaluate(`const d = document.querySelector('${peek} .agent'); return [d.open, d.querySelector('.said').checkVisibility(), d.querySelectorAll('li').length];`);
  const shut = await goal();
  await click(`${peek} .agent summary`);
  const face = await goal();
  const held = await stands();
  await click(`${peek} [aria-label="Open full page"]`);
  await wait(300);
  const page = await b.evaluate(`return location.pathname;`);
  ok('the agent face is folded until it is pressed, and opening it pushes nothing out; the admin goes on to the ticket’s own page',
    same([shut, face], [[false, false, 2], [true, true, 2]]) && held.page === 0 && held.own === 'visible' && held.say === many.say && page !== '/board/i66' && !page.startsWith('/board'),
    say({ shut, face, held, page }));

  await b.size(390, true);
  await b.cold('/board/i66');
  await picture('peek-asking-phone-dark');
  const phone = await b.evaluate(`
    const el = document.querySelector('${peek}'), d = el.querySelector('.details').getBoundingClientRect(), m = el.querySelector('.main').getBoundingClientRect();
    const st = el.querySelector('.side > .state').getBoundingClientRect();
    return { headings: [...el.querySelectorAll('h2')].map((h) => h.textContent), under: d.top >= m.bottom - 1, wide: Math.round(d.left - el.getBoundingClientRect().left),
      state: st.top >= m.bottom - 1 && st.bottom <= d.top && st.height >= 44 };`);
  ok('at a phone’s width the state and the Details box go under the activity, as wide as the words', same(phone, { headings: ['Description', 'Activity', 'Details'], under: true, wide: 16, state: true }), say(phone));
  const problems = b.drain();
  ok('no console errors on the way', !problems.length, problems.join('\n    '));
} finally { b.close(); }
process.exit(done());
