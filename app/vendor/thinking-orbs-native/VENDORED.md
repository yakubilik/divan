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

`src/`, `README.md`, `package.json` and `tsconfig.json` are byte for byte the
upstream files. Nothing in them is changed, not even an import: the port's one
dependency, `thinking-orbs/engine`, resolves from the app's own
`thinking-orbs` (pinned to the version the web panel uses, so the phone and the
panel draw from the same engine). Its verification scripts, lock file and
example app are not copied.

The app reaches it only through `src/components/orb.tsx`. To update it, copy
the four upstream items again over these and change the commit above.
