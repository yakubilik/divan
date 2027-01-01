import React, { useCallback, useState } from 'react';
import { ActivityIndicator, Image, KeyboardAvoidingView, Platform, Pressable, TextInput, View,
         useWindowDimensions } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useStore, useT } from '../src/store';
import { useColors } from '../src/theme';
import { errText, type Key } from '../src/i18n';
import { Icon, Text } from '../src/components/ui';
import { HIDDEN } from '../src/components/handover';
import { useHandover } from '../src/use-handover';

/** A handover full screen: the captcha box alone, or a sign-in or code page,
 *  as big as the phone allows — for a picture grid too small to tap in the
 *  chat's card, and for a check the computer's own sign-in hit (no chat), a
 *  login or a code page included: titled for it, a password hidden as typed.
 *
 *  The frames, the touches and the keys are the card's own
 *  (src/use-handover.ts): the daemon (captcha.py) sends the region a few
 *  times a second, a touch here goes back as the same touch at the same spot
 *  of it, and a tap on a field opens the keyboard, whose keys go to the page
 *  as they are pressed.
 *
 *  With the keyboard up the screen is what is left above it: the picture
 *  shrinks to fit, and Paste under it stays in reach. On a sign-in or a code
 *  page the keyboard comes and goes with the page's field, as in a phone's
 *  own browser; a captcha has Keyboard for it.
 *
 *  The bar names the site the page is on now, as each frame says it, so what
 *  is typed here is typed knowing where it goes; never the page's title,
 *  which the page writes.
 *
 *  The screen closes itself when the daemon says it is over; Done and Give up
 *  are for when the page does not say so on its own. */

