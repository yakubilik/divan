#!/usr/bin/env node
/** A picture of a turn's steps in the chat — a finished run, the answer and a
 *  run still going — closed and pressed open, in both themes.
 *
 *     node scripts/shot-steps.mjs [out-dir]
 *
 *  Not a check. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('steps-shot', { harness: 'scripts/steps-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const scheme of ['dark', 'light']) {
    for (const open of ['', '1']) {
      await page('Emulation.setDeviceMetricsOverride', { width: 820, height: open ? 1000 : 520, deviceScaleFactor: 2, mobile: false });
      await page('Page.navigate', { url: `${b.origin}/?theme=${scheme}${open ? '&open=1' : ''}` });
      await new Promise((r) => setTimeout(r, 2500));
      const shot = await page('Page.captureScreenshot', { format: 'png' });
      const file = join(out, `steps${open ? '-open' : ''}${scheme === 'dark' ? '' : '-light'}.png`);
      writeFileSync(file, Buffer.from(shot.data, 'base64'));
      console.log(file);
    }
  }
} finally {
  await b.close();
}
process.exit(0);
