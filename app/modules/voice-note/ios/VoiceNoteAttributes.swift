import ActivityKit
import Foundation

/// What the Live Activity of a recording shows. iOS pairs the app's activity
/// with the widget's drawing of it by this type's name, so the same file is
/// compiled into both (plugins/with-voice-note.js copies it to the widget).
@available(iOS 18.0, *)
public struct VoiceNoteAttributes: ActivityAttributes {
  public enum Phase: String, Codable, Hashable { case recording, sending, sent, kept }

  public struct ContentState: Codable, Hashable {
    public var phase: Phase
    public var label: String

    public init(phase: Phase, label: String) {
      self.phase = phase
      self.label = label
    }
  }

  public let since: Date

  public init(since: Date) { self.since = since }
}
