/** Writing an item down on the company board, and the one question the board
 *  asks back.
 *
 *  Quick create is a title, a description and a row of chips that are already
 *  filled in, in the panel's own dialog. What lands where is the daemon's: an
 *  item by anybody but the admin goes to the Backlog, so that chip is a word
 *  for them and not a choice.
 *
 *  A card's title is in whatever language its people write; a ticket's is
 *  English, because it becomes a branch and a commit. So where the agent is to
 *  do an item whose title is not English there is one more field, and nowhere
 *  else.
 */
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import {
  AGENT, BOARD_STATES, COLUMN_ICON, NOBODY, PRIORITIES, labelsOn, landsIn, priorityName, stateName,
  type BoardMove, type BoardState,
} from '../lib/board';
import { t } from '../lib/i18n';
import type { BoardDraft, BoardKind, BoardPriority, BoardSnapshot } from '../lib/protocol';
import { KINDS, kindName } from '../lib/plan';
import { Monogram } from '../ui/divan';
import { KindGlyph, LINE, Line, PriorityGlyph, StateGlyph, WhoMark } from './BoardMarks';
import { Modal } from './Modal';

/** The daemon's own limits (divan.py): more is refused or cut. */
const MAX = { title: 160, summary: 600, labels: 5, label: 24 };

interface Choice { value: string; label: string; lead?: ReactNode; title?: string }

const EDGE = 12;
const MENU_MAX_W = 320;

function placeDrop(el: HTMLElement, menu: HTMLElement | null, width: number): React.CSSProperties {
  const r = el.getBoundingClientRect();
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const roomW = Math.max(0, vw - 2 * EDGE);
  const maxW = Math.min(Math.max(width, MENU_MAX_W), roomW);
  const minW = Math.min(width, maxW);
  const realW = menu ? Math.min(Math.ceil(menu.getBoundingClientRect().width) || minW, maxW) : minW;
  const left = Math.max(EDGE, Math.min(r.left, vw - realW - EDGE));
  const under = vh - r.bottom - 18;
  const above = r.top - 18;
  // Upwards where there is more room there.
  const down = under >= 220 || under >= r.top;
  if (down) {
    const top = Math.max(EDGE, Math.min(r.bottom + 6, vh - EDGE));
    return {
      position: 'fixed', zIndex: 60, left, minWidth: minW, maxWidth: maxW,
      top, maxHeight: Math.max(0, Math.min(320, vh - top - EDGE)),
    };
  }
  const bottom = Math.max(EDGE, vh - r.top + 6);
  return {
    position: 'fixed', zIndex: 60, left, minWidth: minW, maxWidth: maxW,
    top: 'auto', bottom, maxHeight: Math.max(0, Math.min(320, Math.min(above, vh - bottom - EDGE))),
  };
}

function sameDrop(a: React.CSSProperties | null, b: React.CSSProperties): boolean {
  return !!a && a.left === b.left && a.top === b.top && a.bottom === b.bottom
    && a.minWidth === b.minWidth && a.maxWidth === b.maxWidth && a.maxHeight === b.maxHeight;
}

/** What a press on `slot`'s button opens, and where: laid over the window
 *  rather than in the dialog, which would cut it off at its own edge. */
