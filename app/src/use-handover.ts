import { useCallback, useEffect, useRef, useState } from 'react';
import { PanResponder, PixelRatio, type GestureResponderEvent, type LayoutChangeEvent } from 'react-native';
import * as Haptics from 'expo-haptics';
import { client } from './ws';
import { capPoints, type CapPoint } from './captcha';

/** The live half of a handover (daemon captcha.py, docs/PROTOCOL.md
 *  *Handovers*), shared by the card in the chat (components/handover.tsx)
 *  and the full screen (app/captcha.tsx).
 *
 *  Frames are asked for one at a time: the next when the last has arrived, so
 *  a slow link runs at fewer frames rather than further behind. A finger on
 *  the picture goes back as the same touch at the same spot of the region the
 *  frame showed — a tap is a click, a drag keeps its own timing, because a
 *  slider puzzle reads how the hand moved and not only where it ended.
 *
 *  Each time a view starts asking it names itself with a new `viewer` key.
 *  The daemon skips a picture the asker already has, and a view that has just
 *  appeared — Full screen over the card, the card after the chat is opened
 *  again or a push is tapped, the card back from Full screen — has none, even
 *  on a phone that was sent that very picture a moment ago.
 *
 *  `rpc` is the request family: `handover` for a card (only a daemon that
 *  writes handover events has one), `captcha` for the older full screen. */

const TAP_SLOP = 8;

/** A name for one view's run of asking, new every time it starts. */
export function viewerKey(): string {
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
}

export interface HandoverFrame {
  uri: string; w: number; h: number; frame: number;
  /** What the page is for, as the daemon says (login, code; absent for a
   *  captcha). */
  reason?: string;
  /** For a login or a code: the field with the focus, 0..1 across the frame,
   *  and whether it is a password field. Never what is in it. */
  focus?: { x: number; y: number; w: number; h: number; secret: boolean } | null;
}

export interface HandoverView {
  frame: HandoverFrame | null;
  /** How it ended, as far as this screen knows: the daemon's state. */
  ended: string | null;
  error: string | null;
  /** Spread on the view the picture is drawn in, with `onLayout`. Whatever
   *  is drawn over the picture inside it takes no touches of its own. */
  panHandlers: any;
  onLayout: (e: LayoutChangeEvent) => void;
  send: (actions: any[]) => void;
  finish: (cancel: boolean) => void;
}

export function useHandover(o: {
  id: string | undefined;
  rpc?: 'handover' | 'captcha';
  /** Whether frames are asked for now: online, on screen, still open. */
  live: boolean;
  /** Layout width the picture is drawn at, in points. */
  width: number;
  onEnd?: (state: string) => void;
  errorText: (e: any) => string;
}): HandoverView {
  const { id, live, width } = o;
  const rpc = o.rpc ?? 'captcha';
  const [frame, setFrame] = useState<HandoverFrame | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const endedRef = useRef(false);
  const frameRef = useRef<HandoverFrame | null>(null);
  const boxRef = useRef<{ w: number; h: number } | null>(null);
  const onEnd = useRef(o.onEnd);
  onEnd.current = o.onEnd;
  const errorText = useRef(o.errorText);
  errorText.current = o.errorText;

  const end = useCallback((state: string) => {
    if (endedRef.current) return;
    endedRef.current = true;
    setEnded(state);
    if (state === 'solved') Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => {});
    onEnd.current?.(state);
  }, []);

  useEffect(() => {
    if (!live || !id || endedRef.current) return;
    let gone = false;
    const px = Math.min(1100, PixelRatio.getPixelSizeForLayoutSize(Math.max(200, width)));
    const viewer = viewerKey();
    const loop = async () => {
      while (!gone && !endedRef.current) {
        try {
          const r = await client.call<any>(`${rpc}.frame`, { id, width: px, viewer });
          if (gone) return;
          if (r?.state && r.state !== 'open') { end(r.state); return; }
          if (r?.jpeg) {
            const f: HandoverFrame = { uri: `data:image/jpeg;base64,${r.jpeg}`, w: r.w, h: r.h, frame: r.frame,
                                       focus: r.focus ?? null, ...(r.reason ? { reason: String(r.reason) } : {}) };
            frameRef.current = f;
            setFrame(f);
            setError(null);
          }
        } catch (e: any) {
          if (gone) return;
          if (e?.code === 'no_captcha') { end('gone'); return; }
          setError(errorText.current(e));
          await new Promise((res) => setTimeout(res, 1000));
        }
        await new Promise((res) => setTimeout(res, 120));
      }
    };
    void loop();
    return () => { gone = true; };
  }, [live, id, rpc, width, end]);

  // The daemon says when it is over, on every phone; the older event is the
  // one both kinds of daemon send.
  useEffect(() => client.on((ev) => {
    if (ev.event === 'captcha' && ev.data?.id === id && ev.data?.what === 'closed') end(ev.data.state);
  }), [id, end]);

  const send = useCallback((actions: any[]) => {
    client.call(`${rpc}.input`, { id, actions, frame: frameRef.current?.frame })
      .catch((e: any) => setError(errorText.current(e)));
  }, [id, rpc]);

  const finish = useCallback((cancel: boolean) => {
    client.call(`${rpc}.finish`, { id, cancel }).catch(() => {});
    end(cancel ? 'cancelled' : 'solved');
  }, [id, rpc, end]);

  // How big the picture is drawn, to turn a finger into 0..1 across it. The
  // finger is read where it is on the picture itself (locationX/Y), not on
  // the screen: the chat around a card scrolls, the picture does not.
  const onLayout = useCallback((e: LayoutChangeEvent) => {
    const { width: w, height: h } = e.nativeEvent.layout;
    boxRef.current = { w, h };
  }, []);

  const sendRef = useRef(send);
  sendRef.current = send;
  const pts = useRef<CapPoint[]>([]);
  const pan = useRef<any>(null);
  if (!pan.current) {
    const at = (e: GestureResponderEvent): CapPoint | null => {
      const b = boxRef.current;
      if (!b || !b.w || !b.h) return null;
      return [e.nativeEvent.locationX / b.w, e.nativeEvent.locationY / b.h, Date.now()];
    };
    pan.current = PanResponder.create({
      onStartShouldSetPanResponder: () => true,
      onStartShouldSetPanResponderCapture: () => true,
      onMoveShouldSetPanResponder: () => true,
      onMoveShouldSetPanResponderCapture: () => true,
      // A list around the picture never takes the finger away mid-drag.
      onPanResponderTerminationRequest: () => false,
      onShouldBlockNativeResponder: () => true,
      onPanResponderGrant: (e) => {
        const p = at(e);
        pts.current = p ? [p] : [];
      },
      onPanResponderMove: (e) => { const p = at(e); if (p) pts.current.push(p); },
      onPanResponderRelease: (e) => {
        const p = at(e);
        if (p) pts.current.push(p);
        const b = boxRef.current;
        const out = b ? capPoints(pts.current, b.w, b.h, TAP_SLOP) : null;
        pts.current = [];
        if (!out) return;
        Haptics.selectionAsync().catch(() => {});
        sendRef.current([out]);
      },
      onPanResponderTerminate: () => { pts.current = []; },
    });
  }

  return { frame, ended, error, panHandlers: pan.current.panHandlers, onLayout, send, finish };
}
