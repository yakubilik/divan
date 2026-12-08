import { ApprovalForm } from './ApprovalForm';
import { HandoverCard } from './Handover';
import { structuredInput, type ApprovalResponse } from '../lib/approval-input';
import { memo, useCallback, useId, useMemo, useRef, useState } from 'react';
import { C, MEDIA, R } from '../lib/theme';
import { Icon, P, mono } from '../ui/kit';
import { AgentOrb } from '../ui/orb';
import { ORB_QUEUED } from '../lib/orb';
import { cost, duration, tokens, toolSummary, clock } from '../lib/format';
import type { Item } from '../lib/timeline';
import { Bubble, Prose, withSecrets } from './Bubble';
import { Lightbox, type Shot } from './Lightbox';
import { ShareContext } from './ShareChip';
import { fileUrl } from '../lib/actions';
import { CardBoundary, Widget } from './Widget';
import { optionAnswers } from '../lib/widgets';
import { bubbleSize, isPhoto, isVideo, viewerSources } from '../lib/media-size';
import { filedBy, type Filed } from '../lib/filed';
import { ticketNotice, type TicketNotice } from '../lib/notice';
import { filedStatus, NOTICE_KEY, NOTICE_ROW, type RowStatus } from '../lib/task-row';
import { DetailLine, TaskRow, TaskStack } from './TaskRow';
import { blocks, type Step } from '../lib/steps';
import { sendError, locale as uiLocale, t as tl } from '../lib/i18n';

const BAD_BG = C.dangerBg;

function Divider({ ts }: { ts: number }) {
  const d = new Date(ts * 1000);
  const today = new Date().toDateString() === d.toDateString();
  const label = `${today ? tl('timelineToday') : d.toLocaleDateString(uiLocale(), { day: 'numeric', month: 'long' })} ${d.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit' })}`;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, margin: '4px 0' }}>
      <div style={{ flex: 1, height: 1, background: C.border }} />
      <span style={{ fontSize: 11, color: C.faint }}>{label}</span>
      <div style={{ flex: 1, height: 1, background: C.border }} />
    </div>
  );
}

/** A picture that will not load. Shown as a picture-shaped thing, never as its
 *  file name: an `<img>` left to fail falls back to its `alt`, and a file name
 *  where a screenshot should be is the most confusing thing on the screen. */
function Missing({ name }: { name: string }) {
  return (
    <div style={{
      position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column',
      alignItems: 'center', justifyContent: 'center', gap: 6, padding: 8, textAlign: 'center',
    }}>
      <Icon path={P.image} size={20} color={C.faint} />
      <span style={{ fontSize: 11, color: C.faint, wordBreak: 'break-all' }}>{name}</span>
      <span style={{ fontSize: 10, color: C.faint }}>{tl('timelineNoLongerOnThe')}</span>
    </div>
  );
}

/** What the phone sent up: photos, a voice note, a document. The daemon has
 *  already shrunk images and transcribed audio, so this only has to show them. */
