/** A handover: an agent's browser stopped at a captcha, a site's sign-in page
 *  or a page asking for a code, and the person does that part by hand, here
 *  (daemon captcha.py, `divan handover`; docs/PROTOCOL.md *Handovers*).
 *
 *  The phone's card and full screen (`app/src/components/handover.tsx`,
 *  `app/app/captcha.tsx`, `app/src/use-handover.ts`) at the panel's size, on
 *  the same calls: frames are asked for one at a time, each view under a
 *  `viewer` key of its own, and what the person does goes back as the
 *  daemon's actions, in 0..1 across the region the frame showed.
 *
 *   - a click (or a tap) is a tap, a drag keeps its timing (a slider reads how
 *     the hand moved);
 *   - the wheel scrolls the page, and so does a finger swiped over a sign-in
 *     or a code page; over a captcha a finger drags, as on the phone;
 *   - the keys go to the page as they are pressed, through a field of our own
 *     that nobody sees (`typedActions`): a click on the picture gives it the
 *     keyboard, on a phone too for a sign-in or a code page, where a tap is
 *     for a field. Tab, Shift+Tab, Enter and the paste shortcut are the
 *     page's, so there is nothing to press but the page itself; a phone,
 *     whose keyboard has no paste key, has Paste under it, and Keyboard for
 *     a captcha, whose taps are on pictures.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { onAnyEvent, onAnyStatus, useFleet } from '../lib/fleet';
import { capPoints, inputQueue, swipeToScroll, typedActions, type CapPoint } from '../lib/captcha';
import type { Item } from '../lib/timeline';
import { errText, t, type Key } from '../lib/i18n';
import { C, MEDIA, R, useTheme } from '../lib/theme';
import { Btn, Chip, Icon, P, Spinner, mono } from '../ui/kit';
import { Modal, ModalHead } from './Modal';

const TAP_SLOP = 6;

export type HandoverReason = 'captcha' | 'login' | 'code';
export const reasonOf = (raw?: string | null): HandoverReason => (raw === 'login' || raw === 'code' ? raw : 'captcha');

export const HO_TITLE: Record<HandoverReason, Key> = { captcha: 'hoCaptcha', login: 'hoLogin', code: 'hoCode' };
const ICON: Record<HandoverReason, string> = { captcha: P.shield, login: P.key, code: P.key };

/** Where the page is, said short: the host of its address, read by the
 *  browser's own parser (a `blob:` page is where it was made). The page's title
 *  is never said here, since the page writes it: an address with no host of
 *  its own is "unknown". */
export function where(url?: string): string {
  try {
    let u = new URL(url ?? '');
    if (u.protocol === 'blob:') u = new URL(u.pathname);
    if ((u.protocol === 'https:' || u.protocol === 'http:') && u.hostname) return u.hostname;
  } catch { /* not an address */ }
  return t('wordUnknown');
}

/** A handover open in a chat, on one computer. */
export interface Hand { hostKey: string; id: string; chatId: string; reason: string; place: string }

/** Handovers already seen in their chat or dismissed from the sheet, kept as
 *  `${hostKey}/${id}` so a closed or visited one does not pop up over another
 *  page or after a reload. */
const HANDOVER_SEEN_KEY = 'rac.handover.seen';
const HANDOVER_SEEN_MAX = 50;
export const handKey = (hostKey: string, id: string) => `${hostKey}/${id}`;

function loadSeenHands(): Set<string> {
  try {
    const raw = localStorage.getItem(HANDOVER_SEEN_KEY);
    const list = raw ? JSON.parse(raw) : null;
    return new Set(Array.isArray(list) ? list.filter((k): k is string => typeof k === 'string').slice(-HANDOVER_SEEN_MAX) : []);
  } catch { return new Set(); }
}

function saveSeenHands(seen: Set<string>): void {
  try { localStorage.setItem(HANDOVER_SEEN_KEY, JSON.stringify([...seen].slice(-HANDOVER_SEEN_MAX))); } catch { /* private mode */ }
}

