import type { ApprovalResponse } from '../lib/approval-input';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { C, R, SHADOW, T } from '../lib/theme';
import { Chip, Icon, P, Spinner, mono, Empty } from '../ui/kit';
import { AgentOrb } from '../ui/orb';
import { Timeline, type TicketLink } from './Timeline';
import { ChatComposer } from './ChatComposer';
import { ChatMenu } from './ChatMenu';
import { ChatDetails } from './ChatDetails';
import { LimitsRing } from './LimitsRing';
import { contextUse, type ContextUse } from '../lib/machine';
import { bareTitle, shortPath } from '../lib/format';
import type { Field } from './FieldSheet';
import { FIELD_LABEL, fieldChip } from '../lib/fields';
import type { AgentMark, Chat, Group, LimitWindow } from '../lib/protocol';
import { useLogs, type ChatLog } from '../lib/timeline';
import { OlderHistory } from './OlderHistory';
import { filesTickets, useDescribe, useFiledQueue } from '../lib/filed-queue';
import { newDeliveryId } from '../lib/delivery';
import { useFleet } from '../lib/fleet';
import { useAnswered } from '../lib/first-pass';
import { AgentFace, AgentFigure } from './Roster';
import { ProviderMark } from './Sidebar';
import type { PresenceState, Resident } from '../lib/protocol';
import { t } from '../lib/i18n';

/** The chat's name, which is also where it is renamed: pressed, it becomes a
 *  field in the same place. Save and Discard appear only once the text says
 *  something else; Enter saves, Escape puts the old name back, and leaving the
 *  field with nothing changed just leaves it. */
function TitleField({ chat, onRename }: {
  chat: Chat;
  /** Sends the rename; settles once the computer has answered. */
  onRename?: (title: string) => Promise<unknown> | void;
}) {
  const shown = bareTitle(chat.title, chat.cwd, chat.project);
  /** The text being typed; null while the name is only shown. */
  const [draft, setDraft] = useState<string | null>(null);
  /** The name just sent, shown until the answer is in the list. */
  const [sent, setSent] = useState<string | null>(null);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => { setDraft(null); setSent(null); }, [chat.id]);
  useEffect(() => { if (draft !== null) field.current?.select(); }, [draft === null]);

  const name = (draft ?? '').trim();
  const changed = draft !== null && !!name && name !== shown;
  const save = () => {
    if (!changed || !onRename) return;
    setDraft(null);
    setSent(name);
    Promise.resolve(onRename(name)).finally(() => setSent(null));
  };
  const discard = () => setDraft(null);
  const text = { fontSize: 17, fontWeight: 600, lineHeight: '24px', color: C.text } as const;
  // Pressing either button must not blur the field first: a blur with changed
  // text keeps the field open, so the press still lands where it was aimed.
  const keep = (e: React.MouseEvent) => e.preventDefault();
  const small = (primary: boolean): React.CSSProperties => ({
    height: 26, padding: '0 10px', borderRadius: R.btn, cursor: 'pointer', flexShrink: 0,
    fontSize: 12, fontWeight: 600,
    background: primary ? C.accent : C.surface2,
    border: `1px solid ${primary ? C.accent : C.border}`,
    color: primary ? C.onAccent : C.text2,
  });

  if (draft === null) {
    return (
      <button
        type="button" data-chat-title onClick={() => onRename && setDraft(sent ?? shown)}
        title={onRename ? t('chatViewClickToRename', { title: chat.title }) : chat.title}
        style={{
          ...text, display: 'block', maxWidth: '100%', padding: 0, margin: 0, textAlign: 'left',
          background: 'transparent', border: 'none', cursor: onRename ? 'text' : 'default',
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}
      >{sent ?? shown}</button>
    );
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
      <input
        ref={field} data-chat-title-input aria-label={t('chatName')} autoFocus
        value={draft} onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); if (changed) save(); else discard(); }
          if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); discard(); }
        }}
        onBlur={() => { if (!changed) discard(); }}
        style={{
          ...text, flex: 1, minWidth: 0, height: 26, padding: '0 6px', margin: '0 -7px',
          background: C.surface2, border: `1px solid ${C.accentRing}`, borderRadius: R.btn, outline: 'none',
        }}
      />
      {changed && <>
        <button type="button" onMouseDown={keep} onClick={save} style={{ ...small(true), marginLeft: 8 }}>{t('save')}</button>
        <button type="button" onMouseDown={keep} onClick={discard} style={small(false)}>{t('chatViewDiscard')}</button>
      </>}
    </div>
  );
}