/** Save this file, whichever computer it is on. */
function Download({ href }: { href: string }) {
  return (
    <a
      href={href} download title={tl('lightboxDownload')}
      onClick={(e) => e.stopPropagation()}
      style={{
        width: 26, height: 26, borderRadius: R.btn, flexShrink: 0,
        background: C.surface2, border: `1px solid ${C.border}`, textDecoration: 'none',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}
    >
      <Icon path={P.download} size={13} color={C.mute} />
    </a>
  );
}

/** The pixel size of each picture and video a bubble has drawn, by address,
 *  so a bubble scrolled away and back is the right shape at once instead of
 *  starting from the placeholder again. Attachments carry no size, so it is
 *  read off what the browser loaded. */
const sizes = new Map<string, { w: number; h: number }>();

function useMeasured(src: string) {
  const [size, setSize] = useState(() => sizes.get(src) ?? null);
  const measured = (w: number, h: number) => {
    if (!(w > 0) || !(h > 0)) return;
    sizes.set(src, { w, h });
    setSize((s) => (s && s.w === w && s.h === h ? s : { w, h }));
  };
  return [size, measured] as const;
}

/** A frame around one photo or video in the transcript, pressed to open it. */
function MediaBox({ width, height, title, label, onOpen, children }: {
  width: number | string; height: number; title: string; label: string; onOpen?: () => void;
  children: React.ReactNode;
}) {
  return (
    <div
      role={onOpen ? 'button' : undefined} tabIndex={onOpen ? 0 : undefined}
      title={title} aria-label={label} data-media={label.split(' ')[0]}
      onClick={onOpen}
      onKeyDown={(e) => { if (onOpen && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onOpen(); } }}
      style={{
        position: 'relative', width, height, flexShrink: 0,
        borderRadius: R.media, overflow: 'hidden', background: C.bg,
        border: `1px solid ${C.border}`, cursor: onOpen ? 'zoom-in' : 'default',
      }}
    >{children}</div>
  );
}

/** One photo alone: a bubble in the photo's own shape (`bubbleSize`). Filling
 *  that box crops nothing; only a shape the frame clamps (a 1:4 screenshot)
 *  loses an edge, as it does in the messengers. */
function SinglePhoto({ src, name, onOpen, onBroken }: {
  src: string; name: string; onOpen: () => void; onBroken: () => void;
}) {
  const [size, measured] = useMeasured(src);
  const box = bubbleSize(size?.w, size?.h);
  return (
    <MediaBox width={box.width} height={box.height} title={name} label={tl('timelinePhoto', { name })} onOpen={onOpen}>
      <img
        src={src} alt=""
        onLoad={(e) => measured(e.currentTarget.naturalWidth, e.currentTarget.naturalHeight)}
        onError={onBroken}
        style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
      />
    </MediaBox>
  );
}

/** A video as its first frame with a play badge, in the video's own shape: a
 *  phone video upright, a landscape one wide. It is not played in the bubble —
 *  pressing it opens the viewer, where it plays at a size worth watching. */
function VideoBubble({ src, name, onOpen }: { src: string; name: string; onOpen: () => void }) {
  const [size, measured] = useMeasured(src);
  const [gone, setGone] = useState(false);
  const box = bubbleSize(size?.w, size?.h);
  if (gone) {
    return <MediaBox width={box.width} height={box.height} title={name} label={tl('timelineVideo', { name })}><Missing name={name} /></MediaBox>;
  }
  return (
    <MediaBox width={box.width} height={box.height} title={name} label={tl('timelineVideo', { name })} onOpen={onOpen}>
      {/* `#t=0.1` asks for a frame a moment in, so the bubble is not a black
          first frame — and Safari only draws any frame when asked. */}
      <video
        src={src ? `${src}#t=0.1` : ''} preload="metadata" muted playsInline tabIndex={-1}
        onLoadedMetadata={(e) => measured(e.currentTarget.videoWidth, e.currentTarget.videoHeight)}
        onError={() => setGone(true)}
        style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block', pointerEvents: 'none' }}
      />
      <div style={{
        position: 'absolute', left: '50%', top: '50%', width: 40, height: 40, marginLeft: -20, marginTop: -20,
        borderRadius: 20, background: MEDIA.badge, pointerEvents: 'none',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}>
        <Icon path={P.play} size={18} color={MEDIA.ink} fill />
      </div>
    </MediaBox>
  );
}

function Attachments({ list, hostKey }: { list: any[]; hostKey: string }) {
  const [broken, setBroken] = useState<Record<string, boolean>>({});
  const [shot, setShot] = useState<number | null>(null);
  if (!list?.length) return null;
  const photos = list.filter((a) => a && isPhoto(a));
  const videos = list.filter((a) => a && !isPhoto(a) && isVideo(a));
  const rest = list.filter((a) => !photos.includes(a) && !videos.includes(a));
  // fileUrl needs the computer's token; if that computer is gone the bubble
  // still has to render, just without a working link. A picture is drawn from
  // the copy the daemon kept (`view`) so that it survives the original being
  // deleted; the viewer opens the file the message named.
  const url = (p: string) => {
    try { return fileUrl(hostKey, p); } catch { return ''; }
  };
  const src = (a: any, viewing = false) => url((viewing && a.view) || a.path);
  // Saving hands over the file the message named, not the copy kept for
  // showing it — the same thing the link used to open.
  const dl = (a: any) => {
    try { return fileUrl(hostKey, a.path, true); } catch { return ''; }
  };
  const name = (a: any) => a.name ?? a.path?.split(/[/\\]/).pop() ?? tl('wordFile');

  // Every photo and video in this message, photos first as they are drawn, so
  // one can be opened and the rest stepped through without closing anything.
  // The viewer shows the original; the kept copy only if that has gone.
  const media = [...photos, ...videos];
  const shots: Shot[] = media.map((a) => {
    const [first, second] = viewerSources(a, url);
    return {
      src: first ?? '', fallback: second, download: dl(a), name: name(a),
      kind: videos.includes(a) ? 'video' : 'image',
    };
  });
  const open = (a: any) => setShot(Math.max(0, media.indexOf(a)));

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: media.length || rest.length ? 8 : 0 }}>
      {photos.length === 1 && (
        broken[photos[0].path]
          ? <MediaBox width={200} height={150} title={name(photos[0])} label={tl('timelinePhoto', { name: name(photos[0]) })}><Missing name={photos[0].name ?? ''} /></MediaBox>
          : <SinglePhoto
              key={photos[0].path} src={src(photos[0], true)} name={name(photos[0])}
              onOpen={() => open(photos[0])}
              onBroken={() => setBroken((b) => ({ ...b, [photos[0].path]: true }))}
            />
      )}
      {photos.length > 1 && (
        // Several photos are a grid of equal tiles, cropped to fill them, the
        // way the messengers draw an album; the viewer shows each one whole.
        <div style={{ display: 'grid', gap: 4, width: 232, gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
          {photos.map((a, i) => (
            <MediaBox key={i} width="100%" height={114} title={name(a)} label={tl('timelinePhoto', { name: name(a) })}
              onOpen={broken[a.path] ? undefined : () => open(a)}>
              {broken[a.path] ? <Missing name={a.name ?? ''} /> : (
                <img
                  src={src(a, true)} alt=""
                  onError={() => setBroken((b) => ({ ...b, [a.path]: true }))}
                  style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                />
              )}
            </MediaBox>
          ))}
        </div>
      )}
      {videos.map((a) => (
        <VideoBubble key={a.path} src={src(a, true)} name={name(a)} onOpen={() => open(a)} />
      ))}
      {rest.map((a, i) => (
        a.kind === 'audio' ? (
          <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 6, minWidth: 240 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <audio src={src(a)} controls style={{ flex: 1, minWidth: 0, height: 32 }} />
              <Download href={dl(a)} />
            </div>
            {a.transcript && (
              <div style={{ fontSize: 13, lineHeight: '19px', color: C.mute }}>“{a.transcript}”</div>
            )}
          </div>
        ) : (
          <div
            key={i}
            style={{
              display: 'flex', alignItems: 'center', gap: 8, height: 34, padding: '0 4px 0 10px',
              borderRadius: R.btn, background: C.bg, border: `1px solid ${C.border}`,
              color: C.text2, maxWidth: 300,
            }}
          >
            <Icon path={P.copy} size={13} color={C.mute} />
            <a
              href={src(a)} target="_blank" rel="noreferrer" title={name(a)}
              style={{
                ...mono, fontSize: 12, flex: 1, minWidth: 0, color: 'inherit',
                textDecoration: 'none', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
              }}
            >{name(a)}</a>
            <Download href={dl(a)} />
          </div>
        )
      ))}
      {shot != null && <Lightbox shots={shots} start={shot} onClose={() => setShot(null)} />}
    </div>
  );
}

function UserBubble({ item, hostKey, onTicket }: {
  item: Extract<Item, { kind: 'user' }>; hostKey: string; onTicket?: ((id: number) => void) | null;
}) {
  if (item.from) return <AgentNote item={item} hostKey={hostKey} />;
  return <PersonBubble item={item} hostKey={hostKey} onTicket={onTicket} />;
}

/** A message another agent sent into this chat (`divan chat send`): not the
 *  person talking, so one quiet line naming the sender, opened on a click.
 *  The answer it started is drawn as any other. */
function AgentNote({ item, hostKey }: { item: Extract<Item, { kind: 'user' }>; hostKey: string }) {
  const [open, setOpen] = useState(false);
  const detail = `agent-note-${useId()}`;
  const name = item.from!.name;
  return (
    <div
      data-agent-note={item.from!.chat}
      style={{
        alignSelf: 'stretch', minWidth: 0, background: C.surface, border: `1px solid ${C.border}`,
        borderRadius: R.card, overflow: 'hidden',
      }}
    >
      <button
        type="button" className="dv-hit" onClick={() => setOpen((o) => !o)}
        aria-expanded={open} aria-controls={detail} title={`Note from ${name}`}
        style={{
          display: 'flex', alignItems: 'center', gap: 8, width: '100%', minHeight: 36,
          padding: '0 12px', background: 'transparent', border: 'none', cursor: 'pointer',
          textAlign: 'left', fontSize: 13, lineHeight: '19px', color: C.text2,
        }}
      >
        <Icon path={P.agent} size={13} color={C.mute} />
        <span data-agent-note-title style={{
          flex: 1, minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          color: C.text,
        }}>Note from {name}</span>
        {item.queued && <span style={{ ...mono, flexShrink: 0, fontSize: 11, color: C.mute }}>queued</span>}
        <Icon path={open ? P.chevronDown : P.chevronRight} size={12} color={C.faint} />
      </button>
      {open && (
        <div id={detail} role="region" aria-label={`Note from ${name}`} style={{
          borderTop: `1px solid ${C.border}`, padding: '10px 12px 12px',
          fontSize: 14, lineHeight: '21px', whiteSpace: 'pre-wrap', color: C.text,
        }}>
          <Attachments list={item.attachments} hostKey={hostKey} />
          {withSecrets(item.text)}
        </div>
      )}
    </div>
  );
}

function PersonBubble({ item, hostKey, onTicket }: {
  item: Extract<Item, { kind: 'user' }>; hostKey: string; onTicket?: ((id: number) => void) | null;
}) {
  const notice = useMemo(
    () => (item.attachments?.length ? null : ticketNotice(item.text)), [item.text, item.attachments]);
  if (notice) {
    return (
      <>
        <Notice notice={notice} queued={item.queued} onTicket={onTicket} />
        {notice.after && <Bubble>{withSecrets(notice.after)}</Bubble>}
      </>
    );
  }
  return (
    <Bubble>
      {item.queued && (
        <div style={{ ...mono, fontSize: 11, color: C.mute, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 6 }}>
          <AgentOrb state={ORB_QUEUED} label={tl('timelineQueued')} /><span>{tl('timelineQueued')}</span>
        </div>
      )}
      <Attachments list={item.attachments} hostKey={hostKey} />
      {withSecrets(item.text)}
    </Bubble>
  );
}

/** A ticket that ended, told to the chat that filed it (`lib/notice.ts`).
 *
 *  One capsule row — its badge, number, title and pill — and the report behind
 *  it. The paragraph that tells the agent what to do is part of the stored
 *  message and of what the agent read; it is not drawn here at all. Where the
 *  screen can open tickets, the report ends with the way to the ticket itself. */
function Notice({ notice, queued, onTicket }: {
  notice: TicketNotice; queued: boolean; onTicket?: ((id: number) => void) | null;
}) {
  const word = tl(NOTICE_KEY[notice.state]);
  return (
    <TaskRow state={NOTICE_ROW[notice.state]} title={notice.title} meta={`#${notice.ticket}`} word={word}
      label={`#${notice.ticket} ${word}: ${notice.title}`}
      rootProps={{ 'data-notice': notice.ticket }} titleProps={{ 'data-notice-title': '' }}
      region={{ label: tl('timelineTicketReport', { ticket: notice.ticket }), id: `ticket-notice-${notice.ticket}-${useId()}` }}
      after={queued ? (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <AgentOrb state={ORB_QUEUED} label={tl('timelineQueued')} />{tl('timelineQueued')}
        </span>
      ) : undefined}
      details={[
        notice.report
          ? <div className="dv-task-text">{withSecrets(notice.report)}</div>
          : <div className="dv-task-text is-quiet">{tl('timelineNoReportCameWith')}</div>,
        ...notice.facts.map((f, i) => <div key={i} className="dv-task-fact">{withSecrets(f, `f${i}`)}</div>),
        onTicket ? <button type="button" className="dv-btn dv-btn--primary dv-hit" data-go-details={notice.ticket}
          onClick={() => onTicket(notice.ticket)}>{tl('timelineGoDetails')}</button> : null,
      ]} />
  );
}

/** The agent named a file by its path in the text and the daemon lifted it
 *  into `attachments`; once it is a picture or a link, the path is noise. */
function stripLocalRefs(text: string, atts: any[]): string {
  if (!atts?.length) return text;
  const paths = new Set(atts.map((a) => a.path));
  return text.replace(/!?\[([^\]\n]*)\]\(\s*(?:<([^>\n]+)>|((?:file:\/\/)?[^)\s]+))\s*\)/g, (m, label, angled, bare) => {
    const raw = (angled || bare || '').replace(/^file:\/\//, '');
    if (!paths.has(raw)) return m;
    return m.startsWith('!') ? '' : label;
  }).replace(/\n{3,}/g, '\n\n').trim();
}

