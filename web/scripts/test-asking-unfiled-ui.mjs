#!/usr/bin/env node
/** A ticket in the holding place that stops on a question, in a real browser.
 *
 *     CHROME=/path/to/chrome node scripts/test-asking-unfiled-ui.mjs
 *
 *  The Dashboard on the daemon's own snapshot (`fixtures/unfiled-ask-snapshot.json`)
 *  with nothing seeded into the floating chat: the window must open by itself
 *  with the question whole in it, and an answer typed and sent must be one
 *  `ustabasi.note` on that ticket, with the window still open after it. With
 *  USTABASI_SHOTS set it leaves `dashboard-asking-unfiled.png` there.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { checker, launch, web } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('asking-unfiled-ui', { harness: 'scripts/asking-unfiled-harness.tsx', bare: true });
const { page, evaluate } = b;

const SNAP = JSON.parse(readFileSync(join(web, 'scripts', 'fixtures', 'unfiled-ask-snapshot.json'), 'utf8'));
const ASKING = SNAP.unfiled.find((c) => c.agent_status === 'asking');
const THREAD = `studio:${ASKING.id}`;
const ANSWER = 'Keep it on example.dev';

try {
  console.log('── dashboard-asking-unfiled (1440×900)');
  await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
  await page('Page.navigate', { url: `${b.origin}/` });
  const up = await evaluate(`
    for (let i = 0; i < 100; i++) {
      if (document.querySelector('[data-asking-window] [data-panel]')) return true;
      await new Promise((r) => setTimeout(r, 100));
    }
    return false;`);
  ok('the floating chat opens on the Dashboard by itself', up);
  if (up) {
    const seen = await evaluate(`
      const win = document.querySelector('[data-asking-window]');
      const r = win.querySelector('[data-panel]').getBoundingClientRect();
      return { id: win.getAttribute('data-asking-window'), text: win.textContent,
               onScreen: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight,
               dashboard: !!document.querySelector('h1.dv-greet') };`);
    ok('…on that ticket, wholly on screen, over the Dashboard',
      seen.id === THREAD && seen.onScreen && seen.dashboard, JSON.stringify({ ...seen, text: undefined }));
    ok('the headline counts it: one thing needs you', (await evaluate(`return document.querySelector('[data-summary] [data-said="needs"]').textContent;`)) === '1 thing needs you');
    ok('…with the question whole in it', seen.text.includes(ASKING.agent_detail), seen.text.slice(0, 300));
    if (process.env.USTABASI_SHOTS) {
      await evaluate('await new Promise((r) => setTimeout(r, 200));');
      const shot = await page('Page.captureScreenshot', { format: 'png' });
      writeFileSync(join(process.env.USTABASI_SHOTS, 'dashboard-asking-unfiled.png'), Buffer.from(shot.data, 'base64'));
      console.log(`  · picture in ${process.env.USTABASI_SHOTS}/dashboard-asking-unfiled.png`);
    }
    // Typed the way a person types — focus, then the text — and sent the way
    // the box sends: its Enter key (the composer has no button of its own).
    await evaluate(`document.querySelector('[data-asking-window] input[type="text"]').focus();`);
    await page('Input.insertText', { text: ANSWER });
    const key = { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 };
    await page('Input.dispatchKeyEvent', { type: 'keyDown', ...key, text: '\r' });
    await page('Input.dispatchKeyEvent', { type: 'keyUp', ...key });
    const sent = await evaluate(`
      await new Promise((r) => setTimeout(r, 400));
      return { notes: window.__asked.filter((a) => a.type === 'ustabasi.note'),
               open: document.querySelector('[data-asking-window]')?.getAttribute('data-asking-window') ?? null,
               lines: [...document.querySelectorAll('[data-asking-window] [data-asking-line]')].map((e) => e.getAttribute('data-asking-line')) };`);
    ok('pressing send is one ustabasi.note on ticket 348, with the words typed',
      sent.notes.length === 1 && sent.notes[0].key === 'studio' && sent.notes[0].data.id === 348
        && sent.notes[0].data.text === ANSWER, JSON.stringify(sent));
    ok('…and the window stays open, the answer under the question',
      sent.open === THREAD && (sent.lines || []).join(',') === 'agent,you', JSON.stringify(sent));
  }
} finally {
  await b.close();
}

process.exit(done());
