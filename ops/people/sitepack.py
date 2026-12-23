"""The site pack: what one shared Mac's multi-user setup knows about itself.

Divan's multi-user tools (this folder) carry the logic; everything that belongs
to one computer and one company is a folder of local files, the site pack,
read the way a brand pack is (docs/BRANDING.md):

    $DIVAN_SITE_DIR, else /Users/Shared/divan/site

    site.json        who the admin is, ports, paths, schedule (below)
    messages.json    the words sent to people and to the admin's phone
    doors.json       which Access mail reaches which daemon (door.py)
    repos.conf       the company repos people may prototype on
    limits.conf      disk limits, "NAME GB" lines and "default GB"
    brain/           the shared rules people's agents read: copied into an
                     empty brain once; rules-requests.md is appended once to
                     the brain's rules file (brain.rules_file)

The pack is trusted only when nobody but its owner (the admin or root) can
change it: no group or world write bit and no ACL granting a change, on the
folder, its parent or anything in it (the shared brand pack's rule).

`divan-people install` (run with sudo) validates site.json and messages.json
and writes what the root helpers need into /etc/divan-people, root-owned:
site.conf (KEY='value' lines, every value checked against a pattern that
leaves no quote, no newline and no shell syntax in it) and messages.json. The
root helpers read that copy, never the pack, so a change to the pack becomes
a change to what root does only through a sudo the admin typed.

Python 3.9 and the standard library only: this runs under /usr/bin/python3.
"""
from __future__ import annotations

import copy
import json
import os
import pwd
import re
import stat
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SITE_DIR = Path("/Users/Shared/divan/site")
CONF_DIR = Path("/etc/divan-people")
CONF = CONF_DIR / "site.conf"
MESSAGES = CONF_DIR / "messages.json"

