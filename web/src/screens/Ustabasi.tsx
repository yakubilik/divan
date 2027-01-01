import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { T, STATE_MARK, toneFace, type State, type ToneFace } from '../lib/theme';
import { Spinner, mono } from '../ui/kit';
import {
  Card, EmptyState, Pill, SectionHeader, StateMark, StatusDot, Tag,
} from '../ui/divan';
import { TicketChat } from '../components/TicketChat';
import { useFleet } from '../lib/fleet';
import { duration } from '../lib/format';
import { locale as uiLocale, t as tl } from '../lib/i18n';
import {
  answerable, cardLine, commitCount, groupByProject, roundAge, stageLine, totalAge,
  type Group, type Status, type Ticket,
} from '../lib/ustabasi';

/** The ustabasi wall: the same question terminal mode asks of chats — what is
 *  happening — asked of the work that runs without anyone watching.
 *
 *  A ticket queue on the computer hands its tickets to a worker, a check and an
 *  independent verifier, and the loop runs for hours with nobody in the room.
 *  That is the point of it, and also its one failure: when a worker stops to
 *  ask something only a person can answer, the ticket goes red and stays red
 *  until someone notices. This screen is the noticing. Red sorts to the top,
 *  and a red tile is the only one you can type into.
 *
 *  The cards are grouped by project, one column each, because "what is
 *  happening" is asked about a project and not about a queue. And each card
 *  answers it with counted things only — how long it has been open, how long
 *  this round has been going, whose hands it is in, what is on the branch. No
 *  percentage: nothing in the queue knows how far along a ticket is, so a bar
 *  would be a drawing of a guess.
 *
 *  A tile is a `Card` wearing its state as a ring, which is the design system's
 *  whole vocabulary for a card that wants something — the same ring the board
 *  draws around a ticket that is asking. The head is washed in that state's own
 *  tone, because a wall is read by hue from across the room before it is read
 *  at all.
 *
 *  Nothing here is a second source of truth. The daemon reads the queue's own
 *  database, and the one write — answering a ticket — is that queue's CLI run
 *  by the daemon, so a note from this screen and a note from a terminal are
 *  the same note.
 */

/** The phase colours are terminal mode's, deliberately: the two warm ones mean
 *  the same thing on both walls. Amber wants an answer from you — an approval
 *  there, a blocked ticket here. Red went wrong on its own. Everything working
 *  is the green, so that on a wall of twenty tiles the eye still goes to the
 *  two that need a person. */
const STATUS: Record<Status, ToneFace> = {
  get running() { return toneFace(tl('toneRunning'), 'run'); },
  get blocked() { return toneFace(tl('toneNeedsAnAnswer'), 'amber'); },
  get failed() { return toneFace(tl('toneFailed'), 'red'); },
  get done() { return toneFace(tl('toneDone'), 'ink3'); },
  get queued() { return toneFace(tl('toneQueued'), 'ink3'); },
  get cancelled() { return toneFace(tl('toneCancelled'), 'ink3'); },
};

/** …and the state each one is, in the six the design names: colour is never
 *  the only carrier, so a tile says its state with a character too. */
const MARK: Record<Status, State> = {
  running: 'running', blocked: 'asking', failed: 'stuck',
  done: 'done', queued: 'quiet', cancelled: 'quiet',
};

/** The ring a tile wears. `Card` takes four, and three of them are states. */
const RING: Record<Status, 'line' | 'amber' | 'red' | 'run'> = {
  running: 'run', blocked: 'amber', failed: 'red',
  done: 'line', queued: 'line', cancelled: 'line',
};

const FILTERS: { key: Status | 'all'; label: string }[] = [
  { key: 'all', get label() { return tl('allSources'); } },
  { key: 'blocked', get label() { return tl('noticeNeedsAnAnswer'); } },
  { key: 'failed', get label() { return tl('noticeFailed'); } },
  { key: 'running', get label() { return tl('overviewRunning'); } },
  { key: 'queued', get label() { return tl('overviewQueued'); } },
  { key: 'done', get label() { return tl('loginDone'); } },
];

