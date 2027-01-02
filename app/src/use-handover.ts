import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { PanResponder, PixelRatio, type GestureResponderEvent, type LayoutChangeEvent,
         type TextInput, type TextInputProps } from 'react-native';
import * as Clipboard from 'expo-clipboard';
import * as Haptics from 'expo-haptics';
import { client } from './ws';
import { capPoints, inputQueue, keyboardAfter, swipeToScroll, typedActions, type CapPoint } from './captcha';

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
 *  writes handover events has one), `captcha` for the older full screen.
 *
 *  Typing is live: the keyboard types into a field nobody sees (`keys`, drawn
 *  by the view), and each key goes to the page as it is pressed, Backspace and
 *  Enter included, with no box and no Send in between (captcha.ts
 *  `typedActions`). On a sign-in or a code page the keyboard follows the page
 *  after a tap or an Enter, as in a phone's own browser: up once a frame
 *  shows a field with the focus, away when none has it. On a captcha, where
 *  most taps are on pictures, `type()` brings it up, and puts it away. */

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
  /** The host of the page as it is now, with every picture of it: "" when its
   *  address has none, absent from a daemon that does not say. */
  host?: string;
}

/** Where a page is, said short: the host of its address, a `blob:` page's
 *  being the one it was made on; "" when the address has none. The daemon
 *  reads the page that is open now the same way (captcha.py `site`). */
