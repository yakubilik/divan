/** One ticket (HANDOVER §4.4).
 *
 *  Two columns. The main one is the human face in a ~560px column — the status,
 *  `#no · column`, the title and the two or three sentences a person wrote —
 *  then, when the agent is asking, its question in an amber-edged card with the
 *  answers it offers; then Live, the latest steps of the run as a mono time and
 *  a sentence, with the one line you can say into it; then the Agent face, shut
 *  (`<details>`): Goal, Done when, Test, Files. The side column is Column,
 *  Executor, Machine, Branch, Runs alone and Opened; under it what the ticket's
 *  runs took and used (`lib/usage.ts`), and what can be done to the queue's
 *  ticket — the buttons the wall's ticket window has.
 *
 *  **No agent text on the human face.** The title and the sentences are
 *  `human()`, which reads those two fields and nothing else; the brief is
 *  `brief()` and lives behind the Agent face. The agent's question is the one
 *  thing an agent wrote that is on the page open, because it is addressed to
 *  the reader and the page exists to answer it. Live is the run's own steps.
 *
 *  The brief and the queue's ticket come from the machine that holds the card,
 *  asked for when the page opens and again when the board says the card has
 *  changed. Until they come the page is what the board already holds.
 *
 *  `Runs alone` is drawn as `off` with no switch: the daemon keeps no such
 *  setting on a card or a ticket yet, so there is nothing a switch could send.
 */
import { useEffect, useRef, useState } from 'react';
import {
  cancelTicket, cardGet, deleteTicket, editTicket, moveCard, prioritiseTicket, restartTicket, setExecutor,
  ticketNote, updateCard,
} from '../lib/actions';
import { clock, executorWord } from '../lib/overview';
import { status as statusOf } from '../lib/board';
import { short } from '../lib/compose';
import { uptime } from '../lib/format';
import {
  QUEUE_WORD, STEPS_SHOWN, brief, human, question, queueActs, side, steps,
  type QueueAct, type Said,
} from '../lib/ticket';
import { UNAVAILABLE, usageFace, type TicketUsage } from '../lib/usage';
import { useRun } from '../lib/run';
import { RunLog } from '../components/RunLog';
import { Report } from '../components/Report';
import { MicButton, MicNote, useMic } from '../components/Mic';
import { appendSpeech } from '../lib/dictate';
import { useFleet } from '../lib/fleet';
import { useDivanStore, type MergedCard, type MergedProject } from '../lib/divan';
import type { DivanCardFull, DivanExecutor } from '../lib/protocol';
import type { Ticket as QueueTicket } from '../lib/ustabasi';
import { cardChanges, statusWord, type CardFields } from '../lib/ustabasi';
import { t } from '../lib/i18n';

/** What came back from the machine that holds the card, and nothing invented
 *  while it is on its way. */
export interface Opened {
  full: DivanCardFull | null;
  ticket: QueueTicket | null;
  error: string | null;
  usage?: TicketUsage | null;
}

const NOTHING: Opened = { full: null, ticket: null, error: null };

/** How often a ticket that is running is asked about again: its runs end and
 *  begin without the card moving, and each one that ends brings its figures. */
const RUNNING_POLL_MS = 15000;

/** How much of the sentences under the title a page opens on. */
const SUMMARY_LINES = 7;

const FAILED = () => t('ticketDidNotReach');

export interface TicketProps {
  card: MergedCard;
  project: MergedProject | null;
  index: number;
  now: number;
  onProject: () => void;
}

/** The page, and the one request it makes. Asked for when the page opens,
 *  again when the board says the card has moved on, and after anything this
 *  page did to the queue. Keyed per card so moving straight from one card to
 *  another never carries over edits, live notes or the previous card's brief. */
export function Ticket(props: TicketProps) {
  return <TicketLoaded key={`${props.card.host}:${props.card.id}`} {...props} />;
}