interface Snapshot {
  available: boolean;
  tickets: Ticket[];
  queue: { last_tick?: number | null; paused_until?: number | null };
}

/** How often the wall re-reads the queue. The supervisor ticks every five
 *  minutes, so a second would be pointless; a minute would mean answering a
 *  ticket and watching a stale tile insist it is still red. */
const POLL_MS = 8000;

/** The supervisor stamps a heartbeat at the start of every tick. Older than
 *  this and the queue is not ticking, whatever the tiles say. */
const TICK_STALE_S = 10 * 60;

function first(text: string, n: number): string {
  const t = text.trim();
  if (t.length <= n) return t;
  return t.slice(0, n).replace(/\s+\S*$/, '') + '…';
}

// ── one tile ─────────────────────────────────────────────────────────────────

function Tile({ t, now, onOpen }: { t: Ticket; now: number; onOpen: () => void }) {
  const ph = STATUS[t.status] || STATUS.queued;
  const state = MARK[t.status] ?? 'quiet';
  const round = roundAge(t, now);
  const commits = commitCount(t);
  const wants = answerable(t.status);

  return (
    <Card inset={false} ring={RING[t.status] ?? 'line'} onClick={onOpen} title={t.title}>
      {/* The title bar of the window this ticket would be, washed in its
          colour — the wall is read by hue from across the room. */}
      <div style={{
        display: 'flex', alignItems: 'center', gap: 8, padding: '9px 13px',
        background: ph.wash, borderBottom: `1px solid ${ph.edge}`,
      }}>
        <StatusDot state={state} hollow={state === 'asking'} />
        <span style={{ ...mono, fontSize: 12, fontWeight: 600, color: ph.color }}>#{t.id}</span>
        <span style={{
          flex: 1, minWidth: 0, fontSize: 13, fontWeight: 600,
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>{t.title}</span>
        <StateMark state={state} label={ph.label} size={11} />
      </div>

      <div style={{
        padding: '12px 13px 13px', display: 'flex', flexDirection: 'column', gap: 9, minWidth: 0,
      }}>
        <div style={{
          fontSize: 12.5, lineHeight: 1.45, wordBreak: 'break-word',
          color: wants && (t.ask || t.escalation) ? T.ink2 : T.ink3,
          whiteSpace: wants && (t.ask || t.escalation) ? 'pre-wrap' : undefined,
        }}>
          {wants && (t.ask || t.escalation)
            ? first(t.ask || t.escalation, 260)
            : first(cardLine(t), 200) || tl('ustabasiNoEventsYet')}
        </div>

        {/* How long it has been a ticket, first and on its own: it is the
            figure anybody means by "how long has this been going", and the
            smaller one under it was being read as that. */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }}>
          <div style={{ ...mono, fontSize: 12, color: T.ink2 }}>{totalAge(t, now)}</div>
          <div style={{
            ...mono, fontSize: 11, color: T.ink3, display: 'flex', gap: 6,
            flexWrap: 'wrap', alignItems: 'center',
          }}>
            <span>{stageLine(t)}</span>
            {round && <span>· {round}</span>}
            {commits && <span>· {commits}</span>}
            {t.note_count > 0 && <span>· {t.note_count} {t.note_count === 1 ? tl('ustabasiNote') : tl('ustabasiNotes')}</span>}
          </div>
          {t.git?.subject && (
            <div style={{ display: 'flex', gap: 6, minWidth: 0, alignItems: 'baseline' }}>
              <span style={{ ...mono, fontSize: 11, color: T.ink3, flexShrink: 0 }}>{tl('ustabasiLast')}</span>
              <span style={{
                fontSize: 12, color: T.ink3, minWidth: 0,
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
              }}>{t.git.subject}</span>
            </div>
          )}
        </div>

        {wants && (
          <span style={{ alignSelf: 'flex-start' }}>
            <Tag mark={STATE_MARK[state]} label={tl('ustabasiAnswerIt')} tone={t.status === 'failed' ? 'red' : 'amber'} />
          </span>
        )}
      </div>
    </Card>
  );
}

// ── the wall's columns ───────────────────────────────────────────────────────

/** One column per project, the reddest first.
 *
 *  The columns are a wrapping grid rather than a row of fixed ones, so the same
 *  wall is four columns on a desk and a single column on a phone held upright,
 *  with nothing to scroll sideways. A column is as narrow as the screen when the
 *  screen is narrow — that is what `min(100%, 340px)` is for — and every box in
 *  here can shrink (`minWidth: 0`), which is what keeps a long branch name or a
 *  long commit subject from pushing the page wider than the phone.
 */
export function Wall({ groups, now, onOpen }: {
  groups: Group[]; now: number; onOpen: (id: number) => void;
}) {
  return (
    <div style={{
      display: 'grid', gap: 18, alignItems: 'start',
      gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 340px), 1fr))',
    }}>
      {groups.map((g) => (
        <section key={g.project} style={{
          display: 'flex', flexDirection: 'column', gap: 10, minWidth: 0,
        }}>
          <SectionHeader
            title={g.project} count={g.tickets.length}
            style={{ paddingBottom: 7, borderBottom: `1px solid ${T.line}` }}
          />
          {g.tickets.map((t) => (
            <Tile key={t.id} t={t} now={now} onOpen={() => onOpen(t.id)} />
          ))}
        </section>
      ))}
    </div>
  );
}

