/** A voice call from the panel: the button that places one, and the window
 *  that holds it.
 *
 *  The phone's call screen (`app/app/talk.tsx`) is the reference, and this is
 *  the same few things: what the call is doing, the last lines said on both
 *  sides, what the computer proposes and is waiting to hear yes or no to, in
 *  full and with the same yes and no as buttons, mute, and hang up. The audio
 *  and the wire are `lib/call.ts`.
 *
 *  The window stands in the corner over whatever the panel shows, rather than
 *  being a page: an approval that cannot be answered by voice (`open`) takes
 *  the person to its chat, and the call goes on beside it.
 */
import { useEffect, useState } from 'react';
import {
  callable, callAgain, callClock, callMs, closeCall, confirmCall, hangUp, setCallMuted, startCall, useCall,
  type CallPhase,
} from '../lib/call';
import { dictateTalk } from '../lib/actions';
import { useFleet } from '../lib/fleet';
import { t, type Key } from '../lib/i18n';
import { orbOfTalk } from '../lib/orb';
import { MONO, RADIUS, SHADOW, T, outline } from '../lib/theme';
import { Button, Pill } from '../ui/divan';
import { Icon } from '../ui/kit';
import { AgentOrb } from '../ui/orb';

const PHASE_KEY: Record<CallPhase, Key> = {
  connecting: 'callConnecting', preparing: 'callPreparing', listening: 'callListening', hearing: 'callHearing',
  thinking: 'callThinking', speaking: 'callSpeaking', reconnecting: 'callReconnecting', ended: 'callEnded',
};
const PENDING_KEY: Record<string, Key> = {
  send: 'callPendingSend', start: 'callPendingStart', approve: 'callPendingApprove', deny: 'callPendingDeny',
  stop: 'callPendingStop',
};

/** A handset, in the kit's own hand: what a call button says before its word. */
const HANDSET = 'M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z';

/** Calls the computer `hostKey`: about one of its chats with `chatId`, about
 *  everything on it without. Drawn only where that computer is connected and
 *  its `host.status` says `talk: true`, and dialled to that computer itself,
 *  through the gateway it is reached by where it has one. */
export function CallButton({ hostKey, chatId, title, compact }: {
  hostKey: string;
  chatId?: string | null;
  /** The chat's title, for the window's head. */
  title?: string | null;
  /** Only the handset, for a chat's head where the chips are tight. */
  compact?: boolean;
}) {
  const slot = useFleet((s) => s.hosts[hostKey]);
  const call = useCall((s) => s.call);
  if (!callable(slot)) return null;
  const name = slot.info?.name ?? slot.cfg.name;
  const on = !!call && call.phase !== 'ended';
  const mine = on && call.hostKey === hostKey && call.chatId === (chatId ?? null);
  const label = chatId ? t('callThisChat') : t('callComputer', { name });
  return (
    <button
      type="button" className="dv-btn dv-hit" data-call-button={chatId ? 'chat' : 'general'}
      aria-label={label} aria-pressed={mine} title={on && !mine ? t('callInCall') : label} disabled={on}
      onClick={() => void startCall({
        hostKey, hostName: name, chatId: chatId ?? null, title: title ?? null,
        url: () => dictateTalk(hostKey),
      })}
      style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0, whiteSpace: 'nowrap',
        ...(compact ? { height: 26, padding: '0 9px', fontSize: 12, fontWeight: 600 } : {}) }}
    >
      <Icon path={HANDSET} size={compact ? 12 : 14} color={mine ? T.run : T.ink2} />
      {t('callCall')}
    </button>
  );
}

