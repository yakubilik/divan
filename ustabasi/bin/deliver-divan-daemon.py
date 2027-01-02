#!/usr/bin/env python3
"""The Divan daemon delivery: rebuild the web panel and restart the daemon on main.

Run by the supervisor's delivery stage (config "deliveries", "Divan daemon"), inside the
build lock, after a merge into the Divan repo touched daemon/ or web/; never by a worker.

Night watch A38 (15 Oct 2026): #273 merged at 16:16 and the daemon (its launchd job)
kept running the 14 Oct code until the owner asked for a restart at 20:26.

Restarting the daemon drops every chat turn in progress, so this restarts only when no
chat is mid-turn. The daemon has no endpoint that says so (its `is_idle` is internal to
the updater), so it reads the daemon's own DB read-only, the way the daemon itself
decides: a chat is mid-turn when its `status` is not 'idle' (running, awaiting_approval;
the daemon resets every status to idle when it starts), or when its newest turn boundary
in `events` (message.user / turn.done / turn.error) is a non-blank `message.user` written
since this daemon started (meta `started_at`), i.e. a message the turn has not picked up
yet. Older unanswered messages died with an earlier process and hold nothing. Where the
daemon keeps its delivery ledger (`deliveries`), such a message holds the restart only while
its delivery is still `pending` or `running`: one the daemon cancelled (a pool that ran out,
a wait the owner stopped) or finished without a turn event is answered as far as it goes.

The daemon runs its code from this checkout (an editable install), so before the restart the
new code is imported with the daemon's own interpreter, the way its updater checks an update
(divan/updater.py `_smoke`). When daemon/pyproject.toml changed since the last commit this
delivered, daemon/ is installed into that environment first (`pip install -e`, or `uv pip`),
as the updater does; a code that still does not import is a failed delivery and the daemon
is not restarted onto it. The interpreter is the one the launchd job runs (the `python`
beside its program), else daemon/.venv312 or daemon/.venv of this checkout; DIVAN_PYTHON
names another. The commit is kept in the environment (`.divan-delivered`).

Outcomes, read by the supervisor:
  exit 0                            restarted, up, serving HEAD
  `DELIVERY-BUSY: <why>`, exit 75   a chat is mid-turn; tried again later
  exit 1                            the build, the restart or the check after it failed

The panel is built the way the daemon's own updater builds it (divan/updater.py
`build_panel`): `npm ci` in web/, `npm run build -- --outDir <sibling> --emptyOutDir`,
stamped with build.json {sha, built_at} and swapped in for daemon/divan/webui by rename.
It is rebuilt only when it is stale: no stamp, or web/ changed since the stamped commit.

After `launchctl kickstart -k gui/<uid>/<label>` it waits until /health answers
ok, the DB's `started_at` is newer than the restart (a new process, so the editable
install is running the code on disk, HEAD), and /build.json names HEAD or a commit web/
has not changed since.

Knobs (tests use them; the defaults are the daemon of the Divan checkout this file is in,
with the launchd label that checkout's `divan install` writes):
  DIVAN_REPO, DIVAN_DB, DIVAN_URL, DIVAN_LABEL, DIVAN_LAUNCHCTL, DIVAN_NPM, DIVAN_PYTHON,
  DIVAN_UP_TIMEOUT (seconds), USTABASI_DELIVERY_FORCE=1 (restart even mid-turn)
"""
from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
DIVAN_HOME = Path(os.environ.get("DIVAN_HOME") or HOME / ".divan").expanduser()
REPO = Path(os.environ.get("DIVAN_REPO") or Path(__file__).resolve().parents[2])
DB = Path(os.environ.get("DIVAN_DB") or DIVAN_HOME / "db.sqlite")


def _plist_label() -> str:
    """The label the daemon installs itself under, read out of the daemon's own source
    (daemon/divan/__main__.py PLIST_LABEL) rather than repeated here."""
    try:
        m = re.search(r'(?m)^PLIST_LABEL\s*=\s*"([^"]+)"',
                      (REPO / "daemon" / "divan" / "__main__.py").read_text())
        return m.group(1) if m else ""
    except OSError:
        return ""


