/** Dictation into the chat's text box, as much of it as is not audio.
 *
 *  The microphone, the codec and the socket are the call's native module
 *  (`modules/talk`, in `dictate` mode; docs/TALK.md, "Dictation"). What comes
 *  back is words, a phrase at a time, numbered in the order spoken:
 *
 *  · `interim`: a preview of the phrase still being spoken, replaced by the next;
 *  · `final`: the phrase's text, which never changes again.
 *
 *  This file decides what the box shows. Final phrases are joined in order
 *  after whatever the person had typed; the previews of phrases that are not
 *  final yet follow them. On screen it is revealed a word at a time, the way
 *  Claude's own dictation writes, and the one rule that matters: a word that
 *  is final, once shown, is never taken back. Only the trailing preview moves.
 *
 *  No React and no native code here, so `scripts/test-dictation.cjs` reaches
 *  all of it. */

export interface DictationWords {
  /** The phrase this is about: 1 for the first one spoken. */
  n: number;
  text: string;
  final: boolean;
}

export interface Dictated {
  /** Final phrases, in the order spoken. */
  finals: { n: number; text: string }[];
  /** Previews of phrases that are not final yet, by phrase. */
  interim: Record<number, string>;
}

export const NOTHING_DICTATED: Dictated = { finals: [], interim: {} };

/** What the box adds a spoken chunk to: the same rule as the panel's
 *  (web/src/lib/dictate.ts). A chunk that opens with punctuation is the tail
 *  of the one before and takes no space; anything else takes one, unless the
 *  box already ends in whitespace (a newline typed on purpose stays). */
export function appendSpeech(prev: string, chunk: string): string {
  const next = chunk.trim();
  if (!next) return prev;
  if (!prev) return next;
  if (/\s$/.test(prev)) return prev + next;
  if (/^[,.!?;:…)\]}»]/.test(next)) return prev + next;
  return `${prev} ${next}`;
}

/** The dictation after one more message from the computer. A final is
 *  taken once: a second final for the same phrase, or a preview of a phrase
 *  that is already final, changes nothing. */
export function withWords(d: Dictated, w: DictationWords): Dictated {
  if (!Number.isFinite(w.n) || d.finals.some((f) => f.n === w.n)) return d;
  const interim = { ...d.interim };
  if (!w.final) {
    interim[w.n] = (w.text || '').trim();
    return { finals: d.finals, interim };
  }
  delete interim[w.n];
  const text = (w.text || '').trim();
  // An empty final is a phrase the computer heard as no words (noise, a
  // cough): its preview goes, and nothing is added.
  const finals = text ? [...d.finals, { n: w.n, text }].sort((a, b) => a.n - b.n) : d.finals;
  return { finals, interim };
}

/** The finals joined (`stable`), and the previews after them (`live`). A
 *  preview of a phrase older than the newest final is stale and not shown. */
export function dictatedParts(d: Dictated): { stable: string; live: string } {
  const stable = d.finals.reduce((s, f) => appendSpeech(s, f.text), '');
  const last = d.finals.length ? d.finals[d.finals.length - 1].n : 0;
  const live = Object.keys(d.interim).map(Number).filter((n) => n > last).sort((a, b) => a - b)
    .reduce((s, n) => appendSpeech(s, d.interim[n]), '');
  return { stable, live };
}

/** What the box should end up holding: what was typed before the mic was
 *  tapped, then the finals, then the previews. `stable` is the part of it
 *  that will never change. */
export function dictatedText(before: string, d: Dictated): { text: string; stable: string } {
  const { stable, live } = dictatedParts(d);
  const fixed = appendSpeech(before, stable);
  return { text: appendSpeech(fixed, live), stable: fixed };
}

/** One step of the word-by-word reveal, from what the box shows towards
 *  `target`. Where the two agree, what is shown stays; where they part (a
 *  preview that the next one or the final worded differently), what is shown
 *  goes back to the start of that word; then `words` more words of the
 *  target appear. Since every target starts with everything final, a cut only
 *  ever reaches into a preview. */
export function revealStep(shown: string, target: string, words = 1): string {
  if (shown === target) return shown;
  let i = 0;
  const max = Math.min(shown.length, target.length);
  while (i < max && shown[i] === target[i]) i++;
  if (i < shown.length) {
    // They part inside a word: that word is redrawn from its start.
    while (i > 0 && !/\s/.test(target[i - 1])) i--;
  }
  let k = i;
  for (let w = 0; w < Math.max(1, words) && k < target.length; w++) {
    while (k < target.length && /\s/.test(target[k])) k++;
    while (k < target.length && !/\s/.test(target[k])) k++;
  }
  return target.slice(0, k);
}

/** How many words a reveal step adds: one when it is keeping up, more when a
 *  long final landed at once, so the box is never more than about half a
 *  second behind what was heard. */
export function revealPace(shown: string, target: string): number {
  const behind = target.slice(Math.min(shown.length, target.length)).split(/\s+/).filter(Boolean).length;
  return 1 + Math.floor(behind / 8);
}

/** Milliseconds between two reveal steps. */
export const REVEAL_MS = 45;
