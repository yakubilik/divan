/** One item of the company board, open over the right of it.
 *
 *  Plane's layout in Divan's clothes: the title and the description, what is
 *  asked of somebody, what happened, and a box to say something in; the
 *  properties in a narrow column beside them. The board stays where it is
 *  underneath, so closing this is the board exactly as it was left.
 *
 *  Every block of text says what it is, the way Jira's item page does: the
 *  words under Description (or a quiet line saying there are none), the
 *  properties as label and value rows in a box headed Details, and what
 *  happened under Activity. The state is not one of those rows: it is a button
 *  with a chevron at the top of the side column, over the Details box, which
 *  opens the list of states (Jira's status button).
 *
 *  Two things are kept still. The comment box is pinned to the foot, and the
 *  page over it is one scroll: the words, the question, the activity and the
 *  properties move together, and nothing inside them has a scroll of its own.
 *  What a poll brings goes under the last line without moving the ones being
 *  read.
 *
 *  What this caller may press is `controls` in `lib/board.ts`; the daemon
 *  decides, and a button that is not here is no guard. A person's request and
 *  the agent's question are drawn as the plain text they are.
 */
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type MutableRefObject, type ReactNode } from 'react';
import {
  AGENT, BOARD_STATES, COLUMN_ICON, MAX_COMMENT, NOBODY, PRIORITIES, activity, agentRole, asked, askedNow, assignTo, assigneeOf,
  controls, labelsOn, linked, priorityName, stateIcon, stateName, stateOf, toNewest, when,
  type ActivityRow, type BoardControls, type BoardState,
} from '../lib/board';
import { BOARD_POLL_MS, type BoardLive } from '../lib/board-live';
import { copyText } from '../lib/clipboard';
import { appendSpeech } from '../lib/dictate';
import { activeLang, errText, locale, t } from '../lib/i18n';
import { HOME, pathOf } from '../lib/nav';
import { KINDS, dayValue, fromValue, kindName, kindOf, plausibleDay, sprintsOf } from '../lib/plan';
import type { BoardChange, BoardItem, BoardItemDetail, BoardKind, BoardPriority, BoardRequest, BoardSnapshot } from '../lib/protocol';
import { STATE_MARK, T } from '../lib/theme';
import { EmptyState, Monogram, Pill } from '../ui/divan';
import { Spinner } from '../ui/kit';
import { Chip, LabelsChip, useDrop } from './BoardCreate';
import { AgentMark, KindGlyph, LINE, Letter, Line, PriorityGlyph, StateGlyph, WhoMark } from './BoardMarks';
import { DictatingComposer, MicButton, MicNote, useMic } from './Mic';

/** Where an item is, for the address and for a link to it. */
export const pathTo = (id: string): string => pathOf({ ...HOME, view: 'board', item: id });

const refusal = (e: any): string => errText(e?.code, e?.message);

/** What is being written under an item and has not been sent, while this tab is
 *  open: closing the item is not throwing it away. */
const drafts = new Map<string, string>();

function useDraft(key: string): [string, (next: string | ((was: string) => string)) => void] {
  const [text, setText] = useState(() => drafts.get(key) ?? '');
  return [text, (next) => {
    const value = typeof next === 'function' ? next(drafts.get(key) ?? '') : next;
    if (value) drafts.set(key, value); else drafts.delete(key);
    setText(value);
  }];
}

/** Focus is on the panel when it opens, and on its one scroll once it has
 *  something to scroll, so that the arrow keys, space and Page Down read it. */
export function usePeekFocus(loaded: boolean) {
  const panel = useRef<HTMLElement>(null);
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const here = panel.current;
    // Somebody already in a box of it is left there.
    if (here?.contains(document.activeElement) && document.activeElement !== here) return;
    (loaded ? body.current : here)?.focus({ preventScroll: true });
  }, [loaded]);
  return { panel, body };
}