/** A product as the chat's head needs it: the name it is written by and the
 *  key its page is addressed by. */
export interface ChatProject { name: string; key: string }

/** The product the chat is filed under, written large in the middle of the
 *  bar, and the box a press on it opens — drawn the way the Inbox's is. One
 *  row for now: the product's own page. Outside click and Escape close it. */
function ProjectTitle({ name, onDashboard }: { name: string; onDashboard: () => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('mousedown', away);
    window.addEventListener('keydown', esc);
    return () => { window.removeEventListener('mousedown', away); window.removeEventListener('keydown', esc); };
  }, [open]);
  return (
    <div ref={box} className="dv-chatproject" data-chat-project={name} style={{ position: 'relative' }}>
      <button
        type="button" data-chat-project-name title={name} aria-haspopup="menu" aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        style={{
          display: 'block', maxWidth: '100%', padding: '2px 10px', margin: 0, cursor: 'pointer',
          background: open ? C.surface2 : 'transparent', border: 'none', borderRadius: R.btn,
          fontSize: 20, fontWeight: 700, lineHeight: '28px', letterSpacing: '-0.01em', color: C.text,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}
      >{name}</button>
      {open && (
        <div role="menu" aria-label={name} style={{
          position: 'absolute', left: '50%', transform: 'translateX(-50%)', top: 'calc(100% + 8px)',
          zIndex: 40, minWidth: 200, borderRadius: 14, background: T.s1, boxShadow: SHADOW.drawer, padding: 6,
        }}>
          <button
            type="button" role="menuitem" data-chat-project-dashboard className="dv-chatproject-item"
            onClick={() => { setOpen(false); onDashboard(); }}
            style={{
              display: 'block', width: '100%', textAlign: 'left', cursor: 'pointer',
              border: 'none', borderRadius: 8, padding: '10px 14px', color: T.ink, font: 'inherit',
              fontSize: 14, fontWeight: 600,
            }}
          >{t('shellDashboard')}</button>
        </div>
      )}
    </div>
  );
}

/** The chat's head: its name and the line under it, the agent answering it,
 *  and the three things done to the chat itself — Details, the menu and, where
 *  it is read inside another page, the X. What runs it (the sign-in, the model,
 *  the effort, the mode, the folder, the plan's ring) is under the box
 *  (`ChatControls`), where the next message is written. */
