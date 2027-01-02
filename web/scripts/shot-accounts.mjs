#!/usr/bin/env node
/** The Account sheet and Settings › Accounts after #525.
 *
 *     node scripts/shot-accounts.mjs [out-dir]
 *
 *  Not a check. Served over http, the way `shot-newchat.mjs` serves its page. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('accounts-shot', { harness: 'scripts/accounts-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  for (const [view, name] of [['sheet', 'account-sheet'], ['sheet-error', 'account-sheet-error'],
                              ['settings-error', 'settings-accounts-error']]) {
    await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/accounts?view=${view}` });
    await new Promise((r) => setTimeout(r, 2000));
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    const file = join(out, `${name}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
} finally {
  await b.close();
}
process.exit(0);
