/** Dictated words on their way into a box, as much of it as is not audio.
 *
 *  The panel's half of the phone's `app/src/dictation.ts`, by the same rules.
 *  A computer that dictates over `/talk` (docs/PROTOCOL.md, "Dictation") sends
 *  words a phrase at a time, numbered in the order spoken:
 *
 *  · `interim`: a preview of the phrase still being spoken, replaced by the next;
 *  · `final`: the phrase's text, which never changes again.
 *
 *  They are revealed a word at a time, and a word that is final, once shown,
 *  is never taken back: only the trailing preview moves. What differs from the
 *  phone is who holds the text. There the dictation owns the whole box; here a
 *  box owns its draft and draws what the dictation has not handed over yet
 *  after it (`interim` in `lib/dictate.ts`). So `Reveal` hands a final over
 *  once all of it has been shown, and holds the rest.
 *
 *  No React and no sockets here. */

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

/** What the mic adds to what is already typed.
 *
 *  Dictation arrives a phrase at a time and has to land in a sentence. The
 *  engines punctuate and capitalise their own output, so this does the one
 *  thing they cannot: decide whether a space belongs in front. A chunk that
 *  opens with punctuation is the tail of the phrase before it and takes none;
 *  anything else takes one, unless the box already ends in whitespace — a
 *  newline the person typed on purpose is left as a newline.
 */
export function appendSpeech(prev: string, chunk: string): string {
  const next = chunk.trim();
  if (!next) return prev;
  if (!prev) return next;
  if (/\s$/.test(prev)) return prev + next;
  if (/^[,.!?;:…)\]}»]/.test(next)) return prev + next;
  return `${prev} ${next}`;
}

/** The dictation after one more message from the computer. A final is taken
 *  once: a second final for the same phrase, or a preview of a phrase that is
 *  already final, changes nothing. */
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

/** The finals in order, then the previews after them. A preview of a phrase
 *  older than the newest final is stale and not shown. */
export function dictatedText(d: Dictated): string {
  const stable = d.finals.reduce((s, f) => appendSpeech(s, f.text), '');
  const last = d.finals.length ? d.finals[d.finals.length - 1].n : 0;
  return Object.keys(d.interim).map(Number).filter((n) => n > last).sort((a, b) => a - b)
    .reduce((s, n) => appendSpeech(s, d.interim[n]), stable);
}

/** One step of the word-by-word reveal, from what is shown towards `target`.
 *  Where the two agree, what is shown stays; where they part (a preview that
 *  the next one or the final worded differently), what is shown goes back to
 *  the start of that word; then `words` more words of the target appear. Since
 *  every target starts with everything final, a cut only ever reaches into a
 *  preview. */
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

/** One dictation's words, between the computer that heard them and the box. */
export class Reveal {
  /** What was heard and not handed over yet. */
  private words = NOTHING_DICTATED;
  /** The newest phrase handed over: it is the box's, and not touched again. */
  private kept = 0;
  private shown = '';

  hear(w: DictationWords): void {
    if (w.n > this.kept) this.words = withWords(this.words, w);
  }

  /** The next word or so. `keep` is the final text that is now all on screen
   *  and the box's to hold, `rest` what is drawn after the box's own text.
   *  Null when nothing moved. */
  step(): { keep: string; rest: string } | null {
    const target = dictatedText(this.words);
    if (this.shown === target && !this.words.finals.length) return null;
    this.shown = revealStep(this.shown, target, revealPace(this.shown, target));
    let keep = '';
    // What is shown is a prefix of the target, and the target starts with the
    // first final: that one is all there once the prefix is as long as it.
    for (let f = this.words.finals[0]; f && this.shown.startsWith(f.text); f = this.words.finals[0]) {
      const [{ n, text }, ...finals] = this.words.finals;
      // A preview older than what is handed over never became final.
      const interim = Object.fromEntries(Object.entries(this.words.interim).filter(([k]) => Number(k) > n));
      this.words = { finals, interim };
      this.kept = n;
      this.shown = this.shown.slice(text.length).trimStart();
      keep = appendSpeech(keep, text);
    }
    return { keep, rest: this.shown };
  }

  /** Everything heard and not handed over, previews included: the line is
   *  over, and what was heard is in the box whole. */
  all(): string {
    const text = dictatedText(this.words);
    this.words = NOTHING_DICTATED;
    this.shown = '';
    return text;
  }
}
