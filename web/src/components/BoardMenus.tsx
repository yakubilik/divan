/** The three controls over the company board that move like liquid: the
 *  Kanban / List toggle, whose selected ground slides from one word to the
 *  other, and Filters and Display, whose pills grow into their own menus.
 *
 *  The liquid is liquid-gooey's, as in a chat box's + (`PlusMenu.tsx`): the
 *  surface is a blob under the control, so its colour is a theme token and the
 *  control itself is transparent. The motion is the one the owner approved in
 *  the divan-board-design gooey demo (`?demo=toggle`, `?demo=filters`).
 *
 *  Nothing under a menu moves when it opens: the pill keeps its place in the
 *  row and the menu grows in a layer laid over the page, down and to the right
 *  of the pill's own top-left corner. With reduced motion asked for, and in a
 *  document that cannot measure, the same controls switch without the liquid.
 */
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Liquid } from 'liquid-gooey';
import {
  AGENT, BOARD_STATES, COLUMN_ICON, FILTER_FIELDS, NOBODY, NO_FILTER, ORDERS, PRIORITIES, PROPERTIES, labelsOn, priorityName,
  stateName, toggled, type BoardFilter, type BoardOrder, type BoardProperty, type FilterField,
} from '../lib/board';
import { t, type Key } from '../lib/i18n';
import { KINDS, kindName } from '../lib/plan';
import type { BoardItem, BoardPerson, BoardPriority } from '../lib/protocol';
import type { BoardPrefs } from '../lib/prefs';
import { T, outline } from '../lib/theme';
import { KindGlyph, LINE, Line, PriorityGlyph, StateGlyph, WhoMark } from './BoardMarks';
import { pours } from './PlusMenu';

// ── whether it moves ────────────────────────────────────────────────────────

const REDUCED = '(prefers-reduced-motion: reduce)';

/** Whether the liquid is left out. The library lets go of its own transitions
 *  when motion is turned down, but not of the springs these two effects run on,
 *  so it is not asked to draw them at all. */
function useStill(): boolean {
  return useSyncExternalStore(
    (heard) => {
      if (!pours()) return () => {};
      const mq = window.matchMedia(REDUCED);
      mq.addEventListener('change', heard);
      return () => mq.removeEventListener('change', heard);
    },
    () => !pours() || window.matchMedia(REDUCED).matches,
    () => true,
  );
}

/** The box a control is in, read before it is painted and again whenever it
 *  changes size: a font that loads late, another language. */
function useMeasured(read: () => void, box: React.RefObject<HTMLElement | null>, deps: unknown[]): void {
  useLayoutEffect(() => {
    read();
    if (!box.current || typeof ResizeObserver !== 'function') return undefined;
    const ro = new ResizeObserver(read);
    ro.observe(box.current);
    return () => ro.disconnect();
  }, deps);
}

// ── Kanban / List ───────────────────────────────────────────────────────────

const VIEWS: { key: BoardPrefs['layout']; label: Key; icon: string }[] = [
  { key: 'kanban', label: 'boardKanban', icon: LINE.kanban }, { key: 'list', label: 'boardList', icon: LINE.list },
];

const SLIDE = { springiness: 0.5, wobble: 0.15, stretch: 0.7, trail: 0.8 };

export function ViewToggle({ value, onPick }: { value: BoardPrefs['layout']; onPick: (v: BoardPrefs['layout']) => void }) {
  const still = useStill();
  const track = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ x: number; w: number } | null>(null);
  useMeasured(() => {
    const on = track.current?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (on) setAt((was) => (was?.x === on.offsetLeft && was.w === on.offsetWidth ? was : { x: on.offsetLeft, w: on.offsetWidth }));
  }, track, [value, still]);

  // Drawn once its place is known, so it never slides in from the corner.
  const ground = at && (
    <div className="dv-cb-ground" data-still={still || undefined} style={{ transform: `translateX(${at.x}px)`, width: at.w }} />
  );
  const tabs = VIEWS.map((v) => (
    <button key={v.key} type="button" className="dv-cb-tab" aria-pressed={v.key === value} onClick={() => onPick(v.key)}>
      <Line path={v.icon} /><span className="lbl">{t(v.label)}</span>
    </button>
  ));
  return (
    <div className="dv-cb-toggle" role="group" aria-label={t('boardLayout')}>
      {still ? (
        <div ref={track} className="dv-cb-track">{ground}{tabs}</div>
      ) : (
        <Liquid ref={track} className="dv-cb-track" fill={T.s2} blur={4.5} contrast={20} shadow={outline(T.line)}>
          {!!ground && <Liquid.Item effect="move" move={SLIDE}>{ground}</Liquid.Item>}
          {tabs}
        </Liquid>
      )}
    </div>
  );
}

