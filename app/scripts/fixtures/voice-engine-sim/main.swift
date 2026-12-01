// The call's real audio engine in a bare app, for scripts/sim-voice-engine.cjs: start it, play two seconds,
// count what comes out of it and what reaches JS, and print one line. Nothing heard is kept.
import AVFAudio
import UIKit

/// iOS 27 does not launch an app without scenes.
final class Scene: NSObject, UIWindowSceneDelegate {
  var window: UIWindow?
  func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
    guard let scene = scene as? UIWindowScene else { return }
    let w = UIWindow(windowScene: scene)
    w.rootViewController = UIViewController()
    w.makeKeyAndVisible()
    window = w
  }
}

final class Bench: NSObject, UIApplicationDelegate {
  let lock = NSLock()
  var mic = 0, done = 0, started = 0, failed = 0, configs = 0, gaps = 0
  var worst = 0.0, last = 0.0
  var voice: VoiceEngine!

  func application(_ app: UIApplication, didFinishLaunchingWithOptions o: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: nil) { _ in
      self.lock.lock(); self.configs += 1; self.lock.unlock()
    }
    voice = VoiceEngine { event, payload in
      self.lock.lock()
      switch event {
      case "onMicFrame": self.mic += 1
      case "onPlayback": if payload["state"] as? String == "done" { self.done += 1 } else { self.started += 1 }
      case "onAudioFailed": self.failed += 1
      default: break
      }
      self.lock.unlock()
    }
    let link = CADisplayLink(target: self, selector: #selector(tick))
    link.add(to: .main, forMode: .common)
    DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.begin() }
    return true
  }

  func application(_ app: UIApplication, configurationForConnecting s: UISceneSession, options: UIScene.ConnectionOptions) -> UISceneConfiguration {
    let c = UISceneConfiguration(name: nil, sessionRole: s.role)
    c.delegateClass = Scene.self
    return c
  }

  @objc func tick() {
    let t = CACurrentMediaTime()
    if last > 0, t - last > 0.04 { gaps += 1; worst = max(worst, t - last) }
    last = t
  }

  func begin() {
    #if OLD
    do { try voice.start(callKit: false); play() } catch { finish("\(error)") }
    #else
    voice.start(callKit: false) { e in if let e { self.finish("\(e)") } else { self.play() } }
    #endif
    DispatchQueue.main.asyncAfter(deadline: .now() + 7) { self.finish(nil) }
  }

  func play() {
    let pcm = (0..<48000).map { Int16(1500 * sin(Double($0) * 0.0576)) }
    let data = pcm.withUnsafeBufferPointer { Data(buffer: $0) }
    voice.play(id: "a", pcm: data, rate: 48000)
    voice.play(id: "b", pcm: data, rate: 48000)
  }

  func finish(_ error: String?) {
    lock.lock()
    let out: [String: Any] = ["mic_frames": mic, "started": started, "done": done, "failed": failed, "config_changes": configs,
                              "main_gaps": gaps, "worst_gap_ms": Int(worst * 1000), "error": error ?? ""]
    lock.unlock()
    let json = try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
    print("RESULT " + String(data: json, encoding: .utf8)!)
    fflush(stdout)
    exit(0)
  }
}

UIApplicationMain(CommandLine.argc, CommandLine.unsafeArgv, nil, NSStringFromClass(Bench.self))
