// The roster: a computer's resident agents above its chat list, each drawn as
// a character whose pose says what it is doing (docs/RESIDENTS.md).
//
// The pictures are the daemon's (`agent.looks`, docs/AGENT-ART.md): by
// default Skola Labs' Evren students (not under this repository's licence; see
// NOTICE.md), with the computer's own pack over them. Every one is on the same
// 96×128 frame and drawn at half or full size so the pixels stay even. A posed
// look has a picture per state: facing you at rest, writing from the front
// while it thinks, back turned at the desk while a routine runs, walking
// towards you with news. A look in one picture shows its state as a small hop
// while it works and the mark beside it.
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { C, R } from '../lib/theme';
import { Icon, P } from '../ui/kit';
import { Modal } from './Modal';
import { useFleet } from '../lib/fleet';
import { modelEfforts } from '../lib/model-settings';
import { agentArt } from '../lib/actions';
import type { AgentLook, Presence, PresenceState, Provider, ProviderCatalog, Resident, Routine, RoutineRun } from '../lib/protocol';
import { aboutOf, locale as uiLocale, t as tl } from '../lib/i18n';

const NO_LOOKS: AgentLook[] = [];

/** The pose a state is drawn in, where a look has one for it. */
export function poseFor(state: PresenceState): string {
  return state === 'thinking' ? 'front' : state === 'working' ? 'back' : state === 'news' ? 'walk-front' : 'face';
}

/** Every look a computer's agents can be drawn as, in the order a new one is given one. */
function useLooks(hostKey: string): AgentLook[] {
  return useFleet((s) => s.hosts[hostKey]?.looks?.looks) ?? NO_LOOKS;
}

/** A character's look; one the computer no longer has is drawn as the first. */
function lookOf(looks: AgentLook[], character: string | null | undefined): AgentLook | undefined {
  return looks.find((l) => l.id === character) ?? looks[0];
}

/** A picture of a look, fetched from the computer by name and kept by the
 *  list's version (`agentArt`); '' until it is here. */
function useArt(hostKey: string, name: string | undefined): string {
  const version = useFleet((s) => s.hosts[hostKey]?.looks?.version);
  const [url, setUrl] = useState('');
  useEffect(() => {
    if (!name || !version) { setUrl(''); return; }
    let live = true;
    agentArt(hostKey, name, version).then((u) => { if (live) setUrl(u); }, () => { if (live) setUrl(''); });
    return () => { live = false; };
  }, [hostKey, name, version]);
  return url;
}

const SAYS: Record<PresenceState, string> = {
  get paused() { return tl('overviewPaused'); },
  get needs_you() { return tl('overviewNeedsYou'); },
  get thinking() { return tl('rosterThinking'); },
  get working() { return tl('rosterWorking'); },
  get failed() { return tl('rosterSomethingDidNotRun'); },
  get news() { return tl('rosterHasNewsForYou'); },
  get resting() { return tl('rosterQuietHours'); },
  get idle() { return tl('rosterFree'); },
};

/** Worst news first: the order the roster stands in. */
const RANK: Record<PresenceState, number> = {
  needs_you: 0, failed: 1, news: 2, thinking: 3, working: 3, idle: 4, resting: 5, paused: 6,
};

// The motion (dv-agent-hop, dv-agent-pop) is in styles/divan-components.css.

/** The mark beside a figure: the same language as the chat list's lights. */
function Mark({ state, ring }: { state: PresenceState; ring: string }) {
  const base = { position: 'absolute' as const, top: 0, right: -2, border: `2px solid ${ring}` };
  if (state === 'news' || state === 'failed') {
    return <span style={{ ...base, width: 8, height: 8, borderRadius: 6, background: state === 'news' ? C.ok : C.danger }} />;
  }
  const glyph = state === 'needs_you' ? '?' : state === 'resting' ? 'z' : state === 'thinking' ? '…' : null;
  if (!glyph) return null;
  const warn = state === 'needs_you';
  return (
    <span className="dv-agent-moves" style={{
      ...base, minWidth: 15, height: 15, borderRadius: 8, padding: '0 3px', boxSizing: 'border-box',
      background: warn ? C.warn : C.surface3, color: warn ? C.onWarn : C.text2,
      fontSize: 10, fontWeight: 600, lineHeight: '11px', textAlign: 'center',
      animation: warn ? 'dv-agent-pop 0.9s ease-in-out 2' : undefined,
    }}>{glyph}</span>
  );
}

/** The face alone, for a line in a list: the look's head, with the same mark beside it. */
export function AgentFace({ hostKey, r, state, size = 22 }: {
  hostKey: string; r: Pick<Resident, 'character'>; state: PresenceState; size?: number;
}) {
  const src = useArt(hostKey, lookOf(useLooks(hostKey), r.character)?.head);
  return (
    <div style={{ position: 'relative', width: size, height: size, flexShrink: 0 }}>
      <img src={src || undefined} alt="" aria-hidden="true" width={size} height={size}
        className="dv-agent-moves"
        style={{
          display: 'block', borderRadius: 6, background: C.surface2, imageRendering: 'pixelated',
          animation: state === 'working' || state === 'thinking' ? 'dv-agent-hop 0.8s steps(2) infinite' : undefined,
          filter: state === 'paused' ? 'grayscale(1) brightness(0.8)' : undefined,
        }} />
    </div>
  );
}