LABEL = os.environ.get("DIVAN_LABEL") or _plist_label()
LAUNCHCTL = os.environ.get("DIVAN_LAUNCHCTL") or "/bin/launchctl"
UP_TIMEOUT = float(os.environ.get("DIVAN_UP_TIMEOUT") or 90)
PANEL = REPO / "daemon" / "divan" / "webui"
BUSY = "DELIVERY-BUSY:"
EXIT_BUSY = 75


def url() -> str:
    if os.environ.get("DIVAN_URL"):
        return os.environ["DIVAN_URL"].rstrip("/")
    port = 8790
    try:
        m = re.search(r"(?m)^port\s*=\s*(\d+)", (DIVAN_HOME / "config.toml").read_text())
        port = int(m.group(1)) if m else port
    except OSError:
        pass
    return f"http://127.0.0.1:{port}"


def fail(why: str) -> None:
    print(f"FAILED: {why}", flush=True)
    sys.exit(1)


def git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)
    if r.returncode != 0:
        fail(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def web_changed(since: str, head: str) -> bool | None:
    """Did web/ change between the two commits? None when git cannot say."""
    r = subprocess.run(["git", "-C", str(REPO), "diff", "--name-only", since, head, "--", "web"],
                       capture_output=True, text=True)
    return None if r.returncode != 0 else bool(r.stdout.strip())


# ---------------------------------------------------------------- is a chat mid-turn?

def _db():
    if not DB.exists():
        fail(f"no daemon DB at {DB}: cannot tell whether a chat is mid-turn")
    try:
        conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error as e:
        fail(f"cannot open {DB}: {e}")


def started_at() -> float | None:
    """When the running daemon process started, as it wrote it into its DB."""
    conn = _db()
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='started_at'").fetchone()
        return float(row["value"]) if row else None
    except (sqlite3.Error, ValueError):
        return None
    finally:
        conn.close()


def busy_chats() -> list[str]:
    """The chats with a turn in progress, each as `<title> (<why>)`."""
    conn = _db()
    try:
        since = started_at()
        out = {}
        for r in conn.execute("SELECT id, title, status FROM chats WHERE status != 'idle'"):
            out[r["id"]] = f"'{r['title']}' ({r['status']})"
        if since is not None:
            ledger = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deliveries'").fetchone()
            # a message whose delivery was cancelled, failed or done waits for no turn
            waiting = (" AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.seq = e.seq"
                       "                 AND d.state NOT IN ('pending', 'running'))") if ledger else ""
            rows = conn.execute(
                "SELECT e.chat_id, e.payload, e.ts, c.title FROM events e"
                " JOIN (SELECT chat_id, MAX(seq) seq FROM events"
                "       WHERE type IN ('message.user','turn.done','turn.error') GROUP BY chat_id) l"
                "   ON e.seq = l.seq"
                " LEFT JOIN chats c ON c.id = e.chat_id"
                " WHERE e.type = 'message.user' AND e.ts >= ?" + waiting, (since,))
            for r in rows:
                try:
                    text = (json.loads(r["payload"]).get("text") or "").strip()
                except (ValueError, AttributeError):
                    text = ""
                if text and r["chat_id"] not in out:
                    out[r["chat_id"]] = f"'{r['title'] or r['chat_id']}' (message not answered yet)"
        return list(out.values())
    except sqlite3.Error as e:
        fail(f"cannot read {DB}: {e}")
    finally:
        conn.close()


def wait_until_idle(stage: str) -> None:
    if os.environ.get("USTABASI_DELIVERY_FORCE") == "1":
        print(f"forced: not checking for chats mid-turn ({stage})", flush=True)
        return
    busy = busy_chats()
    if busy:
        print(f"{BUSY} {len(busy)} chat(s) mid-turn: {', '.join(busy)}", flush=True)
        sys.exit(EXIT_BUSY)


# ---------------------------------------------------------------- the panel

def stamp_sha(panel: Path) -> str | None:
    try:
        return json.loads((panel / "build.json").read_text()).get("sha") or None
    except (OSError, ValueError):
        return None


def panel_stale(head: str) -> str | None:
    """Why the panel needs building, or None."""
    if not (PANEL / "index.html").exists():
        return "no panel built"
    sha = stamp_sha(PANEL)
    if not sha:
        return "the panel has no stamp"
    if sha == head:
        return None
    changed = web_changed(sha, head)
    if changed is None:
        return f"cannot compare web/ at {sha[:7]} with {head[:7]}"
    return f"web/ moved since {sha[:7]}" if changed else None


def build_panel(head: str) -> None:
    npm = os.environ.get("DIVAN_NPM") or shutil.which("npm")
    if not npm:
        fail("npm not found")
    web = REPO / "web"
    if not (web / "package.json").exists():
        fail(f"{web} has no package.json to build")

    def run(*args: str) -> None:
        print(f"$ npm {' '.join(args)}", flush=True)
        r = subprocess.run([npm, *args], cwd=str(web), stdout=sys.stdout, stderr=subprocess.STDOUT,
                           timeout=900)
        if r.returncode != 0:
            fail(f"npm {args[0]} exited {r.returncode}")

    run("ci" if (web / "package-lock.json").exists() else "install", "--no-audit", "--no-fund")
    tmp = PANEL.parent / f"webui.build-{int(time.time())}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run("run", "build", "--", "--outDir", str(tmp), "--emptyOutDir")
        if not (tmp / "index.html").exists():
            fail("the panel build produced no index.html")
        (tmp / "build.json").write_text(json.dumps({"sha": head, "built_at": time.time()}, indent=1))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    # two renames, old one first: the served path is never half-written
    old = PANEL.parent / f"webui.bak-{int(time.time())}"
    try:
        if PANEL.exists():
            PANEL.rename(old)
        tmp.rename(PANEL)
    except OSError as e:
        if old.exists() and not PANEL.exists():
            old.rename(PANEL)
        shutil.rmtree(tmp, ignore_errors=True)
        fail(f"could not swap the panel in: {e}")
    shutil.rmtree(old, ignore_errors=True)
    print(f"panel built at {head[:7]}", flush=True)


# ---------------------------------------------------------------- the daemon's environment

STAMP = ".divan-delivered"


def daemon_python() -> Path | None:
    """The interpreter the daemon runs under: DIVAN_PYTHON, else the `python` beside the program
    its launchd job starts (a venv's `divan` script), else this checkout's daemon venv."""
    if os.environ.get("DIVAN_PYTHON"):
        return Path(os.environ["DIVAN_PYTHON"])
    try:
        with open(HOME / "Library" / "LaunchAgents" / f"{LABEL}.plist", "rb") as f:
            program = Path(plistlib.load(f)["ProgramArguments"][0])
        if (program.parent / "python").exists():
            return program.parent / "python"
    except (OSError, KeyError, IndexError, TypeError, ValueError, plistlib.InvalidFileException):
        pass
    for name in (".venv312", ".venv"):
        python = REPO / "daemon" / name / "bin" / "python"
        if python.exists():
            return python
    return None


def _child(*cmd: str, timeout: float, **kw) -> tuple[int, str]:
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, **kw)
        return r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return 1, f"did not finish in {timeout:.0f}s"
    except OSError as e:
        return 1, str(e)


