import CryptoKit
import Foundation
import Network
import Security

/// The phone's end of the link door (docs/LINK.md), with nothing of React in
/// it: keys, the pinned TLS, and a listener on loopback that carries whatever
/// the app sends it to the computer.
///
/// The app speaks plain `ws://` and `http://` everywhere, through React
/// Native's socket, its fetch, its image loader and the video player, and none
/// of those can be told to trust one particular certificate. So they are not
/// asked to. They talk to `127.0.0.1`, here, and this is the only code that
/// talks to the outside: every connection it makes is TLS 1.3 to the door,
/// accepted only if the certificate is the one named when the phone paired,
/// and carrying the certificate the door signed for this phone.
/// Away from home that connection is carried by a relay or a tunnel, neither
/// of which can read it.

public struct LinkError: Error, CustomStringConvertible {
  public let code: String
  public let description: String
  init(_ code: String, _ description: String) {
    self.code = code
    self.description = description
  }
}

/// Where a computer can be found: the door's own addresses, tried first, and
/// for when none of them answers a relay, a tunnel, or both.
public struct LinkRoute {
  public let fp: String
  public let addrs: [String]
  public let relay: String?
  /// The host name a tunnel gave the computer (`wss://<name>/`).
  public let tunnel: String?

  public init(fp: String, addrs: [String], relay: String?, tunnel: String? = nil) {
    self.fp = fp.lowercased()
    self.addrs = addrs
    self.relay = (relay ?? "").isEmpty ? nil : relay
    // A name and nothing else: it is put into a URL, and it came out of a QR code.
    let name = (tunnel ?? "").lowercased()
    let plain = !name.isEmpty && name.count <= 253 && name.contains(".")
      && name.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "." || $0 == "-") }
    self.tunnel = plain ? name : nil
  }

  /// The name the relay routes on: the pin in two labels, because a label
  /// holds 63 characters and the pin is 64.
  var relayName: String {
    let i = fp.index(fp.startIndex, offsetBy: min(32, fp.count))
    return "\(fp[..<i]).\(fp[i...]).divan-link"
  }
}

func endpoint(_ text: String) -> (NWEndpoint.Host, NWEndpoint.Port)? {
  guard let colon = text.lastIndex(of: ":") else { return nil }
  let host = text[..<colon].trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
  guard !host.isEmpty, let n = UInt16(text[text.index(after: colon)...]),
        let port = NWEndpoint.Port(rawValue: n) else { return nil }
  return (NWEndpoint.Host(host), port)
}

// MARK: - keys

/// This phone's key and certificate for one computer, in the keychain.
///
/// The key is made in the Secure Enclave where there is one, so it cannot be
/// read out of the phone, by this app or by a backup. It is usable after the
/// first unlock rather than only while unlocked: an incoming call has to reach
/// the computer from the lock screen. What stands between somebody holding the
/// phone and the computer is the lock on the app, not the key.
public enum LinkKeys {
  /// Every attempt at pairing has a key of its own, and this begins its tag.
  static func prefix(_ fp: String) -> String { "dev.divan.link.\(fp)." }
  static func label(_ fp: String) -> String { "dev.divan.link.\(fp)" }

