#!/usr/bin/env node
/** The send disc's metal ring and the dictation glow, drawn by the real
 *  packages in a browser that has WebGL (the other `-ui` tests run without).
 *
 *     CHROME=/path/to/chrome node scripts/test-send-disc-ui.mjs
 *
 *  metal-fx keeps its own element invisible until its first frame, and marks a
 *  ring mounted as the last one left as lost before it draws. So for each way
 *  a disc is lit: the button is there at once, and the ring comes after it.
 *
 *  With USTABASI_SHOTS set it leaves `send-disc.png` and `dictation-glow.png`.
 */
import { join } from 'node:path';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('send-disc-ui', { harness: 'scripts/send-disc-harness.tsx', gl: true });
const shots = process.env.USTABASI_SHOTS;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

/** Whether the button can be seen, now and once the ring has had its time;
 *  and whether the ring was drawn. */
const disc = () => b.evaluate(`
  const seen = () => {
    const el = document.querySelector('button.dv-send');
    const r = el.getBoundingClientRect();
    return r.width > 0 && el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
      && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)?.closest('button') === el;
  };
  const drawn = () => {
    const el = document.querySelector('.dv-send-metal .metal-fx-root');
    return !!el && getComputedStyle(el).visibility === 'visible';
  };
  const first = seen();
  for (let i = 0; i < 60 && !drawn(); i++) await new Promise((r) => setTimeout(r, 50));
  return { first, after: seen(), ring: drawn() };`);

/** How many pixels of the box have a colour of their own. */
const coloured = async () => {
  const { data } = await b.page('Page.captureScreenshot', { format: 'png' });
  return b.evaluate(`
    const img = new Image(); img.src = 'data:image/png;base64,${data}'; await img.decode();
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height;
    const g = c.getContext('2d'); g.drawImage(img, 0, 0);
    const d = g.getImageData(60, 60, 680, 56).data; let n = 0;
    for (let i = 0; i < d.length; i += 4) if (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 40) n++;
    return n;`);
};

try {
  await b.size(1000, false);
  await b.cold('/');
  const gl = await b.evaluate(`return !!document.createElement('canvas').getContext('webgl2');`);
  ok('the browser has WebGL2', gl);
  for (const [name, go] of [
    ['a turn running', `__set({ mode: 'stop' });`],
    ['another chat, its turn running too', `__set({ chat: 2 });`],
    ['back again', `__set({ chat: 1 });`],
    ['a send that goes straight on to Stop', `__set({ mode: 'idle' }); __set({ mode: 'stop' });`],
    ['a turn that ends, and text in the box', `__set({ mode: 'idle' }); __set({ mode: 'send' });`],
  ]) {
    await b.evaluate(go);
    const seen = await disc();
    ok(`${name}: the button is there at once and stays, and the ring is drawn`,
      seen.first && seen.after && seen.ring, JSON.stringify(seen));
  }
  if (shots) await b.shot(join(shots, 'send-disc.png'), 1000, false);

  for (const time of ['first', 'second']) {
    await b.evaluate(`__set({ glow: true }); window.__talking = setInterval(() => __hear(0.8), 8);`);
    // The glow eases in, and slowly where it is drawn in software.
    let colour = 0;
    for (let i = 0; i < 12 && colour <= 1500; i++) { await wait(400); colour = await coloured(); }
    ok(`the ${time} dictation glows in colour`, colour > 1500, `${colour} coloured pixels`);
    if (shots && time === 'first') await b.shot(join(shots, 'dictation-glow.png'), 1000, false);
    await b.evaluate(`clearInterval(window.__talking); __hear(0); __set({ glow: false });`);
    await wait(600);
  }
  const problems = b.drain();
  ok('nothing was logged as an error', problems.length === 0, problems.join('\n    '));
} finally { b.close(); }
process.exit(done());