export function BoardPeek({ hostKey, id, board, live, why, covered, onClose, onExpand }: {
  hostKey: string;
  id: string;
  board: BoardSnapshot;
  live: BoardLive;
  /** Why the queue was not asked to start it, when it was not. */
  why?: string;
  /** Something is open over this, and Esc is for that. */
  covered: boolean;
  onClose: () => void;
  onExpand: (item: BoardItem, slug: string) => void;
}) {
  const detail = live.opened?.detail ?? null;
  // The board's own is as the last move here left it; one that finished long
  // ago is not on the board any more.
  const item = board.items.find((i) => i.id === id) ?? detail?.item ?? null;
  const project = item && board.projects.find((p) => p.id === item.project_id);
  const may = item && controls(board, item);
  const { panel, body } = usePeekFocus(!!item && !!may && !live.opened?.refused);
  /** Something was said from here: the activity goes to it when it arrives. */
  const sent = useRef(false);
  const say = async (send: () => Promise<void>) => {
    sent.current = true;
    try { await send(); } catch (e) { sent.current = false; throw e; }
  };

  useEffect(() => {
    if (covered) return undefined;
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && !e.defaultPrevented && !e.isComposing) onClose(); };
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [covered, onClose]);

  return (<>
    <div className="dv-cb-over" style={{ background: T.scrim }} onMouseDown={(e) => {
      if (e.target !== e.currentTarget) return;
      e.preventDefault(); // the press would take the focus off the card it goes back to
      onClose();
    }}>
      <aside ref={panel} tabIndex={-1} role="dialog" aria-modal="true" aria-label={item?.ref ?? t('wordBoard')}
        className="dv-cb-peek" data-peek={id}>
        <header>
          {!!project && <><span className="in">{project.name}</span><i aria-hidden="true">/</i></>}
          {!!item && <KindGlyph kind={kindOf(item)} />}
          <span className="ref">{item?.ref}</span>
          <span className="tools">
            {!!item && <CopyLink path={pathTo(id)} />}
            {!!item && !!may?.expand && (
              <Tool name={t('boardOpenFull')} path={LINE.expand} onClick={() => onExpand(item, project?.slug ?? '')} />
            )}
            {!!item && <More item={item} />}
            <Tool name={t('divanClose')} path={LINE.cross} onClick={onClose} />
          </span>
        </header>
        {!!item && !!may && !live.opened?.refused ? (<>
          <div ref={body} className="body" tabIndex={-1}>
            <Main hostKey={hostKey} item={item} detail={detail} board={board} live={live} may={may} sent={sent} say={say} />
            <Properties item={item} detail={detail} board={board} live={live} may={may} why={why} />
          </div>
          <CommentBox hostKey={hostKey} id={id} me={board.you.name} onSend={(text) => say(() => live.comment(id, text))} />
        </>) : !!live.opened?.refused && <EmptyState title={live.opened.refused} />}
      </aside>
    </div>
  </>);
}

// ── the head ────────────────────────────────────────────────────────────────

export function Tool({ name, path, width, ...rest }: {
  name: string; path: string; width?: number;
} & Pick<React.ButtonHTMLAttributes<HTMLButtonElement>, 'onClick' | 'aria-haspopup' | 'aria-expanded'>) {
  return (
    <button type="button" className="tool" aria-label={name} title={name} {...rest}><Line path={path} size={18} width={width} /></button>
  );
}

function CopyLink({ path }: { path: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 1600);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <Tool name={copied ? t('copied') : t('preferenCopyLink')} path={copied ? LINE.check : LINE.link}
      onClick={() => { void copyText(location.origin + path).then(setCopied); }} />
  );
}

