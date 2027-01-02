#!/usr/bin/env node
/** A picture of the Dashboard, desktop and narrow, in both themes.
 *
 *     node scripts/shot-dashboard.mjs [out-dir]
 *
 *  Not a check: what it leaves is the thing to hold up beside the frame
 *  (`Main.dc.html`). Needs a browser, like `test-divan-ui.mjs`. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('dashboard', { harness: 'scripts/dashboard-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const [name, width, height, mobile] of [['dashboard', 1440, 1700, false], ['dashboard-narrow', 390, 2000, true]]) {
    for (const scheme of ['dark', 'light']) {
      await page('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: mobile ? 2 : 1, mobile });
      await page('Page.navigate', { url: `${b.origin}/?theme=${scheme}` });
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
