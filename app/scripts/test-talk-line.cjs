/** The native call line and its playout queue (modules/talk/ios/TalkLine.swift),
 *  compiled and run by the macOS Swift compiler against a loopback WebSocket:
 *  initial mute and speaker options, loudspeaker category routing, and a line
 *  that breaks in the middle of an answer and dials again with `resume` so
 *  that later answers play to their end.
 *
 *  Run: node scripts/test-talk-line.cjs
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { WebSocketServer } = require('ws');

if (process.platform !== 'darwin') {
  console.log('the native talk line test needs the macOS Swift compiler');
  process.exit(0);
}

const iosDir = path.join(__dirname, '../modules/talk/ios');
const keepSwift = fs.readFileSync(path.join(iosDir, 'DictationKeep.swift'), 'utf8');
const lineSwift = fs.readFileSync(path.join(iosDir, 'TalkLine.swift'), 'utf8');

// Check the iOS audio-session category options against the iOS Simulator SDK.
const simDir = fs.mkdtempSync(path.join(os.tmpdir(), 'talk-line-sim-'));
try {
  const checkIos = path.join(simDir, 'check.swift');
  fs.writeFileSync(checkIos, `
import AVFoundation
func verifyCategoryOptions() {
  let off = TalkLine(id: 1, options: .init(url: "ws://127.0.0.1:9/talk", kind: "general", lang: "en",
                                           muted: true, speaker: false, headless: true)) { _ in }
  precondition(off.isMuted && !off.isSpeakerOn)
  precondition(!off.categoryOptions.contains(.defaultToSpeaker) && off.categoryOptions.contains(.allowBluetooth))
  let on = TalkLine(id: 2, options: .init(url: "ws://127.0.0.1:9/talk", kind: "general", lang: "en",
                                          muted: false, speaker: true, headless: true)) { _ in }
  precondition(!on.isMuted && on.isSpeakerOn)
  precondition(on.categoryOptions.contains(.defaultToSpeaker) && on.categoryOptions.contains(.allowBluetooth))
}
`);
  const tc = spawnSync('xcrun', [
    '--sdk', 'iphonesimulator', 'swiftc', '-target', 'arm64-apple-ios17.0-simulator', '-typecheck',
    path.join(iosDir, 'DictationKeep.swift'), path.join(iosDir, 'TalkLine.swift'), checkIos,
  ], { encoding: 'utf8', timeout: 60000 });
  assert.equal(tc.status, 0, tc.stderr);
} finally {
  fs.rmSync(simDir, { recursive: true, force: true });
}

function voicePacket(seq, utt, samples) {
  const buf = Buffer.alloc(7 + samples.length * 2);
  buf.writeUInt8(0x02, 0);
  buf.writeUInt32BE(seq, 1);
  buf.writeUInt16BE(utt, 5);
  for (let i = 0; i < samples.length; i++) buf.writeInt16LE(samples[i], 7 + i * 2);
  return buf;
}

async function main() {
  const connections = [];
  const wss = new WebSocketServer({ host: '127.0.0.1', port: 0 });
  await new Promise((r) => wss.once('listening', r));
  const { port } = wss.address();

  let secondResolved;
  const secondPlayed = new Promise((r) => { secondResolved = r; });
  const hellos = [];
  const played = [];

  wss.on('connection', (ws) => {
    const idx = connections.length;
    connections.push(ws);
    ws.on('message', (raw, isBinary) => {
      if (isBinary) return;
      const m = JSON.parse(raw.toString('utf8'));
      if (m.t === 'hello') {
        hellos.push(m);
        if (idx === 0) {
          ws.send(JSON.stringify({ t: 'ready', call: 'call-1', codec: 'pcm16', resumed: false }));
          ws.send(JSON.stringify({ t: 'utt', utt: 1, eos_t: 100 }));
          ws.send(JSON.stringify({ t: 'state', s: 'speaking' }));
          // Send 60 ms (3 frames of 480 samples at 24 kHz) and hold, then drop the socket before utt_end or resume.
          const frame1 = Array.from({ length: 480 }, () => 4000);
          ws.send(voicePacket(1, 1, frame1));
          ws.send(voicePacket(2, 1, frame1));
          ws.send(voicePacket(3, 1, frame1));
          ws.send(JSON.stringify({ t: 'hold', utt: 1 }));
          setTimeout(() => ws.terminate(), 120);
        } else if (idx === 1) {
          ws.send(JSON.stringify({ t: 'ready', call: 'call-1', codec: 'pcm16', resumed: true }));
          setTimeout(() => {
            ws.send(JSON.stringify({ t: 'utt', utt: 2, eos_t: 200 }));
            ws.send(JSON.stringify({ t: 'state', s: 'speaking' }));
            const frame2 = Array.from({ length: 480 }, () => 8000);
            ws.send(voicePacket(4, 2, frame2));
            ws.send(voicePacket(5, 2, frame2));
            ws.send(voicePacket(6, 2, frame2));
            ws.send(JSON.stringify({ t: 'utt_end', utt: 2, cut: false }));
            ws.send(JSON.stringify({ t: 'state', s: 'listening' }));
          }, 120);
        }
      } else if (m.t === 'played') {
        played.push(m.utt);
        if (m.utt === 2) {
          ws.send(JSON.stringify({ t: 'bye', reason: 'bye' }));
          secondResolved();
        }
      }
    });
  });

  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'talk-line-'));
  try {
    const swiftFile = path.join(dir, 'main.swift');
    const binFile = path.join(dir, 'runner');
    fs.writeFileSync(swiftFile, `${keepSwift}\n${lineSwift}\n
let url = CommandLine.arguments[1]
var phases: [String] = []
let done = DispatchSemaphore(value: 0)
let opt = TalkLine.Options(url: url, kind: "general", chatId: nil, lang: "en", audioFile: nil,
                           mode: "call", muted: true, speaker: false, headless: true)
let line = TalkLine(id: 1, options: opt) { ev in
  if let t = ev["type"] as? String {
    if t == "phase", let p = ev["phase"] as? String { phases.append(p) }
    if t == "ended" { done.signal() }
  }
}
precondition(line.isMuted == true && line.isSpeakerOn == false, "initial mute and speaker options apply")
line.setSpeaker(true)
line.setMuted(false)

// Pull audio every 20 ms as the audio thread's source node does.
var renderedPeakUtterance2: Float = 0
let pull = DispatchSource.makeTimerSource(queue: DispatchQueue.global())
pull.schedule(deadline: .now() + .milliseconds(20), repeating: .milliseconds(20))
pull.setEventHandler {
  var buf = [Float](repeating: 0, count: 480)
  buf.withUnsafeMutableBufferPointer { ptr in
    line.playout.render(ptr.baseAddress!, 480, now: ProcessInfo.processInfo.systemUptime)
  }
  for s in buf where s > renderedPeakUtterance2 { renderedPeakUtterance2 = s }
}
pull.resume()
line.start()
let res = done.wait(timeout: .now() + .seconds(10))
pull.cancel()
precondition(res == .success, "line did not finish in time; phases=\\(phases)")
precondition(line.isMuted == false && line.isSpeakerOn == true, "runtime mute and speaker updates apply")
// Utterance 1 samples had amplitude 4000/32768 (~0.122); utterance 2 had 8000/32768 (~0.244).
precondition(renderedPeakUtterance2 > 0.20, "later answer was not heard after reconnect: peak=\\(renderedPeakUtterance2)")
precondition(phases.contains("reconnecting") && phases.contains("listening"), "phases=\\(phases)")
print("ok")
`);
    const comp = spawnSync('swiftc', [swiftFile, '-o', binFile], { encoding: 'utf8', timeout: 120000 });
    assert.equal(comp.status, 0, comp.stderr);

    const proc = new Promise((resolve, reject) => {
      const { spawn } = require('node:child_process');
      const child = spawn(binFile, [`ws://127.0.0.1:${port}/talk`], { stdio: ['ignore', 'pipe', 'pipe'] });
      let out = '', err = '';
      child.stdout.on('data', (d) => { out += d; });
      child.stderr.on('data', (d) => { err += d; });
      child.on('error', reject);
      child.on('close', (code) => resolve({ code, out, err }));
    });

    const [, result] = await Promise.all([
      Promise.race([secondPlayed, new Promise((_, rej) => setTimeout(() => rej(new Error('timeout waiting for utt 2')), 10000))]),
      proc,
    ]);
    assert.equal(result.code, 0, result.err);
    assert.equal(result.out.trim(), 'ok', result.err);
    assert.equal(hellos.length, 2, 'initial dial and resume dial');
    assert.equal(hellos[1].resume, 'call-1', 'second dial resumes the same call');
    assert.deepEqual(played, [2], 'broken utterance 1 is never reported as played; later utterance 2 is');
    console.log('ok — after a line breaks during an answer, later answers play to their end');
  } finally {
    wss.close();
    for (const c of connections) try { c.terminate(); } catch {}
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

main().catch((e) => { console.error(e); process.exit(1); });