function Assistant({ item, hostKey, chatId }: { item: Extract<Item, { kind: 'assistant' }>; hostKey: string; chatId?: string }) {
  const atts = item.attachments ?? [];
  // What a shared key's chip asks the daemon about (ShareChip): this chat, and
  // when this message was said.
  const where = useMemo(() => (chatId ? { hostKey, chatId, sentAt: item.ts } : null), [hostKey, chatId, item.ts]);
  return (
    // `text-wrap: pretty` re-breaks the whole block to balance its last lines.
    // Worth it for a finished answer; on one still streaming it is that work
    // again for every token that arrives.
    <div style={{
      paddingRight: 32, fontSize: 15, lineHeight: '23px',
      textWrap: (item.done ? 'pretty' : 'wrap') as any,
    }}>
      {item.origin?.kind === 'routine' && (
        // Said without being asked: which routine it came from, so a message
        // that arrived at three in the morning explains itself.
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, color: item.origin.status === 'failed' ? C.danger : C.mute, marginBottom: 2 }}>
          <Icon path={P.clock} size={12} color={item.origin.status === 'failed' ? C.danger : C.mute} />
          {item.origin.title ? `${item.origin.title} · ` : ''}{item.origin.status === 'failed' ? tl('timelineDidNotRun') : tl('timelineOnItsOwn')}
        </div>
      )}
      <ShareContext.Provider value={where}><Prose text={stripLocalRefs(item.text, atts)} /></ShareContext.Provider>
      {atts.length > 0 && <div style={{ marginTop: 8 }}><Attachments list={atts} hostKey={hostKey} /></div>}
      {!item.done && (
        <span style={{
          display: 'inline-block', width: 7, height: 15, marginLeft: 2, background: C.accent,
          verticalAlign: 'text-bottom', animation: 'rac-caret 1s step-end infinite',
        }} />
      )}
    </div>
  );
}

