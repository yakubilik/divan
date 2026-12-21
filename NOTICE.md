# Notices

The MIT licence in [LICENSE](LICENSE) covers the code in this repository. It
does not, and cannot, cover the things below.

## Trademarks

The app ships no vendor logos: a chat or an account is marked with two letters
of the tool's name (`Cl`, `Cx`), drawn in the app's own type.

This project is not affiliated with Anthropic or OpenAI. "Claude", "Claude
Code", "OpenAI" and "Codex" are their marks, not ours.

## Third-party code this project reaches for at runtime

Neither of these is vendored; both are downloaded by the user's own machine when
the user asks for them.

- **`claude` and `codex`** are installed from npm
  (`@anthropic-ai/claude-code`, `@openai/codex`) and run under the user's own
  sign-in. Their licences are their own.
- **The agent store** lists definitions from public GitHub repositories —
  `daemon/divan/agents.py` holds the list of sources. Installing one
  downloads markdown into the tool's agents folder; nothing is executed at
  install time, and the text carries whatever licence its source repository
  gives it. `daemon/divan/agent-store-snapshot.json` is a cached
  *listing* of file paths from those repositories, used so that the store is not
  empty when GitHub's API is rate-limited. It contains no third-party content.

## Agent characters

The pictures in `daemon/divan/agent_art/` are Skola Labs' student characters from
Evren (evren.skolalabs.com), used here with Skola Labs' permission. They are not
covered by this repository's MIT licence; using them elsewhere needs Skola
Labs' own permission. A pack a person puts in their own daemon's home
(docs/AGENT-ART.md) is theirs and outside this notice.

## Dictation sounds

`app/assets/sounds/enter_voice_mode.mp3` and `exit_voice_mode.mp3` are the
start and stop cues of Claude Desktop's own dictation (Anthropic), put in the
app at its owner's request so dictation sounds the way Claude's does. They are
not covered by this repository's MIT licence and are Anthropic's; using them
elsewhere is a question for Anthropic.

## Code adapted from other projects

- **Hermes Agent** (Nous Research, MIT): the routine scheduler's contract and
  its silence matcher in `daemon/divan/residents.py` follow Hermes Agent's
  `cron/scheduler.py` and `gateway/response_filters.py`. Copyright (c) 2025
  Nous Research; the MIT licence's permission notice applies to those parts.

## Fonts and icons the app ships

- **Geist** and **Geist Mono** (`app/assets/fonts/*.ttf`) are licensed under
  the SIL Open Font License 1.1; their licence texts sit next to them
  (`OFL-Geist.txt`, `OFL-GeistMono.txt`). The web panel ships the same two
  families, in the weights it uses, in `web/public/fonts/` with the same
  licence texts. The daemon draws a meeting's PDFs in Geist Regular and
  SemiBold, kept with their licence text in `daemon/divan/fonts/`.
- **Material Symbols Rounded** by Google is licensed under the Apache License
  2.0. The app does not ship the font: `app/scripts/gen-icons.py` cuts the
  glyphs it uses out of it and `app/src/icons.gen.ts` holds them as SVG paths.

## Code the app ships from other projects

- **xterm.js** and its fit addon (`@xterm/xterm`, `@xterm/addon-fit`) are
  licensed under the MIT License, Copyright (c) 2017-2019 The xterm.js authors,
  2014-2016 SourceLair Private Company, 2012-2013 Christopher Jeffrey.
  `app/src/xterm.gen.ts` holds their UMD builds and stylesheet as text, made by
  `app/scripts/gen-xterm.cjs`, so the phone's Terminal draws without fetching
  anything. The web panel installs the same packages from npm.

- **Thinking orbs** by Jakub Antalik (<https://libraries.dev/orbs>,
  Libraries.dev), licensed under the MIT License, Copyright (c) 2026 Jakub
  Antalik. The web panel installs the `thinking-orbs` package from npm; the app
  installs the same package for its geometry and ships the library's React
  Native port, `thinking-orbs-native`, copied unchanged into
  `app/vendor/thinking-orbs-native/` with its licence beside it. From
  Libraries.dev only its MIT libraries are used (this one, Voice ring,
  liquid-gooey, Metal and Voice).
- **Voice ring** by Jakub Antalik (<https://libraries.dev/voice-ring>,
  Libraries.dev), licensed under the MIT License, Copyright (c) 2026 Jakub
  Antalik. The call screen's ring is its SwiftUI port, whose `VoiceCore` and
  `VoiceRingKit` sources are copied into `app/modules/talk/ios/VoiceRingKit/`
  with its licence beside them (`VENDORED.md` there lists the two kinds of
  line changed to build them in the app). Neither of its models (emotion,
  Voice position) is used.
