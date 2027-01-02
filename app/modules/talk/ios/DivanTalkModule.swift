import AVFoundation
import ExpoModulesCore
import Foundation

/// The realtime call, for the JavaScript side (see TalkLine.swift for what it is).
///
/// One call at a time. `start` asks for the microphone if it has not been
/// asked, and every later thing the screen needs arrives as a `talk` event.
public class DivanTalkModule: Module {
  /// `line` is read and written from JavaScript's thread, the permission
  /// callback's and the module's teardown: all of it goes through this queue.
  private let q = DispatchQueue(label: "dev.divan.talk.module")
  private var line: TalkLine?
  /// The line that was last told to stop. It takes a moment to say goodbye
  /// and then switches the audio session off; a call that starts inside that
  /// moment must make it leave at once, with the session left alone.
  private var leaving: TalkLine?
  private var lines = 0
  private var startAllowed = false
  private var startGeneration = 0
  private var muted = false
  private var speaker = true

  /// Whether a call or a dictation has the microphone (the voice-note module
  /// keeps its hands off it then).
  public static var lineUp: Bool { latest.map { !$0.ended } ?? false }
  private static weak var latest: TalkLine?

  private func current() -> TalkLine? { q.sync { line } }

  public func definition() -> ModuleDefinition {
    Name("DivanTalk")
    Events("talk")
    Constants(["ringAvailable": {
      if #available(iOS 17.0, *) { return true }
      return false
    }()])

    View(TalkRingView.self) {
      Prop("phase") { (view, phase: String) in view.phase = phase }
      Prop("dark") { (view, dark: Bool) in view.dark = dark }
    }

    View(TalkControlsView.self) {
      Events("onSpeaker", "onMute", "onEnd")
      Prop("speakerOn") { (view, on: Bool) in view.speakerOn = on }
      Prop("muted") { (view, on: Bool) in view.muted = on }
      Prop("labels") { (view, labels: [String: String]) in view.labels = labels }
    }

    Function("setStartAllowed") { (on: Bool) in
      self.q.sync {
        self.startAllowed = on
        if !on { self.startGeneration += 1 }
      }
    }
    OnAppEntersBackground {
      self.q.sync { self.startAllowed = false; self.startGeneration += 1 }
    }

    /// Resolves with the new line's id; every `talk` event carries the id of
    /// the line it is about.
    AsyncFunction("start") { (options: [String: Any], promise: Promise) in
      guard let url = options["url"] as? String else {
        promise.reject("bad_options", "a url is needed")
        return
      }
      let mode = (options["mode"] as? String) == "dictate" ? "dictate" : "call"
      let opt = TalkLine.Options(
        url: url, kind: (options["kind"] as? String) ?? "general", chatId: options["chatId"] as? String,
        lang: (options["lang"] as? String) ?? "en", audioFile: options["audioFile"] as? String,
        mode: mode)
      // Dictation is started by a tap on the chat screen, not by the call
      // screen being ready: the call screen's gate is not its gate.
      let gated = opt.mode != "dictate"
      let generation = self.q.sync { () -> Int in
        if gated {
          if let m = options["muted"] as? Bool { self.muted = m }
          if let s = options["speaker"] as? Bool { self.speaker = s }
        }
        return self.startGeneration
      }
      let begin = { [weak self] in
        guard let self else { return }
        self.q.async {
          guard !gated || (self.startAllowed && self.startGeneration == generation) else {
            promise.reject("cancelled", "the call screen is no longer ready")
            return
          }
          var lineOpt = opt
          if gated {
            lineOpt.muted = self.muted
            lineOpt.speaker = self.speaker
          }
          let (old, gone, new): (TalkLine?, TalkLine?, TalkLine) = {
            self.lines += 1
            let fresh = TalkLine(id: self.lines, options: lineOpt) { [weak self] event in
              self?.sendEvent("talk", event)
            }
            let before = self.line
            let stopping = self.leaving
            self.line = fresh
            Self.latest = fresh
            self.leaving = nil
            return (before, stopping, fresh)
          }()
          // Every line before this one is ended first, in this order and before
          // the new one touches the session: the one still up, and the one that
          // was stopped a moment ago ("Call again", or a call from the next
          // chat) and has not finished leaving. Neither takes the audio session
          // down with it; `replaced` returns once the line has ended, and does
          // nothing to one that already had.
          gone?.replaced()
          old?.replaced()
          new.start()
          promise.resolve(new.id)
        }
      }
      guard !gated || self.q.sync(execute: { self.startAllowed }) else {
        promise.reject("cancelled", "the call screen is not ready")
        return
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

    /// Ends line `id`, or whichever is up when no id is given. A stop meant
    /// for a line that has already been replaced does nothing.
    AsyncFunction("stop") { (id: Int?) in
      let target: TalkLine? = self.q.sync {
        guard let l = self.line, id == nil || l.id == id else { return nil }
        self.line = nil
        self.leaving = l
        return l
      }
      target?.stop()
    }

    /// Dictation: the stop tap. The line plays its stop sound, waits for the
    /// computer's last words and ends; a call's line ignores it.
    Function("end") { (id: Int?) in
      let target: TalkLine? = self.q.sync {
        guard let l = self.line, id == nil || l.id == id else { return nil }
        return l
      }
      target?.end()
    }
    /// The start and stop sounds, decoded ahead of the first tap.
    Function("setCues") { (start: String, stop: String) in Cues.load(start: start, stop: stop) }

    Function("setMuted") { (on: Bool) in
      self.q.sync {
        self.muted = on
        self.line?.setMuted(on)
      }
    }
    Function("setSpeaker") { (on: Bool) in
      self.q.sync {
        self.speaker = on
        self.line?.setSpeaker(on)
      }
    }
    Function("setUrl") { (url: String) in self.current()?.setUrl(url) }
    Function("confirm") { (yes: Bool, id: String) in self.current()?.confirm(yes, id) }

    OnDestroy {
      let l: TalkLine? = self.q.sync { let x = self.line; self.line = nil; self.startAllowed = false; self.startGeneration += 1; return x }
      l?.stop()
    }
  }
}