/** What a line says on its right: a word while it works or waits, a light for news. */
function StateTag({ state }: { state: PresenceState }) {
  if (state === 'news' || state === 'failed') {
    return <span aria-hidden="true" style={{ width: 7, height: 7, borderRadius: 4, flexShrink: 0, marginRight: 6,
                                              background: state === 'news' ? C.ok : C.danger }} />;
  }
  const word = { needs_you: tl('rosterNeedsYou'), working: tl('rosterTagWorking'), thinking: tl('rosterTagThinking'),
                 resting: tl('rosterTagQuiet'), paused: tl('rosterTagPaused') }[state as string];
  if (!word) return null;
  return <span style={{ fontSize: 11.5, flexShrink: 0, marginRight: 4, color: state === 'needs_you' ? C.warn : C.mute,
                        fontWeight: state === 'needs_you' ? 600 : 400 }}>{word}</span>;
}

/** A character at half (64) or full (128) height, moving the way its state does. */
export function AgentFigure({ hostKey, r, height = 64, state, ring = C.surface }: {
  hostKey: string; r: Pick<Resident, 'character'>; height?: 64 | 128 | 32; state: PresenceState; ring?: string;
}) {
  const width = (height * 3) / 4;
  const look = lookOf(useLooks(hostKey), r.character);
  const plain = !look?.posed;
  const src = useArt(hostKey, look && (look.poses[poseFor(state)] ?? look.poses.face));
  return (
    <div style={{ position: 'relative', width, height, flexShrink: 0 }}>
      <img
        src={src || undefined} alt="" aria-hidden="true" width={width} height={height}
        className="dv-agent-moves"
        style={{
          display: 'block', imageRendering: 'pixelated',
          animation: state === 'working' ? 'dv-agent-hop 0.8s steps(2) infinite' : undefined,
          filter: state === 'paused' ? 'grayscale(1) brightness(0.8)' : undefined,
        }}
      />
      <Mark state={state === 'thinking' && !plain ? 'idle' : state} ring={ring} />
    </div>
  );
}

function stateOf(r: Resident): PresenceState {
  return (r.presence?.state ?? 'idle') as PresenceState;
}

function lineOf(r: Resident): string {
  const p: Presence | undefined = r.presence;
  const st = stateOf(r);
  if (st === 'thinking') return p?.step || SAYS.thinking;
  if (st === 'working' && p?.detail) return p.step ? `${p.detail} · ${p.step}` : `${SAYS.working}: ${p.detail}`;
  if ((st === 'needs_you' || st === 'failed') && p?.detail) return `${SAYS[st]}: ${p.detail}`;
  if (st === 'news' && r.last) return tl('rosterNewLine', { last: r.last });
  if (st === 'idle' && r.last) return r.last;
  return SAYS[st];
}

