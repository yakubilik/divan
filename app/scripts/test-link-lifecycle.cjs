/** Native ownership with fake listeners/legs only: no sockets, keys or hosts. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
if (process.platform !== 'darwin') { console.log('Link lifecycle fixtures need the macOS Swift compiler'); process.exit(0); }
const source = fs.readFileSync(path.join(__dirname, '../modules/link/ios/LinkCore.swift'), 'utf8');
const bridge = source.slice(source.indexOf('final class LinkBridge'), source.indexOf('/// One connection from the dial'));
const tunnel = source.slice(source.indexOf('public final class LinkTunnel'), source.indexOf('/// One connection from the app'));
const fixture = String.raw`
import Foundation
public struct LinkError: Error { init(_ code: String, _ detail: String) {} }
public struct LinkRoute { var tunnel: String? }
public final class DispatchQueue {
  init(label: String) {}
  func async(execute: () -> Void) { execute() }
}
struct NWEndpoint {
  struct Host { static func ipv4(_ ip: Int) -> Host { Host() } }
  struct Port { let rawValue: UInt16; init?(rawValue: UInt16) { self.rawValue = rawValue }; static let any = Port(rawValue: 0)! }
  static func hostPort(host: Host, port: Port) -> NWEndpoint { NWEndpoint() }
}
extension Int { static let loopback = 0 }
final class NWParameters {
  static var tcp: NWParameters { NWParameters() }
  var requiredLocalEndpoint: NWEndpoint?
  var allowLocalEndpointReuse = false
}
final class NWConnection { var cancelled = false; func cancel() { cancelled = true } }
final class NWListener {
  enum State { case ready, failed, cancelled, setup }
  static var opened = 0, closed = 0
  var state = State.setup
  var port = NWEndpoint.Port(rawValue: 40000)
  var stateUpdateHandler: ((State) -> Void)?
  var newConnectionHandler: ((NWConnection) -> Void)?
  static var latest: NWListener?
  init(using: NWParameters) throws { Self.latest = self; Self.opened += 1 }
  func start(queue: DispatchQueue) { state = .ready; stateUpdateHandler?(.ready) }
  func cancel() { if state == .cancelled { return }; Self.closed += 1; state = .cancelled; stateUpdateHandler?(.cancelled) }
}
final class LinkLeg {
  static var closed = 0
  let onClose: (LinkLeg) -> Void
  init(inbound: NWConnection, url: URL, queue: DispatchQueue, onClose: @escaping (LinkLeg) -> Void) { self.onClose = onClose }
  func start() {}
  func close() { Self.closed += 1; onClose(self) }
}
final class LinkPipe {
  let onClose: (LinkPipe) -> Void
  init(inbound: NWConnection, route: LinkRoute, queue: DispatchQueue, bridge: LinkBridge?, onClose: @escaping (LinkPipe) -> Void) { self.onClose = onClose }
  func accept() {}
  func dial(_ done: () -> Void) { done() }
  func close() { onClose(self) }
}
` + bridge + tunnel + String.raw`
let queue = DispatchQueue(label: "fixture")
let a = LinkBridge.acquire("fixture.invalid")
let b = LinkBridge.acquire("fixture.invalid")
assert(a === b)
a.port { assert($0 == 40000) }
let listener = NWListener.latest!
listener.newConnectionHandler?(NWConnection())
a.release()
assert(listener.state == .ready && LinkLeg.closed == 0)
b.release()
assert(listener.state == .cancelled && LinkLeg.closed == 1)
a.port { assert($0 == nil) }
let fresh = LinkBridge.acquire("fixture.invalid")
assert(fresh !== a)
fresh.release()
for i in 0..<40 {
  let route = LinkRoute(tunnel: "fixture-\(i).invalid")
  let first = LinkTunnel(route: route, queue: queue)
  let second = LinkTunnel(route: route, queue: queue)
  let probe = LinkBridge.acquire(route.tunnel!)
  probe.port { assert($0 == 40000) }
  let sharedListener = NWListener.latest!
  probe.release()
  first.open { if case .failure = $0 { assertionFailure() } }
  second.open { if case .failure = $0 { assertionFailure() } }
  first.close(); first.close()
  assert(sharedListener.state == .ready)
  second.close()
  assert(sharedListener.state == .cancelled)
  var rejected = false
  second.open { if case .failure = $0 { rejected = true } }
  assert(rejected)
}
assert(NWListener.opened == NWListener.closed)
print("Link lifecycle: shared ownership, last-owner listener/leg cleanup, closed-port rejection and repeated removal passed")
`;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-link-lifecycle-'));
try {
  const file = path.join(dir, 'main.swift'), binary = path.join(dir, 'fixture');
  fs.writeFileSync(file, fixture);
  const built = spawnSync('swiftc', ['-module-cache-path', path.join(dir, 'cache'), file, '-o', binary], { encoding: 'utf8', timeout: 60000 });
  assert.equal(built.status, 0, built.stderr || String(built.error));
  const ran = spawnSync(binary, [], { encoding: 'utf8', timeout: 10000 });
  assert.equal(ran.status, 0, ran.stderr || String(ran.error));
  process.stdout.write(ran.stdout);
} finally { fs.rmSync(dir, { recursive: true, force: true }); }