/** Handovers across every paired computer: shown over the screen unless their
 *  chat is the one being read or a dangerous approval is blocking, with a
 *  browser notification when the tab is hidden. */
export function useHandovers(
  reading: { hostKey: string; chatId: string } | null,
  onOpenChat: (hostKey: string, chatId: string) => void,
  blocked: boolean,
) {
  const [hands, setHands] = useState<Hand[]>([]);
  const [seenHands, setSeenHands] = useState(loadSeenHands);
  const seenHandsRef = useRef(seenHands);
  seenHandsRef.current = seenHands;
  const readingRef = useRef(reading);
  readingRef.current = reading;
  const openRef = useRef(onOpenChat);
  openRef.current = onOpenChat;

  const updateSeenHands = useCallback((fn: (cur: Set<string>) => Set<string>) => {
    setSeenHands((cur) => {
      const next = fn(cur);
      if (next === cur) return cur;
      seenHandsRef.current = next;
      saveSeenHands(next);
      return next;
    });
  }, []);

  const seeHands = useCallback((keys: string[]) => {
    if (!keys.length) return;
    updateSeenHands((cur) => {
      let next: Set<string> | null = null;
      for (const k of keys) {
        if (!cur.has(k)) {
          next ??= new Set(cur);
          next.add(k);
        }
      }
      return next ?? cur;
    });
  }, [updateSeenHands]);

  useEffect(() => {
    if (!reading) return;
    seeHands(hands
      .filter((h) => h.hostKey === reading.hostKey && h.chatId === reading.chatId)
      .map((h) => handKey(h.hostKey, h.id)));
  }, [hands, reading?.hostKey, reading?.chatId, seeHands]);

  useEffect(() => {
    let alive = true;
    const hand = (hostKey: string, d: any): Hand => ({
      hostKey, id: String(d.id), chatId: String(d.chat_id), reason: d.reason ?? 'captcha', place: where(d.url),
    });
    const ask = (key: string) => {
      const before = new Set([...seenHandsRef.current].filter((k) => k.slice(0, k.lastIndexOf('/')) === key));
      useFleet.getState().call<{ handovers?: any[] }>(key, 'handover.list', {}).then((r) => {
        if (!alive || !Array.isArray(r?.handovers)) return;
        const open = r.handovers.filter((h) => h?.id && h.chat_id && h.state === 'open');
        const openKeys = new Set(open.map((h) => handKey(key, String(h.id))));
        const onScreen = open
          .filter((h) => readingRef.current?.hostKey === key && readingRef.current?.chatId === String(h.chat_id))
          .map((h) => handKey(key, String(h.id)));
        updateSeenHands((cur) => {
          let changed = false;
          const next = new Set<string>();
          for (const k of cur) {
            if (before.has(k) && !openKeys.has(k)) { changed = true; continue; }
            next.add(k);
          }
          for (const k of onScreen) {
            if (!next.has(k)) { next.add(k); changed = true; }
          }
          return changed ? next : cur;
        });
        setHands((q) => [...q.filter((h) => h.hostKey !== key), ...open.map((h) => hand(key, h))]);
      }).catch(() => { /* a computer from before handovers */ });
    };
    const offEvents = onAnyEvent((key, ev) => {
      const d: any = ev.data;
      if (ev.event !== 'captcha' || !d?.id || !d.chat_id) return;
      const id = String(d.id), chatId = String(d.chat_id);
      if (d.what !== 'open') { setHands((q) => q.filter((h) => !(h.hostKey === key && h.id === id))); return; }
      if (readingRef.current?.hostKey === key && readingRef.current?.chatId === chatId) {
        seeHands([handKey(key, id)]);
      }
      setHands((q) => (q.some((h) => h.hostKey === key && h.id === id) ? q : [...q, hand(key, d)]));
      if (document.hidden && typeof Notification !== 'undefined' && Notification.permission === 'granted') {
        const shown = new Notification(t(HO_TITLE[reasonOf(d.reason)]), { body: where(d.url), tag: `handover-${id}` });
        shown.onclick = () => { window.focus(); openRef.current(key, chatId); shown.close(); };
      }
    });
    for (const key of useFleet.getState().order) {
      if (useFleet.getState().hosts[key]?.status === 'online') ask(key);
    }
    const offStatus = onAnyStatus((key, status) => {
      if (status === 'online') ask(key);
    });
    return () => { alive = false; offEvents(); offStatus(); };
  }, [seeHands, updateSeenHands]);

  const handing = blocked ? null : hands.find((h) => !seenHands.has(handKey(h.hostKey, h.id))
    && !(reading && reading.hostKey === h.hostKey && reading.chatId === h.chatId)) ?? null;

  return { handing, seeHand: (hostKey: string, id: string) => seeHands([handKey(hostKey, id)]) };
}

