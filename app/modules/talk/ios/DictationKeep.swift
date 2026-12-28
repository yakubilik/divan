import Foundation

/// What a dictation has heard and the computer has not yet written down for
/// good, and how many of its phrases are final.
///
/// A dictation is not taken up again by the computer (docs/PROTOCOL.md,
/// "Dictation"): a line that breaks, or stops carrying anything, is dialled
/// again as a new one, whose phrases start at 1. So the phone keeps every
/// frame until a final phrase ends after it, sends the rest again on the new
/// line, and counts the new line's phrases on from the ones it has. A minute
/// said into a line that had stalled used to be thrown away (28 Dec 2026).
///
/// Nothing of the phone in here, so `scripts/test-dictation-keep.cjs` runs it.
struct DictationKeep {
  struct Frame { let pcm: [Int16]; let t: UInt32 }

  private(set) var frames: [Frame] = []
  private var finals = 0
  private var base = 0

  /// Ten minutes: no phrase waits that long for its words, so what is older is
  /// the silence of a microphone left on.
  static let most = 30_000

  mutating func heard(_ pcm: [Int16], _ t: UInt32) {
    frames.append(Frame(pcm: pcm, t: t))
    if frames.count > Self.most { frames.removeFirst(Self.most / 60) }
  }

  /// Another line is dialled.
  mutating func dialled() { base = finals }

  /// Words of the line's phrase `n`: the phrase's number in the dictation. A
  /// final lets go of the audio up to where its speech ended; one that does
  /// not say where (`eos` nil) lets go of all of it, or it would be written twice.
  mutating func words(_ n: Int, final: Bool, eos: Int?) -> Int {
    let mine = base + n
    if final, mine > finals {
      finals = mine
      if let eos { frames.removeAll { Int($0.t) < eos } } else { frames.removeAll() }
    }
    return mine
  }
}
