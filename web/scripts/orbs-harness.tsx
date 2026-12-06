/** Every Thinking orb the panel draws — the nine states at both sizes — through
 *  the panel's own `AgentOrb`, on the panel's own page and theme; and beside
 *  them the package's `ThinkingOrb` bare, with nothing of ours around it.
 *  `?theme=light|dark`. Built and photographed by `scripts/shot-orbs.mjs`, which
 *  reads each canvas back through `window.orbs()`. */
import { createElement as h } from 'react';
import { createRoot } from 'react-dom/client';
import { ThinkingOrb } from 'thinking-orbs';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { ORB_STATES } from '../src/lib/orb';
import { setThemeChoice, themeCss } from '../src/lib/theme';
import { KEYFRAMES } from '../src/ui/kit';
import { AgentOrb } from '../src/ui/orb';

const q = new URLSearchParams(location.search);
const scheme = q.get('theme') === 'light' ? 'light' : 'dark';
setThemeChoice(scheme);
const sheet = document.createElement('style');
sheet.textContent = themeCss() + KEYFRAMES;
document.head.appendChild(sheet);
const root = document.getElementById('root')!;
root.className = 'dv-root dv-ambient';
root.dataset.theme = scheme;
root.style.padding = '16px';

const cell = { width: 84, height: 76, display: 'flex', alignItems: 'center', justifyContent: 'center' } as const;
createRoot(root).render(h('div', null, ORB_STATES.map((state) => h('div', {
  key: state, style: { display: 'flex', alignItems: 'center', borderBottom: '1px solid var(--dv-line2)' },
}, [
  h('span', { key: 'n', className: 'dv-meta', style: { width: 110 } }, state),
  h('span', { key: '64', style: cell, 'data-ours': `${state}-64` }, h(AgentOrb, { state, size: 64 })),
  h('span', { key: '20', style: cell, 'data-ours': `${state}-20` }, h(AgentOrb, { state, size: 20 })),
  h('span', { key: 'b64', style: cell, 'data-bare': `${state}-64` }, h(ThinkingOrb, { state, size: 64 })),
  h('span', { key: 'b20', style: cell, 'data-bare': `${state}-20` }, h(ThinkingOrb, { state, size: 20 })),
]))));

/** The panel's own theme switch, for a check that flips it under a live orb. */
(window as any).setTheme = setThemeChoice;

/** Each canvas's own pixels, by which column it is in and what it shows. */
(window as any).orbs = () => {
  const out: Record<string, string> = {};
  for (const el of document.querySelectorAll<HTMLElement>('[data-ours],[data-bare]')) {
    const c = el.querySelector('canvas');
    if (c) out[`${el.dataset.ours ? 'ours' : 'bare'}:${el.dataset.ours ?? el.dataset.bare}`] = c.toDataURL('image/png');
  }
  return out;
};
