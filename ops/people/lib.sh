# Sourced by the admin's jobs in this folder (update-people.sh, health.sh,
# disk-limits.sh, memory-keeper.sh). They run as the admin, from the admin's
# own checkout, which the Divan updater keeps on origin/main: a change here
# reaches them without anything being installed again.
#
# What they know about this computer comes from /etc/divan-people/site.conf,
# the root-owned copy of the site pack that `divan-people install` writes, so
# the admin's jobs and the root helpers always agree. $DIVAN_PEOPLE_CONF names
# another one (the tests); $DIVAN_SITE_DIR another site pack, for the files
# read live from it (repos.conf, limits.conf); $DIVAN_PEOPLE_STATE another
# folder for logs and state. Nothing is ever written into the checkout: an
# untracked file there would stop the updater.
PEOPLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

load_site() {
  local conf=${DIVAN_PEOPLE_CONF:-/etc/divan-people/site.conf} p m
  if [ ! -f "$conf" ]; then
    echo "$(basename "$0"): $conf is not there; run: sudo python3 $PEOPLE_DIR/divan-people install" >&2
    exit 1
  fi
  if [ -z "${DIVAN_PEOPLE_CONF:-}" ]; then
    for p in "${conf%/*}" "$conf"; do
      m=$(stat -f %Lp "$p")
      if [ -L "$p" ] || [ "$(stat -f %u "$p")" != 0 ] || [ $(( 8#$m & 8#022 )) != 0 ]; then
        echo "$(basename "$0"): $p is not root's alone; refusing it" >&2
        exit 1
      fi
    done
  fi
  # shellcheck disable=SC1090
  . "$conf"
  SITE=${DIVAN_SITE_DIR:-$SITE_DIR}
  STATE=${DIVAN_PEOPLE_STATE:-$STATE}
  mkdir -p "$STATE"
  HELPER=/usr/local/sbin/divan-person
  ADMIN_PY="$CHECKOUT/daemon/.venv/bin/python"
}

stamp() { date '+%Y-%m-%d %H:%M:%S'; }
