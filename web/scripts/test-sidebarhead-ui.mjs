#!/usr/bin/env node
/** The head of the Chat place's list in a real browser, in both themes: the
 *  machine card alone and the whole width of the list, its name whole and
 *  without `.local`, and hiding the list a panel icon on the top line over it
 *  — which the rail's own icon undoes.
 *
 *     node scripts/test-sidebarhead-ui.mjs [out-dir]
 *
 *  Pictures (`chat-sidebar-head.png`, `chat-sidebar-head-light.png`) go to the
 *  out-dir, else $USTABASI_SHOTS, else .test-build/sidebarhead-ui/shots. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('sidebarhead-ui', { harness: 'scripts/sidebarhead-harness.tsx', bare: true });
const build = b.build;
const out = resolve(process.argv[2] || process.env.USTABASI_SHOTS || join(build, 'shots'));
mkdirSync(out, { recursive: true });
const { page, evaluate: run } = b;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const measure = () => run(`
  const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height }; };
  const list = document.querySelector('.dv-chatlist');
  const head = document.querySelector('[data-sidebar-head]');
  const card = head?.querySelector('[data-host-card]');
  const name = head?.querySelector('[data-host-name]');
  const line = document.querySelector('.dv-topline');
  const hide = document.querySelector('button[aria-label="Hide the chat list"]');
  const theme = document.querySelector('.dv-topline .dv-icon-btn[aria-label^="Switch to"]');
  return {
    list: box(list), card: box(card?.parentElement), hide: box(hide), theme: box(theme),
    headButtons: head ? head.querySelectorAll(':scope > button, :scope > div > button:not([data-host-card])').length : -1,
    name: name?.textContent, clipped: name ? name.scrollWidth > name.clientWidth : null,
    hideInLine: !!hide && !!line?.contains(hide), hidePath: hide?.querySelector('path')?.getAttribute('d') ?? null,
    hideClass: hide?.className ?? null,
  };`);

try {
  for (const scheme of ['dark', 'light']) {
    console.log(`── the list's head, ${scheme}`);
    await page('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await page('Page.navigate', { url: `${b.origin}/chats?theme=${scheme}` });
    await sleep(2000);
    await run(`localStorage.removeItem('rac.sidebar');`);
    const m = await measure();
    ok('the card is alone in its row: no other button beside it', m.headButtons === 0, JSON.stringify(m));
    ok('the card spans the list, 8px in on each side',
      !!m.card && !!m.list && Math.abs(m.card.l - (m.list.l + 8)) < 1 && Math.abs(m.card.r - (m.list.r - 8 - 1)) < 1.5,
      JSON.stringify({ card: m.card, list: m.list }));
    ok('the name reads studio-workstation, no .local, not cut', m.name === 'studio-workstation' && m.clipped === false,
      JSON.stringify({ name: m.name, clipped: m.clipped }));
    ok('hide is on the top line, a panel icon, the size of the line’s other icons, level with them, its right edge over the card’s',
      m.hideInLine && /^M5 4h14/.test(m.hidePath ?? '') && /dv-icon-btn/.test(m.hideClass ?? '')
        && Math.abs(m.hide.w - m.theme.w) < 0.5 && Math.abs(m.hide.h - m.theme.h) < 0.5 && Math.abs(m.hide.t - m.theme.t) < 0.5
        && Math.abs(m.hide.r - m.card.r) < 2,
      JSON.stringify({ hide: m.hide, theme: m.theme, card: m.card, path: m.hidePath }));
    const file = join(out, `chat-sidebar-head${scheme === 'dark' ? '' : '-light'}.png`);
    const shot = await page('Page.captureScreenshot', { format: 'png' });
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(`  ${file}`);

    // The card still opens the other computer, and picking it focuses it.
    await run(`document.querySelector('[data-host-card]').click(); await new Promise((r) => setTimeout(r, 200));`);
    ok('a press on the card lists the other computer', await run(
      `return [...document.querySelectorAll('[data-sidebar-head] button')].some((b) => b.textContent.includes('mini'));`));
    await run(`[...document.querySelectorAll('[data-sidebar-head] button')].find((b) => b.textContent.includes('mini')).click();
      await new Promise((r) => setTimeout(r, 200));`);
    ok('picking it makes it the card', (await measure()).name === 'mini');

    // Hide, then show from the rail.
    await run(`document.querySelector('button[aria-label="Hide the chat list"]').click(); await new Promise((r) => setTimeout(r, 200));`);
    const railed = await run(`const l = document.querySelector('.dv-chatlist'); const s = l?.querySelector('button[aria-label="Show the chat list"]');
      const t = document.querySelector('.dv-topline .dv-icon-btn[aria-label^="Switch to"]');
      return { w: l?.getBoundingClientRect().width, show: !!s, cls: s?.className, sw: s?.getBoundingClientRect().width, tw: t?.getBoundingClientRect().width,
               path: s?.querySelector('path')?.getAttribute('d'), hide: !!document.querySelector('button[aria-label="Hide the chat list"]') };`);
    ok('hide leaves the 48px rail, and no hide control', railed.w === 48 && !railed.hide, JSON.stringify(railed));
    ok('the rail’s show is the same quiet panel icon', railed.show && /dv-icon-btn/.test(railed.cls) && railed.sw === railed.tw
      && /^M5 4h14/.test(railed.path ?? ''), JSON.stringify(railed));
    const rail = await page('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(build, `rail-${scheme}.png`), Buffer.from(rail.data, 'base64'));
    await run(`document.querySelector('button[aria-label="Show the chat list"]').click(); await new Promise((r) => setTimeout(r, 200));`);
    ok('show brings the list back', (await measure()).list?.w === 260);
  }
} finally { await b.close(); }
process.exit(done());
