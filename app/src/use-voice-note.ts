/** Voice-note recording and upload recovery for the chat composer.
 *
 *  Holding the microphone (or tapping it when dictation is unavailable) records
 *  an M4A clip and uploads it immediately on release. Words and attachments in
 *  the box at the moment of sending leave with the note, while anything typed
 *  during the upload stays for the next message. A recording whose upload fails
 *  is kept in the composer so it can be retried, sent with the next message, or
 *  discarded. */
import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react';
import * as Haptics from 'expo-haptics';
import { AudioModule, RecordingPresets, setAudioModeAsync, useAudioRecorder, useAudioRecorderState } from 'expo-audio';
import { alert } from './components/overlay';
import { useT, type Attachment } from './store';

export interface KeptVoiceNote {
  uri: string;
  seconds: number;
}

export interface VoiceNoteOptions {
  chatId: string;
  takeDraft: () => { text: string; attachments: Attachment[] };
  putBack: (text: string, attachments: Attachment[]) => void;
  setUploading: Dispatch<SetStateAction<number>>;
  uploadAttachment: (chatId: string, uri: string, name: string, transcribe?: boolean) => Promise<Attachment>;
  onSpoken: () => void;
  sendNow: (text: string, attachments: Attachment[]) => Promise<void>;
}

export function fmtVoiceTime(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function useVoiceNote(o: VoiceNoteOptions) {
  const T = useT();
  // A voice note that was recorded and could not be uploaded, with its length.
  // It is the one thing in the composer that cannot be typed again, so it is
  // kept until it is sent or thrown away.
  const [voice, setVoice] = useState<KeptVoiceNote | null>(null);
  const voiceRef = useRef(voice);
  voiceRef.current = voice;
  const opts = useRef(o);
  opts.current = o;

  const recorder = useAudioRecorder({ ...RecordingPresets.HIGH_QUALITY, isMeteringEnabled: true });
  const rec = useAudioRecorderState(recorder, 120);
  const [recording, setRecording] = useState(false);
  const levels = useRef<number[]>([]);
  useEffect(() => {
    if (!recording) { levels.current = []; return; }
    const m = rec.metering ?? -160;              // dBFS, roughly -60..0
    const v = Math.max(0, Math.min(1, (m + 50) / 50));
    levels.current = [...levels.current.slice(-27), v];
  }, [rec.durationMillis, recording]); // eslint-disable-line react-hooks/exhaustive-deps

  async function startRecording() {
    try {
      const perm = await AudioModule.requestRecordingPermissionsAsync();
      if (!perm.granted) { alert(T('noPermission'), T('micDenied')); return; }
      await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
      await recorder.prepareToRecordAsync();
      recorder.record();
      setRecording(true);
      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    } catch (e: any) { setRecording(false); alert(T('error'), e?.message ?? String(e)); }
  }

  async function stopRecording(sendIt: boolean) {
    const seconds = Math.max(rec.durationMillis, recorder.currentTime * 1000) / 1000;
    try { await recorder.stop(); } catch {}
    setRecording(false);
    await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => {});
    const uri = recorder.uri;
    if (!sendIt || !uri || seconds < 0.5) return;
    await sendVoice({ uri, seconds });
  }

  /** A voice note, with what is in the box at the moment it is sent: the words
   *  and files leave the box at once, as Send takes them, and anything typed
   *  while the note uploads stays there for the next message. An upload that
   *  fails puts the words and files back and keeps the note beside them. */
  async function sendVoice(note: KeptVoiceNote) {
    const { text: t, attachments: atts } = opts.current.takeDraft();
    setVoice(null);
    opts.current.setUploading((n) => n + 1);
    let up: Attachment;
    try {
      up = await opts.current.uploadAttachment(opts.current.chatId, note.uri, `voice-${Date.now()}.m4a`, true);
    } catch (e: any) {
      setVoice(note);
      opts.current.putBack(t, atts);
      voiceStuck(e?.message);
      return;
    } finally { opts.current.setUploading((n) => Math.max(0, n - 1)); }
    opts.current.onSpoken();
    await opts.current.sendNow(t, [...atts, { ...up, kind: 'audio', duration: note.seconds }]);
  }

  /** The kept voice note: try the upload again, or throw the note away. */
  function voiceStuck(why?: string) {
    alert(T('uploadFailed'), why || undefined, [
      { text: T('cancel'), style: 'cancel' },
      { text: T('outDiscard'), style: 'destructive', onPress: () => setVoice(null) },
      { text: T('outRetry'), onPress: () => { const v = voiceRef.current; if (v) void sendVoice(v); } },
    ]);
  }

  return { voice, recording, durationMillis: rec.durationMillis, levels, startRecording, stopRecording, sendVoice, voiceStuck };
}