/** The call, while there is one: in the corner, over every page. */
export function CallWindow({ onOpenChat }: {
  /** Shows a chat of `hostKey` and its approval. */
  onOpenChat: (hostKey: string, chatId: string, requestId: string | null) => void;
}) {
  const call = useCall((s) => s.call);
  const [, setNow] = useState(0);
  const live = !!call && call.phase !== 'ended';

  useEffect(() => {
    if (!live) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    // A page that goes away hangs up, rather than leave the computer waiting
    // 25 seconds for a socket that is not coming back.
    const leave = () => hangUp();
    window.addEventListener('pagehide', leave);
    return () => { clearInterval(tick); window.removeEventListener('pagehide', leave); };
  }, [live]);

  // `open`: the approval is in its chat, so the chat is shown, and the call
  // stays up beside it.
  const opened = call?.opened;
  useEffect(() => {
    if (call && opened) onOpenChat(call.hostKey, opened.chatId, opened.requestId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened?.n]);

  if (!call) return null;
  const { phase, pending } = call;
  const ended = phase === 'ended';
  const orb = orbOfTalk(phase);
  /** One of the panel's strings, or the computer's words as they came. */
  const say = (k: string) => (/^call[A-Z]\w+$/.test(k) ? t(k as Key) : k);
  const seconds = ((call.numbers && ended ? call.numbers.seconds * 1000 : Date.now() - call.began)) / 1000;

  return (
    <section
      role="dialog" aria-label={t('callTitle')} data-call-window="" data-call-phase={phase}
      style={{
        position: 'fixed', zIndex: 40, left: 24, bottom: 22, width: 340, maxWidth: 'calc(100vw - 48px)',
        maxHeight: 'calc(100vh - 120px)', boxSizing: 'border-box', display: 'flex', flexDirection: 'column',
        background: T.s1, borderRadius: RADIUS.card, overflow: 'hidden', color: T.ink,
        boxShadow: `${outline(pending ? T.amber : ended ? T.line2 : T.run)}, ${SHADOW.float}`,
      }}
    >
      <header style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '12px 14px',
        borderBottom: `1px solid ${T.line}` }}>
        {orb ? <AgentOrb state={orb} size={20} label={t(PHASE_KEY[phase])} />
          : <span aria-hidden style={{ width: 20, height: 20, borderRadius: 10, background: T.s2, flexShrink: 0 }} />}
        <div style={{ minWidth: 0, flex: 1, lineHeight: 1.25 }}>
          <div style={{ fontSize: 14, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {call.chatId ? t('callTitleChat', { title: call.title || t('callThisChat') }) : t('callTitle')}
          </div>
          <div style={{ fontFamily: MONO, fontSize: 10.5, color: T.ink3, whiteSpace: 'nowrap', overflow: 'hidden',
            textOverflow: 'ellipsis' }}>
            {call.hostName} · {callClock(seconds)}
          </div>
        </div>
        <span data-call-state={phase} style={{ fontFamily: MONO, fontSize: 11, fontWeight: 500, flexShrink: 0,
          color: phase === 'speaking' ? T.amber : phase === 'hearing' ? T.run : T.ink3 }}>
          {t(PHASE_KEY[phase])}
        </span>
      </header>

      <div data-call-lines="" style={{ flex: 1, minHeight: 60, overflowY: 'auto', padding: '12px 14px',
        display: 'flex', flexDirection: 'column', gap: 8, justifyContent: 'flex-end' }}>
        {/* The last three lines are the conversation; the ones before them are greyed by their tone. */}
        {call.lines.map((l, i) => (
          <div key={i} data-who={l.who} style={{ alignSelf: l.who === 'you' ? 'flex-end' : 'flex-start', maxWidth: '88%' }}>
            <div style={{ fontSize: 14, lineHeight: '20px', textAlign: l.who === 'you' ? 'right' : 'left',
              color: l.dropped || i < call.lines.length - 3 ? T.ink3 : l.who === 'you' ? T.ink2 : T.ink }}>{l.text}</div>
            {l.dropped && (
              <div style={{ fontFamily: MONO, fontSize: 10.5, color: T.ink3, textAlign: 'right' }}>{t('callNotHeard')}</div>
            )}
          </div>
        ))}
      </div>

      {pending && (
        <div data-call-pending={pending.id} style={{ margin: '0 12px 12px', padding: 12, borderRadius: RADIUS.md,
          background: T.amberBg, display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ fontSize: 12.5, fontWeight: 600, color: T.amber }}>
            {t(PENDING_KEY[pending.verb] ?? 'callPendingApprove', { title: pending.title })}
          </div>
          {/* The whole of it, as it was read out: a press is a press on what was heard. */}
          {!!pending.text && (
            <div data-call-pending-text="" style={{ fontFamily: MONO, fontSize: 12.5, lineHeight: '18px', color: T.ink,
              whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 160, overflowY: 'auto' }}>{pending.text}</div>
          )}
          <div style={{ fontSize: 11.5, color: T.ink3 }}>{t('callPendingHint')}</div>
          <div style={{ display: 'flex', gap: 8 }}>
            <Button small wide face="amber" label={t('callYes')} onClick={() => confirmCall(true)} />
            <Button small wide face="outline" label={t('callNo')} onClick={() => confirmCall(false)} />
          </div>
        </div>
      )}

      {call.opened && !pending && !ended && (
        <div data-call-open={call.opened.chatId} style={{ margin: '0 12px 12px', padding: 12, borderRadius: RADIUS.md,
          background: T.s2, display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ fontSize: 12.5, color: T.ink2 }}>{t('callAppOnly')}</div>
          <Button small face="outline" label={t('callOpenChat')}
            onClick={() => onOpenChat(call.hostKey, call.opened!.chatId, call.opened!.requestId)} />
        </div>
      )}

      {!!call.problem && (
        <div role="alert" style={{ margin: '0 14px 10px', fontSize: 12.5, color: T.red }}>{say(call.problem)}</div>
      )}
      {!!call.numbers && call.numbers.turns > 0 && (
        <div data-call-numbers="" style={{ margin: '0 14px 10px', fontFamily: MONO, fontSize: 10.5, color: T.ink3 }}>
          {t('callNumbers', { median: callMs(call.numbers.msMedian), turns: call.numbers.turns })}
        </div>
      )}

      <footer style={{ display: 'flex', gap: 8, padding: '0 12px 12px', alignItems: 'center' }}>
        {ended ? (
          <>
            <Button small wide face="outline" label={t('callAgain')} onClick={callAgain} />
            <Button small wide face="ink" label={t('callClose')} onClick={closeCall} />
          </>
        ) : (
          <>
            <Pill face={call.muted ? 'ink' : 'surface'} label={call.muted ? t('callUnmute') : t('callMute')}
              title={call.muted ? t('callMuted') : undefined} onClick={() => setCallMuted(!call.muted)} />
            <Button small wide face="ink" label={t('callHangUp')} onClick={hangUp} style={{ background: T.red }} />
          </>
        )}
      </footer>
    </section>
  );
}