function lineColour(st: PresenceState): string {
  return st === 'needs_you' ? C.warn : st === 'failed' ? C.danger : C.mute;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** How soon a failed `resident.list` is retried, and how often an online roster
 *  refreshes quietly on its own so one missed read never leaves it empty for good. */
export const ROSTER_RETRY_MS = 2000;
export const ROSTER_POLL_MS = 30_000;

/** The chat an agent opens on: its home, asked of the computer every time.
 *  The id the roster holds may name a chat that has been deleted since, and
 *  `resident.home` answers with the chat that is there, opening a new one
 *  where it is gone. When the computer cannot be asked, the held id is used
 *  only if that chat is still in the list. */
async function homeOf(call: (key: string, type: string, data?: Record<string, any>) => Promise<any>,
                      hostKey: string, r: Resident, chats: readonly { id: string }[]): Promise<string | null> {
  try {
    return (await call(hostKey, 'resident.home', { agent_id: r.agent_id }))?.chat_id ?? null;
  } catch {
    return r.home_chat_id && chats.some((c) => c.id === r.home_chat_id) ? r.home_chat_id : null;
  }
}

function useRosterRefresh(keys: readonly (string | null | undefined)[]): void {
  const hosts = useFleet((s) => s.hosts);
  const refreshResidents = useFleet((s) => s.refreshResidents);
  const signature = keys
    .filter((k): k is string => !!k && hosts[k]?.status === 'online')
    .map((k) => `${k}:${hosts[k]?.residentsError ? (hosts[k]?.residentsFailedAt ?? 1) : 0}`)
    .join(',');

  useEffect(() => {
    if (!signature || !refreshResidents) return;
    const active = keys.filter((k): k is string => !!k && useFleet.getState().hosts[k]?.status === 'online');
    if (!active.length) return;
    const ask = (onlyFailed: boolean) => {
      if (typeof document !== 'undefined' && document.hidden) return;
      for (const k of active) {
        const slot = useFleet.getState().hosts[k];
        if (slot?.status !== 'online') continue;
        if (!onlyFailed || slot.residentsError) void refreshResidents(k);
      }
    };
    const timers: ReturnType<typeof setTimeout>[] = [];
    const failed = active.filter((k) => !!useFleet.getState().hosts[k]?.residentsError);
    if (failed.length) {
      const oldest = Math.min(...failed.map((k) => useFleet.getState().hosts[k]?.residentsFailedAt ?? Date.now()));
      const wait = Math.max(0, ROSTER_RETRY_MS - (Date.now() - oldest));
      const retry = setTimeout(() => ask(true), wait);
      (retry as any)?.unref?.();
      timers.push(retry);
    }
    const poll = setInterval(() => ask(false), ROSTER_POLL_MS);
    (poll as any)?.unref?.();
    const wake = () => { if (typeof document === 'undefined' || !document.hidden) ask(false); };
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', wake);
    if (typeof window !== 'undefined') window.addEventListener('focus', wake);
    return () => {
      for (const t of timers) clearTimeout(t);
      clearInterval(poll);
      if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', wake);
      if (typeof window !== 'undefined') window.removeEventListener('focus', wake);
    };
  }, [signature, refreshResidents]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** The roster, for one computer. Nothing at all where it is offline. */
export function Roster({ hostKey, selected, onOpen }: {
  hostKey: string | null;
  selected: string | null;
  onOpen: (hostKey: string, chatId: string) => void;
}) {
  const slot = useFleet((s) => (hostKey ? s.hosts[hostKey] : undefined));
  const call = useFleet((s) => s.call);
  useRosterRefresh([hostKey]);
  const [sheet, setSheet] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const [shut, setShut] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const residents = useMemo(() => [...(slot?.residents ?? [])].sort((a, b) =>
    RANK[stateOf(a)] - RANK[stateOf(b)] || (a.label || '').localeCompare(b.label || '')), [slot?.residents]);
  if (!hostKey || !slot || slot.status !== 'online') return null;
  const waiting = residents.filter((r) => stateOf(r) === 'needs_you').length;

  const open = async (r: Resident) => {
    const cid = await homeOf(call, hostKey, r, slot.chats);
    if (cid) onOpen(hostKey, cid);
  };

  return (
    <div style={{ padding: '0 8px 6px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 4px 4px' }}>
        <button type="button" onClick={() => setShut(!shut)} style={{
          display: 'flex', alignItems: 'center', gap: 4, background: 'none', border: 'none', padding: 0,
          cursor: 'pointer', color: C.mute, fontSize: 11, fontWeight: 600, letterSpacing: 0.6,
        }}>
          <Icon path={shut ? P.chevronRight : P.chevronDown} size={12} color={C.mute} />
          {tl('rosterAgents')}
        </button>
        <span style={{ color: C.faint, fontSize: 11 }}>{residents.length || ''}</span>
        {waiting > 0 && (
          <span title={tl('rosterYou', { plural: plural(waiting, tl('rosterAgentNeeds'), tl('rosterAgentsNeed')) })} style={{
            fontSize: 10, fontWeight: 600, color: C.onWarn, background: C.warn, borderRadius: 8, padding: '0 6px', lineHeight: '15px',
          }}>? {waiting}</span>
        )}
        <div style={{ flex: 1 }} />
        <button type="button" title={tl('rosterNewAgent')} aria-label={tl('rosterNewAgent')} onClick={() => setMaking(true)} style={{
          width: 22, height: 22, display: 'flex', alignItems: 'center', justifyContent: 'center',
          background: 'none', border: 'none', cursor: 'pointer', padding: 0,
        }}>
          <Icon path={P.plus} size={13} color={C.mute} width={2.2} />
        </button>
      </div>
      {!shut && residents.length === 0 && !slot.residentsError && (
        <button type="button" onClick={() => setMaking(true)} style={{
          width: '100%', padding: '8px', borderRadius: R.card, cursor: 'pointer', textAlign: 'left',
          background: 'transparent', border: `1px dashed ${C.borderStrong}`, color: C.mute, fontSize: 12, lineHeight: '17px',
          display: 'flex', alignItems: 'center', gap: 10,
        }}>
          <AgentFigure hostKey={hostKey} r={{ character: null }} state="idle" />
          {tl('rosterAnAgentLivesHere')}
        </button>
      )}
      {!shut && residents.map((r) => {
        // One line each, as a sidebar lists things: the face, the name, and
        // on the right a word or a light only when it is doing something or
        // has something for you. The rest is in its chat and its sheet.
        const st = stateOf(r);
        const on = !!r.home_chat_id && r.home_chat_id === selected;
        const lit = hover === r.agent_id || focused === r.agent_id;
        return (
          <div key={r.agent_id} role="button" tabIndex={0} aria-keyshortcuts="Shift+Enter"
            aria-label={tl('rosterShiftEnterForIts', { v1: r.label || r.agent_id, lineOf: lineOf(r) })}
            title={lineOf(r)}
            style={{
              display: 'flex', alignItems: 'center', gap: 9, height: 32, padding: '0 6px', borderRadius: R.btn,
              cursor: 'pointer', background: on ? C.accentTint : lit ? C.surface2 : 'transparent',
            }}
            onClick={() => void open(r)}
            onKeyDown={(e) => {
              if ((e.key === 'Enter' && e.shiftKey) || e.key === 'i') { e.preventDefault(); setSheet(r.agent_id); return; }
              if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); void open(r); }
            }}
            onMouseEnter={() => setHover(r.agent_id)}
            onMouseLeave={() => setHover(null)}
            onFocus={() => setFocused(r.agent_id)}
            onBlur={() => setFocused(null)}
          >
            <AgentFace hostKey={hostKey} r={r} state={st} />
            <span style={{ flex: 1, minWidth: 0, fontSize: 13.5, fontWeight: 500, color: C.text,
                           overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {r.label || r.agent_id}
            </span>
            {lit ? (
              <button type="button" title={tl('rosterAbout', { v1: r.label || tl('rosterThisAgent') })} aria-label={tl('rosterAboutThisAgent')}
                onClick={(e) => { e.stopPropagation(); setSheet(r.agent_id); }} style={{
                  width: 22, height: 22, display: 'flex', alignItems: 'center', justifyContent: 'center',
                  background: 'none', border: 'none', cursor: 'pointer', padding: 0, borderRadius: R.btn, flexShrink: 0,
                }}>
                <Icon path={P.more} size={15} color={C.mute} width={2.4} />
              </button>
            ) : <StateTag state={st} />}
          </div>
        );
      })}
      {sheet && <AgentSheet hostKey={hostKey} agentId={sheet} onClose={() => setSheet(null)}
        onOpenChat={(r) => { setSheet(null); void open(r); }}
        onOpenRun={(cid) => { setSheet(null); onOpen(hostKey, cid); }} />}
      {making && <NewAgent hostKey={hostKey} onClose={() => setMaking(false)}
        onMade={(cid) => { setMaking(false); onOpen(hostKey, cid); }} />}
    </div>
  );
}

// ── shared bits ─────────────────────────────────────────────────────────────

const field = {
  width: '100%', boxSizing: 'border-box' as const, background: C.surface2, color: C.text,
  border: `1px solid ${C.border}`, borderRadius: R.input, padding: '8px 10px', fontSize: 13,
  outline: 'none', fontFamily: 'inherit',
};

function Label({ children, first }: { children: ReactNode; first?: boolean }) {
  return <div style={{ fontSize: 11, fontWeight: 600, color: C.mute, letterSpacing: 0.4, margin: `${first ? 0 : 16}px 0 6px` }}>{children}</div>;
}

const btn = (filled = false) => ({
  height: 32, padding: '0 14px', borderRadius: R.btn, cursor: 'pointer', fontSize: 13, fontWeight: 600,
  background: filled ? C.accent : C.surface2, color: filled ? C.onAccent : C.text,
  border: `1px solid ${filled ? C.accent : C.border}`, whiteSpace: 'nowrap' as const,
});

const iconBtn = {
  width: 28, height: 28, display: 'flex', alignItems: 'center', justifyContent: 'center',
  background: C.surface2, border: `1px solid ${C.border}`, borderRadius: R.btn, cursor: 'pointer', padding: 0,
} as const;

const SPEAKS: { id: Resident['proactivity']; label: string; note: string }[] = [
  { id: 'off', get label() { return tl('rosterOnlyWhenAsked'); }, get note() { return tl('rosterItsOwnChecksDo'); } },
  { id: 'low', get label() { return tl('rosterRarely'); }, get note() { return tl('rosterComesToYouOnly'); } },
  { id: 'normal', get label() { return tl('rosterSometimes'); }, get note() { return tl('rosterComesToYouWith'); } },
  { id: 'high', get label() { return tl('rosterOften'); }, get note() { return tl('rosterAlsoTellsYouWhat'); } },
];

function SpeaksUp({ value, onPick }: { value: Resident['proactivity']; onPick: (v: Resident['proactivity']) => void }) {
  return (
    <>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 6 }}>
        {SPEAKS.map((p) => (
          <button key={p.id} type="button" onClick={() => onPick(p.id)} style={{
            ...btn(value === p.id), height: 34, padding: '0 6px', fontSize: 12,
          }}>{p.label}</button>
        ))}
      </div>
      <div style={{ fontSize: 12, color: C.mute, marginTop: 6 }}>{SPEAKS.find((p) => p.id === value)?.note}</div>
    </>
  );
}

/** The model and effort its routines run on; "Default" is the tool's own. */
function RunsOn({ cat, model, effort, onPick }: {
  cat: ProviderCatalog | null | undefined; model: string | null; effort: string | null;
  onPick: (data: { model?: string; effort?: string }) => void;
}) {
  const models = cat?.models ?? [];
  const efforts = modelEfforts(cat, model ?? models[0]?.id ?? null);
  return (
    <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 6 }}>
      <select aria-label={tl('fieldsModel')} value={model ?? ''} onChange={(e) => onPick({ model: e.target.value })} style={field}>
        <option value="">{tl('rosterDefault')}</option>
        {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
        {model && !models.some((m) => m.id === model) && <option value={model}>{tl('rosterNoLongerOffered', { model })}</option>}
      </select>
      <select aria-label={tl('fieldsEffort')} value={effort ?? ''} onChange={(e) => onPick({ effort: e.target.value })}
        disabled={!efforts.length && !effort} style={field}>
        <option value="">{tl('rosterDefaultEffort')}</option>
        {efforts.map((x) => <option key={x} value={x}>{x}</option>)}
        {effort && !efforts.includes(effort) && <option value={effort}>{effort}</option>}
      </select>
    </div>
  );
}

