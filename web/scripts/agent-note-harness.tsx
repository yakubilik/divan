/** A conversation with a note from another agent in it and nothing behind it.
 *
 *  Built and shot by `scripts/shot-agent-note.mjs`. */
import { createRoot } from 'react-dom/client';
import { Timeline } from '../src/components/Timeline';
import { apply, type Item } from '../src/lib/timeline';
import { themeCss } from '../src/lib/theme';

const now = Date.now() / 1000;
const events = [
  { event: 'message.user', data: { text: 'What is left before the release?', attachments: [] } },
  { event: 'message.assistant', data: { text: 'Two things: the changelog and a review of PR 12.', segment: 0 } },
  { event: 'message.user', data: { text: 'Planner here. Please review PR 12 before the release.\nThe failing test is in web/scripts.', attachments: [], from_chat: 'c-planner', from_name: 'Planner' } },
  { event: 'message.assistant', data: { text: 'Reviewed PR 12: one fix pushed, the test passes now.', segment: 0 } },
  { event: 'message.user', data: { text: 'Builder here: the nightly build is green again.', attachments: [], from_chat: 'c-builder', from_name: 'Builder' } },
];
const items = events.reduce<Item[]>((acc, e, i) => apply(acc, { ...e, seq: i + 1, ts: now + i } as any), []);

document.documentElement.dataset.theme = new URLSearchParams(location.search).get('theme') || 'dark';
const sheet = document.createElement('style');
sheet.textContent = themeCss();
document.head.appendChild(sheet);

createRoot(document.getElementById('root')!).render(
  <div style={{ maxWidth: 760, margin: '0 auto', padding: 24, minHeight: '100%', boxSizing: 'border-box' }}>
    <Timeline items={items} hostKey="test" onRespond={() => {}} />
  </div>,
);