function Approval({ item, onRespond }: {
  item: Extract<Item, { kind: 'approval' }>;
  onRespond: (d: 'allow' | 'allow_session' | 'deny', response?: ApprovalResponse) => unknown;
}) {
  const [error, setError] = useState('');
  async function decide(d: 'allow' | 'allow_session' | 'deny') {
    try { await onRespond(d); setError(''); } catch (e: any) { setError(sendError(e)); }
  }
  const settled = item.decision != null;
  const word = item.decision === 'allow' ? tl('wordAllowed')
    : item.decision === 'allow_session' ? tl('timelineAlwaysAllowedThisSession')
    : item.decision === 'deny' ? tl('wordDenied')
    // Nobody said no: it ran out of time, or a restart dropped it — and it did not run.
    : item.decision === 'expired'
      ? item.why === 'restart' ? tl('timelineDroppedWhenTheDaemon')
        : item.why === 'cancelled' ? tl('timelineTheAgentStoppedWaiting') : tl('timelineTimedOutNotRun')
    : '';
  return (
    <div style={{
      marginRight: 32, borderRadius: R.card, background: C.surface,
      border: `1px solid ${settled ? C.border : C.warnLine}`, padding: 12,
    }}>
      {/* An answered approval drops its colour rather than fading behind it:
          the same "zero is grey" the counters follow, and at 0.7 opacity its
          own labels read at 2.6:1 on a light page. What is left saying it
          happened is the word at the end of the line. */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <Icon path={item.danger ? P.warn : P.shield} size={14}
          color={settled ? C.mute : item.danger ? C.danger : C.warn} />
        <span style={{
          fontSize: 13, fontWeight: 600,
          color: settled ? C.mute : item.danger ? C.danger : C.warn,
        }}>
          {item.danger ? tl('timelineDangerousCommand') : tl('timelinePermissionNeeded')}
        </span>
        <span style={{ ...mono, fontSize: 12, color: C.mute }}>{item.tool}</span>
        {settled && <span style={{ marginLeft: 'auto', fontSize: 12, color: C.mute }}>{word}</span>}
      </div>
      <div style={{
        ...mono, fontSize: 12, lineHeight: '18px', background: C.bg, borderRadius: R.btn,
        border: `1px solid ${C.border}`, padding: '8px 10px', color: C.text2,
        whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 120, overflowY: 'auto',
      }}>{item.preview || toolSummary(item.tool, item.input)}</div>
      {item.reason && (
        <div style={{ fontSize: 12, color: C.mute, marginTop: 6 }}>{item.reason}</div>
      )}
      {error && <div role="alert">{error}</div>}
      {!settled && structuredInput(item.input) && <ApprovalForm key={item.requestId} input={item.input} onDecide={onRespond} />}
      {!settled && !structuredInput(item.input) && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 10 }}>
          <button type="button" onClick={() => void decide('deny')} style={btn('ghost')}>{tl('deny')}</button>
          <button type="button" onClick={() => void decide('allow')} style={btn('primary')}>{tl('allow')}</button>
          <button type="button" onClick={() => void decide('allow_session')} style={btn('ghost')}>
            {tl('timelineAlwaysAllowThisSession')}
          </button>
        </div>
      )}
    </div>
  );
}

