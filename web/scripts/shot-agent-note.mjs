#!/usr/bin/env node
/** A picture of notes from other agents in a chat: one opened, one closed.
 *
 *     node scripts/shot-agent-note.mjs [out-dir]
 *
 *  Not a check; `test-agent-note.mjs` is. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('agent-note-shot', {
  harness: 'scripts/agent-note-harness.tsx', bare: true, style: 'body{overflow:auto}',
});
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
try {
  await page('Emulation.setDeviceMetricsOverride', { width: 1000, height: 700, deviceScaleFactor: 2, mobile: false });
  await page('Page.navigate', { url: `${b.origin}/` });
  for (let i = 0; i < 150; i++) {
    const up = await page('Runtime.evaluate', { expression: `!!document.querySelector('[data-agent-note]')`, returnByValue: true });
    if (up.result?.value) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  const r = await page('Runtime.evaluate', { expression: `document.querySelector('[data-agent-note="c-planner"] button').click()` });
  if (r.exceptionDetails) throw new Error(`the harness did not come up: ${r.exceptionDetails.exception?.description}`);
  await new Promise((r) => setTimeout(r, 300));
  const shot = await page('Page.captureScreenshot', { format: 'png' });
  const file = join(out, 'web-agent-note.png');
  writeFileSync(file, Buffer.from(shot.data, 'base64'));
  console.log(file);
} finally {
  await b.close();
}
