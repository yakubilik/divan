#!/usr/bin/env node
/** After one `resident.list` failure on connect, the web panel's roster fills
 *  in on its next refresh without a page reload.
 *
 *     CHROME=/opt/browsers/chrome-bin node scripts/test-roster-recovery-ui.mjs
 */
import { rmSync } from 'node:fs';
import { checker, launch } from './walk-browser.mjs';

const { ok, done } = checker();
const b = await launch('roster-recovery', { harness: 'scripts/load-harness.tsx', boot: true });
try {
  await b.size(1440, false);
  await b.page('Page.navigate', { url: `${b.origin}/__blank.html` });
  await b.evaluate(`localStorage.clear(); sessionStorage.clear();
    localStorage.setItem('rac.theme', 'dark');
    localStorage.setItem('load.failResidents', '1');`);

  await b.page('Page.navigate', { url: `${b.origin}/chats/c1` });
  await b.evaluate(`window.__pageNonce = 'single-load';`);

  // Wait until the first pass has drawn the sidebar and the first resident.list has failed.
  const first = await b.evaluate(`
    for (let i = 0; i < 80; i++) {
      const asked = (window.__asked || []).filter((t) => t === 'resident.list').length;
      const list = document.querySelector('[data-chat-list]');
      if (asked >= 1 && list && list.getAttribute('aria-busy') !== 'true') break;
      await new Promise((r) => setTimeout(r, 25));
    }
    await new Promise((r) => setTimeout(r, 80));
    const side = document.querySelector('.dv-chatlist')?.innerText || '';
    return {
      asked: (window.__asked || []).filter((t) => t === 'resident.list').length,
      hasAgentsHeading: side.includes('AGENTS'),
      hasHermes: side.includes('Hermes'),
      hasIris: side.includes('Iris'),
      hasEmptyCta: side.includes('An agent lives here'),
    };
  `);

  ok('the first resident.list failed and the roster starts empty without claiming no agents exist',
    first.asked === 1 && first.hasAgentsHeading && !first.hasHermes && !first.hasIris && !first.hasEmptyCta,
    JSON.stringify(first));

  // Wait for the roster's next refresh — no reload, no navigation.
  const recovered = await b.evaluate(`
    for (let i = 0; i < 160; i++) {
      const side = document.querySelector('.dv-chatlist')?.innerText || '';
      if (side.includes('Hermes') && side.includes('Iris')) break;
      await new Promise((r) => setTimeout(r, 50));
    }
    const side = document.querySelector('.dv-chatlist')?.innerText || '';
    return {
      nonce: window.__pageNonce,
      navCount: performance.getEntriesByType('navigation').length,
      asked: (window.__asked || []).filter((t) => t === 'resident.list').length,
      hasHermes: side.includes('Hermes'),
      hasIris: side.includes('Iris'),
    };
  `);

  ok('on its next refresh the roster asks resident.list again and shows Hermes and Iris',
    recovered.asked >= 2 && recovered.hasHermes && recovered.hasIris,
    JSON.stringify(recovered));
  ok('no page reload happened', recovered.nonce === 'single-load' && recovered.navCount === 1,
    JSON.stringify(recovered));
  ok('no console errors while recovering', !b.drain().length);

  if (process.env.ROSTER_SHOT) {
    await b.shot(process.env.ROSTER_SHOT, 1440, false);
  }
} finally {
  b.close();
  rmSync(b.build, { recursive: true, force: true, maxRetries: 20, retryDelay: 50 });
}
process.exit(done());