  /// A new key for this computer, beside any there was: a code that turns out
  /// to be spent must not cost the pairing that works. `keep` lets go of the
  /// others, `drop` of this one. Returns its tag, and the public half as the
  /// door wants it: the uncompressed point, 65 bytes.
  public static func make(_ fp: String) throws -> (tag: Data, point: Data) {
    let tag = Data((prefix(fp) + UUID().uuidString).utf8)
    func create(enclave: Bool) -> SecKey? {
      var priv: [String: Any] = [
        kSecAttrIsPermanent as String: true,
        kSecAttrApplicationTag as String: tag,
      ]
      var attrs: [String: Any] = [
        kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
        kSecAttrKeySizeInBits as String: 256,
      ]
      if enclave {
        guard let access = SecAccessControlCreateWithFlags(
          nil, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly, .privateKeyUsage, nil) else { return nil }
        priv[kSecAttrAccessControl as String] = access
        attrs[kSecAttrTokenID as String] = kSecAttrTokenIDSecureEnclave
      } else {
        priv[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
      }
      attrs[kSecPrivateKeyAttrs as String] = priv
      return SecKeyCreateRandomKey(attrs as CFDictionary, nil)
    }
    // A simulator has no enclave.
    guard let key = create(enclave: true) ?? create(enclave: false),
          let pub = SecKeyCopyPublicKey(key),
          let point = SecKeyCopyExternalRepresentation(pub, nil) as Data? else {
      throw LinkError("key", "could not make a key for this computer")
    }
    return (tag, point)
  }

  /// Keep the certificate the door signed for the key with this tag, and let
  /// go of whatever this computer had before. Nothing is let go of until the
  /// new pair is whole: until then the old one still works.
  public static func keep(_ fp: String, cert der: Data, for tag: Data) throws {
    guard let cert = SecCertificateCreateWithData(nil, der as CFData) else {
      throw LinkError("cert", "the computer answered with something that is not a certificate")
    }
    func point(_ key: SecKey?) -> Data? { key.flatMap { SecKeyCopyExternalRepresentation($0, nil) as Data? } }
    guard let mine = keys(fp).first(where: { $0.tag == tag })?.key,
          let want = point(SecKeyCopyPublicKey(mine)), point(SecCertificateCopyKey(cert)) == want else {
      throw LinkError("cert", "the certificate is not for this phone's key")
    }
    let oldCerts = certificates(fp).filter { (SecCertificateCopyData($0) as Data) != der }
    let status = SecItemAdd([
      kSecClass as String: kSecClassCertificate,
      kSecValueRef as String: cert,
      kSecAttrLabel as String: label(fp),
      kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
    ] as CFDictionary, nil)
    guard status == errSecSuccess || status == errSecDuplicateItem else {
      throw LinkError("cert", "could not keep the certificate (\(status))")
    }
    for old in keys(fp) where old.tag != tag { drop(old.tag) }
    for old in oldCerts {
      SecItemDelete([kSecClass as String: kSecClassCertificate, kSecValueRef as String: old] as CFDictionary)
    }
  }

  /// One key, by its tag: that of a pairing that came to nothing.
  public static func drop(_ tag: Data) {
    SecItemDelete([
      kSecClass as String: kSecClassKey,
      kSecAttrApplicationTag as String: tag,
    ] as CFDictionary)
  }

  static func keys(_ fp: String) -> [(tag: Data, key: SecKey)] {
    var out: CFTypeRef?
    let status = SecItemCopyMatching([
      kSecClass as String: kSecClassKey,
      kSecReturnRef as String: true,
      kSecReturnAttributes as String: true,
      kSecMatchLimit as String: kSecMatchLimitAll,
    ] as CFDictionary, &out)
    guard status == errSecSuccess, let all = out as? [[String: Any]] else { return [] }
    let begin = Data(prefix(fp).utf8)
    return all.compactMap { item in
      guard let tag = item[kSecAttrApplicationTag as String] as? Data, tag.starts(with: begin),
            let ref = item[kSecValueRef as String] else { return nil }
      return (tag, ref as! SecKey)
    }
  }

  static func certificates(_ fp: String) -> [SecCertificate] {
    var out: CFTypeRef?
    let status = SecItemCopyMatching([
      kSecClass as String: kSecClassCertificate,
      kSecAttrLabel as String: label(fp),
      kSecReturnRef as String: true,
      kSecMatchLimit as String: kSecMatchLimitAll,
    ] as CFDictionary, &out)
    guard status == errSecSuccess else { return [] }
    return out as? [SecCertificate] ?? []
  }

  /// The key and certificate together, as TLS wants them. Found by looking
  /// for the identity whose certificate is ours: the keychain pairs a
  /// certificate with its key by itself, and has no query that names both.
  public static func identity(_ fp: String) -> SecIdentity? {
    let mine = Set(certificates(fp).map { SecCertificateCopyData($0) as Data })
    if mine.isEmpty { return nil }
    var out: CFTypeRef?
    let status = SecItemCopyMatching([
      kSecClass as String: kSecClassIdentity,
      kSecReturnRef as String: true,
      kSecMatchLimit as String: kSecMatchLimitAll,
    ] as CFDictionary, &out)
    guard status == errSecSuccess, let all = out as? [SecIdentity] else { return nil }
    for identity in all {
      var cert: SecCertificate?
      if SecIdentityCopyCertificate(identity, &cert) == errSecSuccess, let cert,
         mine.contains(SecCertificateCopyData(cert) as Data) {
        return identity
      }
    }
    return nil
  }

  public static func forget(_ fp: String) {
    for one in keys(fp) { drop(one.tag) }
    SecItemDelete([
      kSecClass as String: kSecClassCertificate,
      kSecAttrLabel as String: label(fp),
    ] as CFDictionary)
  }
}

// MARK: - dialling

/// One TLS connection to the door, direct, through the relay or through the
/// tunnel, whichever is ready first. The door's own addresses get a head
/// start: at home they answer in milliseconds and nothing else is asked.
final class LinkDial {
  static let relayHeadStart: TimeInterval = 0.4
  static let limit: TimeInterval = 10

  private let route: LinkRoute
  private let identity: SecIdentity?
  private let bridge: LinkBridge?
  private let queue: DispatchQueue
  private let expected: Int
  private var tries: [NWConnection] = []
  private var failed = 0
  private var finished = false
  private var done: ((NWConnection?) -> Void)?

