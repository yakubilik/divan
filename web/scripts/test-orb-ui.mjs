#!/usr/bin/env node
/** The panel's Thinking orbs in a real browser: under reduced motion every orb
 *  holds one still frame, without it every orb moves, and flipping the panel's
 *  theme redraws a live orb in the other theme's ink — the same pixels a page
 *  opened in that theme draws. The page is `scripts/orbs-harness.tsx`: the nine
 *  states at both sizes through the panel's own `AgentOrb`.
 *
 *     CHROME=/path/to/chrome node scripts/test-orb-ui.mjs */
import { rmSync } from 'node:fs';
import { launch } from './walk-browser.mjs';

const browser = await launch('orb-ui', {
  harness: 'scripts/orbs-harness.tsx', bare: true, style: 'html,body,#root{height:auto}body{overflow:auto}',
});
const { cdp } = browser;
const local = browser.origin;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function open(theme, reduced) {
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  const p = (m, q) => cdp(m, q, sessionId);
  await p('Page.enable');
  await p('Runtime.enable');
  // Tall enough for the whole grid: the library pauses an orb out of view.
  await p('Emulation.setDeviceMetricsOverride', { width: 800, height: 1000, deviceScaleFactor: 2, mobile: false });
  await p('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: reduced ? 'reduce' : 'no-preference' }] });
  await p('Page.navigate', { url: `${local}/?theme=${theme}` });
  await sleep(1200);
  const run = async (expression) => (await p('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.value;
  return { run, close: () => cdp('Target.closeTarget', { targetId }) };
}

let failed = 0;
let passed = 0;
const check = (ok, what) => { if (ok) passed++; else { failed++; console.error(`FAIL ${what}`); } };
const ours = (all) => Object.fromEntries(Object.entries(all).filter(([k]) => k.startsWith('ours:')));

try {
  for (const theme of ['dark', 'light']) {
    const still = await open(theme, true);
    const a = ours(await still.run('window.orbs()'));
    await sleep(700);
    const b = ours(await still.run('window.orbs()'));
    check(Object.keys(a).length === 18, `${theme}: 18 orbs drawn under reduced motion (${Object.keys(a).length})`);
    for (const k of Object.keys(a)) check(a[k] === b[k], `${theme}: ${k} holds still under reduced motion`);
    await still.close();

    const live = await open(theme, false);
    const c = ours(await live.run('window.orbs()'));
    await sleep(700);
    const d = ours(await live.run('window.orbs()'));
    for (const k of Object.keys(c)) check(c[k] !== d[k], `${theme}: ${k} moves without reduced motion`);
    await live.close();
  }

  // The theme switch under a live page: still frames, so the pixels can be held
  // against a page opened in the other theme from the start.
  const dark = await open('dark', true);
  const before = ours(await dark.run('window.orbs()'));
  await dark.run("window.setTheme('light')");
  await sleep(500);
  const after = ours(await dark.run('window.orbs()'));
  await dark.close();
  const light = await open('light', true);
  const fresh = ours(await light.run('window.orbs()'));
  await light.close();
  for (const k of Object.keys(before)) {
    check(before[k] !== after[k], `${k} redraws when the panel turns light`);
    check(after[k] === fresh[k], `${k} after the switch is the light page's frame`);
  }
} finally {
  await browser.close();
  rmSync(browser.build, { recursive: true, force: true });
}

console.log(`test-orb-ui: ${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
