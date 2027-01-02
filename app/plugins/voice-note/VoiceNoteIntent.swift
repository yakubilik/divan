import AppIntents
import DivanVoiceNote

/// Written into the app by plugins/with-voice-note.js: iOS reads an app's
/// intents out of its own target, not out of the pods.
///
/// A locked phone is unlocked first, both by this policy: what is said is work
/// for an agent on the person's computer, not a memo.
///
/// `LiveActivityIntent` is what lets the recording's activity start while the
/// app is in the background; `AudioRecordingIntent` alone is refused it.
@available(iOS 18.0, *)
struct VoiceNoteIntent: AudioRecordingIntent, LiveActivityIntent {
  static let title: LocalizedStringResource = "Speak to Divan"
  static let description = IntentDescription(
    "Starts recording. Run it again to stop: a new chat opens on your computer with what you said.")
  static let openAppWhenRun = false
  static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

  @MainActor
  func perform() async throws -> some IntentResult {
    try await VoiceNote.shared.toggle()
    return .result()
  }
}

@available(iOS 18.0, *)
struct DivanShortcuts: AppShortcutsProvider {
  static var appShortcuts: [AppShortcut] {
    AppShortcut(intent: VoiceNoteIntent(), phrases: ["Speak to \(.applicationName)"],
                shortTitle: "Speak to Divan", systemImageName: "mic.fill")
  }
}
