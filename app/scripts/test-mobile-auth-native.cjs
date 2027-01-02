/** Native state machines with virtual time, connections, keys and microphone permission. No sockets or credentials. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { spawnSync } = require('node:child_process');
if (process.platform !== 'darwin') { console.log('native auth fixtures require the macOS Swift compiler'); process.exit(0); }
const root = path.join(__dirname, '..');
const link = fs.readFileSync(path.join(root, 'modules/link/ios/LinkCore.swift'), 'utf8');
const pairing = link.slice(link.indexOf('public enum LinkPairing'), link.indexOf('// MARK: - the tunnel'));
const talk = fs.readFileSync(path.join(root, 'modules/talk/ios/DivanTalkModule.swift'), 'utf8');
function body(text, marker) {
  const start = text.indexOf('{', text.indexOf(marker));
  let depth = 1, end = start + 1;
  for (; depth && end < text.length; end++) { if (text[end] === '{') depth++; if (text[end] === '}') depth--; }
  assert.equal(depth, 0);
  return text.slice(start + 1, end - 1).replace(/^\s*\([^\n]*?\) in/, '');
}
const line = fs.readFileSync(path.join(root, 'modules/talk/ios/TalkLine.swift'), 'utf8');
const clipboard = fs.readFileSync(path.join(root, 'modules/secret-clipboard/ios/SecretClipboardModule.swift'), 'utf8');
const source = String.raw`
import Foundation
public struct LinkError: Error { let code: String; let description: String; init(_ c: String, _ d: String) { code = c; description = d } }
public struct LinkRoute { let fp: String; var tunnel: String? = nil }
public final class DispatchWorkItem {
  var cancelled = false
  let run: () -> Void
  init(block: @escaping () -> Void) { run = block }
  func cancel() { cancelled = true }
}
public struct Clock { static func now() -> Clock { Clock() }; static func + (a: Clock, b: Int) -> Clock { a } }
public final class DispatchQueue {
  var items: [DispatchWorkItem] = []
  init(label: String = "fixture") {}
  func async(execute: () -> Void) { execute() }
  func sync<T>(execute: () -> T) -> T { execute() }
  func asyncAfter(deadline: Clock, execute: DispatchWorkItem) { items.append(execute) }
  func expire() { let due = items; items = []; for item in due where !item.cancelled { item.run() } }
}
final class NWConnection {
  enum Completion { case contentProcessed((Error?) -> Void) }
  var reader: ((Data?, Int?, Bool, Error?) -> Void)?
  var writer: ((Error?) -> Void)?
  var cancelled = false
  func cancel() { cancelled = true }
  func receive(minimumIncompleteLength: Int, maximumLength: Int, completion: @escaping (Data?, Int?, Bool, Error?) -> Void) { reader = completion }
  func send(content: Data, completion: Completion) { if case .contentProcessed(let f) = completion { writer = f } }
  func answer() { reader?(Data("{\"ok\":true,\"cert\":\"ZHVtbXk=\",\"token\":\"dummy\"}\n".utf8), nil, false, nil) }
}
enum LinkKeys {
  static var dropped = 0, kept = 0
  static func make(_ fp: String) throws -> (Data, Data) { (Data(), Data()) }
  static func drop(_ tag: Data) { dropped += 1 }
  static func keep(_ fp: String, cert: Data, for tag: Data) throws { kept += 1 }
}
final class LinkBridge {
  static var owners = 0
  static func acquire(_ name: String) -> LinkBridge { owners += 1; return LinkBridge() }
  func release() { Self.owners -= 1 }
}
final class LinkDial {
  static var last: LinkDial?
  var callback: ((NWConnection?) -> Void)?
  var cancelled = false
  init(route: LinkRoute, identity: Int?, queue: DispatchQueue, bridge: LinkBridge?) { Self.last = self }
  func start(_ f: @escaping (NWConnection?) -> Void) { callback = f }
  func cancel() { cancelled = true; let f = callback; callback = nil; f?(nil) }
  func connected(_ c: NWConnection) { let f = callback; callback = nil; f?(c) }
}
` + pairing + String.raw`
let queue = DispatchQueue()
let route = LinkRoute(fp: "dummy", tunnel: "fixture.invalid")
var outcomes: [Result<[String: Any], LinkError>] = []
func reset() { assert(LinkBridge.owners == 0); outcomes = []; LinkKeys.dropped = 0; LinkKeys.kept = 0 }
func begin() { LinkPairing.pair(route: route, code: "dummy", queue: queue) { outcomes.append($0) } }
reset(); begin(); queue.expire()
assert(outcomes.count == 1 && LinkKeys.dropped == 1 && LinkDial.last!.cancelled)
reset(); begin()
let silent = NWConnection(); LinkDial.last!.connected(silent); silent.writer?(nil)
queue.expire(); silent.answer(); silent.writer?(nil)
assert(outcomes.count == 1 && LinkKeys.dropped == 1 && LinkKeys.kept == 0 && silent.cancelled)
reset(); begin()
let good = NWConnection(); LinkDial.last!.connected(good); good.writer?(nil); good.answer()
queue.expire(); good.answer()
assert(outcomes.count == 1 && LinkKeys.dropped == 0 && LinkKeys.kept == 1 && good.cancelled)
reset(); begin()
let writing = NWConnection(); LinkDial.last!.connected(writing); queue.expire(); writing.writer?(nil)
assert(outcomes.count == 1 && writing.cancelled && LinkKeys.dropped == 1 && writing.reader == nil)

assert(LinkBridge.owners == 0)

final class Promise {
  var code: String?, value: Int?
  func reject(_ c: String, _ detail: String) { code = c }
  func resolve(_ n: Int) { value = n }
}
final class AVAudioSession {
  static let shared = AVAudioSession()
  static func sharedInstance() -> AVAudioSession { shared }
  var permission: ((Bool) -> Void)?
  func requestRecordPermission(_ f: @escaping (Bool) -> Void) { permission = f }
}
final class TalkLine {
  struct Options {
    let url: String; let kind: String; let chatId: String?; let lang: String; let audioFile: String?
    var mode: String = "call"; var muted: Bool = false; var speaker: Bool = true
  }
  static var starts = 0, replacements = 0, last: TalkLine?
  let id: Int
  let ended = false
  var muted: Bool, speaker: Bool
  init(id: Int, options: Options, events: @escaping (Int) -> Void) {
    self.id = id; self.muted = options.muted; self.speaker = options.speaker; Self.last = self
  }
  func setMuted(_ on: Bool) { muted = on }
  func setSpeaker(_ on: Bool) { speaker = on }
  func replaced() { Self.replacements += 1 }
  func start() { Self.starts += 1 }
}
final class TalkFixture {
` + talk.slice(talk.indexOf('  private let q'), talk.indexOf('  private func current')) + `
  func sendEvent(_ name: String, _ event: Int) {}
  func allowed(_ on: Bool) { ${body(talk, 'Function("setStartAllowed")')} }
  func background() { ${body(talk, 'OnAppEntersBackground')} }
  func setMuted(_ on: Bool) { ${body(talk, 'Function("setMuted")')} }
  func setSpeaker(_ on: Bool) { ${body(talk, 'Function("setSpeaker")')} }
  func start(_ options: [String: Any], _ promise: Promise) { ${body(talk, 'AsyncFunction("start")')} }
}
` + String.raw`
let module = TalkFixture(), options: [String: Any] = ["url": "ws://dummy.invalid/talk"]
let locked = Promise(); module.start(options, locked)
assert(locked.code == "cancelled" && TalkLine.starts == 0)
module.allowed(true)
let pending = Promise(); module.start(options, pending)
module.allowed(false); module.allowed(true)
AVAudioSession.shared.permission?(true)
assert(pending.code == "cancelled" && TalkLine.starts == 0)
let fresh = Promise(); module.start(["url": "ws://dummy.invalid/talk", "muted": false, "speaker": true], fresh)
module.setMuted(true); module.setSpeaker(false)
AVAudioSession.shared.permission?(true)
assert(fresh.value == 1 && TalkLine.starts == 1 && TalkLine.last?.muted == true && TalkLine.last?.speaker == false)
module.background()
assert(TalkLine.replacements == 0 && TalkLine.starts == 1)
let behind = Promise(); module.start(options, behind)
assert(behind.code == "cancelled" && TalkLine.starts == 1)
// Dictation is a tap on the chat screen: the call screen's gate, shut here
// since the app went to the background, is not its gate, nor is the call's mute.
let dictating = Promise(); module.start(["url": "ws://dummy.invalid/talk", "mode": "dictate"], dictating)
AVAudioSession.shared.permission?(true)
assert(dictating.value == 2 && TalkLine.starts == 2 && TalkLine.replacements == 1 && TalkLine.last?.muted == false)

final class UIPasteboard {
  static let general = UIPasteboard()
  static let typeAutomatic = "text"
  enum Option: Hashable { case localOnly, expirationDate }
  var items: [[String: String]] = [], options: [Option: Any] = [:]
  func setItems(_ items: [[String: String]], options: [Option: Any]) { self.items = items; self.options = options }
}
func copy(_ value: String) {
` + body(clipboard, 'AsyncFunction("copy")') + String.raw`
}
struct PlayoutFixture { let speaking = true }
final class PlayedFixture {
  var bumpMs = 0, clockZero: Double = 0
  let playout = PlayoutFixture()
  var phase = "speaking", messages: [[String: Any]] = []
  func retune() {}
  func setPhase(_ next: String) { phase = next }
  func sendJSON(_ message: [String: Any]) { messages.append(message) }
  func played() {
    let u = 7, outLatency = 0.01
` + body(line, 'for u in r.played') + String.raw`
  }
}
let playedClock = PlayedFixture()
playedClock.played()
assert(playedClock.messages[0]["utt"] as? Int == 7)
assert(playedClock.messages[0]["t_ms"] == nil)
playedClock.clockZero = ProcessInfo.processInfo.systemUptime - 2
playedClock.played()
let playedMs = playedClock.messages[1]["t_ms"] as! Int
assert(playedMs >= 2000 && playedMs < 2500)

let before = Date(); copy("dummy secret")
assert(UIPasteboard.general.items == [["text": "dummy secret"]])
assert(UIPasteboard.general.options[.localOnly] as? Bool == true)
let expiry = UIPasteboard.general.options[.expirationDate] as! Date
assert(expiry.timeIntervalSince(before) >= 60 && expiry.timeIntervalSince(before) < 61)
print("native auth: Link deadline and single completion, Talk permission cancellation, local expiring clipboard passed")
`;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-mobile-auth-'));
try {
  const file = path.join(dir, 'main.swift'), binary = path.join(dir, 'fixtures');
  fs.writeFileSync(file, source);
  const build = spawnSync('swiftc', ['-module-cache-path', path.join(dir, 'cache'), file, '-o', binary], { encoding: 'utf8', timeout: 60000 });
  assert.equal(build.status, 0, build.stderr || String(build.error));
  const run = spawnSync(binary, [], { encoding: 'utf8', timeout: 10000 });
  assert.equal(run.status, 0, run.stderr || String(run.error));
  process.stdout.write(run.stdout);
} finally { fs.rmSync(dir, { recursive: true, force: true }); }
