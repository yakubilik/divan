/** The call's audio engine (modules/call/ios/VoiceEngine.swift) on Apple's own voice processing, in a booted
 *  iOS simulator. Not part of `npm test`: it needs a Mac with Xcode, a booted simulator, and a person who has
 *  allowed the simulator this Mac's microphone (macOS asks once, for SimulatorTrampoline). What is heard is
 *  counted, never kept.
 *
 *    node scripts/sim-voice-engine.cjs [--device booted] [--engine <VoiceEngine.swift of another commit> --old]
 *
 *  What it holds the engine to: with the voice-processing engine stopped by its own configuration change
 *  (which iOS posts at every such start), two queued seconds are played to the end, the microphone arrives,
 *  and the main thread is never held up.
 */
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const arg = (name, or) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : or; };
const device = arg('--device', 'booted');
const old = process.argv.includes('--old');
const mod = path.join(__dirname, '../modules/call/ios');
const files = [path.join(__dirname, 'fixtures/voice-engine-sim/main.swift'), arg('--engine', path.join(mod, 'VoiceEngine.swift'))];
if (!old) files.push(path.join(mod, 'CallRecovery.swift'));
const ID = 'dev.divan.voice-engine-sim';
const run = (cmd, args) => execFileSync(cmd, args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] });

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-voice-engine-'));
const app = path.join(dir, 'Bench.app');
try {
  fs.mkdirSync(app);
  fs.writeFileSync(path.join(app, 'Info.plist'), `<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>${ID}</string><key>CFBundleExecutable</key><string>Bench</string>
<key>CFBundlePackageType</key><string>APPL</string><key>CFBundleVersion</key><string>1</string><key>CFBundleShortVersionString</key><string>1</string>
<key>UILaunchScreen</key><dict/><key>UIApplicationSceneManifest</key><dict><key>UIApplicationSupportsMultipleScenes</key><false/></dict><key>NSMicrophoneUsageDescription</key><string>Counting microphone frames.</string></dict></plist>`);
  const sdk = run('xcrun', ['--sdk', 'iphonesimulator', '--show-sdk-path']).trim();
  const main = path.join(dir, 'main.swift');
  fs.copyFileSync(files[0], main);
  run('xcrun', ['-sdk', 'iphonesimulator', 'swiftc', '-suppress-warnings', '-sdk', sdk, '-target', `${process.arch === 'arm64' ? 'arm64' : 'x86_64'}-apple-ios15.1-simulator`,
    ...(old ? ['-DOLD'] : []), '-o', path.join(app, 'Bench'), main, ...files.slice(1)]);
  run('codesign', ['-s', '-', '-f', app]);
  run('xcrun', ['simctl', 'install', device, app]);
  run('xcrun', ['simctl', 'privacy', device, 'grant', 'microphone', ID]);
  const out = run('xcrun', ['simctl', 'launch', '--console-pty', '--terminate-running-process', device, ID]);
  const line = /RESULT (\{.*\})/.exec(out);
  if (!line) throw new Error(`the bench said nothing: ${out.slice(-600)}`);
  const r = JSON.parse(line[1]);
  console.log(JSON.stringify(r));
  const checks = [
    [`the two queued items are played to the end (${r.done}/2)`, r.done === 2],
    [`the microphone arrives: ${r.mic_frames} frames of 50 ms in 7 s`, r.mic_frames >= 100],
    [`the engine is not given up on (${r.failed}) and starts (${r.error || 'ok'})`, !r.failed && !r.error],
    [`the configuration changes settle (${r.config_changes})`, r.config_changes <= 4],
    [`the main thread is not held up (worst ${r.worst_gap_ms} ms)`, r.worst_gap_ms <= 100],
  ];
  let bad = 0;
  for (const [name, ok] of checks) { console.log((ok ? '  ok    ' : '  FAIL  ') + name); if (!ok) bad++; }
  process.exitCode = bad ? 1 : 0;
} finally {
  try { run('xcrun', ['simctl', 'uninstall', device, ID]); } catch {}
  fs.rmSync(dir, { recursive: true, force: true });
}
