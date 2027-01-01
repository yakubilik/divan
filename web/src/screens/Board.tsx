/** The company board of the computer picked in the panel: one board everybody
 *  who shares that computer reads, its people's items and the agent's, drawn
 *  from the daemon's `board.*` requests.
 *
 *  Plain on purpose: names, ids, titles, labels and counts, and no sentence
 *  anywhere but "Waiting for you" on a row. A card is dense, as a Jira card is:
 *  its title first, one grey line of labels under it, and a foot with its kind
 *  and its ref on the left and its state, how urgent it is and who has it (a
 *  round mark: a letter for a person, a glyph in a ring for the agent) on the
 *  right; the amber edge and dot are for the one thing that waits for somebody.
 *  Five columns, In review between In progress and Done. A press on it opens the
 *  item over the board (`components/BoardPeek.tsx`), which is in the address;
 *  the board stays as it is underneath.
 *
 *  What belongs where, in what order, behind which icon and who may move it is
 *  `lib/board.ts`; what has been heard from the computer and what is still on
 *  its way is `lib/board-live.ts`. Here is only the drawing and the drag.
 */
import { memo, useEffect, useMemo, useRef, useState, type DragEvent, type MouseEvent } from 'react';
import { BoardCreate } from '../components/BoardCreate';
import { Crumbs } from '../components/BoardCrumbs';
import { KindMark, LINE, Line, Needs, PriorityGlyph, PriorityMark, StateGlyph, StateMark, Waiting, Who } from '../components/BoardMarks';
import { DisplayMenu, FiltersMenu, ViewToggle } from '../components/BoardMenus';
import { BoardOpenPeek } from '../components/BoardOpenPeek';
import { BoardPeek, pathTo } from '../components/BoardPeek';
import {
  Backlog, CompleteDialog, MeetingDialog, Meetings, Roadmap, SprintDialog, SprintPicker, Sprints, Summary,
} from '../components/BoardPlan';
import {
  COLUMN_ICON, LIST_STATES, face, groupsOf, labelsFor, landing, listed, mayLift, needsSomebody, priorityName, stateIcon,
  stateName,
  type BoardGroup, type BoardProperty, type BoardState,
} from '../lib/board';
import { useBoardLive, type BoardLive } from '../lib/board-live';
import { hasCardDrag, setCardDrag } from '../lib/dnd';
import { hostName, useFleet } from '../lib/fleet';
import { t } from '../lib/i18n';
import { boardPrefs, usePrefs, type BoardPrefs } from '../lib/prefs';
import { ALL, TABS, boardSprint, kindOf, kindPage, meetingsOf, onBoard, sprintsOf, tabName, type BoardTab } from '../lib/plan';
import type { BoardItem, BoardKind, BoardSnapshot, BoardSprint } from '../lib/protocol';
import { dialable } from '../lib/ws';
import { T } from '../lib/theme';
import { EmptyState, Monogram } from '../ui/divan';

/** Tried and not answering, which is not the same as not asked yet, and kept
 *  through the redials that follow, as on a product's Plane (`Plane.tsx`). */
function useAway(key: string): boolean {
  const status = useFleet((s) => {
    const slot = s.hosts[key];
    if (!slot) return '';
    return !slot.cfg.via && !dialable(slot.cfg.host) ? 'idle' : slot.status;
  });
  const failed = status === 'offline' || status === 'unauthorized';
  const [away, setAway] = useState(failed);
  if (failed && !away) setAway(true);
  if ((status === 'online' || status === 'idle') && away) setAway(false);
  return away;
}

interface Opening {
  /** The item open over the board, as the address names it. */
  open: string | null;
  onOpen: (id: string | null) => void;
  /** Something of the panel's own is open over the page. */
  covered?: boolean;
  /** The page the agent's ticket has of its own. */
  onExpand: (item: BoardItem, slug: string) => void;
}

