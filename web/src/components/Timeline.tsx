import { ApprovalForm } from './ApprovalForm';
import { HandoverCard } from './Handover';
import { structuredInput, type ApprovalResponse } from '../lib/approval-input';
import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { C, MEDIA, R } from '../lib/theme';
import { Elapsed, Icon, P, Shimmer, mono } from '../ui/kit';
import { AgentOrb } from '../ui/orb';
import { ORB_QUEUED, liveStep, orbOfStep, orbOfWaiting } from '../lib/orb';
import { cost, duration, tokens, toolSummary, clock } from '../lib/format';
import type { Item } from '../lib/timeline';
import { Bubble, Prose, withSecrets } from './Bubble';
import { Lightbox, type Shot } from './Lightbox';
import { ShareContext } from './ShareChip';
import { fileUrl } from '../lib/actions';
import { useFleet } from '../lib/fleet';
import { CardBoundary, Widget } from './Widget';
import { optionAnswers } from '../lib/widgets';
import { bubbleSize, isPhoto, isVideo, viewerSources } from '../lib/media-size';
import { filedBy, type Filed } from '../lib/filed';
import { ticketNotice, type TicketNotice } from '../lib/notice';
import { filedStatus, NOTICE_KEY, NOTICE_PILL, NOTICE_ROW, type RowStatus } from '../lib/task-row';
import { DetailLine, TaskRow, TaskStack } from './TaskRow';
import { blocks, counted, doingNow, langOf, tell, workOf, type Lang, type Step, type Work } from '../lib/steps';
import { changedFiles, lineDiff, stepFace } from '../lib/step-face';
import { activeLang, sendError, locale as uiLocale, t as tl } from '../lib/i18n';
import { Marked } from './Marked';
import { PhonePairButton } from './PhonePair';
import { isMoney, moneyWhy } from '../lib/money';

const OK_BG = C.okBg;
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

function seqOf(id: string): number | null {
  if (!id.startsWith('s')) return null;
  const n = Number(id.slice(1));
  return Number.isInteger(n) && n > 0 ? n : null;
}

function UserBubble({ item, hostKey, onTicket, onSendNow }: {
  item: Extract<Item, { kind: 'user' }>; hostKey: string; onTicket?: ((id: number) => void) | null;
  onSendNow?: ((seq: number) => unknown) | null;
}) {
  if (item.from) return <AgentNote item={item} hostKey={hostKey} />;
  return <PersonBubble item={item} hostKey={hostKey} onTicket={onTicket} onSendNow={onSendNow} />;
}

/** A message another agent sent into this chat (`divan chat send`): not the
 *  person talking, so one quiet line naming the sender, opened on a click.
 *  The answer it started is drawn as any other. */
