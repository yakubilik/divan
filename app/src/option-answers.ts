import type { RacEvent } from './protocol';
import { delivered, type OutMsg } from './outbox';
import type { TimelineItem } from './timeline';
import { optionAnswers } from './widgets';

/** Each options card's answer in a chat (`optionAnswers`), counting the
 *  messages still in the outbox as said: a tap made offline is an answer
 *  already, or leaving the chat and coming back would open the card again and
 *  a second tap would queue a second message. */
export function chatOptionAnswers(items: TimelineItem[], outgoing: OutMsg[], events: RacEvent[] | undefined): Map<string, string | null> {
  const have = delivered(events);
  return optionAnswers([
    ...items.map((i) => ({ kind: i.kind, id: i.data?.id, tool: i.data?.tool, text: i.data?.text })),
    ...outgoing.filter((m) => m.state !== 'failed' && !have.has(m.client_id)).map((m) => ({ kind: 'user', text: m.text })),
  ]);
}