  init(route: LinkRoute, identity: SecIdentity?, queue: DispatchQueue, bridge: LinkBridge?) {
    self.route = route
    self.identity = identity
    self.bridge = bridge
    self.queue = queue
    self.expected = route.addrs.compactMap(endpoint).count + (route.relay.flatMap(endpoint) == nil ? 0 : 1)
      + (route.tunnel == nil ? 0 : 1)
  }

  /// Runs on `queue`, and calls back on it, once.
  func start(_ done: @escaping (NWConnection?) -> Void) {
    self.done = done
    let direct = route.addrs.compactMap(endpoint)
    let relay = route.relay.flatMap(endpoint)
    if expected == 0 { return finish(nil) }
    for (host, port) in direct { attempt(host, port, serverName: nil) }
    if let (host, port) = relay {
      let wait = direct.isEmpty ? 0 : Self.relayHeadStart
      queue.asyncAfter(deadline: .now() + wait) { [weak self] in
        guard let self, !self.finished else { return }
        self.attempt(host, port, serverName: self.route.relayName)
      }
    }
    if let bridge {
      // The same head start, and the same TLS: the bridge is a local port
      // whose far end is the door, by way of the tunnel.
      let wait = direct.isEmpty ? 0 : Self.relayHeadStart
      queue.asyncAfter(deadline: .now() + wait) { [weak self] in
        guard let self, !self.finished else { return }
        bridge.port { [weak self] port in
          self?.queue.async {
            guard let self, !self.finished else { return }
            guard let port, let local = NWEndpoint.Port(rawValue: port) else {
              self.failed += 1
              if self.failed >= self.expected { self.finish(nil) }
              return
            }
            self.attempt(.ipv4(.loopback), local, serverName: nil)
          }
        }
      }
    }
    queue.asyncAfter(deadline: .now() + Self.limit) { [weak self] in self?.finish(nil) }
  }

  private func attempt(_ host: NWEndpoint.Host, _ port: NWEndpoint.Port, serverName: String?) {
    let conn = NWConnection(host: host, port: port, using: parameters(serverName: serverName))
    tries.append(conn)
    conn.stateUpdateHandler = { [weak self, weak conn] state in
      guard let self, let conn else { return }
      switch state {
      case .ready:
        self.finish(conn)
      case .failed, .cancelled:
        self.failed += 1
        if self.failed >= self.expected { self.finish(nil) }
      case .waiting:
        // No route there from this network. Nothing will change in the time
        // a dial is given, so it counts as an answer: no.
        conn.cancel()
      default:
        break
      }
    }
    conn.start(queue: queue)
  }

  /// Nobody is waiting any more. The answer, that there is none, is still given.
  func cancel() { finish(nil) }

  private func finish(_ winner: NWConnection?) {
    if finished { return }
    finished = true
    for c in tries where c !== winner {
      c.stateUpdateHandler = nil
      c.cancel()
    }
    winner?.stateUpdateHandler = nil
    tries = []
    let done = self.done
    self.done = nil
    done?(winner)
  }

  private func parameters(serverName: String?) -> NWParameters {
    let tls = NWProtocolTLS.Options()
    let sec = tls.securityProtocolOptions
    sec_protocol_options_set_min_tls_protocol_version(sec, .TLSv13)
    if let serverName { sec_protocol_options_set_tls_server_name(sec, serverName) }
    if let identity, let local = sec_identity_create(identity) {
      sec_protocol_options_set_local_identity(sec, local)
    }
    let pin = route.fp
    // The whole check. No authority, no name and no date is consulted: the
    // certificate is the one whose hash was in the pairing code, or it is not.
    sec_protocol_options_set_verify_block(sec, { _, trust, complete in
      let ref = sec_trust_copy_ref(trust).takeRetainedValue()
      guard let chain = SecTrustCopyCertificateChain(ref) as? [SecCertificate], let leaf = chain.first else {
        return complete(false)
      }
      let seen = SHA256.hash(data: SecCertificateCopyData(leaf) as Data)
        .map { String(format: "%02x", $0) }.joined()
      complete(seen == pin)
    }, queue)
    let tcp = NWProtocolTCP.Options()
    tcp.noDelay = true
    tcp.connectionTimeout = Int(Self.limit)
    tcp.enableKeepalive = true
    tcp.keepaliveIdle = 30
    return NWParameters(tls: tls, tcp: tcp)
  }
}

/// Reads a connection for as long as it lasts, from before there is anywhere
/// to send what it says. Reading early is how an app that gave up is noticed:
/// a connection nobody reads does not report that its far end has closed.
final class LinkFeed {
  /// What is kept for a far side that is not there yet; the rest waits in the kernel.
  static let early = 65536

  private let src: NWConnection
  private let ended: () -> Void
  private var kept = Data()
  private var reading = false
  private var stopped = false
  private var writing = 0
  private var over = false
  private var send: ((Data, @escaping (Bool) -> Void) -> Void)?

