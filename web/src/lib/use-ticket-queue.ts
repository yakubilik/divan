/** Shared queue-ticket controls and card-editor state for the ticket page and
 *  the wall's ticket window.
 *
 *  Both surfaces offer the same `queueActs(status)` buttons, track the action in
 *  flight by its `QueueAct` key rather than a translated word, send only
 *  changed fields when editing, and ask before deleting. */
import { useCallback, useState } from 'react';
import { cancelTicket, deleteTicket, editTicket, prioritiseTicket, restartTicket } from './actions';
import { t } from './i18n';
import { QUEUE_WORD, queueActs, type QueueAct } from './ticket';
import { cardChanges, type CardFields, type Ticket } from './ustabasi';

export const QUEUE_DOING: Record<QueueAct, string> = {
  get stop() { return t('ticketChStopping'); },
  get next() { return t('ticketChMoving'); },
  get restart() { return t('ticketChQueueing'); },
  get edit() { return t('ticketChSaving'); },
  get delete() { return t('ticketChDeleting'); },
};

export function useTicketQueue({
  host,
  id,
  ticket,
  onChanged,
  onDeleted,
}: {
  host: string | null;
  id: number;
  ticket: Ticket | null;
  onChanged?: () => void;
  onDeleted?: () => void;
}) {
  const [doing, setDoing] = useState<QueueAct | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const acts = queueActs(ticket?.status);

  const run = useCallback(async (what: QueueAct, go: () => Promise<{ message?: string }>, after?: () => void) => {
    if (!host || doing) return;
    setDoing(what);
    setError(null);
    setSaid(null);
    try {
      const r = await go();
      setSaid((r?.message || '').trim() || `${QUEUE_WORD[what]} — done`);
      after?.();
      onChanged?.();
    } catch (e: any) {
      setError(e?.message || t('ticketTheQueueRefusedTo', { v1: QUEUE_WORD[what].toLowerCase() }));
    } finally {
      setDoing(null);
    }
  }, [host, doing, onChanged]);

  const press = useCallback((what: QueueAct) => {
    if (what === 'edit') { setDeleting(false); setEditing((e) => !e); return; }
    if (what === 'delete') { setEditing(false); setDeleting((d) => !d); return; }
    if (!host) return;
    const go = what === 'stop' ? () => cancelTicket(host, id)
      : what === 'next' ? () => prioritiseTicket(host, id)
      : () => restartTicket(host, id);
    void run(what, go);
  }, [host, id, run]);

  const save = useCallback((card: CardFields) => {
    if (!ticket || !host) return;
    const changes = cardChanges(ticket, card);
    if (!Object.keys(changes).length) { setEditing(false); return; }
    void run('edit', () => editTicket(host, id, changes), () => setEditing(false));
  }, [ticket, host, id, run]);

  const confirmDelete = useCallback(() => {
    if (!host) return;
    void run('delete', () => deleteTicket(host, id), () => {
      setDeleting(false);
      onDeleted?.();
    });
  }, [host, id, run, onDeleted]);

  return {
    acts,
    doing,
    said,
    error,
    editing,
    setEditing,
    deleting,
    setDeleting,
    press,
    save,
    confirmDelete,
  };
}

export function useCardEditor(ticket: Pick<Ticket, 'title' | 'goal' | 'done_criteria' | 'verify_cmd'>) {
  const [title, setTitle] = useState(ticket.title);
  const [goal, setGoal] = useState(ticket.goal);
  const [criteria, setCriteria] = useState((ticket.done_criteria || []).join('\n'));
  const [verify, setVerify] = useState(ticket.verify_cmd || '');
  const lines = criteria.split('\n').map((c) => c.trim()).filter(Boolean);
  const fields = (): CardFields => ({
    title: title.trim(),
    goal: goal.trim(),
    done_criteria: lines,
    verify_cmd: verify.trim(),
  });
  return { title, setTitle, goal, setGoal, criteria, setCriteria, verify, setVerify, lines, fields };
}
