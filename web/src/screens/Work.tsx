/** Work (`/work`): every ticket the queue is on, on every paired computer and
 *  across every project, as one board of status columns — and what finished
 *  in the days the date picker says.
 *
 *  Above the board, three ways to narrow it, each kept in the address so a
 *  reload, Back and a link keep them: the days (`?range=30d`, or
 *  `?from=…&to=…`; the last seven when neither is there), a search box
 *  (`?q=`) and one project (`?project=`). Which cards, in what order and in
 *  which words is `lib/work.ts`; what is left here is reading the queues and
 *  drawing them.
 *
 *  It is live the way the wall is: every computer's `ustabasi.list` is read
 *  again every few seconds, and whatever the newest answer says is drawn.
 *
 *  Pressing a card opens its ticket as a floating chat over the board, at the
 *  bottom right (`components/WorkChat.tsx`): the board stays where it is — the
 *  same scroll, the same filters, the same address — and pressing another card
 *  switches the window to that one. The project's name is the card's heading,
 *  and pressing it opens the ticket's own page through `onOpen`.
 *
 *  A card can be dragged to another column — with a mouse, or a finger held
 *  on it for a moment — or moved from its own Move to… menu, and either asks
 *  the queue to do what that move means: Cancelled is `ustabasi cancel`,
 *  Queued is `ustabasi restart`, a new place in Queued is `ustabasi
 *  priority`, and In progress is first in line (`ustabasi priority N 0`) —
 *  started by the supervisor's next pass, or told on the card what holds it.
 *  Until the queue answers, the card is drawn in the column it was put down in
 *  as a ghost saying what is being asked (`Starting…`, `Cancelling…`); its
 *  status stays the queue's. Answered, the queue is read again at once and the
 *  card lands wherever that snapshot puts it, saying what the queue answered.
 *
 *  Every card is washed in its status's colour (`tintOf`).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useFleet } from '../lib/fleet';
import { WorkChat } from '../components/WorkChat';
import { cancelTicket, prioritiseTicket, restartTicket } from '../lib/actions';
import {
  COLUMNS, PRESETS, boardColumns, cardMeta, closedLimitFor, columnOf, finished, flights, headLine, matches,
  missingClosed, moveOf, nothing, projectCounts, reorder, spanOf, tintOf, within,
  type ColumnKey, type Flight, type QueueSnap,
} from '../lib/work';
import { t as tl } from '../lib/i18n';

/** How often every queue is read again. The wall's own pace: the supervisor
 *  ticks every few minutes, a worker's stage moves about as often. An object so
 *  that a test can shorten it before the page is drawn. */
export const workPoll = { ms: 8000 };

/** How long a finger rests on a card before it is picked up rather than
 *  scrolled past. An object for the same reason as `workPoll`. */
export const workHold = { ms: 300 };

/** Where the board was scrolled to, by the address it was at: a heading
 *  pressed leaves for the ticket's page, and Back lands where the reader was
 *  rather than at the top left. */
const kept = { at: '', top: 0, side: 0 };
const here = () => (typeof location === 'undefined' ? '' : location.pathname + location.search);

/** What the board is narrowed to: which days (null: the last seven), what is
 *  typed in the search box and which project (null: all). Held by the panel,
 *  beside the rest of where it is, because it is in the address. */
export interface WorkLayout { range: string | null; search: string; project: string | null }

/** What the queue said to the last thing asked of a card. */
interface Said { tone: 'ok' | 'error' | 'refused' | 'starting'; text: string; at?: number; ran?: boolean }

const DEFAULT_CLOSED_LIMIT = 200;

type SnapWithTotal = QueueSnap & { closed_total?: number };

function needsMoreClosed(snap: SnapWithTotal | null | undefined, from: number, searching: boolean): number | null {
  const total = snap?.closed_total ?? 0;
  const tickets = snap?.tickets ?? [];
  const closed = tickets.filter((t) => t.status === 'done' || t.status === 'cancelled');
  if (total <= closed.length) return null;
  const oldest = closed.reduce((m, t) => Math.min(m, t.finished_at || t.updated_at || Infinity), Infinity);
  const ids = new Set(tickets.map((t) => t.id));
  const depCut = tickets.some((t) => {
    const dep = (t as { depends_on?: number | null }).depends_on;
    return t.status === 'queued' && !!dep && !ids.has(dep);
  });
  return depCut || searching || oldest >= from ? total : null;
}

const didStartRun = (f: Flight, s: Said): boolean =>
  Boolean(s.ran || f.phase === 'running' || (s.at != null && (f.ticket.started_at ?? 0) >= s.at));

/** A card put down in another column whose move the queue has not answered
 *  yet: drawn there as a ghost wearing `word`, its status still the queue's. */
interface Pending { to: ColumnKey; word: string }

/** An ending in words: the same words as the code in English. */
const ENDED_WORD = { done: 'toneDone', failed: 'toneFailed', cancelled: 'toneCancelled' } as const;