NAME_RE = re.compile(r"^[a-z][a-z0-9]{1,14}$")              # divan-person's valid_name
GROUP_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
PATH_RE = re.compile(r"^/[A-Za-z0-9 ._/@+-]*$")              # absolute; a space for app bundles
WORD_RE = re.compile(r"^[A-Za-z0-9 ._@+-]{0,80}$")
PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}/$")
COMMAND_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
LABEL_RE = re.compile(r"^com\.divan\.[a-z0-9][a-z0-9.-]{0,60}$")
CLOCK_RE = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])$")
RANGE_RE = re.compile(r"^([0-9]{1,5}):([0-9]{1,5})$")
DOMAIN_RE = re.compile(r"^(?=.{4,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

# Every field, with the value a site that leaves it out gets. "~" is the
# admin's home; "@checkout" the admin's own Divan checkout.
DEFAULTS: dict = {
    "about": "",
    "admin": {
        "user": "",                       # required
        "checkout": "",                   # default: the checkout install runs from
        "daemon_port": 8790,
        "loopback_ports": [],             # the admin's own loopback doors (link door, gateways)
        "browser_ports": [9222],          # DevTools ports of the admin's browsers
    },
    # default_lang: the language a new person's panel and app open in
    # (config.toml `default_lang`, `en` or `tr`); empty, their device's.
    # link_domain: each person's daemon gets a link door of its own, for their
    # phone from anywhere, its tunnel at <name>-link.<link_domain>
    # (firewall.link_ports, docs/MULTIUSER.md); empty, nobody does.
    "people": {"group": "divanpeople", "first_port": 8801, "last_port": 8899, "default_lang": "",
               "link_domain": ""},
    "paths": {
        "code": "/opt/divan",
        "hermes": "/opt/hermes",
        "brain": "/opt/brain",
        "browsers": "/opt/browsers",
        "chrome_app": "",
        "repos": "/opt/repos",
        "requests": "/opt/divan-requests",
        "documents": "/Users/Shared/divan/documents",
        "memory_inbox": "/Users/Shared/divan/inbox/memory",
        # Where the admin's daemon keeps one socket per person for the company
        # board (its config.toml `board_door`, the same path); empty is no
        # board for people on this computer.
        "board_door": "/Users/Shared/divan/board",
        "state": "~/.divan/people",
        "hermes_source": "~/.hermes/hermes-agent",
    },
    "firewall": {
        "guard_ports": "8790:8899",
        "devtools_ports": "9222:9229",
        "browser_base": 20000,
        "browser_span": 100,
        "browser_ports": "20000:29999",
        # People's link doors and their carriers, a door at link_ports' first
        # port + (daemon port - people.first_port): only with people.link_domain.
        # It starts past people.last_port + 1, the last daemon's board gateway.
        "link_ports": "8901:9000",
        "uid_min": 502,
        "uid_max": 599,
        "tailnet_probe_ports": [22, 80, 443, 445, 3389, 5900, 8790],
    },
    "door": {"port": 8895},
    "requests": {
        "branch_prefix": "request/",
        "projects": "~/projects",
        "ustabasi": "@checkout/ustabasi/bin/ustabasi",
        "ustabasi_config": "~/projects/.ustabasi/config.json",
        "aliases": [],
    },
    "disk": {"floor_gb": 50, "warn_pct": 80, "stop_pct": 120},
    "memory": {"language": "English", "model": "sonnet", "author": "Memory keeper",
               "email": "memory-keeper@localhost"},
    "schedule": {"update_seconds": 900, "disk_seconds": 3600, "health": "04:00", "memory": "03:30"},
    "brain": {"rules_file": "rules.md"},
    "legacy": {"agents": [], "files": []},
}

# The words, in English unless the pack says otherwise. {name} fields are
# filled in by the code; a field a text leaves out is simply not said.
MESSAGES_DEFAULT: dict = {
    "health": {
        "title": "Divan: the isolation check failed",
        "body": "People with a problem:{people}. Details in {log}.",
    },
    "disk": {
        "floor_title": "Divan: the disk is filling up",
        "floor_body": "Only {free_gb} GB free. Everybody's daemon was stopped.",
        "stop_title": "Divan: {name} was stopped",
        "stop_body": "Using {gb} GB, the limit is {limit} GB. Their daemon was stopped.",
        "over_title": "Divan: {name} is over the limit",
        "over_body": "Using {gb} GB, the limit is {limit} GB. Their agent started cleaning up.",
        "warn_title": "Divan: {name} is near the limit",
        "warn_body": "Using {gb} GB, the limit is {limit} GB.",
    },
    "clean": {
        "title": "Disk clean-up",
        "question": "Disk clean-up is needed; may I delete these files?",
        "asked_marker": "may i delete",
        "push_body": "Your approval is needed to free space.",
        "prompt": (
            "Disk clean-up is needed: this user's folder is at {gb} GB, the limit is {limit} GB. "
            "At {stop_gb} GB this Divan will be stopped.\n\n"
            "Do this:\n"
            "1. Find the folders and files that take the most space in the home folder (with du, "
            "hidden folders included).\n"
            "2. Delete without asking what is plainly rubbish: caches, temporary files, old logs and "
            "build output, unfinished downloads.\n"
            "3. For the other large things, ask the user and stop. Begin your message with exactly "
            "this sentence: \"{question}\" Below it, one line for each: its path, its size and what "
            "it is. Delete none of them before the answer, and only those approved.\n"
            "4. If there is nothing to ask, ask nothing: say in one line how much space you freed "
            "and the folder's new size, and stop.\n\n"
            "Do not touch project code, memory files, or the .divan and .claude folders."),
        "demo_prompt": (
            "This is an example, not a real clean-up. Run no command. Only write: \"{question}\" "
            "and below it one line: \"~/example-file.zip, 3 GB, an old download\"."),
    },
    # A new production request, said to the admin by their Hermes in its home
    # chat (requests_admin.py notify): one `notice` per request, blank lines
    # between, and `notice_more` when there were more than fit in one message.
    "requests": {
        "notice_title": "Production requests",
        "notice": (
            "New production request from {person}, for {repo}: \"{title}\"\n\n"
            "In their words: {why}\n\n"
            "- Look closer: `{show}`\n"
            "- Approve: `{approve}`\n"
            "- Reject: `{reject}`"),
        "notice_more": "...and {count} more: `{list}` lists them all.",
    },
}


class SiteError(Exception):
    pass


# --- reading the pack -----------------------------------------------------------------------

_ACL_WRITE = re.compile(r"\ballow\b.*\b(write|append|add_file|add_subdirectory|delete|delete_child|"
                        r"writeattr|writeextattr|writesecurity|chown)\b")


def _acl_writable(path: Path) -> bool:
    try:
        out = subprocess.run(["/bin/ls", "-leRa", str(path)], capture_output=True, text=True, timeout=5).stdout
        out += subprocess.run(["/bin/ls", "-led", str(path), str(path.parent)], capture_output=True,
                              text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return True                      # cannot tell: not trusted
    return any(_ACL_WRITE.search(ln) for ln in out.splitlines() if re.match(r"\s*\d+: ", ln))


def owner_only(path: Path, owners: Tuple[int, ...]) -> str:
    """Why `path` cannot be trusted, or '': the folder, its parent and everything
    in it owned by one of `owners`, no group or world write bit, no link, no ACL
    that grants a change."""
    paths = [path.parent, path]
    try:
        for root, dirs, files in os.walk(path):
            paths += [Path(root) / n for n in dirs + files]
    except OSError as exc:
        return f"cannot read {path}: {exc.strerror}"
    for p in paths:
        try:
            st = p.lstat()
        except OSError as exc:
            return f"cannot read {p}: {exc.strerror}"
        if stat.S_ISLNK(st.st_mode):
            return f"{p} is a link"
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return f"{p} may be changed by its group or by anybody"
        if st.st_uid not in owners:
            return f"{p} belongs to uid {st.st_uid}, not to the admin or root"
    if os.uname().sysname == "Darwin" and _acl_writable(path):
        return f"an ACL lets somebody change {path}"
    return ""


def site_dir() -> Path:
    env = os.environ.get("DIVAN_SITE_DIR", "").strip()
    return Path(env).expanduser() if env else SITE_DIR


def _merge(base: dict, over: dict, where: str) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if k not in base:
            raise SiteError(f"{where}{k}: not a field this version knows")
        if isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise SiteError(f"{where}{k}: should be an object")
            out[k] = _merge(base[k], v, f"{where}{k}.")
        else:
            out[k] = v
    return out


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise SiteError(f"{path}: {exc}") from None
    if not isinstance(data, dict):
        raise SiteError(f"{path}: not a JSON object")
    return data


def load(pack: Path, checkout: Path) -> dict:
    """site.json merged over the defaults, checked, with "~" and "@checkout"
    resolved. SiteError says what is wrong."""
    raw = read_json(pack / "site.json")
    if not raw:
        raise SiteError(f"{pack / 'site.json'} is missing or empty")
    s = _merge(DEFAULTS, raw, "")
    admin = s["admin"]["user"]
    if not isinstance(admin, str) or not NAME_RE.match(admin):
        raise SiteError("admin.user: the admin's short user name is required")
    try:
        pw = pwd.getpwnam(admin)
        home, uid = pw.pw_dir, pw.pw_uid
    except KeyError:
        home, uid = f"/Users/{admin}", -1
    s["admin"]["home"], s["admin"]["uid"] = home, uid
    if not s["admin"]["checkout"]:
        s["admin"]["checkout"] = str(checkout)

    def resolve(v: str) -> str:
        if v.startswith("~/") or v == "~":
            v = home + v[1:]
        if v.startswith("@checkout"):
            v = s["admin"]["checkout"] + v[len("@checkout"):]
        return v
    s["admin"]["checkout"] = resolve(s["admin"]["checkout"])
    for k, v in s["paths"].items():
        s["paths"][k] = resolve(v) if isinstance(v, str) else v
    for k in ("projects", "ustabasi", "ustabasi_config"):
        s["requests"][k] = resolve(s["requests"][k])
    for item in s["legacy"]["files"]:
        if isinstance(item, dict):
            for k in ("from", "to"):
                if isinstance(item.get(k), str):
                    item[k] = resolve(item[k])
    check(s)
    return s


def _port(v, what: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not 1024 <= v <= 65535:
        if what.endswith("probe_ports") and isinstance(v, int) and 1 <= v <= 65535:
            return v
        raise SiteError(f"{what}: {v!r} is not a port")
    return v


def _range(v, what: str) -> Tuple[int, int]:
    m = RANGE_RE.match(str(v))
    if not m or not 1 <= int(m.group(1)) <= int(m.group(2)) <= 65535:
        raise SiteError(f"{what}: {v!r} is not LOW:HIGH")
    return int(m.group(1)), int(m.group(2))


def _int(v, lo: int, hi: int, what: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise SiteError(f"{what}: {v!r} is not a whole number from {lo} to {hi}")
    return v


def check(s: dict) -> None:
    a = s["admin"]
    _port(a["daemon_port"], "admin.daemon_port")
    for name in ("loopback_ports", "browser_ports"):
        if not isinstance(a[name], list):
            raise SiteError(f"admin.{name}: a list of ports")
        for p in a[name]:
            _port(p, f"admin.{name}")
    p = s["people"]
    if not GROUP_RE.match(str(p["group"])):
        raise SiteError("people.group: not a group name")
    first, last = _port(p["first_port"], "people.first_port"), _port(p["last_port"], "people.last_port")
    if first > last:
        raise SiteError("people.first_port is above people.last_port")
    if p["default_lang"] not in ("", "en", "tr"):
        raise SiteError("people.default_lang: en, tr or empty")
    for k, v in s["paths"].items():
        if k in ("chrome_app", "board_door") and v == "":
            continue
        if not isinstance(v, str) or not PATH_RE.match(v) or "/../" in v + "/" or "//" in v:
            raise SiteError(f"paths.{k}: {v!r} is not a plain absolute path")
    for k in ("checkout",):
        if not PATH_RE.match(a[k]):
            raise SiteError(f"admin.{k}: not a plain absolute path")
    f = s["firewall"]
    glo, ghi = _range(f["guard_ports"], "firewall.guard_ports")
    _range(f["devtools_ports"], "firewall.devtools_ports")
    blo, bhi = _range(f["browser_ports"], "firewall.browser_ports")
    _int(f["browser_base"], 1024, 65000, "firewall.browser_base")
    _int(f["browser_span"], 1, 1000, "firewall.browser_span")
    umin, umax = _int(f["uid_min"], 501, 60000, "firewall.uid_min"), _int(f["uid_max"], 501, 60000, "firewall.uid_max")
    if umin > umax:
        raise SiteError("firewall.uid_min is above firewall.uid_max")
    if not (glo <= first and last <= ghi):
        raise SiteError("people.first_port..last_port must lie inside firewall.guard_ports")
    if not glo <= a["daemon_port"] <= ghi:
        raise SiteError("admin.daemon_port must lie inside firewall.guard_ports")
    if not isinstance(f["tailnet_probe_ports"], list):
        raise SiteError("firewall.tailnet_probe_ports: a list of ports")
    for x in f["tailnet_probe_ports"]:
        _port(x, "firewall.tailnet_probe_ports")
    door = _port(s["door"]["port"], "door.port")
    if not glo <= door <= ghi:
        raise SiteError("door.port must lie inside firewall.guard_ports, which keeps other users off it")
    domain = p["link_domain"]
    if domain:
        if not isinstance(domain, str) or not DOMAIN_RE.match(domain):
            raise SiteError("people.link_domain: a domain name in lowercase (example.org), or empty")
        llo, lhi = _range(f["link_ports"], "firewall.link_ports")
        # The daemon on people.last_port has its board gateway on the port after
        # it: a range that starts there gives somebody's door to that gateway.
        if llo <= last + 1:
            raise SiteError("firewall.link_ports must start above people.last_port + 1, the last "
                            "daemon's board gateway")
        if lhi - llo < last - first + 1:
            raise SiteError("firewall.link_ports must hold a door and a carrier for every port of "
                            "people.first_port..last_port")
        dlo, dhi = _range(f["devtools_ports"], "firewall.devtools_ports")
        for lo, hi, what in ((glo, ghi, "guard_ports"), (dlo, dhi, "devtools_ports"), (blo, bhi, "browser_ports")):
            if llo <= hi and lo <= lhi:
                raise SiteError(f"firewall.link_ports must not overlap firewall.{what}")
        if any(llo <= x <= lhi for x in a["loopback_ports"] + a["browser_ports"]):
            raise SiteError("firewall.link_ports must not hold a port of the admin's (admin.loopback_ports, browser_ports)")
    r = s["requests"]
    if not PREFIX_RE.match(str(r["branch_prefix"])):
        raise SiteError("requests.branch_prefix: lowercase letters, digits, - and _, ending in /")
    for k in ("projects", "ustabasi", "ustabasi_config"):
        if not PATH_RE.match(r[k]):
            raise SiteError(f"requests.{k}: not a plain absolute path")
    if not isinstance(r["aliases"], list) or not all(isinstance(x, str) and COMMAND_RE.match(x) for x in r["aliases"]):
        raise SiteError("requests.aliases: a list of command names (lowercase letters, digits and -)")
    d = s["disk"]
    _int(d["floor_gb"], 1, 100000, "disk.floor_gb")
    _int(d["warn_pct"], 1, 1000, "disk.warn_pct")
    _int(d["stop_pct"], 1, 1000, "disk.stop_pct")
    for k, v in s["memory"].items():
        if not isinstance(v, str) or not v or not WORD_RE.match(v):
            raise SiteError(f"memory.{k}: letters, digits, space and ._@+- only")
    c = s["schedule"]
    _int(c["update_seconds"], 60, 86400, "schedule.update_seconds")
    _int(c["disk_seconds"], 60, 86400, "schedule.disk_seconds")
    for k in ("health", "memory"):
        if not CLOCK_RE.match(str(c[k])):
            raise SiteError(f"schedule.{k}: HH:MM")
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}\.md$", str(s["brain"]["rules_file"])):
        raise SiteError("brain.rules_file: the name of a .md file in the brain")
    lg = s["legacy"]
    if not isinstance(lg["agents"], list) or not all(isinstance(x, str) and LABEL_RE.match(x) for x in lg["agents"]):
        raise SiteError("legacy.agents: a list of com.divan.* launchd labels")
    if not isinstance(lg["files"], list):
        raise SiteError("legacy.files: a list of {from, to}")
    for item in lg["files"]:
        if (not isinstance(item, dict) or set(item) != {"from", "to"}
                or not all(isinstance(item[k], str) and PATH_RE.match(item[k]) for k in ("from", "to"))):
            raise SiteError("legacy.files: each is {\"from\": PATH, \"to\": PATH}")


def messages(pack: Path) -> dict:
    """messages.json merged over the English words; every value a string."""
    raw = read_json(pack / "messages.json")
    raw.pop("about", None)
    m = _merge(MESSAGES_DEFAULT, raw, "messages.")
    for sect in m.values():
        for k, v in sect.items():
            if not isinstance(v, str) or len(v) > 8000:
                raise SiteError(f"messages: {k} is not text of at most 8000 characters")
    return m


def fill(text: str, **values) -> str:
    """{name} fields replaced by values; nothing else in the text is read."""
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


# --- the root-owned copy --------------------------------------------------------------------

def conf_values(s: dict, pack: Path) -> Dict[str, str]:
    """The flat KEY -> value map written to site.conf; every script reads these names."""
    a, p, f, r = s["admin"], s["paths"], s["firewall"], s["requests"]
    ints = lambda xs: " ".join(str(x) for x in xs)  # noqa: E731
    return {
        "SITE_DIR": str(pack),
        "ADMIN": a["user"], "ADMIN_UID": str(a["uid"]), "ADMIN_HOME": a["home"],
        "CHECKOUT": a["checkout"], "ADMIN_PORT": str(a["daemon_port"]),
        "ADMIN_LOOPBACK_PORTS": ints(a["loopback_ports"]), "ADMIN_BROWSER_PORTS": ints(a["browser_ports"]),
        "GROUP": s["people"]["group"],
        "FIRST_PORT": str(s["people"]["first_port"]), "LAST_PORT": str(s["people"]["last_port"]),
        "PEOPLE_DEFAULT_LANG": s["people"]["default_lang"],
        "LINK_DOMAIN": s["people"]["link_domain"],
        "LINK_PORTS": f["link_ports"] if s["people"]["link_domain"] else "",
        "CODE": p["code"], "HERMES": p["hermes"], "BRAIN": p["brain"], "BROWSERS": p["browsers"],
        "CHROME": p["browsers"] + "/chrome-bin", "CHROME_APP": p["chrome_app"],
        "REPOS": p["repos"], "SPOOL": p["requests"], "DOCUMENTS": p["documents"],
        "INBOX": p["memory_inbox"], "BOARD_DOOR": p["board_door"], "STATE": p["state"], "HERMES_SOURCE": p["hermes_source"],
        "GUARD_PORTS": f["guard_ports"], "DEVTOOLS_PORTS": f["devtools_ports"],
        "BROWSER_BASE": str(f["browser_base"]), "BROWSER_SPAN": str(f["browser_span"]),
        "BROWSER_PORTS": f["browser_ports"], "UID_MIN": str(f["uid_min"]), "UID_MAX": str(f["uid_max"]),
        "TAILNET_PROBE_PORTS": ints(f["tailnet_probe_ports"]),
        "DOOR_PORT": str(s["door"]["port"]),
        "BRANCH_PREFIX": r["branch_prefix"], "PROJECTS": r["projects"], "USTABASI": r["ustabasi"],
        "USTABASI_CONFIG": r["ustabasi_config"], "REQUEST_TOOL": "/usr/local/bin/divan-request",
        "DISK_FLOOR_GB": str(s["disk"]["floor_gb"]), "DISK_WARN_PCT": str(s["disk"]["warn_pct"]),
        "DISK_STOP_PCT": str(s["disk"]["stop_pct"]),
        "MEMORY_LANGUAGE": s["memory"]["language"], "MEMORY_MODEL": s["memory"]["model"],
        "MEMORY_AUTHOR": s["memory"]["author"], "MEMORY_EMAIL": s["memory"]["email"],
        "RULES_FILE": s["brain"]["rules_file"],
    }


SAFE_VALUE = re.compile(r"^[A-Za-z0-9 ._/@:+,-]*$")


def render_conf(values: Dict[str, str]) -> str:
    lines = ["# Written by divan-people install from the site pack. Do not edit: edit the pack",
             "# and run the install again. Every value is single-quoted and holds no quote."]
    for k in sorted(values):
        v = values[k]
        if not SAFE_VALUE.match(v):
            raise SiteError(f"{k}: {v!r} has a character site.conf does not carry")
        lines.append(f"{k}='{v}'")
    return "\n".join(lines) + "\n"


CONF_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)='([^']*)'$")


