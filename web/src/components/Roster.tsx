// The roster: a computer's resident agents above its chat list, each drawn as
// a character whose pose says what it is doing (docs/RESIDENTS.md).
//
// The characters are Skola Labs' Evren students (web/public/agents, not under
// this repository's licence; see NOTICE.md). A path that grows — doctor,
// engineer — climbs four stages with the work its agent has done, as an Evren
// student climbs with the hours studied; the eight plain students stay as they
// are. On a growing path the pose is the state: facing you at rest, writing
// from the front while it thinks, back turned at the desk while a routine runs,
// walking towards you with news. A plain student has one pose, and its state is
// the motion and the mark beside it.
import { useEffect, useMemo, useState } from 'react';
import { C, R } from '../lib/theme';
import { Icon, P } from '../ui/kit';
import { Modal } from './Modal';
import { useFleet } from '../lib/fleet';
import type { Presence, PresenceState, Resident, Routine, RoutineRun } from '../lib/protocol';

export const CHARACTERS = ['avatar-1', 'avatar-2', 'avatar-3', 'avatar-4', 'avatar-5', 'avatar-6', 'avatar-7',
  'avatar-8', 'doctor', 'engineer'] as const;

const GROWING = new Set(['doctor', 'engineer']);

const STAGE_NAMES: Record<string, string[]> = {
  doctor: ['High-school student', 'Medical student', 'Resident doctor', 'Surgeon'],
  engineer: ['High-school student', 'Engineering student', 'Field engineer', 'Chief engineer'],
};

/** The picture for a character in a state. */
export function spriteFor(character: string | null | undefined, state: PresenceState, stage = 1): string {
  const c = character && (CHARACTERS as readonly string[]).includes(character) ? character : 'avatar-1';
  if (!GROWING.has(c)) return `/agents/${c}.png`;
  const s = Math.min(4, Math.max(1, stage || 1));
  const pose = state === 'thinking' ? 'front'
    : state === 'working' ? 'back'
    : state === 'news' ? 'walk-front'
    : 'face';
  return `/agents/${c}-${pose}-${s}.png`;
}

const SAYS: Record<PresenceState, string> = {
  paused: 'Paused',
  needs_you: 'Needs you',
  thinking: 'Thinking',
  working: 'Working',
  failed: 'Something failed',
  news: 'Has news for you',
  resting: 'Quiet hours',
  idle: 'Around',
};

function markOf(state: PresenceState): { text: string; color: string } | null {
  switch (state) {
    case 'needs_you': return { text: '!', color: C.warn };
    case 'news': return { text: '•', color: C.danger };
    case 'failed': return { text: '×', color: C.danger };
    case 'resting': return { text: 'z', color: C.mute };
    default: return null;
  }
}

const KEYFRAMES = `
@keyframes dv-agent-bob { 0%,100% { transform: translateY(0) } 50% { transform: translateY(-2px) } }
@keyframes dv-agent-sway { 0%,100% { transform: rotate(0deg) } 50% { transform: rotate(-3deg) } }
@keyframes dv-agent-pop { 0%,100% { transform: scale(1) } 50% { transform: scale(1.15) } }
`;

/** A character, sized to `size`, moving the way its state does. */
export function AgentFigure({ r, size = 40, state }: { r: Pick<Resident, 'character' | 'stage'>; size?: number; state: PresenceState }) {
  const mark = markOf(state);
  const motion = state === 'working' ? 'dv-agent-bob 1.1s ease-in-out infinite'
    : state === 'thinking' ? 'dv-agent-sway 2.4s ease-in-out infinite'
    : undefined;
  return (
    <div style={{ position: 'relative', width: size, height: size, flexShrink: 0 }}>
      <style>{KEYFRAMES}</style>
      <img
        src={spriteFor(r.character, state, r.stage)} alt="" aria-hidden="true"
        style={{
          width: size, height: size, objectFit: 'contain', imageRendering: 'pixelated',
          animation: motion, transformOrigin: '50% 90%',
          filter: state === 'paused' ? 'grayscale(1)' : state === 'resting' ? 'saturate(0.5)' : undefined,
          opacity: state === 'paused' || state === 'resting' ? 0.6 : 1,
        }}
      />
      {mark && (
        <span style={{
          position: 'absolute', top: -2, right: -4, minWidth: 15, height: 15, borderRadius: 8,
          background: mark.color, color: '#fff', fontSize: 11, fontWeight: 700, lineHeight: '15px',
          textAlign: 'center', padding: '0 3px', border: `2px solid ${C.surface}`,
          animation: state === 'needs_you' ? 'dv-agent-pop 1.4s ease-in-out infinite' : undefined,
        }}>{mark.text}</span>
      )}
    </div>
  );
}

