/** The small marks of the company board, drawn the same on a card, in a list
 *  row, in a menu and in a chip: what state an item is in, how urgent it is and
 *  who has it. Which mark an item gets is `lib/board.ts`'s; the colours are
 *  `lib/theme.ts`'s and nothing else's. */
import { AGENT, NOBODY, agentRole, bars, iconName, initial, needsSomebody, priorityName, type StateIcon } from '../lib/board';
import { t } from '../lib/i18n';
import { kindName } from '../lib/plan';
import type { BoardItem, BoardKind, BoardPriority } from '../lib/protocol';
import { T } from '../lib/theme';

/** The strokes of the board's own controls, on a 16 pt square. */
export const LINE = {
  kanban: 'M2.5 2.5h3v11h-3zM6.5 2.5h3v7h-3zM10.5 2.5h3v9h-3z',
  list: 'M5.5 4h8M5.5 8h8M5.5 12h8M2.5 4h.01M2.5 8h.01M2.5 12h.01',
  filters: 'M2.5 4h11M4.5 8h7M6.5 12h3',
  display: 'M2.5 5h6M11.5 5h2M2.5 11h2M7.5 11h6M8.5 5a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0M4.5 11a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0',
  plus: 'M8 3v10M3 8h10',
  down: 'M4 6l4 4 4-4',
  right: 'M6 4l4 4-4 4',
  left: 'M10 4L6 8l4 4',
  check: 'M3.5 8.5l3 3 6-6.5',
  cross: 'M4.5 4.5l7 7M11.5 4.5l-7 7',
  person: 'M8 8a2.6 2.6 0 1 0 0-5.2A2.6 2.6 0 0 0 8 8zM3 13.5a5 5 0 0 1 10 0',
  link: 'M7 9a2.5 2.5 0 0 0 3.5 0l2-2a2.5 2.5 0 0 0-3.5-3.5l-.5.5M9 7a2.5 2.5 0 0 0-3.5 0l-2 2A2.5 2.5 0 0 0 7 12.5l.5-.5',
  expand: 'M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5 9 7M2.5 13.5 7 9',
  more: 'M3.5 8h.01M8 8h.01M12.5 8h.01',
  tag: 'M8.4 2.5H3a.5.5 0 0 0-.5.5v5.4l5.1 5.1a1 1 0 0 0 1.4 0l4.5-4.5a1 1 0 0 0 0-1.4zM5.4 5.4v.01',
  calendar: 'M4 3.5h8A1.5 1.5 0 0 1 13.5 5v7a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 12V5A1.5 1.5 0 0 1 4 3.5zM2.5 7h11M5.5 2v3M10.5 2v3',
  search: 'M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM13.5 13.5l-3-3',
  grip: 'M6 4h.01M10 4h.01M6 8h.01M10 8h.01M6 12h.01M10 12h.01',
  blocked: 'M8 2.5 14 13H2zM8 6.5v3M8 11.3v.01',
  flag: 'M3.5 14V2.5M3.5 3h8l-1.5 3 1.5 3h-8',
} as const;

/** What kind of card an item is, in Lucide's strokes: a bolt, a bookmark, a
 *  ticked box, a bug and a corner arrow. A bug is the one in colour. */
export const KIND_LINE: Record<BoardKind, string> = {
  epic: 'M9 1.8 3.2 9h4.3l-.6 5.2L12.8 7H8.5z',
  story: 'M4.5 2.5h7v11L8 11l-3.5 2.5z',
  task: 'M4 2.5h8A1.5 1.5 0 0 1 13.5 4v8a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 12V4A1.5 1.5 0 0 1 4 2.5zM5.6 8.1l1.7 1.7 3.2-3.4',
  bug: 'M5.5 6h5v4a2.5 2.5 0 0 1-5 0zM6.2 6a1.8 1.8 0 0 1 3.6 0M8 7.5V12M2.8 8.5h2.7M10.5 8.5h2.7M3.5 12.2l2-1M12.5 12.2l-2-1M4 4.2l1.6 1.4M12 4.2l-1.6 1.4',
  subtask: 'M3.5 3v5a2 2 0 0 0 2 2h7M10 7.5l2.5 2.5-2.5 2.5',
};

