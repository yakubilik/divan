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

public struct LinkError: Error, CustomStringConvertible {
  public let code: String
  public let description: String
  init(_ code: String, _ description: String) {
    self.code = code
    self.description = description
  }
}

/// Where a computer can be found: the door's own addresses, tried first, and
/// the relay for when none of them answers.
public struct LinkRoute {
  public let fp: String
  public let addrs: [String]
  public let relay: String?

  public init(fp: String, addrs: [String], relay: String?) {
    self.fp = fp.lowercased()
    self.addrs = addrs
    self.relay = (relay ?? "").isEmpty ? nil : relay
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
  static func tag(_ fp: String) -> Data { Data("dev.divan.link.\(fp)".utf8) }
  static func label(_ fp: String) -> String { "dev.divan.link.\(fp)" }

  /// A new key for this computer, replacing any there was. Returns the public
  /// half as the door wants it: the uncompressed point, 65 bytes.
  public static func make(_ fp: String) throws -> Data {
    forget(fp)
    func create(enclave: Bool) -> SecKey? {
      var priv: [String: Any] = [
        kSecAttrIsPermanent as String: true,
        kSecAttrApplicationTag as String: tag(fp),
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
    return point
  }

  /// Keep the certificate the door signed, beside the key it is for.
  public static func keep(_ fp: String, cert der: Data) throws {
    guard let cert = SecCertificateCreateWithData(nil, der as CFData) else {
      throw LinkError("cert", "the computer answered with something that is not a certificate")
    }
    let status = SecItemAdd([
      kSecClass as String: kSecClassCertificate,
      kSecValueRef as String: cert,
      kSecAttrLabel as String: label(fp),
      kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
    ] as CFDictionary, nil)
    guard status == errSecSuccess || status == errSecDuplicateItem else {
      throw LinkError("cert", "could not keep the certificate (\(status))")
    }
  }

  static func certificate(_ fp: String) -> SecCertificate? {
    var out: CFTypeRef?
    let status = SecItemCopyMatching([
      kSecClass as String: kSecClassCertificate,
      kSecAttrLabel as String: label(fp),
      kSecReturnRef as String: true,
      kSecMatchLimit as String: kSecMatchLimitOne,
    ] as CFDictionary, &out)
    guard status == errSecSuccess, let ref = out else { return nil }
    return (ref as! SecCertificate)
  }

  /// The key and certificate together, as TLS wants them. Found by looking
  /// for the identity whose certificate is ours: the keychain pairs a
  /// certificate with its key by itself, and has no query that names both.
  public static func identity(_ fp: String) -> SecIdentity? {
    guard let mine = certificate(fp) else { return nil }
    let want = SecCertificateCopyData(mine) as Data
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
         (SecCertificateCopyData(cert) as Data) == want {
        return identity
      }
    }
    return nil
  }

  public static func forget(_ fp: String) {
    SecItemDelete([
      kSecClass as String: kSecClassKey,
      kSecAttrApplicationTag as String: tag(fp),
    ] as CFDictionary)
    SecItemDelete([
      kSecClass as String: kSecClassCertificate,
      kSecAttrLabel as String: label(fp),
    ] as CFDictionary)
  }
}

// MARK: - dialling

/// One TLS connection to the door, direct or through the relay, whichever is
/// ready first. The door's own addresses get a head start: at home they
/// answer in milliseconds and the relay is never asked.
final class LinkDial {
  static let relayHeadStart: TimeInterval = 0.4
  static let limit: TimeInterval = 10

  private let route: LinkRoute
  private let identity: SecIdentity?
  private let queue: DispatchQueue
  private let expected: Int
  private var tries: [NWConnection] = []
  private var failed = 0
  private var finished = false
  private var done: ((NWConnection?) -> Void)?

  init(route: LinkRoute, identity: SecIdentity?, queue: DispatchQueue) {
    self.route = route
    self.identity = identity
    self.queue = queue
    self.expected = route.addrs.compactMap(endpoint).count + (route.relay.flatMap(endpoint) == nil ? 0 : 1)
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

// MARK: - pairing

public enum LinkPairing {
  /// Spend a pairing code: make a key, send its public half with the code,
  /// keep the certificate that comes back. The answer is the door's own JSON
  /// (`device_id`, `token`, `name`, `port`), less the certificate.
  public static func pair(route: LinkRoute, code: String, queue: DispatchQueue,
                          done: @escaping (Result<[String: Any], LinkError>) -> Void) {
    queue.async {
      let point: Data
      do { point = try LinkKeys.make(route.fp) } catch {
        return done(.failure(error as? LinkError ?? LinkError("key", "\(error)")))
      }
      let dial = LinkDial(route: route, identity: nil, queue: queue)
      dial.start { conn in
        _ = dial   // held until it has answered
        guard let conn else {
          LinkKeys.forget(route.fp)
          return done(.failure(LinkError(
            "unreachable", "the computer did not answer, or is not the one this code is for")))
        }
        let ask: [String: Any] = ["code": code, "pub": point.base64EncodedString()]
        var line = (try? JSONSerialization.data(withJSONObject: ask)) ?? Data()
        line.append(0x0a)
        var got = Data()
        func fail(_ e: LinkError) {
          conn.cancel()
          LinkKeys.forget(route.fp)
          done(.failure(e))
        }
        func read() {
          conn.receive(minimumIncompleteLength: 1, maximumLength: 16384) { data, _, complete, error in
            if let data { got.append(data) }
            if let end = got.firstIndex(of: 0x0a) {
              guard var answer = (try? JSONSerialization.jsonObject(with: got[..<end])) as? [String: Any] else {
                return fail(LinkError("answer", "the computer's answer could not be read"))
              }
              guard answer["ok"] as? Bool == true,
                    let cert = (answer["cert"] as? String).flatMap({ Data(base64Encoded: $0) }) else {
                return fail(LinkError(answer["error"] as? String ?? "refused", "the computer refused this code"))
              }
              do { try LinkKeys.keep(route.fp, cert: cert) } catch {
                return fail(error as? LinkError ?? LinkError("cert", "\(error)"))
              }
              conn.cancel()
              answer["cert"] = nil
              answer["ok"] = nil
              return done(.success(answer))
            }
            if complete || error != nil || got.count > 16384 {
              return fail(LinkError("answer", "the computer closed the connection without answering"))
            }
            read()
          }
        }
        conn.send(content: line, completion: .contentProcessed { error in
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
  public let route: LinkRoute
  private let queue: DispatchQueue
  private var listener: NWListener?
  private var pipes: [ObjectIdentifier: LinkPipe] = [:]
  public private(set) var port: UInt16 = 0

  public init(route: LinkRoute, queue: DispatchQueue) {
    self.route = route
    self.queue = queue
  }

  /// Runs on `queue`. The port the app should dial, the same one as last time
  /// when it can be had: addresses built from it are already on screen.
  public func open(_ done: @escaping (Result<UInt16, LinkError>) -> Void) {
    if let listener, listener.state == .ready, port != 0 { return done(.success(port)) }
    listener?.cancel()
    listener = nil
    listen(on: port, fallback: port != 0, done)
  }

  private func listen(on wanted: UInt16, fallback: Bool, _ done: @escaping (Result<UInt16, LinkError>) -> Void) {
    let params = NWParameters.tcp
    // Loopback only. Another app on this phone can still dial it, and gets
    // what a tailnet neighbour gets: a daemon that asks for a token.
    params.acceptLocalOnly = true
    params.allowLocalEndpointReuse = true
    params.requiredLocalEndpoint = .hostPort(
      host: .ipv4(.loopback), port: NWEndpoint.Port(rawValue: wanted) ?? .any)
    guard let listener = try? NWListener(using: params) else {
      return done(.failure(LinkError("listen", "could not open a local port")))
    }
    var answered = false
    listener.stateUpdateHandler = { [weak self, weak listener] state in
      guard let self, let listener else { return }
      switch state {
      case .ready:
        if answered { return }
        answered = true
        self.listener = listener
        self.port = listener.port?.rawValue ?? 0
        done(.success(self.port))
      case .failed, .cancelled:
        if answered { return }
        answered = true
        listener.cancel()
        // The old port is taken or gone: any port will do, and the app is
        // told which.
        if fallback { return self.listen(on: 0, fallback: false, done) }
        done(.failure(LinkError("listen", "could not open a local port")))
      default:
        break
      }
    }
    listener.newConnectionHandler = { [weak self] inbound in
      guard let self else { return inbound.cancel() }
      let pipe = LinkPipe(inbound: inbound, route: self.route, queue: self.queue) { [weak self] pipe in
        self?.pipes[ObjectIdentifier(pipe)] = nil
      }
      self.pipes[ObjectIdentifier(pipe)] = pipe
      pipe.start()
    }
    listener.start(queue: queue)
  }

  public func close() {
    listener?.cancel()
    listener = nil
    for pipe in pipes.values { pipe.close() }
    pipes = [:]
  }
}

/// One connection from the app, joined to one connection to the door.
final class LinkPipe {
  private let inbound: NWConnection
  private let route: LinkRoute
  private let queue: DispatchQueue
  private let onClose: (LinkPipe) -> Void
  private var outbound: NWConnection?
  private var dial: LinkDial?
  private var closed = false

  init(inbound: NWConnection, route: LinkRoute, queue: DispatchQueue, onClose: @escaping (LinkPipe) -> Void) {
    self.inbound = inbound
    self.route = route
    self.queue = queue
    self.onClose = onClose
  }

  func start() {
    inbound.stateUpdateHandler = { [weak self] state in
      switch state {
      case .failed, .cancelled: self?.close()
      default: break
      }
    }
    inbound.start(queue: queue)
    // Without the certificate there is nothing to dial with: the door would
    // take this for a phone that wants to pair.
    guard let identity = LinkKeys.identity(route.fp) else { return close() }
    let dial = LinkDial(route: route, identity: identity, queue: queue)
    self.dial = dial
    dial.start { [weak self] conn in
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
      self.pump(from: self.inbound, to: conn)
      self.pump(from: conn, to: self.inbound)
    }
  }

  /// One read, one write, and only then the next read: what the far side
  /// cannot take yet stays in the kernel rather than piling up here.
  private func pump(from src: NWConnection, to dst: NWConnection) {
    src.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, complete, error in
      guard let self, !self.closed else { return }
      if let data, !data.isEmpty {
        dst.send(content: data, completion: .contentProcessed { [weak self] sendError in
          guard let self else { return }
          if sendError != nil || complete || error != nil { return self.close() }
          self.pump(from: src, to: dst)
        })
      } else if complete || error != nil {
        self.close()
      } else {
        self.pump(from: src, to: dst)
      }
    }
  }

  func close() {
    if closed { return }
    closed = true
    inbound.stateUpdateHandler = nil
    outbound?.stateUpdateHandler = nil
    inbound.cancel()
    outbound?.cancel()
    onClose(self)
  }
}