function stateOf(r: Resident): PresenceState {
  return (r.presence?.state ?? 'idle') as PresenceState;
}

function lineOf(r: Resident): string {
  const p: Presence | undefined = r.presence;
  const st = stateOf(r);
  if (st === 'thinking' && p?.step) return p.step;
  if (st === 'working' && p?.detail) return p.step ? `${p.detail} · ${p.step}` : `${SAYS[st]}: ${p.detail}`;
  if (st === 'needs_you' && p?.detail) return `${SAYS[st]}: ${p.detail}`;
  if (st === 'idle' && r.last) return r.last;
  return SAYS[st];
}

/** The roster, for one computer. Nothing at all where it has no agents and
 *  cannot make one (an older daemon): a heading over nothing is noise. */
export function Roster({ hostKey, selected, onOpen }: {
  hostKey: string | null;
  selected: string | null;
  onOpen: (hostKey: string, chatId: string) => void;
}) {
  const slot = useFleet((s) => (hostKey ? s.hosts[hostKey] : undefined));
  const call = useFleet((s) => s.call);
  const [sheet, setSheet] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const [shut, setShut] = useState(false);
  const residents = slot?.residents ?? [];
  if (!hostKey || !slot || slot.status !== 'online') return null;

  const open = async (r: Resident) => {
    let cid = r.home_chat_id;
    if (!cid) {
      try { cid = (await call<{ chat_id: string }>(hostKey, 'resident.home', { agent_id: r.agent_id })).chat_id; }
      catch { return; }
    }
    if (cid) onOpen(hostKey, cid);
  };

  return (
    <div style={{ padding: '0 8px 6px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 4px 6px' }}>
        <button type="button" onClick={() => setShut(!shut)} style={{
          display: 'flex', alignItems: 'center', gap: 4, background: 'none', border: 'none', padding: 0,
          cursor: 'pointer', color: C.mute, fontSize: 11, fontWeight: 600, letterSpacing: 0.6,
        }}>
          <Icon path={shut ? P.chevronRight : P.chevronDown} size={12} color={C.mute} />
          AGENTS
        </button>
        <span style={{ color: C.faint, fontSize: 11 }}>{residents.length || ''}</span>
        <div style={{ flex: 1 }} />
        <button type="button" title="New agent" aria-label="New agent" onClick={() => setMaking(true)} style={{
          width: 20, height: 20, display: 'flex', alignItems: 'center', justifyContent: 'center',
          background: 'none', border: 'none', cursor: 'pointer', padding: 0,
        }}>
          <Icon path={P.plus} size={13} color={C.mute} width={2.2} />
        </button>
      </div>
      {!shut && residents.length === 0 && (
        <button type="button" onClick={() => setMaking(true)} style={{
          width: '100%', padding: '10px 8px', borderRadius: R.card, cursor: 'pointer', textAlign: 'left',
          background: 'transparent', border: `1px dashed ${C.borderStrong}`, color: C.mute, fontSize: 12,
          display: 'flex', alignItems: 'center', gap: 10,
        }}>
          <AgentFigure r={{ character: 'avatar-6', stage: 1 }} size={34} state="idle" />
          An agent lives here, works on its own and tells you when something needs you. Make one.
        </button>
      )}
      {!shut && residents.map((r) => {
        const st = stateOf(r);
        const on = !!r.home_chat_id && r.home_chat_id === selected;
        return (
          <div key={r.agent_id} style={{
            display: 'flex', alignItems: 'center', gap: 10, padding: '6px 8px', borderRadius: R.card,
            background: on ? C.surface3 : 'transparent', cursor: 'pointer',
          }}
            onClick={() => void open(r)}
            onMouseEnter={(e) => { if (!on) e.currentTarget.style.background = C.surface2; }}
            onMouseLeave={(e) => { if (!on) e.currentTarget.style.background = 'transparent'; }}
          >
            <AgentFigure r={r} size={40} state={st} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
                <span style={{ fontSize: 13, fontWeight: 600, color: C.text, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {r.label || r.agent_id}
                </span>
                {r.character && GROWING.has(r.character) && (
                  <span style={{ fontSize: 10, color: C.faint, whiteSpace: 'nowrap' }}>
                    {STAGE_NAMES[r.character][(r.stage ?? 1) - 1]}
                  </span>
                )}
              </div>
              <div style={{
                fontSize: 12, color: st === 'needs_you' ? C.warn : st === 'failed' ? C.danger : C.mute,
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
              }}>{lineOf(r)}</div>
            </div>
            <button type="button" title="About this agent" aria-label="About this agent"
              onClick={(e) => { e.stopPropagation(); setSheet(r.agent_id); }} style={{
                width: 22, height: 22, display: 'flex', alignItems: 'center', justifyContent: 'center',
                background: 'none', border: 'none', cursor: 'pointer', padding: 0, opacity: 0.7,
              }}>
              <Icon path={P.more} size={15} color={C.mute} width={2.4} />
            </button>
          </div>
        );
      })}
      {sheet && <AgentSheet hostKey={hostKey} agentId={sheet} onClose={() => setSheet(null)} />}
      {making && <NewAgent hostKey={hostKey} onClose={() => setMaking(false)}
        onMade={(cid) => { setMaking(false); onOpen(hostKey, cid); }} />}
    </div>
  );
}

const field = {
  width: '100%', boxSizing: 'border-box' as const, background: C.bg, color: C.text,
  border: `1px solid ${C.border}`, borderRadius: R.input, padding: '8px 10px', fontSize: 13,
  outline: 'none', fontFamily: 'inherit',
};

function Label({ children }: { children: React.ReactNode }) {
  return <div style={{ fontSize: 11, fontWeight: 600, color: C.mute, letterSpacing: 0.4, margin: '14px 0 6px' }}>{children}</div>;
}

const PROACTIVITY: { id: Resident['proactivity']; label: string; note: string }[] = [
  { id: 'off', label: 'Only when asked', note: 'Its checks do not run; what you scheduled still does.' },
  { id: 'low', label: 'Rarely', note: 'Speaks up only for what needs you today.' },
  { id: 'normal', label: 'Normal', note: 'Speaks up for what is new and matters.' },
  { id: 'high', label: 'Often', note: 'Also tells you what is worth knowing.' },
];

function when(t: number | null): string {
  if (!t) return '–';
  return new Date(t * 1000).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

/** One agent: who it is, how forward it is, and what it does on its own. */
function AgentSheet({ hostKey, agentId, onClose }: { hostKey: string; agentId: string; onClose: () => void }) {
  const r = useFleet((s) => s.hosts[hostKey]?.residents.find((x) => x.agent_id === agentId));
  const call = useFleet((s) => s.call);
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [runs, setRuns] = useState<RoutineRun[]>([]);
  const [quiet, setQuiet] = useState(r?.quiet_hours ?? '');
  const [err, setErr] = useState('');
  const load = async () => {
    try {
      const out = await call<{ routines: Routine[]; runs: RoutineRun[] }>(hostKey, 'routine.list', { agent_id: agentId, limit: 12 });
      setRoutines(out.routines); setRuns(out.runs);
    } catch (e: any) { setErr(e?.message ?? String(e)); }
  };
  useEffect(() => { void load(); }, [agentId, r?.routines, r?.presence?.state]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!r) return null;
  const set = (data: Record<string, unknown>) =>
    call(hostKey, 'resident.set', { agent_id: agentId, ...data }).catch((e) => setErr(e?.message ?? String(e)));
  const routine = (type: string, data: Record<string, unknown>) =>
    call(hostKey, type, data).then(load).catch((e) => setErr(e?.message ?? String(e)));
  const st = stateOf(r);

  return (
    <Modal onClose={onClose} width={560}>
      <div style={{ padding: 20, overflowY: 'auto' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
          <AgentFigure r={r} size={84} state={st} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 20, fontWeight: 700, color: C.text }}>{r.label || r.agent_id}</div>
            <div style={{ fontSize: 13, color: C.mute }}>{lineOf(r)}</div>
            {r.description && <div style={{ fontSize: 12, color: C.faint, marginTop: 4 }}>{r.description}</div>}
            {r.character && GROWING.has(r.character) && (
              <div style={{ fontSize: 11, color: C.faint, marginTop: 4 }}>
                {STAGE_NAMES[r.character][(r.stage ?? 1) - 1]} · {r.work ?? 0} things done
              </div>
            )}
          </div>
          <button type="button" onClick={onClose} aria-label="Close" style={{ background: 'none', border: 'none', cursor: 'pointer' }}>
            <Icon path={P.x} size={16} color={C.mute} />
          </button>
        </div>

        <Label>HOW FORWARD</Label>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 6 }}>
          {PROACTIVITY.map((p) => (
            <button key={p.id} type="button" title={p.note} onClick={() => void set({ proactivity: p.id })} style={{
              padding: '8px 6px', borderRadius: R.btn, cursor: 'pointer', fontSize: 12, fontWeight: 600,
              background: r.proactivity === p.id ? C.accent : C.surface2,
              color: r.proactivity === p.id ? C.onAccent : C.text, border: `1px solid ${C.border}`,
            }}>{p.label}</button>
          ))}
        </div>
        <div style={{ fontSize: 12, color: C.mute, marginTop: 6 }}>
          {PROACTIVITY.find((p) => p.id === r.proactivity)?.note}
        </div>

        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end' }}>
          <div style={{ flex: 1 }}>
            <Label>QUIET HOURS</Label>
            <input value={quiet} placeholder="22:00-08:00" onChange={(e) => setQuiet(e.target.value)}
              onBlur={() => { if ((quiet || null) !== r.quiet_hours) void set({ quiet_hours: quiet || null }); }}
              style={field} />
          </div>
          <button type="button" onClick={() => void set({ paused: !r.paused })} style={{
            height: 36, padding: '0 14px', borderRadius: R.btn, cursor: 'pointer', fontSize: 12, fontWeight: 600,
            background: r.paused ? C.accent : C.surface2, color: r.paused ? C.onAccent : C.text,
            border: `1px solid ${C.border}`,
          }}>{r.paused ? 'Resume everything' : 'Pause everything'}</button>
        </div>

        <Label>ROUTINES</Label>
        {routines.length === 0 && (
          <div style={{ fontSize: 12, color: C.mute }}>
            None yet. Ask it in its chat: “every morning at 8, tell me what is new”.
          </div>
        )}
        {routines.map((x) => (
          <div key={x.id} style={{
            display: 'flex', alignItems: 'center', gap: 10, padding: '8px 10px', marginBottom: 6,
            border: `1px solid ${C.border}`, borderRadius: R.card, opacity: x.enabled ? 1 : 0.55,
          }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: C.text }}>{x.title}</div>
              <div style={{ fontSize: 11, color: C.mute }}>
                {x.schedule} · {x.kind === 'check' ? 'speaks only if needed' : 'always reports'}
                {x.enabled ? ` · next ${when(x.next_run_at)}` : ' · paused'}
                {x.last_status ? ` · last ${x.last_status}` : ''}
              </div>
            </div>
            <button type="button" title="Run now" onClick={() => void routine('routine.run', { id: x.id })} style={iconBtn}>
              <Icon path={P.play} size={13} color={C.text} />
            </button>
            <button type="button" title={x.enabled ? 'Pause' : 'Resume'}
              onClick={() => void routine('routine.update', { id: x.id, enabled: !x.enabled })} style={iconBtn}>
              <Icon path={x.enabled ? P.stop : P.undo} size={13} color={C.text} />
            </button>
            <button type="button" title="Remove" onClick={() => void routine('routine.remove', { id: x.id })} style={iconBtn}>
              <Icon path={P.trash} size={13} color={C.danger} />
            </button>
          </div>
        ))}

        {runs.length > 0 && <Label>LATELY</Label>}
        {runs.slice(0, 8).map((x) => (
          <div key={x.id} style={{ display: 'flex', gap: 8, fontSize: 12, color: C.mute, padding: '2px 0' }}>
            <span style={{ width: 92, flexShrink: 0 }}>{when(x.started_at)}</span>
            <span style={{ color: C.text, flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{x.title}</span>
            <span style={{ color: x.status === 'failed' ? C.danger : x.status === 'reported' ? C.ok : C.mute }}>
              {x.status === 'quiet' ? 'nothing to say' : x.status}
            </span>
          </div>
        ))}
        {err && <div style={{ color: C.danger, fontSize: 12, marginTop: 10 }}>{err}</div>}
      </div>
    </Modal>
  );
}

const iconBtn = {
  width: 28, height: 28, display: 'flex', alignItems: 'center', justifyContent: 'center',
  background: C.surface2, border: `1px solid ${C.border}`, borderRadius: R.btn, cursor: 'pointer', padding: 0,
} as const;

/** A new agent: a name, a face, a character, and how forward it is. */
function NewAgent({ hostKey, onClose, onMade }: { hostKey: string; onClose: () => void; onMade: (chatId: string) => void }) {
  const call = useFleet((s) => s.call);
  const taken = useFleet((s) => new Set((s.hosts[hostKey]?.residents ?? []).map((r) => r.character).filter(Boolean)));
  const firstFree = useMemo(() => CHARACTERS.find((c) => !taken.has(c)) ?? 'avatar-1', []); // eslint-disable-line react-hooks/exhaustive-deps
  const [name, setName] = useState('');
  const [character, setCharacter] = useState<string>(firstFree);
  const [about, setAbout] = useState('');
  const [persona, setPersona] = useState('');
  const [proactivity, setProactivity] = useState<Resident['proactivity']>('normal');
  const [brief, setBrief] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const make = async () => {
    setBusy(true); setErr('');
    try {
      const out = await call<{ chat_id: string }>(hostKey, 'agent.create', {
        name, label: name, description: about, character, prompt: persona, proactivity,
        brief: brief && proactivity !== 'off',
      });
      onMade(out.chat_id);
    } catch (e: any) { setErr(e?.message ?? String(e)); setBusy(false); }
  };
  return (
    <Modal onClose={onClose} width={600}>
      <div style={{ padding: 20, overflowY: 'auto' }}>
        <div style={{ fontSize: 18, fontWeight: 700, color: C.text }}>New agent</div>
        <div style={{ fontSize: 12, color: C.mute, marginTop: 4 }}>
          It gets a chat of its own that never resets, and can work on a schedule and come to you when something needs you.
        </div>

        <Label>WHO</Label>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 8 }}>
          {CHARACTERS.map((c) => (
            <button key={c} type="button" onClick={() => setCharacter(c)} title={GROWING.has(c) ? `${STAGE_NAMES[c][0]} who grows into a ${STAGE_NAMES[c][3].toLowerCase()} as it works` : ''}
              style={{
                padding: 6, borderRadius: R.card, cursor: 'pointer', position: 'relative',
                background: character === c ? C.surface3 : C.surface2,
                border: `2px solid ${character === c ? C.accentRing : 'transparent'}`,
                display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2,
              }}>
              <AgentFigure r={{ character: c, stage: 1 }} size={56} state="idle" />
              {GROWING.has(c) && <span style={{ fontSize: 10, color: C.mute }}>grows</span>}
            </button>
          ))}
        </div>

        <Label>NAME</Label>
        <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Defne" style={field} />
        <Label>WHAT IT IS FOR</Label>
        <input value={about} onChange={(e) => setAbout(e.target.value)} placeholder="Keeps an eye on my mail and my day" style={field} />
        <Label>CHARACTER</Label>
        <textarea value={persona} onChange={(e) => setPersona(e.target.value)} rows={4}
          placeholder="How it talks, what it cares about, what it must never do. Plain words are fine."
          style={{ ...field, resize: 'vertical' }} />

        <Label>HOW FORWARD</Label>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 6 }}>
          {PROACTIVITY.map((p) => (
            <button key={p.id} type="button" title={p.note} onClick={() => setProactivity(p.id)} style={{
              padding: '8px 6px', borderRadius: R.btn, cursor: 'pointer', fontSize: 12, fontWeight: 600,
              background: proactivity === p.id ? C.accent : C.surface2,
              color: proactivity === p.id ? C.onAccent : C.text, border: `1px solid ${C.border}`,
            }}>{p.label}</button>
          ))}
        </div>

        {proactivity !== 'off' && (
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 14, fontSize: 13, color: C.text, cursor: 'pointer' }}>
            <input type="checkbox" checked={brief} onChange={(e) => setBrief(e.target.checked)} />
            Every morning at 8, tell me what is worth knowing today
          </label>
        )}

        {err && <div style={{ color: C.danger, fontSize: 12, marginTop: 10 }}>{err}</div>}
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 18 }}>
          <button type="button" onClick={onClose} style={{ ...iconBtn, width: 'auto', padding: '0 14px', height: 34, fontSize: 13, color: C.text }}>Cancel</button>
          <button type="button" disabled={busy || !name.trim()} onClick={() => void make()} style={{
            height: 34, padding: '0 16px', borderRadius: R.btn, cursor: busy || !name.trim() ? 'default' : 'pointer',
            background: C.accent, color: C.onAccent, border: 'none', fontSize: 13, fontWeight: 600,
            opacity: busy || !name.trim() ? 0.5 : 1,
          }}>{busy ? 'Making…' : 'Make the agent'}</button>
        </div>
      </div>
    </Modal>
  );
}
