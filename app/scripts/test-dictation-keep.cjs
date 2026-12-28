/** What the phone keeps of a dictation until it is written down
 *  (modules/talk/ios/DictationKeep.swift), run by the macOS Swift compiler:
 *  audio leaves only behind a final phrase, a line dialled again gets the
 *  rest, and its phrases count on from the ones already in the box.
 *
 *  Run: node scripts/test-dictation-keep.cjs
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
if (process.platform !== 'darwin') { console.log('the dictation keep test needs the macOS Swift compiler'); process.exit(0); }
const code = fs.readFileSync(path.join(__dirname, '../modules/talk/ios/DictationKeep.swift'), 'utf8') + `
var k = DictationKeep()
func say(_ from: Int, _ to: Int) { for t in stride(from: from, to: to, by: 20) { k.heard([1], UInt32(t)) } }
func first() -> Int { k.frames.first.map { Int($0.t) } ?? -1 }
k.dialled()
say(0, 60_000)
precondition(k.frames.count == 3000 && first() == 0, "a minute with no words is all kept")
precondition(k.words(1, final: false, eos: nil) == 1 && first() == 0, "a preview lets go of nothing")
precondition(k.words(1, final: true, eos: 2000) == 1 && first() == 2000, "a final lets go of its own audio")
precondition(k.words(1, final: true, eos: 9000) == 1 && first() == 2000, "a final said twice lets go of nothing more")
precondition(k.words(2, final: false, eos: nil) == 2)
k.dialled()
precondition(first() == 2000 && k.frames.count == 2900, "the new line gets what was not written down")
precondition(k.words(1, final: false, eos: nil) == 2, "its first phrase is the one that was cut")
precondition(k.words(1, final: true, eos: 30_000) == 2 && first() == 30_000)
k.dialled(); k.dialled()
precondition(k.words(1, final: true, eos: nil) == 3 && k.frames.isEmpty)
say(60_000, 60_000 + DictationKeep.most * 20 + 20)
precondition(k.frames.count <= DictationKeep.most && first() > 60_000, "a microphone left on does not fill the phone")
print("ok")
`;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dictation-keep-'));
try {
  const file = path.join(dir, 'main.swift');
  fs.writeFileSync(file, code);
  const out = spawnSync('swift', [file], { encoding: 'utf8', timeout: 120000 });
  assert.equal(out.stdout.trim(), 'ok', out.stderr);
  console.log('ok — a dictation is kept until it is written down');
} finally { fs.rmSync(dir, { recursive: true, force: true }); }