function Header({ chat, hostKey, agent, resident, groupName, project, onDashboard, count,
                 onRename, onMenu, onDetails, detailsOpen, onCloseView }: {
  chat: Chat; hostKey: string | null; groupName: string | null; count: number;
  /** Which agent is answering: the first thing asked of a chat that could be
   *  Hermes or the coach (23 Nov 2026). Null for a plain chat. */
  agent?: AgentMark | null;
  /** Set when this chat is a resident agent's home. */
  resident?: Resident | null;
  /** The product the chat is filed under, and the way to its page. */
  project?: ChatProject | null;
  onDashboard?: (key: string) => void;
  onRename?: (title: string) => Promise<unknown> | void;
  onMenu: () => void;
  onDetails: () => void;
  detailsOpen: boolean;
  /** Where the chat is read inside another page: put it away and show that
   *  page again. Only navigation — the chat, its history and its agent stay. */
  onCloseView?: () => void;
}) {
  const sub = [groupName, chat.cwd.split(/[/\\]/).pop(), (count === 1 ? t('oneMessage') : t('nMessages', { n: count }))].filter(Boolean).join(' · ');
  const running = chat.status === 'running';
  const awaiting = chat.status === 'awaiting_approval';
  // With a product in the middle the two sides are given the same width, which
  // is what keeps it in the middle whatever either of them holds.
  const centred = !!project && !!onDashboard;
  return (
    <div className={centred ? 'dv-chathead dv-chathead--project' : 'dv-chathead'} style={{
      display: 'flex', alignItems: 'center', gap: 12, padding: '12px 20px',
      borderBottom: `1px solid ${C.border}`, flexShrink: 0, position: 'relative',
    }}>
      {/* Basis 0 so a long title claims only the room the chips leave over,
          and a floor of 120 so it never collapses away entirely. */}
      {resident && (
        // An agent's home: the agent itself, as the roster draws it.
        <AgentFigure hostKey={hostKey ?? ''} r={resident} height={64} state={(resident.presence?.state ?? 'idle') as PresenceState} />
      )}
      <div className="dv-chatname" style={{ flex: '1 1 0', minWidth: 120 }}>
        {/* An agent's home is called what the agent is called. */}
        {resident?.label
          ? <div style={{ fontSize: 17, fontWeight: 600, color: C.text, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{resident.label}</div>
          : <TitleField chat={chat} onRename={onRename} />}
        <div style={{
          fontSize: 12, color: C.mute, display: 'flex', alignItems: 'center', gap: 6, marginTop: 2,
        }}>
          <span style={{
            minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>{sub}</span>
          {running && <><AgentOrb state="working" label={t('chatViewRunning')} /><span style={{ color: C.accent }}>{t('chatViewRunning')}</span></>}
          {awaiting && <>
            <Icon path={P.warn} size={11} color={C.warn} />
            <span style={{ color: C.warn }}>{t('chatViewAwaitingApproval')}</span>
          </>}
        </div>
      </div>
      {centred && <ProjectTitle name={project.name} onDashboard={() => onDashboard(project.key)} />}
      <div className="dv-chatchips" style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
        {agent && !resident && (
          <Chip title={t('chatViewAgentAnsweringThisChat')} tone="accent">
            <span aria-hidden style={{ fontSize: 12, lineHeight: 1 }}>{agent.glyph}</span>
            <span style={{ whiteSpace: 'nowrap' }}>{agent.label}</span>
          </Chip>
        )}
        {/* The numbers nobody needs open all the time live behind this: cost, tokens,
            ids, the last few tools. `data-chat-details-toggle` is how the popover tells
            this click apart from a click outside it. */}
        <button
          type="button" onClick={onDetails} title={t('chatDetaChatDetails')} data-chat-details-toggle
          style={{
            display: 'flex', alignItems: 'center', gap: 6, height: 26, padding: '0 9px',
            borderRadius: R.btn, cursor: 'pointer', flexShrink: 0, whiteSpace: 'nowrap',
            fontSize: 12, fontWeight: 600,
            background: detailsOpen ? C.surface3 : C.surface2,
            border: `1px solid ${detailsOpen ? C.borderStrong : C.border}`,
            color: detailsOpen ? C.text : C.text2,
          }}
        >
          <Icon path={P.info} size={12} color={detailsOpen ? C.text : C.mute} />
          {t('chatViewDetails')}
        </button>
        {/* The menu and the X are one pair: where the chips wrap on a narrow
            window they wrap together, so the X never lands apart from it. */}
        <div style={{ display: 'flex', alignItems: 'center', flexShrink: 0 }}>
          <button
            type="button" onClick={onMenu} title={t('chatViewChatMenu')} aria-label={t('chatViewChatMenu')}
            style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 6, lineHeight: 0 }}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill={C.mute}>
              <circle cx="5.5" cy="12" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="18.5" cy="12" r="1.8" />
            </svg>
          </button>
          {!!onCloseView && (
            <button
              type="button" onClick={onCloseView} title={t('chatViewCloseChat')} aria-label={t('chatViewCloseChat')}
              data-close-chat=""
              style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 6, lineHeight: 0 }}
            >
              <Icon path={P.x} size={18} color={C.mute} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/** What runs the chat and how, as one button under the box: it says the
 *  model ("Opus 5"), and a press opens the list of everything else — the
 *  sign-in, the model, the effort, the permission mode, the folder — each row
 *  opening the editor it always opened. The ring stays beside it, because how
 *  much of the plan is left is read at a glance, not looked up. */
function ChatControls({ chat, hostKey, accountLabel, accountLimits, context, now, onEdit }: {
  chat: Chat; hostKey: string; accountLabel: string | null;
  /** Every window this chat's sign-in last reported, for the ring. */
  accountLimits: LimitWindow[] | undefined;
  /** …and how full the conversation itself is. */
  context: ContextUse | null;
  now: number;
  onEdit: (f: Field) => void;
}) {
  const catalog = useFleet((s) => s.hosts[hostKey]?.catalog ?? null);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('mousedown', onDown); window.removeEventListener('keydown', onKey); };
  }, [open]);
  const model = fieldChip('model', { chat, catalog });
  const rows: { field: Field; label: string; value: string; warn?: boolean; title?: string }[] = [
    { field: 'account_id', label: FIELD_LABEL.account_id, value: accountLabel ?? t('chatViewAccount') },
    { field: 'model', label: FIELD_LABEL.model, value: model },
    ...(chat.effort ? [{ field: 'effort' as Field, label: FIELD_LABEL.effort, value: chat.effort }] : []),
    { field: 'perm_mode', label: FIELD_LABEL.perm_mode, value: chat.perm_mode, warn: chat.perm_mode === 'bypass' },
    { field: 'cwd', label: FIELD_LABEL.cwd, value: shortPath(chat.cwd, 2), title: chat.cwd },
  ];
  return (
    <>
      <span ref={ref} style={{ position: 'relative', display: 'inline-flex', minWidth: 0 }}>
        <button
          type="button" onClick={() => setOpen((o) => !o)} title={t('chatSettings')} data-chat-setting="model"
          aria-expanded={open} className="dv-chatsetting"
          style={{
            display: 'inline-flex', alignItems: 'center', gap: 3, height: 26, padding: '0 7px', margin: 0,
            borderRadius: R.btn, border: 'none', cursor: 'pointer', whiteSpace: 'nowrap',
            fontSize: 12.5, fontWeight: 600, color: C.text,
          }}
        >
          <span>{model}</span>
          <Icon path={P.chevronDown} size={12} color={C.mute} />
        </button>
        {open && (
          <div data-chat-settings-menu="" style={{
            position: 'absolute', bottom: 'calc(100% + 8px)', right: 0, width: 280, zIndex: 40,
            maxHeight: 'min(320px, 60vh)', overflowY: 'auto',
            background: C.surface, border: `1px solid ${C.borderStrong}`, borderRadius: R.card,
            boxShadow: SHADOW.pop, padding: 6, display: 'flex', flexDirection: 'column',
          }}>
            {rows.map((r) => (
              <button
                key={r.field} type="button" data-chat-field={r.field} title={r.title}
                className="dv-chatsetting"
                onClick={() => { setOpen(false); onEdit(r.field); }}
                style={{
                  display: 'flex', alignItems: 'center', gap: 12, height: 34, padding: '0 10px', margin: 0,
                  borderRadius: R.btn, border: 'none', cursor: 'pointer', textAlign: 'left',
                }}
              >
                <span style={{ fontSize: 12.5, color: C.mute, flexShrink: 0 }}>{r.label}</span>
                <span style={{
                  marginLeft: 'auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                  fontSize: 12.5, fontWeight: 600, color: r.warn ? C.warn : C.text,
                  ...(r.field === 'cwd' ? { ...mono, fontSize: 12 } : null),
                }}>{r.value}</span>
              </button>
            ))}
          </div>
        )}
      </span>
      <span data-chat-setting="limits" style={{ display: 'inline-flex', flexShrink: 0, marginLeft: 2 }}>
        <LimitsRing windows={accountLimits} now={now} accountLabel={accountLabel} context={context} above />
      </span>
    </>
  );
}

/** What is attached but not sent yet. A picture is shown as the picture, at the
 *  size a thumbnail wants to be — a file name is not a preview, and the whole
 *  point of attaching a screenshot is to see that it is the right one. */
export function ChatView({ chat, hostKey, log, groupName, groups, accountLabel, accountUsage, accountLimits, now, liveTokens, liveContext, onSend, onInterrupt, onRespond, onEdit, onUpdate, onNewGroup, onDelete, onUpload, onPopOut, sending, filedUnder, project, onDashboard, tickets, onCloseView, waitForAccounts }: {
  chat: Chat | null;
  /** The sign-ins are being asked for (the Chat place asks on the way in):
   *  the settings under the box wait for them, since they name the one this
   *  chat spends. Elsewhere nobody asks, and they wait only for the limits. */
  waitForAccounts?: boolean;
  /** The product Hermes filed this conversation under, as the thin rule over it
   *  (HANDOVER §4.8). Null where nothing claims it. */
  filedUnder?: string | null;
  /** The product the chat is filed under, for the middle of the head, and
   *  what its Dashboard row does. */
  project?: ChatProject | null;
  onDashboard?: (key: string) => void;
  /** Where a card this conversation filed opens. */
  tickets?: TicketLink | null;
  /** Put the chat away where it is read inside a product's page: an X beside
   *  the menu in its head. Absent where the chat is the page itself. */
  onCloseView?: () => void;
  hostKey: string | null;
  log: ChatLog;
  groupName: string | null;
  groups: Group[];
  accountLabel: string | null;
  /** 0–1 of the fullest window that account last reported. Details only. */
  accountUsage: number | null;
  /** …and all of its windows, which is what the head's ring opens on. */
  accountLimits: LimitWindow[] | undefined;
  now: number;
  liveTokens: number | null;
  /** What the request in flight was sent with: the window as it is filling. */
  liveContext: number | null;
  sending: boolean;
  onPopOut: () => void;
  onSend: (text: string, attachments: any[], clientId: string) => Promise<unknown>;
  onInterrupt: () => void;
  onRespond: (requestId: string, d: 'allow' | 'allow_session' | 'deny', response?: ApprovalResponse) => unknown;
  onEdit: (f: Field) => void;
  /** Settles once the computer has answered, where the caller waits for it. */
  onUpdate: (patch: Record<string, any>) => Promise<unknown> | void;
  onNewGroup: (name: string) => Promise<unknown>;
  onDelete: () => void;
  onUpload: (file: File) => Promise<any>;
}) {
  // The rows of tickets this chat filed say their real state: a card's from the
  // board, and the queue's own word for the rest (lib/filed-queue.ts).
  const filed = useMemo(() => !!tickets && filesTickets(log.items), [tickets, log.items]);
  const queue = useFiledQueue(hostKey, filed);
  const link = useDescribe(tickets, queue);
  const people = useFleet((f) => (hostKey ? f.hosts[hostKey]?.people?.names : undefined));
  const agent = useFleet((f) => (hostKey && chat?.agent_id ? f.hosts[hostKey]?.agentMarks?.[chat.agent_id] ?? null : null));
  const resident = useFleet((f) => (hostKey && chat ? (f.hosts[hostKey]?.residents ?? []).find((r) => r.home_chat_id === chat.id) ?? null : null));
  useEffect(() => {
    if (hostKey && chat) return useLogs.getState().retain(hostKey, chat.id);
  }, [hostKey, chat?.id]);
  // The settings under the box are drawn once what they say is in: drawn
  // before, `account` became the sign-in's name and the ring filled in, and
  // the row slid along as each one did. Their line is kept meanwhile.
  const settled = useAnswered(waitForAccounts ? ['accounts', 'limits'] : ['limits'], [hostKey]);
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const [menu, setMenu] = useState(false);
  const [details, setDetails] = useState(false);

  const column = useRef<HTMLDivElement>(null);
  const follow = () => {
    const el = scroller.current;
    if (!el || !stick.current) return;
    // Following the tail must not fight someone reading. A scroll under a
    // selection being dragged drops it, and with a turn streaming that is
    // several times a second — which is what it feels like to try to copy a
    // line out of an answer while the agent is still writing.
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed && sel.anchorNode && el.contains(sel.anchorNode)) return;
    el.scrollTop = el.scrollHeight;
  };
  const previousPage = useRef({ hostKey, chatId: chat?.id, first: log.firstSeq });
  useLayoutEffect(() => {
    const previous = previousPage.current;
    const sameChat = previous.hostKey === hostKey && previous.chatId === chat?.id;
    const prepended = sameChat && !!log.firstSeq && !!previous.first && log.firstSeq < previous.first;
    previousPage.current = { hostKey, chatId: chat?.id, first: log.firstSeq };
    if (!sameChat) stick.current = true;
    if (prepended) { stick.current = false; return; }
    follow();
  }, [log.items, hostKey, chat?.id]);
  // Not every row comes with an item: the "Thinking…" row appears when the
  // chat turns busy, a moment after the message that started it, and a picture
  // gets its height when it loads. Followed by the items alone, those stayed
  // under the composer until the chat was scrolled (23 Nov 2026).
  useEffect(() => {
    const el = column.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(follow);
    ro.observe(el);
    return () => ro.disconnect();
  }, [chat?.id]);

  if (!chat) {
    return (
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', background: C.bg }}>
        <Empty
          title={t('chatViewPickAChatOr')}
          hint={t('chatViewClickAChatIn')}
        />
      </div>
    );
  }

  const busy = log.busy || chat.status !== 'idle';
  const msgCount = log.items.filter((i) => i.kind === 'user' || i.kind === 'assistant').length;

  return (
    // `minHeight: 0` is not decoration. Between the sidebar and the inspector
    // this sits in a row, where `flex: 1` is about width and the height comes
    // from the viewport — so nothing here could ever overflow. Held over the
    // wall it sits in a column instead, and a flex item defaults to refusing to
    // shrink below its content: the timeline made this box taller than the
    // window that holds it, and the composer went out through the bottom edge,
    // clipped away. The chat looked read-only.
    <div style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column', background: C.bg }}>
      <div style={{ position: 'relative', flexShrink: 0 }}>
        <Header
          chat={chat} hostKey={hostKey} agent={agent} resident={resident} groupName={groupName} project={project} onDashboard={onDashboard} count={msgCount}
          onRename={(title) => onUpdate({ title })}
          onMenu={() => { setDetails(false); setMenu(true); }}
          onDetails={() => setDetails((v) => !v)} detailsOpen={details}
          onCloseView={onCloseView}
        />
        {menu && (
          <ChatMenu
            chat={chat} groups={groups} people={people}
            onUpdate={onUpdate} onNewGroup={onNewGroup} onDelete={onDelete}
            onClose={() => setMenu(false)}
          />
        )}
        {details && (
          <ChatDetails
            chat={chat} items={log.items} busy={busy}
            liveTokens={liveTokens} accountLabel={accountLabel} accountUsage={accountUsage}
            onEdit={onEdit} onInterrupt={onInterrupt} onPopOut={onPopOut}
            onClose={() => setDetails(false)}
          />
        )}
      </div>
      <div
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
        style={{ flex: 1, overflowY: 'auto', padding: '16px 20px' }}
      >
        {log.loading && !log.items.length && (
          <div style={{ display: 'flex', justifyContent: 'center', padding: 40 }}><Spinner /></div>
        )}
        {log.error && (
          <div style={{ fontSize: 13, color: C.danger, padding: 12 }}>{log.error}</div>
        )}
        <div ref={column} style={{ maxWidth: 760, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 14 }}>
          <OlderHistory hostKey={hostKey ?? ''} chatId={chat.id} log={log} />
          {!!filedUnder && (
            <div className="dv-filed" data-filed-under={filedUnder}>
              <span className="dv-meta">{t('chatViewFiledUnder', { filedUnder })}</span>
            </div>
          )}
          {resident && !log.loading && !log.items.length && (
            // An agent's home on its first day: what it is for, and the first
            // thing worth asking it.
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, padding: '48px 20px', textAlign: 'center' }}>
              <AgentFigure hostKey={hostKey ?? ''} r={resident} height={128} state="idle" />
              <div style={{ fontSize: 17, fontWeight: 600, color: C.text }}>{resident.label}</div>
              <div style={{ fontSize: 13, color: C.text2, maxWidth: 440 }}>
                {resident.description ? `${resident.description}. ` : ''}
                {t('chatViewThisChatNeverResets', { label: resident.label })}
              </div>
              <div style={{ fontSize: 13, color: C.mute, maxWidth: 440 }}>
                {t('chatViewTryEveryMorningAt')}
              </div>
            </div>
          )}
          <Timeline items={log.items} hostKey={hostKey ?? ''} chatId={chat.id} onRespond={onRespond} tickets={link} busy={busy}
            onSend={(text) => onSend(text, [], newDeliveryId())}
            face={resident ? <AgentFace hostKey={hostKey ?? ''} r={resident} state="idle" size={26} /> : <ProviderMark provider={chat.provider} agent={agent} size={26} />} />
        </div>
      </div>
      {/* The same column the conversation reads in, so the box sits under it. */}
      <div style={{ width: '100%', maxWidth: 800, margin: '0 auto', flexShrink: 0 }}>
        <ChatComposer
          chat={chat} hostKey={hostKey ?? ''} busy={busy} sending={sending}
          onSend={onSend} onInterrupt={onInterrupt} onUpload={onUpload}
          placeholder={resident?.label ? t('chatViewMessage', { label: resident.label }) : undefined}
          controls={settled ? (
            <ChatControls
              chat={chat} hostKey={hostKey ?? ''} accountLabel={accountLabel} accountLimits={accountLimits} now={now} onEdit={onEdit}
              context={contextUse(log.items.filter((i) => i.kind === 'turn') as any[], liveContext)}
            />
          ) : <span aria-hidden="true" data-chat-controls-pending="" style={{ display: 'block', height: 26 }} />}
        />
      </div>
    </div>
  );
}