export function useDrop(width = 220) {
  const [at, setAt] = useState<React.CSSProperties | null>(null);
  const slot = useRef<HTMLSpanElement>(null);
  const open = () => {
    setAt(placeDrop(slot.current!, null, width));
  };
  useLayoutEffect(() => {
    if (!at || !slot.current) return;
    const menu = slot.current.querySelector<HTMLElement>('.dv-menu');
    const next = placeDrop(slot.current, menu, width);
    if (!sameDrop(at, next)) setAt(next);
  });
  useLayoutEffect(() => {
    if (!at || !slot.current) return undefined;
    const sync = () => {
      if (!slot.current) return;
      const menu = slot.current.querySelector<HTMLElement>('.dv-menu');
      const next = placeDrop(slot.current, menu, width);
      setAt((was) => (!was || sameDrop(was, next) ? was : next));
    };
    const menu = slot.current.querySelector<HTMLElement>('.dv-menu');
    const ro = menu && typeof ResizeObserver === 'function' ? new ResizeObserver(sync) : null;
    if (menu && ro) ro.observe(menu);
    window.addEventListener('resize', sync);
    return () => {
      ro?.disconnect();
      window.removeEventListener('resize', sync);
    };
  }, [!!at, width]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!at) return undefined;
    const away = (e: MouseEvent) => { if (!slot.current?.contains(e.target as Node)) setAt(null); };
    // Before the dialog hears it: this Esc puts the list away and keeps what
    // has been written.
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      setAt(null);
      slot.current?.querySelector('button')?.focus();
    };
    window.addEventListener('mousedown', away);
    window.addEventListener('keydown', esc, true);
    return () => {
      window.removeEventListener('mousedown', away);
      window.removeEventListener('keydown', esc, true);
    };
  }, [at]);
  return { slot, at, toggle: () => (at ? setAt(null) : open()), close: () => setAt(null) };
}

/** A chip and the list it opens. */
export function Chip({ name, text, lead, quiet, choices, value, onPick, first, children }: {
  name: string; text: string; lead?: ReactNode; quiet?: boolean; choices: Choice[];
  /** What is picked; several where a press puts one in or takes it out. */
  value: string | string[];
  onPick: (value: string) => void;
  /** Over the choices. */
  first?: ReactNode;
  /** Drawn in the chip in the place of its mark and its words. */
  children?: ReactNode;
}) {
  const { slot, at, toggle, close } = useDrop();
  const many = Array.isArray(value);
  return (
    <span ref={slot} className="dv-cb-chipslot" data-chip={name}>
      <button type="button" className="dv-cb-chip" data-lead={lead ? '' : undefined} data-quiet={quiet ? '' : undefined}
        aria-haspopup="menu" aria-expanded={!!at} aria-label={`${name}: ${text}`} title={name} onClick={toggle}>
        {children ?? <>{lead}<span className="t" title={text}>{text}</span></>}
      </button>
      {!!at && (
        <div className="dv-menu" role="menu" aria-label={name} style={at}>
          {first}
          {choices.map((c) => (
            <button key={c.value || '-'} type="button" role={many ? 'menuitemcheckbox' : 'menuitemradio'}
              title={c.title ?? c.label}
              aria-checked={many ? value.includes(c.value) : c.value === value}
              onClick={() => {
                onPick(c.value);
                // A pick puts the list away and gives the button its focus back, as Esc does.
                if (!many) { close(); slot.current?.querySelector('button')?.focus(); }
              }}>
              <span className="dv-cb-choice">{c.lead}<span className="t" title={c.title ?? c.label}>{c.label}</span></span>
            </button>
          ))}
        </div>
      )}
    </span>
  );
}

