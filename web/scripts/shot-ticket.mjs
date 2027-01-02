#!/usr/bin/env node
/** A picture of a ticket and of Waiting on you, desktop and narrow.
 *
 *     node scripts/shot-ticket.mjs [out-dir]
 *
 *  Not a check: what it leaves is the thing to hold up beside the frame
 *  (`Ticket`, `Waiting` .dc.html). Needs a browser, like `test-divan-ui.mjs`. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('ticket-page', {
  harness: 'scripts/ticket-page-harness.tsx', bare: true, style: 'body{overflow:auto}',
});
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const [name, view, width, height, mobile] of [
    ['ticket', 'ticket', 1440, 1300, false], ['waiting', 'waiting', 1440, 1200, false],
    ['ticket-narrow', 'ticket', 390, 2400, true],
  ]) {
    for (const scheme of ['dark', 'light']) {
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
