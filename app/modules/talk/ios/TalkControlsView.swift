import ExpoModulesCore
import SwiftUI
import UIKit

/// The call's three buttons as the iPhone's own call screen draws them:
/// circles of Liquid Glass (iOS 26 and later; a thin material below) with SF
/// Symbols, the speaker and mute switches tinted white while on, the hang-up
/// tinted red, each named underneath. The taps go back to JavaScript, which
/// owns the call.
final class TalkControlsView: ExpoView {
  let onSpeaker = EventDispatcher()
  let onMute = EventDispatcher()
  let onEnd = EventDispatcher()
  var speakerOn = false { didSet { render() } }
  var muted = false { didSet { render() } }
  var labels: [String: String] = [:] { didSet { render() } }
  private var host: UIHostingController<TalkControls>?

  required init(appContext: AppContext? = nil) {
    super.init(appContext: appContext)
    backgroundColor = .clear
    render()
  }

  private func render() {
    let tap = { (send: EventDispatcher) in
      UIImpactFeedbackGenerator(style: .light).impactOccurred()
      send()
    }
    let row = TalkControls(
      speakerOn: speakerOn, muted: muted,
      speaker: labels["speaker"] ?? "", end: labels["end"] ?? "", mute: labels["mute"] ?? "",
      onSpeaker: { [weak self] in if let self { tap(self.onSpeaker) } },
      onEnd: { [weak self] in if let self { tap(self.onEnd) } },
      onMute: { [weak self] in if let self { tap(self.onMute) } })
    if let host {
      host.rootView = row
      return
    }
    let h = UIHostingController(rootView: row)
    h.view.backgroundColor = .clear
    h.view.frame = bounds
    h.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    addSubview(h.view)
    host = h
  }
}

struct TalkControls: View {
  let speakerOn: Bool
  let muted: Bool
  let speaker: String
  let end: String
  let mute: String
  let onSpeaker: () -> Void
  let onEnd: () -> Void
  let onMute: () -> Void

  var body: some View {
    HStack(spacing: 0) {
      button("speaker.wave.2.fill", speaker, on: speakerOn, switch: true, action: onSpeaker)
      button("phone.down.fill", end, on: false, switch: false, red: true, action: onEnd)
      button("mic.slash.fill", mute, on: muted, switch: true, action: onMute)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .environment(\.colorScheme, .dark)
  }

  private func button(_ symbol: String, _ label: String, on: Bool, switch isSwitch: Bool, red: Bool = false,
                      action: @escaping () -> Void) -> some View {
    Button(action: action) {
      VStack(spacing: 8) {
        Image(systemName: symbol)
          .font(.system(size: 24, weight: .semibold))
          .foregroundStyle(on ? Color.black : Color.white)
          .frame(width: 72, height: 72)
          .modifier(CallGlass(on: on, red: red))
        Text(label)
          .font(.system(size: 13))
          .foregroundStyle(.white)
          .lineLimit(1)
      }
    }
    .buttonStyle(.plain)
    .frame(maxWidth: .infinity)
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(label)
    .accessibilityAddTraits(isSwitch && on ? [.isButton, .isSelected] : .isButton)
  }
}

/// The hang-up red of the iPhone's call screen.
private let HANG_UP = Color(red: 0.91, green: 0.2, blue: 0.17)

/// The circle behind a symbol: Liquid Glass where the system has it.
private struct CallGlass: ViewModifier {
  let on: Bool
  let red: Bool

  func body(content: Content) -> some View {
    if #available(iOS 26.0, *) {
      content
        .glassEffect(red ? .regular.tint(HANG_UP).interactive() : on ? .regular.tint(.white).interactive()
                       : .regular.tint(.white.opacity(0.14)).interactive(), in: .circle)
        // the bright edge the call screen's glass has against a dark ground
        .overlay(Circle().strokeBorder(.white.opacity(red ? 0.18 : 0.3), lineWidth: 0.75))
    } else {
      content
        .background(red ? AnyShapeStyle(HANG_UP) : on ? AnyShapeStyle(Color.white) : AnyShapeStyle(.ultraThinMaterial),
                    in: Circle())
        .overlay(Circle().strokeBorder(Color.white.opacity(0.3), lineWidth: 0.5))
    }
  }
}
