/** Meetings: recorded in this tab, kept in this browser until the computer has
 *  every piece, and written down into notes, speaker names, a transcript and a
 *  summary (`lib/meeting.ts`, `daemon/divan/meeting.py`).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Doc } from '../components/Report';
import { duration } from '../lib/format';
import { locale, t } from '../lib/i18n';
import {
  getMeeting, listMeetings, nameSpeaker, renameMeeting, retryMeeting,
  speakerName, startMeeting, stopMeeting, useMeetings, withNames,
  type Line, type Local, type MeetingFull, type MeetingView, type Speaker,
} from '../lib/meeting';
import { T, type State } from '../lib/theme';
import { Button, Card, EmptyState, Row, SectionHeader, StateMark, StatusDot, Tag } from '../ui/divan';
import { Icon, P, Spinner, mono } from '../ui/kit';

const LIST_POLL_MS = 15_000;
const LIVE_POLL_MS = 10_000;
const DETAIL_POLL_MS = 8_000;
const MAX_TITLE = 120;
const MAX_SPEAKER_NAME = 40;

/** Stable colours for voices, drawn strictly from the panel's own theme tones
 *  so every speaker stays legible in both light and dark themes. */
const SPEAKER_TONES: readonly string[] = [T.run, T.amber, T.red, T.ink, T.ink2];

const METER_THRESHOLDS = [0.06, 0.14, 0.24, 0.36, 0.5, 0.68, 0.85] as const;
const METER_HEIGHTS = [8, 12, 16, 20, 22, 16, 11] as const;

function speakerColour(n: number): string {
  const len = SPEAKER_TONES.length;
  return SPEAKER_TONES[((n % len) + len) % len];
}

/** Running timer for the live card: always `h:mm:ss`. */
function formatClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

/** Transcript line timestamp: `m:ss`, or `h:mm:ss` past the first hour. */
function formatStamp(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatDateTime(startedAt: number): string {
  const d = new Date(startedAt * 1000);
  const loc = locale();
  const sameYear = d.getFullYear() === new Date().getFullYear();
  const date = d.toLocaleDateString(loc, sameYear
    ? { weekday: 'short', day: 'numeric', month: 'short' }
    : { day: 'numeric', month: 'short', year: 'numeric' });
  const time = d.toLocaleTimeString(loc, { hour: '2-digit', minute: '2-digit' });
  return t('meetingDateTime', { date, time });
}

function defaultTitle(): string {
  const now = new Date();
  const loc = locale();
  const date = now.toLocaleDateString(loc, { day: 'numeric', month: 'short' });
  const time = now.toLocaleTimeString(loc, { hour: '2-digit', minute: '2-digit' });
  return t('meetingDefaultTitle', { date, time });
}

function meetingStatus(m: MeetingView): { state: State; label: string } {
  if (m.failed) return { state: 'stuck', label: t('meetingFailed') };
  if (m.status === 'recording') return { state: 'running', label: t('meetingRecording') };
  if (m.status === 'writing') return { state: 'yours', label: t('meetingWritingUp') };
  return { state: 'done', label: t('meetingReady') };
}

function errMessage(e: unknown): string {
  if (e instanceof Error && e.message) return e.message;
  return t('error');
}

function micErrorMessage(e: unknown): string {
  if (typeof isSecureContext !== 'undefined' && !isSecureContext) {
    return t('dictateAMicrophoneNeedsA');
  }
  const name = (e as { name?: string } | null)?.name;
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
    return t('dictateThisBrowserIsNot');
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return t('dictateNoMicrophoneAnswered');
  }
  return errMessage(e);
}

function speakerIds(speakers: Record<string, Speaker>, lines: Line[]): number[] {
  const seen = new Set<number>();
  for (const key of Object.keys(speakers)) {
    const n = Number(key);
    if (Number.isInteger(n) && n >= 0) seen.add(n);
  }
  for (const line of lines) {
    if (Number.isInteger(line.speaker) && line.speaker >= 0) seen.add(line.speaker);
  }
  return [...seen].sort((a, b) => a - b);
}

interface UploadLine {
  text: string;
  tone: 'run' | 'amber' | 'red' | 'ink3';
  spinning?: boolean;
}

