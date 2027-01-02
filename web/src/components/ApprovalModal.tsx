import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { ApprovalForm } from './ApprovalForm';
import { structuredInput, type ApprovalResponse } from '../lib/approval-input';
import { hostName, onAnyEvent, useFleet } from '../lib/fleet';
import { useLogs } from '../lib/timeline';
import { C, R } from '../lib/theme';
import { Btn, Dot, Icon, P, mono } from '../ui/kit';
import { Modal } from './Modal';
import { Marked } from './Marked';
import { isMoney, moneyWhy } from '../lib/money';
import { tilde, toolSummary } from '../lib/format';
import type { Chat } from '../lib/protocol';
import { copyText } from '../lib/clipboard';
import { locale, sendError, t } from '../lib/i18n';

export interface Pending {
  hostKey: string;
  hostName: string;
  chatId: string;
  requestId: string;
  tool: string;
  input: any;
  structured?: boolean;
  preview: string;
  danger: boolean;
  reason: string | null;
  ts: number;
}

/** What `approval_gone` answers with: this request can never run, so there is
 *  nothing left to decide and nothing for a dialog to hold open. */
const GONE = ['no_pending_approval', 'approval_expired', 'approval_dropped',
  'approval_cancelled', 'approval_answered'];
export const isGone = (e: any): boolean => GONE.includes(e?.code);

/** Approvals from every paired computer, not only the chat on screen: filled
 *  from live events and from a cold-start read of any chat already waiting. */
export function useApprovalQueue() {
  const { hosts, order } = useFleet(useShallow((s) => ({ hosts: s.hosts, order: s.order })));
  const [pending, setPending] = useState<Pending[]>([]);
  // Closed by hand: the chat still shows it, the dialog does not raise it again.
  const dismissed = useRef(new Set<string>());

  useEffect(() => onAnyEvent((key, ev) => {
    if (!ev.chat_id) return;
    if (ev.event === 'approval.request') {
      const d: any = ev.data ?? {};
      const slot = useFleet.getState().hosts[key];
      setPending((q) => (
        q.some((p) => p.requestId === d.request_id) ? q : [...q, {
          hostKey: key, hostName: slot ? hostName(slot) : key,
          chatId: ev.chat_id!, requestId: d.request_id, tool: d.tool ?? '?',
          input: d.input ?? {}, structured: !!d.structured, preview: d.preview ?? '', danger: !!d.danger,
          reason: d.reason ?? null, ts: ev.ts,
        }]
      ));
    }
    if (ev.event === 'approval.resolved') {
      const rid = (ev.data as any)?.request_id;
      setPending((q) => q.filter((p) => p.requestId !== rid));
    }
  }), []);

  const waiting = useMemo(() => order.flatMap((k) =>
    (hosts[k]?.chats ?? [])
      .filter((c) => c.status === 'awaiting_approval')
      .map((c) => `${k}/${c.id}`)), [hosts, order]);

  const waitingLogs = useLogs(useShallow((s) => waiting.map((id) => s.logs[id])));
  useEffect(() => {
    const releases = waiting.map((id) => {
      const split = id.lastIndexOf('/');
      return useLogs.getState().retain(id.slice(0, split), id.slice(split + 1));
    });
    return () => { for (const release of releases) release(); };
  }, [waiting.join('\n')]);

  useEffect(() => {
    for (let i = 0; i < waiting.length; i++) {
      const id = waiting[i];
      const [hostKey, chatId] = [id.slice(0, id.lastIndexOf('/')), id.slice(id.lastIndexOf('/') + 1)];
      const existing = waitingLogs[i];
      if (!existing || pending.some((p) => p.hostKey === hostKey && p.chatId === chatId)) continue;
      const slot = useFleet.getState().hosts[hostKey];
      const open = existing.items.filter((it: any) => it.kind === 'approval' && it.decision == null
        && existing.pending.includes(it.requestId) && !dismissed.current.has(it.requestId));
      if (!open.length) continue;
      setPending((q) => {
        const add = open
          .filter((it: any) => !q.some((p) => p.requestId === it.requestId))
          .map((it: any) => ({
            hostKey, hostName: slot ? hostName(slot) : hostKey, chatId,
            requestId: it.requestId, tool: it.tool, input: it.input, structured: !!it.structured, preview: it.preview,
            danger: it.danger, reason: it.reason, ts: it.ts,
          }));
        return add.length ? [...q, ...add] : q;
      });
    }
  }, [waiting, waitingLogs, pending]);

  const resolve = useCallback((requestId: string) => {
    setPending((q) => q.filter((p) => p.requestId !== requestId));
  }, []);
  const dismiss = useCallback((requestId: string) => {
    dismissed.current.add(requestId);
    setPending((q) => q.filter((p) => p.requestId !== requestId));
  }, []);
  const undismiss = useCallback((requestId: string) => {
    dismissed.current.delete(requestId);
  }, []);

  return {
    pending,
    blocking: pending.find((p) => p.danger) ?? null,
    resolve,
    dismiss,
    undismiss,
  };
}

