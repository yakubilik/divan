#!/bin/sh
# Invoked by apply.sh inside Plane's directory, after all uploads finish.
# General Compose overrides and previous asset releases are never replaced.
set -eu
STAGE=$1
PROJECT_DIR=$(pwd -P)
[ -d "$STAGE/logos/covers" ]
for asset in "$STAGE"/logos/*.png "$STAGE"/logos/covers/*.jpg; do
  [ -f "$asset" ] || { echo "Missing staged asset: $asset" >&2; exit 1; }
done

# Let Compose resolve its own file selection, includes, custom COMPOSE_FILE,
# environment and relative paths. Its merged model preserves operator layers
# without guessing which override files the installation uses.
umask 077
trap 'rm -f "$STAGE/base.json"' EXIT
trap 'exit 130' HUP INT TERM
docker compose -p plane --project-directory "$PROJECT_DIR" --env-file plane.env config --format json > "$STAGE/base.json"
DIVAN=docker-compose.divan.yml
compose() {
  layer=$1; shift
  if [ -n "$layer" ]; then set -- -f "$layer" "$@"; fi
  # The first file is staged, but relative paths in an older Divan override
  # still belong to the installation, including during rollback.
  docker compose -p plane --project-directory "$PROJECT_DIR" --env-file plane.env -f "$STAGE/base.json" "$@"
}

# Extract the pristine image, never the running container. Separate commands
# ensure a failed docker export cannot be hidden by a successful tar process.
REL=$(sed -n 's/^APP_RELEASE=//p' plane.env)
REL=${REL:-v1.4.3}
mkdir "$STAGE/src"
docker run --rm --entrypoint tar "makeplane/plane-frontend:$REL" -C /usr/share/nginx/html -cf - . > "$STAGE/site.tar"
tar -C "$STAGE/src" -xf "$STAGE/site.tar"
FOLDER=$(python3 "$STAGE/patch_logo.py" "$STAGE/src" "$STAGE/html")
cp -R "$STAGE/logos" "$STAGE/html/divan-logos"
# Staging is private, but nginx's worker must read the bind-mounted site.
chmod -R a+rX "$STAGE/html"
[ -s "$STAGE/html/index.html" ] && [ -d "$STAGE/html/$FOLDER" ]
# JSON is also Compose YAML. An absolute bind source keeps the mount correct
# when the first Compose file lives in the staging directory.
python3 - "$STAGE" <<'PYTHON'
import json
from pathlib import Path
import sys
stage = Path(sys.argv[1])
(stage / "compose.yml").write_text(json.dumps({"services": {"web": {"volumes": [
    {"type": "bind", "source": str((stage / "html").resolve()),
     "target": "/usr/share/nginx/html", "read_only": True}
]}}}))
PYTHON
compose "$STAGE/compose.yml" config --quiet

PREVIOUS=
if [ -e "$DIVAN" ]; then
  cp -p "$DIVAN" "$STAGE/previous-compose.yml"
  PREVIOUS=$DIVAN
fi
rollback() {
  result=$?
  trap - EXIT HUP INT TERM
  if [ "$result" -ne 0 ]; then
    if [ -n "$PREVIOUS" ]; then
      mv "$STAGE/previous-compose.yml" "$DIVAN"
    else
      rm -f "$DIVAN"
    fi
    if ! compose "$PREVIOUS" up -d --force-recreate --wait --wait-timeout 60 web; then
      echo "Plane rollback failed; all asset releases were retained for recovery" >&2
    fi
  fi
  rm -f "$STAGE/base.json"
  exit "$result"
}
trap rollback EXIT
trap 'exit 130' HUP INT TERM
# An atomic file replacement selects a complete immutable release. Recreating
# the container is required: a bind mount keeps its old directory otherwise.
cp "$STAGE/compose.yml" "$STAGE/activate.yml"
mv "$STAGE/activate.yml" "$DIVAN"
compose "$DIVAN" up -d --force-recreate --wait --wait-timeout 60 web
compose "$DIVAN" exec -T web sh -s <<'HEALTH'
set -eu
# Frontend releases do not all use port 80. Check the installed listener.
port=$(nginx -T 2>&1 | awk '$1 == "listen" && $0 !~ / ssl/ {
  gsub(/;/, "", $2); n = split($2, a, ":")
  if (a[n] ~ /^[0-9]+$/) { print a[n]; exit }
}')
[ -n "$port" ]
wget -q -T 10 -O /dev/null "http://127.0.0.1:$port/"
HEALTH
trap - EXIT HUP INT TERM
rm -rf "$STAGE/src" "$STAGE/site.tar" "$STAGE/logos" "$STAGE/base.json"
echo "Patched into /$FOLDER; logos at /divan-logos/<slug>.png"
