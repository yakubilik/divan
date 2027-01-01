import { useEffect, useMemo, useRef, useState } from 'react';
import { t } from '../lib/i18n';
import { Button } from '../ui/divan';
import { C, R, SHADOW } from '../lib/theme';
import { Dot, Icon, P, mono } from '../ui/kit';
import { AgentOrb } from '../ui/orb';
import { ORB_CONNECTING, orbOfCount } from '../lib/orb';
import { ago, foldSearch, titleParts, uptime } from '../lib/format';
import { hostAddr, hostName, putChat, useFleet, type HostSlot } from '../lib/fleet';
import { createGroup, deleteChat, deleteGroup, renameGroup, updateChat } from '../lib/actions';
import { hasChatDrag, hasSectionDrag, readChatDrag, readSectionDrag, setChatDrag, setSectionDrag } from '../lib/dnd';
import { DeleteChatDialog } from './ChatMenu';
import { DeleteGroupDialog, GroupNameDialog } from './GroupDialogs';
import { TOOL_NAMES, type AgentMark, type Chat, type ProjectMark, type Provider } from '../lib/protocol';
import { bgWhat, chatLight, type Light } from '../lib/light';
import {
  filedProject, fleetSections, hostSections, needle, newChatIn, personCounts, projectSections, reorder, whoseChats, type Section,
} from '../lib/chat-list';
import { fleetOrder, moveHost, saveFleetOrder, savedFleetOrder } from '../lib/fleet-order';
import { refusalText } from '../lib/refusal';
import claudeIcon from '../assets/provider-claude.png';
import codexIcon from '../assets/provider-codex.png';
import geminiIcon from '../assets/provider-gemini.png';
import { Roster } from './Roster';
import { useAnswered } from '../lib/first-pass';

const W = 260;
/** Collapsed, the sidebar is a strip with the way back to the list on it and
 *  the button that starts a chat. Anything narrower stops being a target. */
const RAIL = 48;
const NOBODY: string[] = [];

/** The tools' own app icons — the same files the phone draws its rows with
 *  (`app/assets/`), so a chat says at a glance which tool it talks to. (Their
 *  trademarks; used to identify them.) A tool with no file here wears its
 *  first two letters instead. */
const PROVIDER_ICONS: Record<string, string> = { claude: claudeIcon, codex: codexIcon, gemini: geminiIcon };

export function ProviderMark({ provider, dim, size = 30, agent, project }: {
  provider: string; dim?: boolean; size?: number;
  /** A chat that runs as an agent wears the agent's mark, not the tool's icon. */
  agent?: AgentMark | null;
  /** A chat filed under a product with a picture wears that picture, over its
   *  agent's mark: nearly every chat runs as Hermes, so the agent tells rows apart
   *  less than the product does. */
  project?: ProjectMark | null;
}) {
  if (project) {
    return (
      <img
        src={project.image} alt={project.label} title={project.label} draggable={false} data-project-mark
        style={{ width: size, height: size, borderRadius: R.btn, flexShrink: 0, display: 'block', objectFit: 'cover' }}
      />
    );
  }
  if (agent?.image) {
    return (
      <img
        src={agent.image} alt={agent.label} title={agent.label} draggable={false} data-agent-mark
        style={{ width: size, height: size, borderRadius: R.btn, flexShrink: 0, display: 'block', objectFit: 'cover' }}
      />
    );
  }
  if (agent) {
    return (
      <div title={agent.label} data-agent-mark style={{
        width: size, height: size, borderRadius: R.btn, flexShrink: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: agent.color, fontSize: size * 0.58, lineHeight: 1,
      }}>
        {agent.glyph}
      </div>
    );
  }
  // `dim` is "this one is not there": an account not signed in, a tool not
  // installed. The icon loses its colour and some contrast rather than fading
  // toward the page: Codex's has no colour to lose, and a fade is what put
  // the old letter mark at 2.2:1 on a light page. Its ends stay at 20% and
  // 80% grey, so the mark still reads in both themes.
  const live = !dim;
  const icon = PROVIDER_ICONS[provider];
  if (icon) {
    return (
      <img
        src={icon} alt={TOOL_NAMES[provider as Provider] ?? provider} draggable={false}
        data-provider-icon={provider}
        style={{
          width: size, height: size, borderRadius: R.btn, flexShrink: 0, display: 'block',
          boxSizing: 'border-box', border: `1px solid ${C.border}`, objectFit: 'cover',
          filter: live ? undefined : 'grayscale(1) contrast(0.6)',
        }}
      />
    );
  }
  return (
    <div style={{
      width: size, height: size, borderRadius: R.btn, flexShrink: 0,
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      background: C.surface2, border: `1px solid ${C.border}`, color: C.mute,
      fontSize: 11, fontWeight: 600, ...mono,
    }}>
      {provider.slice(0, 2).toUpperCase()}
    </div>
  );
}

function hostDetail(slot: HostSlot): string {
  if (slot.status === 'online') return t('wordOnline');
  if (slot.status === 'connecting') return `${t('connecting')}…`;
  if (slot.status === 'unauthorized') return refusalText(slot.refusal).short;
  return slot.lastOnline ? `${t('offline')} · ${ago(slot.lastOnline / 1000)}` : t('offline');
}