interface Frame {
  uri: string; w: number; h: number; frame: number;
  /** login or code; absent for a captcha. */
  reason?: string;
  /** The field with the focus, 0..1 across the frame, and whether it takes a
   *  password. Never what is in it. */
  focus?: { x: number; y: number; w: number; h: number; secret: boolean } | null;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** The live half: frames in, actions out, and how it ended. */
function useHandover(hostKey: string, id: string, rpc: 'handover' | 'captcha', width: number,
                     onEnd?: (state: string) => void) {
  const online = useFleet((s) => s.hosts[hostKey]?.status === 'online');
  const call = useFleet((s) => s.call);
  const [frame, setFrame] = useState<Frame | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const endedRef = useRef(false);
  const frameRef = useRef<Frame | null>(null);
  const onEndRef = useRef(onEnd);
  onEndRef.current = onEnd;

  const end = useCallback((state: string) => {
    if (endedRef.current) return;
    endedRef.current = true;
    setEnded(state);
    onEndRef.current?.(state);
  }, []);

  useEffect(() => {
    if (!online || !id || !width || endedRef.current) return undefined;
    let gone = false;
    const px = Math.min(1100, Math.round(width * (window.devicePixelRatio || 1)));
    // A name for this run of asking, new every time it starts: a view that
    // has just appeared has no picture, even of a page that sits still.
    const viewer = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
    void (async () => {
      while (!gone && !endedRef.current) {
        // A tab nobody is looking at asks for nothing.
        if (document.hidden) { await sleep(1000); continue; }
        try {
          const r: any = await call(hostKey, `${rpc}.frame`, { id, width: px, viewer });
          if (gone) return;
          if (r?.state && r.state !== 'open') { end(r.state); return; }
          if (r?.jpeg) {
            const f: Frame = { uri: `data:image/jpeg;base64,${r.jpeg}`, w: r.w, h: r.h, frame: r.frame,
                               focus: r.focus ?? null, ...(r.reason ? { reason: String(r.reason) } : {}) };
            frameRef.current = f;
            setFrame(f);
            setError(null);
          }
        } catch (e: any) {
          if (gone) return;
          if (e?.code === 'no_captcha') { end('gone'); return; }
          setError(errText(e?.code, e?.message));
          await sleep(1000);
        }
        await sleep(120);
      }
    })();
    return () => { gone = true; };
  }, [online, call, hostKey, id, rpc, width, end]);

  // The daemon says when it is over; the older event is the one both kinds of
  // daemon send.
  useEffect(() => onAnyEvent((k, ev) => {
    const d: any = ev.data;
    if (k === hostKey && ev.event === 'captcha' && d?.id === id && d?.what === 'closed') end(d.state);
  }), [hostKey, id, end]);

  const queue = useMemo(() => inputQueue(
    (actions, f) => call(hostKey, `${rpc}.input`, { id, actions, frame: f }),
    (e: any) => setError(errText(e?.code, e?.message))), [call, hostKey, id, rpc]);
  const send = useCallback((actions: any[]) => queue(actions, frameRef.current?.frame), [queue]);

  // Over once the computer has it: until then the agent is still waiting, so a
  // press that did not reach it says so and leaves the buttons to press again.
  // One it no longer holds is over either way.
  const [finishing, setFinishing] = useState(false);
  const finish = useCallback(async (cancel: boolean) => {
    setFinishing(true);
    setError(null);
    try {
      await call(hostKey, `${rpc}.finish`, { id, cancel });
    } catch (e: any) {
      if (e?.code !== 'no_captcha') { setError(errText(e?.code, e?.message)); setFinishing(false); return; }
    }
    end(cancel ? 'cancelled' : 'solved');
  }, [call, hostKey, id, rpc, end]);

  return { frame, ended, error, send, finish, finishing };
}

/** The page, live, with the way out under it. */
export function HandoverView({ hostKey, id, rpc = 'handover', reason: given, full = false, onEnd, onExpand, onOpenChat }: {
  hostKey: string; id: string;
  /** `handover` in a chat; `captcha` for a check the computer's own sign-in hit. */
  rpc?: 'handover' | 'captcha';
  reason?: string;
  /** The larger view: as tall as the window allows, and the wheel is the
   *  page's without a click first. */
  full?: boolean;
  onEnd?: (state: string) => void;
  onExpand?: () => void;
  /** The chat it is in, from over the screen. */
  onOpenChat?: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const pic = useRef<HTMLDivElement>(null);
  const keys = useRef<HTMLInputElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = box.current;
    if (!el) return undefined;
    const size = () => setWidth(el.clientWidth);
    size();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(size);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  // Frames are asked for at a width rounded up, so a window being dragged
  // wider does not start a new view for every pixel.
  const v = useHandover(hostKey, id, rpc, Math.ceil(width / 160) * 160, onEnd);
  const f = v.frame;
  const reason = reasonOf(given || f?.reason);
  const secret = reason === 'login' && !!f?.focus?.secret;
  const sendRef = useRef(v.send);
  sendRef.current = v.send;

  // The keys: what the hidden field holds since the page's field was clicked,
  // so the next change can be told apart from it (captcha.ts `typedActions`).
  const typed = useRef('');
  const [typing, setTyping] = useState(false);
  const clearKeys = () => {
    typed.current = '';
    if (keys.current) keys.current.value = '';
  };
  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    // Keys belong to the page, not to the panel's own shortcuts.
    e.stopPropagation();
    // Mid-word in an input method, the key is the method's. Safari ends a
    // composition with an Enter of its own (key code 229) once isComposing is
    // already false: that one is not the page's Enter either.
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
    if (e.key === 'Enter' || e.key === 'Tab') {
      e.preventDefault();
      v.send([{ type: 'key', key: e.key, ...(e.key === 'Tab' && e.shiftKey ? { shift: true } : {}) }]);
      clearKeys();
    } else if (e.key === 'Backspace' && !e.currentTarget.value) {
      // Nothing typed here yet, so no change will tell of it: it deletes
      // what the page's field held before.
      v.send([{ type: 'key', key: 'Backspace' }]);
    } else if (e.key === 'Escape') {
      e.currentTarget.blur();
    } else if (/^(Arrow|Home$|End$|Page)/.test(e.key)) {
      // The caret stays at the end, where every change is read.
      e.preventDefault();
    }
  };
  const paste = () => {
    navigator.clipboard.readText().then((text) => v.send(typedActions('', text))).catch(() => {});
  };
  // Keyboard and Paste act on the page's field, so the keys go back to it: a
  // button left with the focus would take the next Enter or Space and press
  // itself again.
  const toKeys = () => keys.current?.focus({ preventScroll: true });

  // The wheel over the page scrolls it, gathered for a tenth of a second so a
  // trackpad's stream is a few calls. In the chat only once the page has
  // been clicked: until then the wheel is the chat's.
  const wheelOwned = useRef(full);
  wheelOwned.current = full || typing;
  const hasFrame = !!f;
  useEffect(() => {
    const el = pic.current;
    if (!el) return undefined;
    let acc = { dx: 0, dy: 0, x: 0.5, y: 0.5 };
    let timer = 0;
    const onWheel = (e: WheelEvent) => {
      if (!wheelOwned.current) return;
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const k = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? r.height : 1;
      acc = { dx: acc.dx + e.deltaX * k, dy: acc.dy + e.deltaY * k,
              x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
      if (timer) return;
      timer = window.setTimeout(() => {
        timer = 0;
        const a = acc;
        acc = { dx: 0, dy: 0, x: a.x, y: a.y };
        sendRef.current([{ type: 'scroll', x: a.x, y: a.y, dx: Math.round(a.dx), dy: Math.round(a.dy) }]);
      }, 100);
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => { el.removeEventListener('wheel', onWheel); clearTimeout(timer); };
  }, [hasFrame]);

  const pts = useRef<CapPoint[] | null>(null);
  const at = (e: React.PointerEvent<HTMLDivElement>): CapPoint => {
    const r = e.currentTarget.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, Date.now()];
  };
  // Where the last tap landed: the hidden field sits there, so a phone that
  // brings its keyboard up scrolls the page's field into view, not the top
  // of the picture.
  const [spot, setSpot] = useState({ x: 0, y: 0 });
  const wantKeys = useRef(false);
  const onDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    // No text selection and no picture dragged out by a mouse, nor the field
    // losing the keyboard to every click. A finger is held by the picture
    // rather than scrolling what is around it (`touchAction`), and its touch
    // is left alone so the click after it comes.
    if (e.pointerType === 'mouse') e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    pts.current = [at(e)];
  };
  const onUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const got = pts.current;
    pts.current = null;
    if (!got || !f) return;
    got.push(at(e));
    const r = e.currentTarget.getBoundingClientRect();
    let out = capPoints(got, r.width, r.height, TAP_SLOP);
    if (!out) return;
    // A finger swiped over a page is a scroll there, as in a phone's own
    // browser; over a captcha it stays a drag, for a slider.
    if (e.pointerType !== 'mouse' && reason !== 'captcha') out = swipeToScroll(out, f.w, f.h);
    v.send([out]);
    if (out.type !== 'tap') return;
    // A click is a new place to type. A mouse has a keyboard beside it; on a
    // touch screen the keyboard comes up for a page's field, while a
    // captcha's taps are mostly on pictures and Keyboard brings it. The
    // field is focused on the click that follows (`onClick`), the one event
    // every phone browser lets open its keyboard.
    clearKeys();
    setSpot({ x: out.x, y: out.y });
    wantKeys.current = e.pointerType === 'mouse' || reason !== 'captcha';
  };
  const onClick = () => {
    if (!wantKeys.current) return;
    wantKeys.current = false;
    keys.current?.focus({ preventScroll: true });
  };
  // A hidden field has no menu to paste from, and a phone keyboard no paste
  // key; on a desktop the paste shortcut goes through the field by itself.
  // The clipboard can be read only on a page served securely.
  const touch = !!window.matchMedia?.('(pointer: coarse)').matches;
  const canPaste = touch && !!navigator.clipboard?.readText;

