# Where this folder comes from

`VoiceCore` and `VoiceRingKit` are the SwiftUI port of Voice ring by Jakub
Antalik (MIT, see `LICENSE`). It ships as a Swift package, which an Expo app
cannot take, so its sources are copied here and build inside the call's own
pod (`DivanTalk`), where the call screen's ring (`TalkRingView.swift`) draws
with them:

- repository: https://github.com/Jakubantalik/Libraries.dev
- folder: `packages/voice-ring/ports/ios/VoiceRingKit/Sources`, the
  `VoiceCore` and `VoiceRingKit` targets (not `VoiceRingEmotion`, and nothing
  of Voice position)
- commit: `a1b5bde2fb00fcecc4143f0f1d516f3bb5e5759a`
- `LICENSE` is `packages/voice-ring/LICENSE` from the same commit.

Every file is the upstream file but for these lines, and nothing else in
them is changed:

- The three `import VoiceCore` lines of `VoiceRingKit/` are commented out:
  both targets are one module here.
- Eleven declarations carry `@available(iOS 17.0, macOS 14.0, *)`. The
  package's floor is iOS 17; the app's is 15.1, so the declarations that use
  what iOS 17 brought (`@Observable`, `ShaderLibrary`, the two-value
  `onChange`, `OSAllocatedUnfairLock`) and the ones that use those say so.
  Below iOS 17 the call shows the Thinking orb instead.
- One comment in `VoiceCore/Emotion/Mood.swift` spells Bjorn Ottosson's name
  without its diaeresis: the repository's audit (`scripts/audit.py`) refuses
  the letter in any tracked file.

`Render/Refract.metal`, the shader of the lens a leaning ring meets the
screen's edge through, is not copied: building it needs Xcode's separate Metal
toolchain, and the call's ring is given no side to lean to, so the lens is
never drawn. `Render/LightPainter.swift` still names it through
`Bundle.module`, which only Swift Package Manager makes; `TalkRingView.swift`
defines it as the main bundle so the file builds unchanged.

To update it, copy the two upstream folders again over these, make the same
changes again, and change the commit above.