function More({ item }: { item: BoardItem }) {
  const { slot, at, toggle, close } = useDrop(200);
  return (
    <span ref={slot}>
      <Tool name={t('havuzMore')} path={LINE.more} width={2.4} aria-haspopup="menu" aria-expanded={!!at} onClick={toggle} />
      {!!at && (
        <div className="dv-menu" role="menu" aria-label={t('havuzMore')} style={at}>
          <button type="button" role="menuitem" onClick={() => { window.open(pathTo(item.id), '_blank', 'noopener'); close(); }}>
            <span>{t('lightboxOpenInATab')}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { void copyText(item.ref); close(); }}>
            <span>{t('boardCopyRef', { ref: item.ref })}</span>
          </button>
        </div>
      )}
    </span>
  );
}

// ── the words, what is asked, what happened ─────────────────────────────────

function Main({ hostKey, item, detail, board, live, may, sent, say }: {
  hostKey: string; item: BoardItem; detail: BoardItemDetail | null; board: BoardSnapshot; live: BoardLive; may: BoardControls;
  sent: MutableRefObject<boolean>; say: (send: () => Promise<void>) => Promise<void>;
}) {
  const { id } = item;
  const request = detail?.request ?? null;
  const words = (request?.what_and_why || detail?.summary || '').trim();
  const agent = detail?.agent;
  const criteria = (agent?.done_criteria ?? []).filter((c) => c.trim());
  // In the reader's language, so made again when that changes.
  const rows = useMemo(() => (detail ? activity(board, detail) : null),
    [detail?.activity, detail?.request, board.you, board.admin, board.people, activeLang()]); // eslint-disable-line react-hooks/exhaustive-deps
  const preview = request?.preview_note?.trim() ?? '';
  const heading = useId();
  return (
    <div className="main">
      <div className="top">
        {/* A request's own title, as it is now: the card keeps the one it was
            filed with. */}
        <h1>{request?.title || item.title}</h1>
        <section className="description" aria-labelledby={heading}>
          <h2 id={heading}>{t('boardDescription')}</h2>
          <div className="words">
            {!!words && <p className="said">{words}</p>}
            {!!preview && <p className="said" data-preview="">{linked(preview).map((part, i) => (
              part.href ? <a key={i} href={part.href} target="_blank" rel="noopener noreferrer">{part.text}</a> : part.text))}</p>}
            {/* Until the item's words have come, nothing is said about them. */}
            {!words && !preview && !!detail && <p className="none" data-none="">{t('boardNoDescription')}</p>}
            {!!agent && (!!agent.goal.trim() || !!criteria.length) && (
              <details className="agent">
                <summary><Line path={LINE.right} size={12} />{t('ticketAgentFace')}</summary>
                {!!agent.goal.trim() && <><h3>{t('ticketChGoal')}</h3><p className="said">{agent.goal.trim()}</p></>}
                {!!criteria.length && <><h3>{t('ticketDoneWhen')}</h3><ol>{criteria.map((c, i) => <li key={i}>{c}</li>)}</ol></>}
              </details>
            )}
          </div>
        </section>
        <Question hostKey={hostKey} id={id} now={asked(item, detail)} may={may}
          onAnswer={(text) => say(() => live.answer(id, text))} />
        {may.decide ? (
          <Decide hostKey={hostKey} id={id} busy={live.deciding.includes(id)} request={request}
            onDecide={(d, note) => live.decide(id, d, note, request?.digest ?? '')} />
        ) : item.waiting_approval && !!may.waitingFor && (
          <section className="ask"><Waiting name={may.waitingFor} /></section>
        )}
      </div>
      <section className="activity" aria-label={t('boardActivity')}>
        <h2>{t('boardActivity')}</h2>
        {rows ? <Activity rows={rows} sent={sent} /> : <div className="log" />}
      </section>
    </div>
  );
}

/** One of the answers, as long as its words are. */
const ANSWER = { height: 'auto', maxWidth: '100%', padding: '7px 16px', fontSize: 14, lineHeight: '20px',
                 whiteSpace: 'normal', textAlign: 'left', overflowWrap: 'anywhere' } as const;

const Waiting = ({ name }: { name: string }) => (
  <p className="waiting"><i className="needs" aria-hidden="true" />{t('boardWaitingFor', { name })}</p>
);