function TicketLoaded(props: TicketProps) {
  const { card } = props;
  const [got, setGot] = useState<Opened>(NOTHING);
  const [tick, setTick] = useState(0);
  const online = useFleet((s) => s.hosts[card.host]?.status === 'online');
  const wasOnline = useRef(online);

  useEffect(() => {
    if (online && !wasOnline.current) setTick((n) => n + 1);
    wasOnline.current = online;
  }, [online]);

  useEffect(() => {
    let mine = true;
    setGot((was) => ({ ...was, error: null }));
    cardGet(card.host, card.id)
      .then((answer) => {
        if (!mine) return;
        setGot({ full: answer?.card ?? null, ticket: answer?.ticket ?? null, error: null,
                 usage: answer?.usage ?? null });
      })
      .catch((e) => {
        if (!mine) return;
        setGot((was) => ({ ...was, error: e?.message ?? FAILED() }));
      });
    return () => { mine = false; };
  }, [card.host, card.id, card.updated_at, tick]);

  const running = got.ticket?.status === 'running' || card.agent_status === 'running';
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setTick((n) => n + 1), RUNNING_POLL_MS);
    return () => clearInterval(timer);
  }, [running]);

  return <TicketPage {...props} opened={got} onChanged={() => setTick((n) => n + 1)} />;
}

interface WroteField {
  value: string;
  from: string;
  at: number | undefined;
}

/** …and the page itself: a render of what is in hand and nothing else. */
export function TicketPage(props: TicketProps & { opened?: Opened; onChanged?: () => void }) {
  return <TicketPageBody key={`${props.card.host}:${props.card.id}`} {...props} />;
}

