import Foundation

/// When the call's audio is taken back, and when it is given up. No AVFoundation in here, so
/// `app/scripts/test-call-native.cjs` runs it on the Mac.
///
/// Everything that can stop the call's audio under it (another part of the app switching the session
/// off, a route change, a new sample rate, the media services dying) ends in the same question: is audio
/// moving? So there is one answer for all of them. A cause asks for a check; checks that arrive together
/// are one check; a check that finds the audio working does nothing. A restart that does not help is
/// tried again a little later each time, and after `limit` of them in a row the call is told, rather
/// than being switched on and off for as long as it lasts. It is never told without a look first.
struct CallRecovery {
  /// Restarts in a row before giving up. Not a multiple of three, because a restart that makes a new engine
  /// (`sameEngine`) is stopped once by its own making and is only whole after the next.
  static let limit = 5
  /// Wait before the nth restart in a row, in seconds. The first is short: a route change comes as
  /// several notifications within a few tens of milliseconds.
  static let waits: [Double] = [0.08, 0.25, 0.5, 1, 1.5]
  /// Audio that has been heard this long is healthy again: the next trouble starts from the beginning.
  static let settled: Double = 5
  /// No microphone for this long, on an engine that is meant to be running, is an engine that is not.
  /// Counted from its start while it has not been heard from yet.
  static let silent: Double = 1.6

  enum Step: Equatable {
    case nothing
    /// Look again in this many seconds (`due`).
    case check(after: Double)
  }

  enum Verdict: Equatable { case healthy, restart, giveUp }

  /// A restart starts the engine there is, and every third makes a new one: an engine that was stopped is
  /// often stopped once more by being started, and a new one always is.
  var sameEngine: Bool { inRow % 3 != 0 }

  private(set) var pending = false
  private(set) var inRow = 0
  /// Another app or a phone call has the audio: nothing is tried until it is given back.
  private(set) var interrupted = false
  /// Since when the microphone has been heard without trouble.
  private var heardSince: Double?

  /// Audio is moving: `lastFrame` is the last time the microphone was heard, `started` when the engine was
  /// last started. An engine that has just been started is given its time, but that is not being heard.
  static func working(running: Bool, lastFrame: Double, started: Double, now: Double) -> Bool {
    running && now - max(lastFrame, started) < silent
  }

  /// What the watch sees now and then: `heard` is a microphone heard since the last start.
  mutating func look(heard: Bool, now: Double) {
    guard heard else { heardSince = nil; return }
    let since = heardSince ?? now
    heardSince = since
    if now - since >= Self.settled { inRow = 0 }
  }

  /// Something happened that may have stopped the audio.
  mutating func trouble() -> Step {
    if interrupted || pending { return .nothing }
    pending = true
    return .check(after: Self.waits[min(inRow, Self.waits.count - 1)])
  }

  /// The check that was due.
  mutating func due(working: Bool) -> Verdict {
    pending = false
    if interrupted || working { return .healthy }
    heardSince = nil
    if inRow >= Self.limit { return .giveUp }
    inRow += 1
    return .restart
  }

  mutating func interruption(began: Bool) {
    interrupted = began
    pending = false
    heardSince = nil
    if !began { inRow = 0 }
  }
}
