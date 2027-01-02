#!/usr/bin/env node
/** A picture of the remote screen: live with control on, and a Mac without Accessibility.
 *
 *     node scripts/shot-screen.mjs [out-dir]
 *
 *  Not a check. The whole panel is mounted, so it is served over http rather
 *  than opened as a file: the panel writes where it is into the address. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch, web } from './walk-browser.mjs';

const b = await launch('screen-shot', {
  harness: 'scripts/screen-harness.tsx', bare: true,
  routes: { '/screen.jpg': join(web, 'scripts', 'screen-frame.jpg') },
});
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const state of ['live', 'blocked']) {
    await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/screen?state=${state}` });
    await new Promise((r) => setTimeout(r, 2500));
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    const file = join(out, state === 'live' ? 'remote-screen.png' : 'remote-screen-no-accessibility.png');
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
} finally {
  await b.close();
}
