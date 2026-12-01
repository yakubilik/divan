import AVFoundation
import ExpoModulesCore
import Foundation

/// The realtime call, for the JavaScript side (see TalkLine.swift for what it is).
///
/// One call at a time. `start` asks for the microphone if it has not been
/// asked, and every later thing the screen needs arrives as a `talk` event.
public class DivanTalkModule: Module {
  private var line: TalkLine?

  public func definition() -> ModuleDefinition {
    Name("DivanTalk")
    Events("talk")

    AsyncFunction("start") { (options: [String: Any], promise: Promise) in
      guard let url = options["url"] as? String else {
        promise.reject("bad_options", "a url is needed")
        return
      }
      let opt = TalkLine.Options(
        url: url, kind: (options["kind"] as? String) ?? "general", chatId: options["chatId"] as? String,
        lang: (options["lang"] as? String) ?? "en", audioFile: options["audioFile"] as? String)
      let begin = { [weak self] in
        guard let self else { return }
        self.line?.stop()
        let line = TalkLine(options: opt) { [weak self] event in
          self?.sendEvent("talk", event)
        }
        self.line = line
        line.start()
        promise.resolve(nil)
      }
      if opt.audioFile != nil {
        begin()
        return
      }
      AVAudioSession.sharedInstance().requestRecordPermission { granted in
        if granted {
          begin()
        } else {
          promise.reject("microphone", "the microphone is not allowed")
        }
      }
    }

    AsyncFunction("stop") {
      self.line?.stop()
      self.line = nil
    }

    Function("setMuted") { (on: Bool) in self.line?.setMuted(on) }
    Function("setSpeaker") { (on: Bool) in self.line?.setSpeaker(on) }
    Function("setUrl") { (url: String) in self.line?.setUrl(url) }
    Function("confirm") { (yes: Bool) in self.line?.confirm(yes) }

    OnDestroy {
      self.line?.stop()
      self.line = nil
    }
  }
}
