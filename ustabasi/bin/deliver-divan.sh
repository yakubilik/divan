#!/bin/sh
# The Divan app delivery: one signed Release build of the main checkout, installed on the
# paired iPhone. Run by the supervisor's delivery stage (config "deliveries"), inside the
# build lock, once every Divan ticket in flight has merged; never by a worker.
#
# Same recipe the tickets used by hand (builds/176-new-chat/build.sh, #176's install line).
# A phone that cannot be reached is not a failed delivery: the build is kept and the line
# `INSTALL-PENDING: <why>` tells the supervisor to report it as built but not installed.
#
# `--install-only` builds nothing: it installs the kept build ($OUT/Divan.app) and prints
# INSTALLED or INSTALL-PENDING the same way. The supervisor retries with it every 10 min
# while a delivery is installed-pending (night watch A39, 16 Oct 2026: three deliveries in a
# row ended "phone unreachable" and nothing tried again until the next merge).
set -eu
# The Divan checkout this file is in, unless DIVAN_REPO says otherwise. DIVAN_DEVICE is the
# phone's devicectl id (`xcrun devicectl list devices`); there is no default, a phone is yours.
# A delivery runs with an allowlisted environment, so it is set in the delivery's own command
# (`/usr/bin/env DIVAN_DEVICE=<id> /bin/sh .../deliver-divan.sh`, config.example.json).
REPO=${DIVAN_REPO:-$(cd "$(dirname "$0")/../.." && pwd)}
OUT=${DIVAN_BUILD_DIR:-${USTABASI_STATE_DIR:-$HOME/projects/.ustabasi}/builds/divan}
DEVICE=${DIVAN_DEVICE:?set DIVAN_DEVICE to the devicectl id of the phone, in the delivery command (/usr/bin/env DIVAN_DEVICE=<id> /bin/sh deliver-divan.sh)}
install_app() {
  if xcrun devicectl --timeout 120 device install app --device "$DEVICE" "$OUT/Divan.app"; then
    echo "INSTALLED on $DEVICE"
  else
    echo "INSTALL-PENDING: phone unreachable; build kept at $OUT/Divan.app"
  fi
}
if [ "${1:-}" = "--install-only" ]; then
  if [ ! -d "$OUT/Divan.app" ]; then
    echo "no kept build at $OUT/Divan.app" >&2
    exit 1
  fi
  echo "installing the kept build $OUT/Divan.app (tickets ${USTABASI_DELIVERY_TICKETS:--})"
  install_app
  exit 0
fi
cd "$REPO/app"
TEAM=$(python3 -c 'import json; print(json.load(open("identity.local.json"))["appleTeamId"])')
mkdir -p "$OUT"
echo "delivering $(git -C "$REPO" rev-parse --short HEAD) on $(git -C "$REPO" rev-parse --abbrev-ref HEAD) (tickets ${USTABASI_DELIVERY_TICKETS:--})"
# `ios/` is generated and gitignored, so the main checkout's copy goes stale: on 10 Oct 2026
# it was three days old, without a Swift file, the dependency and the icon merged since.
# It is regenerated whenever anything it is generated from has changed since the last time.
PRINT=$( (cat app.json app.config.js package.json package-lock.json 2>/dev/null
          find assets modules plugins -type f 2>/dev/null | LC_ALL=C sort | xargs shasum 2>/dev/null) | shasum | cut -d' ' -f1)
if [ ! -d ios ] || [ "$(cat "$OUT/prebuild.sha" 2>/dev/null)" != "$PRINT" ]; then
  npm install --no-audit --no-fund
  CI=1 npx expo prebuild --platform ios --clean --no-install
  (cd ios && pod install)
  echo "$PRINT" > "$OUT/prebuild.sha"
fi
WS=$(ls -d ios/*.xcworkspace | head -1)
SCHEME=$(basename "$WS" .xcworkspace)
# derived data is kept between deliveries: an incremental build is minutes, a clean one is not
xcodebuild -workspace "$WS" -scheme "$SCHEME" -configuration Release -destination generic/platform=iOS \
  -derivedDataPath "$OUT/dd" -allowProvisioningUpdates DEVELOPMENT_TEAM="$TEAM" CODE_SIGN_STYLE=Automatic \
  COMPILER_INDEX_STORE_ENABLE=NO DEBUG_INFORMATION_FORMAT=dwarf build
APP=$(ls -d "$OUT"/dd/Build/Products/Release-iphoneos/*.app | head -1)
rm -rf "$OUT/Divan.app"; cp -R "$APP" "$OUT/Divan.app"
echo "BUILT $OUT/Divan.app"
install_app