function Line({ label, value, right }: { label: string; value: string; right?: string }) {
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 12, height: 38, padding: '0 12px',
      borderBottom: `1px solid ${C.border}`,
    }}>
      <span style={{ fontSize: 13, color: C.mute, width: 88, flexShrink: 0 }}>{label}</span>
      <span style={{
        flex: 1, fontSize: 13, fontWeight: 600, minWidth: 0,
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
      }}>{value}</span>
      {right && <span style={{ fontSize: 12, color: C.mute, flexShrink: 0 }}>{right}</span>}
    </div>
  );
}

/** How long a request that has just come up takes no answer. When one is
 *  answered and the next takes its place, the buttons are where they were: a
 *  second press meant for the first, or a double click, would otherwise allow
 *  a command nobody has read. */
export const SETTLE_MS = 700;

/** The dialog draws this much of the command before it says where it cut it. */
const SHOWN_CHARS = 360;
const SHOWN_LINES = 6;

/** The whole of what would run: the command itself where the tool has one,
 *  else the same field the daemon's one-line preview is made from, whole; the
 *  preview only where the input has neither. */
export function approvalText(tool: string, input: any, preview: string): string {
  if (typeof input?.command === 'string' && input.command.trim()) return input.command;
  for (const k of ['file_path', 'path', 'pattern', 'url', 'query', 'prompt', 'description']) {
    const v = input?.[k];
    if (typeof v === 'string' && v) return `${tool} ${v}`;
  }
  return preview || toolSummary(tool, input);
}

/** Where a long text is cut for the dialog: at most SHOWN_LINES lines and
 *  SHOWN_CHARS characters; null when it fits whole. */
export function cutAt(text: string): number | null {
  let at = Math.min(text.length, SHOWN_CHARS);
  let lines = 0;
  for (let i = 0; i < at; i++) {
    if (text[i] === '\n' && ++lines === SHOWN_LINES) { at = i; break; }
  }
  return at < text.trimEnd().length ? at : null;
}

/** Raised for approvals the daemon flagged as dangerous, on any paired
 *  computer. Quiet approvals stay in the conversation where they happened;
 *  this one blocks, because a destructive command waiting on a chat nobody has
 *  open is exactly the thing the panel is supposed to catch.
 *
 *  Each request is a dialog of its own (keyed by its id): nothing said on one,
 *  an error or an answer on its way, is carried over to the next. */
export function ApprovalModal(props: {
  pending: Pending;
  chat: Chat | null;
  queued: number;
  onRespond: (d: 'allow' | 'allow_session' | 'deny', response?: ApprovalResponse) => unknown;
  onOpenChat: () => void;
  onClose: () => void;
}) {
  return <Dialog key={props.pending.requestId} {...props} />;
}