function uploadStatus(recLocal: Local | null, waiting: boolean, problem: string | null): UploadLine {
  if (recLocal?.refused) return { text: recLocal.refused, tone: 'red' };
  if (problem && !waiting) return { text: problem, tone: 'red' };
  const unsent = recLocal ? Math.max(0, recLocal.cut - recLocal.sent) : 0;
  if (waiting) {
    if (unsent > 0) {
      if (problem && problem !== t('meetingNoAnswer')) {
        return {
          text: t(unsent === 1 ? 'meetingOneWaitingWhy' : 'meetingManyWaitingWhy', { n: unsent, why: problem }),
          tone: 'amber',
        };
      }
      return {
        text: t(unsent === 1 ? 'meetingOneWaitingOffline' : 'meetingManyWaitingOffline', { n: unsent }),
        tone: 'amber',
      };
    }
    return { text: problem || t('meetingWaitingOffline'), tone: 'amber' };
  }
  if (unsent > 0) {
    return {
      text: t(unsent === 1 ? 'meetingSendingOne' : 'meetingSendingMany', { n: unsent }),
      tone: 'ink3',
      spinning: true,
    };
  }
  if (recLocal && recLocal.sent > 0) {
    return {
      text: recLocal.sent === 1 ? t('meetingAllSentOne') : t('meetingAllSentMany', { n: recLocal.sent }),
      tone: 'run',
    };
  }
  return { text: t('meetingListeningFirst'), tone: 'ink3' };
}

/** Inline editable text field: commits on blur or Enter, restores on Escape.
 *  Polling updates sync in only while unfocused so typing is never overwritten. */
function InlineField({
  value, placeholder, label, maxLength, allowEmpty = false, className, onSave,
}: {
  value: string;
  placeholder: string;
  label: string;
  maxLength?: number;
  allowEmpty?: boolean;
  className?: string;
  onSave: (next: string) => Promise<void> | void;
}) {
  const [draft, setDraft] = useState(value);
  const [focused, setFocused] = useState(false);
  const cancelling = useRef(false);

  useEffect(() => {
    if (!focused) setDraft(value);
  }, [value, focused]);

  const commit = () => {
    const next = draft.trim();
    if (!next && !allowEmpty) {
      setDraft(value);
      return;
    }
    if (next === value.trim()) {
      setDraft(value);
      return;
    }
    Promise.resolve(onSave(next)).catch(() => { setDraft(value); });
  };

  return (
    <input
      type="text"
      className={className ? `dv-meet-inline ${className}` : 'dv-meet-inline'}
      value={draft}
      placeholder={placeholder}
      aria-label={label}
      maxLength={maxLength}
      autoComplete="off"
      spellCheck={false}
      onFocus={() => setFocused(true)}
      onChange={(e) => setDraft(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          e.currentTarget.blur();
        } else if (e.key === 'Escape') {
          e.preventDefault();
          cancelling.current = true;
          setDraft(value);
          e.currentTarget.blur();
        }
      }}
      onBlur={() => {
        setFocused(false);
        if (cancelling.current) {
          cancelling.current = false;
          return;
        }
        commit();
      }}
    />
  );
}

/** Live timer and microphone level meter: reads the 10 Hz recording ticks in
 *  isolation so the rest of the screen does not re-render while recording. */
function LiveTelemetry() {
  const seconds = useMeetings((s) => s.rec?.seconds ?? 0);
  const level = useMeetings((s) => s.rec?.level ?? 0);
  return (
    <div className="dv-meet-live-clock">
      <span className="dv-meet-timer">{formatClock(seconds)}</span>
      <div
        className="dv-meet-meter"
        role="meter"
        aria-label={t('meetingMicLevel')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(level * 100)}
      >
        {METER_THRESHOLDS.map((threshold, i) => {
          const on = level >= threshold;
          const height = on ? Math.max(6, Math.round(METER_HEIGHTS[i] * Math.min(1, 0.45 + level * 0.65))) : 4;
          return <i key={i} data-on={on ? 'true' : undefined} style={{ height }} />;
        })}
      </div>
    </div>
  );
}

function LiveClockText() {
  const seconds = useMeetings((s) => s.rec?.seconds ?? 0);
  return <span style={{ ...mono, fontVariantNumeric: 'tabular-nums' }}>{formatClock(seconds)}</span>;
}

