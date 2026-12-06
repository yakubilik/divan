# Where this folder comes from

`thinking-orbs-native` is the React Native port of Thinking orbs by Jakub
Antalik (MIT, see `LICENSE`). It is not published to npm, so it is copied here
from the library's own repository:

- repository: https://github.com/Jakubantalik/Libraries.dev
- folder: `packages/thinking-orbs/ports/react-native/thinking-orbs-native`
- commit: `a1b5bde2fb00fcecc4143f0f1d516f3bb5e5759a`
- `LICENSE` is `packages/thinking-orbs/LICENSE` from the same commit: the port
  folder itself carries no licence file and its `package.json` says MIT, by the
  same author.

`README.md`, `package.json`, `tsconfig.json` and `src/index.ts`, `src/theme.ts`
and `src/types.ts` are byte for byte the upstream files. `src/ThinkingOrb.tsx`
is too, but for one import path, and nothing else in it is changed:

```diff
-import { MODE_FRAMES, resolvePreset } from 'thinking-orbs/engine';
+import { MODE_FRAMES, resolvePreset } from '../../../src/orb-engine';
```

`app/src/orb-engine.ts` hands it the library's own `resolvePreset` and
`MODE_FRAMES`, with one thing done to each frame that the browser does on the web: an opacity over
1 is read as 1. The engine gives some `weaving` dots an opacity a hair over 1;
the web painter writes it into an `rgba()` colour and the canvas clamps it, so
on libraries.dev those dots are fully bright, while Skia does not clamp a float
colour and drew them black. With the clamp the phone draws what the page draws.

The engine itself, `thinking-orbs`, is installed from npm at the version the
web panel uses, so the phone and the panel draw from the same code. The port's
verification scripts, lock file and example app are not copied.
`app/scripts/test-orb.cjs` holds each copied file to its upstream SHA-256, with
that one line put back.

The app reaches it only through `src/components/orb.tsx`. To update it, copy
the four upstream items again over these and change the commit above.