export default function CaptchaScreen() {
  const params = useLocalSearchParams<{ id: string; reason?: string; rpc?: string }>();
  const { id, rpc } = params;
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const c = useColors();
  const t = useT();
  const conn = useStore((s) => s.conn);
  const win = useWindowDimensions();

  const end = useCallback(() => {
    setTimeout(() => { if (router.canGoBack()) router.back(); }, 1400);
  }, [router]);
  const v = useHandover({
    id, rpc: rpc === 'handover' ? 'handover' : 'captcha', width: win.width, live: conn === 'online',
    onEnd: end, errorText: (e) => errText(e?.code, e?.message),
  });
  const frame = v.frame;
  const ended = v.ended;
  // What it is for: as the card or the push said, else as the daemon's frame
  // says (a push from a daemon that did not name it).
  const reason = params.reason || frame?.reason;
  const page = reason === 'login' || reason === 'code';
  const secret = reason === 'login' && !!frame?.focus?.secret;
  const title: Key = reason === 'login' ? 'hoLoginTitle' : reason === 'code' ? 'hoCodeTitle' : 'capTitle';

  // The picture as large as the room between the bar and the keys allows, at
  // the region's own shape; the room is less while the keyboard is up.
  const [room, setRoom] = useState<{ w: number; h: number } | null>(null);
  const maxW = (room?.w ?? win.width) - 16;
  const maxH = (room?.h ?? win.height - insets.top - insets.bottom - 240) - 8;
  let dw = maxW;
  let dh = frame ? (maxW * frame.h) / frame.w : 0;
  if (frame && dh > maxH) { dh = maxH; dw = (maxH * frame.w) / frame.h; }

  const keyChip = (label: string, onPress: () => void) => (
    <Pressable key={label} onPress={onPress}
      style={({ pressed }) => [{ paddingHorizontal: 12, height: 32, borderRadius: 16, justifyContent: 'center', backgroundColor: '#2c2c2e' },
                               pressed && { opacity: 0.5 }]}>
      <Text style={{ color: '#fff', fontSize: 13, fontWeight: '600' }}>{label}</Text>
    </Pressable>
  );

  return (
    // Its bottom padding is the keyboard's (KeyboardAvoidingView sets it), so
    // the home indicator's room is kept under the keys instead.
    <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      style={{ flex: 1, backgroundColor: '#000', paddingTop: insets.top }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', paddingHorizontal: 10, height: 48 }}>
        <Pressable onPress={() => router.back()} hitSlop={10}
          style={{ width: 34, height: 34, borderRadius: 17, alignItems: 'center', justifyContent: 'center' }}>
          <Icon name="chevron_left" size={24} color="#fff" />
        </Pressable>
        <View style={{ flex: 1, marginLeft: 6 }}>
          <Text numberOfLines={1} style={{ color: '#fff', fontSize: 16, fontWeight: '600' }}>{t(title)}</Text>
          {frame?.host !== undefined && (
            <Text mono numberOfLines={1} ellipsizeMode="head" style={{ color: '#bbb', fontSize: 12 }}>{frame.host || t('cUnknown')}</Text>
          )}
        </View>
        {!ended && (
          <Pressable disabled={v.finishing} onPress={() => v.finish(true)} hitSlop={10}
            style={[{ paddingHorizontal: 10 }, v.finishing && { opacity: 0.5 }]}>
            <Text style={{ color: '#bbb', fontSize: 14 }}>{t('capGiveUp')}</Text>
          </Pressable>
        )}
        {!ended && (
          <Pressable disabled={v.finishing} onPress={() => v.finish(false)} hitSlop={10}
            style={[{ paddingHorizontal: 14, height: 32, borderRadius: 16, justifyContent: 'center', backgroundColor: c.accent },
                    v.finishing && { opacity: 0.5 }]}>
            <Text style={{ color: '#fff', fontSize: 14, fontWeight: '600' }}>{t('capDone')}</Text>
          </Pressable>
        )}
      </View>

      <View onLayout={(e) => setRoom({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}
        style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}>
        {ended ? (
          <Text style={{ color: '#fff', fontSize: 16 }}>{ended === 'solved' ? t('capSolved') : t('capClosed')}</Text>
        ) : frame ? (
          <View onLayout={v.onLayout} {...v.panHandlers}
            style={{ width: dw, height: dh, borderRadius: 6, overflow: 'hidden' }}>
            <Image source={{ uri: frame.uri }} fadeDuration={0} resizeMode="stretch"
              style={{ width: dw, height: dh }} />
            {!!frame.focus && (
              <View pointerEvents="none" style={{ position: 'absolute', left: frame.focus.x * dw - 3, top: frame.focus.y * dh - 3,
                width: frame.focus.w * dw + 6, height: frame.focus.h * dh + 6, borderRadius: 6, borderWidth: 2, borderColor: c.accent }} />
            )}
            <TextInput key={v.field} {...v.keys} secureTextEntry={secret} accessibilityLabel={t('hoKeyboard')}
              textContentType={reason === 'code' ? 'oneTimeCode' : secret ? 'password' : reason === 'login' ? 'username' : 'none'}
              autoComplete={reason === 'code' ? 'one-time-code' : secret ? 'current-password' : 'off'}
              pointerEvents="none" style={HIDDEN} />
          </View>
        ) : (
          <View style={{ alignItems: 'center', gap: 10 }}>
            <ActivityIndicator color="#fff" />
            <Text style={{ color: '#bbb', fontSize: 13 }}>{t('capWaiting')}</Text>
          </View>
        )}
      </View>

      {!ended && (
        <View style={{ paddingHorizontal: 12, paddingBottom: 8 + insets.bottom, gap: 8 }}>
          {!!v.error && <Text style={{ color: '#f88', fontSize: 12 }}>{v.error}</Text>}
          <View style={{ flexDirection: 'row', gap: 8, justifyContent: 'center' }}>
            {!page && keyChip(t('hoKeyboard'), v.type)}
            {keyChip(t('hoPaste'), v.paste)}
          </View>
        </View>
      )}
    </KeyboardAvoidingView>
  );
}