function btn(kind: 'ghost' | 'primary') {
  return {
    height: 32, padding: '0 14px', borderRadius: R.btn, fontSize: 13, fontWeight: 600,
    cursor: 'pointer', whiteSpace: 'nowrap',
    border: `1px solid ${kind === 'primary' ? C.accent : C.border}`,
    background: kind === 'primary' ? C.accent : C.surface2,
    color: kind === 'primary' ? C.onAccent : C.text,
  } as const;
}

function TurnSummary({ item }: { item: Extract<Item, { kind: 'turn' }> }) {
  const bits = [
    duration(item.durationMs),
    item.usage ? tl('nTokens', { n: tokens((item.usage.input_tokens ?? 0) + (item.usage.output_tokens ?? 0)) }) : null,
    cost(item.costUsd),
    item.stopReason && item.stopReason !== 'end_turn' ? item.stopReason : null,
  ].filter(Boolean);
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10, color: C.faint }}>
      <div style={{ width: 24, height: 1, background: C.border }} />
      <Icon path={P.clock} size={12} color={C.faint} />
      <span style={{ ...mono, fontSize: 11 }}>{bits.join('  ·  ')}</span>
      <div style={{ flex: 1, height: 1, background: C.border }} />
    </div>
  );
}

function Failure({ item }: { item: Extract<Item, { kind: 'error' }> }) {
  return (
    <div style={{
      marginRight: 32, borderRadius: R.card, background: BAD_BG,
      border: `1px solid ${C.dangerLine}`, padding: '10px 12px',
      display: 'flex', gap: 8, alignItems: 'flex-start',
    }}>
      <Icon path={P.warn} size={14} color={C.danger} />
      <div style={{ fontSize: 13, lineHeight: '19px', color: C.danger, whiteSpace: 'pre-wrap' }}>
        {item.message}
      </div>
    </div>
  );
}

