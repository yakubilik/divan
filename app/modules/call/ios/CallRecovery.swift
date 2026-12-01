import Foundation

/// When the call's audio is taken back, and when it is given up. No AVFoundation in here, so
/// `app/scripts/test-call-native.cjs` runs it on the Mac.
///
/// Everything that can stop the call's audio under it (another part of the app switching the session
/// off, a route change, a new sample rate, the media services dying) ends in the same question: is audio
/// moving? So there is one answer for all of them. A cause asks for a check; checks that arrive together
/// are one check; a check that finds the audio working does nothing. A restart that does not help is
/// tried again a little later each time, and after `limit` of them in a row the call is told, rather
/// than being switched on and off for as long as it lasts.
struct CallRecovery {
  /// Restarts in a row before giving up.
  static let limit = 6
  /// Wait before the nth restart in a row, in seconds. The first is short: a route change comes as
  /// several notifications within a few tens of milliseconds.
  static let waits: [Double] = [0.08, 0.25, 0.5, 1, 1.5, 1.5]
  /// Audio that has worked this long is healthy again: the next trouble starts from the beginning.
  static let settled: Double = 6
  /// No microphone for this long, on an engine that is meant to be running, is an engine that is not.
  static let silent: Double = 2

  enum Step: Equatable {
    case nothing
    /// Look again in this many seconds (`due`).
    case check(after: Double)
    case giveUp
  }

  enum Verdict: Equatable { case healthy, restart }

  /// A restart starts the engine there is, and only the one after it makes a new one. Turn about, because
  /// a new engine is itself stopped once by its own making and has to be started again.
  var sameEngine: Bool { inRow % 2 == 1 }

  private(set) var pending = false
  private(set) var inRow = 0
  private(set) var restarts = 0
  /// Another app or a phone call has the audio: nothing is tried until it is given back.
  private(set) var interrupted = false
  private var lastRestart = -1.0e9

  /// Something happened that may have stopped the audio.
  mutating func trouble(now: Double) -> Step {
    if interrupted || pending { return .nothing }
    if now - lastRestart > Self.settled { inRow = 0 }
    if inRow >= Self.limit { return .giveUp }
    pending = true
    return .check(after: Self.waits[min(inRow, Self.waits.count - 1)])
  }

  /// The check that was due. `working` is whether the engine runs and the microphone is heard from.
  mutating func due(working: Bool, now: Double) -> Verdict {
    pending = false
    if interrupted || working { return .healthy }
    inRow += 1
    restarts += 1
    lastRestart = now
    return .restart
  }

  mutating func interruption(began: Bool) {
    interrupted = began
    pending = false
    if !began { inRow = 0 }
  }
}