function AgentNote({ item, hostKey }: { item: Extract<Item, { kind: 'user' }>; hostKey: string }) {
  const [open, setOpen] = useState(false);
  const detail = `agent-note-${useId()}`;
  const name = item.from!.name;
  const label = tl('anNote', { name });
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
        aria-expanded={open} aria-controls={detail} title={label}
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
        }}>{label}</span>
        {item.queued && <span style={{ ...mono, flexShrink: 0, fontSize: 11, color: C.mute }}>{tl('timelineQueued')}</span>}
        <Icon path={open ? P.chevronDown : P.chevronRight} size={12} color={C.faint} />
      </button>
      {open && (
        <div id={detail} role="region" aria-label={label} style={{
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

function PersonBubble({ item, hostKey, onTicket, onSendNow }: {
  item: Extract<Item, { kind: 'user' }>; hostKey: string; onTicket?: ((id: number) => void) | null;
  onSendNow?: ((seq: number) => unknown) | null;
}) {
  const [sending, setSending] = useState(false);
  /** Why the last press on Send now did not go: the message is still queued,
   *  and the button alone would not say that anything was tried. */
  const [refused, setRefused] = useState('');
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
  const held = !!item.held;
  const voices = (item.attachments ?? []).filter((a) => a?.kind === 'audio');
  const transcribing = voices.some((a) => a.transcribing);
  const textInVoice = voices.some((a) => a.use_transcript || item.text === tl('voiceMessage') || a.transcript === item.text);
  const seq = item.queued && !held ? seqOf(item.id) : null;
  const pressSendNow = () => {
    if (!onSendNow || seq == null || sending) return;
    setSending(true);
    setRefused('');
    Promise.resolve(onSendNow(seq))
      .catch((e: any) => setRefused(sendError(e)))
      .finally(() => setSending(false));
  };
  return (
    <Bubble>
      {item.queued && held && (
        <div style={{ fontSize: 12, lineHeight: '17px', color: C.mute, marginBottom: 6, display: 'flex', alignItems: 'flex-start', gap: 6 }}>
          <span style={{ display: 'inline-flex', marginTop: 2, flexShrink: 0 }}><AgentOrb state={ORB_QUEUED} label={tl('timelineHeld')} /></span>
          <span>{tl('timelineHeld')}</span>
        </div>
      )}
      {item.queued && !held && !transcribing && (
        <div style={{ ...mono, fontSize: 11, color: C.mute, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 6 }}>
          <AgentOrb state={ORB_QUEUED} label={tl('timelineQueued')} /><span>{tl('timelineQueued')}</span>
          {onSendNow && seq != null && (
            <button
              type="button" data-send-now={seq} disabled={sending}
              onClick={pressSendNow}
              style={{
                fontFamily: 'var(--dv-sans, system-ui, -apple-system, sans-serif)',
                fontSize: 11, fontWeight: 600, lineHeight: '16px',
                padding: '1px 8px', borderRadius: R.badge, whiteSpace: 'nowrap',
                border: `1px solid ${C.borderStrong}`, background: C.surface,
                color: sending ? C.faint : C.text2, cursor: sending ? 'default' : 'pointer',
              }}
            >{tl('timelineSendNow')}</button>
          )}
          {!!refused && <span role="alert" data-send-now-error="" style={{ color: C.danger, whiteSpace: 'normal' }}>{refused}</span>}
        </div>
      )}
      <Attachments list={item.attachments} hostKey={hostKey} />
      {transcribing && item.queued && !held && (
        <div role="status" style={{ fontSize: 13, color: C.mute }}>{tl('transcribing')}</div>
      )}
      {!textInVoice && withSecrets(item.text)}
    </Bubble>
  );
}

/** A ticket that ended, told to the chat that filed it (`lib/notice.ts`).
 *
 *  One capsule row — its badge, number, title and pill — and the report behind
 *  it. The paragraph that tells the agent what to do is part of the stored
 *  message and of what the agent read; it is not drawn here at all. Where the
 *  screen can open tickets, the report ends with the way to the ticket itself.
 *
 *  The queue writes its report and status lines in English. A panel shown in
 *  another language draws neither: the agent's reply under the notice says
 *  what came of it in that language, and the row points there. */
function Notice({ notice, queued, onTicket }: {
  notice: TicketNotice; queued: boolean; onTicket?: ((id: number) => void) | null;
}) {
  const word = tl(NOTICE_KEY[notice.state]);
  const english = activeLang() === 'en';
  return (
    <TaskRow state={NOTICE_ROW[notice.state]} title={notice.title} meta={`#${notice.ticket}`} word={word}
      pill={NOTICE_PILL[notice.state]} label={`#${notice.ticket} ${word}: ${notice.title}`}
      rootProps={{ 'data-notice': notice.ticket }} titleProps={{ 'data-notice-title': '' }}
      region={{ label: tl('timelineTicketReport', { ticket: notice.ticket }), id: `ticket-notice-${notice.ticket}-${useId()}` }}
      after={queued ? (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <AgentOrb state={ORB_QUEUED} label={tl('timelineQueued')} />{tl('timelineQueued')}
        </span>
      ) : undefined}
      details={[
        !english
          ? <div className="dv-task-text is-quiet">{tl('noticeToldBelow')}</div>
          : notice.report
            ? <div className="dv-task-text">{withSecrets(notice.report)}</div>
            : <div className="dv-task-text is-quiet">{tl('timelineNoReportCameWith')}</div>,
        ...(english ? notice.facts : []).map((f, i) => <div key={i} className="dv-task-fact">{withSecrets(f, `f${i}`)}</div>),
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
      <ShareContext.Provider value={where}><Prose text={stripLocalRefs(item.text, atts)} streaming={!item.done} fallback={!atts.length} /></ShareContext.Provider>
      {atts.length > 0 && <div style={{ marginTop: 8 }}><Attachments list={atts} hostKey={hostKey} /></div>}
      {item.origin?.kind === 'pair_phone' && item.done && <PhonePairButton hostKey={hostKey} />}
      {!item.done && (
        <span style={{
          display: 'inline-block', width: 7, height: 15, marginLeft: 2, background: C.accent,
          verticalAlign: 'text-bottom', animation: 'rac-caret 1s step-end infinite',
        }} />
      )}
    </div>
  );
}

/** The glyph a kind of work is drawn with in the list of steps. */
const WORK_ICON: Partial<Record<Work, string>> = {
  think: P.sparkle,
  read: P.file, files: P.file, skill: P.file, memory: P.file, docs: P.file,
  search: P.search,
  edit: P.pencil,
  websearch: P.globe, webread: P.globe, browser: P.globe, request: P.globe,
  shot: P.image, media: P.image, design: P.image,
  agent: P.agent, wait: P.clock, message: P.chat, plan: P.layout,
  mail: P.chat, calendar: P.clock, tool: P.bolt,
};

function DiffBody({ input }: { input: any }) {
  const oldText = typeof input?.old_string === 'string' ? input.old_string : null;
  const newText = typeof input?.new_string === 'string' ? input.new_string : null;
  if (oldText == null || newText == null) return null;
  const d = lineDiff(oldText, newText);
  const row = (text: string, sign: '-' | '+' | ' ') => (
    <div style={{
      display: 'flex', gap: 10, padding: '1px 8px', borderRadius: 3,
      background: sign === '-' ? BAD_BG : sign === '+' ? OK_BG : 'transparent',
      color: sign === '-' ? C.danger : sign === '+' ? C.ok : C.mute,
    }}>
      <span style={{ width: 8, flexShrink: 0, opacity: sign === ' ' ? 0 : 1 }}>{sign}</span>
      <span style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{text || ' '}</span>
    </div>
  );
  return (
    <div style={{ ...mono, fontSize: 12, lineHeight: '18px', padding: '2px 0' }}>
      {d.context.slice(-2).map((l, i) => <div key={`c${i}`}>{row(l, ' ')}</div>)}
      {d.removed.map((l, i) => <div key={`r${i}`}>{row(l, '-')}</div>)}
      {d.added.map((l, i) => <div key={`a${i}`}>{row(l, '+')}</div>)}
      {d.after.slice(0, 2).map((l, i) => <div key={`f${i}`}>{row(l, ' ')}</div>)}
    </div>
  );
}

/** One step of a run, as a row: what it was, and the file or command it was
 *  about in a chip. After the Tool Chips on beautifului.dev — forty of these
 *  are a list one can read down, where forty cards were a wall. The row opens
 *  on what the tool said back (or the thought, or the edit's diff). */
function StepRow({ step, open, live, onToggle }: {
  step: Step; open: boolean;
  /** The run this step is in is still going. A tool a finished turn left
   *  without a result is not running: it is over, with nothing said back. */
  live: boolean;
  onToggle: (id: string) => void;
}) {
  const face = stepFace(step);
  const tool = step.kind === 'tool' ? step : null;
  const bad = !!tool?.isError;
  const running = live && !!tool?.running;
  const work = workOf(step);
  const glyph = bad ? P.x : WORK_ICON[work] ?? P.terminal;
  const isEdit = !!tool && (tool.tool === 'Edit' || tool.tool === 'Write');
  return (
    <div data-step={step.id} data-bad={bad || undefined}>
      <button
        type="button" className="dv-step" aria-expanded={open} data-running={running || undefined}
        onClick={() => onToggle(step.id)}
      >
        <span className="dv-step-mark">
          {running ? <AgentOrb state={orbOfStep(step)} label={face.label} /> : (
            <>
              <span className="dv-step-ico">
                <Icon path={glyph} size={13} color={bad ? C.danger : C.faint} fill={work === 'think' && !bad} width={bad ? 2.6 : 2} />
              </span>
              <span className="dv-step-chev" style={{ transform: open ? 'none' : 'rotate(-90deg)' }}>
                <Icon path={P.chevronDown} size={12} color={C.mute} />
              </span>
            </>
          )}
        </span>
        <span className="dv-step-label" style={{ color: bad ? C.danger : C.text }}>{face.label}</span>
        {face.chip && (
          <span className="dv-step-chip" title={face.title} style={face.mono ? mono : undefined}>{face.chip}</span>
        )}
        {face.counts && (
          <span style={{ ...mono, fontSize: 11, flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>
            <span style={{ color: C.ok }}>+{face.counts.add}</span>
            {face.counts.del > 0 && <span style={{ color: C.danger }}> −{face.counts.del}</span>}
          </span>
        )}
      </button>
      {open && (
        <div className="dv-step-detail">
          {step.kind === 'thinking' ? (
            <div style={{ fontSize: 13, lineHeight: '19px', color: C.mute, whiteSpace: 'pre-wrap' }}>{step.text}</div>
          ) : isEdit && typeof step.input?.new_string === 'string' ? <DiffBody input={step.input} /> : (
            <pre style={{
              ...mono, fontSize: 12, lineHeight: '18px', margin: 0,
              color: bad ? C.danger : C.mute,
              whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 300, overflowY: 'auto',
            }}>{step.output ?? (running ? tl('timelineRunning') : tl('timelineNoOutput'))}</pre>
          )}
        </div>
      )}
      {!open && bad && tool?.output && (
        <div className="dv-step-detail" style={{
          ...mono, fontSize: 12, lineHeight: '18px', color: C.danger,
          whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 40, overflow: 'hidden',
        }}>{tool.output.split('\n').slice(0, 2).join('\n')}</div>
      )}
    </div>
  );
}

/** How long an approval that has just come up takes no answer. One answered
 *  is followed, as the conversation moves on, by the next one drawn where the
 *  eye and the pointer already are: a second press meant for the first, or a
 *  double click, would otherwise allow a command nobody has read. */
export const APPROVAL_SETTLE_MS = 700;

/** The card draws this much of what would run before it says where it cut it. */
const SHOWN_CHARS = 360;
const SHOWN_LINES = 6;

/** What an approval lets run, whole: the command where the tool has one, else
 *  every field of its input — a file's content, a call's arguments — and the
 *  one-line preview only where the input says nothing. */
function approvalBody(tool: string, input: any, preview: string): string {
  if (typeof input?.command === 'string' && input.command.trim()) return input.command;
  if (input && typeof input === 'object' && !Array.isArray(input)) {
    const lines = Object.entries(input)
      .filter(([, v]) => v != null && v !== '')
      .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v, null, 2)}`);
    if (lines.length) return lines.join('\n');
  }
  return preview || toolSummary(tool, input);
}

/** Where a long text is cut on the card: at most SHOWN_LINES lines and
 *  SHOWN_CHARS characters; null when it fits whole. */
function cutAt(text: string): number | null {
  let at = Math.min(text.length, SHOWN_CHARS);
  let lines = 0;
  for (let i = 0; i < at; i++) {
    if (text[i] === '\n' && ++lines === SHOWN_LINES) { at = i; break; }
  }
  return at < text.trimEnd().length ? at : null;
}

function Approval({ item, onRespond }: {
  item: Extract<Item, { kind: 'approval' }>;
  onRespond: (d: 'allow' | 'allow_session' | 'deny', response?: ApprovalResponse) => unknown;
}) {
  const [error, setError] = useState('');
  // Locked for a moment after it comes up, and while an answer is on its way.
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const going = useRef(false);
  useEffect(() => {
    const timer = setTimeout(() => setReady(true), APPROVAL_SETTLE_MS);
    return () => clearTimeout(timer);
  }, []);
  const locked = busy || !ready;
  async function track(run: () => unknown) {
    going.current = true;
    setBusy(true);
    try { await run(); } finally {
      going.current = false;
      setBusy(false);
    }
  }
  async function decide(d: 'allow' | 'allow_session' | 'deny') {
    if (going.current || !ready) return;
    await track(async () => {
      try { await onRespond(d); setError(''); } catch (e: any) { setError(sendError(e)); }
    });
  }
  const [whole, setWhole] = useState(false);
  const settled = item.decision != null;
  const money = isMoney(item.reason);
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
          color: settled ? C.mute : money ? C.text : item.danger ? C.danger : C.warn,
        }}>
          {money ? <Marked text={tl('approvalMoneyTitle')} stars quiet={settled} />
            : item.danger ? tl('timelineDangerousCommand') : tl('timelinePermissionNeeded')}
        </span>
        {!money && <span style={{ ...mono, fontSize: 12, color: C.mute }}>{item.tool}</span>}
        {settled && <span style={{ marginLeft: 'auto', fontSize: 12, color: C.mute }}>{word}</span>}
      </div>
      {money ? (
        <div style={{ fontSize: 14, lineHeight: '21px', color: settled ? C.mute : C.text }}>
          <Marked text={moneyWhy(item.input, item.reason)} quiet={settled} />
        </div>
      ) : structuredInput(item.input, item.structured) ? <div style={{
        ...mono, fontSize: 12, lineHeight: '18px', background: C.bg, borderRadius: R.btn,
        border: `1px solid ${C.border}`, padding: '8px 10px', color: C.text2,
        whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 120, overflowY: 'auto',
      }}>{item.preview || toolSummary(item.tool, item.input)}</div> : (() => {
        // What the answer lets run, all of it: a long one is cut where the
        // card says so, and opens whole.
        const body = approvalBody(item.tool, item.input, item.preview);
        const cut = whole ? null : cutAt(body);
        return (
          <div style={{
            ...mono, fontSize: 12, lineHeight: '18px', background: C.bg, borderRadius: R.btn,
            border: `1px solid ${C.border}`, padding: '8px 10px', color: C.text2,
          }}>
            {/* The cut is what keeps a long command short: no box under it
                hides half a line. Opened whole, it scrolls past 40vh. */}
            <div data-approval-body="" style={{
              whiteSpace: 'pre-wrap', wordBreak: 'break-word',
              ...(whole ? { overflowY: 'auto', maxHeight: '40vh' } : null),
            }}>{cut == null ? body : `${body.slice(0, cut)}…`}</div>
            {cut != null && (
              <button type="button" data-approval-whole="" onClick={() => setWhole(true)} style={{
                ...mono, fontSize: 12, color: C.warn, background: 'transparent', border: 'none',
                padding: 0, marginTop: 6, cursor: 'pointer', textAlign: 'left',
              }}>{tl('approvalShowWholeCommand', { n: body.length.toLocaleString(uiLocale()) })}</button>
            )}
          </div>
        );
      })()}
      {item.reason && !money && (
        <div style={{ fontSize: 12, color: C.mute, marginTop: 6 }}>{item.reason}</div>
      )}
      {error && <div role="alert">{error}</div>}
      {!settled && (
        <fieldset disabled={locked} aria-busy={busy || undefined} data-approval-answers="" style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
          {structuredInput(item.input, item.structured)
            ? <ApprovalForm key={item.requestId} input={item.input} onDecide={(d, response) => track(() => onRespond(d, response))} />
            : (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 10 }}>
                <button type="button" disabled={locked} onClick={() => void decide('deny')} style={btn('ghost', locked)}>{tl('deny')}</button>
                <button type="button" disabled={locked} onClick={() => void decide('allow')} style={btn('primary', locked)}>{tl('allow')}</button>
                {!money && <button type="button" disabled={locked} onClick={() => void decide('allow_session')} style={btn('ghost', locked)}>
                  {tl('timelineAlwaysAllowThisSession')}
                </button>}
              </div>
            )}
        </fieldset>
      )}
    </div>
  );
}

function btn(kind: 'ghost' | 'primary', locked = false) {
  return {
    height: 32, padding: '0 14px', borderRadius: R.btn, fontSize: 13, fontWeight: 600,
    cursor: locked ? 'default' : 'pointer', whiteSpace: 'nowrap',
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

const TOOL_TITLE: Record<string, string> = { claude: 'Claude', codex: 'Codex', gemini: 'Gemini' };

function SwitchNote({ item, hostKey }: { item: Extract<Item, { kind: 'switch' }>; hostKey: string }) {
  const accounts = useFleet((s) => s.hosts[hostKey]?.accounts);
  const nameOf = (id: string | null | undefined) => {
    if (!id) return '';
    const found = accounts?.find((a) => a.id === id);
    return found?.label || found?.detail || id;
  };
  const toName = nameOf(item.to);
  const tool = item.provider ? (TOOL_TITLE[item.provider] ?? item.provider) : '';
  const label = tool && toName ? `${tool} · ${toName}` : (toName || tool);
  const fromName = nameOf(item.from);
  const back = item.until != null
    ? new Date(item.until * 1000).toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit', hour12: false })
    : null;
  return (
    <div
      role={item.to ? undefined : 'status'}
      data-pool-switch={item.to ? 'moved' : 'exhausted'}
      style={{
        marginRight: 32, display: 'flex', alignItems: 'center', gap: 8,
        borderTop: `1px solid ${C.border}`, borderBottom: `1px solid ${C.border}`,
        padding: '7px 0', fontSize: 12.5, lineHeight: '18px', color: C.mute,
      }}
    >
      <Icon path={P.branch} size={14} color={C.mute} />
      <div style={{ flex: 1, minWidth: 0 }}>
        {item.to ? (
          <>
            {tl('poolMovedTo')}
            <strong style={{ color: C.text, fontWeight: 600 }}>{label || item.to}</strong>
            {fromName ? `: ${item.reason === 'auth' ? tl('poolSignedOut', { from: fromName }) : tl('poolReached', { from: fromName, window: item.window || tl('limPlan') })}` : ''}
          </>
        ) : (back ? tl('poolExhaustedUntil', { time: back }) : tl('poolExhausted'))}
      </div>
    </div>
  );
}

function LearnedNote({ item }: { item: Extract<Item, { kind: 'learned' }> }) {
  return (
    <div
      data-hermes-learned=""
      style={{
        marginRight: 32, display: 'flex', alignItems: 'center', gap: 8,
        padding: '4px 0', fontSize: 12.5, lineHeight: '18px', color: C.mute,
      }}
    >
      <Icon path={P.pencil} size={13} color={C.mute} />
      <div style={{ flex: 1, minWidth: 0 }}>{tl('hermesLearned')}{item.actions.join(' · ')}</div>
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

const Row = memo(function Row({ item, prevTs, hostKey, chatId, onRespond, onSendNow, onTicket }: {
  item: Exclude<Item, Step>; prevTs: number | null; hostKey: string; chatId?: string; onRespond: Respond;
  onSendNow?: ((seq: number) => unknown) | null;
  onTicket?: ((id: number) => void) | null;
}) {
  const gap = prevTs == null || item.ts - prevTs > 1800;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {gap && <Divider ts={item.ts} />}
      {item.kind === 'user' && <UserBubble item={item} hostKey={hostKey} onTicket={onTicket} onSendNow={onSendNow} />}
      {item.kind === 'assistant' && <Assistant item={item} hostKey={hostKey} chatId={chatId} />}
      {item.kind === 'approval' && (
        <Approval item={item} onRespond={(d, response) => onRespond(item.requestId, d, response)} />
      )}
      {item.kind === 'handover' && <HandoverCard hostKey={hostKey} item={item} />}
      {item.kind === 'turn' && <TurnSummary item={item} />}
      {item.kind === 'error' && <Failure item={item} />}
      {item.kind === 'switch' && <SwitchNote item={item} hostKey={hostKey} />}
      {item.kind === 'learned' && <LearnedNote item={item} />}
    </div>
  );
});

/** Everything the agent did between two things it said, as one quiet line.
 *
 *  The sentence is `lib/steps.ts`; the cards it stands for are behind the
 *  chevron. A card this run filed stays out in the open under the line: it is
 *  a result, not a step.
 *
 *  Redrawn only when one of its own steps changed. The run is a new array on
 *  every fold, so it is compared step by step: a streaming answer further
 *  down must not re-diff forty cards a second.
 */
const Steps = memo(function Steps({ steps, live, lang, prevTs, link }: {
  steps: Step[]; live: boolean; lang: Lang; prevTs: number | null; link: TicketLink | null;
}) {
  const [open, setOpen] = useState(false);
  const [openRows, setOpenRows] = useState<ReadonlySet<string>>(() => new Set());
  const toggleRow = useCallback((id: string) => setOpenRows((cur) => {
    const next = new Set(cur);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  }), []);
  const files = useMemo(() => (open ? changedFiles(steps) : []), [open, steps]);
  const told = tell(steps, live, lang);
  const gap = prevTs == null || steps[0].ts - prevTs > 1800;
  // One entry per ticket: a command run twice over the same card, or a replay
  // that hands the same output back, is still one card.
  const filed = link ? steps.flatMap((s) => (
    s.kind === 'tool' && !s.isError ? filedBy(s.output) : []
  )).filter((f, i, all) => all.findIndex((g) => g.id === f.id) === i) : [];
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }} data-steps={steps.length}>
      {gap && <Divider ts={steps[0].ts} />}
      <button
        type="button" className="dv-hit" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        style={{
          display: 'flex', alignItems: 'center', gap: 8, alignSelf: 'flex-start', maxWidth: '100%',
          minHeight: 28, padding: '0 8px 0 0', background: 'transparent', border: 'none',
          cursor: 'pointer', textAlign: 'left', color: C.mute, fontSize: 13, lineHeight: '19px',
        }}
      >
        {live ? <AgentOrb state={orbOfStep(liveStep(steps))} label={told.text} />
          : <Icon path={P.check} size={13} color={C.faint} width={2.6} />}
        <span style={{
          minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          color: C.mute, fontWeight: live ? 500 : 400,
        }}>{live ? <Shimmer>{told.text}</Shimmer> : told.text}</span>
        {live && <Elapsed since={steps[0].ts} />}
        {told.count > 1 && (
          <span style={{ flexShrink: 0, color: C.faint }}>· {counted(told.count, lang)}</span>
        )}
        <Icon path={open ? P.chevronDown : P.chevronRight} size={12} color={C.faint} />
      </button>
      {open && (
        <div className="dv-steps" style={{ marginRight: 32 }}>
          {steps.map((s) => <StepRow key={s.id} step={s} open={openRows.has(s.id)} live={live} onToggle={toggleRow} />)}
          {files.length > 0 && (
            <div className="dv-step-files">
              {files.map((f) => (
                <button
                  key={f.path} type="button" className="dv-step-file" title={f.path} data-file={f.name}
                  aria-label={tl('timelineShowTheChangesTo', { name: f.name })}
                  onClick={() => setOpenRows((cur) => {
                    const next = new Set(cur);
                    const shut = f.ids.some((id) => !next.has(id));
                    for (const id of f.ids) { if (shut) next.add(id); else next.delete(id); }
                    return next;
                  })}
                >
                  <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{f.name}</span>
                  {f.add != null && <span style={{ color: C.ok, flexShrink: 0 }}>+{f.add}</span>}
                  {f.del != null && f.del > 0 && <span style={{ color: C.danger, flexShrink: 0 }}>−{f.del}</span>}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      {!!link && filed.length > 0 && (
        <TaskStack>{filed.map((f, i) => <CardLink key={f.id} filed={f} link={link} index={i} />)}</TaskStack>
      )}
    </div>
  );
}, (a, b) => a.live === b.live && a.lang === b.lang && a.prevTs === b.prevTs && a.link === b.link
  && a.steps.length === b.steps.length && a.steps.every((s, i) => s === b.steps[i]));

/** The turn is running and no step has shown yet: the steps row's own look,
 *  turning, so a sent message is answered by something moving at once. And
 *  while the answer is being written (`writing`, the reply still streaming),
 *  the same row says so. */
function Waiting({ lang, since, writing = null }: {
  lang: Lang; since: number; writing?: Extract<Item, { kind: 'assistant' }> | null;
}) {
  const said = doingNow(writing ? [writing] : [], lang);
  return (
    <div
      role="status" data-waiting={writing ? 'writing' : true}
      style={{
        display: 'flex', alignItems: 'center', gap: 8, minHeight: 28,
        color: C.mute, fontSize: 13, lineHeight: '19px', fontWeight: 500,
      }}
    >
      <AgentOrb state={orbOfWaiting(!!writing)} label={said} />
      <Shimmer>{said}</Shimmer>
      <Elapsed since={since} />
    </div>
  );
}

export function Timeline({ items, hostKey, chatId, onRespond, onSend, onSendNow, tickets, busy = false }: {
  items: Item[];
  hostKey: string;
  /** The chat these items are from: a key an agent shared in it can be copied.
   *  Absent, a shared key is only its name. */
  chatId?: string;
  onRespond: Respond;
  /** Says something in this chat as the person, through the screen's own send:
   *  an options card's click. Rejects when the send was not accepted. */
  onSend?: (text: string) => Promise<unknown>;
  /** Delivers one queued message now (`chat.send_now`); defaults to the fleet call when `chatId` is given. */
  onSendNow?: (seq: number) => unknown;
  /** Where a card this conversation filed is opened. Absent, no link is drawn. */
  tickets?: TicketLink | null;
  /** A turn is running: the last run of steps is still going, even in the
   *  moment between one tool finishing and the next one starting. */
  busy?: boolean;
}) {
  const ticketsNow = useRef(tickets);
  ticketsNow.current = tickets;
  // What is said about each ticket this chat filed. The stand-in below changes
  // only when that does — a card moved, a ticket started or ended — so a row
  // redraws for its own news and not for every render of the screen above.
  const filedIds = useMemo(() => [...new Set(items.flatMap((it) => (
    it.kind === 'tool' && !it.isError ? filedBy(it.output).map((f) => f.id) : []
  )))], [items]);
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
  const latestSendNow = useRef(onSendNow);
  latestSendNow.current = onSendNow;
  const sendNow = useMemo<((seq: number) => unknown) | null>(() => (
    chatId || onSendNow ? (seq: number) => (
      latestSendNow.current
        ? latestSendNow.current(seq)
        : useFleet.getState().call(hostKey, 'chat.send_now', { chat_id: chatId, seq })
    ) : null
  ), [hostKey, chatId, !!onSendNow]);

  const [mounted] = useState(() => Date.now() / 1000);
  const rows = useMemo(() => blocks(items), [items]);
  const firstVoice = useMemo(() => {
    const note = items.find((i) => i.kind === 'user' && i.queued && i.attachments?.some((a) => a?.transcribing));
    return note ? seqOf(note.id) ?? Infinity : Infinity;
  }, [items]);
  // How each options card was answered, read from the conversation.
  const answers = useMemo(() => optionAnswers(items.map((it) => (
    it.kind === 'user' ? { kind: 'user', text: it.text } : it.kind === 'tool' ? { kind: 'tool', id: it.id, tool: it.tool } : { kind: it.kind }
  ))), [items]);
  const lang = useMemo(() => langOf(items), [items]);

  // `anywhere`, not `break-word`: a link or a path with no space in it has to
  // be allowed to break, or it is the width of the whole conversation and the
  // chat scrolls sideways under it.
  // A message sent while a turn runs waits at the bottom; the work going on is
  // the row above it, so that is the row that turns.
  let head = rows.length - 1;
  while (head >= 0) {
    const b = rows[head];
    if (b.kind !== 'item' || b.item.kind !== 'user' || !b.item.queued) break;
    head--;
  }
  // Between a message landing and the first step, and between an answer and the
  // next step, nothing else says the turn is alive: the same row stands in.
  const top = rows[head];
  // A message steered into the turn (session.py `send`) lands after a tool
  // that is still running; that tool's row is the turn's live row, and a
  // second one under the message would read as two things running at once.
  // Only this turn's tools count: one a finished turn left open is not running.
  let toolRunning = false;
  /** Where the last turn ended: every row above it is a finished turn's. */
  let ended = -1;
  for (let i = rows.length - 1; i >= 0; i--) {
    const b = rows[i];
    if (b.kind === 'item' && (b.item.kind === 'turn' || b.item.kind === 'error')) { ended = i; break; }
    if (!toolRunning && b.kind === 'steps' && b.steps.some((s) => s.kind === 'tool' && s.running)) toolRunning = true;
  }
  const waiting = busy && !toolRunning && !(top?.kind === 'steps')
    && !(top?.kind === 'item' && (top.item.kind === 'approval'
      || (top.item.kind === 'assistant' && !top.item.done)));
  // The answer is streaming in: nothing else says the turn is still going.
  const writing = busy && !toolRunning && top?.kind === 'item' && top.item.kind === 'assistant' && !top.item.done
    ? top.item : null;
  let prevTs: number | null = null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0, overflowWrap: 'anywhere' }}>
      {rows.map((b, i) => {
        const before = prevTs;
        if (b.kind === 'steps') {
          prevTs = b.steps[b.steps.length - 1].ts;
          // Only while a turn runs, and only in that turn: a tool a finished
          // turn left open (its CLI died, the stream broke) is not running.
          const live = busy && i > ended
            && (b.steps.some((s) => s.kind === 'tool' && s.running) || i === head);
          return <Steps key={b.id} steps={b.steps} live={live} lang={lang} prevTs={before} link={link} />;
        }
        prevTs = b.item.ts;
        if (b.kind === 'card') {
          return (
            <CardBoundary key={b.item.id} fallback={<Steps steps={[b.item]} live={false} lang={lang} prevTs={before} link={link} />}>
              <Widget tool={b.item.tool} input={b.item.input} shown hostKey={hostKey}
                      answer={answers.get(b.item.id)} onSend={onSend} />
            </CardBoundary>
          );
        }
        return <Row key={b.item.id} item={b.item} hostKey={hostKey} chatId={chatId} onRespond={respond} prevTs={before}
                    onSendNow={(seqOf(b.item.id) ?? 0) < firstVoice ? sendNow : null} onTicket={openTicket} />;
      })}
      {waiting && <Waiting lang={lang} since={prevTs ?? mounted} />}
      {writing && <Waiting lang={lang} since={writing.ts} writing={writing} />}
    </div>
  );
}

export { clock };