// ── a pill that grows into its menu ─────────────────────────────────────────

/** Mass and size share one spring and the droplet's lead is off, so the pill's
 *  top-left corner stays where it is while the liquid swells down and right. */
const GROW = {
  shape: true,
  contentBlur: 3,
  advanced: {
    evolve: {
      massStiffness: 300, massDamping: 25, sizeStiffness: 300, sizeDamping: 25,
      travel: 0, anticipation: 0, roundness: 0.75,
    },
  },
};

/** What a menu keeps clear of the window's edges. */
const EDGE = 12;

/** `children` is the menu, made anew each time it opens: it starts at its first
 *  page, over the lists as they were at that moment. */
function PillMenu({ name, label, icon, width, dot, layer, children }: {
  name: string; label: string; icon: string; width: number;
  /** Something in it is set. */
  dot?: boolean;
  /** Which of two pills lies over the other. */
  layer: number;
  children: ReactNode;
}) {
  const still = useStill();
  const [open, setOpen] = useState(false);
  const [times, setTimes] = useState(0);
  /** The pill, which is the menu's head. */
  const [pill, setPill] = useState({ w: 0, h: 0 });
  const [tall, setTall] = useState(0);
  const [room, setRoom] = useState({ w: width, h: 400, dx: 0, up: false, top: 0, bottom: 0 });
  const slot = useRef<HTMLSpanElement>(null);
  const ghost = useRef<HTMLSpanElement>(null);
  const head = useRef<HTMLButtonElement>(null);
  const body = useRef<HTMLDivElement>(null);

  useMeasured(() => {
    const { width: w, height: h } = ghost.current!.getBoundingClientRect();
    setPill((was) => (was.w === Math.ceil(w) && was.h === h ? was : { w: Math.ceil(w), h }));
  }, ghost, []);
  useMeasured(() => setTall(body.current?.offsetHeight ?? 0), body, [times]);

  const measureRoom = () => {
    const r = slot.current?.getBoundingClientRect();
    if (!r || !window.innerWidth || !window.innerHeight) return;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const w = Math.min(width, Math.max(0, vw - 2 * EDGE));
    const openLeft = Math.max(EDGE, Math.min(r.left, vw - w - EDGE));
    const dx = openLeft - r.left;
    const under = vh - r.bottom - EDGE;
    const above = r.top - EDGE;
    const up = under < 180 && above > under;
    const h = Math.max(0, up
      ? Math.min(r.bottom, vh - EDGE) - pill.h - EDGE
      : vh - Math.max(EDGE, r.top) - pill.h - EDGE);
    setRoom((was) => (
      was.w === w && was.h === h && was.dx === dx && was.up === up && was.top === r.top && was.bottom === r.bottom
        ? was : { w, h, dx, up, top: r.top, bottom: r.bottom }
    ));
  };

  const toggle = () => {
    if (!open) {
      measureRoom();
      setTimes(times + 1);
    }
    setOpen(!open);
  };

  useEffect(() => {
    if (!open) return undefined;
    const away = (e: MouseEvent) => {
      if (!slot.current?.contains(e.target as Node)) setOpen(false);
    };
    // Caught before anything else hears it: the Esc that puts the menu away is
    // not also the one that closes what is under it.
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      head.current?.focus();
    };
    window.addEventListener('mousedown', away);
    window.addEventListener('keydown', esc, true);
    window.addEventListener('resize', measureRoom);
    return () => {
      window.removeEventListener('mousedown', away);
      window.removeEventListener('keydown', esc, true);
      window.removeEventListener('resize', measureRoom);
    };
  });

  const vh = typeof window === 'undefined' ? 0 : window.innerHeight;
  const dy = !vh || (!room.top && !room.bottom) ? 0 : room.up
    ? Math.max(EDGE, Math.min(room.bottom, vh - EDGE) - (pill.h + tall)) - room.top
    : Math.max(EDGE, Math.min(room.top, vh - pill.h - EDGE)) - room.top;
  const canvasX = Math.min(0, room.dx);
  const openX = Math.max(0, room.dx);
  const closedX = Math.max(0, -room.dx);
  const canvasY = Math.min(0, dy);
  const openY = Math.max(0, dy);
  const closedY = Math.max(0, -dy);

  const face = (
    <>
      <span className="dv-badged"><Line path={icon} />{dot && <i className="dv-cb-set" aria-hidden="true" />}</span>
      <span className="lbl">{label}</span>
    </>
  );
  const pillShift = open && (room.dx < 0 || room.up) ? {
    ...(room.dx < 0 ? { marginLeft: Math.min(-room.dx, Math.max(0, room.w - pill.w)) } : null),
    ...(room.up ? { marginTop: tall } : null),
  } : undefined;
  const box = (
    <div className="dv-cb-box" data-open={open || undefined} data-still={still || undefined}
      style={open
        ? { ...(openX ? { left: openX } : null), ...(openY ? { top: openY } : null), width: room.w, height: pill.h + tall }
        : { ...(closedX ? { left: closedX } : null), ...(closedY ? { top: closedY } : null), width: pill.w, height: pill.h }}>
      <button ref={head} type="button" className="dv-cb-pill" style={pillShift} aria-expanded={open} onClick={toggle}>{face}</button>
      <div ref={body} key={times} className="dv-cb-menu" role="menu" aria-label={label}
        style={{ top: room.up ? 0 : pill.h, width: room.w, maxHeight: room.h }}>{times > 0 && children}</div>
    </div>
  );
  // Room for the open menu, kept after it closes so that the way back is not
  // cut short. It lies over the page and takes no presses: the box in it does.
  const reach = {
    ...(canvasX ? { left: canvasX } : null),
    ...(canvasY ? { top: canvasY } : null),
    width: Math.max(openX + room.w, closedX + pill.w),
    height: Math.max(openY + pill.h + tall, closedY + pill.h),
  };
  return (
    <span ref={slot} className="dv-cb-slot" data-menu={name} style={{ zIndex: layer }}
      // Tabbing on past the last row is leaving the menu, as a press elsewhere is.
      onBlur={(e) => {
        const next = e.relatedTarget as Node | null;
        if (next && !e.currentTarget.contains(next)) setOpen(false);
      }}>
      <span ref={ghost} className="dv-cb-pill dv-cb-ghost" aria-hidden="true">{face}</span>
      {!!pill.w && (still ? <div className="dv-cb-liquid" style={reach}>{box}</div> : (
        <Liquid className="dv-cb-liquid" fill={T.s1} blur={6} contrast={20} shadow={outline(T.line)}
          style={{ ...reach, position: 'absolute' }}>
          <Liquid.Item morph={GROW}>{box}</Liquid.Item>
        </Liquid>
      ))}
    </span>
  );
}

