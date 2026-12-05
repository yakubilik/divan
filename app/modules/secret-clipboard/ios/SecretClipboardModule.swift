import ExpoModulesCore
import UIKit

public class SecretClipboardModule: Module {
  public func definition() -> ModuleDefinition {
    Name("SecretClipboard")
    AsyncFunction("copy") { (value: String) in
      UIPasteboard.general.setItems([[UIPasteboard.typeAutomatic: value]], options: [
        .localOnly: true,
        .expirationDate: Date().addingTimeInterval(60)
      ])
    }.runOnQueue(.main)
  }
}