/** The agent's question, with the answers its own words offer and a box to
 *  reply in for the admin, and whose turn it is for everybody else. */
function Question({ hostKey, id, now, may, onAnswer }: {
  hostKey: string; id: string; now: ReturnType<typeof asked>; may: BoardControls;
  onAnswer: (text: string) => Promise<void>;
}) {
  const [reply, setReply] = useDraft(`${hostKey} ${id} answer`);
  const [busy, setBusy] = useState(false);
  const [given, setGiven] = useState(false);
  const [refused, setRefused] = useState('');
  const had = useRef(now);
  const q = askedNow(now, had.current, reply);
  had.current = q;
  // An answer is given once. The block stays until the queue has taken it; if
  // the agent is still asking a few polls later, that was not the answer.
  useEffect(() => {
    if (!given) return undefined;
    const timer = setTimeout(() => setGiven(false), 4 * BOARD_POLL_MS);
    return () => clearTimeout(timer);
  }, [given]);
  useEffect(() => { setGiven(false); setRefused(''); }, [now?.text]);
  if (!q) return null;

  const answer = async (text: string) => {
    if (busy || given || !text.trim()) return;
    setBusy(true);
    setRefused('');
    try {
      await onAnswer(text.trim());
      setGiven(true);
      setReply((was) => (was.trim() === text.trim() ? '' : was));
    } catch (e) { setRefused(refusal(e)); } finally { setBusy(false); }
  };
  const admin = may.answer || (!now && !may.waitingFor);
  return (
    <section className="ask" data-asking="" aria-label={t('ticketTheAgentIsAsking')}>
      <p className="q">{q.text}</p>
      {!!may.waitingFor && <Waiting name={may.waitingFor} />}
      {admin && (
        <>
          {!!q.answers.length && (
            <fieldset disabled={busy || given || !now} aria-busy={busy || undefined}>
              {q.answers.map((words, i) => (
                <Pill key={words} label={words} face={i ? 'outline' : 'amber'}
                  style={i ? { ...ANSWER, background: T.sLift } : ANSWER} onClick={() => void answer(words)} />
              ))}
            </fieldset>
          )}
          <DictatingComposer hostKey={hostKey} placeholder={t('askingReplyTo', { who: t('overviewCoder') })} value={reply}
            onChange={setReply} onSend={() => void answer(reply)} style={{ margin: 0, background: T.sLift }} pill />
        </>
      )}
      {!!refused && <p role="alert" className="refused">{refused}</p>}
    </section>
  );
}

/** Approve or reject a person's request. A rejection is read by the person who
 *  asked, so it is not sent without its reason. Nothing is decided before the
 *  request itself has been read: the decision is of what is on this page, and
 *  goes back with its digest. */
function Decide({ hostKey, id, busy, request, onDecide }: {
  hostKey: string; id: string; busy: boolean; request: BoardRequest | null;
  onDecide: (decision: 'approve' | 'reject', note: string) => Promise<void>;
}) {
  const [note, setNote] = useDraft(`${hostKey} ${id} decide`);
  const [last, setLast] = useState<'approve' | 'reject'>('approve');
  const [refused, setRefused] = useState('');
  const box = useRef<HTMLElement>(null);
  const decide = async (decision: 'approve' | 'reject') => {
    if (busy || !request) return;
    if (decision === 'reject' && !note.trim()) { box.current?.querySelector('input')?.focus(); return; }
    setLast(decision);
    setRefused('');
    try { await onDecide(decision, note.trim()); setNote(''); } catch (e) { setRefused(refusal(e)); }
  };
  const wait = (decision: string, name: string, colour: string) => (
    <>{busy && last === decision && <Spinner size={12} color={colour} />}{name}</>);
  return (
    <section ref={box} className="ask" data-decide="">
      <fieldset disabled={busy || !request} aria-busy={busy || undefined}>
        <Pill label={wait('approve', t('boardApprove'), T.onAmber)} face="amber" style={ANSWER} onClick={() => void decide('approve')} />
        <Pill label={wait('reject', t('boardReject'), T.ink)} face="outline" style={{ ...ANSWER, background: T.sLift }} onClick={() => void decide('reject')} />
      </fieldset>
      <DictatingComposer hostKey={hostKey} placeholder={t('boardReason')} value={note} onChange={setNote} style={{ margin: 0, background: T.sLift }} pill />
      {!!refused && <p role="alert" className="refused">{refused}</p>}
    </section>
  );
}