  if (v.ended) {
    return (
      <div role="status" style={{ padding: '18px 0', textAlign: 'center', fontSize: 14, color: C.mute }}>
        {v.ended === 'solved' ? t('capSolved') : t('capClosed')}
      </div>
    );
  }

  // The picture as large as it may be, at the region's own shape: in the
  // chat, short enough that the card's buttons are on screen with it.
  const maxH = Math.max(240, full ? window.innerHeight - 320 : Math.min(460, window.innerHeight * 0.45));
  let dw = width;
  let dh = f ? (width * f.h) / Math.max(1, f.w) : 160;
  if (f && dh > maxH) { dh = maxH; dw = (maxH * f.w) / f.h; }

  return (
    <div data-handover={id} style={{ display: 'flex', flexDirection: 'column', gap: 10, minWidth: 0 }}>
      <div ref={box} style={{
        borderRadius: R.btn, overflow: 'hidden', background: MEDIA.stage, minHeight: 120,
        display: 'flex', justifyContent: 'center',
        outline: typing ? `2px solid ${C.accent}` : 'none', outlineOffset: 2,
      }}>
        {f ? (
          <div ref={pic} data-handover-page="" aria-label={t(HO_TITLE[reason])}
            onPointerDown={onDown} onPointerMove={(e) => { if (pts.current) pts.current.push(at(e)); }}
            onPointerUp={onUp} onPointerCancel={() => { pts.current = null; }} onClick={onClick}
            style={{ position: 'relative', width: dw, height: dh, cursor: 'default', touchAction: 'none',
                     userSelect: 'none', WebkitUserSelect: 'none' }}>
            <img src={f.uri} alt="" draggable={false}
              style={{ display: 'block', width: dw, height: dh, pointerEvents: 'none' }} />
            {!!f.focus && (
              <div aria-hidden="true" style={{
                position: 'absolute', left: f.focus.x * dw - 3, top: f.focus.y * dh - 3,
                width: f.focus.w * dw + 6, height: f.focus.h * dh + 6, borderRadius: 6,
                border: `2px solid ${C.accent}`, pointerEvents: 'none',
              }} />
            )}
            {/* What the keyboard types into: there, focusable, never seen.
                16px, or a phone zooms the page in when it takes the focus. */}
            <input ref={keys} data-handover-keys="" aria-label={t('hoKeyboard')}
              type={secret ? 'password' : 'text'} defaultValue=""
              autoComplete={reason === 'code' ? 'one-time-code' : secret ? 'current-password' : 'off'}
              autoCapitalize="off" autoCorrect="off" spellCheck={false} enterKeyHint="enter"
              onFocus={() => { clearKeys(); setTyping(true); }} onBlur={() => setTyping(false)}
              onChange={(e) => {
                const now = e.currentTarget.value;
                const acts = typedActions(typed.current, now);
                typed.current = now;
                v.send(acts);
              }}
              onKeyDown={onKey}
              style={{ position: 'absolute', left: `${spot.x * 100}%`, top: `${spot.y * 100}%`, width: 1, height: 1,
                       padding: 0, border: 0, opacity: 0, fontSize: 16, pointerEvents: 'none' }} />
          </div>
        ) : (
          <div style={{ height: 160, display: 'flex', flexDirection: 'column', alignItems: 'center',
                        justifyContent: 'center', gap: 8 }}>
            <Spinner size={16} color={MEDIA.ink} />
            <span style={{ fontSize: 12, color: MEDIA.inkDim }}>{t('capWaiting')}</span>
          </div>
        )}
      </div>

      {!!v.error && <div role="alert" style={{ fontSize: 12, color: C.danger }}>{v.error}</div>}

      {/* A press here does not take the focus from the hidden field: the
          keyboard stays up on a phone, and the keys stay with the page. */}
      <div onMouseDown={(e) => e.preventDefault()}
        style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
        {touch && reason === 'captcha' && (
          <Chip onClick={() => { if (typing) keys.current?.blur(); else { clearKeys(); toKeys(); } }}>{t('hoKeyboard')}</Chip>
        )}
        {canPaste && <Chip onClick={() => { paste(); toKeys(); }}>{t('hoPaste')}</Chip>}
        {!!onExpand && (
          <Chip onClick={onExpand}><Icon path={P.expand} size={12} color={C.mute} />{t('hoExpand')}</Chip>
        )}
        <span style={{ flex: 1 }} />
        {!!onOpenChat && <Btn kind="quiet" onClick={onOpenChat}>{t('approvalGoToTheChat')}</Btn>}
        <Btn disabled={v.finishing} onClick={() => void v.finish(true)}>{t('capGiveUp')}</Btn>
        <Btn kind="primary" disabled={v.finishing} onClick={() => void v.finish(false)}>{t('capDone')}</Btn>
      </div>
    </div>
  );
}

