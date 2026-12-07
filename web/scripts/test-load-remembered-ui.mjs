#!/usr/bin/env node
/** A refresh of a chat on a computer that comes from the directory draws that
 *  computer's list once, and nothing of the computer that served the page
 *  before it.
 *
 *     CHROME=/path/to/chrome node scripts/test-load-remembered-ui.mjs
 *
 *  The panel remembers the computer picked last time, but one reached through
 *  the gateway is not in storage: it is only known once the serving computer's
 *  directory has answered. Meanwhile the serving computer is the one focused,
 *  and the sidebar drew it — its name, its agents, its chats — then the
 *  remembered one by its address with "No chats yet", then its chats, then its
 *  agents over them: four panels for one refresh (7 Dec 2026).
 *
 *  Over `load-harness.tsx` with the studio's directory holding `far`, `far`
 *  picked last time and one of its chats in the address, every frame of the
 *  sidebar is read from the first one on: the name on its card and what its
 *  list shows. */
import { checker, launch } from './walk-browser.mjs';

const LOAD_MS = 4000;

/** Runs in every page before its own scripts: the sidebar's look, each frame
 *  it changes in. */
const PROBE = `(() => {
  if (location.pathname === '/__blank.html') return;
  const seen = window.__seen = [];
  const tick = () => {
    const card = document.querySelector('[data-host-card]');
    const list = document.querySelector('[data-chat-list]');
    const side = list?.parentElement;
    const look = JSON.stringify({
      card: card && getComputedStyle(card).visibility !== 'hidden'
        ? card.querySelector('[data-host-name]')?.textContent ?? '' : '',
      chats: [...(list?.querySelectorAll('[data-chat-title]') ?? [])].map((n) => n.textContent),
      empty: !!list && list.innerText.includes('No chats yet'),
      agent: !!side && side.innerText.includes('Hermes on far'),
    });
    if (seen[seen.length - 1] !== look) seen.push(look);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})();`;

const { ok, done } = checker();
const b = await launch('load-remembered', { harness: 'scripts/load-harness.tsx', boot: true });
try {
  await b.size(1440, false);
  await b.page('Page.addScriptToEvaluateOnNewDocument', { source: PROBE });
  await b.page('Page.navigate', { url: `${b.origin}/__blank.html` });
  await b.evaluate(`localStorage.clear(); sessionStorage.clear(); localStorage.setItem('rac.theme', 'dark');
    localStorage.setItem('load.far', '1'); localStorage.setItem('rac.focus', '10.0.0.9:8765');`);
  await b.page('Page.navigate', { url: `${b.origin}/chats/f1` });
  await b.evaluate(`await new Promise((r) => setTimeout(r, ${LOAD_MS}));`);
  const seen = (await b.evaluate('return window.__seen;')).map((s) => JSON.parse(s));
  const last = seen[seen.length - 1];
  const shown = (s) => `${s.card || '(no name)'}: ${s.empty ? 'No chats yet' : s.chats.join(', ') || '(nothing)'}${s.agent ? ' + agent' : ''}`;
  const trail = seen.map(shown).join('\n    ');

  ok('the card names the computer picked last time, and no other', last.card === 'far' && seen.every((s) => !s.card || s.card === 'far'), trail);
  ok('its list is drawn once, whole, with its agent', last.chats.length === 4 && last.agent
    && seen.every((s) => (!s.chats.length && !s.empty) || (s.chats.join() === last.chats.join() && s.agent)), trail);
  ok('no console errors on the way in', !b.drain().length);
} finally {
  b.close();
}
process.exit(done());