def install_daemon(python: Path) -> None:
    """daemon/ into the daemon's environment, with what its pyproject.toml asks for."""
    daemon = str(REPO / "daemon")
    if _child(str(python), "-m", "pip", "--version", timeout=60)[0] == 0:
        cmd = [str(python), "-m", "pip", "install", "--quiet", "-e", daemon]
    elif shutil.which("uv"):
        cmd = [shutil.which("uv"), "pip", "install", "--quiet", "--python", str(python), "-e", daemon]
    else:
        fail(f"daemon/pyproject.toml changed, and neither pip nor uv can install it into {python}")
    print(f"$ {' '.join(cmd)}", flush=True)
    code, out = _child(*cmd, timeout=900)
    if code != 0:
        fail(f"installing daemon/ into {python} exited {code}: {out[-300:]}")


def imports(python: Path) -> tuple[bool, str]:
    """Does the code on disk start under that interpreter (divan/updater.py `_smoke`)?"""
    code, out = _child(str(python), "-c", "import divan, divan.server", cwd=str(REPO / "daemon"),
                       env={**os.environ, "PYTHONPATH": str(REPO / "daemon")}, timeout=120)
    return code == 0, out[-300:]


def prepare_environment(head: str) -> None:
    """The daemon's environment made ready for `head` before anything restarts onto it."""
    python = daemon_python()
    if python is None or not python.exists():
        fail(f"cannot find the daemon's Python{f' ({python})' if python else ''}: "
             "set DIVAN_PYTHON to the interpreter the daemon runs under")
    stamp = python.parent.parent / STAMP
    try:
        last = stamp.read_text().strip()
    except OSError:
        last = ""
    installed = False
    if last and last != head:
        r = subprocess.run(["git", "-C", str(REPO), "diff", "--name-only", last, head, "--",
                            "daemon/pyproject.toml"], capture_output=True, text=True)
        if r.returncode != 0 or r.stdout.strip():
            why = "changed" if r.returncode == 0 else "cannot be compared"
            print(f"daemon/pyproject.toml {why} since {last[:7]}: installing daemon/", flush=True)
            install_daemon(python)
            installed = True
    ok, out = imports(python)
    if not ok and not installed:
        print(f"the code at {head[:7]} does not import with what {python} has: installing daemon/",
              flush=True)
        install_daemon(python)
        ok, out = imports(python)
    if not ok:
        fail(f"the daemon at {head[:7]} does not import under {python}, not restarted: {out}")
    try:
        stamp.write_text(head + "\n")
    except OSError as e:
        print(f"could not note {head[:7]} in {stamp}: {e}", flush=True)
    print(f"the daemon's code imports under {python}", flush=True)