function when(t: number | null): string {
  if (!t) return '–';
  const d = new Date(t * 1000);
  const today = new Date();
  const time = d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' });
  if (d.toDateString() === today.toDateString()) return tl('todayAt', { time });
  return `${d.toLocaleDateString(uiLocale(), { weekday: 'short', day: 'numeric', month: 'short' })} ${time}`;
}

const WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];

/** `mon` as the panel's language writes a weekday short (1 Jan 2024 was a Monday). */
function weekday(x: string): string {
  const i = WEEKDAYS.indexOf(x.toLowerCase());
  if (i < 0) return x[0].toUpperCase() + x.slice(1);
  return new Date(2024, 0, 1 + i).toLocaleDateString(uiLocale(), { weekday: 'short' });
}

/** A schedule as a person says it. */
function sayAt(schedule: string): string {
  const s = schedule.trim();
  let m = /^every\s+(\d+(?:\.\d+)?)\s*(m|min|h|d)$/i.exec(s);
  if (m) {
    const n = Number(m[1]); const u = m[2].toLowerCase();
    const unit = u === 'h' ? tl('unitHour') : u === 'd' ? tl('unitDay') : tl('unitMinute');
    return n === 1 ? tl('rosterEvery', { unit }) : tl('rosterEveryS', { n, unit });
  }
  m = /^(daily|weekdays|weekends)\s+(\d{1,2}:\d{2})$/i.exec(s);
  if (m) return tl('whenAtTime', { when: { daily: tl('rosterEveryDay'), weekdays: tl('rosterWeekdays'), weekends: tl('rosterWeekends') }[m[1].toLowerCase() as 'daily'], time: m[2] });
  m = /^at\s+(\d{4}-\d{2}-\d{2})[ t](\d{1,2}:\d{2})$/i.exec(s);
  if (m) return tl('rosterOnceAt', { v1: new Date(`${m[1]}T${m[2].padStart(5, '0')}`).toLocaleDateString(uiLocale(), { day: 'numeric', month: 'short' }), v2: m[2] });
  m = /^([a-z]{3}(?:,[a-z]{3})*)\s+(\d{1,2}:\d{2})$/i.exec(s);
  if (m) return tl('whenAtTime', { when: m[1].split(',').map(weekday).join(', '), time: m[2] });
  return s;
}