  /// `ended` is called when the connection has, after what it said was sent.
  init(_ src: NWConnection, initial: Data = Data(), over: Bool = false, ended: @escaping () -> Void) {
    self.src = src
    self.kept = initial
    self.over = over
    self.ended = ended
  }

  func start() {
    if !over, kept.count < Self.early { read() }
  }
  func stop() { stopped = true; send = nil; kept = Data() }

  /// Somewhere to send it. One write, and only then the next read: what the
  /// far side cannot take yet stays in the kernel rather than piling up here.
  func join(_ send: @escaping (Data, @escaping (Bool) -> Void) -> Void) {
    if stopped { return }
    self.send = send
    let first = kept
    kept = Data()
    if first.isEmpty {
      if over { ended() } else { read() }
    } else {
      pass(first)
    }
  }

  private func pass(_ data: Data) {
    writing += 1
    send?(data) { [weak self] ok in
      guard let self, !self.stopped else { return }
      self.writing -= 1
      if !ok { self.ended() } else if !self.over { self.read() } else if self.writing == 0 { self.ended() }
    }
  }

  private func read() {
    if reading || stopped { return }
    reading = true
    src.receive(minimumIncompleteLength: 1, maximumLength: Self.early) { [weak self] data, _, complete, error in
      guard let self, !self.stopped else { return }
      self.reading = false
      self.over = complete || error != nil
      guard let data, !data.isEmpty else {
        if !self.over { self.read() } else if self.writing == 0 { self.ended() }
        return
      }
      if self.send != nil { return self.pass(data) }
      if self.over { return self.ended() }
      self.kept.append(data)
      if self.kept.count < Self.early { self.read() }
    }
  }
}

// MARK: - through a tunnel

/// A local port whose far end is the door, by way of a tunnel (docs/LINK.md).
///
/// A tunnel carries a WebSocket and not a bare connection, and the system's
/// TLS cannot be laid over one. So it is not asked to: the dial above makes
/// its pinned TLS connection to this port, as it would to the door, and each
/// connection here is joined to a WebSocket to the tunnel, a frame for every
/// read. The TLS of that WebSocket is to the tunnel's edge and trusts what the
/// system trusts. The one that matters is inside it and ends at the door.
final class LinkBridge {
  private static var all: [String: LinkBridge] = [:]
  private static let lock = NSLock()

  /// Pairing operations and open tunnels each own one reference.
  static func acquire(_ name: String) -> LinkBridge {
    lock.lock()
    defer { lock.unlock() }
    if let have = all[name] { have.owners += 1; return have }
    let made = LinkBridge(name: name)
    all[name] = made
    return made
  }

  private let name: String
  private var owners = 1 // protected by the registry lock
  private var closed = false // confined to queue
  private let url: URL?
  private let queue: DispatchQueue
  private var listener: NWListener?
  private var port: UInt16 = 0
  private var asking: [(UInt16?) -> Void] = []
  private var legs: [ObjectIdentifier: LinkLeg] = [:]
  private var suspended = false

  private init(name: String) {
    self.name = name
    url = URL(string: "wss://\(name)/")
    queue = DispatchQueue(label: "dev.divan.link.bridge")
  }

  func release() {
    Self.lock.lock()
    guard owners > 0 else { Self.lock.unlock(); return }
    owners -= 1
    let last = owners == 0
    if last, Self.all[name] === self { Self.all[name] = nil }
    Self.lock.unlock()
    if last { queue.async { self.close() } }
  }

  private func close() {
    guard !closed else { return }
    closed = true
    listener?.stateUpdateHandler = nil
    listener?.newConnectionHandler = nil
    listener?.cancel()
    listener = nil
    port = 0
    for leg in Array(legs.values) { leg.close() }
    legs = [:]
    answer(nil)
  }

  /// The app went to the background. iOS takes a suspended app's listening
  /// sockets without telling the listener, whose state stays `.ready` while
  /// every connection to its port is refused, so it is not trusted again:
  /// the next `port` opens a new one.
  static func suspendAll() {
    lock.lock()
    let bridges = Array(all.values)
    lock.unlock()
    for bridge in bridges { bridge.queue.async { bridge.suspended = true } }
  }

  /// The port, opening the listener if it is not open, or if the app has
  /// been in the background since it was. Calls back on the bridge's own queue.
  func port(_ done: @escaping (UInt16?) -> Void) {
    queue.async {
      guard !self.closed, self.url != nil else { return done(nil) }
      if let listener = self.listener, listener.state == .ready, self.port != 0, !self.suspended {
        return done(self.port)
      }
      self.asking.append(done)
      if self.asking.count == 1 { self.listen() }
    }
  }

  private func answer(_ port: UInt16?) {
    let asking = self.asking
    self.asking = []
    for done in asking { done(port) }
  }