// ── what happened ───────────────────────────────────────────────────────────

const STILL = '(prefers-reduced-motion: reduce)';

/** The lines, one under another in the page's own scroll. What a poll brings
 *  from anybody else goes under the last line and moves nothing; what this
 *  person has just said is brought into view. */
export function Activity({ rows, sent }: { rows: ActivityRow[]; sent: MutableRefObject<boolean> }) {
  const lines = useRef<HTMLOListElement>(null);
  const newest = useRef<string | null>(null);

  useLayoutEffect(() => {
    const last = rows.at(-1)?.id ?? null;
    if (newest.current != null && toNewest(newest.current, rows, sent.current)) {
      lines.current?.lastElementChild?.scrollIntoView({ block: 'nearest', behavior: window.matchMedia(STILL).matches ? 'instant' : 'smooth' });
      sent.current = false;
    }
    newest.current = last;
  }, [rows]); // eslint-disable-line react-hooks/exhaustive-deps

  const now = Date.now() / 1000;
  return (
    <div className="log">
      <ol ref={lines} className="lines" role="log" aria-label={t('boardActivity')}>
        {rows.map((r) => <Entry key={r.id} row={r} now={now} />)}
      </ol>
    </div>
  );
}

/** The state each of the line's marks stands for, which the stylesheet draws. */
const MARK_STATE = Object.fromEntries(Object.entries(STATE_MARK).map(([state, glyph]) => [glyph, state]));

function Entry({ row, now }: { row: ActivityRow; now: number }) {
  const stamp = new Date(row.at * 1000);
  const time = row.at > 0 && (
    <time dateTime={stamp.toISOString()} title={stamp.toLocaleString(locale())}>{when(row.at, now)}</time>
  );
  if (row.kind === 'said') {
    return (
      <li className="comment" data-row={row.id} data-mine={row.mine || undefined}>
        <Letter name={row.who} size={28} />
        <div><p className="by"><b>{row.who}</b>{time}</p><p className="text">{row.text}</p></div>
      </li>
    );
  }
  return (
    <li className="event" data-row={row.id}>
      <i aria-hidden="true" data-mark={MARK_STATE[row.mark]} style={{ color: T[row.tone] }}>{row.mark}</i>
      <p><b>{row.who}</b> {row.what}{time}{!!row.note && <span className="note">{row.note}</span>}</p>
    </li>
  );
}

// ── saying something ────────────────────────────────────────────────────────

export function CommentBox({ hostKey, id, me, onSend }: {
  hostKey: string; id: string; me: string; onSend: (text: string) => Promise<void>;
}) {
  const [text, setText] = useDraft(`${hostKey} ${id} comment`);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  const mic = useMic({ hostKey, scopeKey: id, onCommit: (chunk) => setText((was) => appendSpeech(was, chunk).slice(0, MAX_COMMENT)) });
  const send = async () => {
    if (mic.here && mic.state !== 'idle') { mic.stop(); return; }
    if (busy || !text.trim()) return;
    setBusy(true);
    setRefused('');
    try {
      await onSend(text.trim());
      // What was typed on while it was on its way is the next one.
      setText((was) => (was.startsWith(text) ? was.slice(text.length).trimStart() : was));
    } catch (e) { setRefused(refusal(e)); } finally { setBusy(false); }
  };
  return (
    <form className="say" onSubmit={(e) => { e.preventDefault(); void send(); }}>
      <Letter name={me} size={28} />
      <div className="field">
        <div className="box">
          <textarea name="comment" rows={1} maxLength={MAX_COMMENT} value={mic.interim ? appendSpeech(text, mic.interim) : text}
            readOnly={mic.locked}
            aria-label={t('boardLeaveComment')} placeholder={mic.state === 'listening' ? t('micListening') : t('boardLeaveComment')}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void send(); } }} />
          <MicButton mic={mic} size={32} bare />
          <button type="submit" className="send" aria-label={t('waitingComment')} title={t('waitingComment')}
            disabled={busy || (!text.trim() && !(mic.here && mic.state !== 'idle'))} aria-busy={busy || undefined}>
            <Line path="M8 12.5v-9M4.4 7.1 8 3.5l3.6 3.6" size={16} width={1.8} />
          </button>
        </div>
        {/* Why it was not taken, in room the line has. */}
        <span className="refused" role="alert">{refused || <MicNote mic={mic} />}</span>
      </div>
    </form>
  );
}

