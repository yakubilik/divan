#!/usr/bin/env node
/** A ticket a chat filed, opened in the chat from the keyboard, in a real browser.
 *
 *     CHROME=/path/to/chrome node scripts/test-filed-ui.mjs
 *
 *  `npm test` (`test-drive.mjs`) presses the entry inside the whole panel in
 *  jsdom; jsdom does not turn a key into a button press, and it has no layout,
 *  so the keyboard and the narrow chat are checked here. With USTABASI_SHOTS set
 *  it leaves `filed-ticket-card.png` there.
 */
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('filed-ui', {
  harness: 'scripts/filed-harness.tsx', bare: true, style: 'body{overflow:auto}',
});
const { page, evaluate } = b;

/** One key, pressed and let go, at whatever has focus. */
async function press(key) {
  const k = key === 'Enter'
    ? { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' }
    : { key: ' ', code: 'Space', windowsVirtualKeyCode: 32, text: ' ' };
  await page('Input.dispatchKeyEvent', { type: 'keyDown', ...k });
  await page('Input.dispatchKeyEvent', { type: 'keyUp', ...k, text: undefined });
  // Long enough for the card to fold away (300 ms) when the key closed it.
  await evaluate('await new Promise((r) => setTimeout(r, 420));');
}

const state = () => evaluate(`
  const entry = document.querySelector('.dv-cardlink[data-ticket="177"]');
  const card = document.querySelector('[data-ticket-card="177"]');
  const go = card && card.querySelector('button[data-go-details="177"]');
  const chat = document.querySelector('[data-chat]').getBoundingClientRect();
  const box = card && card.getBoundingClientRect();
  return {
    entries: document.querySelectorAll('.dv-cardlink[data-ticket="177"]').length,
    expanded: entry.getAttribute('aria-expanded'), card: card ? card.innerText : null,
    go: go ? go.innerText : null, entryFocused: document.activeElement === entry,
    goFocused: !!go && document.activeElement === go, opened: window.opened.slice(), at: location.href,
    fits: !box || (box.left >= chat.left - 0.5 && box.right <= chat.right + 0.5),
    sideways: document.documentElement.scrollWidth > document.documentElement.clientWidth,
  };
`);

async function load(width) {
  await page('Emulation.setDeviceMetricsOverride', { width, height: 760, deviceScaleFactor: 2, mobile: false });
  await page('Page.navigate', { url: `${b.origin}/` });
  const up = await evaluate(`
    for (let i = 0; i < 100; i++) {
      if (document.querySelector('.dv-cardlink')) return true;
      await new Promise((r) => setTimeout(r, 100));
    }
    return false;
  `);
  if (!up) throw new Error('the harness did not come up');
}

try {
  await page('Page.enable');
  await load(1000);
  const start = await evaluate('return location.href;');

  console.log('── closed, it is one entry');
  let s = await state();
  ok('#177 is drawn once, closed', s.entries === 1 && s.expanded === 'false' && s.card === null, JSON.stringify(s));

  console.log('── the keyboard');
  await evaluate(`document.querySelector('.dv-cardlink[data-ticket="177"]').focus();`);
  await press('Enter');
  s = await state();
  ok('Enter opens the card in the chat and leaves the page where it was',
    s.expanded === 'true' && s.entryFocused && s.at === start && s.opened.length === 0, JSON.stringify(s));
  ok('the card names #177 and its title',
    s.card.includes('#177') && s.card.includes('Show pending agent questions as a floating chat on the dashboard'), s.card);
  ok('…and nothing the agent was told', !s.card.includes('worker opus') && !s.card.includes('ustabasi'), s.card);
  await page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  await page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  s = await state();
  ok('Tab reaches Go details', s.goFocused && s.go === 'Go details', JSON.stringify(s));
  await press('Enter');
  s = await state();
  ok('Enter on Go details asks for #177 and nothing else', JSON.stringify(s.opened) === '[177]', JSON.stringify(s.opened));
  await evaluate(`document.querySelector('.dv-cardlink[data-ticket="177"]').focus();`);
  await press(' ');
  s = await state();
  ok('Space on the entry folds the card away', s.expanded === 'false' && s.card === null, JSON.stringify(s));
  await press(' ');
  s = await state();
  ok('and Space opens it again', s.expanded === 'true' && !!s.card);

  console.log('── an ordinary link');
  const plain = await evaluate(`
    const a = [...document.querySelectorAll('a')].find((x) => x.textContent === 'here');
    return a ? { href: a.getAttribute('href'), target: a.getAttribute('target') } : null;
  `);
  ok('a link in the answer is still a link that opens its page',
    plain?.href === 'https://example.com/notes' && plain?.target === '_blank', JSON.stringify(plain));

  console.log('── a narrow chat');
  await load(340);
  await evaluate(`document.querySelector('.dv-cardlink[data-ticket="177"]').click(); await new Promise((r) => setTimeout(r, 100));`);
  s = await state();
  ok('the card sits inside a 340px chat without scrolling it sideways', !!s.card && s.fits && !s.sideways, JSON.stringify(s));
  if (process.env.USTABASI_SHOTS) {
    await load(560);
    await evaluate(`document.querySelector('.dv-cardlink[data-ticket="177"]').click(); await new Promise((r) => setTimeout(r, 150));`);
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(process.env.USTABASI_SHOTS, 'filed-ticket-card.png'), Buffer.from(shot.data, 'base64'));
    console.log(`  · picture in ${process.env.USTABASI_SHOTS}/filed-ticket-card.png`);
  }
} finally {
  await b.close();
}

process.exit(done());