function TicketPageBody({
  card, project, now, onProject, opened: got = NOTHING, onChanged,
}: TicketProps & { opened?: Opened; onChanged?: () => void }) {
  const [wrote, setWrote] = useState<{ title?: WroteField; summary?: WroteField }>({});
  const [failed, setFailed] = useState<string | null>(null);
  const [whole, setWhole] = useState(false);
  const [long, setLong] = useState(false);
  /** What was said into the run from this page, in its place among the steps. */
  const [said, setSaid] = useState<Said[]>([]);
  const [sayError, setSayError] = useState<string | null>(null);
  /** The question that was answered from here, by the moment it was asked: the
   *  card leaves the asking state the moment the answer has gone, and comes
   *  back only if the board stamps a new question. */
  const [answered, setAnswered] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const say = useRef<HTMLInputElement | null>(null);
  const run = useRun(card.host, card.ustabasi_id, got.ticket);
  const face = human(card);
  const baseSummary = face.bare ? '' : face.summary;
  const keepTitle = !!wrote.title && face.title === wrote.title.from && card.updated_at === wrote.title.at;
  const keepSummary = !!wrote.summary && baseSummary === wrote.summary.from && card.updated_at === wrote.summary.at;

  useEffect(() => {
    if ((wrote.title && !keepTitle) || (wrote.summary && !keepSummary)) {
      setWrote((was) => ({
        title: keepTitle ? was.title : undefined,
        summary: keepSummary ? was.summary : undefined,
      }));
    }
  }, [wrote.title, wrote.summary, keepTitle, keepSummary]);

  const refresh = () => {
    void useDivanStore.getState().load(card.host);
    onChanged?.();
  };

  const write = async (fields: { title?: string; summary?: string }) => {
    setFailed(null);
    setWrote((was) => ({
      title: fields.title !== undefined ? { value: fields.title, from: face.title, at: card.updated_at } : was.title,
      summary: fields.summary !== undefined ? { value: fields.summary, from: baseSummary, at: card.updated_at } : was.summary,
    }));
    try {
      await updateCard(card.host, card.id, fields);
      void useDivanStore.getState().load(card.host);
    } catch (e: any) {
      setWrote((was) => ({
        title: fields.title !== undefined ? undefined : was.title,
        summary: fields.summary !== undefined ? undefined : was.summary,
      }));
      setFailed(e?.message ?? FAILED());
    }
  };

  const hand = async (executor: DivanExecutor | null) => {
    setFailed(null);
    try {
      await setExecutor(card.host, card.id, executor);
      void useDivanStore.getState().load(card.host);
    } catch (e: any) {
      setFailed(e?.message ?? FAILED());
    }
  };

  /** The frame's one move off this page: the same drop the board makes into
   *  Queued, for a card that is in progress. */
  const requeue = async () => {
    setFailed(null);
    try {
      await moveCard(card.host, card.id, 'queued');
      refresh();
    } catch (e: any) {
      setFailed(e?.message ?? FAILED());
    }
  };

  /** One sentence into the run: the queue's note, which is the live channel the
   *  ticket chat has always used. It is on Live the moment it is sent, and off
   *  it again if the machine would not take it. */
  const tell = async (words: string): Promise<boolean> => {
    if (card.ustabasi_id == null) return false;
    const mine: Said = { id: `said-${Date.now()}`, at: Date.now() / 1000, text: words };
    setSaid((list) => [...list, mine]);
    setSayError(null);
    setSending(true);
    try {
      await ticketNote(card.host, card.ustabasi_id, words);
      refresh();
      return true;
    } catch (e: any) {
      setSaid((list) => list.filter((s) => s.id !== mine.id));
      setSayError(e?.message ?? FAILED());
      return false;
    } finally {
      setSending(false);
    }
  };

  const ask = question(card, got.ticket);
  const askedAt = `${card.agent_status}:${card.agent_status_at ?? ''}`;
  const asking = !!ask && answered !== askedAt;
  const st = statusOf(card);
  const lines = steps(run.turns, said, run.stamps, run.live, got.ticket);
  const rows = side(card, now, uptime);
  const label = project?.name ?? card.machine;

  return (
    <div className="dv-cols2 dv-ticket" data-ticket={card.id}>
      <main>
        <section data-human="">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {/* An answer sent from here is the end of the asking, whatever the
                board says until it is read again. */}
            {ask && !asking
              ? <span className="dv-status dv-status--idle" data-status="answered"><i />{t('ticketAnswered')}</span>
              : !!st && <span className={`dv-status dv-status--${st.kind}`} data-status={st.word}><i />{st.word}</span>}
            <span className="dv-meta">
              <a href={project ? `/p/${encodeURIComponent(project.key)}` : '#'} className="dv-link"
                onClick={(e) => { e.preventDefault(); onProject(); }}>{label}</a>
              {card.ustabasi_id != null ? ` · #${card.ustabasi_id}` : ''}
              {` · ${rows[0].value}`}
            </span>
          </div>
          <h1 className="dv-ticket-title">
            <Writable value={keepTitle ? wrote.title!.value : face.title} label={t('ticketTheCardSTitle')}
              onSave={(text) => void write({ title: text })} />
          </h1>
          <h3 className="dv-ticket-head" id="t-description">{t('boardDescription')}</h3>
          <div className="dv-ticket-body">
            <Writable
              value={keepSummary ? wrote.summary!.value : baseSummary}
              placeholder={t('ticketNobodyHasWrittenThe')}
              label={t('ticketWhatThisCardIs')} multiline
              onSave={(text) => void write({ summary: text })}
              clamp={whole ? null : SUMMARY_LINES} onOverflow={setLong}
            />
            {long && (
              <button type="button" className="dv-btn dv-btn--ghost dv-hit" style={{ marginTop: 4, paddingLeft: 0 }}
                onClick={() => setWhole((w) => !w)}>{whole ? t('ticketShowLess') : t('ticketReadAll')}</button>
            )}
          </div>
          {!!failed && <p className="dv-meta" style={{ margin: '8px 0 0', color: 'var(--red)' }}>{t('ticketNotSaved', { failed })}</p>}
        </section>

        {asking && ask && (
          <article className={`dv-glass dv-wait dv-ask${ask.stuck ? ' dv-ask--stuck' : ''}`} data-asking="">
            <div className="dv-wait-head">
              <span data-held={ask.held ? '' : undefined}
                style={{ fontSize: 12.5, fontWeight: 500,
                         color: ask.held ? 'var(--ink-2)' : ask.stuck ? 'var(--red)' : 'var(--amber)' }}>
                {ask.held ? t('ticketHermesIsOnIt') : ask.stuck ? t('ticketTheAgentStopped') : t('ticketTheAgentIsAsking')}
              </span>
              {card.agent_status_at != null && (
                <span className="dv-meta" style={{ marginLeft: 'auto' }}>{short(now - card.agent_status_at)}</span>
              )}
            </div>
            <p className="dv-wait-q">{ask.text}</p>
            {card.ustabasi_id != null && (
              <div className="dv-wait-actions">
                {ask.answers.map((words, i) => (
                  <button key={words} type="button" disabled={sending}
                    className={`dv-btn dv-hit${i === 0 ? ' dv-btn--amber' : ''}`}
                    onClick={async () => { if (await tell(words)) setAnswered(askedAt); }}>{words}</button>
                ))}
                <button type="button" className={`dv-btn dv-hit${ask.answers.length ? ' dv-btn--ghost' : ''}`}
                  onClick={() => say.current?.focus()}>{t('dashboarReply')}</button>
              </div>
            )}
          </article>
        )}

        {/* What the ticket came back with — the documents it wrote, read. */}
        {card.ustabasi_id != null && (
          <Report host={card.host} ticket={card.ustabasi_id} status={card.agent_status ?? ''} />
        )}

        <section aria-labelledby="t-live" data-live="">
          <div className="dv-sec">
            <h3 id="t-live">{t('ticketLive')}</h3>
            <span className="dv-meta">{[executorWord(card.executor), card.machine].filter(Boolean).join(' · ')}</span>
          </div>
          <div className="dv-glass dv-livebox">
            {lines.length ? lines.slice(-STEPS_SHOWN).map((l) => (
              <div key={l.id} className="dv-live" data-step={l.mine ? 'mine' : l.now ? 'now' : ''}>
                <span className="dv-meta dv-step-at">{l.at == null ? '' : clock(l.at)}</span>
                <span className="t" style={{ color: l.now || l.mine ? 'var(--ink)' : 'var(--ink-2)' }}>
                  {l.text}{l.now ? t('ticketNow') : ''}
                </span>
              </div>
            )) : (
              <p className="dv-livebox-quiet">
                {card.ustabasi_id == null
                  ? t('ticketNothingRunsOnThis')
                  : run.loading ? t('ticketReadingTheRun') : t('ticketNothingHasComeBack', { machine: card.machine })}
              </p>
            )}
            {card.ustabasi_id != null ? (
              <SayBox inputRef={say} hostKey={card.host} busy={sending}
                onSend={(text) => tell(text)} />
            ) : (
              <p className="dv-meta" style={{ margin: '10px 4px 0' }}>
                {t('ticketNoTicketBehindThis')}
              </p>
            )}
            {!!sayError && <p className="dv-meta" style={{ margin: '8px 4px 0', color: 'var(--red)' }}>{t('ticketNotSent', { sayError })}</p>}
          </div>
          {card.ustabasi_id != null && run.turns.length > 0 && (
            <details className="dv-run" style={{ marginTop: 10 }}>
              <summary className="dv-btn dv-btn--ghost dv-hit">{t('ticketTheWholeRun')}</summary>
              <div style={{ marginTop: 10 }}><RunLog run={run} hostKey={card.host} /></div>
            </details>
          )}
        </section>

        <AgentFace got={got} machine={card.machine} />
      </main>

      <aside>
        <Side card={card} rows={rows} onHand={(x) => void hand(x)} />
        {card.ustabasi_id != null && (
          <Usage usage={got.usage} now={now} loading={!got.full && !got.error} />
        )}
        {(card.column === 'in_progress' || card.column === 'review') && (
          <button type="button" className="dv-btn dv-btn--ghost dv-hit" onClick={() => void requeue()}>{t('ticketMoveBackToQueued')}</button>
        )}
        {card.ustabasi_id != null && (
          <Queue host={card.host} id={card.ustabasi_id} ticket={got.ticket} onChanged={refresh} />
        )}
        {!!got.error && !!(got.full || got.ticket) && (
          <p className="dv-meta" data-refresh-error="" style={{ margin: '0 4px', color: 'var(--red)' }}>
            {t('ticketDidNotHandThe', { machine: card.machine, error: got.error })}
          </p>
        )}
      </aside>
    </div>
  );
}