function Option({ kind, on, lead, label, onPick }: {
  kind: 'radio' | 'checkbox'; on: boolean; lead?: ReactNode; label: string; onPick: () => void;
}) {
  return (
    <button type="button" role={kind === 'radio' ? 'menuitemradio' : 'menuitemcheckbox'} aria-checked={on}
      className="dv-cb-option" title={label} onClick={onPick}>
      {lead}
      <span className="name">{label}</span>
      {on && <Line path={LINE.check} />}
    </button>
  );
}

// ── Filters ─────────────────────────────────────────────────────────────────

const FIELD: Record<FilterField, { label: Key; lead: ReactNode }> = {
  kind: { label: 'planType', lead: <KindGlyph kind="task" /> },
  state: { label: 'boardState', lead: <StateGlyph icon="backlog" /> },
  assignee: { label: 'boardAssignee', lead: <Line path={LINE.person} /> },
  priority: { label: 'boardPriority', lead: <PriorityGlyph priority="high" size={14} /> },
  labels: { label: 'boardLabels', lead: <Line path={LINE.tag} /> },
};

interface FilterChoice { value: string; label: string; lead?: ReactNode }

function choicesOf(field: FilterField, people: BoardPerson[], labels: string[]): FilterChoice[] {
  // The Board and the Backlog filtered here draw no epics (`onBoard`): those are
  // the Roadmap's, so a filter for them would match nothing.
  if (field === 'kind') {
    return KINDS.filter((k) => k !== 'epic').map((k) => ({ value: k, label: kindName(k), lead: <KindGlyph kind={k} /> }));
  }
  if (field === 'state') {
    return BOARD_STATES.map((s) => ({ value: s, label: stateName(s), lead: <StateGlyph icon={COLUMN_ICON[s]} /> }));
  }
  if (field === 'assignee') {
    return [...people.map((p) => ({ value: p.key, label: p.name })), { value: AGENT, label: t('overviewCoder') },
      { value: NOBODY, label: t('overviewNobody') }]
      .map((c) => ({ ...c, lead: <WhoMark value={c.value} name={c.label} size={20} /> }));
  }
  if (field === 'priority') {
    return PRIORITIES.map((p: BoardPriority) => ({ value: p, label: priorityName(p), lead: <PriorityGlyph priority={p} size={14} /> }));
  }
  return labels.map((l) => ({ value: l, label: l }));
}

