#!/usr/bin/env node
/** A picture of Work (`/work`): the board, narrowed to one project, narrow,
 *  and with a needs-you card's chat open over it, in both themes.
 *
 *     node scripts/shot-work.mjs [out-dir]
 *
 *  Not a check: what it leaves is the thing to hold up beside the frame
 * . Needs a browser, like `test-divan-ui.mjs`. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('work-shot', { harness: 'scripts/work-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const [name, width, height, mobile, query, press] of [
    ['work', 1720, 1000, false, ''], ['work-project', 1720, 900, false, 'project=divan&range=30d'],
    ['work-narrow', 390, 1400, true, ''],
    // A needs-you card pressed: its chat over the board, the question and its answers.
    ['work-chat', 1600, 1000, false, '', 'studio:259'],
  ]) {
    for (const scheme of ['dark', 'light']) {
      await page('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: mobile ? 2 : 1, mobile });
      await page('Page.navigate', { url: `${b.origin}/?theme=${scheme}&${query}` });
      await new Promise((r) => setTimeout(r, 5000));
      if (press) {
        await page('Runtime.evaluate', { expression: `document.querySelector('[data-work-row="${press}"] [data-work-open]').click()` });
        await new Promise((r) => setTimeout(r, 600));
      }
      const shot = await page('Page.captureScreenshot', { format: 'png' });
      const file = join(out, `${name}${scheme === 'dark' ? '' : '-light'}.png`);
      writeFileSync(file, Buffer.from(shot.data, 'base64'));
      console.log(file);
    }
  }
} finally {
  await b.close();
}