/** What a card asked to start says, read off the newest snapshot rather than
 *  promised: started once it is running, why not while something holds it,
 *  and starting until the supervisor's next pass takes it. */
function startWord(f: Flight): string {
  if (f.phase === 'running') return tl('workStarted');
  if (f.ended) return tl('workItBeforeItStarted', { ended: tl(ENDED_WORD[f.ended]) });
  if (f.startBlock) return tl('workFirstInLineBut', { startBlock: f.startBlock });
  return tl('wStarting');
}

/** A card being dragged: what was picked up, where, and whether it has left
 *  its place yet (a press that never moved is a click). */
interface Lift {
  f: Flight; pointer: number; touch: boolean;
  x0: number; y0: number; on: boolean; timer: ReturnType<typeof setTimeout> | null;
}

export function Work({ onOpen, layout, onLayout }: {
  /** A card's heading pressed: that ticket's own page, on the computer it is on. */
  onOpen?: (host: string, id: number) => void;
  layout?: WorkLayout;
  onLayout?: (to: WorkLayout) => void;
}) {
  const hosts = useFleet((s) => s.hosts);
  const order = useFleet((s) => s.order);
  const call = useFleet((s) => s.call);
  const online = useMemo(() => order.filter((k) => hosts[k]?.status === 'online'), [order, hosts]);
  const onlineKey = online.join('|');
  // A page drawn without a panel round it (the picture's harness) keeps its
  // own choice.
  const [own, setOwn] = useState<WorkLayout>({ range: null, search: '', project: null });
  const shown = layout ?? own;
  const setLayout = onLayout ?? setOwn;

  const [snaps, setSnaps] = useState<Record<string, QueueSnap | null>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [now, setNow] = useState(Date.now() / 1000);
  /** How many reads of each computer's queue are out, and the number of the
   *  newest one drawn: a read that was asked for before another and answers
   *  after it holds an older snapshot, and is not drawn over the newer one. */
  const out = useRef<Record<string, number>>({});
  const asked = useRef<Record<string, number>>({});
  const drawn = useRef<Record<string, number>>({});
  const closedLimit = useRef<Record<string, number>>({});
  const wantClosed = useRef({ from: 0, searching: false });

  const searching = !!shown.search.trim();
  const rangeClosedLimit = useMemo(
    () => closedLimitFor(shown.range, searching),
    [shown.range, searching],
  );
  const rangeLimitRef = useRef(rangeClosedLimit);
  rangeLimitRef.current = rangeClosedLimit;

  /** Read one computer's queue now, whatever else is out: what `reload` does
   *  once a move has been answered, because a poll already in flight was asked
   *  before the move and cannot have it. */
  const read = useCallback((key: string): Promise<void> => {
    const n = (asked.current[key] ?? 0) + 1;
    asked.current[key] = n;
    out.current[key] = (out.current[key] ?? 0) + 1;
    const limit = Math.max(rangeLimitRef.current, closedLimit.current[key] ?? DEFAULT_CLOSED_LIMIT);
    closedLimit.current[key] = limit;
    const fresh = () => n > (drawn.current[key] ?? 0);
    return call(key, 'ustabasi.list', { closed_limit: limit })
      .then((snap) => {
        if (!fresh()) return;
        drawn.current[key] = n;
        const got = snap as SnapWithTotal;
        setSnaps((had) => ({ ...had, [key]: got }));
        setErrors((had) => { const { [key]: _gone, ...rest } = had; return rest; });
        const want = needsMoreClosed(got, wantClosed.current.from, wantClosed.current.searching);
        if (want != null && want > limit) {
          closedLimit.current[key] = want;
          queueMicrotask(() => { void read(key); });
        }
      })
      // An older daemon has no such handler, and a computer with no queue
      // has nothing in flight: either way it adds no cards.
      .catch((e: any) => { if (fresh()) setErrors((had) => ({ ...had, [key]: e?.message || tl('workDidNotAnswer') })); })
      .finally(() => { out.current[key] -= 1; setNow(Date.now() / 1000); });
  }, [call]);

  /** The poll: every computer whose last read has answered. */
  const load = useCallback(() => {
    for (const key of onlineKey ? onlineKey.split('|') : []) {
      if (!out.current[key]) void read(key);
    }
  }, [onlineKey, read]);

  useEffect(() => {
    load();
    const t = setInterval(load, workPoll.ms);
    return () => clearInterval(t);
  }, [load]);

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, []);

  const span = spanOf(shown.range, now);
  wantClosed.current = { from: span.from, searching };
  useEffect(() => {
    for (const key of onlineKey ? onlineKey.split('|') : []) {
      const want = needsMoreClosed(snaps[key] as SnapWithTotal | null | undefined, span.from, searching);
      const askedFor = closedLimit.current[key] ?? DEFAULT_CLOSED_LIMIT;
      if (want != null && want > askedFor) {
        closedLimit.current[key] = Math.max(want, rangeClosedLimit);
        void read(key);
      }
    }
  }, [onlineKey, snaps, span.from, searching, rangeClosedLimit, read]);

  const all = useMemo(
    () => online.flatMap((k) => [...flights(k, snaps[k], now), ...finished(k, snaps[k], now)]),
    [online, snaps, now]);
  const allQueued = useMemo(
    () => boardColumns(all).find((g) => g.key === 'queued')?.rows ?? [],
    [all]);
  // The days and the search narrow the board; on the default 7-day board open
  // tickets stay visible regardless of how long they have waited without moving.
  const found = useMemo(
    () => all.filter((f) => ((shown.range === null && !f.ended) || within(f, span)) && matches(f, shown.search)),
    [all, shown.range, span.from, span.end, shown.search]);
  const rows = useMemo(
    () => (shown.project ? found.filter((f) => f.project === shown.project) : found),
    [found, shown.project]);
  const counts = useMemo(() => projectCounts(all, found), [all, found]);
  const groups = useMemo(() => boardColumns(rows), [rows]);
  const answered = online.filter((k) => snaps[k] !== undefined || errors[k]);
  const reading = online.length > 0 && answered.length === 0;
  const silent = online.length > 0 && answered.length === online.length && online.every((k) => errors[k]);
  const narrowed = searching || !!shown.project;
  const omitted = useMemo(
    () => missingClosed(online.map((k) => snaps[k]), span, searching),
    [online, snaps, span, searching],
  );

  // The scroll this address was left at, put back once the cards are drawn.
  const pane = useRef<HTMLDivElement>(null);
  const back = useRef(kept.at === here() ? { top: kept.top, side: kept.side } : null);
  useEffect(() => {
    const was = back.current;
    if (!was || !rows.length) return;
    back.current = null;
    const el = pane.current;
    if (!el) return;
    el.scrollTop = was.top;
    const b = el.querySelector<HTMLElement>('[data-work-board]');
    if (b) b.scrollLeft = was.side;
  }, [rows.length]);
  const scrolled = (e: React.UIEvent<HTMLElement>) => {
    const el = pane.current;
    if (!el || back.current) return;
    const b = el.querySelector<HTMLElement>('[data-work-board]');
    if (e.target !== el && e.target !== b) return;
    Object.assign(kept, { at: here(), top: el.scrollTop, side: b?.scrollLeft ?? 0 });
  };

  /** The card whose chat is open, by its key. What the window says is read off
   *  the newest snapshot; a card the filters have since narrowed away keeps
   *  the last one it was drawn from rather than closing under the reader. */
  const [chat, setChat] = useState<string | null>(null);
  const seen = useRef<Flight | null>(null);
  const talking = chat ? all.find((f) => f.key === chat) ?? (seen.current?.key === chat ? seen.current : null) : null;
  seen.current = talking;

  return (
    <div ref={pane} onScrollCapture={scrolled} style={{ flex: 1, minWidth: 0, overflowY: 'auto' }}>
      {/* Seven columns do not fit the width a list is read at: the board takes
          the window. */}
      <div className="dv-page" data-work="" data-grouping="board" style={{ maxWidth: 'none' }}>
        <section style={{ marginTop: 28 }}>
          <h1 className="dv-greet">{tl('shellWork')}</h1>
          <p className="dv-summary" data-work-head="">
            {!online.length ? tl('workNoComputerIsConnected')
              : reading ? tl('workReadingEveryQueue')
              : silent ? tl('workNoQueueAnswered')
              : rows.length ? headLine(rows, shown.range, omitted)
              : narrowed ? tl('workNothingHereMatches') : nothing(shown.range, omitted)}
          </p>
          <div className="dv-work-bar" data-work-bar="">
            <Dates range={shown.range} first={span.first} last={span.last}
              onRange={(range) => setLayout({ ...shown, range })} />
            <input type="search" className="dv-work-search" data-work-search=""
              aria-label={tl('workSearchTickets')} placeholder={tl('workSearchIdTitleProject')}
              value={shown.search} onChange={(e) => setLayout({ ...shown, search: e.target.value })} />
            <Projects chosen={shown.project} counts={counts} total={found.length}
              onPick={(project) => setLayout({ ...shown, project })} />
          </div>
        </section>

        <Board groups={groups} allQueued={allQueued} now={now} onOpen={onOpen} chat={chat} onPress={(f) => setChat(f.key)} reload={read} />
      </div>
      {/* One window per ticket: an answer still on its way to one card, and
          what it says when it lands, are never shown on the next. */}
      {!!talking && (
        <WorkChat key={talking.key} f={talking}
          machine={hosts[talking.host]?.info?.name ?? hosts[talking.host]?.cfg.name ?? talking.host}
          onClose={() => setChat(null)} onSent={(key) => { void read(key); }} />
      )}
    </div>
  );
}

