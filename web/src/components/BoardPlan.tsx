/** The planning tabs of a product on the company board: Summary, Backlog,
 *  Sprints, Roadmap and Meetings, beside the board itself (`screens/Board.tsx`).
 *
 *  Plain, as the board is: names, numbers, dates and the small marks, and no
 *  sentence anywhere. What belongs where is `lib/plan.ts`; every change is a
 *  `board.*` request through `BoardLive.ask`, and the daemon says who may make
 *  it — a button hidden here is no guard. A press on an item opens it over the
 *  page, as on the board. */
import { useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react';
import { mayLift, passes, stateIcon, stateOf, type BoardFilter } from '../lib/board';
import type { BoardLive } from '../lib/board-live';
import { hasCardDrag, setCardDrag } from '../lib/dnd';
import { errText, locale, t } from '../lib/i18n';
import {
  KINDS, bar, daysLeft, daysOf, epicDays, fromValue, kindName, kindOf, meetingsOf, minuteValue, moment, nextMeeting,
  roadmapRange, sections, span, sprintsOf, tally, weeks, type PlanSection, type Zoom,
} from '../lib/plan';
import type {
  BoardItem, BoardKind, BoardMeeting, BoardPerson, BoardSnapshot, BoardSprint,
} from '../lib/protocol';
import { EmptyState } from '../ui/divan';
import { Chip, Foot } from './BoardCreate';
import { pathTo } from './BoardPeek';
import { KindGlyph, KindMark, LINE, Line, PriorityMark, StateDisc, StateGlyph, Who, WhoMark } from './BoardMarks';
import { Modal } from './Modal';

const refusal = (e: any): string => errText(e?.code, e?.message);
const now = (): number => Date.now() / 1000;

export interface PlanProps {
  board: BoardSnapshot;
  live: BoardLive;
  project: string;
  /** Open an item over the page. */
  onOpen: (id: string) => void;
}

/** A row of an item, as the backlog, the summary and the roadmap list it: its
 *  kind and number, its title, and the marks of a list row. */
function ItemRow({ item, epic, lift, onDragStart, children }: {
  item: BoardItem; epic?: string; lift?: boolean; onDragStart?: (e: DragEvent) => void; children?: ReactNode;
}) {
  return (
    <article className="dv-cb-row dv-cb-plan-row" data-item={item.id} draggable={lift || undefined} onDragStart={onDragStart}
      data-over={item.cancelled || item.column === 'done' || undefined}>
      {lift !== undefined && <span className="grip" aria-hidden="true"><Line path={LINE.grip} width={2.2} /></span>}
      <KindMark kind={kindOf(item)} />
      <span className="ref">{item.ref}</span>
      <h3><a href={pathTo(item.id)} draggable={false}>{item.title}</a></h3>
      <span className="end">
        {!!epic && <span className="label" title={epic}>{epic}</span>}
        <StateDisc icon={stateIcon(item)} size={22} />
        <PriorityMark priority={item.priority} />
        <Who who={item.assignee} size={22} />
        {children}
      </span>
    </article>
  );
}

/** A press anywhere on a row opens it; the link inside is for a new tab. */
const opener = (onOpen: (id: string) => void) => (e: React.MouseEvent) => {
  if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  const el = (e.target as HTMLElement).closest<HTMLElement>('[data-item]');
  if (!el || (e.target as HTMLElement).closest('button')) return;
  e.preventDefault();
  onOpen(el.dataset.item!);
};

/** Blocked, waiting or to do: the word for what a product is waiting on. */
export const openStateName = (state: string): string => (
  t(state === 'blocked' ? 'planBlocked' : state === 'waiting' ? 'planWaiting' : state === 'done' ? 'boardDone' : 'planTodoState'));

const epicNames = (items: readonly BoardItem[]): Map<string, string> => (
  new Map(items.filter((i) => kindOf(i) === 'epic').map((i) => [i.id, i.title])));

/** To do, in progress and done, as three small numbers. */
function Tally({ items }: { items: readonly BoardItem[] }) {
  const n = tally(items);
  return (
    <span className="dv-cb-tally">
      <b title={t('planToDo')}>{n.todo}</b><b data-tone="run" title={t('boardInProgress')}>{n.doing}</b>
      <b data-tone="ink" title={t('boardDone')}>{n.done}</b>
    </span>
  );
}

function Progress({ done, total }: { done: number; total: number }) {
  return (
    <span className="dv-cb-progress" role="img" aria-label={`${done}/${total}`}>
      <i style={{ width: `${total ? (done / total) * 100 : 0}%` }} />
    </span>
  );
}

/** A small menu of actions behind ⋯. */
function More({ name, actions }: { name: string; actions: { label: string; run: () => void }[] }) {
  if (!actions.length) return <span className="dv-cb-more-gap" />;
  return (
    <Chip name={name} text="" value="" onPick={(v) => actions[Number(v)]?.run()}
      choices={actions.map((a, i) => ({ value: String(i), label: a.label }))}>
      <Line path={LINE.more} size={16} width={2} />
    </Chip>
  );
}

// ── Summary ─────────────────────────────────────────────────────────────────

export function Summary({ board, live, project, onOpen, onComplete, onKind, onOpenItem, onMeeting }: PlanProps & {
  onComplete: (s: BoardSprint) => void;
  /** The backlog, showing only that kind. */
  onKind: (kind: BoardKind) => void;
  /** One of what the product is waiting on, open over the page. */
  onOpenItem: (id: string) => void;
  onMeeting: (id: string) => void;
}) {
  const items = board.items.filter((i) => i.project_id === project);
  const sprints = sprintsOf(board, project);
  const active = sprints.find((s) => s.state === 'active') ?? null;
  const inSprint = active ? items.filter((i) => i.sprint_id === active.id && kindOf(i) !== 'epic') : [];
  const open = (board.open_items ?? []).filter((o) => o.project_id === project);
  const recent = [...items].filter((i) => kindOf(i) !== 'epic').sort((a, b) => b.updated_at - a.updated_at).slice(0, 5);
  const epics = items.filter((i) => kindOf(i) === 'epic');
  const meeting = nextMeeting(meetingsOf(board, project), now());
  const names = epicNames(items);
  const people = new Map(board.people.map((p) => [p.key, p.name]));
  const n = tally(inSprint);
  const total = inSprint.length || 1;
  void live;
  return (
    <div className="dv-cb-summary" onClick={opener(onOpen)}>
      <div className="col">
        <section className="dv-cb-panel">
          <header>
            <h2>{t('planActiveSprint')}</h2>
            {active ? <span className="meta">{active.name} · {span(active.start_at, active.end_at)}</span>
              : <span className="meta">{t('none')}</span>}
            {!!active && <span className="right">
              <span className="meta">{t('planDaysLeft', { n: daysLeft(active.end_at, now()) })}</span>
              {board.you.admin && <button type="button" className="dv-btn dv-btn--ghost dv-cb-small" onClick={() => onComplete(active)}>{t('planCompleteSprint')}</button>}
            </span>}
          </header>
          {!!active && <>
            {!!active.goal && <p className="goal">{active.goal}</p>}
            <div className="dv-cb-stack3" role="img" aria-label={`${n.done}/${inSprint.length}`}>
              <i data-tone="ink" style={{ width: `${(n.done / total) * 100}%` }} />
              <i data-tone="run" style={{ width: `${(n.doing / total) * 100}%` }} />
            </div>
            <p className="legend">
              <span data-tone="ink">{t('boardDone')} {n.done}</span>
              <span data-tone="run">{t('boardInProgress')} {n.doing}</span>
              <span>{t('planToDo')} {n.todo}</span>
            </p>
          </>}
        </section>
        {open.length > 0 && (
          <section className="dv-cb-panel">
            <header><h2>{t('planOpenItems')}</h2><span className="n">{open.length}</span></header>
            <ul className="dv-cb-lines">
              {open.map((o) => (
                <li key={o.id}><button type="button" className="go" data-open-item={o.id} onClick={() => onOpenItem(o.id)}>
                  <Line path={o.state === 'blocked' ? LINE.blocked : LINE.flag} />
                  <span className="t">{o.title}</span>
                  <span className="dv-cb-state" data-state={o.state}>{openStateName(o.state)}</span>
                  {!!o.owner && <WhoMark value={o.owner} name={people.get(o.owner) ?? o.owner} size={22} />}
                </button></li>
              ))}
            </ul>
          </section>
        )}
        {recent.length > 0 && (
          <section className="dv-cb-panel flush">
            <header><h2>{t('planRecentlyUpdated')}</h2></header>
            <div className="rows">{recent.map((i) => <ItemRow key={i.id} item={i} epic={names.get(i.epic_id ?? '')} />)}</div>
          </section>
        )}
      </div>
      <div className="col side">
        {!!meeting && (
          <section className="dv-cb-panel">
            <header><h2>{t('planNextMeeting')}</h2></header>
            <button type="button" className="line go" data-meeting={meeting.id} onClick={() => onMeeting(meeting.id)}>
              <b>{meeting.title}</b><span className="meta">{moment(meeting.at)}</span>
              <People keys={meeting.attendees} people={board.people} /></button>
          </section>
        )}
        <section className="dv-cb-panel">
          <header><h2>{t('planByType')}</h2></header>
          <ul className="dv-cb-lines">
            {KINDS.map((k) => (
              <li key={k}><button type="button" className="go" data-type-row={k} onClick={() => onKind(k)}>
                <KindGlyph kind={k} /><span className="t">{kindName(k)}</span>
                <span className="num">{items.filter((i) => kindOf(i) === k).length}</span></button></li>
            ))}
          </ul>
        </section>
        {epics.length > 0 && (
          <section className="dv-cb-panel">
            <header><h2>{t('planEpics')}</h2></header>
            <ul className="dv-cb-lines">
              {epics.map((e) => (
                <li key={e.id} data-item={e.id}><KindGlyph kind="epic" /><span className="ref">{e.ref}</span>
                  <a className="t" href={pathTo(e.id)}>{e.title}</a>
                  <Progress done={e.progress?.done ?? 0} total={e.progress?.total ?? 0} />
                  <span className="num">{e.progress?.done ?? 0}/{e.progress?.total ?? 0}</span></li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  );
}

function People({ keys, people }: { keys: readonly string[]; people: readonly BoardPerson[] }) {
  const names = new Map(people.map((p) => [p.key, p.name]));
  return (
    <span className="dv-cb-people">
      {keys.map((k) => <WhoMark key={k} value={k} name={names.get(k) ?? k} size={24} />)}
    </span>
  );
}

// ── Backlog ─────────────────────────────────────────────────────────────────

/** Where a row in the air would land: a section, in front of a row or last. */
interface Aim { sprint: string; before: string | null }

export function Backlog({ board, live, project, onOpen, filter, onComplete, onEditSprint }: PlanProps & {
  filter: BoardFilter;
  onComplete: (s: BoardSprint) => void;
  onEditSprint: (s: BoardSprint | null) => void;
}) {
  const [query, setQuery] = useState('');
  const [epic, setEpic] = useState('');
  const [shut, setShut] = useState<Record<string, boolean>>({});
  const [refused, setRefused] = useState('');
  const [aim, setAim] = useState<Aim | null>(null);
  const [flying, setFlying] = useState<string | null>(null);
  /** Dropped and not yet answered: drawn where it was put. */
  const [placed, setPlaced] = useState<{ id: string } & Aim | null>(null);
  const held = useRef<string | null>(null);

  const items = board.items.filter((i) => i.project_id === project);
  const sprints = sprintsOf(board, project);
  const names = epicNames(items);
  const q = query.trim().toLowerCase();
  const shown = items.filter((i) => passes(i, filter) && (!epic || i.epic_id === epic)
    && (!q || i.title.toLowerCase().includes(q) || (i.ref ?? '').toLowerCase().includes(q)));
  const moved = placed ? shown.map((i) => (i.id === placed.id ? { ...i, sprint_id: placed.sprint } : i)) : shown;
  let list: PlanSection[] = sections(moved, sprints);
  if (placed) {
    list = list.map((s) => {
      if ((s.sprint?.id ?? '') !== placed.sprint) return s;
      const card = s.items.find((i) => i.id === placed.id);
      if (!card) return s;
      const rest = s.items.filter((i) => i.id !== placed.id);
      const at = placed.before ? rest.findIndex((i) => i.id === placed.before) : -1;
      rest.splice(at < 0 ? rest.length : at, 0, card);
      return { ...s, items: rest };
    });
  }
  const run = async (ask: () => Promise<unknown>) => {
    setRefused('');
    try { await ask(); } catch (e) { setRefused(refusal(e)); }
  };

  const drop = (sprint: string) => ({
    onDragOver: (e: DragEvent) => {
      if (!hasCardDrag(e.dataTransfer) || !held.current) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
      const rows = [...e.currentTarget.querySelectorAll<HTMLElement>('[data-item]')].filter((el) => el.dataset.item !== held.current);
      const under = rows.find((el) => { const r = el.getBoundingClientRect(); return e.clientY < r.top + r.height / 2; });
      const before = under?.dataset.item ?? null;
      setAim((was) => (was?.sprint === sprint && was.before === before ? was : { sprint, before }));
    },
    onDrop: (e: DragEvent) => {
      const id = held.current;
      if (!id || !aim) return;
      e.preventDefault();
      const to = { id, ...aim };
      setPlaced(to);
      held.current = null;
      setFlying(null);
      setAim(null);
      live.hold(false);
      void run(() => live.ask('board.item.plan', { item_id: id, sprint_id: to.sprint, before: to.before }))
        .finally(() => setPlaced((was) => (was === to ? null : was)));
    },
  });
  const lift = (item: BoardItem) => (e: DragEvent) => {
    setCardDrag(e.dataTransfer, item.id);
    held.current = item.id;
    live.hold(true);
    setTimeout(() => { if (held.current === item.id) setFlying(item.id); }, 0);
  };
  const end = () => {
    if (!held.current) return;
    held.current = null;
    setFlying(null);
    setAim(null);
    live.hold(false);
  };
  const admin = board.you.admin;
  const hasActive = sprints.some((s) => s.state === 'active');
  const epics = items.filter((i) => kindOf(i) === 'epic');

  return (
    <div className="dv-cb-backlog" onDragEnd={end} onClick={opener(onOpen)}>
      <div className="dv-cb-bar">
        <label className="dv-cb-search">
          <Line path={LINE.search} />
          <input value={query} placeholder={t('search')} aria-label={t('search')} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <Chip name={t('planEpic')} text={epic ? names.get(epic) ?? '' : t('planEpic')} value={epic} onPick={setEpic}
          choices={[{ value: '', label: t('boardAny') }, ...epics.map((e) => ({ value: e.id, label: e.title, lead: <KindGlyph kind="epic" /> }))]}>
          {epic ? <><KindGlyph kind="epic" /><span className="t">{names.get(epic)}</span></> : <><span className="t">{t('planEpic')}</span><Line path={LINE.down} size={12} width={1.8} /></>}
        </Chip>
        {!!refused && <span role="alert" className="refused">{refused}</span>}
      </div>
      {list.map((s) => {
        const id = s.sprint?.id ?? '';
        const closed = shut[id] ?? (s.sprint?.state === 'planned' && s.items.length > 6);
        return (
          <section key={id || 'backlog'} className="dv-cb-sprint" data-sprint={id || 'backlog'} {...drop(id)}>
            <header>
              <button type="button" className="fold" aria-expanded={!closed} onClick={() => setShut((x) => ({ ...x, [id]: !closed }))}>
                <Line path={closed ? LINE.right : LINE.down} size={13} width={1.8} />
                <h2>{s.sprint ? s.sprint.name : t('boardBacklog')}</h2>
              </button>
              {!!s.sprint && <span className="meta">{span(s.sprint.start_at, s.sprint.end_at)}</span>}
              {!!s.sprint?.goal && <span className="goal">{s.sprint.goal}</span>}
              <span className="n">{s.items.length}</span>
              <span className="right">
                <Tally items={s.items} />
                {admin && s.sprint?.state === 'active' && (
                  <button type="button" className="dv-btn dv-btn--ghost dv-cb-small" onClick={() => onComplete(s.sprint!)}>{t('planCompleteSprint')}</button>
                )}
                {admin && s.sprint?.state === 'planned' && (
                  <button type="button" className={`dv-btn ${hasActive ? 'dv-btn--ghost' : 'dv-btn--primary'} dv-cb-small`} disabled={hasActive}
                    onClick={() => void run(() => live.ask('board.sprint.start', { sprint_id: s.sprint!.id }))}>{t('planStartSprint')}</button>
                )}
                {admin && !s.sprint && (
                  <button type="button" className="dv-btn dv-btn--ghost dv-cb-small" onClick={() => onEditSprint(null)}>{t('planCreateSprint')}</button>
                )}
                {admin && !!s.sprint && (
                  <More name={s.sprint.name} actions={[
                    { label: t('planEditSprint'), run: () => onEditSprint(s.sprint) },
                    ...(s.sprint.state === 'planned' ? [{ label: t('delete'), run: () => void run(() => live.ask('board.sprint.delete', { sprint_id: s.sprint!.id })) }] : []),
                  ]} />
                )}
              </span>
            </header>
            {!closed && (
              <div className="stack" data-aim={aim?.sprint === id && !aim.before ? 'end' : undefined}>
                {s.items.map((i) => (
                  <div key={i.id} className="slot" data-flying={flying === i.id || undefined}
                    data-aim={aim?.sprint === id && aim.before === i.id ? 'before' : undefined}>
                    <ItemRow item={i} epic={names.get(i.epic_id ?? '')} lift={mayLift(board.you, i)} onDragStart={lift(i)} />
                  </div>
                ))}
                {!s.items.length && <p className="empty" />}
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}

// ── Sprints ─────────────────────────────────────────────────────────────────

export function Sprints({ board, live, project, onComplete, onEditSprint }: PlanProps & {
  onComplete: (s: BoardSprint) => void;
  onEditSprint: (s: BoardSprint | null) => void;
}) {
  const sprints = sprintsOf(board, project);
  const [refused, setRefused] = useState('');
  const run = async (ask: () => Promise<unknown>) => {
    setRefused('');
    try { await ask(); } catch (e) { setRefused(refusal(e)); }
  };
  if (!sprints.length) return <EmptyState title={t('planNoSprints')} />;
  const admin = board.you.admin;
  const hasActive = sprints.some((s) => s.state === 'active');
  return (
    <div className="dv-cb-scroll">
      {!!refused && <p role="alert" className="refused">{refused}</p>}
      <table className="dv-cb-table">
        <thead><tr>
          <th>{t('planSprint')}</th><th>{t('planDates')}</th><th>{t('planGoal')}</th><th>{t('planProgress')}</th>
          <th>{t('planCarriedOver')}</th><th>{t('boardState')}</th><th aria-label={t('planMore')} />
        </tr></thead>
        <tbody>
          {sprints.map((s) => (
            <tr key={s.id} data-sprint={s.id}>
              <td className="name">{s.name}</td>
              <td className="mono">{span(s.start_at, s.end_at)}</td>
              <td className="goal">{s.goal}</td>
              <td><span className="progress"><Progress done={s.done} total={s.total} /><span className="mono">{s.done}/{s.total}</span></span></td>
              <td>{s.state === 'closed' ? s.carried ?? 0 : '–'}</td>
              <td><span className="dv-cb-state" data-state={s.state}>{t(s.state === 'active' ? 'planActive' : s.state === 'planned' ? 'planPlanned' : 'planClosed')}</span></td>
              <td className="more">
                {admin && <More name={s.name} actions={[
                  ...(s.state !== 'closed' ? [{ label: t('planEditSprint'), run: () => onEditSprint(s) }] : []),
                  ...(s.state === 'planned' && !hasActive ? [{ label: t('planStartSprint'), run: () => void run(() => live.ask('board.sprint.start', { sprint_id: s.id })) }] : []),
                  ...(s.state === 'active' ? [{ label: t('planCompleteSprint'), run: () => onComplete(s) }] : []),
                  ...(s.state === 'planned' ? [{ label: t('delete'), run: () => void run(() => live.ask('board.sprint.delete', { sprint_id: s.id })) }] : []),
                ]} />}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Make a sprint, or change one: its name, goal and days. */
export function SprintDialog({ board, live, project, sprint, onClose }: {
  board: BoardSnapshot; live: BoardLive; project: string; sprint: BoardSprint | null; onClose: () => void;
}) {
  const last = sprintsOf(board, project)[0];
  const start0 = sprint?.start_at ?? last?.end_at ?? now();
  const [name, setName] = useState(sprint?.name ?? '');
  const [goal, setGoal] = useState(sprint?.goal ?? '');
  const [start, setStart] = useState(minuteValue(start0).slice(0, 10));
  const [end, setEnd] = useState(minuteValue(sprint?.end_at ?? start0 + 14 * 86400).slice(0, 10));
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  const save = async () => {
    setBusy(true);
    setRefused('');
    const fields = { name, goal, start_at: fromValue(start), end_at: fromValue(end) };
    try {
      if (sprint) await live.ask('board.sprint.update', { sprint_id: sprint.id, ...fields });
      else await live.ask('board.sprint.create', { project_id: project, ...fields });
      onClose();
    } catch (e) { setRefused(refusal(e)); setBusy(false); }
  };
  return (
    <Modal onClose={onClose} width={520} align="top" raised pinned={busy}>
      <form role="dialog" aria-modal="true" aria-label={sprint ? t('planEditSprint') : t('planNewSprint')} className="dv-cb-new"
        onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div className="words">
          <input name="title" autoFocus autoComplete="off" maxLength={60} value={name}
            placeholder={sprint?.name ?? t('planNewSprint')} aria-label={t('planSprint')} onChange={(e) => setName(e.target.value)} />
          <input className="english" autoComplete="off" maxLength={200} value={goal} placeholder={t('planGoal')} aria-label={t('planGoal')}
            onChange={(e) => setGoal(e.target.value)} />
          <div className="dv-cb-dates">
            <label><span>{t('planStart')}</span><input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
            <label><span>{t('planEnd')}</span><input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
          </div>
        </div>
        <Foot refused={refused} disabled={busy} go={sprint ? t('save') : t('chatMenuCreate')} onCancel={onClose} />
      </form>
    </Modal>
  );
}

/** Close the active sprint, and say where what is not done goes. */
export function CompleteDialog({ board, live, sprint, onClose }: {
  board: BoardSnapshot; live: BoardLive; sprint: BoardSprint; onClose: () => void;
}) {
  const planned = sprintsOf(board, sprint.project_id).filter((s) => s.state === 'planned').sort((a, b) => a.seq - b.seq);
  const [to, setTo] = useState(planned[0]?.id ?? '');
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  const left = board.items.filter((i) => i.sprint_id === sprint.id && stateOf(i) !== 'done' && !i.cancelled).length;
  const go = async () => {
    setBusy(true);
    try { await live.ask('board.sprint.complete', { sprint_id: sprint.id, to }); onClose(); } catch (e) { setRefused(refusal(e)); setBusy(false); }
  };
  const target = planned.find((s) => s.id === to);
  return (
    <Modal onClose={onClose} width={480} align="top" raised pinned={busy}>
      <form role="dialog" aria-modal="true" aria-label={t('planCompleteSprint')} className="dv-cb-new"
        onSubmit={(e) => { e.preventDefault(); void go(); }}>
        <div className="words">
          <p className="said">{t('planCompleteNamed', { name: sprint.name })}</p>
          <p className="dv-cb-quiet">{t('planUnfinished', { n: left })}</p>
        </div>
        <div className="chips">
          <Chip name={t('planMoveTo')} text={target?.name ?? t('boardBacklog')} value={to} onPick={setTo}
            lead={<Line path={LINE.calendar} />}
            choices={[...planned.map((s) => ({ value: s.id, label: s.name })), { value: '', label: t('boardBacklog') }]} />
        </div>
        <Foot refused={refused} disabled={busy} go={t('planCompleteSprint')} onCancel={onClose} />
      </form>
    </Modal>
  );
}

// ── Roadmap ─────────────────────────────────────────────────────────────────

export function Roadmap({ board, project, onOpen, zoom }: PlanProps & { zoom: Zoom }) {
  const items = board.items.filter((i) => i.project_id === project);
  const sprints = sprintsOf(board, project);
  const epics = items.filter((i) => kindOf(i) === 'epic');
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const at = now();
  const rows = epics.map((e) => {
    const cards = items.filter((i) => i.epic_id === e.id);
    return { epic: e, cards, days: epicDays(e, cards, sprints) };
  });
  const first = Math.min(...rows.map((r) => r.days[0] ?? at));
  const w = useMemo(() => roadmapRange(at, zoom, Number.isFinite(first) ? first : null), [zoom, first]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!epics.length) return <EmptyState title={t('planNoEpics')} />;
  const marks = weeks(w);
  const months: { left: number; label: string }[] = [];
  for (const m of marks) {
    const d = new Date(m.at * 1000);
    const label = d.toLocaleDateString(locale(), { month: 'long' });
    if (!months.length || months[months.length - 1].label !== label) months.push({ left: m.left, label });
  }
  const today = bar(at, at, w);
  const timeline = (cells: ReactNode) => (
    <div className="track">
      {marks.map((m) => <i key={m.at} className="tick" style={{ left: `${m.left}%` }} />)}
      {!!today && <i className="today" style={{ left: `${today.left}%` }} />}
      {cells}
    </div>
  );
  return (
    <div className="dv-cb-roadmap dv-cb-panel flush" onClick={opener(onOpen)}>
      <div className="row head">
        <div className="name">{t('planEpics')}</div>
        <div className="track">
          {months.map((m) => <span key={m.label + m.left} className="month" style={{ left: `${m.left}%` }}>{m.label}</span>)}
          {marks.map((m) => <span key={m.at} className="day" style={{ left: `${m.left}%` }}>{new Date(m.at * 1000).getDate()}</span>)}
          {!!today && <span className="now" style={{ left: `${today.left}%` }}>{t('planToday')}</span>}
        </div>
      </div>
      {rows.map(({ epic, cards, days }) => {
        const b = bar(days[0], days[1], w);
        const p = epic.progress ?? { done: 0, total: cards.length };
        const pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
        const unfolded = !!open[epic.id];
        return (
          <div key={epic.id} className="group">
            <div className="row epic" data-item={epic.id}>
              <div className="name">
                <button type="button" className="fold" aria-expanded={unfolded} aria-label={epic.title}
                  onClick={() => setOpen((x) => ({ ...x, [epic.id]: !unfolded }))}>
                  <Line path={unfolded ? LINE.down : LINE.right} size={13} width={1.8} />
                </button>
                <KindGlyph kind="epic" /><span className="ref">{epic.ref}</span>
                <a className="t" href={pathTo(epic.id)}>{epic.title}</a><span className="pct">{pct}%</span>
              </div>
              {timeline(!!b && (
                <span className="bar" data-low={pct < 25 || undefined} style={{ left: `${b.left}%`, width: `${b.width}%` }}>
                  <i style={{ width: `${pct}%` }} /><b style={pct < 25 ? { paddingLeft: `calc(${pct}% + 8px)` } : undefined}>{p.done}/{p.total}</b>
                </span>
              ))}
            </div>
            {unfolded && cards.map((c) => {
              const [s, e] = daysOf(c, sprints);
              const cb = bar(s, e, w);
              const done = stateOf(c) === 'done';
              return (
                <div key={c.id} className="row child" data-item={c.id}>
                  <div className="name"><KindGlyph kind={kindOf(c)} /><span className="ref">{c.ref}</span><a className="t" href={pathTo(c.id)}>{c.title}</a></div>
                  {timeline(!!cb && <span className="bar thin" style={{ left: `${cb.left}%`, width: `${cb.width}%` }}>
                    <i style={{ width: done ? '100%' : stateOf(c) === 'in_progress' ? '50%' : '0%' }} /></span>)}
                </div>
              );
            })}
          </div>
        );
      })}
      <div className="row foot">
        <div className="name" />
        <div className="track">
          {sprints.map((s) => {
            const sb = bar(s.start_at, s.end_at, w);
            return sb && <span key={s.id} className="sprint" data-state={s.state} style={{ left: `${sb.left}%`, width: `${sb.width}%` }}>{s.name}</span>;
          })}
        </div>
      </div>
    </div>
  );
}

// ── Meetings ────────────────────────────────────────────────────────────────

export function Meetings({ board, live, project, onOpen, picked, onPick }: PlanProps & {
  picked: string | null; onPick: (id: string) => void;
}) {
  const meetings = meetingsOf(board, project);
  const meeting = meetings.find((m) => m.id === picked) ?? meetings[0] ?? null;
  if (!meeting) return <EmptyState title={t('planNoMeetings')} />;
  return (
    <div className="dv-cb-meetings">
      <nav aria-label={t('planMeetings')}>
        {meetings.map((m) => (
          <button key={m.id} type="button" aria-current={m.id === meeting.id || undefined} onClick={() => onPick(m.id)}>
            <b>{m.title}</b><span className="meta">{moment(m.at)}</span>
          </button>
        ))}
      </nav>
      <MeetingPage key={meeting.id} board={board} live={live} meeting={meeting} onOpen={onOpen} />
    </div>
  );
}

function MeetingPage({ board, live, meeting, onOpen }: {
  board: BoardSnapshot; live: BoardLive; meeting: BoardMeeting; onOpen: (id: string) => void;
}) {
  const [refused, setRefused] = useState('');
  const [title, setTitle] = useState(meeting.title);
  const people = new Map(board.people.map((p) => [p.key, p.name]));
  const sprints = sprintsOf(board, meeting.project_id).filter((s) => s.state !== 'closed' || s.id === meeting.sprint_id);
  const sprint = sprints.find((s) => s.id === meeting.sprint_id);
  const may = board.you.admin || meeting.created_by === board.you.key || meeting.attendees.includes(board.you.key);
  const run = async (data: Record<string, unknown>, type = 'board.meeting.entry') => {
    setRefused('');
    try { await live.ask(type, { meeting_id: meeting.id, ...data }); } catch (e) { setRefused(refusal(e)); }
  };
  const item = (id: string) => board.items.find((i) => i.id === id);
  return (
    <section className="dv-cb-panel dv-cb-meeting">
      <header>
        {may ? (
          <input className="title" value={title} aria-label={t('boardTitle')} maxLength={120}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={() => { if (title.trim() && title !== meeting.title) void run({ title }, 'board.meeting.update'); }} />
        ) : <h2 className="title">{meeting.title}</h2>}
        <span className="meta">{moment(meeting.at)}</span>
        <span className="right">
          {may && <More name={meeting.title} actions={[{ label: t('delete'), run: () => void run({}, 'board.meeting.delete') }]} />}
        </span>
      </header>
      <div className="facts">
        <div><span className="k">{t('planAttendees')}</span>
          {may ? (
            <Chip name={t('planAttendees')} text="" value={meeting.attendees}
              onPick={(k) => void run({ attendees: meeting.attendees.includes(k) ? meeting.attendees.filter((x) => x !== k) : [...meeting.attendees, k] }, 'board.meeting.update')}
              choices={board.people.map((p) => ({ value: p.key, label: p.name, lead: <WhoMark value={p.key} name={p.name} size={20} /> }))}>
              <People keys={meeting.attendees} people={board.people} />{!meeting.attendees.length && <Line path={LINE.plus} />}
            </Chip>
          ) : <People keys={meeting.attendees} people={board.people} />}
        </div>
        <div><span className="k">{t('planSprint')}</span>
          {may ? (
            <Chip name={t('planSprint')} text={sprint?.name ?? t('none')} value={meeting.sprint_id} lead={<Line path={LINE.calendar} />}
              onPick={(v) => void run({ sprint_id: v }, 'board.meeting.update')}
              choices={[{ value: '', label: t('none') }, ...sprints.map((s) => ({ value: s.id, label: s.name }))]} />
          ) : <span>{sprint?.name ?? t('none')}</span>}
        </div>
      </div>
      <h3>{t('planTalkingPoints')} <span className="n">{meeting.points.length}</span></h3>
      <ul className="dv-cb-points">
        {meeting.points.map((p) => (
          <li key={p.id} data-done={p.done || undefined}>
            <input type="checkbox" checked={p.done} disabled={!may} aria-label={p.text}
              onChange={() => void run({ list: 'points', op: 'update', entry_id: p.id, done: !p.done })} />
            <span className="t">{p.text}</span>
            {!!p.who && <WhoMark value={p.who} name={people.get(p.who) ?? p.who} size={22} />}
            {may && <button type="button" className="x" aria-label={t('remove')}
              onClick={() => void run({ list: 'points', op: 'remove', entry_id: p.id })}><Line path={LINE.cross} size={12} /></button>}
          </li>
        ))}
      </ul>
      {may && <AddLine placeholder={t('planAddPoint')} onAdd={(text) => run({ list: 'points', op: 'add', text, who: board.you.key })} />}
      <h3>{t('planDecisions')} <span className="n">{meeting.decisions.length}</span></h3>
      <ul className="dv-cb-points decisions">
        {meeting.decisions.map((d) => {
          const card = d.item_id ? item(d.item_id) : undefined;
          return (
            <li key={d.id}>
              <Line path={LINE.check} />
              <span className="t">{d.text}</span>
              {card ? (
                <button type="button" className="dv-cb-chip" onClick={() => onOpen(card.id)}>
                  <KindGlyph kind={kindOf(card)} /><span className="t mono">{card.ref}</span>
                </button>
              ) : !d.item_id && may ? (
                <button type="button" className="dv-cb-chip" onClick={() => void run({ entry_id: d.id }, 'board.meeting.card')}>
                  <Line path={LINE.plus} /><span className="t">{t('planMakeCard')}</span>
                </button>
              ) : null}
              {may && <button type="button" className="x" aria-label={t('remove')}
                onClick={() => void run({ list: 'decisions', op: 'remove', entry_id: d.id })}><Line path={LINE.cross} size={12} /></button>}
            </li>
          );
        })}
      </ul>
      {may && <AddLine placeholder={t('planAddDecision')} onAdd={(text) => run({ list: 'decisions', op: 'add', text })} />}
      {!!refused && <p role="alert" className="refused">{refused}</p>}
    </section>
  );
}

function AddLine({ placeholder, onAdd }: { placeholder: string; onAdd: (text: string) => Promise<void> }) {
  const [text, setText] = useState('');
  return (
    <form className="dv-cb-addline" onSubmit={(e) => {
      e.preventDefault();
      const v = text.trim();
      if (!v) return;
      setText('');
      void onAdd(v);
    }}>
      <Line path={LINE.plus} />
      <input value={text} maxLength={300} placeholder={placeholder} aria-label={placeholder} onChange={(e) => setText(e.target.value)} />
    </form>
  );
}

/** Write a meeting down: its title, when, its sprint, and who is at it. */
export function MeetingDialog({ board, live, project, onMade, onClose }: {
  board: BoardSnapshot; live: BoardLive; project: string; onMade: (id: string) => void; onClose: () => void;
}) {
  const sprints = sprintsOf(board, project).filter((s) => s.state !== 'closed');
  const [title, setTitle] = useState(t('planWeeklyPlanning'));
  const [at, setAt] = useState(() => {
    const d = new Date();
    d.setMinutes(0, 0, 0);
    d.setHours(d.getHours() + 1);
    return minuteValue(d.getTime() / 1000);
  });
  const [sprint, setSprint] = useState(sprints.find((s) => s.state === 'active')?.id ?? '');
  const [who, setWho] = useState<string[]>([board.you.key]);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  const make = async () => {
    setBusy(true);
    try {
      const { meeting } = await live.ask<{ meeting: BoardMeeting }>('board.meeting.create', {
        project_id: project, title, at: fromValue(at), sprint_id: sprint, attendees: who });
      onMade(meeting.id);
      onClose();
    } catch (e) { setRefused(refusal(e)); setBusy(false); }
  };
  const names = new Map(board.people.map((p) => [p.key, p.name]));
  return (
    <Modal onClose={onClose} width={560} align="top" raised pinned={busy}>
      <form role="dialog" aria-modal="true" aria-label={t('planNewMeeting')} className="dv-cb-new"
        onSubmit={(e) => { e.preventDefault(); void make(); }}>
        <div className="words">
          <input name="title" autoFocus autoComplete="off" maxLength={120} value={title} aria-label={t('boardTitle')}
            onChange={(e) => setTitle(e.target.value)} />
          <div className="dv-cb-dates">
            <label><span>{t('planWhen')}</span><input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></label>
          </div>
        </div>
        <div className="chips">
          <Chip name={t('planSprint')} text={sprints.find((s) => s.id === sprint)?.name ?? t('none')} value={sprint} onPick={setSprint}
            lead={<Line path={LINE.calendar} />} choices={[{ value: '', label: t('none') }, ...sprints.map((s) => ({ value: s.id, label: s.name }))]} />
          <Chip name={t('planAttendees')} text={who.map((k) => names.get(k) ?? k).join(', ') || t('planAttendees')} value={who}
            onPick={(k) => setWho((w) => (w.includes(k) ? w.filter((x) => x !== k) : [...w, k]))}
            choices={board.people.map((p) => ({ value: p.key, label: p.name, lead: <WhoMark value={p.key} name={p.name} size={20} /> }))} />
        </div>
        <Foot refused={refused} disabled={busy || !title.trim()} go={t('chatMenuCreate')} onCancel={onClose} />
      </form>
    </Modal>
  );
}

/** The sprint picker over the Board tab. */
export function SprintPicker({ sprints, value, onPick }: {
  sprints: readonly BoardSprint[]; value: BoardSprint | null; onPick: (id: string) => void;
}) {
  const open = sprints.filter((s) => s.state !== 'closed');
  if (!open.length) return null;
  return (
    <Chip name={t('planSprint')} text={value?.name ?? t('planAllItems')} value={value?.id ?? '*'} onPick={onPick}
      lead={<Line path={LINE.calendar} />}
      choices={[...open.map((s) => ({ value: s.id, label: s.name, lead: <StateGlyph icon={s.state === 'active' ? 'progress' : 'queued'} /> })),
        { value: '*', label: t('planAllItems') }]} />
  );
}
