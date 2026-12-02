/** The realtime call, as much of it as is not audio (docs/TALK.md).
 *
 *  The audio lives in the native module (`modules/talk`). This file is what
 *  the screen draws from: where the call's socket is, what the last lines of
 *  the conversation were, and how the phone's own measurements read. No React
 *  and no native code in it, so `scripts/test-talk.cjs` can reach it. */

export type TalkWho = 'you' | 'divan';

export interface TalkLineOfText {
  who: TalkWho;
  text: string;
  /** Still being said or heard: the next caption from the same side replaces it. */
  open: boolean;
  /** Heard, and not taken as speech meant for the computer (noise, an echo). */
  dropped?: boolean;
}

export interface TalkCaption {
  who: TalkWho;
  text: string;
  final?: boolean;
  dropped?: string | null;
}

/** How many lines of the conversation the screen keeps. */
export const TALK_LINES = 6;

/** The call's socket: the chat socket's address with the call's path. The
 *  token, the host and the scheme are whatever reaches this computer already,
 *  through a tailnet or the link door's local port. */
export function talkUrl(wsUrl: string): string {
  const [base, query = ''] = wsUrl.split('?');
  const keep = query.split('&').filter((p) => p.startsWith('token='));
  return `${base.replace(/\/ws$/, '/talk')}?${keep.join('&')}`;
}

/** The conversation after one more caption. A side's unfinished line is
 *  replaced by its next caption; a finished one stays and a new line begins.
 *  Something heard and dropped is shown only if it had words, and never
 *  displaces a real line. */
export function withCaption(lines: TalkLineOfText[], c: TalkCaption): TalkLineOfText[] {
  const text = (c.text || '').trim();
  if (!text) return lines;
  const next = lines.slice();
  const last = next[next.length - 1];
  const line: TalkLineOfText = { who: c.who, text, open: !c.final && !c.dropped, dropped: !!c.dropped };
  if (last && last.who === c.who && (last.open || last.dropped || (c.final && last.text === text))) {
    next[next.length - 1] = line;
  } else {
    next.push(line);
  }
  return next.slice(-TALK_LINES);
}

/** `812 ms`, `1.4 s`, or a dash. */
export function talkMs(ms: number | null | undefined): string {
  if (ms == null || !isFinite(ms)) return '–';
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/** `0:07`, `12:40`. */
export function talkClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
