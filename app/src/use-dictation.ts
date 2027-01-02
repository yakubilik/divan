/** The chat screen's microphone, when it dictates (src/dictation.ts for the
 *  words, modules/talk for the audio, docs/TALK.md "Dictation" for why).
 *
 *  A tap opens the microphone and plays the start sound; words appear in the
 *  box while the person speaks; a second tap plays the stop sound, and the
 *  last phrase's final words land a moment later. The box is written a word
 *  at a time, and nothing final is ever rewritten.
 *
 *  The socket's address is worked out while the screen is open, not on the
 *  tap: finding the computer can take a round trip, and the microphone and
 *  its sound must not wait for one. It is worked out again on every return
 *  to the foreground and after a line that failed, since a linked computer's
 *  local port can change while the app is suspended (src/reach.ts).
 *
 *  The box is the dictation's while it runs: the screen locks it (`active`),
 *  so nothing typed is overwritten by the words being written in. Text the
 *  screen itself puts there before any word is shown (a message taken back
 *  from the outbox) is kept, and the words go after it. */
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState, Image } from 'react-native';
import { useFocusEffect } from 'expo-router';
import { useSharedValue } from 'react-native-reanimated';
import { dictationAvailable, endDictation, onTalk, setDictationCues, setTalkUrl, startTalk, stopTalk, type TalkEvent } from '../modules/talk';
import { dictatedText, NOTHING_DICTATED, REVEAL_MS, revealPace, revealStep, withWords, type Dictated } from './dictation';
import { hasLang } from './lang';
import { reach } from './reach';
import { useStore } from './store';
import { talkUrl } from './talk';
import { wsUrl } from './ws';

export type DictationPhase = 'idle' | 'opening' | 'listening' | 'hearing' | 'finishing';

let cues = false;
/** Claude Desktop's own cues for its dictation, copied into the app's assets. */
function loadCues(): void {
  if (cues || !dictationAvailable) return;
  cues = true;
  const start = Image.resolveAssetSource(require('../assets/sounds/enter_voice_mode.mp3'));
  const stop = Image.resolveAssetSource(require('../assets/sounds/exit_voice_mode.mp3'));
  if (start?.uri && stop?.uri) setDictationCues(start.uri, stop.uri);
}

export interface DictationOptions {
  chatId: string;
  /** What the box holds now, and how to change it. */
  text: string;
  setText: (t: string) => void;
  /** Something went wrong: nothing was written, or (`short`) the end of what
   *  was said is missing. */
  onProblem: (why: 'lost' | 'short' | 'microphone' | string) => void;
  /** Development: a 16 kHz mono WAV in the microphone's place. */
  audioFile?: string | null;
}