function parseQuiet(q: string | null): [string, string] | null {
  const m = /^(\d{2}:\d{2})-(\d{2}:\d{2})$/.exec(q ?? '');
  return m ? [m[1], m[2]] : null;
}

// ── the sheet ───────────────────────────────────────────────────────────────

interface Editable { label?: string; description?: string; character?: string | null; persona?: string; editable: boolean }

/** One agent: who it is, how often it speaks up, and what it does on its own. */
function AgentSheet({ hostKey, agentId, onClose, onOpenChat, onOpenRun }: {
  hostKey: string; agentId: string; onClose: () => void; onOpenChat: (r: Resident) => void;
  onOpenRun: (chatId: string) => void;
}) {
  const r = useFleet((s) => (s.hosts[hostKey]?.residents ?? []).find((x) => x.agent_id === agentId));
  const everyone = useFleet((s) => s.hosts[hostKey]?.residents);
  const usedByOthers = useMemo(() => Object.fromEntries((everyone ?? [])
    .filter((x) => x.agent_id !== agentId && x.character).map((x) => [x.character as string, x.label || ''])), [everyone, agentId]);
  const call = useFleet((s) => s.call);
  const catalog = useFleet((s) => s.hosts[hostKey]?.catalog);
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [runs, setRuns] = useState<RoutineRun[]>([]);
  const [err, setErr] = useState('');
  const [editing, setEditing] = useState<Editable | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [dropping, setDropping] = useState(false);
  const quiet = parseQuiet(r?.quiet_hours ?? null);
  const [from, setFrom] = useState(quiet?.[0] ?? '22:00');
  const [to, setTo] = useState(quiet?.[1] ?? '08:00');
  const load = async () => {
    try {
      const out = await call<{ routines: Routine[]; runs: RoutineRun[] }>(hostKey, 'routine.list', { agent_id: agentId, limit: 12 });
      setRoutines(out.routines); setRuns(out.runs);
    } catch (e: any) { setErr(e?.message ?? String(e)); }
  };
  useEffect(() => { void load(); }, [agentId, r?.routines, r?.presence?.state]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!r) return null;
  const fail = (e: any) => setErr(e?.message ?? String(e));
  const set = (data: Record<string, unknown>) =>
    call(hostKey, 'resident.set', { agent_id: agentId, ...data }).then(() => { setErr(''); load(); }).catch(fail);
  const routine = (type: string, data: Record<string, unknown>) =>
    call(hostKey, type, data).then(() => { setErr(''); return load(); }).catch(fail);
  const startEdit = async () => {
    try { setEditing(await call<Editable>(hostKey, 'agent.get', { agent_id: agentId })); } catch (e) { fail(e); }
  };
  const saveEdit = async () => {
    if (!editing) return;
    try {
      await call(hostKey, 'agent.update', { agent_id: agentId, label: editing.label, description: editing.description,
                                             character: editing.character, persona: editing.persona });
      setEditing(null);
    } catch (e) { fail(e); }
  };
  const st = stateOf(r);
  const name = r.label || r.agent_id;
  const lastReport = runs.find((x) => x.status === 'reported');

  return (
    <Modal onClose={onClose} width={580}>
      <div style={{ padding: 20, overflowY: 'auto' }}>
        <div style={{ display: 'flex', alignItems: 'flex-end', gap: 16 }}>
          <AgentFigure hostKey={hostKey} r={r} height={128} state={st} ring={C.surface} />
          <div style={{ flex: 1, minWidth: 0, paddingBottom: 4 }}>
            <div style={{ fontSize: 17, fontWeight: 600, color: C.text }}>{name}</div>
            {aboutOf(r) && <div style={{ fontSize: 13, color: C.text2, marginTop: 2 }}>{aboutOf(r)}</div>}
            <div style={{ fontSize: 12, color: lineColour(st), marginTop: 6 }}>
              {st === 'idle' || st === 'news' ? SAYS[st] : lineOf(r)}
              {lastReport ? tl('rosterLastReport', { when: when(lastReport.ended_at) }) : ''}
            </div>
            {r.last && (
              <div style={{
                fontSize: 12, color: C.mute, marginTop: 2, display: '-webkit-box', WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical', overflow: 'hidden',
              }}>{tl('rosterLastSaid', { last: r.last })}</div>
            )}
            <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
              <button type="button" onClick={() => onOpenChat(r)} style={btn(true)}>{tl('rosterOpenChat')}</button>
              {!editing && <button type="button" onClick={() => void startEdit()} style={btn()}>{tl('rosterEdit')}</button>}
            </div>
          </div>
          <button type="button" onClick={onClose} aria-label={tl('divanClose')} style={{ background: 'none', border: 'none', cursor: 'pointer', alignSelf: 'flex-start' }}>
            <Icon path={P.x} size={16} color={C.mute} />
          </button>
        </div>

        {editing && (
          <div style={{ marginTop: 16, padding: 14, border: `1px solid ${C.border}`, borderRadius: R.card }}>
            {!editing.editable ? (
              <>
                <Label first>{tl('rosterLook')}</Label>
                <CharacterGrid hostKey={hostKey} value={editing.character ?? r.character ?? ''} onPick={(c) => setEditing({ ...editing, character: c })} used={usedByOthers} size={32} />
                <Label>{tl('rosterName')}</Label>
                <input value={editing.label ?? name} onChange={(e) => setEditing({ ...editing, label: e.target.value })} style={field} />
                <div style={{ fontSize: 12, color: C.mute, marginTop: 8 }}>
                  {tl('rosterWasInstalledNotMade', { name })}
                </div>
                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 12 }}>
                  <button type="button" onClick={() => setEditing(null)} style={btn()}>{tl('cancel')}</button>
                  <button type="button" style={btn(true)} onClick={() => {
                    call(hostKey, 'agent.update', {
                      agent_id: agentId,
                      ...(editing.label && editing.label !== name ? { label: editing.label } : {}),
                      ...(editing.character && editing.character !== r.character ? { character: editing.character } : {}),
                    })
                      .then(() => setEditing(null)).catch(fail);
                  }}>{tl('save')}</button>
                </div>
              </>
            ) : (
              <>
                <Label first>{tl('rosterLook')}</Label>
                <CharacterGrid hostKey={hostKey} value={editing.character ?? r.character ?? ''} onPick={(c) => setEditing({ ...editing, character: c })} used={usedByOthers} size={32} />
                <Label>{tl('rosterName')}</Label>
                <input value={editing.label ?? ''} onChange={(e) => setEditing({ ...editing, label: e.target.value })} style={field} />
                <Label>{tl('rosterWhatItIsFor')}</Label>
                <input value={editing.description ?? ''} onChange={(e) => setEditing({ ...editing, description: e.target.value })} style={field} />
                <Label>{tl('rosterPersonality')}</Label>
                <textarea rows={4} value={editing.persona ?? ''} onChange={(e) => setEditing({ ...editing, persona: e.target.value })}
                  style={{ ...field, resize: 'vertical' }} />
                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 12 }}>
                  <button type="button" onClick={() => setEditing(null)} style={btn()}>{tl('cancel')}</button>
                  <button type="button" onClick={() => void saveEdit()} style={btn(true)}>{tl('save')}</button>
                </div>
              </>
            )}
          </div>
        )}

        <Label>{tl('rosterSpeaksUp')}</Label>
        <SpeaksUp value={r.proactivity} onPick={(v) => void set({ proactivity: v })} />

        <Label>{tl('rosterRunsOn')}</Label>
        <RunsOn cat={catalog?.[(r.provider || 'claude') as Provider]} model={r.model ?? null} effort={r.effort ?? null}
          onPick={(data) => void set(data)} />

        <Label>{tl('rosterQuietHours2')}</Label>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 13, color: C.text }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input type="checkbox" checked={!!quiet}
              onChange={(e) => void set({ quiet_hours: e.target.checked ? `${from}-${to}` : null })} />
            {tl('rosterKeepQuietFrom')}
          </label>
          <input type="time" value={from} disabled={!quiet} onChange={(e) => setFrom(e.target.value)}
            onBlur={() => quiet && void set({ quiet_hours: `${from}-${to}` })} style={{ ...field, width: 110 }} />
          {tl('rosterTo')}
          <input type="time" value={to} disabled={!quiet} onChange={(e) => setTo(e.target.value)}
            onBlur={() => quiet && void set({ quiet_hours: `${from}-${to}` })} style={{ ...field, width: 110 }} />
        </div>
        <div style={{ fontSize: 12, color: C.mute, marginTop: 6 }}>{tl('rosterNoCheckInsDuring')}</div>

        <Label>{tl('rosterRoutines')}</Label>
        {routines.length === 0 && (
          <div style={{ fontSize: 12, color: C.mute }}>
            {r.settling ? tl('rosterIsDecidingWhatTo', { name })
              : <>{tl('rosterNoneYetAskIn', { name })}</>}
          </div>
        )}
        {routines.map((x) => (
          <div key={x.id} style={{
            display: 'flex', alignItems: 'center', gap: 8, padding: '8px 10px', marginBottom: 6,
            border: `1px solid ${C.border}`, borderRadius: R.card,
          }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: x.enabled ? C.text : C.mute }}>{x.title}</div>
              <div style={{ fontSize: 12, color: C.mute }}>
                {sayAt(x.schedule)} · {!x.enabled ? tl('rosterPaused')
                  : x.held === 'quiet_hours' ? (x.next_effective ? tl('rosterNextAfterQuietHours', { when: when(x.next_effective) }) : tl('rosterHeldByQuietHours'))
                  : x.held === 'proactivity_off' ? tl('rosterHeldSpeaksUpOnly')
                  : x.held === 'paused' ? tl('rosterHeldIsPaused', { name })
                  : tl('rosterNext', { when: when(x.next_run_at) })}
                {' · '}{x.kind === 'check' ? tl('rosterSpeaksOnlyIfIt') : tl('rosterReportsEveryTime')}
                {x.created_by === 'self' ? tl('rosterItsOwnIdea') : ''}
                {x.fail_streak > 0 ? tl('rosterInARow', { plural: x.fail_streak === 1 ? tl('oneFailure') : tl('nFailures', { n: x.fail_streak }) }) : ''}
              </div>
            </div>
            {removing === x.id ? (
              <>
                <button type="button" onClick={() => setRemoving(null)} style={btn()}>{tl('rosterKeep')}</button>
                <button type="button" onClick={() => { setRemoving(null); void routine('routine.remove', { id: x.id }); }}
                  style={{ ...btn(), color: C.danger }}>{tl('remove')}</button>
              </>
            ) : (
              <>
                <button type="button" title={tl('rosterRunNow')} aria-label={tl('rosterRunNow')} onClick={() => void routine('routine.run', { id: x.id })} style={iconBtn}>
                  <Icon path={P.bolt} size={13} color={C.text} />
                </button>
                <button type="button" onClick={() => void routine('routine.update', { id: x.id, enabled: !x.enabled })}
                  style={{ ...btn(), height: 28, padding: '0 10px', fontSize: 12 }}>
                  {x.enabled ? tl('rosterPause') : tl('rosterResume')}
                </button>
                <button type="button" title={tl('remove')} aria-label={tl('remove')} onClick={() => setRemoving(x.id)} style={iconBtn}>
                  <Icon path={P.trash} size={13} color={C.danger} />
                </button>
              </>
            )}
          </div>
        ))}

        {runs.length > 0 && <Label>{tl('rosterRecentRuns')}</Label>}
        {runs.slice(0, 8).map((x) => (
          <div key={x.id} title={x.note ?? (x.chat_id ? tl('rosterOpenThisRun') : '')} role={x.chat_id ? 'button' : undefined}
            onClick={() => { if (x.chat_id) onOpenRun(x.chat_id); }}
            style={{ display: 'flex', gap: 8, fontSize: 12, color: C.mute, padding: '3px 4px', borderRadius: R.btn,
                     cursor: x.chat_id ? 'pointer' : 'default' }}
            onMouseEnter={(e) => { if (x.chat_id) e.currentTarget.style.background = C.surface2; }}
            onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; }}>
            <span style={{ width: 128, flexShrink: 0 }}>{when(x.started_at)}</span>
            <span style={{ color: C.text, flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{x.title}</span>
            <span style={{ color: x.status === 'failed' ? C.danger : x.status === 'reported' ? C.ok : C.mute }}>
              {{ quiet: tl('rosterNothingToSay'), reported: tl('runReported'), failed: tl('endedFailed'), running: tl('wordRunning'), skipped: tl('runSkipped') }[x.status]}
            </span>
          </div>
        ))}

        <div style={{ borderTop: `1px solid ${C.border}`, marginTop: 18, paddingTop: 14, display: 'flex', alignItems: 'center', gap: 12 }}>
          {dropping ? (
            <>
              <div style={{ flex: 1, fontSize: 12, color: C.text }}>{tl('rosterRemoveAndItsRoutines', { name })}</div>
              <button type="button" onClick={() => setDropping(false)} style={btn()}>{tl('rosterKeep')}</button>
              <button type="button" style={{ ...btn(), color: C.danger }} onClick={() => {
                call(hostKey, 'agent.remove_resident', { agent_id: agentId }).then(onClose).catch(fail);
              }}>{tl('remove')}</button>
            </>
          ) : (
            <button type="button" onClick={() => setDropping(true)} style={{ ...btn(), color: C.danger }}>{tl('remove')}</button>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginTop: 10 }}>
          <div style={{ flex: 1, fontSize: 12, color: C.mute }}>
            {r.paused ? tl('rosterIsPausedNoneOf', { name }) : tl('rosterStopsAllItsRoutines')}
          </div>
          <button type="button" onClick={() => void set({ paused: !r.paused })} style={btn(r.paused)}>
            {r.paused ? tl('rosterResume2', { name }) : tl('rosterPause2', { name })}
          </button>
        </div>
        {err && <div style={{ color: C.danger, fontSize: 12, marginTop: 10 }}>{err}</div>}
      </div>
    </Modal>
  );
}

