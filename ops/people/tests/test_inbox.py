#!/usr/bin/env python3
"""Shared project memory for people, the part outside the daemon: the
`memory_inbox` line `divan-person add`, `board` and `inbox` write into a
person's config.toml, from INBOX in site.conf (the site pack's
paths.memory_inbox), only ever together with the company board, and the
daemon reading it back.

Run with the daemon's Python and PYTHONPATH naming the daemon folder (run.sh
does); temp folders only, no sudo, no network."""
import os, pwd, shutil, subprocess, sys, tempfile
from pathlib import Path
try:
    import tomllib
except ModuleNotFoundError:
    # A bare python3 older than 3.11: see test_notice.py.
    for entry in os.environ.get("PYTHONPATH", "").split(os.pathsep):
        py = Path(entry or ".") / ".venv" / "bin" / "python3"
        if entry and py.exists() and Path(sys.executable).resolve() != py.resolve():
            os.execv(str(py), [str(py), *sys.argv])
    raise
HERE = Path(__file__).resolve().parent.parent          # ops/people
DAEMON = HERE.parent.parent / "daemon"
TMP = Path(tempfile.mkdtemp(prefix="divan-inbox-")).resolve()
__import__("atexit").register(shutil.rmtree, TMP, True)
sys.path.insert(0, str(HERE))
import sitepack  # noqa: E402

ME = pwd.getpwuid(os.getuid()).pw_name
SRC = (HERE / "root" / "divan-person").read_text()
INBOX = str(TMP / "inbox" / "memory")

bad = 0
def check(ok, label, detail=""):
    global bad; bad += not ok
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok else f"  -- {detail}"))

# --- the site pack -----------------------------------------------------------------------------
print("site pack: the memory inbox")
pack = TMP / "pack"; pack.mkdir()
(pack / "site.json").write_text('{"admin": {"user": "ada"}, "paths": {"memory_inbox": "/srv/inbox/memory"}}')
check(sitepack.conf_values(sitepack.load(pack, Path("/checkout")), pack)["INBOX"] == "/srv/inbox/memory",
      "paths.memory_inbox is INBOX in site.conf, which divan-person reads")

# --- divan-person add and inbox: config.toml ---------------------------------------------------
print("divan-person: memory_inbox")
home = TMP / "home"; home.mkdir()
toml = home / ".divan" / "config.toml"
py = TMP / "code/daemon/.venv/bin/python"; py.parent.mkdir(parents=True)
py.write_text(f"#!/bin/sh\nPYTHONPATH='{DAEMON}' exec '{sys.executable}' \"$@\"\n"); py.chmod(0o755)
def person(line, inbox=INBOX, member=True, door=f"{TMP}/board", group="divanpeople"):
    """divan-person sourced, its functions run on a home in the temp folder."""
    return subprocess.run(["/bin/bash", "-c", f"""
source "{HERE}/root/divan-person"; set +e
CODE="{TMP}/code"; BRAIN="{TMP}/brain"; BOARD_DOOR="{door}"; INBOX="{inbox}"; GROUP="{group}"
is_person() {{ {"true" if member else "false"}; }}
as_person() {{ shift; /usr/bin/env HOME="{home}" DIVAN_HOME="{home}/.divan" "$@"; }}
{line}"""], capture_output=True, text=True)
def read():
    return tomllib.loads(toml.read_text())
def daemon_reads():
    """What the person's daemon makes of the file: its own Config.load()."""
    r = subprocess.run([str(py), "-c", "from divan.config import Config; print(Config.load().memory_inbox)"],
                       capture_output=True, text=True, env={**os.environ, "DIVAN_HOME": str(home / ".divan")})
    return r.stdout.strip() if r.returncode == 0 else "error: " + r.stderr[-300:]

r = person(f"home_files {ME} 8801")
first = read()
check(first.get("memory_inbox") == INBOX and first["port"] == 8801
      and first.get("board_home") == f"{TMP}/board/{ME}.sock",
      "a new person's config.toml names the memory inbox of site.conf, beside the board", r.stderr + str(first))
