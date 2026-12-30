#!/usr/bin/env node
/** A first walk through the panel of the daemon `daemon.sh start` left in FOLDER.
 *
 *     node .claude/skills/verify/look.mjs FOLDER
 *
 *  Copy it into FOLDER and change the steps to the ones a person would take to
 *  reach what you changed. Real key and mouse events: a click the page cannot
 *  receive (covered, off the screen) must fail here as it would for them. */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const home = resolve(process.argv[2]);
const { launch } = await import(resolve('web/scripts/walk-browser.mjs'));
const link = readFileSync(`${home}/link`, 'utf8').trim();
const b = await launch('verify', { at: link });
const say = (what, v) => console.log(`${what}:`, JSON.stringify(v));

/** Presses the first visible thing whose name or text is `name`, where it stands. */
async function press(name) {
  const at = await b.evaluate(`
    const name = ${JSON.stringify(name)};
    const el = [...document.querySelectorAll('button, a, [role=button], [role=tab], [role=menuitem], input, textarea')]
      .find((e) => e.getClientRects().length && [e.getAttribute('aria-label'), e.placeholder, e.innerText?.trim()].includes(name));
    if (!el) return null;
    el.scrollIntoView({ block: 'nearest' });
    const r = el.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
    const top = document.elementFromPoint(x, y);
    return { x, y, covered: !(top && (el.contains(top) || top.contains(el))) };`);
  if (!at || at.covered) throw new Error(`"${name}" ${at ? 'is covered by something' : 'is not on the screen'}`);
  for (const type of ['mousePressed', 'mouseReleased']) {
    await b.page('Input.dispatchMouseEvent', { type, x: at.x, y: at.y, button: 'left', clickCount: 1 });
  }
  await b.settle();
}
const type = (text) => b.page('Input.insertText', { text });
const text = () => b.evaluate('return document.querySelector("#root").innerText');

try {
  await b.size(1440, false);
  await b.page('Page.navigate', { url: link });
  await b.settle();
  await b.shot(`${home}/1-open.png`, 1440, false);

  await press('Tell Divan what to do.');
  await type('Say hello.');
  await b.settle();
  await b.shot(`${home}/2-typed.png`, 1440, false);

  await press('Chats');
  say('chats', (await text()).slice(0, 400));
  await b.shot(`${home}/3-chats.png`, 1440, false);

  await b.size(430, true);                       // the phone's width
  await b.reload();
  await b.shot(`${home}/4-phone.png`, 430, true);
} finally {
  // Empty, or it is a finding. A daemon with no tool pool answers 404 for its list.
  say('page errors', b.drain().filter((p) => !p.includes('havuz.json')));
  b.close();
}