// ── the wall ─────────────────────────────────────────────────────────────────

export function Ustabasi({ header, open: asked = null, onOpen }: {
  header?: React.ReactNode;
  /** A ticket to open the moment the wall is up: a card link pressed in a chat. */
  open?: number | null;
  /** Given, which ticket is open is the panel's — a page, in the address —
   *  and `open` is the one shown. */
  onOpen?: (id: number | null) => void;
}) {
  const focus = useFleet((s) => s.focus);
  const prevFocus = useRef(focus);
  const switched = prevFocus.current !== focus;
  useEffect(() => {
    if (prevFocus.current !== focus) {
      prevFocus.current = focus;
      if (asked != null) onOpen?.(null);
    }
  }, [focus, asked, onOpen]);
  return <UstabasiWall key={focus ?? ''} hostKey={focus} header={header} open={switched ? null : asked} onOpen={onOpen} />;
}

function UstabasiWall({ hostKey: focus, header, open: asked = null, onOpen }: {
  hostKey: string | null;
  header?: React.ReactNode;
  open?: number | null;
  onOpen?: (id: number | null) => void;
}) {
  const { hosts, call } = useFleet();
  const slot = focus ? hosts[focus] : null;
  const online = slot?.status === 'online';

  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Status | 'all'>('all');
  const [own, setOwn] = useState<number | null>(asked);
  const openId = onOpen ? asked : own;
  const setOpenId = onOpen ?? setOwn;
  const [now, setNow] = useState(Date.now() / 1000);
  const loading = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, []);

  const load = useCallback(async () => {
    if (!focus || !online || loading.current) return;
    loading.current = true;
    try {
      const next = await call(focus, 'ustabasi.list', {}) as Snapshot;
      if (!mounted.current) return;
      setSnap(next);
      setError(null);
    } catch (e: any) {
      if (!mounted.current) return;
      // An older daemon has no such handler; say so once and stop guessing.
      setError(e?.message || tl('poolThatComputerDidNot'));
    } finally {
      loading.current = false;
    }
  }, [focus, online, call]);

  useEffect(() => {
    load();
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [load]);

  const groups = useMemo(() => {
    const all = snap?.tickets || [];
    return groupByProject(filter === 'all' ? all : all.filter((t) => t.status === filter));
  }, [snap, filter]);
  const shown = useMemo(() => groups.reduce((n, g) => n + g.tickets.length, 0), [groups]);

  const open = openId != null ? (snap?.tickets || []).find((t) => t.id === openId) || null : null;
  const counts = useMemo(() => {
    const c: Partial<Record<Status, number>> = {};
    for (const t of snap?.tickets || []) c[t.status] = (c[t.status] || 0) + 1;
    return c;
  }, [snap]);

  const tickAge = snap?.queue?.last_tick ? now - snap.queue.last_tick : null;
  const stale = tickAge != null && tickAge > TICK_STALE_S;
  const paused = snap?.queue?.paused_until && snap.queue.paused_until > now
    ? new Date(snap.queue.paused_until * 1000) : null;

  const sendNote = useCallback(async (id: number, text: string) => {
    if (!focus) throw new Error(tl('errNoComputer'));
    const r = await call(focus, 'ustabasi.note', { id, text }) as { message?: string };
    await load();
    return r?.message || tl('ustabasiNoteAdded');
  }, [focus, call, load]);

  return (
    <div style={{
      flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column',
      background: T.bg, overflow: 'hidden',
    }}>
      <div style={{
        flexShrink: 0, borderBottom: `1px solid ${T.line}`,
        padding: '18px 24px 12px', display: 'flex', flexDirection: 'column', gap: 12,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
          {header}
          <SectionHeader
            kind="page" title="Ustabasi"
            note={`${tl('nRunning', { n: counts.running || 0 })} · `
              + tl('ustabasiWantAPerson', { v1: (counts.blocked || 0) + (counts.failed || 0) })}
          />
          {/* Whether the queue is alive at all. Tiles cannot tell you this:
              a supervisor that died leaves every tile exactly as it was. */}
          <Pill
            dot={tickAge == null ? 'quiet' : stale ? 'stuck' : 'running'}
            label={tickAge == null ? tl('ustabasiNeverTicked')
              : stale ? tl('ustabasiSilentFor', { duration: duration(tickAge * 1000) })
              : tl('ustabasiTickedAgo', { duration: duration(tickAge * 1000) })}
          />
          {paused && (
            <Tag
              mark={STATE_MARK.asking} tone="amber"
              label={tl('ustabasiPausedUntil', { v1: paused.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' }) })}
            />
          )}
        </div>

        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {FILTERS.map((f) => {
            const on = filter === f.key;
            const n = f.key === 'all' ? (snap?.tickets || []).length : (counts[f.key] || 0);
            return (
              <Pill
                key={f.key} face={on ? 'ink' : 'surface'}
                dot={f.key === 'all' ? null : MARK[f.key]}
                onClick={() => setFilter(f.key)}
                label={<>{f.label}<span style={{ ...mono, marginLeft: 6 }}>{n}</span></>}
              />
            );
          })}
        </div>
      </div>

      <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: 24 }}>
        {!online ? (
          <EmptyState
            title={tl('ustabasiThatComputerIsNot')}
            body={tl('ustabasiTheQueueLivesOn')}
          />
        ) : error ? (
          <EmptyState title={tl('ustabasiTheQueueDidNot')} body={error} />
        ) : !snap ? (
          <div style={{
            display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10,
            paddingTop: 40, ...mono, fontSize: 12.5, color: T.ink3,
          }}>
            <Spinner size={14} color={T.ink3} />{' '}{tl('ustabasiReadingTheQueue')}
          </div>
        ) : !snap.available ? (
          <EmptyState
            title={tl('runLogNoTicketQueueOn')}
            body={tl('ustabasiUstabasiIsAQueue')}
          />
        ) : shown === 0 ? (
          <EmptyState
            title={tl('ustabasiNothingHasThatState')}
            body={tl('ustabasiEveryTicketInThe')}
          />
        ) : (
          <Wall groups={groups} now={now} onOpen={setOpenId} />
        )}
      </div>

      {/* Clicking a tile opens the ticket as what it is: a conversation with a
          question at the end of it. The wall stays behind it, because the
          point of the wall is the other eleven tickets. */}
      {open && (
        <TicketChat
          t={open}
          tone={STATUS[open.status] || STATUS.queued}
          hostKey={focus}
          onChanged={load}
          onClose={() => setOpenId(null)}
          onNote={(text) => sendNote(open.id, text)}
        />
      )}
    </div>
  );
}
