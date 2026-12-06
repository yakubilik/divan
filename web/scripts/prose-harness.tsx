/** An answer with a pipe table, two diagrams, a broken diagram and a fence
 *  still streaming, drawn by `Prose` in a chat-wide column; or, with
 *  `?wide=360`, the diagram that is wider than a chat, in a column that many
 *  pixels wide (`window.__column(730)` changes it). Built and driven by
 *  `scripts/test-prose-ui.mjs`. */
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { Prose } from '../src/components/Bubble';
import { setThemeChoice, themeCss } from '../src/lib/theme';
import { ShareContext } from '../src/components/ShareChip';
import { useFleet } from '../src/lib/fleet';
import WIDE from '../../app/scripts/fixtures/wide-sequence.mmd';

const q = new URLSearchParams(location.search);
const scheme = q.get('theme') === 'light' ? 'light' : 'dark';
const style = document.createElement('style');
style.textContent = themeCss();
document.head.appendChild(style);
setThemeChoice(scheme);
document.documentElement.dataset.theme = scheme;
const root = document.getElementById('root')!;
root.className = 'dv-root';
root.dataset.theme = scheme;

const fence = '```';
export const ANSWER = [
  'Line by line, a normal month:',
  '',
  '| Service | What it does | Monthly |',
  '|---|---|--:|',
  '| **AWS EC2 app** (`t4g.medium`) | API, web, Keycloak | ~30 $ |',
  '| **ElevenLabs** | The voice of the virtual student | 99 $ |',
  '| **Cloudflare Stream** | Videos | 6 $ |',
  '',
  'Chart:',
  '',
  `${fence}mermaid`,
  'xychart-beta horizontal',
  '    title "A normal month (TL)"',
  '    x-axis ["ElevenLabs", "App server", "Rehearsals", "Database"]',
  '    y-axis "TL" 0 --> 5500',
  '    bar [4950, 1500, 2000, 850]',
  fence,
  '',
  `${fence}mermaid`,
  'pie title Where it goes',
  '    "ElevenLabs" : 4950',
  '    "AWS" : 4100',
  '    "Rehearsals" : 2000',
  fence,
  '',
  'The broken one:',
  '',
  `${fence}mermaid`,
  'this is not mermaid at all {{{',
  fence,
  '',
  'Still being written:',
  '',
  `${fence}mermaid`,
  'pie title Half',
].join('\n');

// The daemon, as far as a shared key's chip asks it: every call written down.
(window as any).__calls = [];
useFleet.setState({
  call: async (host: string, type: string, data: any) => {
    (window as any).__calls.push({ host, type, data });
    if (data.service === 'rac-secret-gone') throw Object.assign(new Error('gone'), { code: 'secret_gone' });
    return { value: 'the-value-123' };
  },
} as any);
const SHARED = 'Password: [secret-share rac-secret-grikoc-deneme Gri Koc trial password] and the old one: [secret-share rac-secret-gone]';
const now = Date.now() / 1000;

const wide = Number(q.get('wide'));
if (wide) {
  const column = (px: number) => { document.getElementById('column')!.style.width = `${px}px`; };
  (window as any).__column = column;
  createRoot(root).render(
    createElement('div', { id: 'column', style: { width: wide, color: 'var(--ink)', fontSize: 15, lineHeight: '22px' } },
      createElement(Prose, { text: `It goes like this:\n\n${fence}mermaid\n${WIDE.trim()}\n${fence}\n\nAnd that is all of it.` })),
  );
} else createRoot(root).render(
  createElement('div', { style: { width: 760, padding: 24, color: 'var(--ink)', fontSize: 15, lineHeight: '22px' } },
    createElement(Prose, { text: ANSWER }),
    createElement('div', { 'data-case': 'live' },
      createElement(ShareContext.Provider, { value: { hostKey: 'studio', chatId: 'c1', sentAt: now - 60 } },
        createElement(Prose, { text: SHARED }))),
    createElement('div', { 'data-case': 'old' },
      createElement(ShareContext.Provider, { value: { hostKey: 'studio', chatId: 'c1', sentAt: now - 4000 } },
        createElement(Prose, { text: SHARED }))),
    createElement('div', { 'data-case': 'nochat' }, createElement(Prose, { text: SHARED }))),
);
