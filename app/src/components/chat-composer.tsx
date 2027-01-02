/** The chat screen's message box: text draft, attachments, voice notes, live
 *  dictation, `/secret` entry, model/usage controls, and the watched Send
 *  button. Keeping composer state inside its own component keeps typing and
 *  recording from re-rendering the transcript list above it. */
import React, { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { Image as RNImage, Keyboard, Platform, Pressable, StyleSheet, View, type TextInput as RNTextInput } from 'react-native';
import { useLocalSearchParams } from 'expo-router';
import * as ImagePicker from 'expo-image-picker';
import * as DocumentPicker from 'expo-document-picker';
import * as Haptics from 'expo-haptics';
import { useShallow } from 'zustand/react/shallow';
import { fileUrl, useStore, useT, type Attachment } from '../store';
import { type Provider } from '../protocol';
import { useColors, useScheme } from '../theme';
import { LimitsRing } from './limits';
import { LiveWaveform } from './live-waveform';
import { VoiceGlow } from './voice-glow';
import { SendButton } from './send-button';
import { Icon, Spinner, Text, TextInput } from './ui';
import { alert } from './overlay';
import { PlusMenu, type PlusAction } from './plus-menu';
import { SecretSheet } from './secret-sheet';
import { formatSecretMessage, matchSecretPrefix, parseSecretCommand, secretCommandLabel, secretCommands } from '../secret-input';
import { client } from '../ws';
import { PressWatch } from '../press';
import { takeBox } from '../share';
import { useDictation } from '../use-dictation';
import { fmtVoiceTime, useVoiceNote } from '../use-voice-note';

export interface ComposerAsset {
  uri: string;
  fileName?: string | null;
  duration?: number | null;
}

export interface ChatComposerHandle {
  restore: (message: { text: string; attachments: Attachment[] }) => void;
  addAssets: (assets: ComposerAsset[]) => Promise<void>;
}

export interface ChatComposerProps {
  chatId: string;
  online: boolean;
  dot: string;
  busy: boolean;
  bottom: number;
  modelLabel: string;
  effortLabel?: string | null;
  accountId?: string | null;
  provider?: Provider;
  planLabel: string;
  onOpenModelSheet: () => void;
  onLimitsOpenChange: (open: boolean) => void;
  onSpoken: () => void;
}

export const ChatComposer = forwardRef<ChatComposerHandle, ChatComposerProps>(function ChatComposer(
  {
    chatId, online, dot, busy, bottom, modelLabel, effortLabel,
    accountId, provider, planLabel, onOpenModelSheet, onLimitsOpenChange, onSpoken,
  },
  ref,
) {
  const T = useT();
  const c = useColors();
  const scheme = useScheme();
  const { send, interrupt, uploadAttachment } = useStore(useShallow((s) => ({
    send: s.send, interrupt: s.interrupt, uploadAttachment: s.uploadAttachment,
  })));

  const [text, setText] = useState('');
  const [pending, setPending] = useState<Attachment[]>([]);
  const [uploading, setUploading] = useState(0);
  // What the composer holds now. A send that finishes after an upload reads
  // the box here, not in the render that started it.
  const box = useRef({ text, pending });
  box.current = { text, pending };
  // The + menu: where the + is on the screen while its droplets are out
  // (null when they are all back in), and whether they are going out.
  const [plusAt, setPlusAt] = useState<{ x: number; y: number } | null>(null);
  const [plusOpen, setPlusOpen] = useState(false);
  const [secretBox, setSecretBox] = useState<{ label: string; fromSlash: boolean } | null>(null);
  const [boxSize, setBoxSize] = useState({ width: 0, height: 0 });
  const plusRef = useRef<View>(null);
  const screenRef = useRef<View>(null);
  const inputRef = useRef<RNTextInput>(null);

  /** iOS keeps its own copy of the field's text while autocorrect is mid-word,
   *  and a bare `setText('')` loses the race with it — the message goes out but
   *  the native view puts the old string straight back. Clearing the native
   *  field too is what actually empties the composer. */
  function clearComposer() { setText(''); inputRef.current?.clear(); }
  /** A message that did not leave, back in the composer: its words before
   *  whatever was typed since, its files before whatever was added since. */
  function putBack(t: string, atts: Attachment[]) {
    if (t) setText((current) => (current ? `${t}\n${current}` : t));
    if (atts.length) setPending((current) => [...atts, ...current]);
  }

  // A link shared from another app opens its chat with the link in the box,
  // for the person to send (src/share.ts).
  useEffect(() => {
    const shared = takeBox(chatId);
    if (shared) setText((cur) => (cur.trim() ? cur : shared));
  }, [chatId]);

  // ── sending ────────────────────────────────────────────────────────────
  async function sendNow(t: string, atts: Attachment[]) {
    const voiceAtt = atts.find((a) => a.transcribing) ?? atts.find((a) => a.kind === 'audio');
    const body = t || voiceAtt?.transcript || (voiceAtt ? T('voiceMessage') : T('lookAtFile'));
    // Let the words replace only our placeholder, never a typed caption.
    if (voiceAtt?.transcribing) atts = atts.map((a) => a === voiceAtt ? { ...a, use_transcript: !t } : a);
    // Into the outbox, which delivers it whenever the computer can be reached:
    // a connection that is coming back is not a reason to say anything. Only
    // a phone paired with no computer at all gets here with an error.
    try { await send(chatId, body, atts); }
    catch (e: any) {
      alert(T('notSent'), e?.message ? `${T('notSentBody')}\n${e.message}` : T('notSentBody'));
      putBack(t, atts);
    }
  }

  const { voice, recording, durationMillis, levels, startRecording, stopRecording, sendVoice, voiceStuck } = useVoiceNote({
    chatId,
    takeDraft: () => {
      const t = box.current.text.trim();
      const atts = box.current.pending;
      clearComposer();
      setPending([]);
      return { text: t, attachments: atts };
    },
    putBack,
    setUploading,
    uploadAttachment,
    onSpoken,
    sendNow,
  });

  // The mic dictates into the box where the computer can (use-dictation.ts):
  // a tap starts it with a sound, words appear as they are said, a second
  // tap stops it. Holding the mic still records a voice note.
  // Development: `?dictateFile=/path/to.wav` dictates a recording, as the
  // call screen's `file` does (daemon/scripts/dictate_phone.py is the same
  // thing without a phone). `&dictateTap=MS&dictateStopAfter=MS` also taps
  // the mic MS after the screen can dictate and taps it off MS after it
  // listens, which is how a simulator with nobody at it times the two taps.
  const { dictateFile, dictateTap, dictateStopAfter } = useLocalSearchParams<{ dictateFile?: string; dictateTap?: string; dictateStopAfter?: string }>();
  const dictation = useDictation({
    chatId, text, setText, audioFile: __DEV__ && typeof dictateFile === 'string' ? dictateFile : null,
    onProblem: (why) => alert(T('error'), why === 'microphone' ? T('talkNoMic') : why === 'lost' ? T('dictateLost') : why === 'short' ? T('dictateShort') : T('dictateFailed', { why })),
  });
  const devTapped = useRef(false);
  useEffect(() => {
    if (!__DEV__ || !dictateTap || !dictation.available || !online || devTapped.current) return;
    devTapped.current = true;
    const t = setTimeout(() => void dictation.start(), Number(dictateTap) || 0);
    return () => clearTimeout(t);
  }, [dictateTap, dictation.available, online]); // eslint-disable-line react-hooks/exhaustive-deps
  const devStopping = useRef(false);
  useEffect(() => {
    if (!__DEV__ || !dictateStopAfter || dictation.phase !== 'listening' || devStopping.current) return;
    devStopping.current = true;
    setTimeout(() => dictation.stop(), Number(dictateStopAfter) || 0);
  }, [dictateStopAfter, dictation.phase]); // eslint-disable-line react-hooks/exhaustive-deps

  // The send button, watched from underneath (press.ts): a tap that lands on
  // it and that no press follows still sends, and says what was seen of it.
  const onSendRef = useRef<() => Promise<void>>(async () => {});
  const sendRect = useRef<View>(null);
  const sendWatch = useRef<PressWatch | null>(null);
  if (!sendWatch.current) {
    sendWatch.current = new PressWatch({
      onLost: (seen) => {
        void onSendRef.current();
        // Where the button is, as the layout knows it, beside where the finger
        // was: a tap inside the button that a stale measurement put outside it
        // is one of the three suspects.
        const tell = (rect: number[] | null) => {
          void client.call('client.note', { kind: 'send.lost', data: { ...seen, rect } }, 5000).catch(() => {});
        };
        const view = sendRect.current;
        if (view?.measureInWindow) view.measureInWindow((x, y, w, h) => tell([x, y, w, h].map(Math.round)));
        else tell(null);
      },
    });
  }
  useEffect(() => () => sendWatch.current?.stop(), []);

  const secretCmds = secretCommands(T('secretSlashAliases'));
  const openSecret = (label = '', fromSlash = false) => {
    if (fromSlash) clearComposer();
    setSecretBox({ label, fromSlash });
  };
  async function sendSecret(placeholder: string, label: string) {
    const draft = secretBox?.fromSlash ? '' : box.current.text;
    const atts = box.current.pending;
    const body = formatSecretMessage(placeholder, label, draft);
    clearComposer(); setPending([]);
    onSpoken();
    await sendNow(body, atts);
  }
  async function onSend() {
    // A voice note kept from a failed upload goes with this message.
    if (voice) { await sendVoice(voice); return; }
    const t = text.trim();
    if (!t && pending.length === 0) return;
    const slash = parseSecretCommand(t, secretCmds);
    if (slash) {
      if (!online) { alert(T('noConnection'), T('secretOffline')); return; }
      openSecret(slash.label, true);
      return;
    }
    const atts = pending;
    clearComposer(); setPending([]);
    onSpoken();
    await sendNow(t, atts);
  }
  onSendRef.current = onSend;

  // ── attachments ────────────────────────────────────────────────────────
  async function addAssets(assets: ComposerAsset[]) {
    let left = assets.length;
    setUploading((n) => n + left);
    try {
      for (const a of assets) {
        const name = a.fileName || a.uri.split('/').pop() || `file-${Date.now()}`;
        try {
          const up = await uploadAttachment(chatId, a.uri, name);
          setPending((p) => [...p, { ...up, name, duration: a.duration != null ? a.duration / 1000 : undefined }]);
        } finally { left -= 1; setUploading((n) => Math.max(0, n - 1)); }
      }
    } catch (e: any) {
      // Only this batch's own uploads are given up on; another batch still
      // in flight keeps Send waiting for it.
      alert(T('uploadFailed'), e.message);
      const rest = left;
      setUploading((n) => Math.max(0, n - rest));
    }
  }

  useImperativeHandle(ref, () => ({
    restore: (m) => {
      // Back into the composer, unless something new is already there.
      setText((cur) => (cur.trim() ? cur : m.text));
      setPending((p) => (p.length ? p : m.attachments));
    },
    addAssets,
  }));

  // PHPicker needs no library permission; only the camera does.
  const pickPhotos = async () => { const r = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images'], quality: 0.85, allowsMultipleSelection: true, selectionLimit: 4 }); if (!r.canceled) await addAssets(r.assets); };
  const pickVideo = async () => { const r = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['videos'], videoMaxDuration: 120 }); if (!r.canceled) await addAssets(r.assets); };
  const takePhoto = async () => {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) { alert(T('noPermission'), T('photosDenied')); return; }
    const r = await ImagePicker.launchCameraAsync({ quality: 0.85 });
    if (!r.canceled) await addAssets(r.assets);
  };
  const pickFile = async () => { const r = await DocumentPicker.getDocumentAsync({ multiple: false, copyToCacheDirectory: true }); if (!r.canceled) await addAssets(r.assets.map((a) => ({ uri: a.uri, fileName: a.name }))); };

  const attachActions: PlusAction[] = [
    { key: 'photos', label: T('photos'), icon: 'photo_library', run: pickPhotos },
    { key: 'camera', label: T('camera'), icon: 'photo_camera', run: takePhoto },
    { key: 'video', label: T('video'), icon: 'videocam', run: pickVideo },
    { key: 'file', label: T('file'), icon: 'draft', run: pickFile },
    { key: 'secret', label: T('secret'), icon: 'lock', run: () => openSecret('', false) },
  ];

  /** The + opens into its droplets where it is drawn on the screen. */
  const openPlus = () => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    const open = () => {
      const plus = plusRef.current, screen = screenRef.current;
      if (!plus || !screen) return;
      screen.measureInWindow((sx, sy) => plus.measureInWindow((x, y) => {
        setPlusAt({ x: x - sx, y: y - sy });
        setPlusOpen(true);
      }));
    };
    // The box moves down as the keyboard goes: the + is measured where it
    // ends up, once the keyboard is gone and the screen has been laid out.
    if (!Keyboard.isVisible()) { open(); return; }
    const sub = Keyboard.addListener('keyboardDidHide', () => { sub.remove(); requestAnimationFrame(open); });
    Keyboard.dismiss();
  };

  // Not tied to the connection: a message typed with none goes into the outbox
  // and leaves when the computer is back (#292). Attachments and voice notes
  // still need it, to be uploaded first, and say so by being greyed out.
  const canSend = (!!text.trim() || pending.length > 0 || !!voice) && uploading === 0;

  return (
    <>
      <View style={{ paddingHorizontal: 10, paddingBottom: bottom, gap: 8 }}>
        {!recording && !dictation.active && online && matchSecretPrefix(text, secretCmds) && (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${T('secretSlash')} ${T('secretSlashHint')}`}
            onPress={() => openSecret(secretCommandLabel(text, secretCmds), true)}
            style={{
              alignSelf: 'flex-start', flexDirection: 'row', alignItems: 'center', gap: 8,
              backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong,
              borderRadius: 14, paddingHorizontal: 12, paddingVertical: 8,
            }}
          >
            <Icon name="lock" size={16} color={c.muted} />
            <Text mono style={{ fontSize: 13, fontWeight: '600' }}>{T('secretSlash')}</Text>
            <Text style={{ fontSize: 13, color: c.text2 }}>{T('secretSlashHint')}</Text>
          </Pressable>
        )}
        {(pending.length > 0 || uploading > 0 || !!voice) && (
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, alignItems: 'center', paddingHorizontal: 4, paddingTop: 6 }}>
            {/* A picture waiting to be sent is shown as the picture. The name of
                a photo out of the camera roll says nothing about which one it is. */}
            {pending.map((a) => a.kind === 'image' ? (
              <View key={a.path} style={{ width: 56, height: 56 }}>
                <View style={{ width: 56, height: 56, borderRadius: 12, overflow: 'hidden', backgroundColor: c.fill }}>
                  <RNImage source={{ uri: a.localUri || fileUrl(a.view || a.path) || undefined }} style={StyleSheet.absoluteFill} resizeMode="cover" />
                </View>
                <Pressable onPress={() => setPending((p) => p.filter((x) => x.path !== a.path))} hitSlop={8}
                  style={{ position: 'absolute', top: -6, right: -6, width: 20, height: 20, borderRadius: 10, backgroundColor: c.ink, alignItems: 'center', justifyContent: 'center' }}>
                  <Icon name="close" size={14} weight={400} color={c.onInk} />
                </Pressable>
              </View>
            ) : (
              <Pressable key={a.path} onPress={() => setPending((p) => p.filter((x) => x.path !== a.path))}
                style={{ flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: c.card, borderWidth: 1, borderColor: c.line, borderRadius: 12, paddingHorizontal: 10, height: 56 }}>
                <Icon name={a.kind === 'video' ? 'videocam' : a.kind === 'audio' ? 'mic' : 'draft'} size={20} weight={400} color={c.muted} />
                <View>
                  <Text numberOfLines={1} style={{ fontSize: 13, fontWeight: '500', maxWidth: 180 }}>{a.name}</Text>
                  {!!a.size && <Text mono style={{ fontSize: 10.5, color: c.faint }}>{fmtSize(a.size)}</Text>}
                </View>
              </Pressable>
            ))}
            {voice && (
              // Drawn as a failed one: a tap offers the upload again or the bin.
              <Pressable key="voice" accessibilityRole="button" accessibilityLabel={`${T('voiceMessage')}, ${T('uploadFailed')}`}
                onPress={() => voiceStuck()}
                style={{ flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: c.card, borderWidth: 1, borderColor: c.danger, borderRadius: 12, paddingHorizontal: 10, height: 56 }}>
                <Icon name="mic" size={20} weight={400} color={c.danger} />
                <View>
                  <Text numberOfLines={1} style={{ fontSize: 13, fontWeight: '500', maxWidth: 180 }}>{T('voiceMessage')}</Text>
                  <Text mono style={{ fontSize: 10.5, color: c.danger }}>{fmtVoiceTime(voice.seconds)} · {T('uploadFailed')}</Text>
                </View>
              </Pressable>
            )}
            {Array.from({ length: uploading }).map((_, i) => (
              <View key={`up${i}`} style={{ width: 56, height: 56, borderRadius: 12, backgroundColor: c.fill, alignItems: 'center', justifyContent: 'center' }}>
                <Spinner size={18} track={c.spinTrack} />
              </View>
            ))}
          </View>
        )}
        {recording ? (
          <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong, borderRadius: 28, padding: 6, flexDirection: 'row', alignItems: 'center', gap: 10 }}>
            <Pressable onPress={() => void stopRecording(false)} style={{ width: 40, height: 40, borderRadius: 20, backgroundColor: c.line, alignItems: 'center', justifyContent: 'center' }}>
              <Icon name="close" size={22} weight={400} color={c.text2} />
            </Pressable>
            <View style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: c.danger }} />
            <Text mono style={{ fontSize: 14, fontWeight: '500' }}>{fmtVoiceTime(durationMillis / 1000)}</Text>
            <View style={{ flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', height: 28 }}>
              {Array.from({ length: 28 }, (_, i) => {
                const have = levels.current.length;
                const v = i >= 28 - have ? levels.current[have - (28 - i)] ?? 0 : null;
                const hgt = v == null ? 4 : 4 + v * 22;
                const col = v == null ? c.lineStrong : hgt >= 17 ? c.ink : hgt >= 12 ? c.text2 : hgt >= 8 ? c.muted : c.faint;
                return <View key={i} style={{ width: 2.5, height: hgt, borderRadius: 2, backgroundColor: col }} />;
              })}
            </View>
            <Pressable onPress={() => void stopRecording(true)} style={{ width: 40, height: 40, borderRadius: 20, backgroundColor: c.accent, alignItems: 'center', justifyContent: 'center' }}>
              <Icon name="check" size={22} weight={500} color="#FFFFFF" />
            </Pressable>
          </View>
        ) : (
          <View onLayout={(e) => setBoxSize({ width: e.nativeEvent.layout.width, height: e.nativeEvent.layout.height })}
            style={{ backgroundColor: online ? c.card : c.fill, borderWidth: 1, borderColor: c.lineStrong, borderRadius: 26, padding: 8, gap: 6, boxShadow: c.shadow.card }}>
            {/* The voice rising from the box's bottom edge while it dictates. */}
            {dictation.available && boxSize.width > 0 && (
              <VoiceGlow level={dictation.level} active={dictation.active} width={boxSize.width} height={boxSize.height}
                radius={26} dark={scheme === 'dark'} />
            )}
            <TextInput
              ref={inputRef}
              value={text} onChangeText={setText} placeholder={online ? T('message') : T('noConnection')}
              // The box is the dictation's while it runs (use-dictation.ts):
              // a word typed now would be written over by the next one heard.
              editable={!dictation.active}
              multiline numberOfLines={Platform.OS === 'web' ? 1 : undefined}
              style={{ fontSize: 15, paddingVertical: 4, paddingHorizontal: 8, minHeight: 26, maxHeight: 160 }}
            />
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
              <Pressable ref={plusRef} accessibilityLabel={T('attach')} onPress={openPlus} disabled={!online || uploading > 0}
                style={{ width: 34, height: 34, borderRadius: 17, backgroundColor: c.fill, alignItems: 'center', justifyContent: 'center', opacity: online ? 1 : 0.45 }}>
                <Icon name="add" size={20} weight={400} />
              </Pressable>
              {/* Dictating, the row is the voice's: a waveform of what the
                  microphone hears, a slow wave while the last words come back. */}
              {dictation.active ? (
                <LiveWaveform level={dictation.level} color={c.ink}
                  processing={dictation.phase === 'opening' || dictation.phase === 'finishing'} />
              ) : (<>
              {/* The model sits where it is picked, one tap from the message
                  being written with it. */}
              {/* Open offline too: it is where the chat's computer, folder and plan are read. */}
              <Pressable onPress={onOpenModelSheet}
                style={{ flexDirection: 'row', alignItems: 'center', gap: 4, borderWidth: 1, borderColor: c.line, borderRadius: 999, paddingVertical: 6, paddingHorizontal: 10 }}>
                <Text mono numberOfLines={1} style={{ fontSize: 11.5, color: c.text2 }}>{[modelLabel || '…', effortLabel].filter(Boolean).join(' · ')}</Text>
                <Icon name="expand_more" size={14} color={c.text2} />
              </Pressable>
              <LimitsRing compact chatId={chatId} accountId={accountId} provider={provider} label={planLabel} dot={dot}
                onOpenChange={onLimitsOpenChange} />
              <View style={{ flex: 1 }} />
              </>)}
              {/* A running turn is not a locked door. Stop is always there, and
                  anything typed next goes in the queue for the agent to pick up
                  when it comes up for air — no need to cut it off first. */}
              {busy && online && (
                <Pressable accessibilityLabel={T('stop')} onPress={() => interrupt(chatId)} style={{ width: 34, height: 34, borderRadius: 17, borderWidth: 1.5, borderColor: c.ink, alignItems: 'center', justifyContent: 'center' }}>
                  <View style={{ width: 10, height: 10, borderRadius: 2, backgroundColor: c.ink }} />
                </Pressable>
              )}
              {dictation.active ? (
                // Dictating: the mic is the stop button, whatever the box holds.
                <Pressable key="dictating" accessibilityLabel={T('dictateStop')} onPress={dictation.stop} hitSlop={10}
                  disabled={dictation.phase === 'finishing'}
                  style={{ width: 34, height: 34, borderRadius: 17, backgroundColor: c.accent, alignItems: 'center', justifyContent: 'center', opacity: dictation.phase === 'finishing' ? 0.6 : 1 }}>
                  {dictation.phase === 'opening' || dictation.phase === 'finishing'
                    ? <Spinner size={16} track="rgba(255,255,255,0.35)" color="#FFFFFF" />
                    : <View style={{ width: 10, height: 10, borderRadius: 2, backgroundColor: '#FFFFFF', transform: [{ scale: dictation.phase === 'hearing' ? 1.25 : 1 }] }} />}
                </Pressable>
              ) : canSend ? (
                // Its own key: the mic below is a different button, not this
                // one with other handlers. The View is what hears the touches
                // whatever becomes of the press (press.ts), and both reach a
                // little past the 34 points that are drawn.
                <View key="send" ref={sendRect} hitSlop={10}
                  onTouchStart={(e) => sendWatch.current?.touchStart(e.nativeEvent.pageX, e.nativeEvent.pageY)}
                  onTouchMove={(e) => sendWatch.current?.touchMove(e.nativeEvent.pageX, e.nativeEvent.pageY)}
                  onTouchEnd={(e) => sendWatch.current?.touchEnd(e.nativeEvent.pageX, e.nativeEvent.pageY)}
                  onTouchCancel={() => sendWatch.current?.touchCancel()}>
                  <SendButton label={T('send')}
                    onPressIn={() => sendWatch.current?.pressIn()} onPressOut={() => sendWatch.current?.pressOut()}
                    onPress={() => { if (sendWatch.current?.press() ?? true) void onSend(); }} />
                </View>
              ) : (
                <Pressable key="mic" accessibilityLabel={dictation.available ? T('dictate') : T('record')}
                  accessibilityHint={dictation.available ? T('dictateHold') : undefined}
                  onPress={() => void (dictation.available ? dictation.start() : startRecording())}
                  onLongPress={dictation.available ? () => void startRecording() : undefined}
                  disabled={!online || uploading > 0} style={{ width: 34, height: 34, alignItems: 'center', justifyContent: 'center', opacity: online ? 1 : 0.45 }}>
                  <Icon name="mic" size={22} color={c.muted} />
                </Pressable>
              )}
            </View>
          </View>
        )}
      </View>

      {/* The + opened into its droplets, over everything (plus-menu.tsx). No
          modal: a picker can open while the droplets are still going in. */}
      <View ref={screenRef} pointerEvents="box-none" style={StyleSheet.absoluteFill}>
        {plusAt && (
          <PlusMenu at={plusAt} open={plusOpen} actions={attachActions} closeLabel={T('close')}
            onClose={() => setPlusOpen(false)} onClosed={() => setPlusAt(null)}
            onPick={(a) => { setPlusOpen(false); void a.run(); }} />
        )}
      </View>

      {secretBox && (
        <SecretSheet
          initialLabel={secretBox.label}
          onClose={() => setSecretBox(null)}
          onSend={sendSecret}
        />
      )}
    </>
  );
});

function fmtSize(n?: number): string {
  if (!n) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
