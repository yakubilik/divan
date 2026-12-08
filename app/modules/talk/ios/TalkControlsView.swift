import ExpoModulesCore
import SwiftUI
import UIKit

/// The call's three buttons as the iPhone's own call screen draws them: the
/// system's own glass buttons (iOS 26 and later; a thin material below) with
/// SF Symbols, the speaker and mute switches prominent white while on, the
/// hang-up prominent red, each named underneath. The taps go back to JavaScript, which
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
    Group {
      if #available(iOS 26.0, *) {
        GlassEffectContainer { row }
      } else {
        row
      }
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .environment(\.colorScheme, .dark)
  }

  private var row: some View {
    HStack(spacing: 0) {
      CallButton(symbol: "speaker.wave.2.fill", label: speaker, on: speakerOn, isSwitch: true, action: onSpeaker)
      CallButton(symbol: "phone.down.fill", label: end, red: true, action: onEnd)
      CallButton(symbol: "mic.slash.fill", label: mute, on: muted, isSwitch: true, action: onMute)
    }
  }
}

private struct CallButton: View {
  let symbol: String
  let label: String
  var on = false
  var isSwitch = false
  var red = false
  let action: () -> Void

  var body: some View {
    VStack(spacing: 8) {
      circle
        .accessibilityLabel(label)
        .accessibilityAddTraits(isSwitch && on ? .isSelected : [])
      Text(label)
        .font(.system(size: 13))
        .foregroundStyle(.white)
        .lineLimit(1)
        .accessibilityHidden(true)
    }
    .frame(maxWidth: .infinity)
  }

  @ViewBuilder private var circle: some View {
    if #available(iOS 26.0, *) {
      let button = Button(action: action) {
        // White glass leaves the symbol white too: the call screen's is dark.
        Image(systemName: symbol).font(.title2).frame(width: 60, height: 60)
          .foregroundStyle(on ? Color.black : Color.white)
      }
      .buttonBorderShape(.circle)
      if red {
        button.buttonStyle(.glassProminent).tint(.red)
      } else if on {
        button.buttonStyle(.glassProminent).tint(.white)
      } else {
        button.buttonStyle(.glass)
      }
    } else {
      Button(action: action) {
        Image(systemName: symbol)
          .font(.title2)
          .foregroundStyle(on ? Color.black : Color.white)
          .frame(width: 72, height: 72)
          .background(red ? AnyShapeStyle(Color.red) : on ? AnyShapeStyle(Color.white) : AnyShapeStyle(.ultraThinMaterial),
                      in: Circle())
          .overlay(Circle().strokeBorder(Color.white.opacity(0.3), lineWidth: 0.5))
      }
      .buttonStyle(.plain)
    }
  }
}