export function BoardCreate({ board, project, column, kind: kind0 = 'task', sprint = '', onCreate, onClose }: {
  board: BoardSnapshot;
  /** The product being read. */
  project: string;
  /** The column whose + was pressed; null is New item. */
  column: BoardState | null;
  /** What it is to be, and the sprint it goes into ('' is the backlog). */
  kind?: BoardKind;
  sprint?: string;
  onCreate: (draft: BoardDraft, then?: Omit<BoardMove, 'id'>) => Promise<void>;
  onClose: () => void;
}) {
  // The board as it was when this opened: a poll changes no list in here.
  const [{ you, projects, people, items }] = useState(board);
  const products = projects.filter((p) => !p.hidden);
  const [title, setTitle] = useState('');
  const [summary, setSummary] = useState('');
  const [where, setWhere] = useState((products.find((p) => p.id === project) ?? products[0])?.id ?? '');
  const [agent, setAgent] = useState(false);
  const [person, setPerson] = useState(you.key);
  const [chosen, setChosen] = useState<BoardState | null>(column);
  const [priority, setPriority] = useState<BoardPriority>('medium');
  const [labels, setLabels] = useState<string[]>([]);
  const [kind, setKind] = useState<BoardKind>(kind0);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');

  const product = products.find((p) => p.id === where) ?? null;
  // Left alone, a person's item is a thought and the agent's is next in line.
  const state = landsIn(you, chosen ?? (agent ? 'queued' : 'ice_box'));
  const names = new Map(people.map((p) => [p.key, p.name]));
  const ready = !!title.trim() && !!product && !busy;

  const create = async () => {
    if (!ready || !product) return;
    setBusy(true);
    setRefused('');
    // Being written down starts nothing: it is the move into In progress that
    // gives the agent an item. So one made there is queued and moved on.
    const starts = agent && state === 'in_progress';
    try {
      await onCreate({
        project_id: product.id, title: title.trim(),
        ...(summary.trim() ? { summary: summary.trim() } : {}),
        assignee: agent ? { kind: 'agent' } : { kind: 'person', ...(person ? { key: person } : {}) },
        priority, labels, column: starts ? 'queued' : state, kind,
        ...(kind !== 'epic' && sprint && where === project ? { sprint_id: sprint } : {}),
      }, starts ? { column: 'in_progress', position: 0 } : undefined);
      onClose();
    } catch (e: any) {
      setRefused(e?.message || t('error'));
      setBusy(false);
    }
  };

  return (
    // What has been written is not thrown away by a press beside the dialog.
    <Modal onClose={onClose} width={640} align="top" raised pinned={busy || !!title.trim() || !!summary.trim()}>
      <form role="dialog" aria-modal="true" aria-label={t('boardNewItem')} className="dv-cb-new"
        onSubmit={(e) => { e.preventDefault(); void create(); }}>
        <div className="words">
          <input name="title" autoFocus autoComplete="off" maxLength={MAX.title} value={title}
            aria-label={t('boardTitle')} placeholder={t('boardTitle')} onChange={(e) => setTitle(e.target.value)} />
          <textarea name="summary" rows={3} maxLength={MAX.summary} value={summary}
            aria-label={t('boardAddDescription')} placeholder={t('boardAddDescription')} onChange={(e) => setSummary(e.target.value)} />
        </div>
        <div className="chips">
          <Chip name={t('workProject')} text={product?.name ?? ''} value={where} onPick={setWhere}
            lead={<Monogram name={product?.name ?? ''} size={22} style={{ fontSize: 11 }} />}
            choices={products.map((p) => ({ value: p.id, label: p.name, lead: <Monogram name={p.name} size={20} style={{ fontSize: 11 }} /> }))} />
          <div className="who" role="radiogroup" aria-label={t('boardWhoDoesIt')}>
            {[false, true].map((isAgent) => (
              <button key={String(isAgent)} type="button" role="radio" aria-checked={agent === isAgent}
                onClick={() => setAgent(isAgent)}>{t(isAgent ? 'pickAgent' : 'boardPerson')}</button>
            ))}
          </div>
          {agent ? (
            <span className="dv-cb-chip" data-lead="" data-chip={t('boardAssignee')}>
              <WhoMark value={AGENT} name="" size={22} /><span className="t">{t('overviewCoder')}</span>
            </span>
          ) : (
            <Chip name={t('boardAssignee')} text={names.get(person) ?? t('overviewNobody')} value={person} onPick={setPerson}
              lead={<WhoMark value={person} name={names.get(person) ?? ''} size={22} />}
              choices={[...people.map((p) => ({ value: p.key, label: p.name })), { value: NOBODY, label: t('overviewNobody') }]
                .map((c) => ({ ...c, lead: <WhoMark value={c.value} name={c.label} size={20} /> }))} />
          )}
          {you.admin ? (
            <Chip name={t('boardState')} text={stateName(state)} value={state} onPick={(v) => setChosen(v as BoardState)}
              lead={<StateGlyph icon={COLUMN_ICON[state]} />}
              choices={BOARD_STATES.filter((s) => s !== 'review').map((s) => ({ value: s, label: stateName(s), lead: <StateGlyph icon={COLUMN_ICON[s]} /> }))} />
          ) : (
            <span className="dv-cb-chip" data-chip={t('boardState')}>
              <StateGlyph icon={COLUMN_ICON[state]} /><span className="t">{stateName(state)}</span>
            </span>
          )}
          <Chip name={t('planType')} text={kindName(kind)} value={kind} onPick={(v) => setKind(v as BoardKind)}
            lead={<KindGlyph kind={kind} />}
            choices={KINDS.filter((k) => k !== 'subtask').map((k) => ({ value: k, label: kindName(k), lead: <KindGlyph kind={k} /> }))} />
          <Chip name={t('boardPriority')} text={priorityName(priority)} value={priority} onPick={(v) => setPriority(v as BoardPriority)}
            lead={<PriorityGlyph priority={priority} />}
            choices={PRIORITIES.map((p) => ({ value: p, label: priorityName(p), lead: <PriorityGlyph priority={p} /> }))} />
          <LabelsChip labels={labels} known={labelsOn(items.filter((i) => i.project_id === where), labels)}
            empty={t('boardLabels')} onChange={setLabels} />
        </div>
        <Foot refused={refused} disabled={!ready} go={t('chatMenuCreate')} onCancel={onClose} />
      </form>
    </Modal>
  );
}