  private func listen() {
    listener?.cancel()
    listener = nil
    port = 0
    suspended = false
    let params = NWParameters.tcp
    params.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
    guard let url, let listener = try? NWListener(using: params) else { return answer(nil) }
    self.listener = listener
    listener.stateUpdateHandler = { [weak self, weak listener] state in
      guard let self, let listener, self.listener === listener else { return }
      switch state {
      case .ready:
        self.port = listener.port?.rawValue ?? 0
        self.answer(self.port == 0 ? nil : self.port)
      case .failed, .cancelled:
        self.listener = nil
        self.port = 0
        listener.cancel()
        self.answer(nil)
      default:
        break
      }
    }
    listener.newConnectionHandler = { [weak self] inbound in
      guard let self, !self.closed else { return inbound.cancel() }
      let leg = LinkLeg(inbound: inbound, url: url, queue: self.queue) { [weak self] leg in
        self?.legs[ObjectIdentifier(leg)] = nil
      }
      self.legs[ObjectIdentifier(leg)] = leg
      leg.start()
    }
    listener.start(queue: queue)
  }
}

/// One connection from the dial, joined to one WebSocket to the tunnel.
final class LinkLeg {
  /// A tunnel's edge lets go of a WebSocket that has been silent for 100
  /// seconds. The computer pings too; this is the phone's own word.
  static let ping: TimeInterval = 25
  /// A frame from the computer is one read of the door's, 64 KiB at most.
  static let frameMax = 1 << 20

  private let inbound: NWConnection
  private let ws: NWConnection
  private let queue: DispatchQueue
  private let onClose: (LinkLeg) -> Void
  private var feed: LinkFeed?
  private var pings: DispatchSourceTimer?
  private var joined = false
  private var closed = false

  init(inbound: NWConnection, url: URL, queue: DispatchQueue, onClose: @escaping (LinkLeg) -> Void) {
    self.inbound = inbound
    self.queue = queue
    self.onClose = onClose
    let tcp = NWProtocolTCP.Options()
    tcp.noDelay = true
    tcp.connectionTimeout = Int(LinkDial.limit)
    let params = NWParameters(tls: NWProtocolTLS.Options(), tcp: tcp)
    let options = NWProtocolWebSocket.Options()
    options.autoReplyPing = true
    options.maximumMessageSize = Self.frameMax
    params.defaultProtocolStack.applicationProtocols.insert(options, at: 0)
    ws = NWConnection(to: .url(url), using: params)
  }

  func start() {
    inbound.stateUpdateHandler = { [weak self] state in
      switch state {
      case .failed, .cancelled: self?.close()
      default: break
      }
    }
    ws.stateUpdateHandler = { [weak self] state in
      guard let self else { return }
      switch state {
      case .ready:
        if self.joined { return }
        self.joined = true
        self.feed?.join { [weak self] data, done in
          guard let self else { return done(false) }
          self.ws.send(content: data, contentContext: self.frame(.binary), isComplete: true,
                       completion: .contentProcessed { done($0 == nil) })
        }
        self.down()
        let timer = DispatchSource.makeTimerSource(queue: self.queue)
        timer.schedule(deadline: .now() + Self.ping, repeating: Self.ping)
        timer.setEventHandler { [weak self] in
          guard let self, !self.closed else { return }
          self.ws.send(content: Data(), contentContext: self.frame(.ping), isComplete: true, completion: .idempotent)
        }
        timer.resume()
        self.pings = timer
      case .waiting, .failed, .cancelled:
        // No way to the tunnel from this network, or it went. The dial is
        // told by its connection ending, and counts that as an answer: no.
        self.close()
      default:
        break
      }
    }
    let feed = LinkFeed(inbound) { [weak self] in self?.close() }
    self.feed = feed
    inbound.start(queue: queue)
    feed.start()
    ws.start(queue: queue)
  }

  private func frame(_ opcode: NWProtocolWebSocket.Opcode) -> NWConnection.ContentContext {
    NWConnection.ContentContext(identifier: "link", metadata: [NWProtocolWebSocket.Metadata(opcode: opcode)])
  }

  private func down() {
    ws.receiveMessage { [weak self] data, context, _, error in
      guard let self, !self.closed else { return }
      let meta = context?.protocolMetadata(definition: NWProtocolWebSocket.definition) as? NWProtocolWebSocket.Metadata
      if let data, !data.isEmpty, meta?.opcode == .binary {
        self.inbound.send(content: data, completion: .contentProcessed { [weak self] sendError in
          guard let self else { return }
          if sendError != nil { return self.close() }
          self.down()
        })
      } else if error != nil || context == nil || meta?.opcode == .close || meta?.opcode == .text {
        // The computer has finished. Everything before this was written, in
        // order; the dial is told there is no more and hangs up itself, which
        // ends this. If it never does, this ends anyway.
        self.inbound.send(content: nil, contentContext: .finalMessage, isComplete: true,
                          completion: .contentProcessed { [weak self] _ in
          guard let self else { return }
          self.queue.asyncAfter(deadline: .now() + 5) { [weak self] in self?.close() }
        })
      } else {
        self.down()   // a pong, or an empty frame
      }
    }
  }

