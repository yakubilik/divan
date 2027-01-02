#!/usr/bin/env node
/** Ticket notices, opened from the keyboard in a real browser.
 *
 *     CHROME=/path/to/chrome node scripts/test-notice-ui.mjs
 *
 *  `npm test` (`test-notice.mjs`) mounts the timeline in jsdom and clicks the
 *  rows; jsdom does not turn a key into a button press, a browser does. Same
 *  approach as `test-ticket-ui.mjs`: headless Chrome over DevTools. With
 *  USTABASI_SHOTS set it leaves `ticket-notices.png` there.
 */
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('notice-ui', {
  harness: 'scripts/notice-harness.tsx', bare: true, style: 'body{overflow:auto}',
});
const { page, evaluate } = b;

/** One key, pressed and let go, at whatever has focus. */
async function press(key) {
  const k = key === 'Enter'
    ? { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' }
    : { key: ' ', code: 'Space', windowsVirtualKeyCode: 32, text: ' ' };
  await page('Input.dispatchKeyEvent', { type: 'keyDown', ...k });
  await page('Input.dispatchKeyEvent', { type: 'keyUp', ...k, text: undefined });
  // Long enough for the dropdown to fold away (300 ms) when the key closed it.
  await evaluate('await new Promise((r) => setTimeout(r, 420));');
}

const state = (n) => evaluate(`
  const n = document.querySelector('[data-notice="${n}"]');
  const b = n.querySelector('button[aria-expanded]');
  const t = n.querySelector('[data-notice-title]');
  return {
    expanded: b.getAttribute('aria-expanded'), text: n.innerText, row: b.innerText,
    // Layout is float32: a 44px row can read 44.0000076 at some offsets.
    rowHeight: Math.round(b.getBoundingClientRect().height * 100) / 100, titleHeight: t.getBoundingClientRect().height,
    focused: document.activeElement === b, page: document.body.innerText,
  };
`);

try {
  await page('Page.enable');
  await page('Emulation.setDeviceMetricsOverride', { width: 1000, height: 760, deviceScaleFactor: 2, mobile: false });
  await page('Page.navigate', { url: `${b.origin}/` });
  const up = await evaluate(`
    for (let i = 0; i < 100; i++) {
      if (document.querySelector('[data-notice]')) return true;
      await new Promise((r) => setTimeout(r, 100));
    }
    return false;
  `);
  if (!up) throw new Error('the harness did not come up');

  console.log('── closed, it is one line');
  let s = await state(157);
  ok('#157 is one visual line, a 44px row', s.rowHeight <= 44 && s.titleHeight <= 22, `${s.rowHeight}/${s.titleHeight}`);
  ok('with its state, number and title', /Done/.test(s.row) && s.row.includes('#157')
    && s.row.includes('Match mobile chat grouping to the web'), s.row);
  ok('and nothing else of it', s.text.trim() === s.row.trim(), s.text);
  ok('the agent instruction is nowhere on the page', !s.page.includes('You filed this ticket'));

  console.log('── the keyboard');
  await evaluate(`document.querySelector('[data-notice="157"] button').focus();`);
  await press('Enter');
  s = await state(157);
  ok('Enter opens it', s.expanded === 'true' && s.focused);
  ok('the report says the phone did not get it', s.text.includes('delivered but not installed because the phone was unreachable'));
  ok('and that the build is older than the voice work', s.text.includes('does not contain the #150 voice work'));
  ok('and the merge', s.text.includes('merged into main (1664073)'));
  ok('the agent instruction is not in it', !s.text.includes('You filed this ticket') && !s.text.includes('ustabasi show'));
  await press('Enter');
  s = await state(157);
  ok('Enter again closes it', s.expanded === 'false' && s.text.trim() === s.row.trim());
  await press(' ');
  s = await state(157);
  ok('Space opens it too', s.expanded === 'true');

  console.log('── the way to the ticket');
  const went = await evaluate(`
    const b = document.querySelector('[data-notice="157"] [data-go-details]');
    if (!b) return { shown: false };
    b.click();
    await new Promise((r) => setTimeout(r, 50));
    return { shown: true, label: b.innerText, opened: window.openedTicket ?? null };
  `);
  ok('an opened notice has a Go details button', went.shown && /Go details/.test(went.label), JSON.stringify(went));
  ok('pressing it opens that ticket', went.opened === 157, JSON.stringify(went));

  console.log('── a long title');
  const long = await evaluate(`
    const t = document.querySelector('[data-notice="139"] [data-notice-title]');
    t.textContent = t.textContent.repeat(6);
    await new Promise((r) => setTimeout(r, 50));
    const r = t.getBoundingClientRect();
    return { h: r.height, cut: t.scrollWidth > t.clientWidth };
  `);
  ok('stays one line and is cut with an ellipsis', long.h <= 22 && long.cut, JSON.stringify(long));
  await evaluate(`location.reload();`);
  await evaluate('await new Promise((r) => setTimeout(r, 800));');

  // The finished state, as it sits in a chat: one opened, the rest closed.
  await evaluate(`document.querySelector('[data-notice="157"] button').click(); await new Promise((r) => setTimeout(r, 100));`);
  if (process.env.USTABASI_SHOTS) {
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(process.env.USTABASI_SHOTS, 'ticket-notices.png'), Buffer.from(shot.data, 'base64'));
    console.log(`  · picture in ${process.env.USTABASI_SHOTS}/ticket-notices.png`);
  }
} finally {
  await b.close();
}

process.exit(done());
