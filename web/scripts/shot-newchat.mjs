#!/usr/bin/env node
/** A picture of the Chat place right after New chat, in both themes.
 *
 *     node scripts/shot-newchat.mjs [out-dir]
 *
 *  Not a check. The whole panel is mounted, so it is served over http rather
 *  than opened as a file: the panel writes where it is into the address. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('newchat-shot', { harness: 'scripts/newchat-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const scheme of ['dark', 'light']) {
    await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/chats?theme=${scheme}` });
    await new Promise((r) => setTimeout(r, 2000));
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    const file = join(out, `chat-new-chat${scheme === 'dark' ? '' : '-light'}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
} finally {
  await b.close();
}
