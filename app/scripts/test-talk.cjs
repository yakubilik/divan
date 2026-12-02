/** The call's screen logic, checked without a phone (src/talk.ts).
 *
 *  The audio is native and is tested on a device and against the daemon
 *  (daemon/scripts/talk_calls.py). What is here is the little the screen
 *  decides for itself: where the call's socket is, which lines of the
 *  conversation stay on screen, and how a number is written.
 *
 *  Run: node scripts/test-talk.cjs
 */
const path = require('path');
require('sucrase/register');

const T = require(path.join(__dirname, '..', 'src', 'talk.ts'));
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const checks = [];

checks.push(
  ['the call dials the chat socket’s address, on its own path, with the token and nothing else',
    T.talkUrl('ws://100.64.1.2:8790/ws?token=abc%2F1&parts=1') === 'ws://100.64.1.2:8790/talk?token=abc%2F1'
    && T.talkUrl('ws://127.0.0.1:51234/ws?token=t') === 'ws://127.0.0.1:51234/talk?token=t'
    && T.talkUrl('wss://divan.example.com:443/ws?token=t&parts=1') === 'wss://divan.example.com:443/talk?token=t'],
);

let lines = [];
lines = T.withCaption(lines, { who: 'divan', text: 'I am' });
lines = T.withCaption(lines, { who: 'divan', text: 'I am listening.' });
checks.push(['a line still being said is replaced by its longer self, not repeated',
  eq(lines.map((l) => l.text), ['I am listening.']) && lines[0].open]);
lines = T.withCaption(lines, { who: 'divan', text: 'I am listening.', final: true });
lines = T.withCaption(lines, { who: 'you', text: 'what is running', final: true });
lines = T.withCaption(lines, { who: 'divan', text: 'Two chats.' });
checks.push(['finished lines stay, each side on its own line',
  eq(lines.map((l) => [l.who, l.text, l.open]),
    [['divan', 'I am listening.', false], ['you', 'what is running', false], ['divan', 'Two chats.', true]])]);
lines = T.withCaption(lines, { who: 'divan', text: 'Two chats.', final: true });
lines = T.withCaption(lines, { who: 'you', text: 'mm', dropped: 'low_confidence' });
lines = T.withCaption(lines, { who: 'you', text: 'stop the first one', final: true });
checks.push(['something heard and set aside is marked, and the next thing said takes its place',
  eq(lines.map((l) => l.text), ['I am listening.', 'what is running', 'Two chats.', 'stop the first one'])
  && !lines[3].dropped]);
checks.push(['an empty caption changes nothing', T.withCaption(lines, { who: 'you', text: '  ' }) === lines]);
for (let i = 0; i < 10; i++) lines = T.withCaption(lines, { who: i % 2 ? 'you' : 'divan', text: `line ${i}`, final: true });
checks.push(['only the last few lines are kept', lines.length === T.TALK_LINES && lines[lines.length - 1].text === 'line 9']);

checks.push(
  ['numbers read as a person would say them',
    T.talkMs(812) === '812 ms' && T.talkMs(1440) === '1.4 s' && T.talkMs(null) === '–'
    && T.talkClock(7) === '0:07' && T.talkClock(760) === '12:40'],
);

let failed = 0;
for (const [label, ok] of checks) {
  if (!ok) failed++;
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${label}`);
}
console.log(`\n${checks.length - failed}/${checks.length} checks`);
process.exit(failed ? 1 : 0);