  func close() {
    if closed { return }
    closed = true
    feed?.stop()
    pings?.cancel()
    pings = nil
    inbound.stateUpdateHandler = nil
    ws.stateUpdateHandler = nil
    inbound.cancel()
    ws.cancel()
    onClose(self)
  }
}

// MARK: - pairing

public enum LinkPairing {
  /// Spend a pairing code: make a key, send its public half with the code,
  /// keep the certificate that comes back. The answer is the door's own JSON
  /// (`device_id`, `token`, `name`, `port`), less the certificate.
  public static func pair(route: LinkRoute, code: String, queue: DispatchQueue,
                          done: @escaping (Result<[String: Any], LinkError>) -> Void) {
    queue.async {
      let tag: Data, point: Data
      do { (tag, point) = try LinkKeys.make(route.fp) } catch {
        return done(.failure(error as? LinkError ?? LinkError("key", "\(error)")))
      }
      let bridge = route.tunnel.map(LinkBridge.acquire)
      let dial = LinkDial(route: route, identity: nil, queue: queue, bridge: bridge)
      var connection: NWConnection?
      var finished = false
      var timeout: DispatchWorkItem?
      func finish(_ result: Result<[String: Any], LinkError>) {
        guard !finished else { return }
        finished = true
        timeout?.cancel()
        timeout = nil
        dial.cancel()
        connection?.cancel()
        connection = nil
        bridge?.release()
        if case .failure = result { LinkKeys.drop(tag) }
        done(result)
      }
      let deadline = DispatchWorkItem {
        finish(.failure(LinkError("timeout", "pairing did not finish in time")))
      }
      timeout = deadline
      queue.asyncAfter(deadline: .now() + 20, execute: deadline)
      dial.start { conn in
        guard !finished else { conn?.cancel(); return }
        guard let conn else {
          return finish(.failure(LinkError(
            "unreachable", "the computer did not answer, or is not the one this code is for")))
        }
        connection = conn
        let ask: [String: Any] = ["code": code, "pub": point.base64EncodedString()]
        var line = (try? JSONSerialization.data(withJSONObject: ask)) ?? Data()
        line.append(0x0a)
        var got = Data()
        func fail(_ e: LinkError) { finish(.failure(e)) }
        func read() {
          guard !finished else { return }
          conn.receive(minimumIncompleteLength: 1, maximumLength: 16384) { data, _, complete, error in
            guard !finished else { return }
            if let data { got.append(data) }
            if let end = got.firstIndex(of: 0x0a) {
              guard var answer = (try? JSONSerialization.jsonObject(with: got[..<end])) as? [String: Any] else {
                return fail(LinkError("answer", "the computer's answer could not be read"))
              }
              guard answer["ok"] as? Bool == true,
                    let cert = (answer["cert"] as? String).flatMap({ Data(base64Encoded: $0) }) else {
                return fail(LinkError(answer["error"] as? String ?? "refused", "the computer refused this code"))
              }
              do { try LinkKeys.keep(route.fp, cert: cert, for: tag) } catch {
                return fail(error as? LinkError ?? LinkError("cert", "\(error)"))
              }
              answer["cert"] = nil
              answer["ok"] = nil
              return finish(.success(answer))
            }
            if complete || error != nil || got.count > 16384 {
              return fail(LinkError("answer", "the computer closed the connection without answering"))
            }
            read()
          }
        }
        conn.send(content: line, completion: .contentProcessed { error in
          guard !finished else { return }
          if error != nil { return fail(LinkError("unreachable", "the connection to the computer was lost")) }
          read()
        })
      }
    }
  }
}

// MARK: - the tunnel

/// A listener on loopback for one computer. Every connection the app makes to
/// it is given a TLS connection of its own to the door, and the two are joined.
public final class LinkTunnel {
  /// Dials in flight at once; the rest wait their turn. The door gives one
  /// source six places for connections that have proved nothing yet and shows
  /// the oldest out for a seventh. An app opening a screen makes more sockets
  /// than that in one go, and through a relay or a tunnel, where a handshake
  /// takes a second, the ones shown out were this phone's own.
  static let dialsAtOnce = 4

  public let route: LinkRoute
  private let queue: DispatchQueue
  private var listener: NWListener?
  private var pipes: [ObjectIdentifier: LinkPipe] = [:]
  private var waiting: [LinkPipe] = []
  private var dialling = 0
  private var bridge: LinkBridge?
  private var closed = false
  private var suspended = false
  public private(set) var port: UInt16 = 0
  public private(set) var secret: String = LinkTunnel.makeSecret()

  public static func makeSecret() -> String {
    var bytes = [UInt8](repeating: 0, count: 16)
    if SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess {
      return bytes.map { String(format: "%02x", $0) }.joined()
    }
    return UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
  }