// ── the properties ──────────────────────────────────────────────────────────

/** What it is and where it is planned: its kind, its sprint, its epic and the
 *  card a subtask belongs to; an epic has its days instead. A parent picked
 *  makes it a subtask, and none makes a subtask a task again. */
function Planning({ item, board, may, onChange }: {
  item: BoardItem; board: BoardSnapshot; may: boolean; onChange: (fields: BoardChange) => void;
}) {
  const kind = kindOf(item);
  const mine = board.items.filter((i) => i.project_id === item.project_id && i.id !== item.id);
  const sprints = sprintsOf(board, item.project_id).filter((s) => s.state !== 'closed' || s.id === item.sprint_id);
  const sprint = sprints.find((s) => s.id === item.sprint_id);
  const epics = mine.filter((i) => kindOf(i) === 'epic');
  const epic = epics.find((e) => e.id === item.epic_id);
  const parents = mine.filter((i) => ['story', 'task', 'bug'].includes(kindOf(i)));
  const parent = parents.find((p) => p.id === item.parent_id);
  const glyph = <KindGlyph kind={kind} />;
  const date = (key: 'start_at' | 'due_at', label: string) => (
    <Property label={label}>
      {may ? <DayField at={item[key]} label={label} onChange={(at) => onChange({ [key]: at })} />
        : <Said text={dayValue(item[key]) || t('none')} quiet={item[key] == null} />}
    </Property>
  );
  return (<>
    <Property label={t('planType')}>
      {may ? (
        <Chip name={t('planType')} text={kindName(kind)} lead={glyph} value={kind}
          onPick={(v) => { if (v !== kind) onChange({ kind: v as BoardKind, ...(kind === 'subtask' ? { parent_id: '' } : {}) }); }}
          choices={KINDS.filter((k) => k !== 'subtask' || kind === 'subtask').map((k) => ({ value: k, label: kindName(k), lead: <KindGlyph kind={k} /> }))} />
      ) : <Said lead={glyph} text={kindName(kind)} />}
    </Property>
    {kind === 'epic' ? <>{date('start_at', t('planStart'))}{date('due_at', t('planEnd'))}</> : <>
      <Property label={t('planSprint')}>
        {may ? (
          <Chip name={t('planSprint')} text={sprint?.name ?? t('boardBacklog')} value={item.sprint_id ?? ''} lead={<Line path={LINE.calendar} />}
            onPick={(v) => { if (v !== (item.sprint_id ?? '')) onChange({ sprint_id: v }); }}
            choices={[{ value: '', label: t('boardBacklog') }, ...sprints.map((s) => ({ value: s.id, label: s.name }))]} />
        ) : <Said text={sprint?.name ?? t('boardBacklog')} />}
      </Property>
      <Property label={t('planEpic')}>
        {may ? (
          <Chip name={t('planEpic')} text={epic?.title ?? t('none')} quiet={!epic} value={item.epic_id ?? ''} lead={epic && <KindGlyph kind="epic" />}
            onPick={(v) => { if (v !== (item.epic_id ?? '')) onChange({ epic_id: v }); }}
            choices={[{ value: '', label: t('none') }, ...epics.map((e) => ({ value: e.id, label: e.title, lead: <KindGlyph kind="epic" /> }))]} />
        ) : <Said text={epic?.title ?? t('none')} quiet={!epic} />}
      </Property>
      <Property label={t('planParent')}>
        {may ? (
          <Chip name={t('planParent')} text={parent ? `${parent.ref} ${parent.title}` : t('none')} quiet={!parent} value={item.parent_id ?? ''}
            onPick={(v) => {
              if (v === (item.parent_id ?? '')) return;
              onChange(v ? { kind: 'subtask', parent_id: v } : { kind: 'task', parent_id: '' });
            }}
            choices={[{ value: '', label: t('none') }, ...parents.map((p) => ({ value: p.id, label: `${p.ref} ${p.title}`, lead: <KindGlyph kind={kindOf(p)} /> }))]} />
        ) : <Said text={parent ? `${parent.ref} ${parent.title}` : t('none')} quiet={!parent} />}
      </Property>
    </>}
  </>);
}