def read_conf(path: Optional[Path] = None) -> Dict[str, str]:
    """site.conf as a dict. The installed one is used only when root owns it and
    nobody else may change it; $DIVAN_PEOPLE_CONF names another (tests, and a
    user's own tools, which only ever affect that user)."""
    env = os.environ.get("DIVAN_PEOPLE_CONF", "").strip()
    if path is None:
        path = Path(env) if env and os.getuid() != 0 else CONF
        if path == CONF:
            for p in (CONF_DIR, CONF):
                st = os.lstat(p)
                if st.st_uid != 0 or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or stat.S_ISLNK(st.st_mode):
                    raise SiteError(f"{p} is not root's alone; run divan-people install again")
    out = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        m = CONF_LINE.match(ln)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def read_messages(path: Optional[Path] = None) -> dict:
    """The installed messages.json (or $DIVAN_PEOPLE_MESSAGES), over the English words."""
    env = os.environ.get("DIVAN_PEOPLE_MESSAGES", "").strip()
    p = path or (Path(env) if env and os.getuid() != 0 else MESSAGES)
    try:
        raw = read_json(p)
        raw.pop("about", None)
        return _merge(MESSAGES_DEFAULT, raw, "messages.")
    except SiteError:
        return copy.deepcopy(MESSAGES_DEFAULT)


def limits(text: str) -> List[Tuple[str, int]]:
    """'NAME GB' pairs of limits.conf, in order; anything else is skipped."""
    out = []
    for ln in text.splitlines():
        parts = ln.split()
        if len(parts) == 2 and (NAME_RE.match(parts[0]) or parts[0] == "default") and parts[1].isdigit():
            out.append((parts[0], int(parts[1])))
    return out