type Respond = (requestId: string, d: 'allow' | 'allow_session' | 'deny', response?: ApprovalResponse) => unknown;

/** One thing in the conversation, and the only part of it that redraws.
 *
 *  A streaming turn changes exactly one item several times a second; folding
 *  an event returns the same object for every item it did not touch. Without
 *  this, all of them re-rendered anyway — every tool card re-diffed, every
 *  answer re-parsed its Markdown, thousands of nodes reconciled per token —
 *  and a long chat simply stopped answering the mouse. That is the panel that
 *  "freezes" and wants a refresh: the refresh does not fix anything, it just
 *  gives it a shorter conversation to redraw.
 */
/** A card the conversation filed, as a capsule row under the message that
 *  filed it: its real status, its title and its number. A press drops the card
 *  open in place, under the row; leaving the chat is a second, explicit press. */
export interface TicketLink {
  open: (id: number) => void;
  /** What the board and the queue say about that ticket now: where it is in
   *  words, its title where a board has a card for it, and its status. */
  describe: (id: number) => {
    column: string; title?: string; project?: string | null;
    /** The card's latest word: what the agent last said, else its summary. */
    detail?: string | null;
    /** The board card's own state, which the status is read from. */
    card?: { column: string; agent_status?: string | null } | null;
    status?: RowStatus;
  } | null;
}