export function KindGlyph({ kind, size = 16 }: { kind: BoardKind; size?: number }) {
  return (
    <span aria-hidden="true" className="dv-cb-kind" data-kind={kind}>
      <Line path={KIND_LINE[kind]} size={size} width={1.5} />
    </span>
  );
}

/** …with its name under the pointer, as a card's foot and a row have it. */
export const KindMark = ({ kind, size }: { kind: BoardKind; size?: number }) => (
  <span role="img" aria-label={kindName(kind)} title={kindName(kind)} className="dv-cb-mark" data-kind={kind}>
    <KindGlyph kind={kind} size={size} />
  </span>
);

export function Line({ path, size = 14, width = 1.5 }: { path: string; size?: number; width?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={width}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flex: 'none' }}><path d={path} /></svg>
  );
}

/** Half a pie for what is being written, three quarters for what is being
 *  checked; a full disc with a tick or a cross for what is over. */
const HALF = 'M8 4.25a3.75 3.75 0 0 1 0 7.5z';
const MOST = 'M8 4.25a3.75 3.75 0 1 1-3.75 3.75H8z';
const GLYPH: Record<StateIcon, { ring: string; dash?: string; pie?: string; over?: string }> = {
  backlog: { ring: T.ink3, dash: '2.2 2.2' },
  queued: { ring: T.ink2 },
  progress: { ring: T.run, pie: HALF },
  review: { ring: T.run, pie: MOST },
  asking: { ring: T.amber, pie: HALF },
  stuck: { ring: T.red, pie: HALF },
  done: { ring: T.ink3, over: 'M5.3 8.2l1.8 1.8 3.5-3.8' },
  cancelled: { ring: T.ink3, over: 'M6.1 6.1l3.8 3.8M9.9 6.1l-3.8 3.8' },
};

export function StateGlyph({ icon, size = 16 }: { icon: StateIcon; size?: number }) {
  const g = GLYPH[icon];
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" aria-hidden="true" style={{ flex: 'none' }}>
      <circle cx="8" cy="8" r={g.over ? 6.5 : 5.75} strokeWidth={g.over ? 0 : 1.6}
        style={{ fill: g.over ? g.ring : 'none', stroke: g.ring, strokeDasharray: g.dash }} />
      {!!g.pie && <path d={g.pie} style={{ fill: g.ring }} />}
      {!!g.over && <path d={g.over} fill="none" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" style={{ stroke: T.s1 }} />}
    </svg>
  );
}

/** A bar that is not lit: the grey of the meta text, at a third. */
const DIM = `color-mix(in srgb, ${T.ink3} 35%, transparent)`;

/** Three bars, as many lit as it is urgent; the most urgent is a mark of its
 *  own, since three lit bars is already High. */
export function PriorityGlyph({ priority, size = 16 }: { priority: BoardPriority; size?: number }) {
  const lit = bars(priority);
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" aria-hidden="true" style={{ flex: 'none' }}>
      {priority === 'urgent' ? (
        <>
          <rect x="2" y="2" width="12" height="12" rx="3.5" style={{ fill: T.ink2 }} />
          <path d="M8 5.2v4M8 11.4v.1" fill="none" strokeWidth="1.7" strokeLinecap="round" style={{ stroke: T.s1 }} />
        </>
      ) : [[9.5, 4.5, 2], [6, 8, 6.5], [2.5, 11.5, 11]].map(([y, h, x], i) => (
        <rect key={x} x={x} y={y} width="3" height={h} rx="1" style={{ fill: i < lit ? T.ink2 : DIM }} />
      ))}
    </svg>
  );
}

/** A state or a priority as the glyph alone, which says what it is under the
 *  pointer. */
