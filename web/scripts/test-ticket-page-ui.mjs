#!/usr/bin/env node
/** The item's full page (`src/screens/Ticket.tsx`, where the board's Open full
 *  page goes) in a real browser, over `ticket-page-harness.tsx`: every block of
 *  it says what it is, as the item over the board does (`test-board-peek-ui.mjs`).
 *  The words stand under a Description heading, and the side column is a
 *  bordered box headed Details with a label on the left of each row, in ink and
 *  semibold as Jira's, and its value on the right.
 *
 *      CHROME=/path/to/a/browser node scripts/test-ticket-page-ui.mjs
 *
 *  Pictures go to `USTABASI_SHOTS`, or beside the build. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('ticket-page-ui', { harness: 'scripts/ticket-page-harness.tsx' });
const shots = process.env.USTABASI_SHOTS || join(b.build, 'shots');
mkdirSync(shots, { recursive: true });
const picture = async (name) => {
  const { data } = await b.page('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(shots, `${name}.png`), Buffer.from(data, 'base64'));
};
const say = (v) => JSON.stringify(v);
const same = (a, c) => say(a) === say(c);

/** The page's headings and its Details box, as drawn. */
const reads = () => b.evaluate(`
  for (let i = 0; i < 60 && !document.querySelector('[data-ticket] [data-side]'); i++) await new Promise((r) => setTimeout(r, 50));
  const page = document.querySelector('[data-ticket]');
  const box = (el) => el.getBoundingClientRect();
  const h1 = box(page.querySelector('.dv-ticket-title')), head = page.querySelector('#t-description'), body = page.querySelector('.dv-ticket-body');
  const side = page.querySelector('[data-side]'), s = getComputedStyle(side), b = box(side), top = side.firstElementChild;
  const rows = [...side.querySelectorAll('.dv-side-row')].map((r) => [box(r.querySelector('.l')), box(r.querySelector('.v'))]);
  return {
    description: { heading: head.tagName + ' ' + head.textContent, under: h1.bottom <= box(head).top, over: box(head).bottom <= box(body).top,
      words: body.textContent.slice(0, 22) },
    details: { box: side.tagName, heading: top.tagName + ' ' + top.textContent, named: side.getAttribute('aria-labelledby') === top.id,
      border: [s.borderTopWidth, s.borderTopStyle, s.borderBottomWidth, s.borderLeftWidth, s.borderRightWidth, s.borderTopColor !== 'rgba(0, 0, 0, 0)'].join(' '),
      labels: [...side.querySelectorAll('.dv-side-row .l')].map((l) => l.textContent),
      ink: [...side.querySelectorAll('.dv-side-row .l')].every((l) => getComputedStyle(l).color === getComputedStyle(side.querySelector('.dv-side-head')).color
        && getComputedStyle(l).color === (() => { const i = document.createElement('i'); i.style.color = 'var(--ink)'; side.append(i); const c = getComputedStyle(i).color; i.remove(); return c; })()
        && Number(getComputedStyle(l).fontWeight) >= 600),
      sides: rows.length > 0 && rows.every(([l, v]) => l.left > b.left && l.right <= v.left && v.right < b.right && Math.abs((l.top + l.bottom) - (v.top + v.bottom)) < 4) },
    // Where the box is: beside the words on a desk, under them on a phone.
    beside: b.left >= box(page.querySelector('main')).right - 1,
  };`);

const DESCRIPTION = { heading: 'H3 Description', under: true, over: true, words: 'Checkout has run on th' };
const DETAILS = { box: 'SECTION', heading: 'H3 Details', named: true, border: '1px solid 1px 1px 1px true',
  labels: ['Column', 'Executor', 'Machine', 'Branch', 'Runs alone', 'Opened'], ink: true, sides: true };

try {
  const seen = {};
  for (const theme of ['dark', 'light']) {
    await b.page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1300, deviceScaleFactor: 1, mobile: false });
    await b.cold(`/?theme=${theme}&view=ticket`);
    seen[theme] = await reads();
    await picture(`ticket-page-${theme}`);
  }
  ok('the full page says what each block is in both themes: Description over the words, and the side column a bordered box headed Details, labels left in ink and semibold and values right',
    same(seen, { dark: { description: DESCRIPTION, details: DETAILS, beside: true }, light: { description: DESCRIPTION, details: DETAILS, beside: true } }), say(seen));

  await b.size(390, true);
  await b.cold('/?theme=dark&view=ticket');
  const phone = await reads();
  await picture('ticket-page-phone-dark');
  ok('…and on a phone the same, with the Details box under the words',
    same(phone, { description: DESCRIPTION, details: DETAILS, beside: false }), say(phone));

  await b.cold('/?theme=dark&view=ticket&run=old');
  const old = await b.evaluate(`
    for (let i = 0; i < 60 && !document.querySelector('[data-ticket] .dv-run'); i++) await new Promise((r) => setTimeout(r, 50));
    return [...document.querySelectorAll('[data-ticket] .dv-run img')].map((i) => i.alt);`);
  ok('a run whose log was deleted still shows the pictures it left', same(old, ['home']), say(old));
} finally { b.close(); }
process.exit(done());