function NotesList({ notes, speakers }: { notes: string[]; speakers: Record<string, Speaker> }) {
  return (
    <ul className="dv-meet-notes">
      {notes.map((note, i) => (
        <li key={i}>{withNames(note, speakers)}</li>
      ))}
    </ul>
  );
}

function TranscriptList({ lines, speakers, live }: {
  lines: Line[]; speakers: Record<string, Speaker>; live?: boolean;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);

  useEffect(() => {
    if (!live) return;
    const el = boxRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [live, lines.length]);

  return (
    <div
      ref={boxRef}
      className={live ? 'dv-meet-lines dv-meet-lines--live' : 'dv-meet-lines'}
      onScroll={live ? (e) => {
        const el = e.currentTarget;
        stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
      } : undefined}
    >
      {lines.map((line, i) => {
        const name = speakerName(speakers, line.speaker);
        return (
          <div key={`${line.start}-${line.speaker}-${i}`} className="dv-meet-line">
            <span className="dv-meet-line-at">{formatStamp(line.start)}</span>
            <span className="dv-meet-line-who" style={{ color: speakerColour(line.speaker) }} title={name}>
              {name}
            </span>
            <span className="dv-meet-line-text">{line.text}</span>
          </div>
        );
      })}
    </div>
  );
}

function LiveSection({
  recTitle, recLocal, waiting, problem, stopping, liveFull, onRename, onStop,
}: {
  recTitle: string;
  recLocal: Local | null;
  waiting: boolean;
  problem: string | null;
  stopping: boolean;
  liveFull: MeetingFull | null;
  onRename: (title: string) => Promise<void>;
  onStop: () => void;
}) {
  const status = uploadStatus(recLocal, waiting, problem);
  const ring = status.tone === 'red' ? 'red' : status.tone === 'amber' ? 'amber' : 'run';
  const statusColour = status.tone === 'red' ? T.red
    : status.tone === 'amber' ? T.amber
    : status.tone === 'run' ? T.run : T.ink3;

  return (
    <section className="dv-meet-section">
      <Card ring={ring}>
        <div className="dv-meet-live-head">
          <StateMark state="running" label={t('meetingRecording')} />
          <div className="dv-meet-live-title">
            <InlineField
              value={recTitle}
              placeholder={t('meetingTitlePlaceholder')}
              label={t('meetingTitleLabel')}
              maxLength={MAX_TITLE}
              className="dv-meet-inline--title"
              onSave={onRename}
            />
            <Icon path={P.pencil} size={13} color={T.ink3} />
          </div>
        </div>

        <div className="dv-meet-live-main">
          <LiveTelemetry />
          <Button
            face="ink"
            icon={P.stop}
            label={stopping ? t('meetingEnding') : t('meetingEnd')}
            disabled={stopping}
            onClick={onStop}
          />
        </div>

        <div className="dv-meet-live-status" style={{ color: statusColour }}>
          {status.spinning
            ? <Spinner size={12} color={T.ink3} />
            : <StatusDot state={statusColour} />}
          <span>{status.text}</span>
        </div>
      </Card>

      {liveFull && (liveFull.notes.length > 0 || liveFull.lines.length > 0) ? (
        <>
          {liveFull.notes.length > 0 && (
            <Card>
              <SectionHeader title={t('meetingNotes')} count={liveFull.notes.length} />
              <NotesList notes={liveFull.notes} speakers={liveFull.speakers} />
            </Card>
          )}
          {liveFull.lines.length > 0 && (
            <Card inset={false}>
              <div className="dv-meet-card-head">
                <SectionHeader title={t('meetingTranscript')} count={liveFull.lines.length} />
              </div>
              <TranscriptList lines={liveFull.lines} speakers={liveFull.speakers} live />
            </Card>
          )}
        </>
      ) : (
        <p className="dv-meet-quiet">{t('meetingLiveWaiting')}</p>
      )}
    </section>
  );
}

function UnsentSection({ items, waiting, problem }: {
  items: Local[]; waiting: boolean; problem: string | null;
}) {
  if (!items.length) return null;
  return (
    <section className="dv-meet-section">
      <SectionHeader title={t('meetingWaitingToSend')} count={items.length} />
      <Card inset={false}>
        {items.map((m, i) => {
          const total = m.cut + (m.open ? 1 : 0);
          const meta = total > 0
            ? t('meetingPartsSent', { sent: m.sent, total })
            : t('meetingFinishingSend');
          const note = m.refused
            ? <span style={{ color: T.red }}>{m.refused}</span>
            : waiting ? (problem || t('meetingNoAnswer')) : t('meetingSendingNow');
          return (
            <Row
              key={m.id}
              first={i === 0}
              lead={<StatusDot state={m.refused ? 'stuck' : waiting ? 'asking' : 'running'} />}
              title={m.title || formatDateTime(m.started_at)}
              note={note}
              meta={meta}
              tone={m.refused ? 'red' : waiting ? 'amber' : 'ink2'}
            />
          );
        })}
      </Card>
    </section>
  );
}

function MeetingDetail({
  hostKey, meeting, full, loading, error, actionError, retrying, recId,
  onBack, onRename, onNameSpeaker, onRetry, onOpenChat,
}: {
  hostKey: string;
  meeting: MeetingView | null;
  full: MeetingFull | null;
  loading: boolean;
  error: string | null;
  actionError: string | null;
  retrying: boolean;
  recId: string | null;
  onBack: () => void;
  onRename: (title: string) => Promise<void>;
  onNameSpeaker: (speaker: number, name: string) => Promise<void>;
  onRetry: () => void;
  onOpenChat: (hostKey: string, chatId: string) => void;
}) {
  const ids = useMemo(
    () => (meeting ? speakerIds(meeting.speakers, full?.lines ?? []) : []),
    [meeting, full?.lines],
  );

  const status = meeting ? meetingStatus(meeting) : null;
  const writingLine = meeting && meeting.status === 'writing' && !meeting.failed
    ? meeting.pieces != null && meeting.pieces > 0
      ? meeting.written < meeting.pieces
        ? t('meetingWritingProgress', { written: meeting.written, total: meeting.pieces })
        : t('meetingWritingSummary')
      : t('meetingWritingUp')
    : null;

  return (
    <>
      <button type="button" className="dv-meet-back" onClick={onBack}>
        <Icon path={P.chevronLeft} size={15} color="currentColor" />
        <span>{t('shellMeetings')}</span>
      </button>

      {!!recId && (
        <div className="dv-meet-banner">
          <StateMark state="running" label={t('meetingRecording')} />
          <LiveClockText />
          <Button
            small
            face="outline"
            label={t('meetingBackToRecording')}
            onClick={onBack}
            style={{ marginLeft: 'auto' }}
          />
        </div>
      )}

      {!!error && <p className="dv-meet-error" role="status">{error}</p>}
      {!!actionError && <p className="dv-meet-error" role="status">{actionError}</p>}

      {!meeting ? (
        loading ? (
          <div className="dv-meet-loading">
            <Spinner size={14} color={T.ink3} />
            <span>{t('meetingLoadingOne')}</span>
          </div>
        ) : null
      ) : (
        <>
          <div className="dv-meet-detail-head">
            <div className="dv-meet-detail-title">
              <InlineField
                value={meeting.title}
                placeholder={formatDateTime(meeting.started_at)}
                label={t('meetingTitleLabel')}
                maxLength={MAX_TITLE}
                className="dv-meet-inline--detail"
                onSave={onRename}
              />
              <Icon path={P.pencil} size={14} color={T.ink3} />
            </div>
            <div className="dv-meet-detail-meta">
              {status && <StateMark state={status.state} label={status.label} />}
              <span>{formatDateTime(meeting.started_at)}</span>
              {meeting.seconds > 0 && <span>· {duration(meeting.seconds * 1000)}</span>}
            </div>
          </div>

          {meeting.failed && (
            <Card ring="red">
              <div className="dv-meet-status-row">
                <span style={{ fontSize: 13.5, color: T.red }}>{t('meetingFailedNote')}</span>
                <Button
                  small
                  face="outline"
                  label={retrying ? t('meetingRetrying') : t('tryAgain')}
                  disabled={retrying}
                  onClick={onRetry}
                />
              </div>
            </Card>
          )}

          {!!writingLine && (
            <div className="dv-meet-progress">
              <Spinner size={12} color={T.ink3} />
              <span>{writingLine}</span>
            </div>
          )}

          {(!!meeting.summary.trim() || !!meeting.chat_id) && (
            <Card>
              <SectionHeader title={t('meetingSummary')}>
                {!!meeting.chat_id && (
                  <Button
                    small
                    face="ink"
                    icon={P.chat}
                    label={t('meetingOpenChat')}
                    onClick={() => onOpenChat(hostKey, meeting.chat_id!)}
                    style={{ marginLeft: 'auto' }}
                  />
                )}
              </SectionHeader>
              {!!meeting.summary.trim() && (
                /* `components/Marked.tsx` only highlights money amounts; `Doc` in
                   `components/Report.tsx` is the panel's Markdown renderer. */
                <div className="dv-meet-summary">
                  <Doc text={withNames(meeting.summary, meeting.speakers)} />
                </div>
              )}
            </Card>
          )}

          {ids.length > 0 && (
            <Card>
              <SectionHeader title={t('meetingSpeakers')} count={ids.length} />
              <div className="dv-meet-speakers">
                {ids.map((n) => {
                  const sp = meeting.speakers[String(n)];
                  return (
                    <div key={n} className="dv-meet-speaker">
                      <StatusDot state={speakerColour(n)} />
                      <InlineField
                        value={sp?.name ?? ''}
                        placeholder={t('meetingSpeaker', { n: n + 1 })}
                        label={t('meetingNameSpeaker', { n: n + 1 })}
                        maxLength={MAX_SPEAKER_NAME}
                        allowEmpty
                        className="dv-meet-inline--speaker"
                        onSave={(name) => onNameSpeaker(n, name)}
                      />
                      {sp?.by === 'guess' && !!sp.name && <Tag label={t('meetingGuessed')} tone="ink3" />}
                    </div>
                  );
                })}
              </div>
            </Card>
          )}

          {!!full && full.notes.length > 0 && (
            <Card>
              <SectionHeader title={t('meetingNotes')} count={full.notes.length} />
              <NotesList notes={full.notes} speakers={meeting.speakers} />
            </Card>
          )}

          {!full && loading ? (
            <div className="dv-meet-loading">
              <Spinner size={14} color={T.ink3} />
              <span>{t('meetingLoadingOne')}</span>
            </div>
          ) : full ? (
            <Card inset={false}>
              <div className="dv-meet-card-head">
                <SectionHeader title={t('meetingTranscript')} count={full.lines.length || undefined} />
              </div>
              {full.lines.length > 0 ? (
                <TranscriptList lines={full.lines} speakers={meeting.speakers} />
              ) : (
                <p className="dv-meet-card-empty">
                  {meeting.status === 'done' ? t('meetingNoSpeech') : t('meetingTranscriptPending')}
                </p>
              )}
            </Card>
          ) : null}
        </>
      )}
    </>
  );
}

export function MeetingsScreen({ hostKey, onOpenChat }: {
  hostKey: string;
  onOpenChat: (hostKey: string, chatId: string) => void;
}) {
  const recId = useMeetings((s) => s.rec?.id ?? null);
  const recHost = useMeetings((s) => s.rec?.host ?? null);
  const recTitle = useMeetings((s) => s.rec?.title ?? '');
  const local = useMeetings((s) => s.local);
  const waiting = useMeetings((s) => s.waiting);
  const problem = useMeetings((s) => s.problem);
  const notice = useMeetings((s) => s.notice);

  const [meetings, setMeetings] = useState<MeetingView[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);

  const [liveFull, setLiveFull] = useState<MeetingFull | null>(null);

  const [openId, setOpenId] = useState<string | null>(null);
  const [detail, setDetail] = useState<MeetingFull | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);

  // Poll the computer's meeting list every 15 s while mounted.
  const listBusyFor = useRef<string | null>(null);
  const listGen = useRef(0);
  const loadList = useCallback(async () => {
    if (listBusyFor.current === hostKey) return;
    listBusyFor.current = hostKey;
    const gen = ++listGen.current;
    try {
      const rows = await listMeetings(hostKey);
      if (listGen.current !== gen) return;
      setMeetings(rows);
      setListError(null);
    } catch (e: unknown) {
      if (listGen.current !== gen) return;
      setListError(errMessage(e));
    } finally {
      if (listBusyFor.current === hostKey) listBusyFor.current = null;
    }
  }, [hostKey]);

  useEffect(() => {
    void loadList();
    const timer = setInterval(() => { void loadList(); }, LIST_POLL_MS);
    return () => {
      listGen.current += 1;
      clearInterval(timer);
    };
  }, [loadList]);

  // Poll what the computer has written so far for the active recording every 10 s.
  // It 404s until the first part arrives, so errors here are ignored.
  useEffect(() => {
    setLiveFull(null);
    if (!recId || !recHost) return;
    let alive = true;
    let busy = false;
    const poll = async () => {
      if (busy) return;
      busy = true;
      try {
        const full = await getMeeting(recHost, recId);
        if (alive) setLiveFull(full);
      } catch {
        // Expected 404 before the computer receives the first piece.
      } finally {
        busy = false;
      }
    };
    void poll();
    const timer = setInterval(() => { void poll(); }, LIVE_POLL_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [recHost, recId]);

  // Poll the opened meeting's detail every 8 s until its status is `done`.
  const detailGen = useRef(0);
  const detailBusyFor = useRef<string | null>(null);
  const loadDetail = useCallback(async (id: string) => {
    if (detailBusyFor.current === id) return;
    detailBusyFor.current = id;
    const gen = ++detailGen.current;
    try {
      const full = await getMeeting(hostKey, id);
      if (detailGen.current !== gen) return;
      setDetail(full);
      setDetailError(null);
      setMeetings((cur) => (cur ? cur.map((m) => (m.id === full.id ? full : m)) : cur));
    } catch (e: unknown) {
      if (detailGen.current !== gen) return;
      setDetailError(errMessage(e));
    } finally {
      if (detailBusyFor.current === id) detailBusyFor.current = null;
      if (detailGen.current === gen) setDetailLoading(false);
    }
  }, [hostKey]);

  useEffect(() => {
    detailGen.current += 1;
    setDetail(null);
    setDetailError(null);
    setActionError(null);
    if (!openId) {
      setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    void loadDetail(openId);
    return () => { detailGen.current += 1; };
  }, [openId, loadDetail]);

  const detailDone = detail?.id === openId && detail.status === 'done';
  useEffect(() => {
    if (!openId || detailDone) return;
    const timer = setInterval(() => { void loadDetail(openId); }, DETAIL_POLL_MS);
    return () => clearInterval(timer);
  }, [openId, detailDone, loadDetail]);

  const onStart = async () => {
    if (starting || recId) return;
    setStarting(true);
    setStartError(null);
    try {
      await startMeeting(hostKey, defaultTitle());
    } catch (e: unknown) {
      setStartError(micErrorMessage(e));
    } finally {
      setStarting(false);
    }
  };

  const onStop = async () => {
    if (stopping || !recId) return;
    setStopping(true);
    setStartError(null);
    try {
      await stopMeeting();
      void loadList();
    } catch (e: unknown) {
      setStartError(errMessage(e));
    } finally {
      setStopping(false);
    }
  };

  const onRenameLive = async (title: string) => {
    if (!recId || !recHost) return;
    setStartError(null);
    try {
      await renameMeeting(recHost, recId, title);
      setMeetings((cur) => (cur ? cur.map((m) => (m.id === recId ? { ...m, title } : m)) : cur));
    } catch (e: unknown) {
      setStartError(errMessage(e));
      throw e;
    }
  };

  const onRenameDetail = async (title: string) => {
    if (!openId) return;
    setActionError(null);
    try {
      await renameMeeting(hostKey, openId, title);
      setDetail((cur) => (cur && cur.id === openId ? { ...cur, title } : cur));
      setMeetings((cur) => (cur ? cur.map((m) => (m.id === openId ? { ...m, title } : m)) : cur));
    } catch (e: unknown) {
      setActionError(errMessage(e));
      throw e;
    }
  };

  const onNameSpeaker = async (speaker: number, name: string) => {
    if (!openId) return;
    setActionError(null);
    try {
      const updated = await nameSpeaker(hostKey, openId, speaker, name);
      setDetail((cur) => (cur && cur.id === openId ? { ...cur, ...updated } : cur));
      setMeetings((cur) => (cur ? cur.map((m) => (m.id === openId ? updated : m)) : cur));
    } catch (e: unknown) {
      setActionError(errMessage(e));
      throw e;
    }
  };

  const onRetry = async () => {
    if (!openId || retrying) return;
    setRetrying(true);
    setActionError(null);
    try {
      const updated = await retryMeeting(hostKey, openId);
      setDetail((cur) => (cur && cur.id === openId ? { ...cur, ...updated } : cur));
      setMeetings((cur) => (cur ? cur.map((m) => (m.id === openId ? updated : m)) : cur));
    } catch (e: unknown) {
      setActionError(errMessage(e));
    } finally {
      setRetrying(false);
    }
  };

  const recLocal = useMemo(
    () => (recId ? local.find((m) => m.id === recId) ?? null : null),
    [local, recId],
  );
  const unsent = useMemo(
    () => local.filter((m) => m.host === hostKey && m.id !== recId),
    [local, hostKey, recId],
  );
  const preview = useMemo(
    () => (openId ? meetings?.find((m) => m.id === openId) ?? null : null),
    [meetings, openId],
  );
  const openedMeeting = detail?.id === openId ? detail : preview;

  return (
    <div style={{ flex: 1, minWidth: 0, minHeight: 0, overflowY: 'auto', scrollbarGutter: 'stable' }}>
      <div className="dv-page dv-meet">
        {openId ? (
          <MeetingDetail
            hostKey={hostKey}
            meeting={openedMeeting}
            full={detail?.id === openId ? detail : null}
            loading={detailLoading}
            error={detailError}
            actionError={actionError}
            retrying={retrying}
            recId={recId}
            onBack={() => setOpenId(null)}
            onRename={onRenameDetail}
            onNameSpeaker={onNameSpeaker}
            onRetry={() => void onRetry()}
            onOpenChat={onOpenChat}
          />
        ) : (
          <>
            <div className="dv-meet-head">
              <SectionHeader kind="page" title={t('shellMeetings')} style={{ flex: 1 }}>
                {!recId && (
                  <Button
                    face="ink"
                    icon={P.mic}
                    label={starting ? t('meetingStarting') : t('meetingNew')}
                    disabled={starting}
                    onClick={() => void onStart()}
                    style={{ marginLeft: 'auto' }}
                  />
                )}
              </SectionHeader>
            </div>

            {!!startError && <p className="dv-meet-error" role="status">{startError}</p>}
            {!!notice && !recId && <p className="dv-meet-error" role="status">{notice}</p>}

            {recId && (
              <LiveSection
                recTitle={recTitle}
                recLocal={recLocal}
                waiting={waiting}
                problem={problem}
                stopping={stopping}
                liveFull={liveFull}
                onRename={onRenameLive}
                onStop={() => void onStop()}
              />
            )}

            <UnsentSection items={unsent} waiting={waiting} problem={problem} />

            <section className="dv-meet-section">
              {!!listError && <p className="dv-meet-error" role="status">{listError}</p>}

              {meetings === null ? (
                !listError ? (
                  <div className="dv-meet-loading">
                    <Spinner size={14} color={T.ink3} />
                    <span>{t('meetingLoading')}</span>
                  </div>
                ) : null
              ) : meetings.length === 0 ? (
                !recId && unsent.length === 0 ? (
                  <EmptyState
                    title={t('meetingEmptyTitle')}
                    body={t('meetingEmptyBody')}
                    foot={t('meetingEmptyFoot')}
                    style={{ padding: '24px 0' }}
                  />
                ) : null
              ) : (
                <Card inset={false}>
                  {meetings.map((m) => {
                    const st = meetingStatus(m);
                    return (
                      <button
                        key={m.id}
                        type="button"
                        className="dv-meet-row"
                        onClick={() => setOpenId(m.id)}
                      >
                        <span className="dv-meet-row-info">
                          <span className="dv-meet-row-title">
                            {m.title || formatDateTime(m.started_at)}
                          </span>
                          <span className="dv-meet-row-sub">{formatDateTime(m.started_at)}</span>
                        </span>
                        <span className="dv-meet-row-end">
                          {m.seconds > 0 && (
                            <span className="dv-meet-row-len">{duration(m.seconds * 1000)}</span>
                          )}
                          <StateMark state={st.state} label={st.label} />
                          <Icon path={P.chevronRight} size={16} color={T.ink3} />
                        </span>
                      </button>
                    );
                  })}
                </Card>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}