/** The one line you can say into a run: a labelled field, the microphone and
 *  the send button, in the pill the frame draws. */
function SayBox({ inputRef, hostKey, busy, onSend }: {
  inputRef: React.MutableRefObject<HTMLInputElement | null>;
  hostKey: string;
  busy: boolean;
  onSend: (text: string) => Promise<boolean>;
}) {
  const [words, setWords] = useState('');
  const latest = useRef(words);
  latest.current = words;
  const mic = useMic({ hostKey, onCommit: (chunk) => setWords(appendSpeech(latest.current, chunk)) });
  const shown = mic.interim ? appendSpeech(words, mic.interim) : words;
  const send = async () => {
    if (mic.state !== 'idle') { mic.stop(); return; }
    const text = words.trim();
    if (!text || busy) return;
    setWords('');
    if (!(await onSend(text))) setWords(text);
  };
  return (
    <>
      <form className="dv-say" onSubmit={(e) => { e.preventDefault(); void send(); }}>
        <label htmlFor="t-say" className="dv-hidden">{t('ticketSayOneSentenceTo2')}</label>
        <input id="t-say" ref={inputRef} value={shown} readOnly={mic.locked} autoComplete="off"
          placeholder={mic.state === 'listening' ? t('micListening') : t('ticketSayOneSentenceTo2')}
          onChange={(e) => setWords(e.target.value)} />
        <MicButton mic={mic} size={34} />
        <button type="submit" className="dv-send" aria-label={t('divanSend')} disabled={busy || (!words.trim() && mic.state === 'idle')}
          style={{ width: 34, height: 34 }}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6" /></svg>
        </button>
      </form>
      <MicNote mic={mic} />
    </>
  );
}

