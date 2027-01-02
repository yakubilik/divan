#!/usr/bin/env node
/** Settings: General, Computers and Accounts, at 1280 and at 390 px wide.
 *
 *     node scripts/shot-prefs.mjs [out-dir]
 *
 *  Not a check. Served over http, the way `shot-newchat.mjs` serves its page. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('prefs-shot', { harness: 'scripts/prefs-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const section of ['general', 'computers', 'accounts']) {
    for (const width of [1280, 390]) {
      const mobile = width < 600;
      await page('Emulation.setDeviceMetricsOverride', { width, height: mobile ? 1600 : 900, deviceScaleFactor: 1, mobile });
      await page('Page.navigate', { url: `${b.origin}/settings?section=${section}` });
      await new Promise((r) => setTimeout(r, 1500));
      const shot = await page('Page.captureScreenshot', { format: 'png' });
      const file = join(out, `settings-${section}-${width}.png`);
      writeFileSync(file, Buffer.from(shot.data, 'base64'));
      console.log(file);
    }
  }
} finally {
  await b.close();
}
process.exit(0);