export function pageHost(url: string | null | undefined): string {
  try {
    let u = new URL(url ?? '');
    if (u.protocol === 'blob:') u = new URL(u.pathname);
    if ((u.protocol === 'https:' || u.protocol === 'http:') && u.hostname) return u.hostname;
  } catch { /* not an address */ }
  return '';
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
  finishing: boolean;
  /** Spread on a hidden TextInput inside the view: what the keyboard types. */
  keys: TextInputProps & { ref: RefObject<TextInput | null> };
  /** The hidden TextInput's key: a new field each time the page's field
   *  turns into a password field or out of one. */
  field: string;
  /** Opens the keyboard, or puts it away when it is up. */
  type: () => void;
  /** Types what is on the clipboard: a hidden field has no menu to paste from. */
  paste: () => void;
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
  const keysRef = useRef<TextInput | null>(null);
  // A tap or an Enter on a sign-in or a code page, waiting for a frame to
  // say what the page made of it.
  const asked = useRef<{ frame: number; at: number } | null>(null);
  const openRef = useRef(() => {});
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
    let viewer = viewerKey();
    const loop = async () => {
      while (!gone && !endedRef.current) {
        try {
          const r = await client.call<any>(`${rpc}.frame`, { id, width: px, viewer });
          if (gone) return;
          if (r?.state && r.state !== 'open') { end(r.state); return; }
          setError(null);
          if (r?.jpeg) {
            const prevHost = frameRef.current?.host;
            const moved = prevHost !== undefined && typeof r.host === 'string' && r.host !== prevHost;
            const f: HandoverFrame = { uri: `data:image/jpeg;base64,${r.jpeg}`, w: r.w, h: r.h, frame: r.frame,
                                       focus: r.focus ?? null, ...(r.reason ? { reason: String(r.reason) } : {}),
                                       ...(typeof r.host === 'string' ? { host: r.host } : {}) };
            frameRef.current = f;
            setFrame(f);
            if (moved) {
              asked.current = null;
              typed.current = '';
              keysRef.current?.clear();
              keysRef.current?.blur();
            } else {
              // The keyboard follows the page after a tap or an Enter.
              const next = asked.current && keyboardAfter(asked.current, f, Date.now());
              if (next) asked.current = null;
              if (next === 'open' && !keysRef.current?.isFocused()) openRef.current();
              if (next === 'close') keysRef.current?.blur();
            }
          }
        } catch (e: any) {
          if (gone) return;
          if (e?.code === 'no_captcha') { end('gone'); return; }
          viewer = viewerKey();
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

  const queue = useMemo(() => inputQueue(
    async (batch, frame) => {
      let i = 0;
      while (i < batch.length) {
        const host = batch[i]._host;
        let j = i + 1;
        while (j < batch.length && batch[j]._host === host) j++;
        const actions = batch.slice(i, j).map(({ _host, ...a }) => a);
        await client.call(`${rpc}.input`, { id, actions, frame, ...(host !== undefined ? { host } : {}) });
        i = j;
      }
    },
    (e: any) => setError(errorText.current(e))), [id, rpc]);
  const send = useCallback((actions: any[]) => {
    const shown = frameRef.current;
    if (!shown) return;
    queue(actions.map((a) => ({ ...a, _host: shown.host })), shown.frame);
  }, [queue]);

  // Over once the computer has it: a call that failed is said on the view and
  // leaves Done and Give up ready to press again.
  const [finishing, setFinishing] = useState(false);
  const finishRef = useRef(false);
  const finish = useCallback((cancel: boolean) => {
    if (finishRef.current || endedRef.current) return;
    finishRef.current = true;
    setFinishing(true);
    setError(null);
    void (async () => {
      try {
        await client.call(`${rpc}.finish`, { id, cancel });
      } catch (e: any) {
        if (e?.code !== 'no_captcha') {
          setError(errorText.current(e));
          finishRef.current = false;
          setFinishing(false);
          return;
        }
      }
      end(cancel ? 'cancelled' : 'solved');
    })();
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

  // What the hidden field holds: the keys typed since the field on the page
  // was tapped, so the next change can be told apart from them. Emptied with
  // the field, on every tap, on Enter and whenever it gains the focus (iOS
  // empties a password field that is typed into again after a pause, and
  // that must not read as Backspaces).
  const typed = useRef('');
  const clearKeys = useCallback(() => { typed.current = ''; keysRef.current?.clear(); }, []);
  const open = useCallback(() => { clearKeys(); keysRef.current?.focus(); }, [clearKeys]);
  openRef.current = open;
  const type = useCallback(() => {
    if (keysRef.current?.isFocused()) keysRef.current.blur();
    else open();
  }, [open]);
  // A password field on the page is typed through a password field here, and
  // iOS empties one that has just become so at its next key: letters still
  // on their way as that happened would reach the page twice. So it is a new
  // field each time the page's turns into a password field or out of one
  // (`field`, the TextInput's key), with the keyboard kept up if it was.
  const field = frame?.focus?.secret ? 'secret' : 'plain';
  const shownField = useRef(field);
  const refocus = useRef(false);
  if (shownField.current !== field) {
    shownField.current = field;
    refocus.current = !!keysRef.current?.isFocused();
  }
  useEffect(() => {
    typed.current = '';
    if (refocus.current) { refocus.current = false; keysRef.current?.focus(); }
  }, [field]);
  const keys = useMemo(() => ({
    ref: keysRef,
    onFocus: clearKeys,
    onChangeText: (v: string) => {
      const acts = typedActions(typed.current, v);
      typed.current = v;
      sendRef.current(acts);
    },
    // A Backspace with nothing typed yet changes no text, so it is only seen
    // here: it deletes what was in the page's field before.
    onKeyPress: (e: any) => {
      if (e.nativeEvent.key === 'Backspace' && !typed.current) sendRef.current([{ type: 'key', key: 'Backspace' }]);
    },
    // The keyboard stays up for the next page's field, and goes once a
    // frame shows there is none (`asked`).
    onSubmitEditing: () => {
      sendRef.current([{ type: 'key', key: 'Enter' }]);
      clearKeys();
      asked.current = { frame: frameRef.current?.frame ?? 0, at: Date.now() };
    },
    submitBehavior: 'submit' as const,
    autoCapitalize: 'none' as const, autoCorrect: false, spellCheck: false, caretHidden: true,
  }), [clearKeys]);
  const paste = useCallback(() => {
    Clipboard.getStringAsync().then((text) => sendRef.current(typedActions('', text))).catch(() => {});
  }, []);
  const clearRef = useRef(clearKeys);
  clearRef.current = clearKeys;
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
        let out = b ? capPoints(pts.current, b.w, b.h, TAP_SLOP) : null;
        pts.current = [];
        if (!out) return;
        // Over a sign-in or a code page a swipe scrolls it; over a captcha
        // it stays a drag, for a slider.
        const shown = frameRef.current;
        if (shown?.reason) out = swipeToScroll(out, shown.w, shown.h);
        Haptics.selectionAsync().catch(() => {});
        sendRef.current([out]);
        if (out.type !== 'tap') return;
        // A tap is a new place to type. On a sign-in or a code page (a frame
        // the daemon names a reason for) the keyboard comes up at once on the
        // field that has the focus, else once a frame shows the tap gave one
        // the focus (`asked`). On a captcha most taps are on pictures.
        clearRef.current();
        const f = frameRef.current;
        if (!f?.reason) return;
        const r = f.focus;
        if (r && out.x >= r.x && out.x <= r.x + r.w && out.y >= r.y && out.y <= r.y + r.h) openRef.current();
        else asked.current = { frame: f.frame, at: Date.now() };
      },
      onPanResponderTerminate: () => { pts.current = []; },
    });
  }

  return { frame, ended, error, panHandlers: pan.current.panHandlers, onLayout, send, finish, finishing, keys, field, type, paste };
}