- **Metal** (`metal-fx`) by Jakub Antalik (<https://libraries.dev/metal>,
  Libraries.dev), licensed under the MIT License, Copyright (c) 2026 Jakub
  Antalik. The chat box's send button is its React Native port,
  `metal-fx-native`, copied into `app/vendor/metal-fx-native/` with its
  licence and notice beside it (`VENDORED.md` there says what was changed).
  Its liquid-metal material (`src/shader.ts` there) is a port to Skia SkSL,
  modified from the original, of Paper Design's `liquidMetal` shader from
  **Paper Shaders** (<https://github.com/paper-design/shaders>), licensed under
  the Apache License 2.0, Copyright (c) Paper Design, Inc.; the licence text is
  `LICENSE-APACHE-2.0` there, and the copied `NOTICE` says which parts. The
  web panel's send button installs `metal-fx` itself from npm, which inlines
  the same shader unmodified into its bundle as its own NOTICE says.
- **Voice** (`voice-glow`) by Jakub Antalik (<https://libraries.dev/voice>,
  Libraries.dev), licensed under the MIT License, Copyright (c) 2026 Jakub
  Antalik. The glow under the chat box while it dictates
  (`app/src/components/voice-glow.tsx`) is drawn with Skia after its look:
  its lobe sizes, palettes and per-theme opacities are copied from it. The
  web panel installs `voice-glow` from npm for the same glow along the foot
  of its composers; its Libraries Pro parts (the processing beam, the Pro
  looks) are not used.
- **Live Waveform** from ElevenLabs UI (<https://ui.elevenlabs.io>), licensed
  under the MIT License, Copyright (c) ElevenLabs. The dictation's waveform
  (`app/src/components/live-waveform.tsx`) is drawn after it with Skia; no
  code of it is copied. The web panel's (`web/src/components/Voice.tsx`) is
  written after its static mode: the bar geometry, the opacity by height, the
  faded edges and the processing wave and its blend in are adapted from its
  source.
- **liquid-gooey** by Jakub Antalik (<https://libraries.dev/gooey>,
  Libraries.dev), licensed under the MIT License, Copyright (c) 2026 Jakub
  Antalik. The web panel installs it from npm for its + menu; the app's + menu
  (`app/src/components/plus-menu.tsx`) draws the same goo with Skia, ported
  from its filter: the blur and the alpha contrast and intercept it computes.
- **React Native Skia** (`@shopify/react-native-skia`, MIT, Copyright
  2021-present Shopify Inc.) and Software Mansion's **Reanimated** and
  **Worklets** (`react-native-reanimated`, `react-native-worklets`, MIT), which
  the app draws the orbs with. All three are installed from npm.

## Models and libraries a call uses

The call (`docs/TALK.md`) runs on the computer with models it downloads on
first use; none is in this repository. What it says is answered by Claude,
through the Claude Code CLI already on the computer and its owner's sign-in.
Each of the others is used under its own licence:

- **Whisper large-v3-turbo** by OpenAI (MIT), as converted for MLX by the
  mlx-community; run with **mlx-whisper** (MIT).
- **Yazgi-TTS-1** by Erkam K. (<https://huggingface.co/erkamk/yazgi-tts-1>,
  Apache License 2.0, code and weights), the Turkish voice; it brings
  **normalizer-tr** by Erdem Tuna (Apache License 2.0) for numbers and dates.
- **Kokoro-82M** by hexgrad (Apache License 2.0), the English voice, run with
  **mlx-audio** (MIT) and **misaki** (Apache License 2.0), which uses spaCy's
  `en_core_web_sm` (MIT).
- **Silero VAD** by the Silero team (MIT) and **Smart Turn v3** by Daily
  (BSD 2-Clause), for where speech is and whether a sentence is finished.
- **libopus** (BSD 3-Clause), for the Opus codec, called directly from
  wherever the system has it (`brew install opus`). It is not bundled and
  nothing else is loaded for a codec: PyAV was used first and was taken out,
  because its wheels carry an FFmpeg built LGPL-3.0-or-later that links
  libx264 and libx265, which are GPL-2.0-or-later.
- **num2words** (LGPL-2.1), which misaki uses to read numbers.

Deliberately not installed: **phonemizer-fork** and **espeakng-loader** with
the **espeak-ng** library it bundles, all GPL-3.0-or-later. misaki's `[en]`
extra would bring them in to pronounce English words outside its dictionary;
this project depends on misaki without that extra and runs without them
(`daemon/divan/talk/models.py`, `_without_espeak`). Whoever wants them
installs the `talk-espeak` extra themselves, and takes on that licence for
their own installation.

