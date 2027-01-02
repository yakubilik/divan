import React, { useEffect, useRef, useState } from 'react';
import { Image, Pressable, TextInput, View, type LayoutChangeEvent } from 'react-native';
import { useIsFocused } from '@react-navigation/native';
import { useStore, useT } from '../store';
import { errText, type Key } from '../i18n';
import { em, useColors } from '../theme';
import { pageHost, useHandover } from '../use-handover';
import { Icon, Spinner, Text } from './ui';

/** A handover in the chat: an agent's browser stopped at a captcha, a site's
 *  sign-in page or a page asking for a code, and the person does that part by
 *  hand, here, where the agent asked (daemon captcha.py, `divan handover`).
 *
 *  Drawn from the chat's `handover.open` / `handover.closed` events
 *  (timeline.ts `buildTimeline`), so it sits in the thread and comes back after a
 *  reconnect. While open it is the page, live: a tap or a drag on the picture
 *  goes to the page, and a tap on a field opens the keyboard, whose keys go
 *  to that field as they are pressed (use-handover.ts `keys`), as on a page
 *  of one's own: the next field is a tap on it. Once over it is one line
 *  saying how it ended.
 *
 *  While a finger is on the picture the chat must not scroll, or a slider
 *  dragged sideways turns into a scroll: `onHold` tells the list. A card that
 *  closes, or leaves the list, with the finger still on it lets go of the
 *  list itself: the picture the finger was on is gone, and its lift with it. */

export type HandoverReason = 'captcha' | 'login' | 'code';

const TITLE: Record<HandoverReason, Key> = { captcha: 'hoCaptcha', login: 'hoLogin', code: 'hoCode' };
const ICON: Record<HandoverReason, string> = { captcha: 'shield', login: 'key', code: 'lock' };

/** The field the keyboard types into: there, focusable, never seen. */
export const HIDDEN = { position: 'absolute', left: 0, top: 0, width: 1, height: 1, opacity: 0 } as const;

/** The one line a closed handover collapses to. */
export function closedLine(reason: string | undefined, state: string): { key: Key; ok: boolean } {
  if (state === 'done') {
    return { key: reason === 'login' ? 'hoSignedIn' : reason === 'code' ? 'hoCodeIn' : 'hoSolved', ok: true };
  }
  if (state === 'timeout') return { key: 'hoTimedOut', ok: false };
  if (state === 'dropped') return { key: 'hoDropped', ok: false };
  return { key: 'hoGaveUp', ok: false };
}