// ── the three pickers ───────────────────────────────────────────────────────

function validTypedDate(value: string): boolean {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  return !!m && Number(m[1]) >= 1970;
}

function Dates({ range, first, last, onRange }: {
  range: string | null; first: string; last: string; onRange: (r: string | null) => void;
}) {
  const preset = PRESETS.some((p) => p.key === range);
  const [draftFrom, setDraftFrom] = useState<string | null>(null);
  const [draftTo, setDraftTo] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const latest = useRef({ first, last, draftFrom, draftTo, onRange });
  latest.current = { first, last, draftFrom, draftTo, onRange };

  useEffect(() => {
    setDraftFrom(null);
    setDraftTo(null);
  }, [range, first, last]);

  const commit = useCallback((a: string, b: string) => {
    setDraftFrom(null);
    setDraftTo(null);
    if (!validTypedDate(a) || !validTypedDate(b)) return;
    latest.current.onRange(a <= b ? `${a}..${b}` : `${b}..${a}`);
  }, []);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onFocusOut = (e: FocusEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target || target.tagName !== 'INPUT') return;
      const { first: f0, last: l0, draftFrom: df, draftTo: dt } = latest.current;
      if (df === null && dt === null) return;
      const a = df ?? f0;
      const b = dt ?? l0;
      if (validTypedDate(a) && validTypedDate(b)) commit(a, b);
      else { setDraftFrom(null); setDraftTo(null); }
    };
    el.addEventListener('focusout', onFocusOut);
    return () => el.removeEventListener('focusout', onFocusOut);
  }, [commit]);

  const changeFrom = (e: React.ChangeEvent<HTMLInputElement>) => {
    const a = e.target.value;
    const b = draftTo ?? last;
    const focused = e.target.ownerDocument?.activeElement === e.target;
    if (validTypedDate(a) && validTypedDate(b) && (a <= b || !focused)) {
      commit(a, b);
      return;
    }
    setDraftFrom(a);
  };

  const changeTo = (e: React.ChangeEvent<HTMLInputElement>) => {
    const a = draftFrom ?? first;
    const b = e.target.value;
    const focused = e.target.ownerDocument?.activeElement === e.target;
    if (validTypedDate(a) && validTypedDate(b) && (a <= b || !focused)) {
      commit(a, b);
      return;
    }
    setDraftTo(b);
  };

  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== 'Enter') return;
    const a = draftFrom ?? first;
    const b = draftTo ?? last;
    if (validTypedDate(a) && validTypedDate(b)) {
      e.preventDefault();
      commit(a, b);
    }
  };

  return (
    <div ref={box} className="dv-work-dates" data-work-dates="" role="group" aria-label={tl('workDays')}>
      <div className="dv-seg" role="group" aria-label={tl('workPreset')}>
        {PRESETS.map((p) => (
          <button key={p.label} type="button" className="dv-hit" aria-pressed={preset && p.key === range}
            data-work-preset={p.key ?? '7d'} onClick={() => onRange(p.key)}>
            {p.label}
          </button>
        ))}
      </div>
      <input type="date" aria-label={tl('workFrom')} data-work-from="" value={draftFrom ?? first}
        onChange={changeFrom} onKeyDown={onKey} />
      <span className="dv-meta" aria-hidden="true">–</span>
      <input type="date" aria-label={tl('workTo')} data-work-to="" value={draftTo ?? last}
        onChange={changeTo} onKeyDown={onKey} />
    </div>
  );
}

