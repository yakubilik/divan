import { requireNativeModule, requireNativeViewManager } from 'expo-modules-core';
import type React from 'react';
import { Platform, type ViewProps } from 'react-native';

/** The realtime call (docs/TALK.md). The whole audio path is native: the
 *  microphone, the echo canceller, Opus both ways, the socket and the playout
 *  buffer never touch the JavaScript thread, so a busy screen cannot make the
 *  call stutter. JavaScript starts a call, ends it, and is told what to draw. */

export type TalkPhase =
  | 'connecting' | 'preparing' | 'listening' | 'hearing' | 'thinking' | 'speaking' | 'reconnecting' | 'ended';

export interface TalkStart {
  /** `ws://host:port/talk?token=…`, through whichever door reaches the computer. */
  url: string;
  kind: 'general' | 'chat';
  chatId?: string | null;
  /** Language the caller is expected to speak first: `tr`, `en`. */
  lang: string;
  /** Development only: a 16 kHz mono WAV to send instead of the microphone. */
  audioFile?: string | null;
  /** `dictate`: words back into the text box, nothing said (docs/PROTOCOL.md,
   *  "Dictation"). A call when left out. */
  mode?: 'call' | 'dictate';
  /** Initial mute and loudspeaker choices for a call. */
  muted?: boolean;
  speaker?: boolean;
}

/** What the phone measured over one call. Times are milliseconds from the
 *  caller's last word to the first sound out of the speaker. */
export interface TalkNumbers {
  turns: number;
  msMedian: number | null;
  msP90: number | null;
  msLast: number | null;
  underrunsMs: number;
  reconnects: number;
  rttMs: number | null;
  codec: string;
  seconds: number;
}

/** Every event names the line (the call) it is about: `startTalk` resolves
 *  with that id, and a screen ignores events of any other line. A call that
 *  is still ending while the next begins would otherwise end the next. */
export type TalkEvent = { line: number } & (
  | { type: 'phase'; phase: TalkPhase }
  | { type: 'caption'; who: 'you' | 'divan'; text: string; final?: boolean; dropped?: string | null }
  | { type: 'pending'; verb: string | null; title?: string; text?: string; chatId?: string | null; id?: string }
  | { type: 'open'; chatId: string; requestId?: string | null }
  | { type: 'level'; mic: number; out: number }
  | { type: 'numbers'; numbers: TalkNumbers }
  | { type: 'ended'; reason: string; message?: string | null; numbers: TalkNumbers }
  /** Dictation: the microphone is open and the start sound is playing; `ms`
   *  since the tap reached the native side. */
  | { type: 'listening'; ms: number }
  /** Dictation: words of phrase `n`, a preview or its final text. `ms`, on a
   *  final, is from the end of the phrase at the microphone to its words here. */
  | { type: 'words'; n: number; text: string; final: boolean; ms?: number }
  /** Dictation: a start or stop sound has played out. `ms`: from the tap to
   *  its start; `played_ms`: how long it took to play. */
  | { type: 'cue'; name: 'start' | 'stop'; ms: number; played_ms: number });

interface Native {
  start(options: TalkStart): Promise<number>;
  setStartAllowed(on: boolean): void;
  stop(line: number | null): Promise<void>;
  setMuted(on: boolean): void;
  setSpeaker(on: boolean): void;
  setUrl(url: string): void;
  confirm(yes: boolean, id: string): void;
  end?(line: number | null): void;
  setCues?(start: string, stop: string): void;
  addListener(name: 'talk', fn: (e: TalkEvent) => void): { remove(): void };
  ringAvailable?: boolean;
}

const native: Native | null = (() => {
  if (Platform.OS !== 'ios') return null;
  try {
    return requireNativeModule<Native>('DivanTalk');
  } catch {
    console.warn('talk: the native module is not in this build');
    return null;
  }
})();

/** Whether this build can make a call at all. */
export const talkAvailable = native !== null && typeof native.setStartAllowed === 'function';

/** Whether this build can dictate through the call's audio path. */
export const dictationAvailable = talkAvailable && typeof native?.end === 'function' && typeof native?.setCues === 'function';

/** The start and stop sounds, as the bundle resolved them, decoded ahead of
 *  the first tap. */
export function setDictationCues(start: string, stop: string): void { native?.setCues?.(start, stop); }
/** Tap the microphone off: the stop sound, the last words, then `ended`. */
export function endDictation(line: number | null = null): void { native?.end?.(line); }

/** Start a call; resolves with its line id. A call already up is ended first. */
export function startTalk(options: TalkStart): Promise<number> {
  return native ? native.start(options) : Promise.reject(new Error('calls are not in this build'));
}
/** End line `line`; with none, whichever call is up. */
export function stopTalk(line: number | null = null): Promise<void> {
  return native ? native.stop(line) : Promise.resolve();
}
export function setTalkStartAllowed(on: boolean): void { native?.setStartAllowed?.(on); }
export function setTalkMuted(on: boolean): void { native?.setMuted(on); }
export function setTalkSpeaker(on: boolean): void { native?.setSpeaker(on); }
export function setTalkUrl(url: string): void { native?.setUrl(url); }
/** Answer what the computer proposed with a tap instead of a word. `id` is
 *  the proposal on the screen: a tap for one that has gone does nothing. */
export function confirmTalk(yes: boolean, id: string): void { native?.confirm(yes, id); }
export function onTalk(fn: (e: TalkEvent) => void): { remove(): void } {
  return native ? native.addListener('talk', fn) : { remove() {} };
}

/** Whether this build draws the call's ring (Voice ring; iOS 17 and later). */
export const talkRingAvailable = native?.ringAvailable === true;

/** The call's ring, in the call's phase. It moves with the call's own voice
 *  levels, read natively every frame; only the phase and the theme come from here. */
export const TalkRing: React.ComponentType<ViewProps & { phase: TalkPhase; dark: boolean }> | null =
  talkRingAvailable ? requireNativeViewManager('DivanTalk') : null;

/** The call's three buttons, drawn natively as the iPhone's call screen draws
 *  them; the taps come back as events. */
export const TalkControls: React.ComponentType<ViewProps & {
  speakerOn: boolean; muted: boolean; labels: { speaker: string; end: string; mute: string };
  onSpeaker: () => void; onMute: () => void; onEnd: () => void;
}> | null = native ? requireNativeViewManager('DivanTalk', 'TalkControlsView') : null;
