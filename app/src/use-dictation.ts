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
 *  its sound must not wait for one. */
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState, Image } from 'react-native';
import { dictationAvailable, endDictation, onTalk, setDictationCues, startTalk, stopTalk, type TalkEvent } from '../modules/talk';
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
  /** Something went wrong and nothing was written: say so. */
  onProblem: (why: 'lost' | 'microphone' | string) => void;
  /** Development: a 16 kHz mono WAV in the microphone's place. */
  audioFile?: string | null;
}

export function useDictation(o: DictationOptions) {
  const host = useStore((s) => s.host);
  const talkOn = useStore((s) => s.hostInfo?.talk === true);
  const available = dictationAvailable && talkOn;
  const [phase, setPhase] = useState<DictationPhase>('idle');
  const url = useRef<string | null>(null);
  const line = useRef<number | null>(null);
  const before = useRef('');
  const words = useRef<Dictated>(NOTHING_DICTATED);
  const shown = useRef('');
  const target = useRef('');
  const heard = useRef(false);
  const tappedAt = useRef(0);
  const textRef = useRef(o.text);
  textRef.current = o.text;
  const opts = useRef(o);
  opts.current = o;

  useEffect(() => { if (available) loadCues(); }, [available]);

  // The address, ahead of the tap, and again whenever the computer changes.
  useEffect(() => {
    url.current = null;
    if (!available || !host) return;
    let live = true;
    reach(host).then((at) => { if (live) url.current = talkUrl(wsUrl(at.host, at.port, host.token)); }).catch(() => {});
    return () => { live = false; };
  }, [available, host]);

  // The words on screen catch up with the words heard, a word at a time.
  useEffect(() => {
    if (phase === 'idle') return;
    const tick = setInterval(() => {
      if (shown.current === target.current) return;
      shown.current = revealStep(shown.current, target.current, revealPace(shown.current, target.current));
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
      } else if (e.type === 'cue') {
        console.log(`[dictation] ${e.name} sound played out: began ${e.ms} ms after the tap, ${e.played_ms} ms long`);
      } else if (e.type === 'phase') {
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
        if (heard.current || final !== textRef.current) opts.current.setText(final);
        line.current = null;
        setPhase('idle');
        if (!heard.current && e.reason !== 'done' && e.reason !== 'hangup' && e.reason !== 'replaced') {
          opts.current.onProblem(e.reason === 'lost' ? 'lost' : e.message || e.reason);
        }
      }
  };

  const start = useCallback(async () => {
    if (!available || phase !== 'idle' || !host) return;
    tappedAt.current = Date.now();
    before.current = textRef.current;
    shown.current = target.current = textRef.current;
    words.current = NOTHING_DICTATED;
    heard.current = false;
    waiting.current = [];
    setPhase('opening');
    try {
      let address = url.current;
      if (!address) {
        const at = await reach(host);
        address = url.current = talkUrl(wsUrl(at.host, at.port, host.token));
      }
      const id = await startTalk({
        url: address, kind: 'chat', chatId: opts.current.chatId, mode: 'dictate',
        lang: hasLang('tr') ? 'tr' : 'en', audioFile: opts.current.audioFile ?? null,
      });
      line.current = id;
      const early = waiting.current ?? [];
      waiting.current = null;
      for (const e of early) if (e.line === id && line.current === id) handle.current(e);
    } catch (err: any) {
      line.current = null;
      waiting.current = null;
      setPhase('idle');
      opts.current.onProblem(err?.code === 'microphone' ? 'microphone' : String(err?.message || err));
    }
  }, [available, phase, host]);

  const stop = useCallback(() => {
    if (line.current === null) return;
    setPhase('finishing');
    endDictation(line.current);
  }, []);

  // Leaving the app or the screen ends it: a microphone left open in a
  // pocket is the one thing dictation must never do.
  useEffect(() => {
    const app = AppState.addEventListener('change', (s) => { if (s !== 'active' && line.current !== null) endDictation(line.current); });
    return () => {
      app.remove();
      if (line.current !== null) void stopTalk(line.current);
    };
  }, []);

  return { available, phase, active: phase !== 'idle', start, stop };
}
