#!/usr/bin/env node
/** A picture of the chat and Machine, desktop and narrow. (A branch had a page
 *  here too; it went with ustabasi #147.)
 *
 *     node scripts/shot-machine.mjs [out-dir]
 *
 *  Not a check: what it leaves is the thing to hold up beside the frame
 *  (`Chat`, `Machine` .dc.html). Needs a browser, like `test-divan-ui.mjs`. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('machine-page', {
  harness: 'scripts/machine-page-harness.tsx', bare: true, style: 'body{overflow:auto}',
});
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const [name, view, width, height, mobile] of [
    ['chat', 'chat', 1440, 1000, false], ['machine', 'machine', 1440, 1300, false],
    ['machine-narrow', 'machine', 390, 2200, true], ['settings', 'settings', 1440, 1000, false],
    ['preferences', 'preferences', 1440, 1000, false], ['accounts', 'accounts', 1440, 1000, false],
  ]) {
    for (const scheme of (process.env.SHOT_DARK_ONLY ? ['dark'] : ['dark', 'light'])) {
      await page('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: mobile ? 2 : 1, mobile });
      await page('Page.navigate', { url: `${b.origin}/?theme=${scheme}&view=${view}` });
      await new Promise((r) => setTimeout(r, 1500));
      const shot = await page('Page.captureScreenshot', { format: 'png' });
      const file = join(out, `${name}${scheme === 'dark' ? '' : '-light'}.png`);
      writeFileSync(file, Buffer.from(shot.data, 'base64'));
      console.log(file);
    }
  }
} finally {
  await b.close();
}
process.exit(0);
