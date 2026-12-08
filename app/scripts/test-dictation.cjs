/** Dictation into the text box, checked without a phone (src/dictation.ts).
 *
 *  The audio is the call's native module and is timed against a daemon with
 *  daemon/scripts/dictate_phone.py. What is here is what the box shows: the
 *  final phrases in the order spoken after what was typed, the preview of the
 *  phrase still being spoken after them, revealed a word at a time, and above
 *  all that a final word, once on screen, is never rewritten. That last one
 *  is checked over thousands of made-up dictations, not only the cases below.
 *
 *  Run: node scripts/test-dictation.cjs
 */
const path = require('path');
require('sucrase/register');

const D = require(path.join(__dirname, '..', 'src', 'dictation.ts'));
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const checks = [];

// ── the words ────────────────────────────────────────────────────────────────
let d = D.NOTHING_DICTATED;
d = D.withWords(d, { n: 1, text: 'open the', final: false });
d = D.withWords(d, { n: 1, text: 'open the branch', final: false });
checks.push(['a preview is replaced by the next one of the same phrase',
  eq(D.dictatedParts(d), { stable: '', live: 'open the branch' })]);
d = D.withWords(d, { n: 1, text: 'Open the branch.', final: true });
checks.push(['the final takes the preview’s place', eq(D.dictatedParts(d), { stable: 'Open the branch.', live: '' })]);
d = D.withWords(d, { n: 1, text: 'Something else.', final: true });
d = D.withWords(d, { n: 1, text: 'late preview', final: false });
checks.push(['a final is never rewritten, by a second final or a late preview',
  eq(D.dictatedParts(d), { stable: 'Open the branch.', live: '' })]);
d = D.withWords(d, { n: 2, text: 'then run', final: false });
checks.push(['the next phrase’s preview follows the finals', D.dictatedText('', d).text === 'Open the branch. then run']);
d = D.withWords(d, { n: 2, text: '', final: true });
checks.push(['a phrase heard as no words leaves nothing behind', D.dictatedText('', d).text === 'Open the branch.']);
d = D.withWords(d, { n: 3, text: ', and the tests', final: true });
checks.push(['a phrase that starts with punctuation joins without a space',
  D.dictatedText('', d).text === 'Open the branch., and the tests']);

const typed = D.dictatedText('Note:', D.withWords(D.NOTHING_DICTATED, { n: 1, text: 'hello', final: true }));
checks.push(['what was typed before the tap stays in front, and is part of what never changes',
  typed.text === 'Note: hello' && typed.stable === 'Note: hello']);
checks.push(['a typed newline stays a newline',
  D.dictatedText('List\n', D.withWords(D.NOTHING_DICTATED, { n: 1, text: 'one', final: true })).text === 'List\none']);

let stale = D.withWords(D.NOTHING_DICTATED, { n: 2, text: 'second', final: true });
stale = D.withWords(stale, { n: 1, text: 'first preview', final: false });
checks.push(['a preview older than the newest final is not shown', D.dictatedParts(stale).live === '']);

// ── the reveal ───────────────────────────────────────────────────────────────
checks.push(['the reveal adds one word at a time',
  D.revealStep('', 'one two three') === 'one'
  && D.revealStep('one', 'one two three') === 'one two'
  && D.revealStep('one two', 'one two three') === 'one two three'
  && D.revealStep('one two three', 'one two three') === 'one two three']);
checks.push(['a word the next preview worded differently changes in place, and the next word follows',
  D.revealStep('payment page', 'payment pages are') === 'payment pages are'
  && D.revealStep('Open The Payment', 'Open the payment page') === 'Open the payment page']);
checks.push(['a capital or a comma that comes and goes types nothing out again',
  D.revealStep('Then open the branch and', 'then open the branch, and deploy') === 'then open the branch, and deploy']);
checks.push(['a preview the final shortened is cut back',
  D.revealStep('run the tests now please', 'run the tests.') === 'run the tests.']);
checks.push(['a long final catches up several words a step',
  D.revealPace('', 'a b c d e f g h i j k l m n o p q') === 3 && D.revealPace('a b', 'a b c') === 1]);

// ── finalised words are never rewritten: thousands of made-up dictations ───
// A tiny seeded generator, so a failure is the same failure every run.
let seed = 7;
// The high bits: an LCG's low bits repeat every few draws.
const rnd = (n) => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return (seed >>> 12) % n; };
const VOCAB = ['open', 'the', 'branch', 'and', 'run', 'tests', 'then', 'deploy', 'it,', 'please.', 'okay?', 'now'];
const phrase = (k) => Array.from({ length: k }, () => VOCAB[rnd(VOCAB.length)]).join(' ');
let violations = 0;
let ended = 0;
let locks = 0;      // finals seen whole on screen: the property is about these
for (let trial = 0; trial < 2000; trial++) {
  const before = ['', 'Note:', 'List\n', 'typed '][rnd(4)];
  let state = D.NOTHING_DICTATED;
  let shown = before;
  let lockedFinal = before;          // the longest final text seen whole on screen
  const phrases = 1 + rnd(4);
  const events = [];
  for (let n = 1; n <= phrases; n++) {
    const words = 1 + rnd(8);
    const final = phrase(words);
    for (let k = 1; k < words; k++) {
      // previews grow, and sometimes are worded differently from the final
      events.push({ n, text: rnd(3) ? final.split(' ').slice(0, k).join(' ') : phrase(k), final: false });
    }
    events.push({ n, text: rnd(10) ? final : '', final: true });
  }
  for (const ev of events) {
    state = D.withWords(state, ev);
    const { text, stable } = D.dictatedText(before, state);
    if (!text.startsWith(stable)) violations++;
    // a few reveal steps between messages, as the screen's timer would take
    for (let s = rnd(4); s > 0; s--) {
      shown = D.revealStep(shown, text, D.revealPace(shown, text));
      if (!shown.startsWith(lockedFinal)) violations++;
      if (shown.startsWith(stable) && stable.length > lockedFinal.length) { lockedFinal = stable; locks++; }
    }
    if (!text.startsWith(lockedFinal)) violations++;
  }
  const { text } = D.dictatedText(before, state);
  for (let s = 0; s < 200 && shown !== text; s++) {
    shown = D.revealStep(shown, text, D.revealPace(shown, text));
    if (!shown.startsWith(lockedFinal)) violations++;
  }
  if (shown === text && !D.dictatedParts(state).live) ended++;
}
checks.push(['over 2000 made-up dictations, no final word once shown is ever rewritten', violations === 0 && locks > 1000]);
checks.push(['and every one ends showing exactly its finals', ended === 2000]);

let failed = 0;
for (const [name, ok] of checks) {
  console.log(`${ok ? '✓' : '✗'} ${name}`);
  if (!ok) failed++;
}
if (failed) { console.error(`${failed} failed`); process.exit(1); }
console.log('ok — dictation');