// ── making one ──────────────────────────────────────────────────────────────

export function CharacterGrid({ hostKey, value, onPick, used = {}, size = 64 }: {
  hostKey: string; value: string; onPick: (c: string) => void; used?: Record<string, string>; size?: 32 | 64;
}) {
  const looks = useLooks(hostKey);
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
      {looks.map(({ id: c, label }) => (
        <button key={c} type="button" onClick={() => { if (!used[c] || c === value) onPick(c); }}
          disabled={!!used[c] && c !== value}
          aria-label={label}
          title={used[c] && c !== value ? tl('rosterAlreadyLooksLikeThis', { v1: used[c] }) : label}
          style={{
            padding: 4, borderRadius: R.card, cursor: used[c] && c !== value ? 'not-allowed' : 'pointer', position: 'relative',
            filter: used[c] && c !== value ? 'grayscale(1) brightness(0.6)' : undefined,
            background: value === c ? C.accentTint : C.surface2,
            border: `2px solid ${value === c ? C.accentRing : 'transparent'}`,
            display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2, width: (size * 3) / 4 + 12,
          }}>
          <AgentFigure hostKey={hostKey} r={{ character: c }} height={size} state="idle" />
          {size === 64 && (
            <span style={{ fontSize: 10, color: used[c] ? C.mute : C.faint, maxWidth: (size * 3) / 4 + 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {used[c] ?? ' '}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}

/** A new agent: a face, a name, what it is for, and how often it speaks up. */
function NewAgent({ hostKey, onClose, onMade }: { hostKey: string; onClose: () => void; onMade: (chatId: string) => void }) {
  const call = useFleet((s) => s.call);
  const residents = useFleet((s) => s.hosts[hostKey]?.residents ?? []);
  const projects = useFleet((s) => s.hosts[hostKey]?.projects ?? []);
  const home = useFleet((s) => s.hosts[hostKey]?.info?.default_cwd ?? '');
  const [cwd, setCwd] = useState<string>('');
  const used = useMemo(() => Object.fromEntries(residents.filter((r) => r.character)
    .map((r) => [r.character as string, r.label || ''])), [residents]);
  // Every agent looks different: start on the first look nobody has.
  const looks = useLooks(hostKey);
  const [picked, setCharacter] = useState('');
  const character = picked || looks.find((l) => !used[l.id])?.id || '';
  const [name, setName] = useState('');
  const [about, setAbout] = useState('');
  const [persona, setPersona] = useState('');
  const [personaOpen, setPersonaOpen] = useState(false);
  const [speaks, setSpeaks] = useState<Resident['proactivity']>('normal');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const make = async () => {
    setBusy(true); setErr('');
    try {
      const out = await call<{ chat_id: string }>(hostKey, 'agent.create', {
        name, label: name, description: about, character: character || undefined, prompt: persona, proactivity: speaks,
        cwd: cwd || undefined,
      });
      onMade(out.chat_id);
    } catch (e: any) { setErr(e?.message ?? String(e)); setBusy(false); }
  };
  return (
    <Modal onClose={onClose} width={720}>
      <div style={{ display: 'flex', minHeight: 0, overflow: 'hidden' }}>
        <div style={{ width: 190, flexShrink: 0, background: C.surface2, padding: 20, display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
          <div style={{ marginTop: 12 }}><AgentFigure hostKey={hostKey} r={{ character }} height={128} state="idle" ring={C.surface2} /></div>
          <div style={{ fontSize: 17, fontWeight: 600, color: name ? C.text : C.faint, marginTop: 10, textAlign: 'center', wordBreak: 'break-word' }}>
            {name || tl('rosterYourAgent')}
          </div>
          {about && <div style={{ fontSize: 12, color: C.text2, textAlign: 'center', marginTop: 4 }}>{about}</div>}
        </div>
        <div style={{ flex: 1, minWidth: 0, padding: 20, overflowY: 'auto', maxHeight: 'calc(100vh - 140px)' }}>
          <div style={{ fontSize: 17, fontWeight: 600, color: C.text }}>{tl('rosterNewAgent')}</div>
          <div style={{ fontSize: 12, color: C.mute, marginTop: 4, marginBottom: 16 }}>
            {tl('rosterItGetsAChat')}
          </div>
          <Label first>{tl('rosterLook')}</Label>
          <CharacterGrid hostKey={hostKey} value={character} onPick={setCharacter} used={used} />
          <Label>{tl('rosterName')}</Label>
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={tl('rosterGiveItAName')} style={field} />
          <Label>{tl('rosterWhatItIsFor')}</Label>
          <input value={about} onChange={(e) => setAbout(e.target.value)} placeholder={tl('rosterKeepsAnEyeOn')} style={field} />
          {personaOpen ? (
            <>
              <Label>{tl('rosterPersonality')}</Label>
              <textarea autoFocus value={persona} onChange={(e) => setPersona(e.target.value)} rows={4}
                placeholder={tl('rosterHowItTalksWhat')}
                style={{ ...field, resize: 'vertical' }} />
            </>
          ) : (
            <button type="button" onClick={() => setPersonaOpen(true)} style={{
              background: 'none', border: 'none', padding: 0, marginTop: 10, cursor: 'pointer', color: C.text2, fontSize: 12, textDecoration: 'underline',
            }}>{tl('rosterAddAPersonality')}</button>
          )}
          <Label>{tl('rosterWorksIn')}</Label>
          <select value={cwd} onChange={(e) => setCwd(e.target.value)} style={field}>
            <option value="">{home ? tl('rosterTheUsualFolder', { pop: home.split('/').pop() }) : tl('rosterTheUsualFolder2')}</option>
            {projects.map((p) => <option key={p.path} value={p.path}>{p.name}</option>)}
          </select>
          <Label>{tl('rosterSpeaksUp')}</Label>
          <SpeaksUp value={speaks} onPick={setSpeaks} />
          <div style={{ fontSize: 12, color: C.mute, marginTop: 12 }}>
            {speaks === 'off' ? tl('rosterItSetsNoRoutines')
              : tl('rosterOnceMadeItDecides')}
          </div>
          {err && <div style={{ color: C.danger, fontSize: 12, marginTop: 10 }}>{err}</div>}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 18 }}>
            <button type="button" onClick={onClose} style={btn()}>{tl('cancel')}</button>
            <button type="button" disabled={busy || !name.trim()} onClick={() => void make()} style={{
              ...btn(true), cursor: busy || !name.trim() ? 'default' : 'pointer', opacity: busy || !name.trim() ? 0.5 : 1,
            }}>{busy ? tl('rosterCreating') : tl('rosterCreateAgent')}</button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

/** Every computer's agents on the Dashboard, under the composer: who is
 *  working, who has news, who needs you — the first thing the page answers
 *  about them, in a row of characters. Nothing where there are none. */
export function AgentsStrip({ onChat }: { onChat?: (host: string, chatId: string) => void }) {
  const hosts = useFleet((s) => s.hosts);
  const order = useFleet((s) => s.order);
  const call = useFleet((s) => s.call);
  useRosterRefresh(order);
  const all = order.flatMap((k) => (hosts[k]?.status === 'online' ? hosts[k].residents ?? [] : []).map((r) => ({ k, r })))
    .sort((a, b) => RANK[stateOf(a.r)] - RANK[stateOf(b.r)]);
  if (!all.length) return null;
  const open = async (k: string, r: Resident) => {
    const cid = await homeOf(call, k, r, hosts[k]?.chats ?? []);
    if (cid) onChat?.(k, cid);
  };
  const attention = all.filter(({ r }) => ['needs_you', 'failed', 'news'].includes(stateOf(r))).length;
  return (
    <section style={{ marginTop: 32 }} aria-labelledby="agents">
      <div className="dv-sec">
        <h3 id="agents">{tl('agentsTab')}</h3>
        <span className="dv-meta">{attention ? tl('rosterForYou', { attention }) : `${all.length}`}</span>
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
        {all.map(({ k, r }) => {
          const st = stateOf(r);
          return (
            <button key={`${k}/${r.agent_id}`} type="button" onClick={() => void open(k, r)} style={{
              display: 'flex', alignItems: 'center', gap: 10, padding: '6px 14px 6px 8px', width: 280, textAlign: 'left',
              background: C.surface, border: `1px solid ${st === 'needs_you' ? C.warn : C.border}`, borderRadius: R.card, cursor: 'pointer',
            }}>
              <AgentFigure hostKey={k} r={r} state={st} />
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 14, fontWeight: 500, color: C.text }}>{r.label || r.agent_id}</div>
                <div style={{
                  fontSize: 12, color: lineColour(st), display: '-webkit-box', WebkitLineClamp: 2,
                  WebkitBoxOrient: 'vertical', overflow: 'hidden',
                }}>{lineOf(r)}</div>
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
