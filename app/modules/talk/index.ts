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

export type TalkEvent =
  | { type: 'phase'; phase: TalkPhase }
  | { type: 'caption'; who: 'you' | 'divan'; text: string; final?: boolean; dropped?: string | null }
  | { type: 'pending'; verb: string | null; title?: string; text?: string; chatId?: string | null }
  | { type: 'open'; chatId: string; requestId?: string | null }
  | { type: 'level'; mic: number; out: number }
  | { type: 'numbers'; numbers: TalkNumbers }
  | { type: 'ended'; reason: string; message?: string | null; numbers: TalkNumbers };

interface Native {
  start(options: TalkStart): Promise<void>;
  stop(): Promise<void>;
  setMuted(on: boolean): void;
  setSpeaker(on: boolean): void;
  setUrl(url: string): void;
  confirm(yes: boolean): void;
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
export const talkAvailable = native !== null;

export function startTalk(options: TalkStart): Promise<void> {
  return native ? native.start(options) : Promise.reject(new Error('calls are not in this build'));
}
export function stopTalk(): Promise<void> {
  return native ? native.stop() : Promise.resolve();
}
export function setTalkMuted(on: boolean): void { native?.setMuted(on); }
export function setTalkSpeaker(on: boolean): void { native?.setSpeaker(on); }
export function setTalkUrl(url: string): void { native?.setUrl(url); }
/** Answer what the computer proposed with a tap instead of a word. */
export function confirmTalk(yes: boolean): void { native?.confirm(yes); }
export function onTalk(fn: (e: TalkEvent) => void): { remove(): void } {
  return native ? native.addListener('talk', fn) : { remove() {} };
}
