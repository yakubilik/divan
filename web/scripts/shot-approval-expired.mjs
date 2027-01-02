#!/usr/bin/env node
/** A picture of approvals that expired, were dropped by a restart, and an
 *  Allow pressed too late, in both themes.
 *
 *     node scripts/shot-approval-expired.mjs [out-dir]
 *
 *  Not a check. The whole panel is mounted, so it is served over http rather
 *  than opened as a file: the panel writes where it is into the address. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('approval-expired-shot', { harness: 'scripts/approval-expired-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const scheme of ['dark', 'light']) {
    await page('Emulation.setDeviceMetricsOverride', { width: 820, height: 720, deviceScaleFactor: 1, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/?theme=${scheme}` });
    await new Promise((r) => setTimeout(r, 2500));
    const clicked = await page('Runtime.evaluate', { expression: "[...document.querySelectorAll('button')].filter((b) => b.textContent.trim() === 'Allow').map((b) => (b.click(), 1)).length" });
    if (!clicked?.result?.value) console.error('no Allow button to press', JSON.stringify(clicked));
    await new Promise((r) => setTimeout(r, 500));
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    const file = join(out, `approval-expired${scheme === 'dark' ? '' : '-light'}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
} finally {
  await b.close();
}
process.exit(0);
