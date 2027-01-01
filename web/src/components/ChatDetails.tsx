import { useEffect, useRef, useState } from 'react';
import { C, R, SHADOW } from '../lib/theme';
import { copyText } from '../lib/clipboard';
import { Icon, P, mono, Label, Dot } from '../ui/kit';
import { cost, duration, shortPath, tokens } from '../lib/format';
import type { Field } from './FieldSheet';
import type { Chat } from '../lib/protocol';
import type { Item } from '../lib/timeline';
import { sendError, t as tl } from '../lib/i18n';

const W = 340;

function Row({ label, value, onClick, dot }: {
  label: string; value: string; onClick?: () => void; dot?: string;
}) {
  return (
    <button
      type="button" onClick={onClick} disabled={!onClick}
      style={{
        display: 'flex', alignItems: 'center', gap: 8, width: '100%', height: 40,
        padding: '0 12px', background: 'transparent', border: 'none',
        borderBottom: `1px solid ${C.border}`, cursor: onClick ? 'pointer' : 'default',
      }}
    >
      <span style={{ fontSize: 13, color: C.mute, flexShrink: 0 }}>{label}</span>
      <span style={{ flex: 1 }} />
      {dot && <Dot color={dot} live />}
      <span style={{
        fontSize: 13, fontWeight: 600, color: C.text, maxWidth: 170,
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
      }}>{value}</span>
      {onClick && <Icon path={P.chevronDown} size={13} color={C.mute} />}
    </button>
  );
}

/** An id, in full, with a way to take it with you.
 *
 *  In full because the reason to want one is always somewhere else — `claude
 *  --resume <session>` in a terminal, a row in the database, a bug report —
 *  and an id cut to fit a column is one you have to go and find again.
 *
 *  Not a button, either. Text inside one cannot be selected with the mouse:
 *  the browser reads the drag as a press, so the only way to take the id was
 *  the copy button, and on a panel opened over plain http that button could
 *  not reach a clipboard at all. Now the value is ordinary selectable text and
 *  the copy is a small button of its own beside it.
 */
function IdRow({ label, value, last }: { label: string; value?: string | null; last?: boolean }) {
  const [state, setState] = useState<'' | 'ok' | 'no'>('');
  const timer = useRef<number | null>(null);
  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current); }, []);

  const copy = async () => {
    if (!value) return;
    const ok = await copyText(value);
    setState(ok ? 'ok' : 'no');
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState(''), 1800);
  };

  return (
    <div style={{ padding: '8px 12px', borderBottom: last ? 'none' : `1px solid ${C.border}` }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span style={{ fontSize: 12, color: C.mute, flex: 1 }}>{label}</span>
        {!!value && (
          <button
            type="button" onClick={() => void copy()}
            title={state === 'no' ? tl('chatDetaCouldNotReachThe') : tl('copy')}
            style={{
              fontSize: 11, lineHeight: 1, padding: '4px 7px', borderRadius: 6, cursor: 'pointer',
              border: `1px solid ${C.border}`, background: C.surface2,
              color: state === 'ok' ? C.accent : state === 'no' ? C.danger : C.mute,
            }}
          >
            {state === 'ok' ? tl('chatDetaCopied') : state === 'no' ? tl('chatDetaSelectIt') : tl('chatDetaCopy')}
          </button>
        )}
      </div>
      <div style={{
        ...mono, fontSize: 11.5, color: C.text2, marginTop: 3, wordBreak: 'break-all',
        userSelect: 'text', cursor: 'text',
      }}>
        {value || '—'}
      </div>
    </div>
  );
}

function Card({ children }: { children: React.ReactNode }) {
  return (
    <div style={{
      background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.card,
      overflow: 'hidden', marginBottom: 16,
    }}>{children}</div>
  );
}

/** The last few tools, newest first, with how long each one took — derived from
 *  the event timestamps, because the daemon does not time them for us. */
function recentTools(items: Item[]) {
  const out: { tool: string; arg: string; ms: number | null; bad: boolean; running: boolean }[] = [];
  for (let i = items.length - 1; i >= 0 && out.length < 6; i--) {
    const it = items[i];
    if (it.kind !== 'tool') continue;
    const next = items[i + 1];
    out.push({
      tool: it.tool,
      arg: String(it.input?.file_path ?? it.input?.command ?? it.input?.pattern ?? '')
        .split(/[/\\]/).pop() ?? '',
      ms: next ? Math.max(0, (next.ts - it.ts) * 1000) : null,
      bad: it.isError,
      running: it.running,
    });
  }
  return out;
}