/** The larger view, over the screen: Full screen from a card, and a handover
 *  in a chat nobody has open (App.tsx), where `onOpenChat` goes to it. Drawn
 *  on the body, as a diagram's full size is, so no pane the chat sits in (the
 *  floating chat's window) can clip or cover it. */
export function HandoverSheet({ hostKey, id, reason, subtitle, onClose, onOpenChat }: {
  hostKey: string; id: string; reason?: string; subtitle?: string;
  onClose: () => void; onOpenChat?: () => void;
}) {
  const done = useRef(onClose);
  done.current = onClose;
  const { scheme } = useTheme();
  return createPortal(
    <div className="dv-root" data-theme={scheme}>
      <Modal width={980} onClose={onClose}>
        <ModalHead title={t(HO_TITLE[reasonOf(reason)])} subtitle={subtitle} onClose={onClose} />
        <div style={{ padding: '14px 20px 18px', overflowY: 'auto' }}>
          <HandoverView hostKey={hostKey} id={id} reason={reason} full onOpenChat={onOpenChat}
            onEnd={() => setTimeout(() => done.current(), 1400)} />
        </div>
      </Modal>
    </div>,
    document.body,
  );
}

/** The one line a closed handover collapses to. */
function closedLine(reason: HandoverReason, state: string): { key: Key; ok: boolean } {
  if (state === 'done') return { key: reason === 'login' ? 'hoSignedIn' : reason === 'code' ? 'hoCodeIn' : 'hoSolved', ok: true };
  if (state === 'timeout') return { key: 'hoTimedOut', ok: false };
  if (state === 'dropped') return { key: 'hoDropped', ok: false };
  return { key: 'hoGaveUp', ok: false };
}