/** The brief, shut: Goal, Done when, Test, Files — and the constraints and
 *  notes where the card has any. A machine that would not hand it over and a
 *  card with none both say so inside it. */
function AgentFace({ got, machine }: { got: Opened; machine: string }) {
  const said = brief(got.full, got.ticket);
  const have = !!(got.full || got.ticket);
  const loading = !have && !got.error;
  return (
    <details className="dv-glass dv-agent" data-agent-face="">
      <summary className="dv-hit">
        <span>{t('ticketAgentFace')}</span>
        <span className="dv-meta" style={{ marginLeft: 'auto' }}>{t('ticketGoalDoneWhenTests')}</span>
      </summary>
      {!!got.error && (
        <p className="dv-agent-quiet">{t('ticketDidNotHandThe', { machine, error: got.error })}</p>
      )}
      {loading ? (
        <p className="dv-agent-quiet">{t('ticketAskingForIt', { machine })}</p>
      ) : !have ? null : said.empty ? (
        <p className="dv-agent-quiet">{t('ticketNobodyHasWrittenAn')}</p>
      ) : (
        <dl>
          <dt>{t('ticketChGoal')}</dt><dd>{said.goal || '—'}</dd>
          <dt>{t('ticketDoneWhen')}{said.passed ? ` · ${said.passed}` : ''}</dt>
          <dd>
            {said.criteria.length ? (
              <ul>
                {said.criteria.map((c, i) => (
                  <li key={i}>
                    {c.met != null && (
                      <span className="dv-meta" style={{ color: c.met ? 'var(--run)' : 'var(--red)', marginRight: 6 }}>
                        {c.met ? t('ticketMet') : t('ticketNotMet')}
                      </span>
                    )}
                    {c.text}
                  </li>
                ))}
              </ul>
            ) : '—'}
          </dd>
          <dt>{t('ticketTest')}</dt><dd className="mono">{said.verify || '—'}</dd>
          <dt>{t('ticketFiles')}</dt>
          <dd className="mono">{said.paths.length ? said.paths.map((f) => <div key={f}>{f}</div>) : '—'}</dd>
          {!!said.constraints.length && (
            <><dt>{t('ticketConstraints')}</dt><dd>{said.constraints.map((c, i) => <div key={i}>{c}</div>)}</dd></>
          )}
          {!!said.notes && <><dt>{t('ticketNotes')}</dt><dd>{said.notes}</dd></>}
        </dl>
      )}
    </details>
  );
}

/** Who a card can be handed to: the three a board offers, and Nobody, which
 *  is a value rather than the absence of one. A branch agent is named by its
 *  branch and is not one of them. */
const HANDS: { executor: DivanExecutor | null }[] = [
  { executor: 'coding_agent' }, { executor: 'assistant' }, { executor: 'human' }, { executor: null },
];

/** The side column: a box headed Details with six rows, and Executor can be
 *  pressed. Branch is the card's own label and nothing more — a branch has no
 *  page to open. */