export function Board({ hostKey, ...opening }: { hostKey: string } & Opening) {
  const live = useBoardLive(hostKey, opening.open);
  const away = useAway(hostKey);
  const name = useFleet((s) => (s.hosts[hostKey] ? hostName(s.hosts[hostKey]) : '')) || t('screenThatComputer');
  // Where there is nothing to draw the computer is still said, and still changed, on the line over it.
  const bare = (page: React.ReactNode) => (
    <div className="dv-cb"><div className="dv-cb-main"><Crumbs hostKey={hostKey} />{page}</div></div>
  );
  if (live.none === 'old') {
    return bare(<EmptyState title={t('planeNoBoardOn', { name })} body={t('overviewTheDaemonOnThe')} />);
  }
  if (!live.board) {
    return away || live.none
      ? bare(<EmptyState title={t('planeNoAnswerFrom', { v1: name })} body={t('planeItsBoardShowsHere')} />)
      : bare(<div style={{ flex: 1 }} data-board="loading" />);
  }
  if (!live.board.projects.length) return bare(<EmptyState title={t('overviewNoProductsYet')} />);
  return <Drawn hostKey={hostKey} name={name} offline={away || live.none === 'failed'} live={live} board={live.board} {...opening} />;
}

function Drawn({ hostKey, name, offline, live, board, open, onOpen, covered, onExpand }: {
  hostKey: string; name: string; offline: boolean; live: BoardLive; board: BoardSnapshot;
} & Opening) {
  const stored = usePrefs((s) => s.boards[hostKey]);
  const prefs = useMemo(() => boardPrefs(stored), [stored]);
  const set = (patch: Partial<BoardPrefs>) => usePrefs.getState().setBoard(hostKey, patch);
  const [creating, setCreating] = useState<{ in: BoardState | null; kind?: BoardKind } | null>(null);
  const [sprintEdit, setSprintEdit] = useState<{ sprint: BoardSprint | null } | null>(null);
  const [completing, setCompleting] = useState<BoardSprint | null>(null);
  const [meeting, setMeeting] = useState(false);
  /** One of what the product is waiting on, open over the page. */
  const [waitingOn, setWaitingOn] = useState<string | null>(null);

  const projects = listed(board.projects, board.items);
  const project = projects.find((p) => p.id === prefs.project) ?? projects[0] ?? board.projects[0];
  const sprints = sprintsOf(board, project.id);
  const sprint = boardSprint(prefs.sprint, sprints);
  const tab: BoardTab = prefs.tab;
  // The Board tab: the sprint it shows, and never an epic, which is the roadmap's.
  const mine = useMemo(() => board.items.filter((i) => i.project_id === project.id && onBoard(i)
    && (!sprint || i.sprint_id === sprint.id)), [board.items, project.id, sprint]);
  const { groups, cancelled } = useMemo(
    () => groupsOf(mine, project.id, prefs.filter, prefs.order), [mine, project.id, prefs.filter, prefs.order]);
  const drag = useDrag(board, groups, prefs, live);

  const item = open ? board.items.find((i) => i.id === open) ?? live.opened?.detail?.item : null;
  // A link to an item of another product opens it over that product's board.
  const arrived = useRef(false);
  useEffect(() => {
    if (arrived.current || (open && !item)) return;
    arrived.current = true;
    if (item && item.project_id !== project.id && projects.some((p) => p.id === item.project_id)) set({ project: item.project_id });
  }, [open, item]); // eslint-disable-line react-hooks/exhaustive-deps
  // Closed, the board is under the hand again where it was.
  const was = useRef(open);
  useEffect(() => {
    if (was.current && !open) document.querySelector<HTMLElement>(`[data-item="${CSS.escape(was.current)}"] a`)?.focus({ preventScroll: true });
    was.current = open;
  }, [open]);
  const pick = (e: MouseEvent) => {
    // A press that asks for another tab is the link's own.
    if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const el = (e.target as HTMLElement).closest<HTMLElement>('[data-item]');
    if (!el) return;
    e.preventDefault();
    onOpen(el.dataset.item!);
  };
  /** Under the open item or the new-item box nothing is pressed, tabbed to or
   *  read out. */
  const under = open || waitingOn || creating ? { inert: '' } : {};

  const faces = { board, unfiled: live.unfiled, hidden: prefs.hidden, drag, pick };
  const plan = { board, live, project: project.id, onOpen: (id: string) => onOpen(id) };
  const admin = board.you.admin;
  /** The page's one primary button: a plus and what it makes. On a phone the
   *  word can go (the stylesheet) and the label stays its name. */
  const add = (label: string, run: () => void) => (
    <button type="button" className="dv-btn dv-btn--primary dv-cb-add" aria-label={label} onClick={run}>
      <Line path={LINE.plus} width={1.8} /><span className="lbl">{label}</span>
    </button>
  );
  // A tab with nothing in it says so in its own box, with its one action there.
  const bare = {
    sprints: !sprints.length, roadmap: !board.items.some((i) => i.project_id === project.id && kindOf(i) === 'epic'),
    meetings: !meetingsOf(board, project.id).length,
  };
  return (
    <div className="dv-cb" data-board="" data-layout={prefs.layout} data-tab={tab}>
      <main className="dv-cb-main" {...under}>
        <Crumbs hostKey={hostKey} projects={projects} project={project} onProject={(id) => set({ project: id })} />
        <header className="dv-cb-top">
          <span title={project.key}><Monogram name={project.name} size={32} /></span>
          <h1>{project.name}</h1>
          {tab === 'sprints' ? (admin && !bare.sprints && add(t('planNewSprint'), () => setSprintEdit({ sprint: null })))
            : tab === 'roadmap' ? (!bare.roadmap && add(t('planEpic'), () => setCreating({ in: null, kind: 'epic' })))
              : tab === 'meetings' ? (!bare.meetings && add(t('planNewMeeting'), () => setMeeting(true)))
                : add(t('boardNewItem'), () => setCreating({ in: null }))}
        </header>
        <nav className="dv-cb-tabs" aria-label={project.name}>
          {TABS.map((k) => (
            <button key={k} type="button" aria-current={k === tab ? 'page' : undefined} onClick={() => set({ tab: k })}>{tabName(k)}</button>
          ))}
        </nav>
        {/* Under the tabs, as Jira's toolbar is: what narrows the page on the left, how it is read on the right. */}
        {tab === 'board' && (
          <div className="dv-cb-tools">
            <div className="start">
              <SprintPicker sprints={sprints} value={sprint} onPick={(id) => set({ sprint: id === ALL ? ALL : id })} />
              <FiltersMenu filter={prefs.filter} items={mine} people={board.people} onChange={(filter) => set({ filter })} />
            </div>
            <div className="end">
              <DisplayMenu order={prefs.order} hidden={prefs.hidden}
                onOrder={(order) => set({ order })} onHidden={(hidden) => set({ hidden })} />
              <ViewToggle value={prefs.layout} onPick={(layout) => set({ layout })} />
            </div>
          </div>
        )}
        {tab === 'roadmap' && !bare.roadmap && (
          <div className="dv-cb-tools">
            <div className="end">
              <div className="dv-cb-zoom" role="radiogroup" aria-label={t('planRoadmap')}>
                {(['weeks', 'months'] as const).map((z) => (
                  <button key={z} type="button" role="radio" aria-checked={prefs.zoom === z} onClick={() => set({ zoom: z })}>
                    {t(z === 'weeks' ? 'planWeeks' : 'planMonths')}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
        {offline && (
          <p role="status" data-board-offline="" className="dv-meta" style={{ margin: '10px 0 0', color: T.amber }}>
            {t('machineIsNotAnswering', { name })}
          </p>
        )}
        {!!live.refused && <p role="alert" className="dv-meta" style={{ color: 'var(--red)', margin: '0 24px 8px' }}>{live.refused}</p>}
        <div className="dv-cb-page">
          {tab === 'summary' && <Summary key={project.id} {...plan} onComplete={setCompleting} onOpenItem={setWaitingOn}
            onKind={(kind) => set(kindPage(kind))}
            onMeeting={(id) => set({ tab: 'meetings', meeting: id })} />}
          {tab === 'backlog' && <Backlog key={project.id} {...plan} filter={prefs.filter} onComplete={setCompleting}
            onEditSprint={(s) => setSprintEdit({ sprint: s })}
            filters={<FiltersMenu filter={prefs.filter} items={board.items.filter((i) => i.project_id === project.id)} people={board.people}
              onChange={(filter) => set({ filter })} />} />}
          {tab === 'sprints' && <Sprints key={project.id} {...plan} onComplete={setCompleting} onEditSprint={(s) => setSprintEdit({ sprint: s })}
            action={admin && add(t('planNewSprint'), () => setSprintEdit({ sprint: null }))} />}
          {tab === 'roadmap' && <Roadmap key={project.id} {...plan} zoom={prefs.zoom} action={add(t('planEpic'), () => setCreating({ in: null, kind: 'epic' }))} />}
          {tab === 'meetings' && <Meetings key={project.id} {...plan} picked={prefs.meeting} onPick={(id) => set({ meeting: id })}
            action={add(t('planNewMeeting'), () => setMeeting(true))} />}
          {tab === 'board' && (prefs.layout === 'kanban'
            ? <Kanban key={project.id} groups={groups} cancelled={cancelled} onAdd={(state) => setCreating({ in: state })} {...faces} />
            : <List key={project.id} groups={groups} cancelled={cancelled} {...faces} />)}
        </div>
      </main>
      {!!open && (
        <BoardPeek key={open} hostKey={hostKey} id={open} board={board} live={live} why={item ? refusedWhy(item, live.unfiled) : undefined}
          covered={!!covered} onClose={() => onOpen(null)} onExpand={onExpand} />
      )}
      {!!waitingOn && !open && (
        <BoardOpenPeek key={waitingOn} hostKey={hostKey} id={waitingOn} board={board} covered={!!covered} onClose={() => setWaitingOn(null)} />
      )}
      {!!creating && (
        <BoardCreate board={board} project={project.id} column={creating.in} kind={creating.kind}
          sprint={tab === 'board' && sprint ? sprint.id : ''} onCreate={live.create} onClose={() => setCreating(null)} />
      )}
      {!!sprintEdit && <SprintDialog board={board} live={live} project={project.id} sprint={sprintEdit.sprint} onClose={() => setSprintEdit(null)} />}
      {!!completing && <CompleteDialog board={board} live={live} sprint={completing} onClose={() => setCompleting(null)} />}
      {meeting && <MeetingDialog board={board} live={live} project={project.id} onMade={(id) => set({ meeting: id, tab: 'meetings' })}
        onClose={() => setMeeting(false)} />}
    </div>
  );
}

// ── the drag ────────────────────────────────────────────────────────────────

/** Where a card in the air would go: in front of one, or at the end. */
interface Aim { state: BoardState; before: string | null }

interface Drag {
  /** The card in the air. */
  id: string | null;
  aim: Aim | null;
  /** The order is made by hand, so a drop has a place and not only a column. */
  placed: boolean;
  root: { onDragStart: (e: DragEvent) => void; onDragEnd: () => void };
  over: (state: BoardState) => {
    onDragOver: (e: DragEvent) => void; onDragLeave: (e: DragEvent) => void; onDrop: (e: DragEvent) => void;
  };
}

/** The browser's own drag, caught on the board and on its columns rather than
 *  on each card. While a card is in the air nothing is taken from the computer
 *  (`hold`), and the line that shows where it would go takes no room: until it
 *  is let go, nothing on the board has moved. */
function useDrag(board: BoardSnapshot, groups: BoardGroup[], prefs: BoardPrefs, live: BoardLive): Drag {
  const [id, setId] = useState<string | null>(null);
  const [aim, setAim] = useState<Aim | null>(null);
  const held = useRef<string | null>(null);

  const end = () => {
    if (!held.current) return;
    held.current = null;
    setId(null);
    setAim(null);
    live.hold(false);
  };
  /** The drop this would be, or null where letting go moves nothing. */
  const read = (e: DragEvent, state: BoardState) => {
    const item = hasCardDrag(e.dataTransfer) && board.items.find((i) => i.id === held.current);
    if (!item) return null;
    const rows = [...e.currentTarget.querySelectorAll<HTMLElement>('[data-stack] > [data-item]')]
      .filter((el) => el.dataset.item !== item.id);
    const under = rows.find((el) => {
      const r = el.getBoundingClientRect();
      return e.clientY < r.top + r.height / 2;
    });
    const before = under?.dataset.item ?? null;
    const drawn = groups.find((g) => g.state === state)?.items ?? [];
    const move = landing(item, state, drawn, before, prefs.order);
    return move && { move, aim: { state, before } };
  };

  return {
    id, aim, placed: prefs.order === 'manual',
    root: {
      onDragStart: (e) => {
        const el = (e.target as HTMLElement).closest?.<HTMLElement>('[data-item]');
        const item = el && board.items.find((i) => i.id === el.dataset.item);
        if (!item || !mayLift(board.you, item)) return;
        setCardDrag(e.dataTransfer, item.id);
        held.current = item.id;
        live.hold(true);
        // After the browser has taken its picture of the card.
        setTimeout(() => { if (held.current === item.id) setId(item.id); }, 0);
      },
      onDragEnd: end,
    },
    over: (state) => ({
      onDragOver: (e) => {
        if (!hasCardDrag(e.dataTransfer)) return;
        const to = read(e, state);
        if (to) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; }
        setAim((was) => (was?.state === to?.aim.state && was?.before === to?.aim.before ? was : to?.aim ?? null));
      },
      onDragLeave: (e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setAim((was) => (was?.state === state ? null : was));
      },
      onDrop: (e) => {
        const to = read(e, state);
        if (!to) return;
        e.preventDefault();
        void live.move(to.move);
        // The card is drawn in its new column from here on, so the element the
        // browser would say `dragend` to is gone.
        end();
      },
    }),
  };
}

/** The line over or under a row while a card is above it: in front of the one
 *  it would push down, or after the last. */
function aimOn(drag: Drag, state: BoardState, items: readonly BoardItem[], item: BoardItem): 'before' | 'after' | undefined {
  const { aim } = drag;
  if (!aim || !drag.placed || aim.state !== state) return undefined;
  if (aim.before) return aim.before === item.id ? 'before' : undefined;
  return items.filter((i) => i.id !== drag.id).at(-1)?.id === item.id ? 'after' : undefined;
}

/** …and the column itself where there is no row to say it on, or no places. */
const aimsAt = (drag: Drag, state: BoardState, items: readonly BoardItem[]): true | undefined => (
  (drag.aim?.state === state && (!drag.placed || !items.some((i) => i.id !== drag.id))) || undefined);

// ── one item ────────────────────────────────────────────────────────────────

interface Faces {
  board: BoardSnapshot;
  unfiled: Record<string, string>;
  hidden: BoardProperty[];
  drag: Drag;
  /** A press somewhere on the board: on an item, it opens that one. */
  pick: (e: MouseEvent) => void;
}

interface FaceProps {
  item: BoardItem;
  hidden: BoardProperty[];
  lift: boolean;
  /** Who the amber is about: the admin, who answers and approves… */
  admin: string;
  /** …and whether that is whoever is looking. */
  mine: boolean;
  /** Why the queue was not asked to start it, when it was not. */
  why?: string;
  flying?: boolean;
  aim?: 'before' | 'after';
}

/** Drawn again only when something it draws has changed. */
const same = (a: FaceProps, b: FaceProps): boolean => (
  (a.item === b.item || (a.item.id === b.item.id && face(a.item) === face(b.item)))
  && a.hidden === b.hidden && a.lift === b.lift && a.admin === b.admin && a.mine === b.mine && a.why === b.why
  && a.flying === b.flying && a.aim === b.aim);

/** Given to the queue and not taken: said on the icon while the item stands in
 *  In progress with nothing running. */
const refusedWhy = (item: BoardItem, unfiled: Record<string, string>): string | undefined => (
  item.status !== 'running' ? unfiled[item.id] : undefined);

const propsFor = ({ board, unfiled, hidden, drag }: Faces, item: BoardItem, state?: BoardState, items: readonly BoardItem[] = []): FaceProps => ({
  item, hidden, lift: mayLift(board.you, item), admin: board.admin.name, mine: board.you.admin, why: refusedWhy(item, unfiled),
  flying: drag.id === item.id || undefined, aim: state && aimOn(drag, state, items, item),
});

const rowOf = ({ item, lift, flying, aim }: FaceProps) => ({
  'data-item': item.id, 'data-flying': flying, 'data-aim': aim, 'data-needs': needsSomebody(item) || undefined,
  'data-over': item.cancelled || item.column === 'done' || undefined, draggable: lift || undefined,
});

/** Its title is the link to it, laid over the whole of its card or its row. */
const Title = ({ item }: { item: BoardItem }) => (
  <h3><a href={pathTo(item.id)} draggable={false}>{item.title}</a></h3>
);

/** How many characters of labels one line has room for: a card's grey line, a
 *  list row's chips. */
const ROOM = { card: 34, row: 44 };

function Labels({ labels, room }: { labels: string[]; room: number }) {
  const { shown, more } = labelsFor(labels, room);
  return (
    <>
      {shown.map((l) => <span key={l} className="label" title={l}>{l}</span>)}
      {more > 0 && <span className="label more" title={labels.slice(-more).join(', ')}>+{more}</span>}
    </>
  );
}

/** Its title; its labels as one grey line, where it has any; and a foot with
 *  its kind and ref on the left, and what waits, its state, how urgent and who
 *  on the right. The marks have no circle round them. A finished item says
 *  less: no labels and no priority, and a quieter face (the stylesheet). */
const Card = memo(function Card(p: FaceProps) {
  const { item, hidden, admin, why } = p;
  const over = item.cancelled || item.column === 'done';
  const labels = !over && !hidden.includes('labels') && item.labels.length > 0;
  return (
    <article className="dv-cb-card" {...rowOf(p)}>
      <Title item={item} />
      {labels && <p className="labels" title={item.labels.join(', ')}><Labels labels={item.labels} room={ROOM.card} /></p>}
      <div className="foot">
        <KindMark kind={kindOf(item)} />
        <span className="ref">{item.ref}</span>
        <span className="end">
          <Needs item={item} admin={admin} />
          <StateMark icon={why ? 'stuck' : stateIcon(item)} why={why} />
          {!over && !hidden.includes('priority') && <PriorityMark priority={item.priority} />}
          {!hidden.includes('assignee') && <Who item={item} />}
        </span>
      </div>
    </article>
  );
}, same);

const Row = memo(function Row(p: FaceProps) {
  const { item, hidden, admin, mine, why } = p;
  const priority = `${t('boardPriority')}: ${priorityName(item.priority)}`;
  return (
    <article className="dv-cb-row" {...rowOf(p)}>
      {!hidden.includes('priority') && (
        <span role="img" aria-label={priority} title={priority} className="pri"><PriorityGlyph priority={item.priority} /></span>
      )}
      <StateMark icon={why ? 'stuck' : stateIcon(item)} why={why} />
      <span className="ref">{item.ref}</span>
      <Title item={item} />
      <Waiting item={item} admin={admin} mine={mine} />
      <span className="end">
        {!hidden.includes('labels') && <Labels labels={item.labels} room={ROOM.row} />}
        {!hidden.includes('assignee') && <Who item={item} />}
      </span>
    </article>
  );
}, same);

// ── the two ways of reading it ──────────────────────────────────────────────

/** A state's name and how many are in it, and its + where it has one. A kanban
 *  lane's has no mark; a list group's has the state's own. */
function Head({ group, onAdd, mark = true }: { group: BoardGroup; onAdd?: () => void; mark?: boolean }) {
  const name = stateName(group.state);
  return (
    <div className="dv-cb-head">
      {mark && <StateGlyph icon={COLUMN_ICON[group.state]} />}
      <h2>{name}</h2>
      <span className="n">{group.items.length}</span>
      {!!onAdd && (
        <button type="button" aria-label={t('boardAddTo', { name })} title={t('boardAddTo', { name })} onClick={onAdd}>
          <Line path={LINE.plus} size={16} width={1.6} />
        </button>
      )}
    </div>
  );
}

/** What the queue cancelled and what the admin turned down, put away under
 *  Done until somebody asks for them. */
function Cancelled({ items, children }: { items: BoardItem[]; children: () => React.ReactNode }) {
  const [open, setOpen] = useState(false);
  if (!items.length) return null;
  return (
    <>
      <button type="button" className="dv-cb-cancelled" aria-expanded={open} onClick={() => setOpen(!open)}>
        {t('boardCancelled')}<span className="n">{items.length}</span><Line path={LINE.down} size={14} width={1.6} />
      </button>
      {open && children()}
    </>
  );
}

interface LayoutProps extends Faces { groups: BoardGroup[]; cancelled: BoardItem[] }

function Kanban({ groups, cancelled, onAdd, ...faces }: LayoutProps & { onAdd: (state: BoardState) => void }) {
  const { drag } = faces;
  return (
    <div className="dv-cb-kanban" {...drag.root} onClick={faces.pick}>
      <div className="cols">
        {groups.map((g) => (
          <section key={g.state} className="dv-cb-col" data-state={g.state} aria-label={stateName(g.state)} {...drag.over(g.state)}>
            {/* The queue opens a ticket on a move into In progress and takes it to review by itself: nothing is made there by hand. */}
            <Head group={g} mark={false} onAdd={g.state === 'review' ? undefined : () => onAdd(g.state)} />
            {/* Each column scrolls by itself, and the browser keeps its place
                when a card above the ones being read comes or goes. */}
            <div className="cards">
              <div className="stack" data-stack="" data-aim={aimsAt(drag, g.state, g.items)}>
                {g.items.map((i) => <Card key={i.id} {...propsFor(faces, i, g.state, g.items)} />)}
              </div>
              {g.state === 'done' && (
                <Cancelled items={cancelled}>
                  {() => <div className="stack">{cancelled.map((i) => <Card key={i.id} {...propsFor(faces, i)} />)}</div>}
                </Cancelled>
              )}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

function List({ groups, cancelled, ...faces }: LayoutProps) {
  const { drag } = faces;
  return (
    <div className="dv-cb-list" {...drag.root} onClick={faces.pick}>
      <div className="groups">
        {LIST_STATES.map((state) => groups.find((g) => g.state === state)!).map((g) => (
          <section key={g.state} data-state={g.state} aria-label={stateName(g.state)} {...drag.over(g.state)}>
            <Head group={g} />
            <div className="stack" data-stack="" data-aim={aimsAt(drag, g.state, g.items)}>
              {g.items.map((i) => <Row key={i.id} {...propsFor(faces, i, g.state, g.items)} />)}
            </div>
          </section>
        ))}
        <Cancelled items={cancelled}>
          {() => <div className="stack">{cancelled.map((i) => <Row key={i.id} {...propsFor(faces, i)} />)}</div>}
        </Cancelled>
      </div>
    </div>
  );
}
