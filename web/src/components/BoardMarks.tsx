/** The small marks of the company board, drawn the same on a card, in a list
 *  row, in a menu and in a chip: what state an item is in, how urgent it is and
 *  who has it. Which mark an item gets is `lib/board.ts`'s; the colours are
 *  `lib/theme.ts`'s and nothing else's. */
import { AGENT, NOBODY, bars, iconName, initial, needsSomebody, priorityName, type StateIcon } from '../lib/board';
import { t } from '../lib/i18n';
import { kindName } from '../lib/plan';
import type { BoardItem, BoardKind, BoardPriority } from '../lib/protocol';
import { T, outline } from '../lib/theme';
import { ExecutorBadge } from '../ui/divan';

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

export function KindGlyph({ kind, size = 14 }: { kind: BoardKind; size?: number }) {
  return (
    <span aria-hidden="true" style={{ display: 'flex', flex: 'none', color: kind === 'bug' ? T.red : T.ink2 }}>
      <Line path={KIND_LINE[kind]} size={size} width={1.4} />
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

/** Half a pie for what is being worked on, three quarters for what is being
 *  checked; a full disc with a tick or a cross for what is over. */
const HALF = 'M8 4.5A3.5 3.5 0 0 1 8 11.5z';
const MOST = 'M8 8V4.5A3.5 3.5 0 1 1 4.5 8z';
const GLYPH: Record<StateIcon, { ring: string; dash?: string; pie?: string; over?: string }> = {
  backlog: { ring: T.ink3, dash: '2 1.8' },
  queued: { ring: T.ink2 },
  progress: { ring: T.run, pie: HALF },
  review: { ring: T.run, pie: MOST },
  asking: { ring: T.amber, pie: HALF },
  stuck: { ring: T.red, pie: HALF },
  done: { ring: T.ink3, over: 'M5.6 8.2l1.6 1.6 3.2-3.4' },
  cancelled: { ring: T.ink3, over: 'M6.1 6.1l3.8 3.8M9.9 6.1l-3.8 3.8' },
};

export function StateGlyph({ icon, size = 14 }: { icon: StateIcon; size?: number }) {
  const g = GLYPH[icon];
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" aria-hidden="true" style={{ flex: 'none' }}>
      <circle cx="8" cy="8" r="5.5" strokeWidth="1.4"
        style={{ fill: g.over ? g.ring : 'none', stroke: g.ring, strokeDasharray: g.dash }} />
      {!!g.pie && <path d={g.pie} style={{ fill: g.ring }} />}
      {!!g.over && <path d={g.over} fill="none" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" style={{ stroke: T.s1 }} />}
    </svg>
  );
}

/** Three bars, as many lit as it is urgent; the most urgent is a mark of its
 *  own, since three lit bars is already High. */
export function PriorityGlyph({ priority, size = 12 }: { priority: BoardPriority; size?: number }) {
  const lit = bars(priority);
  return (
    <svg width={size} height={size} viewBox="0 0 12 12" aria-hidden="true" style={{ flex: 'none' }}>
      {priority === 'urgent' ? (
        <>
          <rect x="0.5" y="0.5" width="11" height="11" rx="3" style={{ fill: T.ink2 }} />
          <path d="M6 3v3.4M6 8.8v.1" fill="none" strokeWidth="1.6" strokeLinecap="round" style={{ stroke: T.s1 }} />
        </>
      ) : [7, 4, 1].map((y, i) => (
        <rect key={y} x={1 + i * 3.8} y={y} width="2.4" height={11 - y} rx="1" style={{ fill: i < lit ? T.ink2 : T.line2 }} />
      ))}
    </svg>
  );
}

/** A state or a priority in its circle, as a list row has it. */
export function Disc({ label, size, children }: { label: string; size: number; children: React.ReactNode }) {
  return (
    <span role="img" aria-label={label} title={label} className="dv-cb-disc"
      style={{ width: size, height: size }}>{children}</span>
  );
}

export const StateDisc = ({ icon, size, why }: { icon: StateIcon; size: number; why?: string }) => (
  <Disc label={why || iconName(icon)} size={size}><StateGlyph icon={icon} size={size > 24 ? 14 : 13} /></Disc>
);

/** The same marks with nothing round them, as a card's foot has them: the
 *  glyph alone, which says what it is under the pointer. */
function Mark({ label, children }: { label: string; children: React.ReactNode }) {
  return <span role="img" aria-label={label} title={label} className="dv-cb-mark">{children}</span>;
}

export const StateMark = ({ icon, why }: { icon: StateIcon; why?: string }) => (
  <Mark label={why || iconName(icon)}><StateGlyph icon={icon} /></Mark>
);

export const PriorityMark = ({ priority }: { priority: BoardPriority }) => (
  <Mark label={`${t('boardPriority')}: ${priorityName(priority)}`}><PriorityGlyph priority={priority} size={13} /></Mark>
);

/** The amber dot, and who it is about: the admin, who answers and approves. */
export function Needs({ item, admin }: { item: BoardItem; admin: string }) {
  if (!needsSomebody(item)) return null;
  const says = t('boardNeeds', { name: admin });
  return <i role="img" aria-label={says} title={says} className="needs" />;
}

/** A person's letter in a circle, or the agent's mark. Nobody is drawn as
 *  nothing. */
export function Who({ who, size }: { who: BoardItem['assignee']; size: number }) {
  if (!who) return null;
  const name = who.kind === 'agent' ? t('overviewCoder') : who.name;
  return (
    <span role="img" aria-label={name} title={name} data-who={who.kind} style={{ flex: 'none', display: 'flex' }}>
      {who.kind === 'agent'
        ? <ExecutorBadge executor="coder" size={size} style={{ borderRadius: Math.round(size * 0.3) }} />
        : <Letter name={who.name} size={size} />}
    </span>
  );
}

export function Letter({ name, size }: { name: string; size: number }) {
  return (
    <span aria-hidden="true" className="dv-cb-letter"
      style={{ width: size, height: size, boxShadow: outline(T.line2) }}>{initial(name)}</span>
  );
}

/** The same, for an assignee as a filter or a chip names one. */
export function WhoMark({ value, name, size }: { value: string; name: string; size: number }) {
  if (value === NOBODY) return <span className="dv-cb-letter" style={{ width: size, height: size, boxShadow: outline(T.line2) }} />;
  if (value === AGENT) return <ExecutorBadge executor="coder" size={size} style={{ borderRadius: Math.round(size * 0.3) }} />;
  return <Letter name={name} size={size} />;
}
