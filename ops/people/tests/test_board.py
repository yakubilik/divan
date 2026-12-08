#!/usr/bin/env python3
"""The company board for people, the parts outside the daemon: BOARD_DOOR in
site.conf, the `board_home` line `divan-person add` and `board` write, and the
probes `divan-person check` runs, against a real door of a real daemon's.

Run with the daemon's Python and PYTHONPATH naming the daemon folder (run.sh
does); temp folders only, no sudo, no network. Never the admin's daemon, board
or queue."""
import asyncio, json, os, pwd, shutil, subprocess, sys, tempfile, tomllib
from pathlib import Path
try:
    import uvicorn  # noqa: F401
except ModuleNotFoundError:
    # A bare python3 lacks the daemon's packages: see test_notice.py.
    for entry in os.environ.get("PYTHONPATH", "").split(os.pathsep):
        py = Path(entry or ".") / ".venv" / "bin" / "python3"
        if entry and py.exists() and Path(sys.executable).resolve() != py.resolve():
            os.execv(str(py), [str(py), *sys.argv])
    raise
HERE = Path(__file__).resolve().parent.parent          # ops/people
DAEMON = HERE.parent.parent / "daemon"
# In /tmp: the path of a socket has room for about a hundred characters.
TMP = Path(tempfile.mkdtemp(prefix="dvb", dir="/tmp")).resolve()
__import__("atexit").register(shutil.rmtree, TMP, True)
# Set before divan is imported: its home, and whose queue it reads.
os.environ.update(DIVAN_HOME=str(TMP / "admin"), USTABASI_STATE_DIR=str(TMP / "queue"),
                  USTABASI_CLI=str(TMP / "no-queue"))
os.environ.pop("DIVAN_PORT", None)
sys.path[:0] = [str(DAEMON), str(HERE)]
import sitepack
from divan import boarddoor
from divan import server as servermod
from divan.config import Config

ME, OTHER = pwd.getpwuid(os.getuid()).pw_name, "nobody"
SRC = (HERE / "root" / "divan-person").read_text()
DOOR = TMP / "board"

bad = 0
def check(ok, label, detail=""):
    global bad; bad += not ok
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok else f"  -- {detail}"))

# --- the site pack ---------------------------------------------------------------------------
print("site pack: the board door")
pack = TMP / "pack"; pack.mkdir()
def conf(paths):
    (pack / "site.json").write_text(json.dumps({"admin": {"user": "ada"}, "paths": paths}))
    return sitepack.conf_values(sitepack.load(pack, Path("/checkout")), pack)["BOARD_DOOR"]
check(conf({}) == "/Users/Shared/divan/board", "BOARD_DOOR has its default", conf({}))
check(conf({"board_door": "/opt/board"}) == "/opt/board" and conf({"board_door": ""}) == "",
      "a pack may name another folder, or none")

# --- divan-person add and board: config.toml ---------------------------------------------------
print("divan-person: board_home")
home = TMP / "home"; home.mkdir()
toml = home / ".divan" / "config.toml"
py = TMP / "code/daemon/.venv/bin/python"; py.parent.mkdir(parents=True)
py.write_text(f"#!/bin/sh\nPYTHONPATH='{DAEMON}' exec '{sys.executable}' \"$@\"\n"); py.chmod(0o755)
def person(line, door=DOOR, member=True):
    """divan-person sourced, its functions run on a home in the temp folder."""
    return subprocess.run(["/bin/bash", "-c", f"""
source "{HERE}/root/divan-person"; set +e
CODE="{TMP}/code"; BRAIN="{TMP}/brain"; BOARD_DOOR="{door}"
is_person() {{ {"true" if member else "false"}; }}
as_person() {{ shift; /usr/bin/env HOME="{home}" DIVAN_HOME="{home}/.divan" "$@"; }}
{line}"""], capture_output=True, text=True)
mine = f"{DOOR}/{ME}.sock"
r = person(f"home_files {ME} 8801")
first = tomllib.loads(toml.read_text())
check(first.get("board_home") == mine and first["port"] == 8801, "a new person's config.toml names their socket",
      r.stderr + str(first))