/** The card in the chat, where the agent asked: the page while it waits, one
 *  line once it is over. */
export function HandoverCard({ hostKey, item }: { hostKey: string; item: Extract<Item, { kind: 'handover' }> }) {
  const [over, setOver] = useState<string | null>(null);
  const [full, setFull] = useState(false);
  const reason = reasonOf(item.reason);
  const place = where(item.url);
  const done = item.closed ?? over;
  const ended = (state: string) => setOver(state === 'solved' ? 'done' : state === 'timeout' ? 'timeout' : 'cancelled');

  if (done) {
    const line = closedLine(reason, done);
    return (
      <div data-handover-closed={done} style={{
        marginRight: 32, display: 'flex', alignItems: 'center', gap: 8, padding: '8px 12px',
        borderRadius: R.card, border: `1px solid ${C.border}`, background: C.surface,
      }}>
        <Icon path={line.ok ? P.check : P.x} size={14} color={line.ok ? C.ok : C.faint} />
        <span style={{ fontSize: 13, fontWeight: 600, color: line.ok ? C.ok : C.mute }}>{t(line.key)}</span>
        <span style={{ ...mono, fontSize: 11, color: C.faint, marginLeft: 'auto', overflow: 'hidden',
                       textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{place}</span>
      </div>
    );
  }

  return (
    <div data-handover-card={item.handoverId} style={{
      marginRight: 32, borderRadius: R.card, background: C.surface, border: `1px solid ${C.accentRing}`,
      padding: 12, display: 'flex', flexDirection: 'column', gap: 10,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
        <Icon path={ICON[reason]} size={14} color={C.accent} />
        <span style={{ fontSize: 13, fontWeight: 600, color: C.accent }}>{t(HO_TITLE[reason])}</span>
        <span style={{ ...mono, fontSize: 12, color: C.mute, marginLeft: 'auto', overflow: 'hidden',
                       textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{place}</span>
      </div>
      {/* One view at a time asks for frames: the larger one takes over. */}
      {full ? (
        <HandoverSheet hostKey={hostKey} id={item.handoverId} reason={reason} subtitle={place}
          onClose={() => setFull(false)} />
      ) : (
        <HandoverView hostKey={hostKey} id={item.handoverId} reason={reason} onEnd={ended}
          onExpand={() => setFull(true)} />
      )}
    </div>
  );
}