export function HandoverCard({ id, reason: raw, url, closed, onHold, onExpand }: {
  id: string; reason?: string; url?: string;
  /** The page's title, which is not shown: the page writes it, and where the
   *  page is is said by its address alone. */
  title?: string;
  /** How it ended (`handover.closed`), or null while it waits. */
  closed: string | null;
  /** A finger went down on the picture (true) or came off it (false). */
  onHold?: (held: boolean) => void;
  /** The full screen, for a big picture grid. */
  onExpand?: () => void;
}) {
  const T = useT();
  const c = useColors();
  const reason: HandoverReason = raw === 'login' || raw === 'code' ? raw : 'captcha';
  const conn = useStore((s) => s.conn);
  // Not while the chat is under the full screen: that one is asking for frames.
  const focused = useIsFocused();
  const [width, setWidth] = useState(0);
  const [over, setOver] = useState<string | null>(null);
  const done = closed ?? over;
  const holding = useRef(false);
  const onHoldRef = useRef(onHold);
  onHoldRef.current = onHold;
  const hold = (held: boolean) => {
    if (holding.current === held) return;
    holding.current = held;
    onHoldRef.current?.(held);
  };
  useEffect(() => { if (done) hold(false); }, [done]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => hold(false), []); // eslint-disable-line react-hooks/exhaustive-deps
  const v = useHandover({
    id, rpc: 'handover', width,
    live: !done && conn === 'online' && focused && width > 0,
    onEnd: (state) => setOver(state === 'solved' ? 'done' : state === 'timeout' ? 'timeout' : 'cancelled'),
    errorText: (e) => errText(e?.code, e?.message),
  });

  // Where the page is now, as the last picture of it said; the address it was
  // opened at before the first one, or from a daemon that does not say.
  const place = (v.frame?.host ?? pageHost(url)) || T('cUnknown');

  if (done) {
    const line = closedLine(reason, done);
    return (
      <View accessibilityLabel={T(line.key)}
        style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 8, paddingHorizontal: 12,
                 borderRadius: 12, borderWidth: 1, borderColor: c.line, backgroundColor: c.card }}>
        <Icon name={line.ok ? 'check_circle' : 'block'} size={16} color={line.ok ? c.ok : c.faint} />
        <Text style={{ fontSize: 13, fontWeight: '600', color: line.ok ? c.ok : c.muted }}>{T(line.key)}</Text>
        <View style={{ flex: 1 }} />
        <Text mono numberOfLines={1} ellipsizeMode="head" style={{ fontSize: 11, color: c.faint, flexShrink: 1 }}>{place}</Text>
      </View>
    );
  }

  const f = v.frame;
  // The page at its own shape, short enough to leave the buttons on screen.
  let shownW = width;
  let shownH = f ? (width * f.h) / Math.max(1, f.w) : 160;
  if (f && shownH > 460) { shownH = 460; shownW = (460 * f.w) / f.h; }
  const secret = reason === 'login' && !!f?.focus?.secret;
  const chip = (label: string, onPress: () => void) => (
    <Pressable key={label} onPress={onPress} accessibilityLabel={label}
      style={({ pressed }) => [{ paddingHorizontal: 12, height: 32, borderRadius: 16, justifyContent: 'center',
                                 borderWidth: 1, borderColor: c.lineStrong }, pressed && { opacity: 0.6 }]}>
      <Text style={{ fontSize: 13, fontWeight: '600', color: c.ink }}>{label}</Text>
    </Pressable>
  );

  return (
    <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong, borderRadius: 14, padding: 12, gap: 10,
                   boxShadow: c.shadow.raised }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
        <Icon name={ICON[reason]} size={15} color={c.accentText} />
        <Text mono style={{ fontSize: 11, fontWeight: '600', letterSpacing: em(11, 0.08), color: c.accentText }}>
          {T(TITLE[reason]).toUpperCase()}
        </Text>
        <View style={{ flex: 1 }} />
        <Text mono numberOfLines={1} ellipsizeMode="head" style={{ fontSize: 11, color: c.muted, flexShrink: 1 }}>{place}</Text>
      </View>

      <View onLayout={(e: LayoutChangeEvent) => setWidth(Math.round(e.nativeEvent.layout.width))}
        style={{ borderRadius: 8, overflow: 'hidden', backgroundColor: '#000', minHeight: 120, alignItems: 'center' }}>
        {f ? (
          <View {...v.panHandlers} onLayout={v.onLayout}
            onTouchStart={() => hold(true)} onTouchEnd={() => hold(false)} onTouchCancel={() => hold(false)}
            accessibilityLabel={T(TITLE[reason])}
            style={{ width: shownW, height: shownH }}>
            <Image source={{ uri: f.uri }} fadeDuration={0} resizeMode="stretch" style={{ width: shownW, height: shownH }} />
            {!!f.focus && (
              <View pointerEvents="none" style={{ position: 'absolute', left: f.focus.x * shownW - 3, top: f.focus.y * shownH - 3,
                width: f.focus.w * shownW + 6, height: f.focus.h * shownH + 6, borderRadius: 6, borderWidth: 2, borderColor: c.accent }} />
            )}
            <TextInput key={v.field} {...v.keys} secureTextEntry={secret} accessibilityLabel={T('hoKeyboard')}
              textContentType={reason === 'code' ? 'oneTimeCode' : secret ? 'password' : reason === 'login' ? 'username' : 'none'}
              autoComplete={reason === 'code' ? 'one-time-code' : secret ? 'current-password' : 'off'}
              pointerEvents="none" style={HIDDEN} />
          </View>
        ) : (
          <View style={{ height: 160, alignItems: 'center', justifyContent: 'center', gap: 8 }}>
            <Spinner size={16} />
            <Text style={{ fontSize: 12, color: '#BBBBBB' }}>{T('capWaiting')}</Text>
          </View>
        )}
      </View>

      {!!v.error && <Text style={{ fontSize: 12, color: c.danger }}>{v.error}</Text>}

      {/* No box to type in: the keyboard's own keys go to the page, and it
          comes up for a tap on a page's field by itself. A captcha's taps
          are on pictures, so Keyboard brings it there; a hidden field has no
          menu to paste from. */}
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {reason === 'captcha' && chip(T('hoKeyboard'), v.type)}
        {chip(T('hoPaste'), v.paste)}
        {!!onExpand && chip(T('hoExpand'), onExpand)}
      </View>

      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Pressable disabled={v.finishing} onPress={() => v.finish(true)} accessibilityLabel={T('capGiveUp')}
          style={({ pressed }) => [{ flex: 1, alignItems: 'center', padding: 10, borderRadius: 10, borderWidth: 1, borderColor: c.lineStrong },
                                   v.finishing && { opacity: 0.5 }, pressed && { backgroundColor: c.fill }]}>
          <Text style={{ fontSize: 14, fontWeight: '600' }}>{T('capGiveUp')}</Text>
        </Pressable>
        <Pressable disabled={v.finishing} onPress={() => v.finish(false)} accessibilityLabel={T('capDone')}
          style={({ pressed }) => [{ flex: 1, alignItems: 'center', padding: 10, borderRadius: 10, backgroundColor: c.accent },
                                   v.finishing ? { opacity: 0.5 } : pressed && { opacity: 0.8 }]}>
          <Text style={{ fontSize: 14, fontWeight: '600', color: '#FFFFFF' }}>{T('capDone')}</Text>
        </Pressable>
      </View>
    </View>
  );
}