function Mark({ label, of, children }: { label: string; of: 'state' | 'priority'; children: React.ReactNode }) {
  return <span role="img" aria-label={label} title={label} className="dv-cb-mark" data-mark={of}>{children}</span>;
}

export const StateMark = ({ icon, why }: { icon: StateIcon; why?: string }) => (
  <Mark label={why || iconName(icon)} of="state"><StateGlyph icon={icon} /></Mark>
);

export const PriorityMark = ({ priority }: { priority: BoardPriority }) => (
  <Mark label={`${t('boardPriority')}: ${priorityName(priority)}`} of="priority"><PriorityGlyph priority={priority} /></Mark>
);

/** The amber dot, and who it is about: the admin, who answers and approves. */
export function Needs({ item, admin }: { item: BoardItem; admin: string }) {
  if (!needsSomebody(item)) return null;
  const says = t('boardNeeds', { name: admin });
  return <i role="img" aria-label={says} title={says} className="needs" />;
}

/** What an agent's question holds up, said on a row: to the admin, who
 *  answers, that it waits for them; to anybody else, for whom. */
export function Waiting({ item, admin, mine }: { item: BoardItem; admin: string; mine: boolean }) {
  if (!needsSomebody(item)) return null;
  return <span className="waiting"><i className="needs" aria-hidden="true" />{mine ? t('projectWaitingForYou') : t('boardWaitingFor', { name: admin })}</span>;
}

/** The Coder's `</>` and the Verifier's tick, which is how the agent is told
 *  from a person: a quiet outline, where a person is a filled disc. */
const AGENT_GLYPH = { coder: ['M5.5 4L2 8l3.5 4M10.5 4L14 8l-3.5 4', 1.8], verifier: ['M3 8.5l3.2 3.2L13 4.5', 1.9] } as const;

export function AgentMark({ role = 'coder', size = 22 }: { role?: 'coder' | 'verifier'; size?: number }) {
  const [path, width] = AGENT_GLYPH[role];
  return (
    <span aria-hidden="true" className="dv-cb-avatar" data-who="agent" style={{ width: size, height: size }}>
      <Line path={path} size={Math.round(size * 0.55)} width={width} />
    </span>
  );
}

/** A person's letter in a disc, the agent's mark in a ring, and nobody as a
 *  dashed ring. */
export function Who({ item, size = 22 }: { item: BoardItem; size?: number }) {
  const { assignee } = item;
  const role = agentRole(item);
  const name = !assignee ? t('overviewNobody') : assignee.kind === 'agent' ? t(role === 'verifier' ? 'ustabasiVerifier' : 'overviewCoder') : assignee.name;
  return (
    <span role="img" aria-label={name} title={name} data-who={assignee?.kind ?? 'nobody'} style={{ flex: 'none', display: 'flex' }}>
      {!assignee ? <span aria-hidden="true" className="dv-cb-avatar" data-who="nobody" style={{ width: size, height: size }} />
        : assignee.kind === 'agent' ? <AgentMark role={role} size={size} />
          : <Letter name={assignee.name} size={size} />}
    </span>
  );
}

export function Letter({ name, size }: { name: string; size: number }) {
  return <span aria-hidden="true" className="dv-cb-letter" style={{ width: size, height: size }}>{initial(name)}</span>;
}

/** The same, for an assignee as a filter or a chip names one. */
export function WhoMark({ value, name, size }: { value: string; name: string; size: number }) {
  if (value === NOBODY) return <span className="dv-cb-avatar" data-who="nobody" style={{ width: size, height: size }} />;
  if (value === AGENT) return <AgentMark size={size} />;
  return <Letter name={name} size={size} />;
}

/** The page's one primary button: a plus and what it makes. On a phone the
 *  word can go (the stylesheet) and the label stays its name. */
export function AddButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" className="dv-btn dv-btn--primary dv-cb-add" aria-label={label} onClick={onClick}>
      <Line path={LINE.plus} width={1.8} /><span className="lbl">{label}</span>
    </button>
  );
}