function HostCard({ hosts, order, focus, allHosts, onFocus, onAll }: {
  hosts: Record<string, HostSlot>; order: string[]; focus: string | null;
  allHosts: boolean;
  onFocus: (k: string) => void;
  onAll: () => void;
}) {
  const [open, setOpen] = useState(false);
  // The card says whose list this is, so it waits like the list does: drawn
  // as each answer came, it named the computer that served the page, then
  // the one picked last time by its address, then by its own name.
  const named = useAnswered(['info'], [focus]);
  const slot = focus ? hosts[focus] : null;
  const online = slot?.status === 'online';
  const many = order.length > 1;
  const onlineCount = order.filter((k) => hosts[k]?.status === 'online').length;

  if (!slot) {
    return (
      <div style={{
        border: `1px solid ${C.border}`, borderRadius: R.card, background: C.bg,
        padding: '12px 14px', fontSize: 12, color: C.mute,
      }}>{t('sidebarNoComputerPairedYet')}</div>
    );
  }

  const port = !allHosts && online ? hostAddr(slot.cfg).port : null;
  return (
    <div style={{ border: `1px solid ${C.border}`, borderRadius: R.card, background: C.bg, overflow: 'hidden' }}>
      <button
        type="button" onClick={() => many && setOpen((o) => !o)}
        data-host-card aria-expanded={many ? open : undefined}
        style={{
          visibility: named ? undefined : 'hidden',
          display: 'flex', alignItems: 'center', gap: 10, width: '100%', padding: '10px 12px',
          background: 'transparent', border: 'none',
          cursor: many ? 'pointer' : 'default', textAlign: 'left',
        }}
      >
        <Icon path={allHosts ? P.grid : P.cpu} size={16} color={allHosts ? C.accentSoft : C.mute} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{
            fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap',
            overflow: 'hidden', textOverflow: 'ellipsis',
          }} data-host-name>{allHosts ? t('sideAllComputers') : hostName(slot)}</div>
          {/* One height whether it holds the 20 px orb of a computer being
              dialled or the dot of one that answered: the card is the same
              size before and after, and nothing under it moves. And one
              width: the words beside them stay where they were drawn. */}
          <div style={{
            fontSize: 11, lineHeight: '14px', height: 14, color: C.mute, display: 'flex', alignItems: 'center', gap: 5, marginTop: 2,
          }}>
            <span data-host-mark="" style={{ width: 20, height: 14, flex: 'none', display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>
              {!allHosts && slot.status === 'connecting'
                ? <AgentOrb state={ORB_CONNECTING} label={hostDetail(slot)} />
                : <Dot
                    color={allHosts
                      ? (onlineCount ? C.ok : C.faint)
                      : online ? C.ok : slot.status === 'unauthorized' ? C.danger : C.faint}
                    live={allHosts ? onlineCount > 0 : online} size={5}
                  />}
            </span>
            <span
              title={!allHosts && slot.status === 'unauthorized' ? refusalText(slot.refusal).long : undefined}
              style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
            >
              {allHosts ? t('sidebarComputersOnline', { length: order.length, onlineCount }) : hostDetail(slot)}
            </span>
            {port != null && <span style={{ ...mono, fontSize: 10, color: C.faint, flexShrink: 0 }}>:{port}</span>}
          </div>
        </div>
        {/* Its one affordance: a caret, because what it opens is a list under
            it. With one computer there is nothing to open and nothing drawn. */}
        {many && (
          <span style={{ display: 'flex', transform: open ? 'rotate(180deg)' : undefined }}>
            <Icon path={P.chevronDown} size={13} color={C.faint} />
          </span>
        )}
      </button>
      {/* Only worth offering with more than one computer paired: with one, the
          merged list and that computer's list are the same list. */}
      {open && many && !allHosts && (
        <button
          type="button"
          onClick={() => { onAll(); setOpen(false); }}
          style={{
            display: 'flex', alignItems: 'center', gap: 8, width: '100%', height: 34,
            padding: '0 12px', background: 'transparent', border: 'none',
            borderTop: `1px solid ${C.border}`, cursor: 'pointer', textAlign: 'left',
          }}
        >
          <Icon path={P.grid} size={13} color={C.accentSoft} />
          <span style={{ flex: 1, fontSize: 12, color: C.text2 }}>{t('sideAllComputers')}</span>
          <span style={{ fontSize: 11, color: C.faint }}>{order.length}</span>
        </button>
      )}
      {open && order.filter((k) => k !== focus || allHosts).map((k) => {
        const s = hosts[k];
        return (
          <button
            key={k} type="button"
            onClick={() => { onFocus(k); setOpen(false); }}
            style={{
              display: 'flex', alignItems: 'center', gap: 8, width: '100%', height: 34,
              padding: '0 12px', background: 'transparent', border: 'none',
              borderTop: `1px solid ${C.border}`, cursor: 'pointer', textAlign: 'left',
            }}
          >
            {s.status === 'connecting'
              ? <AgentOrb state={ORB_CONNECTING} label={hostDetail(s)} />
              : <Dot color={s.status === 'online' ? C.ok : C.faint} live={s.status === 'online'} size={5} />}
            <span style={{
              flex: 1, fontSize: 12, color: C.text2, whiteSpace: 'nowrap',
              overflow: 'hidden', textOverflow: 'ellipsis',
            }}>{hostName(s)}</span>
            <span style={{ fontSize: 11, color: C.faint }}>{hostDetail(s).split(' · ')[0]}</span>
          </button>
        );
      })}
    </div>
  );
}

/** Hide or show the chat list: a panel icon, drawn like the top line's other
 *  icons. Hiding is on the top line over the list; showing is on the rail. */
export function ListToggle({ shown, onClick }: { shown: boolean; onClick: () => void }) {
  const label = shown ? t('sidebarHideTheChatList') : t('sidebarShowTheChatList');
  return (
    <button type="button" className="dv-icon-btn dv-hit" onClick={onClick}
      title={`${label} (⌘B)`} aria-label={label} data-list-toggle={shown ? 'hide' : 'show'}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d={shown ? P.panelLeft : P.panelLeftOpen} /></svg>
    </button>
  );
}

const PERSON_KEY = 'rac.person';

function savedPeople(): Record<string, string> {
  try { return JSON.parse(localStorage.getItem(PERSON_KEY) || '{}') ?? {}; } catch { return {}; }
}

/** Whose chats the list shows, on a computer more than one person uses. Above
 *  every group, and picked the way a computer is: the one showing, and the
 *  others under it. */
function PersonCard({ names, who, counts, onPick }: {
  names: string[]; who: string | null; counts: Record<string, number>;
  onPick: (who: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const total = names.reduce((n, p) => n + (counts[p] ?? 0), 0);
  const line = (key: string, label: string, n: number, pick: string | null) => (
    <button
      key={key} type="button"
      onClick={() => { onPick(pick); setOpen(false); }}
      style={{
        display: 'flex', alignItems: 'center', gap: 8, width: '100%', height: 34,
        padding: '0 12px', background: 'transparent', border: 'none',
        borderTop: `1px solid ${C.border}`, cursor: 'pointer', textAlign: 'left',
      }}
    >
      <Icon path={P.users} size={13} color={pick ? C.mute : C.accentSoft} />
      <span style={{ flex: 1, fontSize: 12, color: C.text2 }}>{label}</span>
      <span style={{ fontSize: 11, color: C.faint }}>{n}</span>
    </button>
  );
  return (
    <div style={{ border: `1px solid ${C.border}`, borderRadius: R.card, background: C.bg, overflow: 'hidden' }}>
      <button
        type="button" onClick={() => setOpen((o) => !o)}
        aria-label={t('sidebarWhoseChats')} data-person={who ?? 'all'}
        style={{
          display: 'flex', alignItems: 'center', gap: 10, width: '100%', height: 34, padding: '0 12px',
          background: 'transparent', border: 'none', cursor: 'pointer', textAlign: 'left',
        }}
      >
        <Icon path={P.users} size={14} color={who ? C.mute : C.accentSoft} />
        <span style={{
          flex: 1, minWidth: 0, fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap',
          overflow: 'hidden', textOverflow: 'ellipsis',
        }}>{who ?? t('chatEveryone')}</span>
        <span style={{ fontSize: 11, color: C.faint }}>{who ? (counts[who] ?? 0) : total}</span>
        <Icon path={open ? P.chevronDown : P.chevronRight} size={13} color={C.faint} />
      </button>
      {open && who && line('__all', t('chatEveryone'), total, null)}
      {open && names.filter((p) => p !== who).map((p) => line(p, p, counts[p] ?? 0, p))}
    </div>
  );
}

/** The order somebody dragged the sections into, per computer. Kept in this
 *  browser: the sections are this list's way of reading the chats — half of
 *  them are products nobody made a group for — so there is no row on the
 *  computer for an order to be written on. */
const ORDER_KEY = 'rac.chatSections';

function savedOrders(): Record<string, string[]> {
  try { return JSON.parse(localStorage.getItem(ORDER_KEY) || '{}') ?? {}; } catch { return {}; }
}

/** A screen with nothing to hover with shows the row's buttons all the time. */
/** The row's second line while a chat's helper or build is still going. */
function bgText(chat: Chat): string {
  const bg = bgWhat(chat);
  if (bg.count > 1) return t('sidebarTasksInTheBackground', { count: bg.count });
  if (bg.label) return t('sidebarInTheBackground', { label: bg.label });
  return bg.agent ? t('sidebarAHelperIsStill') : t('sidebarATaskIsStill');
}

/** The mark at the end of a row: an orb while something the chat started is
 *  still at work in the background (one task `working`, several at once
 *  `weaving`), a green dot for a finished turn nobody has looked at, a red one
 *  for a turn that ended in an error. */
function LightDot({ light, chat }: { light: Exclude<Light, null>; chat: Chat }) {
  if (light === 'background') {
    const label = t('sidebarStillWorkingInThe');
    return (
      <span title={label} data-chat-light={light} style={{ display: 'inline-flex', flexShrink: 0 }}>
        <AgentOrb state={orbOfCount(bgWhat(chat).count)} label={label} />
      </span>
    );
  }
  // `awaiting` and `running` have marks of their own in the row and never reach here.
  const color = light === 'failed' ? C.danger : C.ok;
  const label = light === 'failed' ? t('sidebarEndedInAnError') : t('sidebarFinishedNotSeenYet');
  return (
    <span title={label} aria-label={label} data-chat-light={light} style={{
      width: 8, height: 8, borderRadius: 4, flexShrink: 0, background: color, display: 'inline-block',
    }} />
  );
}

const NO_HOVER = typeof window !== 'undefined' && !!window.matchMedia?.('(hover: none)').matches;
const BIN = 28;

function ChatRow({ chat, mark, projectMark, selected, onPick, onDrag, onArchive, onDelete, under, heading }: {
  mark?: AgentMark | null;
  projectMark?: ProjectMark | null;
  chat: Chat; selected: boolean; onPick: () => void;
  /** The product whose heading this row is read under, where it has one. The
   *  title leaves the project out in every section, as the chat's own header
   *  does; outside a product's heading the project is said quietly below it. */
  under?: string | null;
  /** The heading the row is drawn under; a project of the same name is not
   *  said again below it. */
  heading?: string;
  /** Set where the row can be picked up and filed under another heading. */
  onDrag?: (dt: DataTransfer) => void;
  /** Archives at once, or brings an archived chat back: nothing is lost. */
  onArchive: () => void;
  /** Asks before it deletes: the row only says which chat was meant. */
  onDelete: () => void;
}) {
  const light = chatLight(chat);
  const awaiting = light === 'awaiting';
  const running = light === 'running';
  const [over, setOver] = useState(false);
  // The archive box and the bin are beside the row and not inside it — a
  // button inside a button is not one — and stand where the row's clock is,
  // which gives way to them.
  const bin = over || NO_HOVER;
  const parts = titleParts(chat.title, chat.cwd, chat.project);
  const { title } = parts.head || !under ? parts : titleParts(chat.title, chat.cwd, under);
  const named = parts.head ?? chat.project ?? null;
  const where = under || !named || foldSearch(named) === (heading ? foldSearch(heading) : '') ? null : named;
  return (
    <div
      style={{ position: 'relative' }}
      onMouseEnter={() => setOver(true)} onMouseLeave={() => setOver(false)}
      // Focus going from the row to its own archive box or bin is still on
      // the row: those two are drawn while it is, and must be there to take it.
      onFocus={() => setOver(true)}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false); }}
    >
    <button
      type="button" onClick={onPick} className={selected ? 'dv-tinted' : undefined}
      draggable={!!onDrag} onDragStart={onDrag && ((e) => onDrag(e.dataTransfer))}
      style={{
        display: 'flex', alignItems: 'center', gap: 10, width: '100%', minHeight: 56,
        padding: NO_HOVER ? `8px ${2 * BIN + 16}px 8px 10px` : '8px 10px',
        borderRadius: R.card, cursor: 'pointer', textAlign: 'left',
        background: selected ? C.accentTint : 'transparent',
        border: `1px solid ${selected ? C.accentRing : 'transparent'}`,
      }}
    >
      <ProviderMark provider={chat.provider} agent={mark} project={projectMark} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{
          fontSize: 14, fontWeight: 500, color: C.text, whiteSpace: 'nowrap',
          overflow: 'hidden', textOverflow: 'ellipsis',
        }} data-chat-title={chat.id} title={chat.title || undefined}>{title}</div>
        <div style={{
          fontSize: 12, color: awaiting ? C.warn : C.mute, display: 'flex',
          alignItems: 'center', gap: 4, marginTop: 2, minWidth: 0,
        }}>
          {awaiting && <Icon path={P.warn} size={11} color={C.warn} />}
          {where && (
            <>
              <span data-chat-where style={{
                color: C.faint, flexShrink: 0, maxWidth: '45%',
                whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
              }}>{where}</span>
              <span style={{ color: C.faint, flexShrink: 0 }}>·</span>
            </>
          )}
          <span style={{
            ...(awaiting ? mono : null),
            minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>
            {light === 'background' ? bgText(chat)
              : chat.last_preview || (running ? t('running') : t('emptyChat'))}
          </span>
        </div>
      </div>
      <div style={{
        flexShrink: 0, display: 'flex', alignItems: 'center',
        visibility: over && !NO_HOVER ? 'hidden' : undefined,
      }}>
        {awaiting ? (
          <span style={{
            ...mono, fontSize: 10, fontWeight: 600, letterSpacing: 0.4,
            color: C.warn, background: C.warnBg,
            border: `1px solid ${C.warnLine}`, borderRadius: R.badge, padding: '2px 6px',
          }}>{t('sidebarApprove')}</span>
        ) : running ? <AgentOrb state="working" label={t('chatViewRunning')} /> : (
          <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ fontSize: 11, color: light === 'unread' || light === 'failed' ? C.text : C.faint }}>
              {ago(chat.updated_at)}
            </span>
            {light && <LightDot light={light} chat={chat} />}
          </span>
        )}
      </div>
    </button>
    {bin && (
      <button
        type="button" onClick={onArchive}
        title={chat.archived ? t('sidebarUnarchiveChat') : t('sidebarArchiveChat')}
        aria-label={t('sidebarChat', { v1: chat.archived ? t('unarchive') : t('archive'), title })}
        style={{
          position: 'absolute', right: 8 + BIN + 4, top: '50%', marginTop: -BIN / 2,
          width: BIN, height: BIN, borderRadius: R.btn, cursor: 'pointer',
          background: C.surface3, border: 'none',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}
      >
        <Icon path={P.archive} size={14} color={C.mute} />
      </button>
    )}
    {bin && (
      <button
        type="button" onClick={onDelete}
        title={t('deleteChat')} aria-label={t('sidebarDeleteChat', { title })}
        style={{
          position: 'absolute', right: 8, top: '50%', marginTop: -BIN / 2,
          width: BIN, height: BIN, borderRadius: R.btn, cursor: 'pointer',
          background: C.surface3, border: 'none',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}
      >
        <Icon path={P.trash} size={14} color={C.danger} />
      </button>
    )}
    </div>
  );
}

// `collapsed` arrives renamed: the section headers in the list below already
// own that word, and two different things called collapsed in one component is
// how you end up hiding the wrong one.
export function Sidebar({ selected, selectedHost, onSelect, onNewChat, onNewChatIn, searchRef,
                          collapsed: railed = false, onCollapse, project, dragOut = false }: {
  /** On a product's own page: the list is that product's chats, on whichever
   *  computers have it, and the things that are about one computer's whole
   *  list — which computer, its groups, their order — are not offered. */
  project?: { ids: Record<string, string> } | null;
  selected: string | null;
  selectedHost: string | null;
  onSelect: (hostKey: string, chatId: string) => void;
  onNewChat: () => void;
  /** A chat that opens already in this folder, from a heading's own + . Under
   *  a group's heading it is also filed in that group, under a product's in
   *  that product: that is what the + there says, whatever folder the chat
   *  ends up working in. */
  onNewChatIn?: (hostKey: string, cwd: string | undefined, groupId?: string, projectId?: string) => void;
  searchRef?: React.RefObject<HTMLInputElement>;
  collapsed?: boolean;
  onCollapse?: (next: boolean) => void;
  /** Every row can be picked up, on any list: the Panes screen beside the
   *  list catches a chat wherever it comes from. Elsewhere a row is only
   *  picked up where there are groups to file it into. */
  dragOut?: boolean;
}) {
  const { hosts, order, focus, allHosts, setFocus, setAllHosts } = useFleet();
  const [query, setQuery] = useState('');
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  /** The group whose heading has its menu open, and what is being asked about
   *  a group in a dialog. */
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [asking, setAsking] = useState<
    { what: 'new' }
    | { what: 'rename' | 'delete' | 'delete-chat'; hostKey: string; id: string; name: string } | null
  >(null);

  // Which chats are six hours quiet is a question about the clock, and a list left
  // open overnight has to notice the answer changing.
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const tick = setInterval(() => setNow(Date.now() / 1000), 60_000);
    return () => clearInterval(tick);
  }, []);

  const [orders, setOrders] = useState(savedOrders);
  const saved = (focus && orders[focus]) || [];

  const slot = focus ? hosts[focus] : null;
  // Whose chats are showing. Each browser opens on its own person's, and
  // remembers what was picked instead, per computer.
  const [picked, setPicked] = useState(savedPeople);
  const names = slot?.people?.names ?? NOBODY;
  const shared = names.length > 1 && !project;
  const chosen = focus ? picked[focus] : undefined;
  const who = !shared ? null : whoseChats(names, slot?.people?.me, chosen);
  const pickPerson = (p: string | null) => {
    if (!focus) return;
    const next = { ...picked, [focus]: p ?? '' };
    setPicked(next);
    try { localStorage.setItem(PERSON_KEY, JSON.stringify(next)); } catch { /* private mode */ }
  };
  const counts = useMemo(
    () => (shared ? personCounts(slot?.chats ?? [], names) : {}),
    [shared, slot?.chats, names]);
  // One computer paired means there is nothing to merge: the fleet list and
  // that computer's list would be the same list, minus its groups.
  const fleetWide = !project && allHosts && order.length > 1;
  // The order the computers stand in on that list: what this browser saved,
  // over pairing order. The card above it keeps pairing order (fleet-order.ts).
  const [fleetSaved, setFleetSaved] = useState(savedFleetOrder);
  const hostOrder = useMemo(() => fleetOrder(order, fleetSaved), [order, fleetSaved]);
  const list = useMemo(() => {
    const q = needle(query);
    if (project) return projectSections(hosts, project.ids, q, now);
    if (fleetWide) return [
      ...fleetSections(hosts, hostOrder, q),
      ...hostOrder.flatMap((key) => {
        const h = hosts[key];
        if (!h) return [];
        return hostSections({ chats: h.chats.filter((c) => c.archived), groups: [], hostKey: key,
          query, who: null, names: [], saved: [], now }).map((s) => ({
          ...s, key: `${key}/${s.key}`, title: `${hostName(h)} · ${s.title}`,
        }));
      }),
    ];
    if (!slot) return [] as Section[];
    // An agent's home chat is in the roster above, as the agent: not twice.
    const homes = new Set((slot.residents ?? []).map((r) => r.home_chat_id).filter(Boolean));
    // A search looks through them too: the roster does not search.
    const chats = homes.size && !query.trim() ? slot.chats.filter((c) => !homes.has(c.id)) : slot.chats;
    return hostSections({ chats, groups: slot.groups, hostKey: focus!, query, who, names, saved, now,
                          agents: slot.agentMarks });
  }, [fleetWide, hosts, hostOrder, slot?.chats, slot?.groups, slot?.agentMarks, slot?.residents, focus, query, now, saved.join('\n'),
      project?.ids, who, names]);
  const archiveHosts = (project ? Object.keys(project.ids) : fleetWide ? hostOrder : focus ? [focus] : [])
    .filter((key) => hosts[key]?.archiveMore);
  const archiveOpen = !!query.trim()
    || list.some((s) => s.kind === 'archive' && collapsed[s.key] === false);
  /** Where the button that reads older chats is offered: under an open
   *  archive, and under a list with no archive of that computer's in it at all
   *  — the newest archived chats it sent may all be ones this list does not
   *  show (another product's, another person's, a job's), and the older ones
   *  are then only reached through it. */
  const archiveButton = (key: string) => archiveOpen || !list.length
    || !list.some((s) => s.kind === 'archive' && s.hostKey === key);
  const moreArchive = () => {
    if (archiveOpen) for (const key of archiveHosts) void useFleet.getState().loadArchive(key);
  };
  // Groups belong to one computer, so there is one to make only while the list
  // is one computer's.
  const canGroup = !!slot && !!focus && !fleetWide && !project;
  // The list and the roster over it are drawn once both are in: drawn as each
  // arrived, "No chats yet" stood where the list would be and the roster
  // pushed the list down under it when it came.
  const listed = useAnswered(project ? ['chats'] : ['chats', 'residents'],
    project || fleetWide ? null : [focus]);
  /** Headings that can be dragged above or below each other: a computer's
   *  groups, or on the All computers list the computers themselves. Only a
   *  heading moves there — a chat stays on the computer that holds it. */
  const canMove = canGroup || fleetWide;
  /** The heading a dragged chat is over. */
  const [over, setOver] = useState<string | null>(null);
  /** What the computer said when a change made from this list did not go
   *  through: the row stays where it was, and this says why. */
  const [failed, setFailed] = useState<string | null>(null);
  const tryIt = (go: () => Promise<unknown>) => {
    setFailed(null);
    go().catch((e: any) => setFailed(e?.message || t('chatPaneThatDidNotReach')));
  };
  // A chat dropped on a group goes into it. Dropped on a product it comes out
  // of its group and is filed under that product for good — the computer never
  // moves a chat a person put somewhere. Dropped on Daily it comes out of its
  // group and its product, for good the same way. Dropped on a folder it only
  // comes out of the group it was in.
  const drop = (s: Section, dt: DataTransfer) => {
    setOver(null);
    const drag = readChatDrag(dt);
    if (!drag || drag.hostKey !== s.hostKey) return;
    const to = s.kind === 'group' ? s.key : null;
    const chat = hosts[s.hostKey]?.chats.find((c) => c.id === drag.chatId);
    const patch: Record<string, string | null> = {};
    if ((chat?.group_id ?? null) !== to) patch.group_id = to;
    // A chat only its folder filed under this product is not filed under it
    // yet (`filedProject`): dropped on its heading, it is, for good.
    if (s.kind === 'project' && s.projectId && (chat?.project_id !== s.projectId || !chat?.project_set)) {
      patch.project_id = s.projectId;
    }
    if (s.key === '__loose' && (chat?.project_id || !chat?.project_set)) patch.project_id = '';
    if (Object.keys(patch).length) {
      tryIt(() => updateChat(s.hostKey, drag.chatId, patch)
        .then((c) => { if (c?.id) putChat(s.hostKey, c); }));
    }
  };

  /** Where a dragged heading would land: this side of that section. */
  const [line, setLine] = useState<{ key: string; after: boolean } | null>(null);
  const move = (key: string | null, to: string, after: boolean) => {
    setLine(null);
    if (!key || key === to) return;
    if (fleetWide) {
      const next = moveHost(hostOrder, key, to, after);
      setFleetSaved(next);
      saveFleetOrder(next);
      return;
    }
    if (!focus) return;
    const next = { ...orders, [focus]: reorder(list, saved, key, to, after) };
    setOrders(next);
    try { localStorage.setItem(ORDER_KEY, JSON.stringify(next)); } catch { /* private mode: until reload */ }
  };

  // Collapsed: the chat list is gone. It exists because the wall of tiles under
  // the Machine place wants the width, and it can give the whole list up without
  // trapping anybody — the three places are in the bar above, which is drawn
  // whatever this does.
  if (railed) {
    return (
      <div className="dv-chatlist" style={{
        width: RAIL, flexShrink: 0, background: C.surface, borderRight: `1px solid ${C.border}`,
        display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4,
        padding: '8px 0', height: '100%',
      }}>
        {/* The same quiet icon as the top line's hide control, opened. */}
        <ListToggle shown={false} onClick={() => onCollapse?.(false)} />
        <div style={{ flex: 1 }} />
        <button
          type="button" onClick={onNewChat} title={t('newChat')} aria-label={t('newChat')}
          style={{
            width: 32, height: 32, borderRadius: R.btn, cursor: 'pointer',
            background: C.accent, border: `1px solid ${C.accent}`,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}
        >
          <Icon path={P.plus} size={15} color={C.onAccent} width={2.6} />
        </button>
        <div title={slot?.status === 'online' ? t('sidebarOnline') : t('sidebarOffline')} style={{ padding: '6px 0 2px' }}>
          <Dot color={slot?.status === 'online' ? C.ok : C.faint} live={slot?.status === 'online'} size={6} />
        </div>
      </div>
    );
  }

  return (
    <div className="dv-chatlist" style={{
      width: W, flexShrink: 0, background: C.surface, borderRight: `1px solid ${C.border}`,
      display: 'flex', flexDirection: 'column', height: '100%',
    }}>
      {project ? <div style={{ height: 8, flexShrink: 0 }} /> : (
      // The card alone, the whole width: hiding the list is on the top line
      // above it (`ListToggle`), not a second button beside the card.
      <div style={{ padding: '8px 8px 0' }} data-sidebar-head>
        <HostCard
          hosts={hosts} order={order} focus={focus} allHosts={fleetWide}
          onFocus={(k) => { setAllHosts(false); setFocus(k); }}
          onAll={() => setAllHosts(true)}
        />
      </div>
      )}

      {/* The list, which is now all there is: a chat is picked here, and the
          wall under the Machine place drags its tiles out of here.

          Starting a chat belongs above it rather than on a screen of its own:
          this is where someone is standing when they want one. */}
      <div style={{ padding: '0 8px 8px' }}>
        <button
          type="button" onClick={onNewChat}
          style={{
            display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8,
            width: '100%', height: 34, borderRadius: R.btn, cursor: 'pointer',
            background: C.accent, border: `1px solid ${C.accent}`,
            color: C.onAccent, fontSize: 13, fontWeight: 600,
          }}
        >
          <Icon path={P.plus} size={15} color={C.onAccent} width={2.6} />
          {t('newChat')}
          <span style={{ ...mono, fontSize: 11 }}>⌘N</span>
        </button>
      </div>
      <div style={{ padding: '0 8px 8px', display: 'flex', gap: 6 }}>
        <div style={{
          flex: 1, minWidth: 0,
          display: 'flex', alignItems: 'center', gap: 8, height: 32, padding: '0 10px',
          background: C.bg, border: `1px solid ${C.border}`, borderRadius: R.input,
        }}>
          <Icon path={P.search} size={14} color={C.mute} />
          <input
            ref={searchRef} name="chat-search" aria-label={t('sidebarSearchChats')}
            value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder={t('sidebarSearchChats')}
            style={{
              flex: 1, minWidth: 0, background: 'transparent', border: 'none',
              outline: 'none', fontSize: 13, color: C.text,
            }}
          />
          <span style={{ ...mono, fontSize: 11, color: C.faint }}>⌘F</span>
        </div>
        {canGroup && (
          <button
            type="button" onClick={() => setAsking({ what: 'new' })}
            title={t('newGroupTitle')} aria-label={t('newGroupTitle')}
            style={{
              width: 32, height: 32, flexShrink: 0, borderRadius: R.input, cursor: 'pointer',
              background: 'transparent', border: `1px solid ${C.border}`,
              display: 'flex', alignItems: 'center', justifyContent: 'center',
            }}
          >
            <Icon path={P.folderPlus} size={15} color={C.mute} width={1.8} />
          </button>
        )}
      </div>

      {listed && !project && !fleetWide && (
        // The agents that live on this computer, above its chats: each one is
        // a character, and its pose is what it is doing (Roster.tsx).
        <Roster hostKey={focus} selected={selectedHost === focus ? selected : null} onOpen={onSelect} />
      )}

      {listed && shared && !fleetWide && (
        <div style={{ padding: '0 8px 8px' }}>
          <PersonCard names={names} who={who} counts={counts} onPick={pickPerson} />
        </div>
      )}

      {!!failed && (
        <div role="alert" data-sidebar-error="" style={{ margin: '0 8px 8px', fontSize: 12, lineHeight: '17px', color: C.danger }}>
          {failed}
        </div>
      )}

      {/* The gutter is kept whether the list overflows or not: a scrollbar
          that comes and goes narrows every row under it as it does. And the
          box is a new one once the list is in: the empty one stood where the
          roster then goes, and is not moved down out of its way. */}
      <div key={listed ? 'listed' : 'waiting'} onScroll={(e) => {
        const el = e.currentTarget;
        if (el.scrollHeight - el.scrollTop - el.clientHeight < 80) moreArchive();
      }} data-chat-list="" aria-busy={!listed || undefined}
        style={{ flex: 1, overflowY: 'auto', scrollbarGutter: 'stable', padding: '0 8px 8px' }}>
        {listed && list.map((s) => {
          // The archive is everything that is not today, so it starts shut —
          // except under a search, which is looking through it.
          const shut = collapsed[s.key] ?? (s.kind === 'archive' && !query.trim());
          return (
            <div
              key={s.key} data-section={s.key}
              // The whole section catches, not only its heading: a group with
              // forty chats in it is a tall target and a 30px line is not. It
              // catches two things — a chat, which goes into it, and another
              // heading, which goes above or below it by the half it is over.
              {...(canMove && s.kind !== 'archive' ? {
                onDragOver: (e: React.DragEvent) => {
                  const chat = canGroup && hasChatDrag(e.dataTransfer);
                  if (!chat && !hasSectionDrag(e.dataTransfer)) return;
                  e.preventDefault();
                  e.dataTransfer.dropEffect = 'move';
                  if (chat) { if (over !== s.key) setOver(s.key); return; }
                  const box = e.currentTarget.getBoundingClientRect();
                  const after = e.clientY > box.top + box.height / 2;
                  if (line?.key !== s.key || line.after !== after) setLine({ key: s.key, after });
                },
                onDragLeave: (e: React.DragEvent) => {
                  if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
                  setOver((o) => (o === s.key ? null : o));
                  setLine((l) => (l?.key === s.key ? null : l));
                },
                onDrop: (e: React.DragEvent) => {
                  e.preventDefault();
                  if (!hasSectionDrag(e.dataTransfer)) { if (canGroup) drop(s, e.dataTransfer); return; }
                  const box = e.currentTarget.getBoundingClientRect();
                  move(readSectionDrag(e.dataTransfer), s.key, e.clientY > box.top + box.height / 2);
                },
              } : {})}
              style={{
                marginBottom: 4, position: 'relative', borderRadius: R.card,
                ...(over === s.key ? { background: C.accentTint, boxShadow: `inset 0 0 0 1px ${C.accentRing}` } : {}),
                ...(line?.key === s.key ? { boxShadow: `inset 0 ${line.after ? -2 : 2}px 0 ${C.accent}` } : {}),
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center' }}>
              <button
                type="button"
                onClick={() => {
                  setCollapsed((c) => ({ ...c, [s.key]: !shut }));
                  if (shut && s.kind === 'archive') void useFleet.getState().loadArchive(s.hostKey);
                }}
                // A heading is picked up and put down above or below another.
                draggable={canMove && s.kind !== 'archive'}
                onDragStart={(e) => setSectionDrag(e.dataTransfer, s.key)}
                onDragEnd={() => setLine(null)}
                style={{
                  display: 'flex', alignItems: 'center', gap: 6, flex: 1, minWidth: 0, height: 30,
                  padding: '0 4px', background: 'transparent', border: 'none', cursor: 'pointer',
                }}
              >
                <Icon path={shut ? P.chevronRight : P.chevronDown} size={12} color={C.mute} />
                {/* Merged list: a section is a computer, so it carries that
                    computer's state — otherwise an offline machine's chats
                    look as live as any other. */}
                {fleetWide && (
                  <Dot
                    color={hosts[s.hostKey]?.status === 'online' ? C.ok
                      : hosts[s.hostKey]?.status === 'unauthorized' ? C.danger : C.faint}
                    live={hosts[s.hostKey]?.status === 'online'} size={5}
                  />
                )}
                {/* A folder is a path, and a path shouted in capitals is not the
                    path any more. */}
                {s.glyph && <span aria-hidden style={{ fontSize: 12, lineHeight: 1 }}>{s.glyph}</span>}
                <span style={{
                  flex: 1, textAlign: 'left', fontSize: 11, color: C.mute,
                  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                  ...(s.kind === 'folder' ? mono
                    : { fontWeight: 600, letterSpacing: 0.6, textTransform: 'uppercase' as const }),
                }}>{s.title}</span>
                <span style={{ fontSize: 11, color: C.faint }}>{s.chats.length}</span>
              </button>
              {s.kind === 'group' && (
                <button
                  type="button" data-group-menu title={t('sidebarGroupMenu')} aria-label={t('sidebarGroupMenu2', { title: s.title })}
                  onClick={() => setMenuFor(menuFor === s.key ? null : s.key)}
                  style={{
                    width: 24, height: 24, flexShrink: 0, borderRadius: R.btn, cursor: 'pointer',
                    background: menuFor === s.key ? C.surface3 : 'transparent', border: 'none',
                    display: 'flex', alignItems: 'center', justifyContent: 'center',
                  }}
                >
                  <Icon path={P.more} size={14} color={C.mute} width={2.8} />
                </button>
              )}
              {onNewChatIn && !project && s.kind !== 'archive' && (() => {
                const { offered, cwd, projectId } = newChatIn(s, hosts[s.hostKey]?.projects);
                return offered ? (
                  <button
                    type="button" title={t('sidebarNewChatIn', { title: s.title })} aria-label={t('sidebarNewChatIn', { title: s.title })}
                    onClick={() => onNewChatIn(s.hostKey, cwd, s.kind === 'group' ? s.key : undefined, projectId)}
                    style={{
                      width: 24, height: 24, flexShrink: 0, borderRadius: R.btn, cursor: 'pointer',
                      background: 'transparent', border: 'none',
                      display: 'flex', alignItems: 'center', justifyContent: 'center',
                    }}
                  >
                    <Icon path={P.plus} size={14} color={C.mute} />
                  </button>
                ) : null;
              })()}
              </div>
              {menuFor === s.key && (
                <GroupMenu
                  onRename={() => setAsking({ what: 'rename', hostKey: s.hostKey, id: s.key, name: s.title })}
                  onDelete={() => setAsking({ what: 'delete', hostKey: s.hostKey, id: s.key, name: s.title })}
                  onClose={() => setMenuFor(null)}
                />
              )}
              {!shut && s.chats.map((c) => (
                <ChatRow
                  key={`${s.hostKey}/${c.id}`} chat={c}
                  mark={c.agent_id ? hosts[s.hostKey]?.agentMarks?.[c.agent_id] : null}
                  projectMark={c.project_id && filedProject(c) ? hosts[s.hostKey]?.projectMarks?.[c.project_id] : null}
                  selected={selected === c.id && selectedHost === s.hostKey}
                  onPick={() => onSelect(s.hostKey, c.id)}
                  onDrag={canGroup || dragOut ? (dt) => setChatDrag(dt, { hostKey: s.hostKey, chatId: c.id }) : undefined}
                  onArchive={() => tryIt(() => updateChat(s.hostKey, c.id, { archived: c.archived ? 0 : 1 })
                    .then((next) => { if (next?.id) putChat(s.hostKey, next); }))}
                  onDelete={() => setAsking({ what: 'delete-chat', hostKey: s.hostKey, id: c.id, name: c.title })}
                  under={project ? c.project ?? null : s.kind === 'project' ? s.title : undefined}
                  heading={s.title}
                />
              ))}
            </div>
          );
        })}
        {listed && !!query.trim() && archiveHosts.length > 0 && <p style={{ fontSize: 12, color: C.mute }}>{t('archiveSearchScope')}</p>}
        {listed && archiveHosts.filter(archiveButton).map((key) => (
          <div key={key}>
            <Button small face="outline" disabled={hosts[key].archiveLoading || hosts[key].status !== 'online'}
              onClick={() => { void useFleet.getState().loadArchive(key); }}
              label={`${t(hosts[key].archiveLoading ? 'loadingArchive' : 'loadArchive')}${(fleetWide || project) ? ` · ${hostName(hosts[key])}` : ''}`} />
            {hosts[key].archiveError && <p role="alert">{hosts[key].archiveError}</p>}
          </div>
        ))}
        {listed && (slot || fleetWide || project) && !list.length && (
          <div style={{ padding: '24px 12px', fontSize: 13, color: C.mute, textAlign: 'center' }}>
            {query ? t('sidebarNoChatMatches') : t('noChats')}
          </div>
        )}
      </div>

      {!project && <div style={{ borderTop: `1px solid ${C.border}`, padding: '10px 12px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, color: C.mute }}>
          <Dot color={slot?.status === 'online' ? C.ok : C.faint} live={slot?.status === 'online'} size={5} />
          <span style={mono}>{t('sidebarDaemon')}{' '}{slot?.info?.daemon_version ?? '—'}</span>
          {slot?.info && <span style={mono}>· {uptime(slot.info.uptime_s)}</span>}
        </div>
      </div>}

      {asking?.what === 'new' && focus && (
        <GroupNameDialog
          title={t('newGroupTitle')} confirm={t('chatMenuCreate')}
          onSubmit={(name) => createGroup(focus, name)}
          onClose={() => setAsking(null)}
        />
      )}
      {asking?.what === 'rename' && (
        <GroupNameDialog
          title={t('sidebarRenameGroup')} confirm={t('save')} initial={asking.name}
          onSubmit={(name) => renameGroup(asking.hostKey, asking.id, name)}
          onClose={() => setAsking(null)}
        />
      )}
      {asking?.what === 'delete' && (
        <DeleteGroupDialog
          name={asking.name}
          onDelete={() => { setFailed(null); return deleteGroup(asking.hostKey, asking.id); }}
          onClose={() => setAsking(null)}
        />
      )}
      {asking?.what === 'delete-chat' && (
        <DeleteChatDialog
          onDelete={() => { setFailed(null); return deleteChat(asking.hostKey, asking.id); }}
          onClose={() => setAsking(null)}
        />
      )}
    </div>
  );
}

/** What can be done to a group, under its heading. Outside it and Escape both
 *  put it away, the way a chat's own menu goes. */
function GroupMenu({ onRename, onDelete, onClose }: {
  onRename: () => void; onDelete: () => void; onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      // The button that opened it closes it by itself; putting it away here as
      // well would have that same click open it again.
      if ((e.target as Element).closest?.('[data-group-menu]')) return;
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  const row = (label: string, icon: string, onPick: () => void, danger?: boolean) => (
    <button
      type="button" onClick={() => { onPick(); onClose(); }}
      style={{
        display: 'flex', alignItems: 'center', gap: 10, width: '100%', height: 34,
        padding: '0 12px', background: 'transparent', border: 'none', cursor: 'pointer',
        textAlign: 'left', color: danger ? C.danger : C.text,
      }}
      onMouseEnter={(e) => { e.currentTarget.style.background = C.surface3; }}
      onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; }}
    >
      <Icon path={icon} size={14} color={danger ? C.danger : C.mute} />
      <span style={{ flex: 1, fontSize: 13 }}>{label}</span>
    </button>
  );

  return (
    <div
      ref={ref}
      style={{
        position: 'absolute', top: 30, right: 0, width: 180, zIndex: 40,
        background: C.surface, border: `1px solid ${C.borderStrong}`, borderRadius: R.card,
        padding: '6px 0', boxShadow: SHADOW.pop,
      }}
    >
      {row(t('rename'), P.pencil, onRename)}
      {row(t('deleteGroup'), P.trash, onDelete, true)}
    </div>
  );
}

export { W as SIDEBAR_W };
