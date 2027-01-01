/** Sessions and plan limits: what is running on every computer right now, and
 *  how much of each sign-in's plan is gone.
 *
 *  One level under Machines — the table up there says how much of today's quota
 *  a machine has spent; this says which window that number came out of, and
 *  which chat is spending it. No frame of its own, so it is built out of what
 *  Web15 draws for the pages that do have one: the page head, W12's table for
 *  the computers and for the sessions, W11's track for a plan window (stated
 *  rather than set, which is what a read-only `Slider` is), and W17's rows for
 *  everything that is a fact with a word at the end.
 *
 *  TODO(daemon): the artboard asks for numbers the protocol does not carry yet.
 *  Each of these is a daemon change, not a screen change — until then the panel
 *  stays quiet rather than drawing a guess.
 *   - CPU / RAM load: host.info reports no measurements.
 *   - A "last 7 days" cost chart: there is no historical spend query, only a
 *     per-chat lifetime total.
 *   - A queue panel for the phone: queue depth is not in the protocol.
 *   - Daemon restart count and last error: the daemon keeps neither.
 *   - "N sessions closed in the last 24h": there is no closed-session history.
 */
import { useEffect, useMemo, useState } from 'react';
import { T, type Tone } from '../lib/theme';
import { Icon, P, Spinner, mono } from '../ui/kit';
import { AgentOrb } from '../ui/orb';
import { ORB_CONNECTING } from '../lib/orb';
import {
  Button, Card, Cell, EmptyState, NameCell, Note, Quoted, Row, SectionHeader, Slider, StatusDot,
  Table, Tag, Well, type Column,
} from '../ui/divan';
import { ago, clock, cost, tilde, toolSummary, until, uptime, windowName } from '../lib/format';
import { hostAddr, onAnyEvent, selectRunning, useFleet, type HostSlot, type Running } from '../lib/fleet';
import { interrupt } from '../lib/actions';
import { TOOL_NAMES, type LimitWindow } from '../lib/protocol';
import { refusalText } from '../lib/refusal';
import { locale as uiLocale, t } from '../lib/i18n';

export interface FleetProps {
  onOpenChat: (hostKey: string, chatId: string) => void;
  onNewChat: () => void;
}

const IC = {
  refresh: 'M20 11a8 8 0 1 0-2.3 5.6M20 5v6h-6',
};

function isLocal(host: string): boolean {
  return host === 'localhost' || host === '127.0.0.1' || host === '::1';
}

/** The address a computer answers on is a private detail — enough of it is
 *  shown to tell two computers apart, never enough to dial it. */
function maskHost(host: string): string {
  if (!host) return '';
  if (isLocal(host)) return t('wordLocal');
  const ip = host.match(/^(\d{1,3})\.\d{1,3}\.\d{1,3}\.(\d{1,3})$/);
  if (ip) return `${ip[1]}.•••.•••.${ip[2]}`;
  const [first, ...rest] = host.split('.');
  const head = first.length > 3 ? `${first.slice(0, 3)}•••` : `${first}•••`;
  return rest.length ? `${head}.${rest.join('.')}` : head;
}

