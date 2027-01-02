#!/usr/bin/env node
/** Pictures of the top line's two boxes open: the machines and the Inbox; and
 *  of the line with all it can carry at 1100px, on the Dashboard and on a page
 *  with the whole window, where its buttons' words have gone for want of room.
 *
 *     node scripts/shot-topbar.mjs [out-dir]
 *
 *  Not a check; `test-topbar.mjs` is. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('topbar-shot', { harness: 'scripts/topbar-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const open of ['machines', 'inbox']) {
    await page('Emulation.setDeviceMetricsOverride', { width: 1280, height: 720, deviceScaleFactor: 2, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/?theme=dark&open=${open}` });
    await new Promise((r) => setTimeout(r, 1500));
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    const file = join(out, `topbar-${open}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
  for (const [view, name] of [['overview', 'dashboard'], ['chats', 'chats']]) {
    await page('Emulation.setDeviceMetricsOverride', { width: 1100, height: 720, deviceScaleFactor: 2, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/?theme=dark&full=1&view=${view}` });
    await new Promise((r) => setTimeout(r, 1500));
    const shot = await page('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width: 1100, height: 64, scale: 1 } });
    const file = join(out, `topbar-1100-${name}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
} finally {
  await b.close();
}
