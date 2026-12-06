import React, { useEffect, useRef, useState } from 'react';
import { Image, Pressable, View, type LayoutChangeEvent } from 'react-native';
import { useIsFocused } from '@react-navigation/native';
import { useStore, useT } from '../store';
import { errText, type Key } from '../i18n';
import { em, useColors } from '../theme';
import { useHandover } from '../use-handover';
import { Icon, Spinner, Text, TextInput } from './ui';

/** A handover in the chat: an agent's browser stopped at a captcha, a site's
 *  sign-in page or a page asking for a code, and the person does that part by
 *  hand, here, where the agent asked (daemon captcha.py, `divan handover`).
 *
 *  Drawn from the chat's `handover.open` / `handover.closed` events
 *  (store.ts `buildTimeline`), so it sits in the thread and comes back after a
 *  reconnect. While open it is the page, live: a tap or a drag on the picture
 *  goes to the page, the field under it types into the page. Once over it is
 *  one line saying how it ended.
 *
 *  While a finger is on the picture the chat must not scroll, or a slider
 *  dragged sideways turns into a scroll: `onHold` tells the list. A card that
 *  closes, or leaves the list, with the finger still on it lets go of the
 *  list itself: the picture the finger was on is gone, and its lift with it. */

export type HandoverReason = 'captcha' | 'login' | 'code';

const TITLE: Record<HandoverReason, Key> = { captcha: 'hoCaptcha', login: 'hoLogin', code: 'hoCode' };
const ICON: Record<HandoverReason, string> = { captcha: 'shield', login: 'key', code: 'lock' };
const HINT: Record<HandoverReason, Key> = { captcha: 'capHint', login: 'hoLoginHint', code: 'hoCodeHint' };

/** The one line a closed handover collapses to. */
export function closedLine(reason: string | undefined, state: string): { key: Key; ok: boolean } {
  if (state === 'done') {
    return { key: reason === 'login' ? 'hoSignedIn' : reason === 'code' ? 'hoCodeIn' : 'hoSolved', ok: true };
  }
  if (state === 'timeout') return { key: 'hoTimedOut', ok: false };
  if (state === 'dropped') return { key: 'hoDropped', ok: false };
  return { key: 'hoGaveUp', ok: false };
}

/** Where the page is, said short: its host, else its title. */
function where(url?: string, title?: string): string {
  const m = /^[a-z]+:\/\/([^/:?#]+)/i.exec(url ?? '');
  return m?.[1] ?? (title ?? '');
}

export function HandoverCard({ id, reason: raw, url, title, closed, onHold, onExpand }: {
  id: string; reason?: string; url?: string; title?: string;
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
  const [text, setText] = useState('');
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

  if (done) {
    const line = closedLine(reason, done);
    return (
      <View accessibilityLabel={T(line.key)}
        style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 8, paddingHorizontal: 12,
                 borderRadius: 12, borderWidth: 1, borderColor: c.line, backgroundColor: c.card }}>
        <Icon name={line.ok ? 'check_circle' : 'block'} size={16} color={line.ok ? c.ok : c.faint} />
        <Text style={{ fontSize: 13, fontWeight: '600', color: line.ok ? c.ok : c.muted }}>{T(line.key)}</Text>
        <View style={{ flex: 1 }} />
        <Text mono numberOfLines={1} style={{ fontSize: 11, color: c.faint, flexShrink: 1 }}>{where(url, title)}</Text>
      </View>
    );
  }

  const f = v.frame;
  const shownW = width;
  const shownH = f ? Math.min(460, (shownW * f.h) / Math.max(1, f.w)) : 160;
  const secret = reason === 'login' && !!f?.focus?.secret;
  const typeKey: Key = reason === 'code' ? 'hoCodeField' : secret ? 'hoPassword' : 'capType';
  const key = (k: 'Tab' | 'Enter' | 'Backspace') => v.send([{ type: 'key', key: k }]);
  const sendText = () => {
    if (!text) return;
    v.send([{ type: 'text', text }]);
    setText('');
  };
  const chip = (label: string, onPress: () => void, strong = false) => (
    <Pressable key={label} onPress={onPress} accessibilityLabel={label}
      style={({ pressed }) => [{ paddingHorizontal: 12, height: 32, borderRadius: 16, justifyContent: 'center',
                                 borderWidth: strong ? 0 : 1, borderColor: c.lineStrong,
                                 backgroundColor: strong ? c.accent : 'transparent' }, pressed && { opacity: 0.6 }]}>
      <Text style={{ fontSize: 13, fontWeight: '600', color: strong ? '#FFFFFF' : c.ink }}>{label}</Text>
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
        <Text mono numberOfLines={1} style={{ fontSize: 11, color: c.muted, flexShrink: 1 }}>{where(url, title)}</Text>
      </View>

      <View onLayout={(e: LayoutChangeEvent) => setWidth(Math.round(e.nativeEvent.layout.width))}
        style={{ borderRadius: 8, overflow: 'hidden', backgroundColor: '#000', minHeight: 120 }}>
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
          </View>
        ) : (
          <View style={{ height: 160, alignItems: 'center', justifyContent: 'center', gap: 8 }}>
            <Spinner size={16} />
            <Text style={{ fontSize: 12, color: '#BBBBBB' }}>{T('capWaiting')}</Text>
          </View>
        )}
      </View>

      {!!v.error && <Text style={{ fontSize: 12, color: c.danger }}>{v.error}</Text>}
      <Text style={{ fontSize: 12, color: c.muted }}>{T(HINT[reason])}</Text>

      <View style={{ flexDirection: 'row', gap: 8, alignItems: 'center' }}>
        <TextInput value={text} onChangeText={setText} placeholder={T(typeKey)} accessibilityLabel={T(typeKey)}
          autoCapitalize="none" autoCorrect={false} spellCheck={false} maxLength={1024}
          secureTextEntry={secret}
          textContentType={reason === 'code' ? 'oneTimeCode' : secret ? 'password' : reason === 'login' ? 'username' : 'none'}
          autoComplete={reason === 'code' ? 'one-time-code' : secret ? 'current-password' : 'off'}
          onSubmitEditing={sendText} returnKeyType="send"
          style={{ flex: 1, height: 40, borderRadius: 10, paddingHorizontal: 12, backgroundColor: c.fill, color: c.ink }} />
        {chip(T('capSend'), sendText, true)}
      </View>

      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {reason !== 'captcha' && chip(T('hoTab'), () => key('Tab'))}
        {chip(T('hoEnter'), () => key('Enter'))}
        {chip(T('hoErase'), () => key('Backspace'))}
        {!!onExpand && chip(T('hoExpand'), onExpand)}
      </View>

      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Pressable onPress={() => v.finish(true)} accessibilityLabel={T('capGiveUp')}
          style={({ pressed }) => [{ flex: 1, alignItems: 'center', padding: 10, borderRadius: 10, borderWidth: 1, borderColor: c.lineStrong }, pressed && { backgroundColor: c.fill }]}>
          <Text style={{ fontSize: 14, fontWeight: '600' }}>{T('capGiveUp')}</Text>
        </Pressable>
        <Pressable onPress={() => v.finish(false)} accessibilityLabel={T('capDone')}
          style={({ pressed }) => [{ flex: 1, alignItems: 'center', padding: 10, borderRadius: 10, backgroundColor: c.accent }, pressed && { opacity: 0.8 }]}>
          <Text style={{ fontSize: 14, fontWeight: '600', color: '#FFFFFF' }}>{T('capDone')}</Text>
        </Pressable>
      </View>
    </View>
  );
}