function Side({ card, rows, onHand }: {
  card: MergedCard;
  rows: ReturnType<typeof side>;
  onHand: (executor: DivanExecutor | null) => void;
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  return (
    <section className="dv-glass dv-side" data-side="" aria-labelledby="t-details">
      <h3 className="dv-side-head" id="t-details">{t('boardDetails')}</h3>
      {rows.map((r) => {
        const value = (
          <>
            <span className={r.mono ? 'dv-meta v' : 'v'}>{r.value}</span>
            {!!r.note && <span className="dv-meta n">{r.note}</span>}
          </>
        );
        if (r.key === 'executor') {
          return (
            <div key={r.key} className="dv-side-row" style={{ position: 'relative' }}>
              <span className="l" id="t-executor">{r.label}</span>
              <button type="button" className="dv-side-press dv-hit" aria-haspopup="menu" aria-expanded={open}
                aria-labelledby="t-executor t-executor-v" title={t('ticketHandThisCardTo')}
                onClick={() => setOpen((o) => !o)}>
                <span id="t-executor-v" className="v">{r.value}</span>
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
              </button>
              {open && (
                <div className="dv-menu" role="menu" aria-label={t('ticketWhoDoesThisOne')} style={{ left: 'auto', right: 0 }}>
                  {HANDS.map((h) => (
                    <button key={h.executor ?? 'nobody'} type="button" role="menuitemradio"
                      aria-checked={h.executor === card.executor}
                      onClick={() => { setOpen(false); onHand(h.executor); }}>
                      <span>{executorWord(h.executor)}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          );
        }
        if (r.key === 'alone') {
          return (
            <div key={r.key} className="dv-side-row" data-row="alone">
              <span className="l">{r.label}</span>
              <span className="v">{r.value}</span>
              <span className="dv-meta n">{t('ticketNotSettableYet')}</span>
            </div>
          );
        }
        return (
          <div key={r.key} className="dv-side-row" data-row={r.key}>
            <span className="l">{r.label}</span>
            {value}
          </div>
        );
      })}
    </section>
  );
}

/** The daemon's clock, carried forward a second at a time between the moments
 *  the board hands a new one over — only while something is being timed. */
function useClock(now: number, going: boolean): number {
  const [at, setAt] = useState(now);
  useEffect(() => {
    setAt(now);
    if (!going) return;
    const from = Date.now();
    const timer = setInterval(() => setAt(now + (Date.now() - from) / 1000), 1000);
    return () => clearInterval(timer);
  }, [now, going]);
  return at;
}

/** What the ticket's runs took and used. Every figure says whose it is — one
 *  run's or the whole ticket's — and one nobody reported says `unavailable`. */
function Usage({ usage, now, loading }: {
  usage: TicketUsage | null | undefined; now: number; loading: boolean;
}) {
  const going = !!usage?.runs?.some((r) => r.live);
  const face = usageFace(usage, useClock(now, going));
  return (
    <section aria-labelledby="t-usage" data-usage="" data-live={face?.live ? 'true' : undefined}>
      <div className="dv-sec"><h3 id="t-usage">{t('ticketTimeAndUsage')}</h3></div>
      {!face ? (
        <p className="dv-meta" data-usage-none="" style={{ margin: '0 4px' }}>
          {loading ? t('ticketReadingTheRuns') : t('ticketRunTimeTokensAnd', { UNAVAILABLE })}
        </p>
      ) : (
        <div className="dv-glass dv-side dv-usage">
          {face.rows.map((r) => (
            <div key={r.key} className="dv-usage-row" data-row={r.key} data-missing={r.missing ? 'true' : undefined}>
              <div className="dv-usage-top">
                <span className="l">{r.label}<span className="dv-meta s">{r.scope}</span></span>
                <span className="dv-meta v">{r.value}</span>
                {!!r.tag && <span className="dv-meta n" data-tag="">{r.tag}</span>}
              </div>
              {!!r.fine && <p className="dv-meta f">{r.fine}</p>}
            </div>
          ))}
          {!!face.caveat && <p className="dv-meta f dv-usage-caveat" data-usage-caveat="">{face.caveat}</p>}
          {face.lines.length > 1 && (
            <details className="dv-usage-runs">
              <summary className="dv-meta dv-hit">{t('ticketRunByRun')}</summary>
              <table>
                <tbody>
                  {face.lines.map((l) => (
                    <tr key={l.id} data-run={l.id}>
                      <th scope="row">
                        {l.what}{l.live ? t('ticketNow') : ''}
                        {!!l.on && <span className="dv-meta" data-run-on="" style={{ display: 'block' }}>{l.on}</span>}
                      </th>
                      <td>{l.time}</td><td>{l.tokens}</td><td>{l.cost}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
        </div>
      )}
    </section>
  );
}

/** What can be done to the queue's ticket behind the card: the wall's ticket
 *  window's own buttons (`components/TicketChat.tsx`), by the same rule. Each
 *  asks the queue and puts its sentence on the page, the refusal included.
 *  Deleting asks first, on the page. */
function Queue({ host, id, ticket, onChanged }: {
  host: string; id: number; ticket: QueueTicket | null; onChanged: () => void;
}) {
  const [doing, setDoing] = useState<QueueAct | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const acts = queueActs(ticket?.status);
  if (!ticket) return null;

  const act = async (what: QueueAct, go: () => Promise<{ message?: string }>, after?: () => void) => {
    if (doing) return;
    setDoing(what);
    setError(null);
    setSaid(null);
    try {
      const r = await go();
      setSaid((r?.message || '').trim() || `${QUEUE_WORD[what]} — done`);
      after?.();
      onChanged();
    } catch (e: any) {
      setError(e?.message || t('ticketTheQueueRefusedTo', { v1: QUEUE_WORD[what].toLowerCase() }));
    } finally {
      setDoing(null);
    }
  };

  const press = (what: QueueAct) => {
    if (what === 'edit') { setDeleting(false); setEditing((e) => !e); return; }
    if (what === 'delete') { setEditing(false); setDeleting((d) => !d); return; }
    const go = what === 'stop' ? () => cancelTicket(host, id)
      : what === 'next' ? () => prioritiseTicket(host, id)
      : () => restartTicket(host, id);
    void act(what, go);
  };

  return (
    <section aria-labelledby="t-queue" data-queue="">
      <div className="dv-sec"><h3 id="t-queue">{t('ticketTheQueueSTicket')}</h3><span className="dv-meta">#{id} · {statusWord(ticket.status)}</span></div>
      <div className="dv-wait-actions">
        {acts.map((a) => (
          <button key={a} type="button" disabled={!!doing}
            className={`dv-btn dv-hit${a === 'stop' || a === 'delete' ? ' dv-btn--ghost dv-btn--danger' : ''}`}
            aria-expanded={a === 'edit' ? editing : a === 'delete' ? deleting : undefined}
            onClick={() => press(a)}>{doing === a ? `${QUEUE_WORD[a]}…` : QUEUE_WORD[a]}</button>
        ))}
      </div>
      {editing && (
        <Editor ticket={ticket} busy={doing === 'edit'} onClose={() => setEditing(false)}
          onSave={(card) => {
            // Only what was changed goes: a field left as it was is not rewritten.
            const changes = cardChanges(ticket, card);
            if (!Object.keys(changes).length) { setEditing(false); return; }
            void act('edit', () => editTicket(host, id, changes), () => setEditing(false));
          }} />
      )}
      {deleting && (
        <div className="dv-glass dv-confirm" role="group" aria-label={t('ticketDelete', { id })}>
          <p>{t('ticketChDeleteAndEverythingThe', { id })}</p>
          <div className="dv-wait-actions">
            <button type="button" className="dv-btn dv-hit" onClick={() => setDeleting(false)}>{t('ticketChKeepIt')}</button>
            <button type="button" className="dv-btn dv-btn--ghost dv-btn--danger dv-hit" disabled={!!doing}
              onClick={() => void act('delete', () => deleteTicket(host, id), () => setDeleting(false))}>
              {doing === 'delete' ? t('ticketChDeleting') : t('ticketChDeleteIt')}
            </button>
          </div>
        </div>
      )}
      {!!said && <p className="dv-meta" style={{ margin: '10px 4px 0' }}>{said}</p>}
      {!!error && <p className="dv-meta" style={{ margin: '10px 4px 0', color: 'var(--red)' }}>{error}</p>}
    </section>
  );
}

/** What a ticket asks for, open for rewriting: one criterion a line, because a
 *  verifier answers them one by one. */
function Editor({ ticket, busy, onSave, onClose }: {
  ticket: QueueTicket; busy: boolean;
  onSave: (card: CardFields) => void;
  onClose: () => void;
}) {
  const [title, setTitle] = useState(ticket.title);
  const [goal, setGoal] = useState(ticket.goal);
  const [criteria, setCriteria] = useState((ticket.done_criteria || []).join('\n'));
  const [verify, setVerify] = useState(ticket.verify_cmd || '');
  const lines = criteria.split('\n').map((c) => c.trim()).filter(Boolean);
  return (
    <form className="dv-glass dv-editor" onSubmit={(e) => {
      e.preventDefault();
      onSave({ title: title.trim(), goal: goal.trim(), done_criteria: lines, verify_cmd: verify.trim() });
    }}>
      <div className="dv-field"><label htmlFor="q-title">{t('ticketChTicketTitle')}</label>
        <input id="q-title" value={title} onChange={(e) => setTitle(e.target.value)} /></div>
      <div className="dv-field"><label htmlFor="q-goal">{t('ticketChGoal')}</label>
        <textarea id="q-goal" rows={3} value={goal} onChange={(e) => setGoal(e.target.value)} /></div>
      <div className="dv-field"><label htmlFor="q-done">{t('ticketDoneCriteriaOneA')}</label>
        <textarea id="q-done" rows={4} value={criteria} onChange={(e) => setCriteria(e.target.value)} /></div>
      <div className="dv-field"><label htmlFor="q-verify">{t('ticketChVerifyCommand')}</label>
        <input id="q-verify" value={verify} onChange={(e) => setVerify(e.target.value)} /></div>
      <div className="dv-wait-actions" style={{ alignItems: 'center' }}>
        <span className="dv-meta" style={{ marginRight: 'auto' }}>
          {lines.length} {lines.length === 1 ? t('ticketChCriterion') : t('ticketChCriteria')}
        </span>
        <button type="button" className="dv-btn dv-btn--ghost dv-hit" onClick={onClose}>{t('cancel')}</button>
        <button type="submit" className="dv-btn dv-btn--primary dv-hit" disabled={busy}>{busy ? t('ticketChSaving') : t('save')}</button>
      </div>
    </form>
  );
}

/** Make a field exactly as tall as what is in it, so pressing the text to
 *  correct it does not move the page. */
function fit(el: HTMLTextAreaElement | HTMLInputElement | null): void {
  if (!el || !(el instanceof HTMLTextAreaElement)) return;
  el.style.height = 'auto';
  el.style.height = `${el.scrollHeight}px`;
}

/** A card's face, written in place: press, type, Enter — or ⌘Enter where there
 *  are several lines — and Escape puts back what was there. It reads as text
 *  until it is pressed. */
function Writable({ value, placeholder, label, multiline, onSave, clamp, onOverflow }: {
  value: string;
  placeholder?: string;
  label: string;
  multiline?: boolean;
  onSave: (text: string) => void;
  clamp?: number | null;
  onOverflow?: (over: boolean) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value);
  const field = useRef<HTMLTextAreaElement | HTMLInputElement | null>(null);
  const view = useRef<HTMLButtonElement | null>(null);

  useEffect(() => { if (!editing) setText(value); }, [value, editing]);
  useEffect(() => {
    if (!editing) return;
    field.current?.focus();
    fit(field.current);
  }, [editing]);
  useEffect(() => {
    if (!onOverflow || !clamp) return;
    const el = view.current;
    onOverflow(!!el && el.scrollHeight - el.clientHeight > 1);
  }, [value, clamp, editing, onOverflow]);

  const done = () => {
    const words = text.trim();
    setEditing(false);
    if (words === value.trim()) return;
    onSave(words);
  };
  const stop = () => { setText(value); setEditing(false); };

  if (editing) {
    return multiline ? (
      <textarea
        ref={field as any} value={text} aria-label={label} className="dv-writing" rows={1}
        onChange={(e) => { setText(e.target.value); fit(e.currentTarget); }}
        onBlur={done}
        onKeyDown={(e) => {
          if (e.key === 'Escape') { e.preventDefault(); stop(); }
          if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); done(); }
        }}
      />
    ) : (
      <input
        ref={field as any} type="text" value={text} aria-label={label} className="dv-writing"
        onChange={(e) => setText(e.target.value)}
        onBlur={done}
        onKeyDown={(e) => {
          if (e.key === 'Escape') { e.preventDefault(); stop(); }
          if (e.key === 'Enter') { e.preventDefault(); done(); }
        }}
      />
    );
  }

  return (
    <button
      ref={view} type="button" className="dv-writable" onClick={() => setEditing(true)} title={t('ticketWrite', { label })}
      data-empty={value ? undefined : 'true'}
      style={clamp ? { display: '-webkit-box', WebkitLineClamp: clamp, WebkitBoxOrient: 'vertical', overflow: 'hidden' } : undefined}
    >{value || placeholder || t('ticketWrite', { label })}</button>
  );
}