/**
 * What this chat is made of — account, model, cost, ids, the last few tools.
 *
 * It used to be a 300px panel nailed to the right of every chat, which is a lot of screen
 * spent on numbers nobody reads most of the time. Now it is behind the header's "Details"
 * button and opens over the conversation, anchored under the button it came from, closed
 * again by a click outside or Escape. Nothing here is remembered between openings: closed
 * is the resting state.
 */
export function ChatDetails({ chat, items, busy, liveTokens, accountLabel, accountUsage, onEdit, onInterrupt, onPopOut, onClose }: {
  chat: Chat | null;
  items: Item[];
  busy: boolean;
  liveTokens: number | null;
  accountLabel: string | null;
  /** 0–1 of the fullest window that account last reported, if it reports any. */
  accountUsage: number | null;
  onEdit: (field: Field) => void;
  onInterrupt: () => unknown;
  onPopOut: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [stopError, setStopError] = useState('');
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      // the button that opens this sits outside it; without the guard its own click
      // would close the popover in the same gesture that opened it
      const el = e.target as HTMLElement;
      if (ref.current && !ref.current.contains(el) && !el.closest('[data-chat-details-toggle]')) onClose();
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  const tools = chat ? recentTools(items) : [];
  const spent = chat?.total_cost_usd ?? 0;
  const cap = chat?.provider === 'claude' ? chat.max_budget_usd : null;
  const lastTurn = [...items].reverse().find((it) => it.kind === 'turn');
  const requestCost = lastTurn?.kind === 'turn' ? lastTurn.costUsd : null;
  const pct = cap && requestCost != null ? Math.min(100, (requestCost / cap) * 100) : null;
  const turnTokens = items.reduce((sum, it) => {
    if (it.kind !== 'turn' || !it.usage) return sum;
    return sum + (it.usage.input_tokens ?? 0) + (it.usage.output_tokens ?? 0);
  }, 0);

  return (
    <div
      ref={ref}
      style={{
        position: 'absolute', top: 42, right: 12, width: W, zIndex: 40,
        maxHeight: 'min(620px, calc(100vh - 140px))',
        background: C.surface, border: `1px solid ${C.borderStrong}`, borderRadius: R.card,
        boxShadow: SHADOW.pop,
        display: 'flex', flexDirection: 'column', overflow: 'hidden',
      }}
    >
      <div style={{
        display: 'flex', alignItems: 'center', gap: 8, padding: '10px 12px',
        borderBottom: `1px solid ${C.border}`, flexShrink: 0,
      }}>
        <span style={{ flex: 1, fontSize: 13, fontWeight: 600 }}>{tl('chatDetaChatDetails')}</span>
        <button
          type="button" onClick={onClose} title={tl('chatDetaCloseEsc')}
          style={{
            width: 24, height: 24, borderRadius: R.btn, cursor: 'pointer', flexShrink: 0,
            background: C.surface2, border: `1px solid ${C.border}`,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}
        >
          <Icon path={P.x} size={12} color={C.mute} />
        </button>
      </div>
      <div style={{ flex: 1, overflowY: 'auto', padding: 16 }}>
        {!chat ? (
          <div style={{ fontSize: 13, color: C.mute }}>{tl('chatDetaNoChatSelected')}</div>
        ) : (
          <>
            <Label>{tl('chatDetaThisSession')}</Label>
            <Card>
              {/* Fixed when the chat was opened — chat.create is the only place
                  an agent is chosen — so this row reads rather than edits. */}
              {chat.agent_id && (
                <Row label={tl('chatDetaAgent')} value={chat.agent_id.split(':').pop() || chat.agent_id} />
              )}
              <Row
                label={tl('accountOptions')}
                value={accountUsage != null
                  ? `${accountLabel ?? '—'} · ${Math.round(accountUsage * 100)}%`
                  : (accountLabel ?? '—')}
                dot={accountUsage != null && accountUsage >= 0.9 ? C.danger
                  : accountUsage != null && accountUsage >= 0.6 ? C.warn : undefined}
                onClick={() => onEdit('account_id')}
              />
              <Row label={tl('modelRow')} value={chat.model} onClick={() => onEdit('model')} />
              <Row label={tl('effortRow')} value={chat.effort ?? '—'} onClick={() => onEdit('effort')} />
              <Row
                label={tl('chatDetaPermission')} value={chat.perm_mode}
                dot={chat.perm_mode === 'bypass' ? C.warn : C.ok}
                onClick={() => onEdit('perm_mode')}
              />
              <Row label={tl('folder')} value={shortPath(chat.cwd, 2)} onClick={() => onEdit('cwd')} />
            </Card>

            <Label>{tl('chatDetaCostTokens')}</Label>
            <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
              <div style={{
                flex: 1, background: C.bg, border: `1px solid ${C.border}`,
                borderRadius: R.card, padding: '10px 12px',
              }}>
                <div style={{ ...mono, fontSize: 18, fontWeight: 600 }}>{cost(spent)}</div>
                <div style={{ fontSize: 11, color: C.mute, marginTop: 2 }}>
                  {busy ? tl('chatDetaClimbing') : tl('chatDetaThisSession2')}
                </div>
              </div>
              <div style={{
                flex: 1, background: C.bg, border: `1px solid ${C.border}`,
                borderRadius: R.card, padding: '10px 12px',
              }}>
                <div style={{ ...mono, fontSize: 18, fontWeight: 600 }}>
                  {tokens(busy && liveTokens ? turnTokens + liveTokens : turnTokens)}
                </div>
                <div style={{ fontSize: 11, color: C.mute, marginTop: 2 }}>{tl('chatDetaToken')}</div>
              </div>
            </div>
            {cap != null && requestCost != null && (
              <div style={{ marginBottom: 16 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                  <span style={{ fontSize: 11, color: C.mute }}>{tl('chatDetaLastRequestBudgetCap')}</span>
                  <span style={{ ...mono, fontSize: 11, color: C.mute }}>
                    {cost(requestCost)} / {cost(cap)}
                  </span>
                </div>
                <div style={{ height: 3, borderRadius: 2, background: C.surface2, overflow: 'hidden' }}>
                  <div style={{
                    width: `${pct}%`, height: '100%',
                    background: (pct ?? 0) > 85 ? C.warn : C.accent,
                  }} />
                </div>
              </div>
            )}

            <Label>{tl('chatDetaIdentifiers')}</Label>
            <Card>
              <IdRow label={tl('chatDetaChatId')} value={chat.id} />
              <IdRow label={tl('chatDetaSessionId')} value={chat.provider_session_id} last />
            </Card>

            {tools.length > 0 && (
              <>
                <Label>{tl('chatDetaRecentTools')}</Label>
                <div style={{ marginBottom: 16 }}>
                  {tools.map((t, i) => (
                    <div key={i} style={{
                      display: 'flex', alignItems: 'center', gap: 8, height: 30,
                      background: t.running ? C.surface3 : 'transparent',
                      borderRadius: 6, padding: '0 6px',
                    }}>
                      <Dot color={t.bad ? C.danger : t.running ? C.accent : C.ok} live={!t.running} />
                      <span style={{ ...mono, fontSize: 12, color: C.mute, width: 42, flexShrink: 0 }}>
                        {t.tool}
                      </span>
                      <span style={{
                        ...mono, fontSize: 12, color: C.text2, flex: 1,
                        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                      }}>{t.arg}</span>
                      <span style={{ ...mono, fontSize: 11, color: t.bad ? C.danger : C.faint }}>
                        {t.bad ? tl('chatDetaError') : t.running ? '…' : duration(t.ms)}
                      </span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </>
        )}
      </div>

      <div style={{
        padding: 12, borderTop: `1px solid ${C.border}`, flexShrink: 0,
        display: 'flex', flexDirection: 'column', gap: 8,
      }}>
        <button
          type="button" disabled={!busy}
          onClick={() => {
            setStopError('');
            Promise.resolve(onInterrupt()).catch((e: any) => setStopError(sendError(e)));
          }}
          style={{
            height: 36, borderRadius: R.btn, fontSize: 13, fontWeight: 600, cursor: busy ? 'pointer' : 'default',
            display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8,
            border: `1px solid ${busy ? C.dangerLine : C.border}`,
            background: busy ? C.dangerBg : 'transparent',
            color: busy ? C.danger : C.faint,
          }}
        >
          <Icon path={P.stop} size={13} color={busy ? C.danger : C.faint} />
          {tl('chatCompStop')}
        </button>
        {!!stopError && <div role="alert" style={{ fontSize: 12, color: C.danger }}>{stopError}</div>}
        <button
          type="button" onClick={onPopOut} disabled={!chat}
          style={{
            height: 36, borderRadius: R.btn, fontSize: 13, fontWeight: 600,
            cursor: chat ? 'pointer' : 'default',
            display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8,
            border: `1px solid ${C.border}`, background: C.surface2,
            // Grey rather than faded, like every other button that cannot be
            // pressed: a label at 0.45 over this fill is under 3:1 in either
            // theme.
            color: chat ? C.text : C.mute,
          }}
        >
          <Icon path={P.external} size={13} color={chat ? C.text : C.mute} />
          {tl('chatDetaOpenInANew')}
        </button>
      </div>
    </div>
  );
}
