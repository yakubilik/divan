/** The native half of a call that can be checked without a phone: when its audio is restarted and when it is
 *  given up (modules/call/ios/CallRecovery.swift, compiled and run on the Mac), and the rules of
 *  VoiceEngine.swift that the fault of 2026-12-01 broke. The engine itself, on Apple's voice processing, is
 *  scripts/sim-voice-engine.cjs.
 *
 *  Run: node scripts/test-call-native.cjs. Without swiftc (Linux CI) the compiled part says SKIP.
 */
const { execFileSync, spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const ios = path.join(__dirname, '../modules/call/ios');
const checks = [];
const check = (name, ok) => checks.push([name, !!ok]);

const src = fs.readFileSync(path.join(ios, 'VoiceEngine.swift'), 'utf8');
/** A function's body, by its first line. */
const body = (head) => {
  const at = src.indexOf(head);
  if (at < 0) return '';
  let depth = 0;
  for (let i = src.indexOf('{', at); i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}' && --depth === 0) return src.slice(at, i + 1);
  }
  return '';
};
const build = body('private func build() throws');
const observer = build.slice(build.indexOf('.AVAudioEngineConfigurationChange'), build.indexOf('do { try run()'));
check('a configuration change is handed to the engine\'s queue and asked about, not answered in the notification with another engine',
  /queue\.async/.test(observer) && /trouble\(/.test(observer) && !/build\(/.test(observer) && !/queue: \.main/.test(src));
check('a restart starts the engine there is; a new one is only built when that did not help',
  /if engine != nil, recovery\.sameEngine[\s\S]*?try run\(\)[\s\S]*?else[\s\S]*?try build\(\)/.test(body('private func check(_ why')));
check('starting the engine again never switches voice processing on again', !/setVoiceProcessingEnabled/.test(body('private func run() throws'))
  && (src.match(/setVoiceProcessingEnabled/g) || []).length === 1);
check('an interruption is only over when it ends or the audio could be had: `start` builds before it says so',
  (() => { const b = body('func start(callKit'); const at = b.indexOf('try self.build()'); return at > 0 && b.indexOf('interruption') > at && !/interruption\(began: false\)/.test(b); })());
check('a buffer the player says is done is only believed of an engine that runs, and dropping an engine forgets its completions',
  /guard gen == generation, engine\?\.isRunning == true/.test(body('private func finished')) && /generation \+= 1/.test(body('private func drop()')));
check('nothing named by a person or written by the system reaches JS: no port names, no localized error text',
  !/portName/.test(src) && (src.match(/localizedDescription/g) || []).length === 1);
check('the report asks nothing of the audio session: it is read while the caller waits for silence', !/AVAudioSession\.sharedInstance/.test(body('func report()')));
check('the engine is not started or stopped on the main thread',
  !/AsyncFunction\("voice(Start|Stop)"\)[\s\S]{0,400}?\.runOnQueue\(\.main\)\s*\n\s*(?:AsyncFunction|\/\/\/|Function)/.test(
    fs.readFileSync(path.join(ios, 'RacCallModule.swift'), 'utf8').split('Function("voicePlay")')[0]));

if (spawnSync('swiftc', ['--version']).status !== 0) {
  check('call recovery: SKIP, no swiftc on this machine', true);
} else {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-call-recovery-'));
  try {
    const bin = path.join(dir, 'recovery');
    const main = path.join(dir, 'main.swift');
    fs.copyFileSync(path.join(__dirname, 'fixtures/call-recovery/main.swift'), main);
    execFileSync('swiftc', ['-o', bin, main, path.join(ios, 'CallRecovery.swift')], { stdio: 'pipe' });
    for (const line of execFileSync(bin, { encoding: 'utf8' }).trim().split('\n')) {
      check(`call recovery: ${line.replace(/^(ok|FAIL) /, '')}`, line.startsWith('ok '));
    }
  } catch (e) {
    check(`call recovery: ${String(e.stderr || e).slice(0, 400)}`, false);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

module.exports = { checks };

if (require.main === module) {
  let bad = 0;
  for (const [name, ok] of checks) {
    console.log((ok ? '  ok    ' : '  FAIL  ') + name);
    if (!ok) bad++;
  }
  console.log(bad ? `${bad} failed` : `all ${checks.length} checks passed`);
  process.exit(bad ? 1 : 0);
}