function Projects({ chosen, counts, total, onPick }: {
  chosen: string | null; counts: { name: string; count: number }[]; total: number;
  onPick: (p: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    box.current?.querySelector<HTMLButtonElement>('[aria-selected="true"]')?.focus();
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [open]);
  const pick = (p: string | null) => { setOpen(false); onPick(p); };
  return (
    <div ref={box} style={{ position: 'relative' }}>
      <button type="button" className="dv-chip dv-hit" data-work-project-picker=""
        aria-haspopup="listbox" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {chosen ?? tl('workAllProjects')} <span aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="dv-menu" role="listbox" aria-label={tl('workProject')} data-work-projects=""
          style={{ left: 'auto', right: 0 }}>
          <button type="button" role="option" aria-selected={!chosen} aria-checked={!chosen}
            data-work-project-option="" onClick={() => pick(null)}>
            <span>{tl('workAllProjects')}</span><span className="dv-meta">{total}</span>
          </button>
          {counts.map((c) => (
            <button key={c.name} type="button" role="option" aria-selected={chosen === c.name}
              aria-checked={chosen === c.name} data-work-project-option={c.name} onClick={() => pick(c.name)}>
              <span>{c.name}</span><span className="dv-meta">{c.count}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ── the board ───────────────────────────────────────────────────────────────

const TITLE = Object.fromEntries(COLUMNS.map((c) => [c.key, c.title])) as Record<ColumnKey, string>;

function Board({ groups, allQueued, now, onOpen, chat, onPress, reload }: {
  groups: { key: string; title: string; rows: Flight[] }[];
  allQueued?: Flight[];
  now: number;
  /** A card's heading pressed: the ticket's own page. */
  onOpen?: (host: string, id: number) => void;
  /** The card whose chat is open, and a card pressed: open its chat. */
  chat: string | null;
  onPress: (f: Flight) => void;
  /** Read that computer's queue again now; settles once it is drawn. */
  reload: (host: string) => Promise<void>;
}) {
  const board = useRef<HTMLDivElement>(null);
  const [said, setSaid] = useState<Record<string, Said>>({});
  const [pending, setPending] = useState<Record<string, Pending>>({});
  /** The cards with a move out: a second one is not asked until it is answered. */
  const moving = useRef(new Set<string>());
  const [asking, setAsking] = useState<string | null>(null);
  const [menu, setMenu] = useState<string | null>(null);
  const [lifted, setLifted] = useState<{ key: string; dx: number; dy: number; over: ColumnKey | null } | null>(null);
  const lift = useRef<Lift | null>(null);
  /** A drag just ended on this card: the click that follows it is not a press. */
  const dropped = useRef<string | null>(null);
  const visibleQueued = groups.find((g) => g.key === 'queued')?.rows ?? [];
  const queued = allQueued ?? visibleQueued;

  useEffect(() => {
    if (!asking) return;
    const target = groups.flatMap((g) => g.rows).find((x) => x.key === asking);
    if (!target || target.phase !== 'running') setAsking(null);
  }, [asking, groups]);

  useEffect(() => {
    const every = groups.flatMap((g) => g.rows);
    let changed = false;
    const next: Record<string, Said> = { ...said };
    for (const f of every) {
      const s = next[f.key];
      if (!s || s.tone !== 'starting') continue;
      if (f.phase === 'running' && !s.ran) {
        next[f.key] = { ...s, ran: true };
        changed = true;
      } else if (f.ended && didStartRun(f, s)) {
        delete next[f.key];
        changed = true;
      }
    }
    if (changed) setSaid(next);
  }, [groups, said]);

  const say = (key: string, s: Said) => setSaid((had) => ({ ...had, [key]: s }));
  /** A card picked up again forgets what was said about the last move. */
  const unsay = (key: string) => setSaid((had) => {
    if (!(key in had)) return had;
    const { [key]: _gone, ...rest } = had;
    return rest;
  });

  const settle = (key: string, s: Said) => {
    say(key, s);
    setPending((had) => { const { [key]: _gone, ...rest } = had; return rest; });
    moving.current.delete(key);
  };

  /** Ask the queue. Until it answers, the card is drawn in the column it was
   *  put down in, as a ghost saying `word`; its status stays what the queue
   *  says. Answered, the queue is read again at once — not left to a poll that
   *  went out before the move — and the card settles wherever that snapshot
   *  puts it, saying what the queue said. Refused, the ghost goes and the card
   *  says why. One move a card at a time. */
  const ask = useCallback(async (f: Flight, to: ColumnKey, word: string, go: () => Promise<string>, after: Said['tone'] | Partial<Said> = 'ok') => {
    if (moving.current.has(f.key)) return;
    moving.current.add(f.key);
    unsay(f.key);
    setPending((had) => ({ ...had, [f.key]: { to, word } }));
    let text: string;
    try {
      text = await go();
    } catch (e: any) {
      settle(f.key, { tone: 'error', text: e?.message || tl('ustabasiTheQueueDidNot') });
      void reload(f.host);
      return;
    }
    await reload(f.host);
    settle(f.key, typeof after === 'string' ? { tone: after, text } : { tone: 'ok', ...after, text });
  }, [reload]);

  const cancel = (f: Flight) => ask(f, 'cancelled', tl('workCancelling'), async () =>
    ((await cancelTicket(f.host, f.ticket.id))?.message || '').trim() || tl('ticketCancelledMsg', { id: f.ticket.id }));
  const restart = (f: Flight) => ask(f, 'queued', tl('workBackToQueue'), async () =>
    ((await restartTicket(f.host, f.ticket.id))?.message || '').trim() || tl('ticketBackInQueueMsg', { id: f.ticket.id }));
  /** First in line, which is what starting a ticket is: the queue decides
   *  when a slot takes it, and its next pass is within a minute. */
  const start = (f: Flight) => {
    const at = Date.now() / 1000;
    return ask(f, 'running', tl('wStarting'), async () =>
      ((await prioritiseTicket(f.host, f.ticket.id, 0))?.message || '').trim(),
      { tone: 'starting', at, ran: f.phase === 'running' });
  };
  const place = (f: Flight, index: number) => {
    const calls = reorder(queued, f, index);
    if (!calls.length) return;
    void ask(f, 'queued', tl('ticketChMoving'), async () => {
      let mine = '';
      for (const c of calls) {
        const r = await prioritiseTicket(f.host, c.id, c.priority);
        if (c.id === f.ticket.id) mine = (r?.message || '').trim();
      }
      return mine || tl('ticketPriorityMsg', { id: f.ticket.id, priority: calls[0].priority });
    });
  };

  /** A card put down on a column — by a drag or from its menu. `index` is
   *  where in Queued, for a card that was already there. */
  const move = (f: Flight, to: ColumnKey, index = 0) => {
    setMenu(null);
    // Its last move is still out: this one is not asked on top of it.
    if (moving.current.has(f.key)) return;
    const m = moveOf(f, to);
    if (m.kind === 'stay') return;
    if (m.kind === 'refuse') { say(f.key, { tone: 'refused', text: m.reason }); return; }
    if (m.kind === 'priority') { place(f, index); return; }
    if (m.kind === 'cancel') {
      if (m.confirm) { setAsking(f.key); return; }
      void cancel(f);
      return;
    }
    if (m.kind === 'start') { void start(f); return; }
    void restart(f);
  };
  const closeMenu = useCallback(() => setMenu(null), []);

  /** The column under a point, by where the columns are drawn. */
  const columnAt = (x: number, y: number): HTMLElement | null => {
    for (const el of board.current?.querySelectorAll<HTMLElement>('[data-work-column]') ?? []) {
      const r = el.getBoundingClientRect();
      if (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return el;
    }
    return null;
  };
  /** …and where in it: how many of its other cards are above the point. */
  const indexAt = (col: HTMLElement, y: number, key: string) => [...col.querySelectorAll<HTMLElement>('[data-work-row]')]
    .filter((el) => el.getAttribute('data-work-row') !== key)
    .filter((el) => { const r = el.getBoundingClientRect(); return r.top + r.height / 2 < y; }).length;

  const dropIndexInFullQueue = (f: Flight, visibleIndex: number): number => {
    if (visibleIndex <= 0) return 0;
    const visRest = visibleQueued.filter((x) => x.key !== f.key);
    const fullRest = queued.filter((x) => x.key !== f.key);
    if (!visRest.length) return 0;
    if (visibleIndex < visRest.length) {
      const below = visRest[visibleIndex];
      const at = fullRest.findIndex((x) => x.key === below.key);
      return at >= 0 ? at : fullRest.length;
    }
    const above = visRest[visRest.length - 1];
    const at = fullRest.findIndex((x) => x.key === above.key);
    return at >= 0 ? at + 1 : fullRest.length;
  };

  function end(e: PointerEvent | null) {
    const l = lift.current;
    if (!l) return;
    if (l.timer) clearTimeout(l.timer);
    lift.current = null;
    setLifted(null);
    window.removeEventListener('pointermove', stable.move);
    window.removeEventListener('pointerup', stable.up);
    window.removeEventListener('pointercancel', stable.cancel);
    if (!e || !l.on) return;
    dropped.current = l.f.key;
    setTimeout(() => { if (dropped.current === l.f.key) dropped.current = null; }, 0);
    const col = columnAt(e.clientX, e.clientY);
    // Put down nowhere: it goes back where it was, and nothing is asked.
    if (!col) return;
    const to = col.getAttribute('data-work-column') as ColumnKey;
    move(l.f, to, to === 'queued' ? dropIndexInFullQueue(l.f, indexAt(col, e.clientY, l.f.key)) : 0);
  }

  function drag(e: PointerEvent) {
    const l = lift.current;
    if (!l || e.pointerId !== l.pointer) return;
    const dx = e.clientX - l.x0;
    const dy = e.clientY - l.y0;
    if (!l.on) {
      const far = Math.hypot(dx, dy);
      // A finger that moves before it has rested is scrolling the page.
      if (l.touch) { if (far > 8) end(null); return; }
      if (far < 5) return;
      l.on = true;
      unsay(l.f.key);
    }
    const col = columnAt(e.clientX, e.clientY);
    setLifted({ key: l.f.key, dx, dy, over: (col?.getAttribute('data-work-column') as ColumnKey) ?? null });
  }

  // The window's listeners are added when a card is pressed and taken off when
  // it is put down, so they are the same three functions for the life of the
  // board, each calling this render's own.
  const live = useRef({ end, drag });
  live.current = { end, drag };
  const stable = useMemo(() => ({
    move: (e: PointerEvent) => live.current.drag(e),
    up: (e: PointerEvent) => { if (lift.current && e.pointerId === lift.current.pointer) live.current.end(e); },
    cancel: (e: PointerEvent) => { if (lift.current && e.pointerId === lift.current.pointer) live.current.end(null); },
  }), []);

  const down = (f: Flight, e: React.PointerEvent) => {
    if (e.button !== 0 || lift.current) return;
    // The card's own controls are pressed, not dragged.
    if ((e.target as HTMLElement).closest('[data-work-move], [data-work-menu], [data-work-confirm]')) return;
    const touch = e.pointerType === 'touch';
    const l: Lift = { f, pointer: e.pointerId, touch, x0: e.clientX, y0: e.clientY, on: false, timer: null };
    if (touch) {
      l.timer = setTimeout(() => {
        if (lift.current !== l) return;
        l.on = true;
        unsay(f.key);
        setLifted({ key: f.key, dx: 0, dy: 0, over: columnOf(f) });
      }, workHold.ms);
    }
    lift.current = l;
    window.addEventListener('pointermove', stable.move);
    window.addEventListener('pointerup', stable.up);
    window.addEventListener('pointercancel', stable.cancel);
  };

  // A finger that has picked a card up moves the card, not the page.
  useEffect(() => {
    const hold = (e: TouchEvent) => { if (lift.current?.on) e.preventDefault(); };
    window.addEventListener('touchmove', hold, { passive: false });
    return () => { window.removeEventListener('touchmove', hold); live.current.end(null); };
  }, []);

  /** The columns as drawn: a card with a move out is in the column it was put
   *  down in, first, and not in its own. */
  const shown = useMemo(() => {
    if (!Object.keys(pending).length) return groups;
    const every = groups.flatMap((g) => g.rows);
    return groups.map((g) => ({
      ...g,
      rows: [
        ...every.filter((f) => pending[f.key]?.to === g.key && columnOf(f) !== g.key),
        ...g.rows.filter((f) => !pending[f.key] || pending[f.key].to === g.key),
      ],
    }));
  }, [groups, pending]);

  const options = (f: Flight): { label: string; to: ColumnKey; index?: number }[] => {
    const out: { label: string; to: ColumnKey; index?: number }[] = [];
    const col = columnOf(f);
    if (col === 'queued') {
      const visIdx = visibleQueued.findIndex((x) => x.key === f.key);
      const fullRest = queued.filter((x) => x.key !== f.key);
      if (reorder(queued, f, 0).length) out.push({ label: tl('workTopOfQueued'), to: 'queued', index: 0 });
      if (visIdx > 0) {
        const above = visibleQueued[visIdx - 1];
        const upAt = fullRest.findIndex((x) => x.key === above.key);
        if (upAt > 0 && reorder(queued, f, upAt).length) out.push({ label: tl('workUpOne'), to: 'queued', index: upAt });
      }
      if (visIdx >= 0 && visIdx < visibleQueued.length - 1) {
        const below = visibleQueued[visIdx + 1];
        const downAt = fullRest.findIndex((x) => x.key === below.key) + 1;
        if (downAt > 0 && reorder(queued, f, downAt).length) {
          out.push({ label: tl('workDownOne'), to: 'queued', index: downAt });
        }
      }
    }
    for (const c of COLUMNS) {
      const m = moveOf(f, c.key);
      if (m.kind === 'restart') out.push({ label: tl('workRunItAgain', { title: c.title }), to: c.key });
      if (m.kind === 'start') out.push({ label: tl('workStartIt', { title: c.title }), to: c.key });
      if (m.kind === 'cancel') out.push({ label: tl('workStopIt', { title: c.title }), to: c.key });
    }
    return out;
  };

  return (
    <div className="dv-board" data-work-board="" ref={board}>
      <div className="dv-board-cols" style={{ gridTemplateColumns: 'repeat(7, minmax(180px, 1fr))', minWidth: 7 * 180 + 6 * 16, alignItems: 'stretch' }}>
        {shown.map((g) => (
          <section key={g.key} className="dv-col" aria-label={g.title} data-work-column={g.key}
            data-dropping={lifted?.over === g.key ? 'true' : undefined}>
            <div className="dv-sec" style={{ margin: 0, padding: '0 4px' }}>
              <h3>{g.title}</h3>
              <span className="dv-meta" style={{ marginLeft: 0 }} data-work-count="">{g.rows.length}</span>
            </div>
            {g.rows.map((f) => {
              const rawSaid = said[f.key];
              const s = rawSaid && !(rawSaid.tone === 'starting' && f.ended && didStartRun(f, rawSaid)) ? rawSaid : undefined;
              const p = pending[f.key];
              const up = lifted?.key === f.key ? lifted : null;
              const opts = menu === f.key ? options(f) : [];
              return (
                <div key={f.key} className="dv-glass dv-card"
                  onPointerDown={(e) => down(f, e)}
                  onContextMenu={(e) => { if (lift.current) e.preventDefault(); }}
                  data-work-row={f.key} data-phase={f.phase} data-ended={f.ended ?? undefined}
                  data-merged={f.merged ? '' : undefined} data-lifted={up ? 'true' : undefined}
                  data-tint={tintOf(f)} data-work-pending={p ? p.to : undefined} aria-busy={p ? true : undefined}
                  data-work-chatting={chat === f.key ? '' : undefined}
                  style={{
                    position: 'relative', touchAction: 'manipulation', userSelect: 'none', WebkitUserSelect: 'none',
                    WebkitTouchCallout: 'none',
                    ...(up ? { transform: `translate(${up.dx}px, ${up.dy}px)`, zIndex: 30, cursor: 'grabbing' } : {}),
                  } as React.CSSProperties}>
                  {/* The project is the card's heading, and the way to the
                      ticket's own page; the rest of the card opens its chat. */}
                  <h4 className="dv-work-heading">
                    <button type="button" data-work-heading="" title={tl('workOpenOnItsOwn', { id: f.ticket.id })}
                      onClick={() => {
                        if (dropped.current === f.key) { dropped.current = null; return; }
                        onOpen?.(f.host, f.ticket.id);
                      }}>
                      {f.project}
                    </button>
                  </h4>
                  <button type="button" className="press" data-work-open="" title={f.ticket.title}
                    aria-expanded={chat === f.key}
                    style={{ all: 'unset', cursor: 'pointer', display: 'flex', flexDirection: 'column', gap: 10, minWidth: 0 }}
                    onClick={() => {
                      if (dropped.current === f.key) { dropped.current = null; return; }
                      onPress(f);
                    }}>
                    <span className="dv-card-title">{`#${f.ticket.id} ${f.ticket.title}`}</span>
                    <span className="dv-card-foot">
                      <span className={`dv-status dv-status--${f.tone}`}><i />{f.word}</span>
                      {p && <span className="dv-work-badge" role="status" data-work-badge="">{p.word}</span>}
                    </span>
                    <span className="dv-meta" data-work-meta="" style={{ lineHeight: '17px' }}>{cardMeta(f, now)}</span>
                  </button>
                  <div style={{ position: 'relative', display: 'flex' }}>
                    <button type="button" className="dv-chip dv-hit" data-work-move="" disabled={!!p}
                      aria-haspopup="menu" aria-expanded={menu === f.key}
                      aria-label={tl('workMoveTo2', { id: f.ticket.id })}
                      onClick={() => setMenu((m) => (m === f.key ? null : f.key))}>
                      {tl('workMoveTo')}
                    </button>
                    {menu === f.key && (
                      <Menu id={f.ticket.id} options={opts} onClose={closeMenu}
                        onPick={(o) => move(f, o.to, o.index)} />
                    )}
                  </div>
                  {asking === f.key && f.phase === 'running' && (
                    <div className="dv-confirm" role="group" aria-label={tl('workCancel', { id: f.ticket.id })} data-work-confirm=""
                      style={{ marginTop: 0, padding: 0 }}>
                      <p>{tl('workIsRunningCancelIt', { id: f.ticket.id })}</p>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <button type="button" className="dv-btn dv-hit" onClick={() => setAsking(null)}>{tl('workKeepItRunning')}</button>
                        <button type="button" className="dv-btn dv-btn--ghost dv-btn--danger dv-hit"
                          onClick={() => {
                            setAsking(null);
                            const m = moveOf(f, 'cancelled');
                            if (m.kind === 'refuse') { say(f.key, { tone: 'refused', text: m.reason }); return; }
                            if (m.kind === 'cancel') void cancel(f);
                          }}>
                          {tl('workCancelIt')}
                        </button>
                      </div>
                    </div>
                  )}
                  {s && (
                    <p className="dv-meta" role="status" data-work-said={s.tone}
                      style={{ margin: 0, lineHeight: '17px', color: s.tone === 'error' || s.tone === 'refused' ? 'var(--red)' : undefined }}>
                      {s.tone === 'starting' ? startWord(f) : s.text}
                    </p>
                  )}
                </div>
              );
            })}
          </section>
        ))}
      </div>
      {lifted?.over && (
        <p className="dv-meta" aria-live="polite" style={{ position: 'absolute', left: -9999 }}>
          {tl('workOver', { v1: TITLE[lifted.over] })}
        </p>
      )}
    </div>
  );
}

/** A card's Move to… menu: the same moves a drag makes, for a keyboard and for
 *  anybody who would rather not drag. */
function Menu({ id, options, onPick, onClose }: {
  id: number;
  options: { label: string; to: ColumnKey; index?: number }[];
  onPick: (o: { to: ColumnKey; index?: number }) => void;
  onClose: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    box.current?.querySelector<HTMLButtonElement>('button')?.focus();
    const away = (e: Event) => { if (!box.current?.parentElement?.contains(e.target as Node)) onClose(); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [onClose]);
  const keys = (e: React.KeyboardEvent) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();
    const items = [...(box.current?.querySelectorAll<HTMLButtonElement>('button') ?? [])];
    const i = items.indexOf(document.activeElement as HTMLButtonElement);
    items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length]?.focus();
  };
  return (
    <div ref={box} className="dv-menu" role="menu" aria-label={tl('workMoveTo3', { id })} data-work-menu="" onKeyDown={keys}>
      {options.length ? options.map((o) => (
        <button key={`${o.to}-${o.label}`} type="button" role="menuitem" data-work-to={o.to}
          onClick={() => onPick(o)}>
          <span>{o.label}</span>
        </button>
      )) : (
        <p className="dv-meta" style={{ margin: 0, padding: '8px 10px' }}>{tl('workTheQueueMovesThis')}</p>
      )}
    </div>
  );
}
