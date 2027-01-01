import ActivityKit
import AVFoundation
import DivanTalk
import UIKit

/// A voice note made without the app on the screen: the Action button starts
/// it and the same press ends it (plugins/voice-note/VoiceNoteIntent.swift).
/// The computer opens a new chat on what was said.
///
/// Nothing of JavaScript in here: iOS starts the app for the press, and the
/// press does not wait for React Native to be up. A recording is a file until
/// the computer has answered for it; one that could not be sent goes with the
/// next press or the next time the app is opened.
@available(iOS 18.0, *)
@MainActor
public final class VoiceNote: NSObject, AVAudioRecorderDelegate {
  public static let shared = VoiceNote()

  public enum Refusal: Error, CustomLocalizedStringResourceConvertible {
    case notPaired, microphone, busy, failed

    public var localizedStringResource: LocalizedStringResource {
      switch self {
      case .notPaired: "Open Divan and connect it to your computer first."
      case .microphone: "Divan may not use the microphone. Allow it in Settings."
      case .busy: "The microphone is in use by a call in Divan."
      case .failed: "The recording could not start."
      }
    }
  }

  /// A recording nobody ends is sent after this long.
  private static let longest: TimeInterval = 600
  /// Shorter than this is a press taken back.
  private static let shortest: TimeInterval = 1

  private var recorder: AVAudioRecorder?
  private var since = Date()
  private var activity: Activity<VoiceNoteAttributes>?
  private var cue: AVAudioPlayer?
  private var sending: Task<Void, Never>?

  private override init() {
    super.init()
    // A phone call takes the microphone: what was said until then is sent.
    NotificationCenter.default.addObserver(
      forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { note in
      guard note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
              == AVAudioSession.InterruptionType.began.rawValue else { return }
      Task { @MainActor in await VoiceNote.shared.finish() }
    }
  }

  public func toggle() async throws {
    if recorder == nil { try await start() } else { await finish() }
  }

  private func start() async throws {
    guard let target = VoiceNoteTarget.load() else { throw Refusal.notPaired }
    guard AVAudioApplication.shared.recordPermission == .granted else { throw Refusal.microphone }
    guard !DivanTalkModule.lineUp else { throw Refusal.busy }
    // Left by a run that iOS ended in the middle of a recording.
    for old in Activity<VoiceNoteAttributes>.activities { await old.end(nil, dismissalPolicy: .immediate) }
    let file = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).m4a")
    do {
      since = Date()
      // iOS ends a recording begun from the background that shows no activity.
      activity = try Activity.request(attributes: VoiceNoteAttributes(since: since),
                                      content: content(.recording, target))
      let session = AVAudioSession.sharedInstance()
      try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP])
      try session.setActive(true)
      let made = try AVAudioRecorder(url: file, settings: [
        AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 44_100, AVNumberOfChannelsKey: 1,
        AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue,
      ])
      made.delegate = self
      guard made.record(forDuration: Self.longest) else { throw Refusal.failed }
      recorder = made
      // After the microphone is open: hearing it means "speak".
      play("enter_voice_mode")
    } catch {
      NSLog("[voice-note] could not start: %@", String(describing: error))
      await activity?.end(nil, dismissalPolicy: .immediate)
      activity = nil
      try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
      throw error is Refusal ? error : Refusal.failed
    }
  }

  private func finish() async {
    guard let done = recorder else { return }
    recorder = nil
    done.stop()
    let shown = activity
    activity = nil
    let length = Date().timeIntervalSince(since)
    let said = play("exit_voice_mode")
    Task {
      try? await Task.sleep(for: .seconds(said + 0.1))
      guard recorder == nil, !DivanTalkModule.lineUp else { return }
      try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }
    guard length >= Self.shortest, let target = VoiceNoteTarget.load(),
          let kept = try? Self.keep(done.url) else {
      try? FileManager.default.removeItem(at: done.url)
      await shown?.end(nil, dismissalPolicy: .immediate)
      return
    }
    await shown?.update(content(.sending, target))
    await sendKept()
    let sent = !FileManager.default.fileExists(atPath: kept.path)
    // The Dynamic Island drops an activity the moment it ends, so how it went
    // is shown before that; one still on the phone is said out loud.
    let last = content(sent ? .sent : .kept, target)
    await shown?.update(last, alertConfiguration: sent ? nil : AlertConfiguration(
      title: "Divan", body: "\(last.state.label)", sound: .default))
    try? await Task.sleep(for: .seconds(3))
    await shown?.end(last, dismissalPolicy: sent ? .immediate : .after(.now + 60))
  }

  /// Everything still on the phone, oldest first, one run at a time.
  func sendKept() async {
    let before = sending
    let run = Task { @MainActor in
      await before?.value
      guard let target = VoiceNoteTarget.load() else { return }
      let hold = UIApplication.shared.beginBackgroundTask()
      defer { UIApplication.shared.endBackgroundTask(hold) }
      for file in Self.kept() {
        guard await target.send(file, id: file.deletingPathExtension().lastPathComponent) else { return }
        try? FileManager.default.removeItem(at: file)
      }
    }
    sending = run
    await run.value
  }

  private static let folder = URL.applicationSupportDirectory.appending(path: "voice-notes", directoryHint: .isDirectory)

  private static func keep(_ file: URL) throws -> URL {
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let kept = folder.appending(path: file.lastPathComponent)
    try FileManager.default.moveItem(at: file, to: kept)
    return kept
  }

  private static func kept() -> [URL] {
    let made = { (f: URL) in (try? f.resourceValues(forKeys: [.creationDateKey]))?.creationDate ?? .distantPast }
    let all = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.creationDateKey])
    return (all ?? []).sorted { made($0) < made($1) }
  }

  private func content(_ phase: VoiceNoteAttributes.Phase, _ target: VoiceNoteTarget)
    -> ActivityContent<VoiceNoteAttributes.ContentState> {
    ActivityContent(state: .init(phase: phase, label: target.labels[phase.rawValue] ?? "Divan"), staleDate: nil)
  }

  /// One of the app's dictation sounds; how long it lasts.
  @discardableResult
  private func play(_ name: String) -> TimeInterval {
    guard let url = Bundle.main.url(forResource: name, withExtension: "mp3"),
          let player = try? AVAudioPlayer(contentsOf: url) else { return 0 }
    cue = player
    player.play()
    return player.duration
  }

  /// The longest recording ran out.
  public nonisolated func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
    Task { @MainActor in if recorder === self.recorder { await self.finish() } }
  }
}