function CardLink({ filed, link, index }: { filed: Filed; link: TicketLink; index: number }) {
  const known = link.describe(filed.id);
  const title = known?.title ?? filed.title;
  const column = known?.column ?? tl('timelineTicket', { id: filed.id });
  const status = known?.status ?? filedStatus(known?.card ?? null, null);
  return (
    <TaskRow state={status.state} round={status.round} title={title} meta={`#${filed.id}`} word={column} index={index}
      label={`#${filed.id} ${title}`}
      rootProps={{ className: 'dv-filedcard', 'data-filed': filed.id }}
      buttonProps={{ className: 'dv-cardlink', 'data-ticket': filed.id }}
      region={{ label: tl('timelineTicket', { id: filed.id }), id: `ticket-card-${filed.id}-${useId()}`,
                props: { 'data-ticket-card': filed.id } }}
      details={[
        <DetailLine label={column} meta={`#${filed.id}${known?.project ? ` · ${known.project}` : ''}`} />,
        <div className="dv-task-text">{title}</div>,
        known?.detail ? <div className="dv-task-text is-quiet" data-filed-detail={filed.id}>{known.detail}</div> : null,
        <button type="button" className="dv-btn dv-btn--primary dv-hit" data-go-details={filed.id}
          onClick={() => link.open(filed.id)}>{tl('timelineGoDetails')}</button>,
      ]} />
  );
}

const Row = memo(function Row({ item, prevTs, hostKey, chatId, onRespond, onTicket }: {
  item: Exclude<Item, Step>; prevTs: number | null; hostKey: string; chatId?: string; onRespond: Respond;
  onTicket?: ((id: number) => void) | null;
}) {
  const gap = prevTs == null || item.ts - prevTs > 1800;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {gap && <Divider ts={item.ts} />}
      {item.kind === 'user' && <UserBubble item={item} hostKey={hostKey} onTicket={onTicket} />}
      {item.kind === 'assistant' && <Assistant item={item} hostKey={hostKey} chatId={chatId} />}
      {item.kind === 'approval' && (
        <Approval item={item} onRespond={(d, response) => onRespond(item.requestId, d, response)} />
      )}
      {item.kind === 'handover' && <HandoverCard hostKey={hostKey} item={item} />}
      {item.kind === 'turn' && <TurnSummary item={item} />}
      {item.kind === 'error' && <Failure item={item} />}
    </div>
  );
});

/** The cards a run of tool calls filed, under the message that filed them.
 *  The run itself is not drawn (the avatar's pulse says the agent is at work);
 *  a filed card is a result, not a step, so it stays in the open. */
function FiledCards({ steps, link }: { steps: Step[]; link: TicketLink }) {
  // One entry per ticket: a command run twice over the same card, or a replay
  // that hands the same output back, is still one card.
  const filed = steps.flatMap((s) => {
    const f = s.kind === 'tool' && !s.isError ? filedBy(s.output) : null;
    return f ? [f] : [];
  }).filter((f, i, all) => all.findIndex((g) => g.id === f.id) === i);
  if (!filed.length) return null;
  return <TaskStack>{filed.map((f, i) => <CardLink key={f.id} filed={f} link={link} index={i} />)}</TaskStack>;
}

/** A turn is running: the agent's face, pulsing, where its reply is coming.
 *  It stands in for every tool row and "Thinking…" line there used to be. */
function Working({ face }: { face?: React.ReactNode }) {
  return (
    <div role="status" aria-label="Working" data-waiting style={{ display: 'flex', alignItems: 'center', minHeight: 28 }}>
      <span className="dv-avatar dv-avatar--working" data-working>
        {face ?? <Icon path={P.agent} size={16} color={C.mute} />}
      </span>
    </div>
  );
}