/** Clock-style elapsed time — the column reads as a stopwatch, not as prose. */
function elapsed(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return t('machinesJustNow');
  const s = Math.floor(seconds);
  const pad = (n: number) => String(n).padStart(2, '0');
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${pad(m)}:${pad(s % 60)}`;
}

/** A connection, in the design's own six states and its own words. */
function connOf(slot: HostSlot): { says: string; state: 'running' | 'asking' | 'stuck' | 'quiet'; tone: Tone } {
  if (slot.status === 'online') return { says: t('wordOnline'), state: 'running', tone: 'run' };
  if (slot.status === 'connecting') return { says: `${t('connecting')}…`, state: 'asking', tone: 'amber' };
  if (slot.status === 'unauthorized') return { says: refusalText(slot.refusal).short, state: 'stuck', tone: 'red' };
  return { says: t('offline'), state: 'quiet', tone: 'ink3' };
}

/** How full a plan window is, in the three tones the design gives a reading:
 *  green while there is room, amber where it is worth knowing, red at the end. */
const limitTone = (u: number): Tone => (u >= 0.9 ? 'red' : u >= 0.6 ? 'amber' : 'run');

/** What a permission mode is, as a state rather than as a word: a chat that may
 *  do anything without asking is the one worth seeing across a table. */
const permTone = (mode: string): Tone => {
  const m = (mode || '').toLowerCase();
  if (m.includes('bypass') || m.includes('danger') || m.includes('full')) return 'amber';
  if (m.includes('edit')) return 'run';
  return 'ink3';
};

/** Which tone an event in the stream is read in. */
const EVENT_TONE: Record<string, Tone> = {
  'tool.use': 'run', 'tool.result': 'run',
  'approval.request': 'amber', 'approval.resolved': 'run',
  'turn.started': 'ink3', 'turn.done': 'run', 'turn.error': 'red',
  'message.user': 'ink2',
};

const pct = (v: number) => `${Math.round(v * 100)}%`;

/** What a chat is doing this very second. The chat row itself only knows its
 *  status, so the tool in flight and the moment the turn started are folded out
 *  of the live event stream instead. */
interface Live {
  tool: string | null; detail: string; approval: string | null;
  since: number | null;
  /** the tool has already returned: still the truest answer to "what is it
   *  doing", but drawn dimmer so a finished call cannot pass for a live one */
  done: boolean;
}

const EMPTY_LIVE: Live = { tool: null, detail: '', approval: null, since: null, done: false };

/** W12's tracks, with the columns a session has that a machine does not. */
const COMPUTERS: Column[] = [
  { width: '34px' },
  { get label() { return t('colMachine'); }, width: 'minmax(0, 1.3fr)' },
  { get label() { return t('colState'); }, width: '120px' },
  { get label() { return t('colUptime'); }, width: '110px' },
  { get label() { return t('colRunning'); }, width: '130px' },
  { get label() { return t('colTools'); }, width: 'minmax(0, 150px)' },
  { get label() { return t('colAddress'); }, width: '120px' },
];

const SESSIONS: Column[] = [
  { width: '24px' },
  { get label() { return t('colChat'); }, width: 'minmax(0, 1.6fr)' },
  { get label() { return t('colMachine'); }, width: '100px' },
  { get label() { return t('colModel'); }, width: 'minmax(0, 150px)' },
  { get label() { return t('fleetMayDo'); }, width: '110px' },
  { get label() { return t('executorDoingNow'); }, width: 'minmax(0, 1.3fr)' },
  { get label() { return t('colTime'); }, width: '72px' },
  { get label() { return t('colCost'); }, width: '72px' },
  { width: '96px' },
];

function sessionRow(r: Running, live: Live, now: number, online: boolean,
                    onOpen: () => void, onStop: () => void) {
  const chat = r.chat;
  const awaiting = chat.status === 'awaiting_approval';
  const since = live.since ?? chat.updated_at;
  const doing = live.tool ? `${live.tool} ${live.detail}`.trim() : t('wordRunningEllipsis');
  const title = chat.title || t('newChat');
  return {
    key: `${r.hostKey}/${chat.id}`,
    tone: 'amber' as Tone,
    wash: online && awaiting,
    title,
    cells: [
      online
        ? <StatusDot state={awaiting ? 'asking' : 'running'} hollow={awaiting} />
        : <StatusDot state="quiet" hollow />,
      <button
        type="button" onClick={onOpen}
        style={{
          background: 'transparent', border: 'none', padding: 0, textAlign: 'left',
          cursor: 'pointer', font: 'inherit', color: T.ink, minWidth: 0, width: '100%',
        }}
      >
        <NameCell title={title} note={tilde(chat.cwd)} />
      </button>,
      <Cell text={r.hostName} style={{ color: T.ink2 }} />,
      <>
        <Tag label={TOOL_NAMES[chat.provider] ?? chat.provider} />
        <Cell text={chat.effort ? `${chat.model} · ${chat.effort}` : chat.model} />
      </>,
      <Tag label={chat.perm_mode || t('fleetAsksFirst')} tone={permTone(chat.perm_mode)} />,
      !online
        ? <Cell text={t('offline')} tone="ink3" />
        : awaiting
          ? <Cell text={live.approval || t('fleetWaitingForYouTo')} tone="amber" />
          : <>
              <AgentOrb state="working" label={doing} />
              <Cell text={doing} tone={live.done ? 'ink3' : undefined} />
            </>,
      <Cell text={online ? elapsed(now / 1000 - since) : ''} tone={online && awaiting ? 'amber' : 'ink3'} />,
      <Cell text={cost(chat.total_cost_usd)} />,
      <span style={{ marginLeft: 'auto' }}>
        {!online ? null
          : awaiting
            ? <Button small face="amber" label={t('fleetAnswer')} onClick={onOpen} />
            : <Button small face="outline" label={t('chatCompStop')} title={t('fleetStopThisTurn')} onClick={onStop} />}
      </span>,
    ],
  };
}

/** Every sign-in that has reported a window, grouped the way it is spent: one
 *  account on one machine. */
function limitBlocks(hosts: Record<string, HostSlot>, order: string[], nowSec: number) {
  const out: { key: string; host: string; label: string; id: string; windows: LimitWindow[] }[] = [];
  for (const k of order) {
    const slot = hosts[k];
    if (!slot) continue;
    for (const [id, windows] of Object.entries(slot.limits ?? {})) {
      const live = (windows ?? [])
        .filter((w) => typeof w.utilization === 'number' && (w.resets_at == null || w.resets_at > nowSec))
        .sort((a, b) => (b.utilization ?? 0) - (a.utilization ?? 0));
      if (!live.length) continue;
      out.push({
        key: `${k}/${id}`,
        host: slot.info?.name || slot.cfg.name,
        label: slot.accounts.find((a) => a.id === id)?.label || id,
        id,
        windows: live,
      });
    }
  }
  return out;
}

export function Fleet({ onOpenChat, onNewChat }: FleetProps) {
  const fleet = useFleet();
  const { hosts, order, activity } = fleet;
  const [live, setLive] = useState<Record<string, Live>>({});
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [stopError, setStopError] = useState<string | null>(null);

  const running = useMemo(() => selectRunning(fleet), [fleet.hosts, fleet.order]);
  const onlineRunning = useMemo(
    () => running.filter((r) => hosts[r.hostKey]?.status === 'online'),
    [running, hosts],
  );
  const ticking = onlineRunning.length > 0;

  // Only the running rows need a second hand; when nothing runs the clock in
  // the page head is the only thing left to keep fresh.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), ticking ? 1000 : 30000);
    return () => clearInterval(id);
  }, [ticking]);

  useEffect(() => onAnyEvent((key, ev) => {
    if (!ev.chat_id) return;
    const k = `${key}/${ev.chat_id}`;
    const d: any = ev.data || {};
    const ts = ev.ts || Date.now() / 1000;
    setLive((m) => {
      const cur = m[k] ?? EMPTY_LIVE;
      switch (ev.event) {
        case 'turn.started':
          return { ...m, [k]: { ...EMPTY_LIVE, since: ts } };
        case 'tool.use':
          return { ...m, [k]: { ...cur, tool: d.tool ?? null, detail: toolSummary(d.tool ?? '', d.input), done: false } };
        case 'tool.result':
          return cur.tool ? { ...m, [k]: { ...cur, done: true } } : m;
        case 'approval.request':
          return { ...m, [k]: { ...cur, approval: `${d.tool ?? ''} ${toolSummary(d.tool ?? '', d.input)}`.trim() } };
        case 'approval.resolved':
          return { ...m, [k]: { ...cur, approval: null } };
        case 'turn.done':
        case 'turn.error': {
          if (!(k in m)) return m;
          const next = { ...m };
          delete next[k];
          return next;
        }
        default:
          return m;
      }
    });
  }), []);

  const doRefresh = async () => {
    setBusy(true);
    try { await Promise.all(order.map((k) => fleet.refresh(k))); }
    finally { setBusy(false); }
  };

  const awaiting = running.filter((r) => r.chat.status === 'awaiting_approval').length;
  const openCost = running.reduce((n, r) => n + (Number(r.chat.total_cost_usd) || 0), 0);
  const onlineCount = order.filter((k) => hosts[k]?.status === 'online').length;
  const anyOnline = onlineCount > 0;
  const blocks = useMemo(() => limitBlocks(hosts, order, now / 1000), [hosts, order, now]);
  const stamp = new Date(now);

  const stopTurn = (hostKey: string, chatId: string) => {
    setStopError(null);
    interrupt(hostKey, chatId).catch((e: any) => {
      setStopError(e?.message || t('chatPaneThatDidNotReach'));
    });
  };

  if (!order.length) {
    return (
      <EmptyState
        title={t('machinesNoComputerIsPaired')}
        body={t('fleetThisPageIsThe')}
        foot={t('fleetNothingIsRunningNo')}
      />
    );
  }

  return (
    <>
      <SectionHeader
        kind="page" title={t('shellSessionsAndPlanLimits')}
        note={t('fleetOfAnswering', { onlineCount, length: order.length })}
        right={`${stamp.toLocaleDateString(uiLocale(), { day: 'numeric', month: 'short' })} `
          + stamp.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' })}
      >
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
          <Button small face="outline" label={busy ? t('fleetReading') : t('fleetRefresh')}
            disabled={busy} onClick={doRefresh} />
          <Button small icon={P.plus} label={t('newChat')} onClick={onNewChat} />
        </span>
      </SectionHeader>

      <Table
        columns={COMPUTERS}
        rows={order.filter((k) => hosts[k]).map((k) => {
          const slot = hosts[k];
          const conn = connOf(slot);
          const info = slot.info;
          const known = slot.chats.filter((c) => !c.archived).length;
          return {
            key: k,
            tone: conn.tone,
            wash: slot.status === 'unauthorized',
            cells: [
              <Well icon={P.cpu} />,
              <NameCell
                mark title={info?.name || slot.cfg.name}
                note={info
                  ? `${info.os}${info.os_version ? ` ${info.os_version}` : ''} · daemon ${info.daemon_version}`
                    + (!slot.cfg.via && isLocal(slot.cfg.host) ? t('fleetThisComputer') : '')
                  : t('fleetNoDaemonInformation')}
              />,
              <>
                {slot.status === 'connecting'
                  ? <AgentOrb state={ORB_CONNECTING} label={conn.says} />
                  : <StatusDot state={conn.state} hollow={slot.status !== 'online'} />}
                <Cell text={conn.says} tone={conn.tone} />
              </>,
              <Cell
                text={info && slot.status === 'online' ? uptime(info.uptime_s)
                  : slot.lastOnline ? t('fleetSeen', { ago: ago(slot.lastOnline / 1000) }) : t('fleetNeverReached')}
                tone={slot.status === 'online' ? undefined : 'ink3'}
              />,
              <Cell
                text={info && slot.status === 'online'
                  ? t('fleetSessionsDevices', { v1: info.active_sessions, v2: info.connected_devices })
                  : t('fleetChatsLastKnown', { known })}
                tone={slot.status === 'online' ? undefined : 'ink3'}
              />,
              <Cell
                text={info?.versions
                  ? t('fleetToolVersions', {
                    v1: info.versions.claude ?? 'absent', v2: info.versions.codex ?? 'absent', v3: info.versions.gemini ?? 'absent',
                  })
                  : t('machineNotReported')}
                tone={info?.versions ? undefined : 'ink3'}
              />,
              <Cell text={maskHost(hostAddr(slot.cfg).host)} tone="ink3" />,
            ],
          };
        })}
      />

      <SectionHeader
        title={t('fleetRunningNow')} count={running.length}
        note={awaiting ? t('fleetWaitingForYou', { awaiting }) : undefined}
        right={running.length ? t('fleetAcrossTheOpenChats', { cost: cost(openCost) }) : undefined}
        tone={awaiting ? 'amber' : undefined}
      >
        {!!onlineRunning.length && (
          <span style={{ marginLeft: 'auto' }}>
            <Button
              small face="outline" label={t('fleetStopEveryOne')}
              onClick={() => {
                setStopError(null);
                for (const r of onlineRunning) {
                  interrupt(r.hostKey, r.chat.id).catch((e: any) => {
                    setStopError(e?.message || t('chatPaneThatDidNotReach'));
                  });
                }
              }}
            />
          </span>
        )}
      </SectionHeader>

      {!!stopError && <Note tone="red" icon={P.warn} title={stopError} />}

      <Table
        columns={SESSIONS}
        rows={running.map((r) => sessionRow(
          r, live[`${r.hostKey}/${r.chat.id}`] ?? EMPTY_LIVE, now,
          hosts[r.hostKey]?.status === 'online',
          () => onOpenChat(r.hostKey, r.chat.id),
          () => stopTurn(r.hostKey, r.chat.id),
        ))}
        empty={anyOnline
          ? t('fleetNothingIsRunningAnywhere')
            + t('fleetAllowedToDoSomething')
          : t('fleetNoComputerIsAnswering')}
      />

      <SectionHeader title={t('machinesPlanLimits')} count={blocks.length} note={t('fleetAsTheToolsReport')} />

      {blocks.length ? blocks.map((b) => (
        <Card key={b.key}>
          <SectionHeader title={b.label} note={b.label === b.id ? undefined : b.id} right={b.host} />
          {b.windows.map((w) => {
            const u = Math.max(0, Math.min(1, w.utilization ?? 0));
            return (
              <Slider
                key={w.window} value={u} format={pct}
                label={
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                    {windowName(w.window)}
                    {w.status === 'rejected' && <Tag label={t('fieldsUsedUp')} tone="red" />}
                    {w.status === 'allowed_warning' && <Tag label={t('fleetWarning')} tone="amber" />}
                    {!!w.overage_status && <Tag label={t('fleetOverage', { v1: w.overage_status })} />}
                  </span>
                }
                note={
                  <span style={{ color: limitTone(u) === 'run' ? T.ink3 : undefined }}>
                    {w.resets_at ? t('fleetResets', { until: until(w.resets_at) }) : t('fleetNoResetTimeReported')}
                  </span>
                }
              />
            );
          })}
        </Card>
      )) : (
        <Card>
          <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>
            {t('fleetNoToolHasReported')}
          </div>
        </Card>
      )}

      <SectionHeader
        title={t('fleetLiveEvents')} count={activity.length || undefined}
        note={anyOnline ? t('fleetTheStreamIsOpen') : t('fleetTheStreamIsClosed')}
        tone={anyOnline ? 'run' : 'ink3'}
      />

      <Card inset={false} style={{ maxHeight: 340, overflowY: 'auto' }}>
        {activity.length ? activity.slice(0, 40).map((a, i) => (
          <Row
            key={a.id} first={i === 0}
            lead={<Cell text={clock(a.ts)} tone="ink3" style={{ width: 58, flex: 'none' }} />}
            title={<Cell text={a.event} tone={EVENT_TONE[a.event] ?? 'ink3'} style={{ width: 130 }} />}
            note={order.length > 1 ? `${a.hostName} · ${a.text}` : a.text}
            onClick={a.chatId ? () => onOpenChat(a.hostKey, a.chatId!) : undefined}
            style={{ padding: '7px 18px' }}
          />
        )) : (
          <div style={{ padding: '14px 18px' }}>
            <Quoted>{t('fleetNoEventsYetRows')}</Quoted>
          </div>
        )}
      </Card>

      <div style={{ ...mono, display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, color: T.ink3 }}>
        {busy ? <Spinner size={12} color={T.ink3} /> : <Icon path={IC.refresh} size={12} color={T.ink3} />}
        {t('fleetEveryFigureHereWas')}
      </div>
    </>
  );
}
