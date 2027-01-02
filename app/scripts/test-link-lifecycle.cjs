/** Native ownership and loopback listener proof, with fake listeners/legs in
 *  Swift and local HTTP fixtures in Node: no external sockets, keys or hosts. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

if (process.platform !== 'darwin') {
  console.log('Link lifecycle fixtures need the macOS Swift compiler');
  process.exit(0);
}

const source = fs.readFileSync(path.join(__dirname, '../modules/link/ios/LinkCore.swift'), 'utf8');
const feed = source.slice(source.indexOf('final class LinkFeed'), source.indexOf('// MARK: - through a tunnel'));
const bridge = source.slice(source.indexOf('final class LinkBridge'), source.indexOf('/// One connection from the dial'));
const tunnel = source.slice(source.indexOf('public final class LinkTunnel'), source.indexOf('/// One connection from the app'));
const pipe = source.slice(source.indexOf('final class LinkPipe'));

const fixture = String.raw`
import CryptoKit
import Foundation
import Security

public struct LinkError: Error { init(_ code: String, _ detail: String) {} }
public struct LinkRoute {
  var fp: String = "fixture"
  var tunnel: String?
  init(fp: String = "fixture", tunnel: String? = nil) { self.fp = fp; self.tunnel = tunnel }
}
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
  static var lastReuse = false
  static var tcp: NWParameters { NWParameters() }
  var requiredLocalEndpoint: NWEndpoint?
  var allowLocalEndpointReuse = false
}
final class NWConnection {
  enum State { case ready, failed, cancelled }
  enum ContentContext { case finalMessage }
  enum SendCompletion { case contentProcessed((Error?) -> Void) }
  var stateUpdateHandler: ((State) -> Void)?
  var reader: ((Data?, ContentContext?, Bool, Error?) -> Void)?
  var sent = Data()
  var cancelled = false
  func start(queue: DispatchQueue) {}
  func cancel() {
    if cancelled { return }
    cancelled = true
    stateUpdateHandler?(.cancelled)
  }
  func receive(minimumIncompleteLength: Int, maximumLength: Int,
               completion: @escaping (Data?, ContentContext?, Bool, Error?) -> Void) {
    reader = completion
  }
  func deliver(_ text: String, complete: Bool = false) {
    let cb = reader
    reader = nil
    cb?(Data(text.utf8), nil, complete, nil)
  }
  func send(content: Data?, contentContext: ContentContext = .finalMessage,
            isComplete: Bool = true, completion: SendCompletion) {
    if let content { sent.append(content) }
    if case .contentProcessed(let done) = completion { done(nil) }
  }
}
final class NWListener {
  enum State { case ready, failed, cancelled, setup }
  static var opened = 0, closed = 0
  static var nextPort: UInt16 = 40000
  var state = State.setup
  var port: NWEndpoint.Port?
  var stateUpdateHandler: ((State) -> Void)?
  var newConnectionHandler: ((NWConnection) -> Void)?
  static var latest: NWListener?
  init(using params: NWParameters) throws {
    NWParameters.lastReuse = params.allowLocalEndpointReuse
    port = NWEndpoint.Port(rawValue: Self.nextPort)
    Self.nextPort += 1
    Self.latest = self
    Self.opened += 1
  }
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
enum LinkKeys {
  static func identity(_ fp: String) -> Int? { 1 }
}
final class LinkDial {
  static var dials = 0
  static var lastOutbound: NWConnection?
  var callback: ((NWConnection?) -> Void)?
  init(route: LinkRoute, identity: Int?, queue: DispatchQueue, bridge: LinkBridge?) {}
  func start(_ done: @escaping (NWConnection?) -> Void) {
    Self.dials += 1
    let out = NWConnection()
    Self.lastOutbound = out
    callback = done
    done(out)
  }
  func cancel() { callback = nil }
}
` + feed + bridge + tunnel + pipe + String.raw`
let queue = DispatchQueue(label: "fixture")
let a = LinkBridge.acquire("fixture.invalid")
let b = LinkBridge.acquire("fixture.invalid")
assert(a === b)
a.port { assert($0 != nil) }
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
  probe.port { assert($0 != nil) }
  let sharedListener = NWListener.latest!
  probe.release()
  first.open { if case .failure = $0 { assertionFailure() } }
  assert(!NWParameters.lastReuse)
  second.open { if case .failure = $0 { assertionFailure() } }
  first.close(); first.close()
  assert(sharedListener.state == .ready)
  second.close()
  assert(sharedListener.state == .cancelled)
  var rejected = false
  second.open { if case .failure = $0 { rejected = true } }
  assert(rejected)
}

// Loopback ownership proof, background teardown and normal request forwarding.
LinkDial.dials = 0
let checked = LinkTunnel(route: LinkRoute(fp: "pin"), queue: queue)
var openedPort: UInt16 = 0
checked.open { if case .success(let p) = $0 { openedPort = p } }
assert(openedPort != 0 && !NWParameters.lastReuse)
let tunnelListener = NWListener.latest!
let openedSecret = checked.secret

let probeConn = NWConnection()
tunnelListener.newConnectionHandler?(probeConn)
probeConn.deliver("GET /.divan-link?nonce=abc123def456 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
let replyText = String(decoding: probeConn.sent, as: UTF8.self)
let wantProof = LinkTunnel.proof(secret: openedSecret, port: openedPort, nonce: "abc123def456")
assert(replyText.contains("200 OK") && replyText.contains("\"proof\":\"\(wantProof)\""))
assert(probeConn.cancelled && LinkDial.dials == 0)

let appConn = NWConnection()
tunnelListener.newConnectionHandler?(appConn)
let wsReq = "GET /ws?token=t HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
appConn.deliver(wsReq)
assert(LinkDial.dials == 1)
assert(String(decoding: LinkDial.lastOutbound?.sent ?? Data(), as: UTF8.self) == wsReq)
appConn.cancel()

checked.suspend()
assert(tunnelListener.state == .cancelled && checked.port == 0 && checked.secret != openedSecret)
var reopenedPort: UInt16 = 0
checked.open { if case .success(let p) = $0 { reopenedPort = p } }
assert(reopenedPort != 0 && reopenedPort != openedPort && !NWParameters.lastReuse)
checked.close()

assert(NWListener.opened == NWListener.closed)
print("Link lifecycle: shared ownership, listener proof, background teardown and closed-port rejection passed")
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
} finally {
  fs.rmSync(dir, { recursive: true, force: true });
}

// JavaScript side: `reach` verifies the loopback listener before handing its
// port to callers, and `suspendLinks` drops cached ports and linked retries.
(async () => {
  require('./render-chat.cjs');
  const Link = require('../modules/link');
  const { sha256Hex } = require('../src/sha256.ts');
  const Reach = require('../src/reach.ts');
  const { client } = require('../src/ws.ts');
  const { useStore } = require('../src/store.ts');

  const requests = [];
  let responder = (_req, res, _port) => {
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ proof: 'not-ours' }));
  };

  function listen() {
    return new Promise((resolve) => {
      let boundPort = 0;
      const srv = http.createServer((req, res) => {
        requests.push({ port: boundPort, url: req.url });
        responder(req, res, boundPort);
      });
      srv.listen(0, '127.0.0.1', () => {
        boundPort = srv.address().port;
        resolve({ srv, port: boundPort });
      });
    });
  }

  const a = await listen();
  const b = await listen();
  const linked = {
    id: 'linked-1', name: 'Desk', host: '', port: 0, token: 'dummy-device-token',
    link: { fp: 'f'.repeat(64), addrs: ['192.0.2.10:8792'] },
  };
  try {
    const stamp = 'd'.repeat(32);

    // A listener that does not hold this stamp (including one relaying a
    // proof signed for another port) is refused, and no token reaches it.
    Link.openLink = async () => ({ port: a.port, secret: stamp });
    responder = (req, res) => {
      const nonce = new URL(req.url, 'http://127.0.0.1').searchParams.get('nonce') ?? '';
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ proof: sha256Hex(`${stamp}:${b.port}:${nonce}`) }));
    };
    await assert.rejects(() => Reach.reach(linked), (e) => e && e.code === 'link_proof');
    assert.equal(Reach.addressOf(linked), null);
    assert(requests.every((r) => !r.url.includes(linked.token)));

    // Once the listener proves ownership of its own port, `reach` admits it.
    Link.openLink = async () => ({ port: b.port, secret: stamp });
    responder = (req, res, port) => {
      const nonce = new URL(req.url, 'http://127.0.0.1').searchParams.get('nonce') ?? '';
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ proof: sha256Hex(`${stamp}:${port}:${nonce}`) }));
    };
    const at = await Reach.reach(linked);
    assert.deepEqual(at, { host: '127.0.0.1', port: b.port });
    assert.deepEqual(Reach.addressOf(linked), { host: '127.0.0.1', port: b.port });

    // Leaving the foreground drops the cached port and stops linked retries.
    let disconnected = 0;
    const origDisconnect = client.disconnect.bind(client);
    client.disconnect = () => { disconnected += 1; origDisconnect(); };
    useStore.setState({ hosts: [linked], activeHostId: linked.id, host: linked });
    Reach.suspendLinks();
    assert.equal(Reach.addressOf(linked), null);
    assert.equal(disconnected, 1);
    client.disconnect = origDisconnect;
    client.disconnect();
  } finally {
    a.srv.close();
    b.srv.close();
  }
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
