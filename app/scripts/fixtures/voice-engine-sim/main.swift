// The call's real audio engine in a bare app, for scripts/sim-voice-engine.cjs: start it, play two seconds,
// count what comes out of it and what reaches JS, and print one line. Nothing heard is kept.
//
// `--stop`: the engine is stopped 0.4 s into the first second, with its configuration change, as iOS does it.
// `--deaf`: from 3 s on the engine runs and the microphone's tap is gone, for good.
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
  var worst = 0.0, last = 0.0, failedAt = 0.0, deafAt = 0.0
  var at: [String: Double] = [:]
  weak var engine: AVAudioEngine?
  let stopping = CommandLine.arguments.contains("--stop"), deaf = CommandLine.arguments.contains("--deaf")
  var voice: VoiceEngine!

  func application(_ app: UIApplication, didFinishLaunchingWithOptions o: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: nil) { note in
      self.lock.lock(); self.configs += 1; self.engine = note.object as? AVAudioEngine; self.lock.unlock()
    }
    voice = VoiceEngine { event, payload in
      self.lock.lock()
      switch event {
      case "onMicFrame": self.mic += 1
      case "onPlayback":
        let state = payload["state"] as? String ?? ""
        if state == "done" { self.done += 1 } else { self.started += 1 }
        self.at["\(payload["id"] as? String ?? "") \(state)"] = CACurrentMediaTime()
        if self.stopping, self.started == 1, state == "started" { DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self.knock() } }
      case "onAudioFailed":
        self.failed += 1
        self.failedAt = CACurrentMediaTime()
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

  /// What iOS does about a change of hardware: the engine is stopped, and says so.
  func knock() {
    lock.lock()
    let e = engine
    lock.unlock()
    guard let e else { return }
    e.stop()
    NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: e)
  }

  func begin() {
    #if OLD
    do { try voice.start(callKit: false); play() } catch { finish("\(error)") }
    #else
    voice.start(callKit: false) { e in if let e { self.finish("\(e)") } else { self.play() } }
    #endif
    if deaf {
      DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
        self.deafAt = CACurrentMediaTime()
        Timer.scheduledTimer(withTimeInterval: 0.02, repeats: true) { _ in
          self.lock.lock(); let e = self.engine; self.lock.unlock()
          if e?.isRunning == true { e?.inputNode.removeTap(onBus: 0) }
        }
      }
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + (deaf ? 30 : 7)) { self.finish(nil) }
  }

  func play() {
    let pcm = (0..<48000).map { Int16(1500 * sin(Double($0) * 0.0576)) }
    let data = pcm.withUnsafeBufferPointer { Data(buffer: $0) }
    voice.play(id: "a", pcm: data, rate: 48000)
    voice.play(id: "b", pcm: data, rate: 48000)
  }

  func ms(_ from: String, _ to: String) -> Int {
    guard let a = at[from], let b = at[to] else { return -1 }
    return Int((b - a) * 1000)
  }

  func finish(_ error: String?) {
    lock.lock()
    let out: [String: Any] = ["mic_frames": mic, "started": started, "done": done, "failed": failed, "config_changes": configs,
                              "main_gaps": gaps, "worst_gap_ms": Int(worst * 1000), "error": error ?? "",
                              "a_ms": ms("a started", "a done"), "b_ms": ms("a done", "b done"),
                              "failed_after_ms": failedAt > 0 ? Int((failedAt - deafAt) * 1000) : -1]
    lock.unlock()
    let json = try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
    print("RESULT " + String(data: json, encoding: .utf8)!)
    fflush(stdout)
    exit(0)
  }
}

UIApplicationMain(CommandLine.argc, CommandLine.unsafeArgv, nil, NSStringFromClass(Bench.self))
