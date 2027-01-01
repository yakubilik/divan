import ExpoModulesCore
import Foundation

/// The link door, for the JavaScript side (see LinkCore.swift for what it is).
///
/// Three things are asked of it: pair with a computer, give the local port
/// that leads to one, and forget one. Everything else the app does with a
/// linked computer it does through that port, as if it were the computer.
public class RacLinkModule: Module {
  private let queue = DispatchQueue(label: "dev.divan.link")
  private var tunnels: [String: LinkTunnel] = [:]

  public func definition() -> ModuleDefinition {
    Name("RacLink")

    AsyncFunction("pair") { (fp: String, code: String, addrs: [String], relay: String?, tunnel: String?, promise: Promise) in
      let route = LinkRoute(fp: fp, addrs: addrs, relay: relay, tunnel: tunnel)
      LinkPairing.pair(route: route, code: code, queue: self.queue) { result in
        switch result {
        case .success(let answer): promise.resolve(answer)
        case .failure(let e): promise.reject(e.code, e.description)
        }
      }
    }

    /// The local port for this computer, opening the listener if it is not
    /// open. Asked again on every return to the foreground: iOS may have taken
    /// the socket while the app was suspended.
    AsyncFunction("open") { (fp: String, addrs: [String], relay: String?, tunnelName: String?, promise: Promise) in
      self.queue.async {
        let route = LinkRoute(fp: fp, addrs: addrs, relay: relay, tunnel: tunnelName)
        var tunnel = self.tunnels[route.fp]
        if tunnel == nil || tunnel!.route.addrs != route.addrs || tunnel!.route.relay != route.relay
            || tunnel!.route.tunnel != route.tunnel {
          tunnel?.close()
          tunnel = LinkTunnel(route: route, queue: self.queue)
          self.tunnels[route.fp] = tunnel
        }
        let active = tunnel!
        active.open { [weak active] result in
          switch result {
          case .success(let port):
            promise.resolve(["port": Int(port), "secret": active?.secret ?? ""])
          case .failure(let e):
            promise.reject(e.code, e.description)
          }
        }
      }
    }

    AsyncFunction("forget") { (fp: String) in
      self.queue.sync {
        let key = fp.lowercased()
        self.tunnels[key]?.close()
        self.tunnels[key] = nil
        LinkKeys.forget(key)
      }
    }

    // A suspended app's listening sockets are taken without a word to their
    // listeners; the return to the foreground asks `open` again, which then
    // makes new ones.
    OnAppEntersBackground {
      self.queue.async {
        for tunnel in self.tunnels.values { tunnel.suspend() }
      }
      LinkBridge.suspendAll()
    }

    OnDestroy {
      self.queue.sync {
        for tunnel in self.tunnels.values { tunnel.close() }
        self.tunnels = [:]
      }
    }
  }
}
