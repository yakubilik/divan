/** A conversation that filed tickets in every state, and heard back from three.
 *
 *  Built and driven by `scripts/test-task-rows-ui.mjs`: a real browser, so the
 *  rows' movements are its computed styles and the pictures are what a person
 *  sees. `?only=<state>` draws one row of that state alone, for its picture.
 *  Go details records the ticket it was pressed for in `window.opened`. */
import { createRoot } from 'react-dom/client';
import '../src/styles/divan-tokens.css';
import '../src/styles/divan-components.css';
import '../src/styles/divan-app.css';
import { Timeline } from '../src/components/Timeline';
import { apply, type Item } from '../src/lib/timeline';
import { themeCss } from '../src/lib/theme';
import type { RowState } from '../src/lib/task-row';
import { BLOCKED_139, DONE_157, FAILED } from './notice-fixture.js';

const TICKETS: Record<number, { title: string; state: RowState; round?: number; column: string; detail?: string }> = {
  183: { title: 'Show pending agent questions as a floating chat on the dashboard', state: 'running', round: 2, column: 'In Progress',
         detail: 'Round 2: wiring the floating chat to the questions feed' },
  184: { title: 'Draft the onboarding email sequence', state: 'queued', column: 'Queued' },
  185: { title: 'Refund policy page', state: 'done', column: 'Done' },
  186: { title: 'Rebuild the panel bundle', state: 'failed', column: 'In Progress' },
  187: { title: 'Stripe keys for the live account', state: 'blocked', column: 'In Progress' },
};
const only = new URLSearchParams(location.search).get('only');
const ids = Object.keys(TICKETS).map(Number).filter((id) => !only || TICKETS[id].state === only);

let seq = 0;
const now = Date.now() / 1000;
const ev = (event: string, data: any) => ({ event, data, seq: ++seq, ts: now + seq });
const events = [
  ev('message.user', { text: 'File the dashboard questions, the onboarding emails and the rest.', attachments: [] }),
  ...ids.flatMap((id) => [
    ev('tool.use', { id: `u${id}`, tool: 'Bash', input: { command: 'ustabasi add ticket.json' } }),
    ev('tool.result', { id: `u${id}`, output: `#${id} queued: ${TICKETS[id].title}  (worker opus, verifier opus)` }),
  ]),
  ev('message.assistant', { segment: 1, text: only ? 'Filed it.' : 'Filed all five. I will tell you here when they end.' }),
  ...(only ? [] : [DONE_157, BLOCKED_139, FAILED].map((text) => ev('message.user', { text, attachments: [] }))),
];
const items = events.reduce<Item[]>((acc, e) => apply(acc, e as any), []);

declare global { interface Window { opened: number[] } }
window.opened = [];

const scheme = new URLSearchParams(location.search).get('theme') === 'light' ? 'light' : 'dark';
document.documentElement.dataset.theme = scheme;
const root = document.getElementById('root')!;
root.className = 'dv-root dv-ambient';
root.dataset.theme = scheme;
const sheet = document.createElement('style');
sheet.textContent = themeCss();
document.head.appendChild(sheet);

createRoot(root).render(
  <div data-chat style={{ maxWidth: 760, margin: '0 auto', padding: 16, minHeight: '100%', boxSizing: 'border-box' }}>
    <Timeline items={items} hostKey="test" onRespond={() => {}}
      tickets={{
        open: (id) => { window.opened.push(id); },
        describe: (id) => {
          const k = TICKETS[id];
          return k ? { column: k.column, title: k.title, project: 'Quire', detail: k.detail ?? null, status: { state: k.state, round: k.round ?? null } } : null;
        },
      }} />
  </div>,
);