# ---------------------------------------------------------------- restart and check

def get_json(path: str) -> dict | None:
    try:
        with urllib.request.urlopen(url() + path, timeout=3) as r:
            return json.loads(r.read(4000))
    except Exception:  # noqa: BLE001
        return None


def restart_and_check(head: str) -> None:
    before = started_at() or 0.0
    at = time.time()
    target = f"gui/{os.getuid()}/{LABEL}"
    print(f"$ launchctl kickstart -k {target}", flush=True)
    r = subprocess.run([LAUNCHCTL, "kickstart", "-k", target], capture_output=True, text=True)
    if r.returncode != 0:
        fail(f"launchctl kickstart exited {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
    deadline = time.time() + UP_TIMEOUT
    health = started = None
    while time.time() < deadline:
        health = get_json("/health")
        started = started_at()
        if health and health.get("ok") and started and started > before and started >= at - 1:
            break
        time.sleep(1)
    else:
        if not (health and health.get("ok")):
            fail(f"the daemon did not answer {url()}/health within {UP_TIMEOUT:.0f}s of the restart")
        fail(f"the daemon answers but did not restart (started_at {started} is not after {at:.0f})")
    served = (get_json("/build.json") or {}).get("sha")
    if not served:
        fail(f"{url()}/build.json names no commit")
    if served != head and web_changed(served, head) is not False:
        fail(f"the daemon serves the panel of {served[:7]}, not {head[:7]}")
    print(f"RESTARTED {LABEL}: up at {head[:7]} (version {health.get('version')}), "
          f"panel {served[:7]}", flush=True)


def main() -> None:
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    head = git("rev-parse", "HEAD")
    print(f"delivering the Divan daemon at {head[:7]} on {branch} "
          f"(tickets {os.environ.get('USTABASI_DELIVERY_TICKETS') or '-'})", flush=True)
    wait_until_idle("before the build")
    why = panel_stale(head)
    if why:
        print(f"building the panel: {why}", flush=True)
        build_panel(head)
    else:
        print("the panel is current", flush=True)
    prepare_environment(head)
    wait_until_idle("before the restart")
    restart_and_check(head)


if __name__ == "__main__":
    main()