/** A day of the plan, sent once it has been typed: when the field is left,
 *  on Enter, or when the item is closed with it changed. A browser reports a
 *  change for every part of the date typed, so a year on its way to `2027`
 *  passes `0002`, and one part cleared empties the whole value; neither is a
 *  day anybody meant. A half-typed date, or one whose year is not plausible, is
 *  put back to the stored day; a field emptied whole clears it. */
function DayField({ at, label, onChange }: { at: number | null | undefined; label: string; onChange: (at: number | null) => void }) {
  const stored = dayValue(at);
  const field = useRef<HTMLInputElement>(null);
  const send = useRef<(el: HTMLInputElement, leaving?: boolean) => void>(() => {});
  send.current = (el, leaving = false) => {
    const next = el.validity.badInput ? undefined : fromValue(el.value);
    if (next === undefined || (next != null && !plausibleDay(next))) { if (!leaving) el.value = stored; return; }
    if (el.value !== stored) onChange(next);
  };
  // A layout effect, whose cleanup runs while the field is still held.
  useLayoutEffect(() => () => { if (field.current) send.current(field.current, true); }, []);
  // Keyed by the stored day: one written from anywhere else is drawn.
  return <input key={stored} ref={field} type="date" className="dv-cb-date" defaultValue={stored} aria-label={label}
    onBlur={(e) => send.current(e.currentTarget)}
    onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); send.current(e.currentTarget); } }} />;
}

export function Property({ label, children }: { label: string; children: ReactNode }) {
  return <div className="property" data-property={label}><dt>{label}</dt><dd>{children}</dd></div>;
}

/** A property nobody here may change: its mark and its word. */
export const Said = ({ lead, text, quiet, code }: { lead?: ReactNode; text: string; quiet?: boolean; code?: boolean }) => (
  <span className="value" data-quiet={quiet || undefined} data-code={code || undefined}>{lead}<span className="t" title={text}>{text}</span></span>
);