check("\n  home_files \"$name\" \"$port\"\n" in SRC.split("cmd_add() {")[1].split("\n}\n")[0], "and `add` writes that file")
check(daemon_reads() == INBOX, "which their daemon reads as its memory_inbox", daemon_reads())
r = person(f"cmd_inbox {ME} off")
check(r.returncode == 0 and "memory_inbox" not in read() and "memory inbox: off" in r.stdout,
      "inbox NAME off takes the line out", r.stdout + r.stderr)
check(daemon_reads() == "", "and the daemon offers no note tool then", daemon_reads())
check({k: v for k, v in first.items() if k != "memory_inbox"} == read(), "and changes nothing else")
r = person(f"cmd_inbox {ME}")
check(r.returncode == 0 and read() == first and oct(toml.stat().st_mode)[-3:] == "600"
      and f"memory inbox: {INBOX}" in r.stdout,
      "inbox NAME, for a person already there, puts it back and changes nothing else", r.stdout + r.stderr)
before = toml.read_text()
for label, r in [("a path from the caller", person(f"cmd_inbox {ME} /tmp/elsewhere")),
                 ("a name that is a path", person("cmd_inbox ../x")),
                 ("a user this tool did not make", person(f"cmd_inbox {ME} off", member=False)),
                 ("a site with no memory inbox", person(f"cmd_inbox {ME}", inbox=""))]:
    check(r.returncode != 0 and toml.read_text() == before, f"refused: {label}", r.stdout + r.stderr)
toml.unlink()
person(f"home_files {ME} 8801", inbox="")
check("memory_inbox" not in read(), "a site with no inbox writes no line for a new person")
person(f"home_files {ME} 8805")
check("memory_inbox" not in read() and "8805" not in toml.read_text(), "add again leaves a person's own file alone")
# --- a person without the company board: never an inbox -----------------------------------------
# Only the board tells a person's daemon the company's products from their own:
# an inbox without it would put notes on their own products into everybody's memory.
print("divan-person: the inbox goes with the board")
toml.unlink()
r = person(f"home_files {ME} 8801", door="")
check("memory_inbox" not in read() and "board_home" not in read(),
      "a new person on a site with no board door gets no inbox", r.stderr + toml.read_text())
before = toml.read_text()
for label, r in [("a person with no board yet", person(f"cmd_inbox {ME}")),
                 ("a site with no board door", person(f"cmd_inbox {ME}", door=""))]:
    check(r.returncode != 0 and toml.read_text() == before, f"inbox refused: {label}", r.stdout + r.stderr)
check(daemon_reads() == "", "and their daemon has no inbox", daemon_reads())
r = person(f"cmd_board {ME}")
check(read().get("board_home") == f"{TMP}/board/{ME}.sock" and read().get("memory_inbox") == INBOX
      and "memory inbox: " + INBOX in r.stdout, "board NAME gives the board and the inbox together", r.stdout + r.stderr)
check(daemon_reads() == INBOX, "which the daemon reads", daemon_reads())
r = person(f"cmd_board {ME} off")
check(r.returncode == 0 and "board_home" not in read() and "memory_inbox" not in read()
      and "memory inbox: off" in r.stdout, "board NAME off takes both away", r.stdout + r.stderr)
check(daemon_reads() == "", "and the daemon offers no note tool then", daemon_reads())
r = person(f"cmd_board {ME}", inbox="")
check("board_home" in read() and "memory_inbox" not in read(), "a site with no inbox gives the board alone",
      r.stdout + r.stderr)
r = person(f"cmd_board {ME} off")
toml.unlink()
r = person(f"home_files {ME} 8801", group="studio")
check(read().get("memory_inbox") == INBOX and read().get("board_group") == "studio",
      "a site whose people's group is not divanpeople names it beside the inbox", r.stderr + toml.read_text())
r = person(f"cmd_inbox {ME} off", group="studio")
r = person(f"cmd_inbox {ME}", group="studio")
check(read().get("memory_inbox") == INBOX and read().get("board_group") == "studio", "and so does inbox NAME",
      r.stdout + r.stderr)
check('  inbox)   shift; cmd_inbox "$@" ;;' in SRC and "inbox NAME [off]" in SRC.split("*) die \"usage:")[1],
      "divan-person inbox is a command, in the usage line")

print("failed" if bad else "all good"); sys.exit(bool(bad))
