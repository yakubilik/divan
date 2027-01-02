import ActivityKit
import SwiftUI
import WidgetKit

/// The recording on the Lock Screen and in the Dynamic Island.
@main
struct DivanLive: WidgetBundle {
  var body: some Widget { VoiceNoteWidget() }
}

private let coral = Color(red: 1, green: 0.353, blue: 0.282)

struct VoiceNoteWidget: Widget {
  var body: some WidgetConfiguration {
    ActivityConfiguration(for: VoiceNoteAttributes.self) { context in
      HStack(spacing: 12) {
        Mark(phase: context.state.phase).font(.title3)
        Text(context.state.label).font(.headline)
        Spacer(minLength: 8)
        Clock(context: context).font(.headline)
      }
      .padding(16)
    } dynamicIsland: { context in
      DynamicIsland {
        DynamicIslandExpandedRegion(.leading) { Mark(phase: context.state.phase).font(.title3).padding(.leading, 6) }
        DynamicIslandExpandedRegion(.center) { Text(context.state.label).font(.headline) }
        DynamicIslandExpandedRegion(.trailing) { Clock(context: context).font(.headline).padding(.trailing, 6) }
      } compactLeading: {
        Mark(phase: context.state.phase)
      } compactTrailing: {
        Clock(context: context)
      } minimal: {
        Mark(phase: context.state.phase)
      }
      .keylineTint(coral)
    }
  }
}

private struct Mark: View {
  let phase: VoiceNoteAttributes.Phase

  var body: some View {
    Image(systemName: name).foregroundStyle(coral).accessibilityHidden(true)
  }

  private var name: String {
    switch phase {
    case .recording: "mic.fill"
    case .sending: "arrow.up.circle"
    case .sent: "checkmark.circle.fill"
    case .kept: "exclamationmark.circle.fill"
    }
  }
}

private struct Clock: View {
  let context: ActivityViewContext<VoiceNoteAttributes>

  var body: some View {
    if context.state.phase == .recording {
      // A timer text takes all the width it is offered.
      Text(context.attributes.since, style: .timer)
        .monospacedDigit().multilineTextAlignment(.trailing).frame(maxWidth: 52)
    }
  }
}
