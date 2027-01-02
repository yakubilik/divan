#!/usr/bin/env node
/** Pictures of every widget card in the chat (`widgets-harness.tsx`), one
 *  file per card, cropped to the card, in both themes.
 *
 *     node scripts/shot-widgets.mjs [out-dir] [prefix] [dark|light|both]
 *
 *  Files are `<prefix><card>-<theme>.png`, the card named by its
 *  `data-widget`. Not a check. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('widgets-shot', { harness: 'scripts/widgets-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  const prefix = process.argv[3] ?? 'web-';
  const schemes = !process.argv[4] || process.argv[4] === 'both' ? ['dark', 'light'] : [process.argv[4]];
  for (const scheme of schemes) {
    // A panel's chat column, about as wide as a card is drawn at.
    await page('Emulation.setDeviceMetricsOverride', { width: 720, height: 9000, deviceScaleFactor: 2, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/?theme=${scheme}` });
    await new Promise((r) => setTimeout(r, 2500));
    const found = await page('Runtime.evaluate', { returnByValue: true, expression: `[...document.querySelectorAll('[data-widget]')]
      .map((e, i) => { const r = e.getBoundingClientRect(); const v = e.getAttribute('data-widget');
        return { name: v && v !== 'true' ? v : 'card' + i, x: r.x, y: r.y, w: r.width, h: r.height }; })` });
    const seen = new Map();
    for (const c of found.result.value) {
      // Two charts are two cards of one name: the second is `-2`.
      const n = (seen.get(c.name) ?? 0) + 1;
      seen.set(c.name, n);
      if (n > 1) c.name += `-${n}`;
      const m = 12;
      const shot = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
        clip: { x: Math.max(0, c.x - m), y: Math.max(0, c.y - m), width: c.w + 2 * m, height: c.h + 2 * m, scale: 1 } });
      const file = join(out, `${prefix}${c.name}-${scheme}.png`);
      writeFileSync(file, Buffer.from(shot.data, 'base64'));
      console.log(file);
    }
    // The timers' states: the first one running, the second paused.
    const timers = (js) => page('Runtime.evaluate', { returnByValue: true, expression: `(() => { const b = [...document.querySelectorAll('.dv-wg-timer')]; ${js} })()` });
    await timers('b[0].click(); b[1].click();');
    await new Promise((r) => setTimeout(r, 3200));
    await timers('b[1].click();');
    await new Promise((r) => setTimeout(r, 400));
    const card = await page('Runtime.evaluate', { returnByValue: true, expression: `(() => { const r = document.querySelector('[data-widget="recipe_display_v0"]').getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height }; })()` });
    const r = card.result.value;
    const timed = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
      clip: { x: Math.max(0, r.x - 12), y: Math.max(0, r.y - 12), width: r.w + 24, height: r.h + 24, scale: 1 } });
    writeFileSync(join(out, `${prefix}recipe-timers-${scheme}.png`), Buffer.from(timed.data, 'base64'));
    console.log(join(out, `${prefix}recipe-timers-${scheme}.png`));
    // Cooking mode, on its first step.
    await page('Runtime.evaluate', { expression: `[...document.querySelectorAll('[data-widget="recipe_display_v0"] button')].find((b) => b.textContent === 'Start cooking').click()` });
    await new Promise((r) => setTimeout(r, 400));
    const cook = (await page('Runtime.evaluate', { returnByValue: true, expression: `(() => { const r = document.querySelector('[data-widget="recipe_display_v0"]').getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height }; })()` })).result.value;
    const cooking = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
      clip: { x: Math.max(0, cook.x - 12), y: Math.max(0, cook.y - 12), width: cook.w + 24, height: cook.h + 24, scale: 1 } });
    writeFileSync(join(out, `${prefix}recipe-cooking-${scheme}.png`), Buffer.from(cooking.data, 'base64'));
    console.log(join(out, `${prefix}recipe-cooking-${scheme}.png`));
  }
} finally {
  await b.close();
}
process.exit(0);
