import ExpoModulesCore

public class DivanVoiceNoteModule: Module {
  public func definition() -> ModuleDefinition {
    Name("DivanVoiceNote")

    Function("configure") { (target: String?) in
      VoiceNoteTarget.save(target)
      self.sendKept()
    }

    OnAppBecomesActive { self.sendKept() }
  }

  /// A recording the computer could not be reached for goes now.
  private func sendKept() {
    if #available(iOS 18.0, *) { Task { @MainActor in await VoiceNote.shared.sendKept() } }
  }
}