/** An item's labels, each put on and taken off by a press, and new ones
 *  written over them. */
export function LabelsChip({ labels, known, empty, quiet, onChange, children }: {
  labels: string[];
  /** The ones the product uses. */
  known: string[];
  /** What the chip says with none on. */
  empty: string;
  quiet?: boolean;
  onChange: (labels: string[]) => void;
  children?: ReactNode;
}) {
  const add = (word: string) => { if (!labels.includes(word) && labels.length < MAX.labels) onChange([...labels, word]); };
  return (
    <Chip name={t('boardLabels')} text={labels.join(', ') || empty} quiet={quiet} value={labels}
      onPick={(l) => (labels.includes(l) ? onChange(labels.filter((x) => x !== l)) : add(l))}
      choices={known.map((l) => ({ value: l, label: l }))} first={<NewLabel onAdd={add} />}>
      {labels.length ? children : undefined}
    </Chip>
  );
}

/** A label nothing wears yet. One that was typed and not entered goes in when
 *  the list is put away. */
function NewLabel({ onAdd }: { onAdd: (label: string) => void }) {
  const [typed, setTyped] = useState('');
  const give = () => {
    const word = typed.trim().replace(/\s+/g, ' ');
    if (word) onAdd(word);
    setTyped('');
  };
  const last = useRef(give);
  last.current = give;
  useEffect(() => () => last.current(), []);
  return (
    <span className="dv-cb-word">
      <Line path={LINE.plus} />
      <input autoFocus autoComplete="off" value={typed} maxLength={MAX.label} aria-label={t('boardNewLabel')}
        placeholder={t('boardNewLabel')} onChange={(e) => setTyped(e.target.value)}
        // Enter puts the label in; it does not send the item.
        onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); give(); } }} />
    </span>
  );
}

export function Foot({ refused, disabled, go, onCancel }: { refused: string; disabled: boolean; go: string; onCancel: () => void }) {
  return (
    <div className="foot">
      {/* Why it was not taken, in the computer's words, in room the line has. */}
      <span role="alert" className="refused">{refused}</span>
      <button type="button" className="dv-btn dv-btn--ghost" onClick={onCancel}>{t('cancel')}</button>
      <button type="submit" className="dv-btn dv-btn--primary" disabled={disabled}>{go}</button>
    </div>
  );
}