export function useDictation(o: DictationOptions) {
  const host = useStore((s) => s.host);
  const talkOn = useStore((s) => s.hostInfo?.talk === true);
  const available = dictationAvailable && talkOn;
  const [phase, setPhase] = useState<DictationPhase>('idle');
  /** The microphone's level, 0-1, for the box's waveform and glow: read on
   *  the UI thread, so the drawing does not wait on a render. */
  const level = useSharedValue(0);
  const url = useRef<string | null>(null);
  const line = useRef<number | null>(null);
  const before = useRef('');
  const words = useRef<Dictated>(NOTHING_DICTATED);
  const shown = useRef('');
  const target = useRef('');
  const heard = useRef(false);
  const tappedAt = useRef(0);
  /** Bumped by every start and every cancel: a start whose number is no
   *  longer this one was given up while it was still opening. */
  const attempt = useRef(0);
  /** The stop tap came while the line was still opening. */
  const stopAsked = useRef(false);
  const textRef = useRef(o.text);
  textRef.current = o.text;
  const opts = useRef(o);
  opts.current = o;
  /** What the box holds by the dictation's own hand: `before` until a word
   *  is written in, then the last thing written. */
  const wrote = useRef('');
  // The box holds something else: the screen wrote it. Before any word is
  // shown (a message taken back from the outbox into the empty box) that is
  // what the words go after, not what they go over.
  if (phase !== 'idle' && o.text !== wrote.current && shown.current === before.current) {
    before.current = shown.current = wrote.current = o.text;
    target.current = dictatedText(before.current, words.current).text;
  }

  useEffect(() => { if (available) loadCues(); }, [available]);

  // The address, ahead of the tap, again whenever the computer changes, on
  // every return to the foreground, and after a line that failed.
  const asking = useRef(0);
  const resolve = useRef<(found?: (url: string) => void) => void>(() => {});
  resolve.current = (found) => {
    const n = ++asking.current;
    url.current = null;
    if (!available || !host) return;
    reach(host).then((at) => {
      if (n !== asking.current) return;
      url.current = talkUrl(wsUrl(at.host, at.port, host.token));
      found?.(url.current);
    }).catch(() => {});
  };
  useEffect(() => {
    resolve.current();
    return () => { asking.current++; };
  }, [available, host]);

  // The words on screen catch up with the words heard, a word at a time.
  useEffect(() => {
    if (phase === 'idle') return;
    const tick = setInterval(() => {
      if (shown.current === target.current) return;
      shown.current = wrote.current = revealStep(shown.current, target.current, revealPace(shown.current, target.current));
      opts.current.setText(shown.current);
    }, REVEAL_MS);
    return () => clearInterval(tick);
  }, [phase]);

  // Events of a line that is starting can come before `startTalk` says
  // which line it is: they wait here and are read once it has.
  const waiting = useRef<TalkEvent[] | null>(null);
  const handle = useRef<(e: TalkEvent) => void>(() => {});
  useEffect(() => {
    const sub = onTalk((e) => {
      if (line.current === null) { waiting.current?.push(e); return; }
      if (e.line === line.current) handle.current(e);
    });
    return () => sub.remove();
  }, []);
  handle.current = (e: TalkEvent) => {
      if (e.type === 'listening') {
        setPhase('listening');
        console.log(`[dictation] listening ${Date.now() - tappedAt.current} ms after the tap (native ${e.ms} ms)`);
      } else if (e.type === 'level') {
        level.value = e.mic;
      } else if (e.type === 'cue') {
        console.log(`[dictation] ${e.name} sound played out: began ${e.ms} ms after the tap, ${e.played_ms} ms long`);
      } else if (e.type === 'phase') {
        // The line broke and is dialled again (nothing said is lost by it),
        // at the address the computer has now.
        if (e.phase === 'reconnecting') resolve.current((at) => { if (e.line === line.current) setTalkUrl(at); });
        if (e.phase === 'hearing') setPhase((p) => (p === 'finishing' ? p : 'hearing'));
        else if (e.phase === 'listening' || e.phase === 'thinking') setPhase((p) => (p === 'finishing' || p === 'opening' ? p : 'listening'));
      } else if (e.type === 'words') {
        words.current = withWords(words.current, e);
        target.current = dictatedText(before.current, words.current).text;
        if (e.text) heard.current = true;
        if (e.final && e.ms != null) console.log(`[dictation] phrase ${e.n}: final words ${e.ms} ms after it ended`);
      } else if (e.type === 'ended') {
        // Whatever was heard is in the box, whole, the moment the line ends.
        const final = dictatedText(before.current, words.current).text;
        shown.current = target.current = final;
        // Nothing heard leaves the box as it is: it held `before` all along.
        if (heard.current) opts.current.setText(wrote.current = final);
        line.current = null;
        level.value = 0;
        setPhase('idle');
        const failed = e.reason !== 'done' && e.reason !== 'hangup' && e.reason !== 'replaced';
        if (failed) resolve.current();
        // A text that stops short looks finished to whoever sends it.
        if (failed) opts.current.onProblem(heard.current ? 'short' : e.reason === 'lost' ? 'lost' : e.message || e.reason);
      }
  };

  const start = useCallback(async () => {
    if (!available || phase !== 'idle' || !host) return;
    tappedAt.current = Date.now();
    before.current = textRef.current;
    shown.current = target.current = wrote.current = textRef.current;
    words.current = NOTHING_DICTATED;
    heard.current = false;
    waiting.current = [];
    stopAsked.current = false;
    const mine = ++attempt.current;
    setPhase('opening');
    try {
      let address = url.current;
      if (!address) {
        const at = await reach(host);
        if (mine !== attempt.current) return;
        address = url.current = talkUrl(wsUrl(at.host, at.port, host.token));
      }
      const id = await startTalk({
        url: address, kind: 'chat', chatId: opts.current.chatId, mode: 'dictate',
        lang: hasLang('tr') ? 'tr' : 'en', audioFile: opts.current.audioFile ?? null,
      });
      if (mine !== attempt.current) {
        // Given up while it opened (the screen left, the app went to the
        // background): the line has a microphone and nobody to stop it.
        // A permission prompt is not that: it only makes the app inactive.
        void stopTalk(id);
        return;
      }
      line.current = id;
      const early = waiting.current ?? [];
      waiting.current = null;
      for (const e of early) if (e.line === id && line.current === id) handle.current(e);
      if (stopAsked.current && line.current === id) {
        setPhase('finishing');
        endDictation(id);
      }
    } catch (err: any) {
      if (mine !== attempt.current) return;
      line.current = null;
      waiting.current = null;
      setPhase('idle');
      resolve.current();
      opts.current.onProblem(err?.code === 'microphone' ? 'microphone' : String(err?.message || err));
    }
  }, [available, phase, host]);

  const stop = useCallback(() => {
    if (line.current === null) {
      // Still opening: it ends the moment it has a line.
      if (attempt.current > 0 && waiting.current !== null) stopAsked.current = true;
      return;
    }
    setPhase('finishing');
    endDictation(line.current);
  }, []);

  /** Ends whatever there is: the line, or the start still on its way to one. */
  const abandon = useRef<(hangUp: boolean) => void>(() => {});
  abandon.current = (hangUp: boolean) => {
    if (line.current !== null) {
      if (hangUp) void stopTalk(line.current);
      else { setPhase('finishing'); endDictation(line.current); }
    } else if (waiting.current !== null) {
      attempt.current++;
      waiting.current = null;
      setPhase('idle');
    }
  };

  // Leaving the app or the screen ends it: a microphone left open in a
  // pocket is the one thing dictation must never do. A line that is up ends
  // as soon as the app is not in front (`inactive` comes first on the way to
  // the background). A start still opening is given up only on `background`:
  // iOS makes the app `inactive` while it asks for the microphone, and that
  // question is asked inside the start, so on a first dictation the line
  // must survive it. Coming back from the background asks for the
  // computer's address again.
  useFocusEffect(useCallback(() => () => {
    abandon.current(false);
  }, []));
  useEffect(() => {
    let away = false;
    const app = AppState.addEventListener('change', (s) => {
      if (s === 'active') {
        if (away) resolve.current();
        away = false;
      } else if (s === 'background') {
        away = true;
        abandon.current(false);
      } else if (line.current !== null) {
        abandon.current(false);
      }
    });
    return () => {
      app.remove();
      abandon.current(true);
    };
  }, []);

  return { available, phase, active: phase !== 'idle', level, start, stop };
}