export function Timeline({ items, hostKey, chatId, onRespond, onSend, tickets, busy = false, face }: {
  items: Item[];
  hostKey: string;
  /** The chat these items are from: a key an agent shared in it can be copied.
   *  Absent, a shared key is only its name. */
  chatId?: string;
  onRespond: Respond;
  /** Says something in this chat as the person, through the screen's own send:
   *  an options card's click. Rejects when the send was not accepted. */
  onSend?: (text: string) => Promise<unknown>;
  /** Where a card this conversation filed is opened. Absent, no link is drawn. */
  tickets?: TicketLink | null;
  /** A turn is running: the last run of steps is still going, even in the
   *  moment between one tool finishing and the next one starting. */
  busy?: boolean;
  /** The agent's picture (Hermes' mark, a resident's face), drawn pulsing
   *  while a turn runs. Absent, a plain agent glyph stands in. */
  face?: React.ReactNode;
}) {
  const ticketsNow = useRef(tickets);
  ticketsNow.current = tickets;
  // What is said about each ticket this chat filed. The stand-in below changes
  // only when that does — a card moved, a ticket started or ended — so a row
  // redraws for its own news and not for every render of the screen above.
  const filedIds = useMemo(() => [...new Set(items.flatMap((it) => {
    const f = it.kind === 'tool' && !it.isError ? filedBy(it.output) : null;
    return f ? [f.id] : [];
  }))], [items]);
  const told = tickets ? JSON.stringify(filedIds.map((id) => tickets.describe(id))) : '';
  const link = useMemo<TicketLink | null>(() => (tickets ? {
    open: (id) => ticketsNow.current?.open(id),
    describe: (id) => ticketsNow.current?.describe(id) ?? null,
  } : null), [!!tickets, told]); // eslint-disable-line react-hooks/exhaustive-deps
  // A ticket notice only opens its ticket; it must not redraw when a card moves.
  const openTicket = useMemo(() => (tickets ? (id: number) => ticketsNow.current?.open(id) : null),
    [!!tickets]); // eslint-disable-line react-hooks/exhaustive-deps
  // The handler is rebuilt on every render of the screen above; a row must not
  // redraw because of that, so what the rows hold is a stable stand-in for it.
  const latest = useRef(onRespond);
  latest.current = onRespond;
  const respond = useCallback<Respond>((rid, d, response) => latest.current(rid, d, response), []);

  const rows = useMemo(() => blocks(items), [items]);
  // How each options card was answered, read from the conversation.
  const answers = useMemo(() => optionAnswers(items.map((it) => (
    it.kind === 'user' ? { kind: 'user', text: it.text } : it.kind === 'tool' ? { kind: 'tool', id: it.id, tool: it.tool } : { kind: it.kind }
  ))), [items]);

  // `anywhere`, not `break-word`: a link or a path with no space in it has to
  // be allowed to break, or it is the width of the whole conversation and the
  // chat scrolls sideways under it.
  // A message sent while a turn runs waits at the bottom; the work going on is
  // above it, so that is where the working face goes.
  let head = rows.length - 1;
  while (head >= 0) {
    const b = rows[head];
    if (b.kind !== 'item' || b.item.kind !== 'user' || !b.item.queued) break;
    head--;
  }
  // A turn waiting on an approval is waiting on the owner, not working.
  const top = rows[head];
  const working = busy && !(top?.kind === 'item' && top.item.kind === 'approval' && top.item.decision == null);
  let prevTs: number | null = null;
  const out: React.ReactNode[] = [];
  if (working && head < 0) out.push(<Working key="working" face={face} />);
  rows.forEach((b, i) => {
    const before = prevTs;
    if (b.kind === 'steps') {
      if (link) out.push(<FiledCards key={b.id} steps={b.steps} link={link} />);
    } else if (b.kind === 'card') {
      // An options card is something to answer, not a step: it stays.
      prevTs = b.item.ts;
      out.push(
        <CardBoundary key={b.item.id} fallback={link ? <FiledCards steps={[b.item]} link={link} /> : null}>
          <Widget tool={b.item.tool} input={b.item.input} shown hostKey={hostKey}
                  answer={answers.get(b.item.id)} onSend={onSend} />
        </CardBoundary>,
      );
    } else {
      prevTs = b.item.ts;
      out.push(<Row key={b.item.id} item={b.item} hostKey={hostKey} chatId={chatId} onRespond={respond} prevTs={before}
                      onTicket={openTicket} />);
    }
    if (working && i === head) out.push(<Working key="working" face={face} />);
  });
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0, overflowWrap: 'anywhere' }}>
      {out}
    </div>
  );
}

export { clock };