  /// What `/.divan-link?nonce=…` answers on `port`, bound to that port so a
  /// proof from one listener never stands in for another port.
  public static func proof(secret: String, port: UInt16, nonce: String) -> String {
    SHA256.hash(data: Data("\(secret):\(port):\(nonce)".utf8))
      .map { String(format: "%02x", $0) }.joined()
  }

  public init(route: LinkRoute, queue: DispatchQueue) {
    self.route = route
    self.queue = queue
    self.bridge = route.tunnel.map(LinkBridge.acquire)
  }

  /// Runs on `queue`. The app went to the background: let go of the listener
  /// and its port at once so the next `open` binds a fresh port with a fresh
  /// proof secret.
  public func suspend() {
    suspended = true
    listener?.stateUpdateHandler = nil
    listener?.newConnectionHandler = nil
    listener?.cancel()
    listener = nil
    port = 0
    secret = Self.makeSecret()
  }

  /// Runs on `queue`. The port the app should dial while this listener is live,
  /// or a fresh one when none is.
  public func open(_ done: @escaping (Result<UInt16, LinkError>) -> Void) {
    guard !closed else { return done(.failure(LinkError("closed", "the tunnel was closed"))) }
    if let listener, listener.state == .ready, port != 0, !suspended { return done(.success(port)) }
    suspended = false
    port = 0
    guard let old = listener else { return listen(done) }
    listener = nil
    var waited = false
    old.stateUpdateHandler = { [weak self] state in
      guard let self, !waited else { return }
      switch state {
      case .cancelled, .failed:
        waited = true
        self.listen(done)
      default:
        break
      }
    }
    old.cancel()
  }

  private func listen(_ done: @escaping (Result<UInt16, LinkError>) -> Void) {
    guard !closed else { return done(.failure(LinkError("closed", "the tunnel was closed"))) }
    let params = NWParameters.tcp
    // Loopback only, on an unused port chosen by the kernel (`allowLocalEndpointReuse`
    // stays false), and proved to the app before any token is sent to it.
    params.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
    guard let listener = try? NWListener(using: params) else {
      return done(.failure(LinkError("listen", "could not open a local port")))
    }
    self.listener = listener
    var answered = false
    listener.stateUpdateHandler = { [weak self, weak listener] state in
      guard let self, let listener else { return }
      if self.closed {
        listener.cancel()
        if !answered { answered = true; done(.failure(LinkError("closed", "the tunnel was closed"))) }
        return
      }
      switch state {
      case .ready:
        if answered { return }
        guard let assigned = listener.port?.rawValue, assigned != 0 else {
          answered = true
          listener.cancel()
          return done(.failure(LinkError("listen", "could not open a local port")))
        }
        answered = true
        self.listener = listener
        self.port = assigned
        self.secret = Self.makeSecret()
        done(.success(self.port))
      case .failed, .cancelled:
        if self.listener === listener { self.listener = nil; self.port = 0 }
        if answered { return }
        answered = true
        listener.cancel()
        done(.failure(LinkError("listen", "could not open a local port")))
      default:
        break
      }
    }
    listener.newConnectionHandler = { [weak self, weak listener] inbound in
      guard let self, let listener, self.listener === listener, !self.closed else { return inbound.cancel() }
      let port = self.port
      let secret = self.secret
      let pipe = LinkPipe(inbound: inbound, route: self.route, queue: self.queue, bridge: self.bridge) { [weak self] pipe in
        self?.pipes[ObjectIdentifier(pipe)] = nil
        self?.waiting.removeAll { $0 === pipe }
      }
      self.pipes[ObjectIdentifier(pipe)] = pipe
      pipe.accept(proof: { nonce in Self.proof(secret: secret, port: port, nonce: nonce) }) { [weak self, weak pipe] in
        guard let self, let pipe, !self.closed else { pipe?.close(); return }
        self.waiting.append(pipe)
        self.next()
      }
    }
    listener.start(queue: queue)
  }

  private func next() {
    while !closed, dialling < Self.dialsAtOnce, !waiting.isEmpty {
      let pipe = waiting.removeFirst()
      dialling += 1
      pipe.dial { [weak self] in
        guard let self else { return }
        self.dialling -= 1
        self.next()
      }
    }
  }

  public func close() {
    guard !closed else { return }
    closed = true
    listener?.cancel()
    listener = nil
    waiting = []
    for pipe in Array(pipes.values) { pipe.close() }
    pipes = [:]
    bridge?.release()
    bridge = nil
  }
}

/// One connection from the app, joined to one connection to the door.
final class LinkPipe {
  private static let probePrefix = Data("GET /.divan-link?".utf8)
  private static let headerEnd = Data("\r\n\r\n".utf8)
  private static let probeLimit = 4096

  private let inbound: NWConnection
  private let route: LinkRoute
  private let bridge: LinkBridge?
  private let queue: DispatchQueue
  private let onClose: (LinkPipe) -> Void
  private var outbound: NWConnection?
  private var dial: LinkDial?
  private var feed: LinkFeed?
  private var back: LinkFeed?
  private var head = Data()
  private var closed = false

