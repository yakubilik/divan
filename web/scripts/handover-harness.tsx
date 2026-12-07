/** A chat where an agent handed over a sign-in: the card in the thread, live,
 *  on a stand-in computer. Its page is a picture the check took of a sign-in
 *  form (`window.__frame`, `__size`, `__focus`), and its `handover.input`
 *  keeps every action that reached it, in order, with the frame its call
 *  named (`window.__inputs`). Built
 *  and driven by `scripts/test-handover-ui.mjs`. */
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { Timeline } from '../src/components/Timeline';
import { apply, type Item } from '../src/lib/timeline';
import { useFleet } from '../src/lib/fleet';
import { setThemeChoice, themeCss } from '../src/lib/theme';
import { host } from './panel-fixture.js';

const w = window as any;
w.__inputs = [];
setThemeChoice('dark');
document.documentElement.dataset.theme = 'dark';
const root = document.getElementById('root')!;
root.className = 'dv-root dv-ambient';
root.dataset.theme = 'dark';
root.style.overflowY = 'auto';
const sheet = document.createElement('style');
sheet.textContent = themeCss();
document.head.appendChild(sheet);

useFleet.setState({
  hosts: { studio: host() as any }, order: ['studio'], focus: 'studio', ready: true,
  call: async (_key: string, type: string, data: any) => {
    if (type === 'handover.frame') {
      return { state: 'open', jpeg: w.__frame, w: w.__size.w, h: w.__size.h, frame: 7, reason: 'login', focus: w.__focus };
    }
    if (type === 'handover.input') {
      // A computer that takes a moment, so keys pressed meanwhile queue.
      await new Promise((r) => setTimeout(r, 30));
      w.__inputs.push(...data.actions.map((a: any) => ({ ...a, frame: data.frame })));
      return { ok: true };
    }
    if (type === 'handover.finish') { w.__finished = data; return {}; }
    return {};
  },
} as any);

const ts = Math.floor(Date.now() / 1000) - 40;
const events = [
  ['message.user', { text: 'Sign in to the shop account and download last month\'s invoice.' }],
  ['message.assistant', { text: 'The sign-in page wants your password, so I have handed it to you. Sign in on the card below and I will carry on from there.' }],
  ['handover.open', { handover_id: 'h1', reason: 'login', url: 'https://accounts.google.com/v3/signin/identifier',
    title: 'Sign in', deadline: ts + 600 }],
] as const;
const items = events.reduce<Item[]>((acc, [event, data], i) =>
  apply(acc, { seq: i + 1, chat_id: 'c1', event, data, ts: ts + i } as any), []);

createRoot(root).render(createElement('div', { style: { maxWidth: 760, margin: '0 auto', padding: 24 } },
  createElement(Timeline, { hostKey: 'studio', chatId: 'c1', items, onRespond: async () => {} })));
