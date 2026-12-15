# Where this folder comes from

`metal-fx-native` is the React Native port of Metal (`metal-fx`) by Jakub
Antalik (MIT, see `LICENSE`; `NOTICE` names the Paper Shaders code its
material comes from, Apache 2.0). It is not published to npm, so it is copied
here from the library's own repository:

- repository: https://github.com/Jakubantalik/Libraries.dev
- folder: `packages/metal-fx/ports/react-native/metal-fx-native`
- commit: `a1b5bde2fb00fcecc4143f0f1d516f3bb5e5759a`
- `LICENSE` and `NOTICE` are `packages/metal-fx/LICENSE` and
  `packages/metal-fx/NOTICE` from the same commit.

`README.md`, `package.json`, `tsconfig.json` and the files in `src/` are the
upstream files but for three changes, each marked `Divan:` where it is made.
The port asks for react-native-worklets 0.7 or later; the app is on Expo SDK
54's 0.5.1 and runs it as it is, but for these:

- `src/MetalFx.tsx`, the glow: it was masked with `<Mask>` (half the light
  everywhere, all of it on the band), which on the app's react-native-skia 2.2
  drew the catch-light as a dark rectangle. The same light is drawn twice
  instead, at half everywhere and the other half clipped to the band.
- `src/MetalFx.tsx`, `useMetalTime`: the material's clock was Skia's
  `useClock`, which ticks every frame while mounted, paused or not. It is a
  Reanimated frame callback now that stops while `paused`.
- `src/bend.ts`, `useTilt`: the gravity sensor was registered whether or not
  the tilt was on. It is let go when the tilt is off.

`NOTICE` has a paragraph added at its end: the upstream text describes the
web library, which uses Paper Shaders' `liquidMetal` shader unmodified, while
this port's `src/shader.ts` is a modified port of it to Skia SkSL.
`LICENSE-APACHE-2.0` is the Apache License 2.0 that shader is licensed under,
which the notice asks to be shipped with it.

The app reaches it only through `src/components/send-button.tsx`. To update
it, copy the upstream folder again over this one, make the same changes, and
change the commit above.
