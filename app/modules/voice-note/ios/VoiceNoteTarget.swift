import Foundation
@preconcurrency import RacLink
import Security

/// The computer a recording goes to, as the app last said (src/voice-note.ts).
/// In the keychain: it carries the phone's token.
struct VoiceNoteTarget: Decodable {
  struct Link: Decodable {
    let fp: String
    let addrs: [String]
    let relay: String?
    let tunnel: String?
  }

  let host: String
  let port: Int
  let token: String
  let link: Link?
  /// The phone's remembered choices for a new chat, sent as they are.
  let chat: [String: String]
  let labels: [String: String]

  private static let item: [String: Any] = [
    kSecClass as String: kSecClassGenericPassword,
    kSecAttrService as String: "dev.divan.voice-note",
    kSecAttrAccount as String: "target",
  ]

  static func save(_ json: String?) {
    guard let data = json?.data(using: .utf8) else { SecItemDelete(item as CFDictionary); return }
    let value: [String: Any] = [
      kSecValueData as String: data,
      kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
    ]
    if SecItemUpdate(item as CFDictionary, value as CFDictionary) == errSecItemNotFound {
      SecItemAdd(item.merging(value) { $1 } as CFDictionary, nil)
    }
  }

  static func load() -> VoiceNoteTarget? {
    var out: CFTypeRef?
    let query = item.merging([kSecReturnData as String: true]) { $1 }
    guard SecItemCopyMatching(query as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
    return try? JSONDecoder().decode(VoiceNoteTarget.self, from: data)
  }

  /// Sends one recording; true once the computer has it. `id` names it, so a
  /// second try after a lost answer does not open a second chat.
  func send(_ file: URL, id: String) async -> Bool {
    var tunnel: LinkTunnel?
    let queue = DispatchQueue(label: "dev.divan.voice-note.link")
    defer { if let tunnel { queue.async { tunnel.close() } } }
    var at = (host: host, port: port)
    if let link {
      let opened = LinkTunnel(route: LinkRoute(fp: link.fp, addrs: link.addrs, relay: link.relay, tunnel: link.tunnel),
                              queue: queue)
      tunnel = opened
      let port: UInt16? = await withCheckedContinuation { done in
        queue.async { opened.open { done.resume(returning: try? $0.get()) } }
      }
      guard let port else { return false }
      at = ("127.0.0.1", Int(port))
    }
    var url = URLComponents()
    url.scheme = "http"
    url.host = at.host
    url.port = at.port
    url.path = "/voice-note"
    url.queryItems = [URLQueryItem(name: "voice", value: "1"), URLQueryItem(name: "id", value: id)]
      + chat.map { URLQueryItem(name: $0.key, value: $0.value) }
    guard let address = url.url, let sound = try? Data(contentsOf: file) else { return false }

    let edge = "divan-\(id)"
    var body = Data("--\(edge)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"voice-\(id).m4a\"\r\nContent-Type: audio/mp4\r\n\r\n".utf8)
    body.append(sound)
    body.append(Data("\r\n--\(edge)--\r\n".utf8))
    var request = URLRequest(url: address, timeoutInterval: 25)
    request.httpMethod = "POST"
    request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    request.setValue("multipart/form-data; boundary=\(edge)", forHTTPHeaderField: "Content-Type")
    do {
      let (_, answer) = try await URLSession.shared.upload(for: request, from: body)
      let status = (answer as? HTTPURLResponse)?.statusCode ?? 0
      if status != 200 { NSLog("[voice-note] the computer answered %d", status) }
      return status == 200
    } catch {
      NSLog("[voice-note] not sent: %@", error.localizedDescription)
      return false
    }
  }
}
