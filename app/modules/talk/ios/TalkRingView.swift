import ExpoModulesCore
import SwiftUI

/// The call screen's ring: Voice ring (VoiceRingKit/, vendored), in the
/// call's phase, moving with the call's own voice levels as the audio path
/// measures them (`TalkLine.level`), read every frame without JavaScript.
/// iOS 17 and later; below that the screen draws its Thinking orb instead
/// (`ringAvailable`).
final class TalkRingView: ExpoView {
  var phase = "connecting" { didSet { render() } }
  var dark = true { didSet { render() } }
  private var host: UIViewController?

  required init(appContext: AppContext? = nil) {
    super.init(appContext: appContext)
    backgroundColor = .clear
    clipsToBounds = false
    render()
  }

  private func render() {
    guard #available(iOS 17.0, *) else { return }
    let ring = TalkRing(phase: phase, dark: dark)
    if let h = host as? UIHostingController<TalkRing> {
      h.rootView = ring
      return
    }
    let h = UIHostingController(rootView: ring)
    h.view.backgroundColor = .clear
    h.view.clipsToBounds = false
    h.view.frame = bounds
    h.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    addSubview(h.view)
    host = h
  }
}

@available(iOS 17.0, *)
struct TalkRing: View {
  let phase: String
  let dark: Bool

  /// The call's phases as the ring's states: it follows the caller while it
  /// listens and the computer while it speaks, works while the computer
  /// thinks or the line comes up, and waits once the call has ended.
  private var state: VoiceState {
    switch phase {
    case "listening", "hearing": return .listening
    case "speaking": return .speaking
    case "ended": return .idle
    default: return .processing
    }
  }

  var body: some View {
    var style = VoiceStyle()
    style.theme = dark ? .dark : .light
    style.paused = state == .idle              // an ended call's ring stops drawing
    let speaking = state == .speaking
    return GeometryReader { g in
      VoiceRing(.ring, state: state, source: .level {
        let l = TalkLine.level
        return speaking ? l.out : l.mic
      }, style: style, size: min(g.size.width, g.size.height))
      .frame(width: g.size.width, height: g.size.height)
    }
  }
}

/// `Bundle.module` is made by Swift Package Manager; the vendored painter
/// names it for its edge-lens shader, which is not built here (VoiceRingKit/
/// VENDORED.md): the lens is drawn only for a ring leaning into the screen's
/// edge, and the call's ring is given no side to lean to.
extension Bundle {
  static let module = Bundle.main
}