export function FiltersMenu({ filter, items, people, onChange }: {
  filter: BoardFilter; items: BoardItem[]; people: BoardPerson[]; onChange: (f: BoardFilter) => void;
}) {
  return (
    <PillMenu name="filters" label={t('boardFilters')} icon={LINE.filters} width={236} layer={3}
      dot={FILTER_FIELDS.some((f) => filter[f].length > 0)}>
      <FilterPages filter={filter} items={items} people={people} onChange={onChange} />
    </PillMenu>
  );
}

function FilterPages({ filter, items, people, onChange }: React.ComponentProps<typeof FiltersMenu>) {
  // The lists as they were when the menu opened: a poll that brings a new label
  // does not move the row somebody is about to press.
  const [lists] = useState(() => ({ people, labels: labelsOn(items, filter.labels) }));
  const [field, setField] = useState<FilterField | null>(null);
  const choices = (f: FilterField) => choicesOf(f, lists.people, lists.labels);
  if (field) {
    return (
      <>
        <button type="button" className="dv-cb-option dv-cb-back" aria-label={t('chatMenuBack')} onClick={() => setField(null)}>
          <Line path={LINE.left} /><span className="name">{t(FIELD[field].label)}</span>
        </button>
        {choices(field).map((c) => (
          <Option key={c.value || '-'} kind="checkbox" lead={c.lead} label={c.label}
            on={(filter[field] as string[]).includes(c.value)} onPick={() => onChange(toggled(filter, field, c.value))} />
        ))}
      </>
    );
  }
  return (
    <>
      {FILTER_FIELDS.map((f) => {
        const on = filter[f] as string[];
        const one = on.length === 1 ? choices(f).find((c) => c.value === on[0])?.label : null;
        return (
          <button key={f} type="button" role="menuitem" aria-haspopup="menu" className="dv-cb-option" data-field={f}
            onClick={() => setField(f)}>
            <span className="lead">{FIELD[f].lead}</span>
            <span className="name">{t(FIELD[f].label)}</span>
            <span className="meta">{on.length ? one ?? on.length : t('boardAny')}</span>
            <Line path={LINE.right} />
          </button>
        );
      })}
      {FILTER_FIELDS.some((f) => filter[f].length > 0) && (
        <button type="button" role="menuitem" className="dv-cb-option" data-clear=""
          onClick={() => onChange(NO_FILTER)}>
          <span className="lead"><Line path={LINE.cross} /></span><span className="name">{t('terminalClear')}</span>
        </button>
      )}
    </>
  );
}

// ── Display ─────────────────────────────────────────────────────────────────

const ORDER_NAME: Record<BoardOrder, Key> = {
  manual: 'boardManual', priority: 'boardPriority', updated: 'boardLastUpdated',
};

/** 212 wide, not the Filters' 236: from its pill to the end of the page, so New
 *  item is under it whole. */
export function DisplayMenu({ order, hidden, onOrder, onHidden }: {
  order: BoardOrder; hidden: BoardProperty[];
  onOrder: (o: BoardOrder) => void; onHidden: (h: BoardProperty[]) => void;
}) {
  return (
    <PillMenu name="display" label={t('boardDisplay')} icon={LINE.display} width={212} layer={2}>
      <p className="dv-cb-group">{t('projectsOrder')}</p>
      {ORDERS.map((o) => (
        <Option key={o} kind="radio" label={t(ORDER_NAME[o])} on={o === order} onPick={() => onOrder(o)} />
      ))}
      <p className="dv-cb-group">{t('boardProperties')}</p>
      {PROPERTIES.map((p) => (
        <Option key={p} kind="checkbox" label={t(FIELD[p].label)} on={!hidden.includes(p)}
          onPick={() => onHidden(hidden.includes(p) ? hidden.filter((x) => x !== p) : [...hidden, p])} />
      ))}
    </PillMenu>
  );
}