check(first.get("pool", {}).get("enabled") is True, "and has the account pool on, as people share the sign-ins", str(first))
check("\n  home_files \"$name\" \"$port\"\n" in SRC.split("cmd_add() {")[1].split("\n}\n")[0], "and `add` writes that file")
r = person(f"cmd_board {ME} off")
check(r.returncode == 0 and "board_home" not in tomllib.loads(toml.read_text()), "board NAME off takes the line out", r.stderr)
person(f"home_files {ME} 8805")
check("board_home" not in toml.read_text() and "8805" not in toml.read_text(), "add again leaves a person's own file alone")
r = person(f"cmd_board {ME}")
check(tomllib.loads(toml.read_text()) == first and oct(toml.stat().st_mode)[-3:] == "600",
      "board NAME puts it back, and changes nothing else", r.stderr)
for label, r in [("a path from the caller", person(f"cmd_board {ME} /tmp/x.sock")),
                 ("a name that is a path", person("cmd_board ../x")),
                 ("a user this tool did not make", person(f"cmd_board {ME} off", member=False)),
                 ("a site with no board door", person(f"cmd_board {ME}", door=""))]:
    check(r.returncode != 0 and tomllib.loads(toml.read_text()) == first, f"refused: {label}", r.stdout + r.stderr)

# --- divan-person check: the probes -------------------------------------------------------------
# Run as the one user a test has, who also owns the sockets. With the owner's
# bits off a socket, what is left is its ACL, which is all a person has.
print("divan-person check: board probes")
probes = SRC.split("    # probes: board begin\n")[1].split("    # probes: board end\n")[0]
helpers = "".join(ln + "\n" for ln in SRC.splitlines() if ln.lstrip().startswith(("yes() {", "no()  {")))
check('no  "reach the daemon of $admin on this computer" "nc -z -G 2 127.0.0.1 $ADMIN_PORT"' in SRC
      and 'BOARD_DOOR="$BOARD_DOOR"' in SRC.split("cmd_check() {")[1],
      "the admin's daemon port stays a probe that must be refused, and the probes are told the folder")
async def probe():
    r = await asyncio.to_thread(subprocess.run, ["/bin/sh", "-c", helpers + f"others={OTHER}\n" + probes],
                                capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "BOARD_DOOR": str(DOOR)})
    return r.stdout.splitlines()

OWN, THEIRS = "reach the company board through their own socket", f"use the board socket of {OTHER}"
async def main():
    boarddoor.members = lambda group: [ME, OTHER]
    # The door turns away whoever is not the socket's person, which would hide
    # a socket that lets them in from the probe: here both people are this user.
    boarddoor.uid_of = lambda name: os.getuid()
    cfg = Config.load()
    cfg.refresh_tunnel()
    cfg.board_door = str(DOOR)
    srv = servermod.Server(cfg)
    srv.golive.cli = TMP / "no-divan-people"
    door = boarddoor.BoardDoor(srv)
    await door.sync()
    try:
        for name in (ME, OTHER):
            (DOOR / f"{name}.sock").chmod(0)
        out = await probe()
        check(out == [f"ok    {OWN}", f"ok    {THEIRS}: refused"], "both hold on the door as the daemon makes it", out)
        (DOOR / f"{OTHER}.sock").chmod(0o600)
        out = await probe()
        check(out == [f"ok    {OWN}", f"FAIL  {THEIRS} (should be refused)"], "a socket somebody else can use is a FAIL", out)
    finally:
        await door.close(list(door.opened))
    out = await probe()
    check(out[0] == f"FAIL  {OWN} (should work)", "and so is a board that is not there", out)
asyncio.run(main())

print("failed" if bad else "all good"); sys.exit(bool(bad))