function Properties({ item, detail, board, live, may, why }: {
  item: BoardItem; detail: BoardItemDetail | null; board: BoardSnapshot; live: BoardLive; may: BoardControls;
  why?: string;
}) {
  const [refused, setRefused] = useState('');
  const change = async (fields: BoardChange) => {
    setRefused('');
    try { await live.update(item.id, fields); } catch (e) { setRefused(refusal(e)); }
  };
  /** Labels pressed one after another, until the computer has the last. */
  const [picked, setPicked] = useState<string[] | null>(null);
  const label = async (labels: string[]) => {
    setPicked(labels);
    await change({ labels });
    setPicked((was) => (was === labels ? null : was));
  };
  const project = board.projects.find((p) => p.id === item.project_id);
  const request: BoardRequest | null = detail?.request ?? null;

  const state = item.cancelled ? t('boardCancelled') : stateName(stateOf(item));
  const glyph = <StateGlyph icon={why ? 'stuck' : stateIcon(item)} />;
  const who = assigneeOf(item);
  const role = agentRole(item);
  const name = !item.assignee ? t('overviewNobody')
    : item.assignee.kind === 'agent' ? t(role === 'verifier' ? 'ustabasiVerifier' : 'overviewCoder') : item.assignee.name;
  const mark = item.assignee?.kind === 'agent' ? <AgentMark role={role} size={22} /> : <WhoMark value={who} name={name} size={22} />;
  const bars = <PriorityGlyph priority={item.priority} />;
  const labels = picked ?? item.labels;
  const tags = labels.map((l) => <span key={l} className="label" title={l}>{l}</span>);
  const heading = useId();
  return (
    <div className="side">
      <div className="state" data-property={t('boardState')}>
        {may.move ? (
          <Chip name={t('boardState')} text={state} value={stateOf(item)}
            onPick={(v) => { if (v !== stateOf(item)) void live.move({ id: item.id, column: v as BoardState }); }}
            choices={BOARD_STATES.map((s) => ({ value: s, label: stateName(s), lead: <StateGlyph icon={COLUMN_ICON[s]} /> }))}>
            {glyph}<span className="t" title={state}>{state}</span><Line path={LINE.down} size={14} width={1.6} />
          </Chip>
        ) : <Said lead={glyph} text={state} />}
      </div>
      <section className="details" aria-labelledby={heading}>
        <h2 id={heading}>{t('boardDetails')}</h2>
        <dl>
          <Property label={t('boardAssignee')}>
            {may.assign ? (
              <Chip name={t('boardAssignee')} text={name} quiet={!item.assignee} lead={mark} value={who}
                onPick={(v) => {
                  if (v !== who) void change({ assignee: assignTo(v) });
                }}
                choices={[...board.people.map((p) => ({ value: p.key, label: p.name })), { value: AGENT, label: t('overviewCoder') },
                  { value: NOBODY, label: t('overviewNobody') }]
                  .map((c) => ({ ...c, lead: <WhoMark value={c.value} name={c.label} size={22} /> }))} />
            ) : <Said lead={item.assignee && mark} text={name} quiet={!item.assignee} />}
          </Property>
          <Planning item={item} board={board} may={may.edit} onChange={(fields) => void change(fields)} />
          <Property label={t('boardPriority')}>
            {may.edit ? (
              <Chip name={t('boardPriority')} text={priorityName(item.priority)} quiet={item.priority === 'none'} lead={bars} value={item.priority}
                onPick={(v) => { if (v !== item.priority) void change({ priority: v as BoardPriority }); }}
                choices={PRIORITIES.map((p) => ({ value: p, label: priorityName(p), lead: <PriorityGlyph priority={p} /> }))} />
            ) : <Said lead={bars} text={priorityName(item.priority)} quiet={item.priority === 'none'} />}
          </Property>
          <Property label={t('boardLabels')}>
            {may.edit ? (
              <LabelsChip labels={labels} known={labelsOn(board.items.filter((i) => i.project_id === item.project_id), labels)}
                empty={t('none')} quiet={!labels.length} onChange={(next) => void label(next)}>{tags}</LabelsChip>
            ) : labels.length ? <span className="tags">{tags}</span> : <Said text={t('none')} quiet />}
          </Property>
          <Property label={t('workProject')}>
            <Said lead={!!project && <Monogram name={project.name} size={22} style={{ fontSize: 12 }} />} text={project?.name ?? ''} />
          </Property>
          {!!request?.repo && <Property label={t('ticketRepository')}><Said text={request.repo} code /></Property>}
          {!!request?.branch && <Property label={t('overviewBranch')}><Said text={request.branch} code /></Property>}
        </dl>
      </section>
      {!!(refused || why) && <p role="alert" className="refused">{refused || why}</p>}
    </div>
  );
}
