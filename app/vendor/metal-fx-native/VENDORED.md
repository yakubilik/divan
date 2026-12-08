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

`README.md`, `package.json`, `tsconfig.json` and every file in `src/` but one
are byte for byte the upstream files. The port asks for react-native-worklets
0.7 or later; the app is on Expo SDK 54's 0.5.1 and runs it as it is, but for
one thing: in `src/MetalFx.tsx` the ring's glow was masked with `<Mask>`
(half the light everywhere, all of it on the band), which on the app's
react-native-skia 2.2 drew the catch-light as a dark rectangle. The same light
is drawn twice instead, at half everywhere and the other half clipped to the
band; the lines are marked `Divan:`.

The app reaches it only through `src/components/send-button.tsx`. To update
it, copy the upstream folder again over this one, make the same change, and
change the commit above.
