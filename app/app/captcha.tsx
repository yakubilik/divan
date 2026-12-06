import React, { useCallback, useState } from 'react';
import { ActivityIndicator, Image, Pressable, View, useWindowDimensions } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useStore, useT } from '../src/store';
import { useColors } from '../src/theme';
import { errText, type Key } from '../src/i18n';
import { Icon, Text, TextInput } from '../src/components/ui';
import { useHandover } from '../src/use-handover';

/** A handover full screen: the captcha box alone, or a sign-in or code page,
 *  as big as the phone allows — for a picture grid too small to tap in the
 *  chat's card, and for a check the computer's own sign-in hit (no chat), a
 *  login or a code page included: titled for it, a password hidden as typed.
 *
 *  The frames and the touches are the card's own (src/use-handover.ts):
 *  the daemon (captcha.py) sends the region a few times a second, and a touch
 *  here goes back as the same touch at the same spot of it.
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
  const [text, setText] = useState('');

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
  const hint: Key = reason === 'login' ? 'hoLoginHint' : reason === 'code' ? 'hoCodeHint' : 'capHint';

  // The picture as large as the screen allows, at the region's own shape.
  const maxW = win.width - 16;
  const maxH = win.height - insets.top - insets.bottom - 240;
  let dw = maxW;
  let dh = frame ? (maxW * frame.h) / frame.w : 0;
  if (frame && dh > maxH) { dh = maxH; dw = (maxH * frame.w) / frame.h; }

  const key = (k: string) => v.send([{ type: 'key', key: k }]);
  const keyChip = (label: string, k: string) => (
    <Pressable key={k} onPress={() => key(k)}
      style={({ pressed }) => [{ paddingHorizontal: 12, height: 32, borderRadius: 16, justifyContent: 'center', backgroundColor: '#2c2c2e' },
                               pressed && { opacity: 0.5 }]}>
      <Text style={{ color: '#fff', fontSize: 13, fontWeight: '600' }}>{label}</Text>
    </Pressable>
  );

  return (
    <View style={{ flex: 1, backgroundColor: '#000', paddingTop: insets.top, paddingBottom: insets.bottom }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', paddingHorizontal: 10, height: 48 }}>
        <Pressable onPress={() => router.back()} hitSlop={10}
          style={{ width: 34, height: 34, borderRadius: 17, alignItems: 'center', justifyContent: 'center' }}>
          <Icon name="chevron_left" size={24} color="#fff" />
        </Pressable>
        <Text style={{ flex: 1, color: '#fff', fontSize: 16, fontWeight: '600', marginLeft: 6 }}>{t(title)}</Text>
        {!ended && (
          <Pressable onPress={() => v.finish(true)} hitSlop={10} style={{ paddingHorizontal: 10 }}>
            <Text style={{ color: '#bbb', fontSize: 14 }}>{t('capGiveUp')}</Text>
          </Pressable>
        )}
        {!ended && (
          <Pressable onPress={() => v.finish(false)} hitSlop={10}
            style={{ paddingHorizontal: 14, height: 32, borderRadius: 16, justifyContent: 'center', backgroundColor: c.accent }}>
            <Text style={{ color: '#fff', fontSize: 14, fontWeight: '600' }}>{t('capDone')}</Text>
          </Pressable>
        )}
      </View>

      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}>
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
          </View>
        ) : (
          <View style={{ alignItems: 'center', gap: 10 }}>
            <ActivityIndicator color="#fff" />
            <Text style={{ color: '#bbb', fontSize: 13 }}>{t('capWaiting')}</Text>
          </View>
        )}
      </View>

      {!ended && (
        <View style={{ paddingHorizontal: 12, paddingBottom: 8, gap: 8 }}>
          {!!v.error && <Text style={{ color: '#f88', fontSize: 12 }}>{v.error}</Text>}
          <Text style={{ color: '#999', fontSize: 12, textAlign: 'center' }}>{t(hint)}</Text>
          <View style={{ flexDirection: 'row', gap: 8, justifyContent: 'center' }}>
            {page && keyChip(t('hoTab'), 'Tab')}
            {keyChip(t('hoEnter'), 'Enter')}
            {keyChip(t('hoErase'), 'Backspace')}
          </View>
          <View style={{ flexDirection: 'row', gap: 8, alignItems: 'center' }}>
            <TextInput value={text} onChangeText={setText} autoCapitalize="none" autoCorrect={false} spellCheck={false}
              placeholder={t(reason === 'code' ? 'hoCodeField' : secret ? 'hoPassword' : 'capType')}
              secureTextEntry={secret} maxLength={1024} placeholderTextColor="#777"
              textContentType={reason === 'code' ? 'oneTimeCode' : secret ? 'password' : reason === 'login' ? 'username' : 'none'}
              style={{ flex: 1, height: 40, borderRadius: 10, paddingHorizontal: 12, color: '#fff', backgroundColor: '#1c1c1e' }} />
            <Pressable disabled={!text} onPress={() => { v.send([{ type: 'text', text }]); setText(''); }}
              style={({ pressed }) => [{ paddingHorizontal: 14, height: 40, borderRadius: 10, justifyContent: 'center',
                                         backgroundColor: '#2c2c2e' }, (pressed || !text) && { opacity: 0.5 }]}>
              <Text style={{ color: '#fff', fontSize: 14, fontWeight: '600' }}>{t('capSend')}</Text>
            </Pressable>
          </View>
        </View>
      )}
    </View>
  );
}
