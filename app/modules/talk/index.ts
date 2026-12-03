import { requireNativeModule } from 'expo-modules-core';
import { Platform } from 'react-native';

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
  | { type: 'ended'; reason: string; message?: string | null; numbers: TalkNumbers });

interface Native {
  start(options: TalkStart): Promise<number>;
  setStartAllowed(on: boolean): void;
  stop(line: number | null): Promise<void>;
  setMuted(on: boolean): void;
  setSpeaker(on: boolean): void;
  setUrl(url: string): void;
  confirm(yes: boolean, id: string): void;
  addListener(name: 'talk', fn: (e: TalkEvent) => void): { remove(): void };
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