function Dialog({ pending, chat, queued, onRespond, onOpenChat, onClose }: Parameters<typeof ApprovalModal>[0]) {
  const [error, setError] = useState('');
  // Locked while an answer is on its way, and for a moment after the request
  // comes up.
  const [busy, setBusy] = useState(false);
  const [settled, setSettled] = useState(false);
  const going = useRef(false);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(true), SETTLE_MS);
    return () => clearTimeout(timer);
  }, []);
  const locked = busy || !settled;
  async function once(run: () => unknown) {
    if (going.current || !settled) return;
    going.current = true;
    setBusy(true);
    try { await run(); } finally {
      going.current = false;
      setBusy(false);
    }
  }
  const decide = (d: 'allow' | 'allow_session' | 'deny') => once(async () => {
    try { await onRespond(d); setError(''); } catch (e: any) { setError(sendError(e)); }
  });
  const command = approvalText(pending.tool, pending.input, pending.preview);
  const cut = cutAt(command);
  const [whole, setWhole] = useState(false);
  const money = isMoney(pending.reason);
  return (
    <Modal onClose={onClose} width={560}>
      <div style={{ padding: 20 }}>
        <div style={{ display: 'flex', gap: 14, marginBottom: 16 }}>
          <div style={{
            width: 38, height: 38, borderRadius: R.card, flexShrink: 0,
            background: C.dangerBg, border: `1px solid ${C.dangerLine}`,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}>
            <Icon path={P.warn} size={18} color={C.danger} />
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 17, fontWeight: 600 }}>
              {money ? <Marked text={t('approvalMoneyTitle')} stars />
                : pending.danger ? t('timelineDangerousCommand') : t('timelinePermissionNeeded')}
            </div>
            <div style={{ fontSize: 13, color: C.mute, lineHeight: '19px', marginTop: 4 }}>
              {money ? `${chat?.title || t('chatMenu')} · ${pending.hostName}`
                : pending.reason ?? t('approvalThisMayNotBe')}
            </div>
          </div>
          {queued > 1 && (
            <span style={{
              ...mono, fontSize: 11, color: C.warn, background: C.warnBg,
              border: `1px solid ${C.warnLine}`, borderRadius: R.badge,
              padding: '3px 7px', height: 'fit-content', flexShrink: 0,
            }}>+{queued - 1}{' '}{t('approvalWaiting')}</span>
          )}
        </div>

        {money ? (
          <div style={{ fontSize: 15, lineHeight: '23px', marginBottom: 18 }}>
            <Marked text={moneyWhy(pending.input, pending.reason)} />
          </div>
        ) : <>
        <div style={{
          display: 'flex', alignItems: 'flex-start', gap: 10, background: C.bg,
          border: `1px solid ${C.border}`, borderRadius: R.btn, padding: '10px 12px',
          marginBottom: 14,
        }}>
          <span style={{ ...mono, fontSize: 13, color: C.faint, flexShrink: 0 }}>$</span>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div data-approval-command="" style={{
              ...mono, fontSize: 13, lineHeight: '19px', color: C.text2,
              whiteSpace: 'pre-wrap', wordBreak: 'break-word',
              ...(whole ? { maxHeight: '40vh', overflowY: 'auto' } : null),
            }}>{cut == null || whole ? command : `${command.slice(0, cut)}…`}</div>
            {cut != null && !whole && (
              <button type="button" data-approval-whole="" onClick={() => setWhole(true)} style={{
                ...mono, fontSize: 12, color: C.warn, background: 'transparent', border: 'none',
                padding: 0, marginTop: 6, cursor: 'pointer', textAlign: 'left',
              }}>{t('approvalShowWholeCommand', { n: command.length.toLocaleString(locale()) })}</button>
            )}
          </div>
          <button
            type="button" title={t('copy')}
            onClick={() => void copyText(command)}
            style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 2, lineHeight: 0 }}
          >
            <Icon path={P.copy} size={14} color={C.mute} />
          </button>
        </div>

        <div style={{
          background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.card,
          overflow: 'hidden', marginBottom: 16,
        }}>
          <Line label={t('chatMenu')} value={chat?.title || t('chatMenu')} right={pending.tool} />
          <Line label={t('folder')} value={tilde(chat?.cwd ?? '')} />
          <div style={{
            display: 'flex', alignItems: 'center', gap: 12, height: 38, padding: '0 12px',
          }}>
            <span style={{ fontSize: 13, color: C.mute, width: 88, flexShrink: 0 }}>{t('computer')}</span>
            <span style={{ display: 'flex', alignItems: 'center', gap: 6, flex: 1, minWidth: 0 }}>
              <Dot color={C.ok} live />
              <span style={{
                fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap',
                overflow: 'hidden', textOverflow: 'ellipsis',
              }}>{pending.hostName}</span>
            </span>
            {chat && (
              <span style={{ fontSize: 12, color: C.mute, flexShrink: 0 }}>
                {t('approvalPermissionMode', { v1: chat.perm_mode })}
              </span>
            )}
          </div>
        </div>
        </>}

        {error && <div role="alert">{error}</div>}
        <div style={{ display: 'flex', gap: 8 }}>
          <fieldset disabled={locked} aria-busy={busy || undefined} style={{
            display: 'flex', gap: 8, border: 0, margin: 0, padding: 0, minWidth: 0,
          }}>
            {structuredInput(pending.input, pending.structured)
              // The form says its own errors, so what went wrong is handed back to it.
              ? <ApprovalForm input={pending.input} onDecide={(d, response) => once(() => onRespond(d, response))} />
              : <>
                <Btn kind="danger" disabled={locked} onClick={() => void decide('deny')}>{t('deny')}</Btn>
                <Btn kind="primary" disabled={locked} onClick={() => void decide('allow')}>{t('allow')}</Btn>
                {!money && <Btn disabled={locked} onClick={() => void decide('allow_session')}>{t('timelineAlwaysAllowThisSession')}</Btn>}
              </>}
          </fieldset>
          <span style={{ flex: 1 }} />
          {/* The chat is read with the dialog put away; its own timeline still
              holds the request. */}
          <Btn kind="quiet" onClick={() => { onOpenChat(); onClose(); }}>{t('approvalGoToTheChat')}</Btn>
        </div>
      </div>
    </Modal>
  );
}