  init(inbound: NWConnection, route: LinkRoute, queue: DispatchQueue, bridge: LinkBridge?, onClose: @escaping (LinkPipe) -> Void) {
    self.inbound = inbound
    self.bridge = bridge
    self.route = route
    self.queue = queue
    self.onClose = onClose
  }

  /// Take the app's connection. The app's own ownership check (`/.divan-link`)
  /// is answered locally without dialling the computer; any other request keeps
  /// its opening bytes and calls `forward` to dial the door.
  func accept(proof: ((String) -> String)? = nil, forward: @escaping () -> Void = {}) {
    inbound.stateUpdateHandler = { [weak self] state in
      switch state {
      case .failed, .cancelled: self?.close()
      default: break
      }
    }
    inbound.start(queue: queue)
    greet(proof: proof, forward: forward)
  }

  private func greet(proof: ((String) -> String)?, forward: @escaping () -> Void) {
    if closed { return }
    inbound.receive(minimumIncompleteLength: 1, maximumLength: LinkFeed.early) { [weak self] data, _, complete, error in
      guard let self, !self.closed else { return }
      let over = complete || error != nil
      if let data, !data.isEmpty { self.head.append(data) }
      let shared = min(self.head.count, Self.probePrefix.count)
      if shared > 0, self.head.prefix(shared) != Self.probePrefix.prefix(shared) {
        let first = self.head
        self.head = Data()
        let feed = LinkFeed(self.inbound, initial: first, over: over) { [weak self] in self?.close() }
        self.feed = feed
        feed.start()
        forward()
        return
      }
      if self.head.count >= Self.probePrefix.count, let end = self.head.range(of: Self.headerEnd) {
        let header = self.head[..<end.lowerBound]
        self.head = Data()
        self.answerProbe(header, proof: proof)
        return
      }
      if over || self.head.count >= Self.probeLimit {
        self.close()
        return
      }
      self.greet(proof: proof, forward: forward)
    }
  }

  private func answerProbe(_ header: Data.SubSequence, proof: ((String) -> String)?) {
    let text = String(decoding: header, as: UTF8.self)
    let firstLine = text.split(whereSeparator: { $0 == "\r" || $0 == "\n" }).first.map(String.init) ?? ""
    let parts = firstLine.split(separator: " ")
    var nonce = ""
    if parts.count >= 2, let items = URLComponents(string: String(parts[1]))?.queryItems {
      nonce = items.first(where: { $0.name == "nonce" })?.value ?? ""
    }
    let valid = !nonce.isEmpty && nonce.count <= 128
      && nonce.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) }
    let reply: Data
    if valid, let token = proof?(nonce) {
      let body = Data("{\"proof\":\"\(token)\"}".utf8)
      reply = Data(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
        + "Content-Length: \(body.count)\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n").utf8) + body
    } else {
      reply = Data("HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".utf8)
    }
    inbound.send(content: reply, contentContext: .finalMessage, isComplete: true,
                 completion: .contentProcessed { [weak self] _ in self?.close() })
  }

  /// Dial the door and join the two. `dialled` is called once, on the queue,
  /// when the dial has its answer either way.
  func dial(_ dialled: @escaping () -> Void) {
    // The app gave up while this waited its turn; or there is no certificate,
    // and without one there is nothing to dial with: the door would take this
    // for a phone that wants to pair.
    guard !closed, let identity = LinkKeys.identity(route.fp) else {
      close()
      return queue.async(execute: dialled)
    }
    let dial = LinkDial(route: route, identity: identity, queue: queue, bridge: bridge)
    self.dial = dial
    dial.start { [weak self] conn in
      dialled()
      guard let self else { conn?.cancel(); return }
      self.dial = nil
      guard let conn, !self.closed else { conn?.cancel(); return self.close() }
      self.outbound = conn
      conn.stateUpdateHandler = { [weak self] state in
        switch state {
        case .failed, .cancelled: self?.close()
        default: break
        }
      }
      let back = LinkFeed(conn) { [weak self] in self?.close() }
      self.back = back
      self.feed?.join { data, done in
        conn.send(content: data, completion: .contentProcessed { done($0 == nil) })
      }
      back.join { [weak self] data, done in
        guard let self else { return done(false) }
        self.inbound.send(content: data, completion: .contentProcessed { done($0 == nil) })
      }
    }
  }

  func close() {
    if closed { return }
    closed = true
    feed?.stop()
    back?.stop()
    inbound.stateUpdateHandler = nil
    outbound?.stateUpdateHandler = nil
    // Called off, not dropped: whoever counts dials in flight is told.
    dial?.cancel()
    dial = nil
    inbound.cancel()
    outbound?.cancel()
    onClose(self)
  }
}
