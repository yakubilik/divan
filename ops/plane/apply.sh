#!/bin/sh
# Stage Divan's Plane assets on the ThinkPad, then activate a checked release.
# Run from the Mac after every Plane upgrade: sh ops/plane/apply.sh
set -eu
HOST=${PLANE_HOST:-yakup@thinkpad}
HERE=$(cd "$(dirname "$0")" && pwd)
# Fail before touching the remote site when a local asset set is missing.
for asset in "$HOME"/.divan/project-icons/*.png "$HERE"/covers/*.jpg; do
  [ -f "$asset" ] || { echo "Missing asset: $asset" >&2; exit 1; }
done
STAGE=$(ssh "$HOST" 'cd ~/plane && mkdir -p divan-patch/releases && mktemp -d divan-patch/releases/release.XXXXXXXX')
case "$STAGE" in
  divan-patch/releases/release.*) ;;
  *) echo "Invalid staging directory" >&2; exit 1 ;;
esac
# Only the deployment script changes the active mount. Interrupted copies
# leave an unused staging directory and the previous site intact.
scp -q "$HERE/patch_logo.py" "$HERE/deploy.sh" "$HOST:plane/$STAGE/"
ssh "$HOST" "cd ~/plane && mkdir -p '$STAGE/logos/covers'"
scp -q "$HOME"/.divan/project-icons/*.png "$HOST:plane/$STAGE/logos/"
scp -q "$HERE"/covers/*.jpg "$HOST:plane/$STAGE/logos/covers/"
ssh "$HOST" "cd ~/plane && sh '$STAGE/deploy.sh' '$STAGE'"
