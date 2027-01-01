/** The queue's own word on the tickets a chat filed, for the rows that show them.
 *
 *  A ticket filed with a board card says its state through the card. One filed
 *  straight into a computer's queue has no card, and the queue sends nothing on
 *  its own: the only way to know it is running, or ended, is to ask. So while a
 *  chat on the screen has filed something, its computer's `ustabasi.list` is
 *  read on the wall's own eight seconds — once for the chat, however many rows
 *  it has — and not at all otherwise. The phone does the same
 *  (`app/src/queue.ts`, `useQueueWhile`). */
import { useEffect, useMemo, useState } from 'react';
import { useFleet } from './fleet';
import { filedBy } from './filed';
import type { Item } from './timeline';
import { describeWithQueue, type QueueTicket } from './task-row';

export const QUEUE_POLL_MS = 8000;

/** Whether a chat's agent filed anything, read off its tool results. */
export function filesTickets(items: readonly Item[]): boolean {
  return items.some((i) => i.kind === 'tool' && !i.isError && filedBy(i.output).length > 0);
}

/** The queue's tickets on `hostKey`, while `active`; null until it answers. */
export function useFiledQueue(hostKey: string | null, active: boolean): QueueTicket[] | null {
  const call = useFleet((f) => f.call);
  const online = useFleet((f) => (hostKey ? f.hosts[hostKey]?.status === 'online' : false));
  const [tickets, setTickets] = useState<QueueTicket[] | null>(null);
  useEffect(() => {
    if (!hostKey || !active || !online) return;
    let live = true;
    const load = () => {
      call(hostKey, 'ustabasi.list', {})
        .then((snap: any) => { if (live && Array.isArray(snap?.tickets)) setTickets(snap.tickets); })
        // A computer with no queue, or one too old to be asked: the rows say
        // only which ticket they are.
        .catch(() => {});
    };
    load();
    const timer = setInterval(load, QUEUE_POLL_MS);
    return () => { live = false; clearInterval(timer); };
  }, [hostKey, active, online, call]);
  return tickets;
}

/** The same, memoised for one chat. */
export function useDescribe<L extends { describe: (id: number) => any }>(link: L | null | undefined, tickets: QueueTicket[] | null) {
  return useMemo(() => (link ? {
    ...link,
    describe: (id: number) => describeWithQueue(link.describe(id), tickets?.find((x) => x.id === id)),
  } : link), [link, tickets]);
}
