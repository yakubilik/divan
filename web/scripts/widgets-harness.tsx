/** The widget cards as the chat shows them: a question, then one tool call per
 *  card from the phone's fixtures (`app/scripts/fixtures/widgets.json`), drawn
 *  through the real Timeline. `?theme=light` for the light one. Built and
 *  photographed by `scripts/shot-widgets.mjs`. */
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { Timeline } from '../src/components/Timeline';
import { apply, type Item } from '../src/lib/timeline';
import { setThemeChoice, themeCss } from '../src/lib/theme';
import { KEYFRAMES } from '../src/ui/kit';
import F from '../../app/scripts/fixtures/widgets.json';

const q = new URLSearchParams(location.search);
const scheme = q.get('theme') === 'light' ? 'light' : 'dark';
setThemeChoice(scheme);
document.documentElement.dataset.theme = scheme;
const sheet = document.createElement('style');
sheet.textContent = themeCss() + KEYFRAMES;
document.head.appendChild(sheet);
const root = document.getElementById('root')!;
root.className = 'dv-root dv-ambient';
root.dataset.theme = scheme;
root.style.padding = '24px';
root.style.maxWidth = '760px';

const t0 = Date.now() / 1000 - 95;
let seq = 0;
const ev = (event: string, data: any) => ({ event, seq: ++seq, ts: t0 + seq, data });
const events: any[] = [ev('message.user', { text: 'Show me every card you can draw.', attachments: [] })];
for (const [key, input] of Object.entries(F as Record<string, any>)) {
  const id = `w${seq}`;
  const tool = `mcp__divan-widgets__${key.startsWith('chart_') ? 'chart_display_v0' : key}`;
  events.push(ev('tool.use', { id, tool, input }), ev('tool.result', { id, output: 'Shown', is_error: false }));
}
const items = events.reduce<Item[]>((acc, e) => apply(acc, e), []);
// A send that is accepted: the options card is drawn open, as in a live chat.
createRoot(root).render(createElement(Timeline, { items, hostKey: 'h', chatId: 'c', onRespond: async () => {}, onSend: async () => {} }));
