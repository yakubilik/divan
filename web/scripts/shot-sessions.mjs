#!/usr/bin/env node
/** A picture of the "asks you" window at a phone's width, with a reply typed
 *  into its box so the send button beside the microphone is armed.
 *
 *     node scripts/shot-sessions.mjs [out-dir]
 *
 *  Leaves `asks-you-narrow.png` (and `-light`). Not a check: what it leaves is
 *  the thing to look at. Needs a browser, like `test-divan-ui.mjs`. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './walk-browser.mjs';

const b = await launch('sessions', { harness: 'scripts/sessions-harness.tsx', bare: true });
const out = resolve(process.argv[2] || b.build);
mkdirSync(out, { recursive: true });
const { page } = b;
const evaluate = (expression) => b.evaluate(`return (${expression});`);
let failed = false;
try {
  // The browser's own speech engine is enough for the microphone to be drawn.
  await page('Page.addScriptToEvaluateOnNewDocument', {
    source: 'window.SpeechRecognition = window.webkitSpeechRecognition = window.webkitSpeechRecognition || function () {};',
  });
  for (const scheme of ['dark', 'light']) {
    await page('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await page('Page.navigate', { url: `${b.origin}/?theme=${scheme}` });
    for (let i = 0; i < 60 && !(await evaluate(`!!document.querySelector('input[placeholder^="Reply to"]')`)); i++) {
      await new Promise((r) => setTimeout(r, 250));
    }
    await page('Runtime.evaluate', { expression: `document.querySelector('input[placeholder^="Reply to"]').focus()` });
    await page('Input.insertText', { text: 'Use the test keys first' });
    await new Promise((r) => setTimeout(r, 800));
    const seen = await evaluate(`(() => {
      const box = document.querySelector('input[placeholder^="Reply to"]').parentElement;
      const fits = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.left >= 0 && r.right <= innerWidth + 0.5; };
      const send = box.querySelector('button[aria-label="Send"]');
      const mic = [...box.querySelectorAll('button')].find((b) => b !== send);
      return { send: send?.dataset.send, sendFits: !!send && fits(send), mic: !!mic && fits(mic) };
    })()`);
    console.log(scheme, JSON.stringify(seen));
    if (seen?.send !== 'armed' || !seen.sendFits || !seen.mic) failed = true;
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    const file = join(out, `asks-you-narrow${scheme === 'dark' ? '' : '-light'}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(file);
  }
} finally {
  await b.close();
}
process.exit(failed ? 1 : 0);
