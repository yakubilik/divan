"""Keeping every computer on the same commit.

Anyone running this on more than one machine has the same problem: the daemons
have to agree, and none of them should be able to push code at the others. A
machine that could would have to be believed, and there would be no answer to
"which one is right" the day they disagree. So each one follows `origin/main`
on its own. A common source makes drifting apart impossible instead of merely
unlikely.

This is on by default (`auto_update` in config.toml) and is the reason the
daemon can be installed on a laptop you do not sit in front of. Turn it off and
the daemon never touches git.

Both installs are editable (`pip install -e`, or `uv pip install -e` in a venv
uv made, which has no pip). Candidates are imported from an isolated checkout
before fast-forwarding. When dependencies change, installation and validation
use a copy of the venv; activation retains the previous environment for recovery.

The browser panel is the other exception, and a worse one. `web/` is in git;
`daemon/divan/webui/`, the bundle the daemon actually serves, is build
output and is not. So a pull moves the daemon's Python and leaves the browser on
whatever was built here last — on a machine nobody sits in front of, a panel
drifting weeks behind the daemon serving it, with nothing on screen to say so.
Hence the stamp: the bundle records the commit it was built from, which is the
only way to ask the question, and an update rebuilds it whenever `web/` moved.

Restarting is somebody else's job already. macOS has launchd with
`KeepAlive=true` and Windows has `start.ps1`, and both bring the daemon back
within seconds of it exiting. So the update ends by asking the server to stop,
and the machine's own supervisor starts it again on the new code.

What this will not do:

* touch a repository with uncommitted work in it — that is the development
  machine, mid-thought, and pulling the floor out from under it would be the
  one unforgivable bug here;
* do anything but a fast-forward, so a local commit is never silently dropped;
* interrupt a running turn;
* wait on a credential prompt (a private repo with no cached credentials would
  otherwise hang the fetch forever, invisibly).
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable

from . import processes

log = logging.getLogger("rac.updater")

# How long a git call may take before it is assumed wedged. A fetch over a
# sleepy tailnet is slow; it is not, however, minutes slow.
GIT_TIMEOUT_S = 90

# A cold `npm ci` on a laptop is genuinely slow, and a build that gets killed
# halfway is worse than one that takes five minutes.
NPM_TIMEOUT_S = 900
CHILD_GRACE_S = 2

# The agent SDK carries the Claude Code CLI every Claude chat runs, and with it
# the model each alias ("opus", "sonnet") resolves to. pyproject only sets a
# floor, and an install that meets it is never moved by a pull: computers went
# on answering "opus" with a model a release old. So once a day the newest
# release is installed the way a dependency change is: into a copy of the venv,
# checked (the bundled CLI must start and list its models), switched to, then a
# restart. Only a release a day old: one pulled for a fault within hours of
# publishing never reaches every computer at once.
REFRESHED = ("claude-agent-sdk",)
REFRESH_EVERY_S = 24 * 3600
RELEASE_AGE_S = 24 * 3600
PYPI_TIMEOUT_S = 15
PLAIN_RELEASE = re.compile(r"\d+(?:\.\d+)*")


def release_key(version: str) -> tuple[int, ...]:
    """A version's leading numbers, to order plain releases ("0.2.10" after
    "0.2.9"); a local or pre-release suffix is ignored."""
    m = PLAIN_RELEASE.match(version or "")
    return tuple(int(x) for x in m.group().split(".")) if m else ()


def newest_release(releases: dict, cutoff: float) -> str:
    """Of PyPI's `releases` map, the newest plain release whose every file was
    uploaded before `cutoff` and none yanked; "" when there is none."""
    best = ""
    for version, files in (releases or {}).items():
        if not PLAIN_RELEASE.fullmatch(version) or not files or any(f.get("yanked") for f in files):
            continue
        try:
            uploaded = max(datetime.fromisoformat(str(f["upload_time_iso_8601"]).replace("Z", "+00:00"))
                           .timestamp() for f in files)
        except (KeyError, TypeError, ValueError):
            continue
        if uploaded <= cutoff and release_key(version) > release_key(best):
            best = version
    return best


async def _run_child(*args: str, timeout: float, **kwargs) -> tuple[int, str]:
    """Own the entire command, including children, until it has stopped."""
    if os.name == "nt" and args and not os.path.dirname(args[0]):
        path = (kwargs.get("env") or os.environ).get("PATH")
        if shutil.which(args[0], path=path) is None:
            raise FileNotFoundError(args[0])
    async with processes.owned(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        grace_s=CHILD_GRACE_S, **kwargs,
    ) as proc:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        return proc.returncode or 0, (out or b"").decode("utf-8", "replace").strip()


async def _finish_in_thread(func: Callable, *args, **kwargs) -> tuple[asyncio.Future, bool]:
    """Run `func` in a thread and wait for it however often we are cancelled.

    Returns the finished future and whether a cancellation arrived meanwhile;
    the caller re-raises it once it knows what the thread did. A plain future,
    not a task, so a shutdown cancelling every task cannot end the wait early.
    """
    loop = asyncio.get_running_loop()
    call = functools.partial(contextvars.copy_context().run, func, *args, **kwargs)
    future = loop.run_in_executor(None, call)
    cancelled = False
    while not future.done():
        try:
            await asyncio.wait({future})
        except asyncio.CancelledError:
            cancelled = True
    return future, cancelled


# What the daemon serves at "/", and the note left inside it saying where it
# came from.
PANEL_DIR = Path(__file__).parent / "webui"
STAMP = "build.json"
# How long a file of an earlier panel is still served after an update, for the
# tabs opened before it (`_keep_assets`).
KEEP_ASSETS_S = 7 * 86400


def repo_root() -> Path | None:
    """The working copy this daemon is running from, if it is running from one.

    An editable install leaves the package inside the repository, so walking up
    from this file finds it. A copied install has no `.git` and simply never
    updates — correctly, because there would be nothing to pull into.
    """
    for parent in Path(__file__).resolve().parents:
        if (parent / ".git").exists():
            return parent
    return None


async def _git(root: Path, *args: str, timeout: int = GIT_TIMEOUT_S) -> tuple[int, str]:
    """Run git, never interactively.

    `GIT_TERMINAL_PROMPT=0` and the two ssh options below turn "ask for a
    password" into "fail immediately". Against a private repo on a machine whose
    credentials have expired, the alternative is a subprocess that waits for a
    human who is not there, holding the update loop open until the daemon
    restarts.
    """
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "GCM_INTERACTIVE": "never",
        "GIT_SSH_COMMAND": "ssh -oBatchMode=yes -oStrictHostKeyChecking=accept-new",
    }
    try:
        return await _run_child("git", *args, cwd=str(root), env=env, timeout=timeout)
    except FileNotFoundError:
        return 127, "git not installed"
    except asyncio.TimeoutError:
        return 124, f"git {args[0]} timed out after {timeout}s"


async def revision(root: Path | None = None) -> dict:
    """What this computer is actually running.

    The package version is a constant that nobody remembers to raise — both
    machines called themselves 0.1.0 while one was weeks ahead of the other, so
    the number they agreed on was the one thing that could not tell them apart.
    The commit can.
    """
    root = root or repo_root()
    if root is None:
        return {"repo": False}
    rc, out = await _git(root, "log", "-1", "--format=%h%x00%H%x00%cI%x00%s")
    if rc != 0:
        return {"repo": False, "error": out[:200]}
    short, full, when, subject = (out.split("\0") + ["", "", "", ""])[:4]
    branch_rc, branch = await _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    status_rc, dirty = await _git(root, "status", "--porcelain")
    return {
        "repo": True, "commit": short, "sha": full, "committed_at": when,
        "subject": subject[:120], "branch": branch,
        "dirty": bool(branch_rc or status_rc or dirty.strip()),
        "dirty_files": len([l for l in dirty.splitlines() if l.strip()]),
    }


# ── the panel in the browser ───────────────────────────────────────────────

async def panel_state(root: Path | None, head: str | None = None) -> dict:
    """What the browser is being served, and whether it still matches the code.

    `stale` has three answers and the third one matters: True, False, and None
    for a bundle nobody can place — built by hand, or built before this stamp
    existed. Calling that one "current" would be a guess, and the guess is
    wrong exactly on the machine that has been ignored longest.
    """
    built = (PANEL_DIR / "index.html").exists()
    state: dict = {"built": built, "npm": shutil.which("npm") is not None,
                   "sha": None, "built_at": None}
    if not built:
        return {**state, "stale": True, "reason": "no panel has been built here"}
    try:
        stamp = json.loads((PANEL_DIR / STAMP).read_text(encoding="utf-8"))
    except Exception:
        stamp = {}
    sha = stamp.get("sha") or None
    state["sha"] = sha[:7] if sha else None
    state["built_at"] = stamp.get("built_at")
    if root is None or not sha:
        return {**state, "stale": None, "reason": "built outside the updater"}
    head = head or (await revision(root)).get("sha")
    if head and sha == head:
        return {**state, "stale": False, "reason": None}
    # Most commits do not touch `web/`. Asking git which ones did is the
    # difference between rebuilding on every pull and rebuilding when it means
    # something — an npm build is minutes, and minutes spent for nothing are
    # how an automatic update becomes something people turn off.
    rc, out = await _git(root, "diff", "--name-only", sha, head or "HEAD", "--", "web")
    if rc != 0:
        return {**state, "stale": None, "reason": out[:160]}
    changed = bool(out.strip())
    return {**state, "stale": changed,
            "reason": "web/ moved since this build" if changed else None}


def panel_needs_build(panel: dict) -> bool:
    """Whether an update has the panel to do as well.

    Unknown counts as yes, because building it is also what makes it knowable,
    and it only happens once — the build leaves a stamp behind.

    No npm counts as no. A computer without Node cannot rebuild the panel no
    matter how many times it is asked, and a button that is always lit and
    always fails is worse than one that admits what the machine can do.
    """
    if not panel.get("npm"):
        return False
    return panel.get("stale") is not False


def _keep_assets(tmp: Path, now: float) -> dict[str, float]:
    """Carry the served panel's files into the build that replaces it.

    A tab opened before an update runs the panel it loaded, and that panel
    fetches parts of itself later (a dictation's glow, a diagram, the
    terminal) under the hashed names of its own build. An update that took
    those away left the tab without them until somebody reloaded it. A name
    carries its content's hash, so an old file never stands in for a new one.

    Returns when each file carried over was first replaced, for the stamp; one
    replaced longer ago than `KEEP_ASSETS_S` is left behind.
    """
    try:
        before = json.loads((PANEL_DIR / STAMP).read_text(encoding="utf-8")).get("kept")
    except (OSError, ValueError, AttributeError):
        before = None
    if not isinstance(before, dict):
        before = {}
    kept: dict[str, float] = {}
    for old in sorted((PANEL_DIR / "assets").glob("*")):
        new = tmp / "assets" / old.name
        since = before.get(old.name, now)
        if not isinstance(since, (int, float)) or since > now:
            since = now
        if new.exists() or not old.is_file() or now - since > KEEP_ASSETS_S:
            continue
        try:
            shutil.copy2(old, new)
        except OSError as exc:  # an old tab's loss, not a reason to hold the update
            log.warning("could not keep %s for open tabs: %s", old.name, exc)
            new.unlink(missing_ok=True)  # half a file is worse than none
            continue
        kept[old.name] = since
    return kept


def _panel_stamp_raw() -> str | None:
    if not (PANEL_DIR / "index.html").is_file():
        return None
    try:
        return (PANEL_DIR / STAMP).read_text(encoding="utf-8")
    except OSError:
        return ""


async def build_panel(root: Path, *, if_stale: bool = False) -> tuple[bool, str]:
    """`npm run build`, into a directory nobody is serving yet.

    Vite empties its output directory before it writes to it. Building straight
    into `webui/` would therefore hand the browser a 404 for as long as the
    build runs, and forever if it fails — which is the one moment you most want
    the old panel still standing. So it is built to a sibling and swapped in
    only once it has actually produced a page.
    """
    npm = os.environ.get("DIVAN_NPM") or shutil.which("npm")
    if not npm:
        return False, "npm was not found — install Node.js on this computer"
    web = root / "web"
    if not (web / "package.json").exists():
        return False, "this checkout has no web/ to build"

    async def run(*args: str) -> tuple[int, str]:
        try:
            return await _run_child(npm, *args, cwd=str(web), timeout=NPM_TIMEOUT_S)
        except asyncio.TimeoutError:
            return 124, f"npm {args[0]} timed out after {NPM_TIMEOUT_S}s"
        except Exception as exc:
            return 1, str(exc)[:300]

    PANEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    stamp_before = _panel_stamp_raw()
    try:
        import fcntl
    except ImportError:
        fcntl = None  # type: ignore[assignment]

    lock_fh = open(PANEL_DIR.parent / ".panel-build.lock", "a+") if fcntl is not None else None
    tmp = PANEL_DIR.parent / f"webui.build-{int(time.time())}-{os.getpid()}"
    try:
        if fcntl is not None and lock_fh is not None:
            while True:
                try:
                    fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.05)

        rev = await revision(root)
        if if_stale or _panel_stamp_raw() != stamp_before or (rev.get("repo") and not rev.get("dirty")):
            current = await panel_state(root, rev.get("sha"))
            if current.get("stale") is False:
                return True, str(current.get("sha") or "")[:7]

        for stale in PANEL_DIR.parent.glob("webui.build-*"):
            shutil.rmtree(stale, ignore_errors=True)

        # `ci` when there is a lockfile: it installs the versions that were tested
        # rather than the newest ones that satisfy the ranges, which is the whole
        # reason the lockfile is committed.
        verb = "ci" if (web / "package-lock.json").exists() else "install"
        rc, out = await run(verb, "--no-audit", "--no-fund")
        if rc != 0:
            return False, f"npm {verb} exited {rc}: {out[-300:]}"

        shutil.rmtree(tmp, ignore_errors=True)
        # `--emptyOutDir` because the target sits outside the vite root, where vite
        # refuses to clear a directory without being told to.
        rc, out = await run("run", "build", "--", "--outDir", str(tmp), "--emptyOutDir")
        if rc != 0:
            return False, f"npm run exited {rc}: {out[-300:]}"
        if not (tmp / "index.html").exists():
            return False, f"vite build: {out[-300:] or 'produced no index.html'}"

        # vite writes this too, and normally gets there first. Written again here
        # so the stamp does not depend on the checkout's vite config having the
        # plugin — an unstamped bundle reads as "cannot be placed", which would
        # make this computer rebuild on every pass forever.
        head = (await revision(root)).get("sha")
        now = time.time()
        try:
            (tmp / STAMP).write_text(
                json.dumps({"sha": head, "built_at": now, "kept": _keep_assets(tmp, now)}, indent=1),
                encoding="utf-8")
        except Exception as exc:
            return False, f"could not stamp the build: {exc}"

        # The swap. Two renames on the same filesystem, old one first, so there is
        # no instant where the served path is a half-written directory.
        old = PANEL_DIR.parent / f"webui.bak-{int(time.time())}"
        try:
            if PANEL_DIR.exists():
                PANEL_DIR.rename(old)
            tmp.rename(PANEL_DIR)
        except Exception as exc:
            if old.exists() and not PANEL_DIR.exists():
                old.rename(PANEL_DIR)
            return False, f"could not swap the panel in: {exc}"
        shutil.rmtree(old, ignore_errors=True)
        log.info("panel rebuilt at %s", (head or "")[:8])
        return True, (head or "")[:7]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if lock_fh is not None:
            lock_fh.close()


# ── what to call this ──────────────────────────────────────────────────────

_DESCRIBE = re.compile(r"^(?P<tag>.+)-(?P<distance>\d+)-g(?P<commit>[0-9a-f]+)$")


async def release(root: Path | None = None) -> dict:
    """The version this computer is running, said the way a person would.

    Derived from tags, never read from a constant — the constant is exactly
    what went wrong. `__version__` said 0.1.0 on two machines that were weeks
    apart and neither was lying on purpose; nobody remembers to raise a number
    that nothing checks. A tag is a fact somebody had to create on purpose, and
    the distance from it is a fact git can count.

    `v0.2.0` sits exactly on a release. `v0.2.0+7` is seven commits past one,
    which is the normal state of a machine following `main` between releases
    and is worth saying rather than rounding down to the last tag.
    """
    root = root or repo_root()
    blank = {"version": None, "tag": None, "distance": None, "dirty": False, "commit": None}
    if root is None:
        return blank
    rc, out = await _git(root, "describe", "--tags", "--long", "--dirty", "--always")
    if rc != 0:
        return blank
    text = out.strip()
    dirty = text.endswith("-dirty")
    if dirty:
        text = text[: -len("-dirty")]
    m = _DESCRIBE.match(text)
    if not m:
        # No tag anywhere in this history yet — the repository before its first
        # release. A commit is still an answer, just not a version.
        return {**blank, "dirty": dirty, "commit": text or None}
    distance = int(m["distance"])
    version = m["tag"] if distance == 0 else f"{m['tag']}+{distance}"
    return {"version": version, "tag": m["tag"], "distance": distance,
            "dirty": dirty, "commit": m["commit"]}


class CandidateError(Exception):
    """The staged revision failed installation or its import check."""


class Updater:
    """Watches `origin/main` and, when allowed, moves this computer onto it."""

    def __init__(self, cfg, is_idle: Callable[[], bool],
                 announce: Callable[[dict], Awaitable[None]],
                 request_restart: Callable[[], None],
                 record: Callable[[dict], None] | None = None,
                 last_update: dict | None = None,
                 held: Callable[[list[str]], None] | None = None):
        self.cfg = cfg
        self.is_idle = is_idle
        self.announce = announce
        self.request_restart = request_restart
        # An update ends by asking the supervisor to stop this process, so the
        # only account of it anybody will ever read is one written down before
        # it goes. Handed in rather than opened here: the updater has no
        # business knowing there is a database.
        self.record = record or (lambda entry: None)
        # Told at every pass of the loop what keeps a waiting update from
        # being applied; an empty list when nothing does.
        self.held = held or (lambda why: None)
        self.root = repo_root()
        self.state: dict = {
            "repo": self.root is not None,
            "auto": bool(getattr(cfg, "auto_update", True)),
            "behind": 0, "ahead": 0, "checked_at": None,
            "busy": False, "error": None, "local": None, "running": None, "remote": None,
            "restart_pending": False,
            # The bundle in the browser, which moves on its own schedule.
            "web": {"built": False, "stale": None, "npm": False,
                    "sha": None, "built_at": None, "reason": None},
            # Versions: what this computer calls itself, and the newest release
            # tagged on origin/main.
            "release": {"version": None, "tag": None, "distance": None,
                        "dirty": False, "commit": None},
            "latest": None,
            # The last time this computer actually moved, from whenever that
            # was — read off disk, because it was a different process.
            "last_update": last_update,
        }
        self._lock = asyncio.Lock()
        # The interpreter installs and the import check run in: this venv's.
        self.python = sys.executable
        self._runtime_environment = Path(sys.prefix).resolve()
        # A successful environment switch owns this lock until process exit.
        # Draining can be cancelled; a second update must wait for a restart.
        self._environment_lock: int | None = None
        # The commit and root this process started on, so a checkout that has
        # moved ahead of the running process knows it still owes a restart.
        self._boot_root: Path | None = None
        self._running_local: dict | None = None
        self._restart_owed: bool = False
        self._apply_task: asyncio.Task | None = None
        # The origin/main commit whose install or import check failed, and why.
        # Retrying it every interval would only fail the same way and roll back
        # again, for ever, so the loop holds until origin/main moves or a
        # person asks for the update.
        self.failed: dict | None = None
        # And the commit whose browser panel build failed, held the same way so
        # the loop neither runs `npm ci` every pass nor skips daily SDK checks.
        self.web_failed: dict | None = None

    def _note_running(self, local: dict | None) -> None:
        if (self.root is not None and self._boot_root != self.root
                and isinstance(local, dict) and local.get("repo")):
            self._boot_root = self.root
            self._running_local = dict(local)
            self.state["running"] = self._running_local

    def _sync_restart_pending(self, local: dict | None = None) -> bool:
        local = local if isinstance(local, dict) else (self.state.get("local") or {})
        running_sha = (self._running_local or {}).get("sha")
        disk_moved = bool(running_sha and local.get("sha") and local.get("sha") != running_sha)
        env_moved = self._environment_lock is not None
        if not env_moved and self.python == sys.executable:
            try:
                env_moved = self._active_environment().resolve() != self._runtime_environment
            except Exception:
                pass
        pending = bool(self._restart_owed or disk_moved or env_moved)
        self.state["restart_pending"] = pending
        return pending

    # ── reading the world ──────────────────────────────────────────────────
    async def check(self) -> dict:
        """Ask the remote where it is. Cheap, read-only, safe at any moment."""
        if self.root is None:
            self.state["error"] = "not a git checkout"
            return self.state
        if self.state.get("busy") or self._lock.locked():
            return self.state
        async with self._lock:
            # Read locally first. Where this computer stands, and what it is
            # serving, are true whether or not the remote can be reached — and
            # an offline laptop is exactly where someone wants to see them.
            self.state["local"] = local = await revision(self.root)
            self._note_running(local)
            self.state["web"] = web = await panel_state(self.root, local.get("sha"))
            if self.web_failed and (self.web_failed.get("sha") != local.get("sha")
                                    or not panel_needs_build(web)):
                self.web_failed = None
            self.state["release"] = await release(self.root)
            self._sync_restart_pending(local)
            # `--tags` as well, because releases are tags and the panel shows
            # both: one fetch answers "which commit" and "which version".
            rc, out = await _git(self.root, "fetch", "--quiet", "--tags", "origin", "main")
            if rc != 0:
                # An unreachable remote is the normal state of a laptop, not an
                # incident. It is recorded and the loop tries again later.
                self.state["error"] = out[:200] or f"git fetch exited {rc}"
                self.state["checked_at"] = time.time()
                return self.state
            self.state["error"] = None
            rc, counts = await _git(self.root, "rev-list", "--left-right", "--count",
                                    "origin/main...HEAD")
            behind = ahead = 0
            if rc == 0 and counts:
                parts = counts.split()
                if len(parts) == 2:
                    behind, ahead = int(parts[0]), int(parts[1])
            # The newest release anyone has tagged, as opposed to the newest
            # commit. A machine can be current on one and behind on the other.
            rc_t, tag = await _git(self.root, "describe", "--tags", "--abbrev=0", "origin/main")
            self.state["latest"] = tag.strip() if rc_t == 0 and tag.strip() else None
            rc, head = await _git(self.root, "log", "-1", "--format=%h%x00%H%x00%cI%x00%s",
                                  "origin/main")
            if rc == 0:
                c, full, when, subject = (head.split("\0") + ["", "", "", ""])[:4]
                self.state["remote"] = {"commit": c, "sha": full, "committed_at": when,
                                        "subject": subject[:120]}
                if self.failed and self.failed.get("sha") != full:
                    # origin/main moved past the commit that would not install:
                    # the new one deserves its own attempt.
                    self.failed = None
            if self.failed:
                self.state["error"] = self._held_reason()
            elif self.web_failed:
                self.state["error"] = self._web_held_reason()
            self.state["behind"] = behind
            self.state["ahead"] = ahead
            self.state["checked_at"] = time.time()
            return self.state

    def blockers(self) -> list[str]:
        """Why an update cannot run right now, in words a phone can show."""
        out: list[str] = []
        if self.root is None:
            out.append("not a git checkout")
            return out
        branch = (self.state.get("local") or {}).get("branch")
        if branch and branch != "main":
            out.append("detached HEAD" if branch == "HEAD" else f"on branch {branch}, not main")
        if self.state.get("behind", 0) <= 0 and not panel_needs_build(self.state.get("web") or {}):
            out.append("restart pending" if self._sync_restart_pending() else "already up to date")
        elif self._sync_restart_pending():
            out.append("restart pending")
        if (self.state.get("local") or {}).get("dirty"):
            out.append("uncommitted changes")
        if self.state.get("ahead", 0) > 0:
            out.append("unpushed commits")
        if not self.is_idle():
            out.append("a turn is running")
        # A commit that would not install holds the loop only (`tick`): a
        # person may still ask for it, and the reason is in `error`.
        return out

    def _held_reason(self) -> str:
        f = self.failed or {}
        return (f"held on {f.get('commit')}: {f.get('error')} — not retried until "
                "origin/main moves or someone asks for the update")

    def _web_held_reason(self) -> str:
        f = self.web_failed or {}
        return (f"panel build failed at {f.get('commit')}: {f.get('error')} — not retried until "
                "HEAD moves or someone asks for the update")

    async def _fail_commit(self, after: dict, error: str) -> dict:
        """Remember a candidate that cannot run here, without activating it.

        Remembered so the loop does not pull, fail and roll back the same commit
        every interval for ever, with only a log line to show for it.
        """
        self.failed = {"sha": after.get("sha"), "commit": after.get("commit"),
                       "error": error, "at": time.time()}
        self.state["error"] = self._held_reason()
        return {"ok": False, "error": error}

    async def apply_in_background(self, force: bool = False) -> dict:
        """Run `apply` in a daemon-owned task so a disconnecting client socket
        cannot cancel the update after `HEAD` has moved."""
        if self._apply_task is None or self._apply_task.done():
            if not self.state.get("busy") and not self._lock.locked():
                await self.check()
            self._apply_task = asyncio.create_task(self.apply(force=force))
        return await asyncio.shield(self._apply_task)

    # ── changing the world ─────────────────────────────────────────────────
    async def apply(self, force: bool = False, pins: tuple[str, ...] = ()) -> dict:
        """Fast-forward onto `origin/main`, rebuild the panel, hand over to the
        supervisor.

        Two jobs behind one button, because they are one thing to whoever
        pressed it: a computer that is on the current commit but serving a
        panel from three weeks ago is not updated. Either half can be the only
        work there is — a commit that only touched `web/` needs no restart, and
        a checkout that is already current can still owe a rebuild.

        `force` waives only *waiting* — being behind, and being idle. It never
        waives a dirty tree or unpushed commits, because those are somebody's
        work and this function is not entitled to decide they are expendable.

        `pins` (`name==version`) move dependencies to those releases as well
        (`refresh`); that alone is work enough, on the current commit.
        """
        if self.root is None:
            return {"ok": False, "error": "not a git checkout"}
        if self.state.get("checked_at") is None:
            await self.check()

        local = self.state.get("local") or await revision(self.root)
        self._note_running(local)
        behind = self.state.get("behind", 0)
        web_todo = panel_needs_build(self.state.get("web") or {})
        if local.get("branch") != "main":
            where = "detached HEAD" if local.get("branch") == "HEAD" else f"branch {local.get('branch') or '?'}"
            return {"ok": False, "passing": True,
                    "error": f"this checkout is on {where} — refusing to move off it"}
        if local.get("dirty"):
            return {"ok": False, "passing": True,
                    "error": "uncommitted changes — refusing to touch this checkout"}
        if self.state.get("ahead", 0) > 0:
            return {"ok": False, "passing": True,
                    "error": "this checkout has commits that were never pushed"}
        if not force:
            if behind <= 0 and not web_todo and not pins:
                return {"ok": False, "error": "already up to date"}
            if not self.is_idle():
                return {"ok": False, "error": "a turn is running", "passing": True}

        async with self._lock:
            self.state["busy"] = True
            asked_restart = False
            try:
                local_now = await revision(self.root)
                self._note_running(local_now)
                if local_now.get("branch") != "main":
                    where = ("detached HEAD" if local_now.get("branch") == "HEAD"
                             else f"branch {local_now.get('branch') or '?'}")
                    return {"ok": False, "passing": True,
                            "error": f"this checkout is on {where} — refusing to move off it"}
                if local_now.get("dirty"):
                    return {"ok": False, "passing": True,
                            "error": "uncommitted changes — refusing to touch this checkout"}
                if any(local_now.get(k) != local.get(k) for k in ("sha", "branch")):
                    return {"ok": False, "passing": True,
                            "error": "the checkout changed since the update check; check again"}
                before = local_now.get("sha")
                rc, target = await _git(self.root, "rev-parse", "origin/main")
                if rc or not before:
                    return {"ok": False, "passing": True,
                            "error": "could not read the update revisions"}
                rc, _ = await _git(self.root, "merge-base", "--is-ancestor", before, target)
                if rc:
                    return {"ok": False, "passing": True,
                            "error": "this checkout has commits that were never pushed"}
                pulled = target != before
                if pulled and pins:
                    # origin/main moved while the releases were looked up: the
                    # commit goes first, on its own, so a release's failure
                    # can never hold it.
                    return {"ok": False, "passing": True,
                            "error": "the checkout changed since the update check; check again"}
                if pulled or pins:
                    result = await self._advance(local_now, target, pins)
                    if not result["ok"]:
                        return result
                    self._restart_owed = True
                    self.state["restart_pending"] = True
                    if pulled and self.failed:
                        self.failed = None
                        self.state["error"] = None
                after = await revision(self.root)

                # Asked again rather than reused: the pull is what decides
                # whether the panel owes a rebuild, so the answer from before
                # the merge is the wrong one.
                panel = await panel_state(self.root, after.get("sha"))
                web: dict = {"rebuilt": False, "error": None}
                restart = pulled or bool(pins)
                if not pins and panel_needs_build(panel):
                    # Nothing is mounted at "/" when the daemon started without
                    # a panel, so building one is not enough to serve it.
                    unserved = not panel.get("built")
                    ok, detail = await build_panel(self.root)
                    web = {"rebuilt": ok, "commit": detail if ok else None,
                           "error": None if ok else detail}
                    if ok:
                        self.web_failed = None
                        if self.state.get("error") and "panel build failed" in str(self.state.get("error")):
                            self.state["error"] = None
                        if unserved:
                            restart = True
                            self._restart_owed = True
                            self.state["restart_pending"] = True
                    else:
                        self.web_failed = {"sha": after.get("sha"), "commit": after.get("commit"),
                                           "error": detail, "at": time.time()}

                self.state["local"] = after
                self.state["behind"] = 0
                self.state["web"] = await panel_state(self.root, after.get("sha"))
                self.state["release"] = rel = await release(self.root)
                self._sync_restart_pending(after)
                if not pulled and not pins and not web["rebuilt"]:
                    if web["error"]:
                        self.state["error"] = self._web_held_reason()
                        return {"ok": False, "error": f"the panel did not rebuild: {web['error']}",
                                "revision": after, "pulled": False, "web": web, "restarting": False}
                    return {"ok": False, "error": "already up to date"}

                # A panel that would not build is not a reason to undo a daemon
                # that did: the Python has already been imported cleanly, and
                # the browser is still being served the older bundle rather than
                # nothing. It is reported, loudly, and the machine keeps the
                # half it got.
                error = None
                if web["error"]:
                    error = (f"the daemon updated, but the panel did not rebuild: {web['error']}"
                             if pulled else f"the panel did not rebuild: {web['error']}")
                    self.state["error"] = self._web_held_reason()

                # Written before the restart is asked for, and before the
                # announcement: the next process to run is the one that will
                # have to say what this one did.
                entry = {
                    "at": time.time(),
                    "from": (before or "")[:7] or None, "to": after.get("commit"),
                    "version": rel.get("version"), "subject": after.get("subject"),
                    "pulled": pulled, "web": bool(web["rebuilt"]), "error": error,
                    "upgraded": list(pins),
                }
                self.state["last_update"] = entry
                try:
                    self.record(entry)
                except Exception:
                    log.warning("could not write down the update", exc_info=True)

                await self.announce({"event": "update.applied", "revision": after,
                                     "web": self.state["web"], "release": rel,
                                     "last_update": entry, "error": error})
                if restart:
                    # Everything past this point runs on the old code, so there
                    # is nothing left worth doing here. The supervisor restarts
                    # us.
                    asked_restart = True
                    self.request_restart()
                return {"ok": error is None, "error": error, "revision": after,
                        "pulled": pulled, "web": web, "restarting": restart}
            finally:
                self.state["busy"] = False
                if self._restart_owed and not asked_restart and self.is_idle():
                    self.request_restart()

    async def _deps_changed(self, before: str | None, after: str | None) -> bool:
        if not before or not after or before == after:
            return False
        rc, out = await _git(self.root, "diff", "--name-only", before, after,
                             "--", "daemon/pyproject.toml")
        return rc == 0 and bool(out.strip())

    async def _has_pip(self, python: str | None = None) -> bool:
        try:
            rc, _ = await _run_child(python or self.python, "-m", "pip", "--version", timeout=60)
            return rc == 0
        except Exception:
            return False

    async def _install_command(self, root: Path | None = None, python: str | None = None,
                               no_deps: bool = False,
                               pins: tuple[str, ...] = ()) -> list[str] | None:
        """`pins` (`name==version`) move those dependencies to exactly that
        release; every other one stays where it is unless the code needs it
        moved."""
        python = python or self.python
        daemon_dir = str((root or self.root) / "daemon")
        flags = ["--no-deps"] if no_deps else []
        if await self._has_pip(python):
            return [python, "-m", "pip", "install", "--quiet", *flags, "-e", daemon_dir, *pins]
        uv = shutil.which("uv")
        if uv:
            return [uv, "pip", "install", "--quiet", "--python", python,
                    *flags, "-e", daemon_dir, *pins]
        return None

    async def _install_deps(self, root: Path | None = None, python: str | None = None,
                            no_deps: bool = False,
                            pins: tuple[str, ...] = ()) -> tuple[bool, str]:
        cmd = await self._install_command(root, python, no_deps, pins)
        if cmd is None:
            return False, "neither pip nor uv is available to install with"
        try:
            rc, out = await _run_child(*cmd, timeout=600)
            return rc == 0, out[-300:]
        except Exception as exc:
            return False, str(exc)[:300] or type(exc).__name__

    async def _smoke(self, root: Path | None = None,
                     python: str | None = None) -> tuple[bool, str]:
        root = root or self.root
        try:
            rc, out = await _run_child(
                python or self.python, "-c", "import divan, divan.server",
                cwd=str(root / "daemon"),
                env={**os.environ, "PYTHONPATH": str(root / "daemon")}, timeout=120)
            return rc == 0, out[-300:]
        except Exception as exc:
            return False, str(exc)[:300] or type(exc).__name__

    async def _versions(self, python: str, names: tuple[str, ...]) -> str | None:
        """The installed versions of `names` in that interpreter's venv, as one
        line; None when it could not say."""
        try:
            rc, out = await _run_child(
                python, "-c", "import importlib.metadata as m, sys; "
                "print(' '.join(m.version(n) for n in sys.argv[1:]))", *names, timeout=60)
        except Exception:
            return None
        lines = out.splitlines()
        return lines[-1].strip() if rc == 0 and lines else None

    async def _newest(self, name: str) -> str | None:
        """The newest plain release of `name` on PyPI that is a day old and not
        yanked; "" when there is none, None when PyPI cannot be asked."""
        import httpx
        try:
            async with httpx.AsyncClient(timeout=PYPI_TIMEOUT_S) as client:
                r = await client.get(f"https://pypi.org/pypi/{name}/json")
                r.raise_for_status()
                releases = r.json().get("releases")
            if not isinstance(releases, dict):
                # PyPI calls the field deprecated; were it gone, say so once a
                # day instead of retrying in silence every interval.
                log.warning("updater: PyPI no longer lists the releases of %s", name)
                return ""
            return newest_release(releases, time.time() - RELEASE_AGE_S)
        except Exception as exc:
            log.info("updater: could not ask PyPI about %s: %s", name, exc)
            return None

    async def _sdk_works(self, root: Path, python: str) -> tuple[bool, str]:
        """The staged SDK's bundled CLI starts and lists its models, the way
        the daemon asks it (`claude_models`): an import check alone passes an
        SDK whose CLI cannot run."""
        # Asked twice: the first start of a binary macOS has not seen can
        # outlast `_asked`'s ten seconds on a loaded computer.
        code = ("import sys; from divan.providers import claude_models as c; "
                "p = c.cli_path(); sys.exit(0 if p and (c._asked(p) or c._asked(p)) else 1)")
        try:
            rc, out = await _run_child(
                python, "-c", code, cwd=str(root / "daemon"),
                env={**os.environ, "PYTHONPATH": str(root / "daemon")}, timeout=120)
            return rc == 0, out[-300:]
        except Exception as exc:
            return False, str(exc)[:300] or type(exc).__name__

    def _environment(self) -> Path:
        env = Path(self.python).absolute().parent.parent
        env = env.parent.resolve() / env.name
        if not (env / "pyvenv.cfg").is_file():
            raise RuntimeError("dependency updates require a virtual environment")
        return env

    def _active_environment(self) -> Path:
        current = self._environment()
        marker = current / ".divan-update-origin"
        active = Path(marker.read_text()) if marker.is_file() else current
        active = active.parent.resolve() / active.name
        if active.resolve() != current.resolve():
            raise RuntimeError("the selected environment is no longer active; restart before updating")
        return active

    @staticmethod
    def _is_windows() -> bool:
        return os.name == "nt"

    @staticmethod
    def _environment_link(path: Path) -> bool:
        # Path.is_junction is only available from Python 3.12 onward.
        try:
            return path.is_symlink() or bool(getattr(path.lstat(), "st_reparse_tag", 0))
        except FileNotFoundError:
            return False

    @staticmethod
    def _retention(env: Path, active: Path) -> dict:
        # Names alone are not ownership. Old releases and user-created venvs
        # have no record and are deliberately left alone, including symlinks.
        if (env.parent != active.parent or not env.name.startswith(".venv-update-")
                or Updater._environment_link(env)):
            return {}
        try:
            data = json.loads((env / ".divan-update-retention").read_text())
            if data.get("environment") == env.name and data.get("origin") == str(active):
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {}

    def _prune_environment(self, name: str | None, active: Path) -> bool:
        if name is None:
            return True
        if not isinstance(name, str) or not name or Path(name).name != name:
            return False
        old = active.parent / name
        protected = {active.resolve(), self._environment().resolve(), self._runtime_environment}
        if os.environ.get("VIRTUAL_ENV"):
            protected.add(Path(os.environ["VIRTUAL_ENV"]).resolve())
        if old.resolve() not in protected and self._retention(old, active):
            shutil.rmtree(old)
        return not os.path.lexists(old)

    def _lock_environment(self) -> None:
        if self._environment_lock is not None:
            raise RuntimeError("restart before another dependency update")
        active = self._active_environment()
        fd = os.open(active.parent / f".venv-lock-{active.name}",
                     os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            current = self._environment().resolve()
            # Retry a failed cleanup before allocating another full copy.
            if not self._prune_environment(self._retention(current, active).get("retired"), active):
                raise RuntimeError("the retired environment is still in use or no longer owned")
        except BaseException:
            os.close(fd)
            raise
        self._environment_lock = fd

    @staticmethod
    def _stable_entrypoints(staged: Path, current: Path, active: Path) -> None:
        # Dependency scripts may be copied without being reinstalled. Their
        # shebangs and activation scripts must not name a prunable generation.
        scripts = staged / ("Scripts" if Updater._is_windows() else "bin")
        if Updater._environment_link(scripts):
            raise RuntimeError("cannot update linked environment scripts")
        for script in scripts.iterdir():
            if Updater._environment_link(script) or not script.is_file():
                continue
            data = script.read_bytes()
            start, end = 0, len(data)
            if b"\0" in data:
                # Windows console launchers embed a shebang before their ZIP
                # payload. Leave the executable and archive bytes untouched.
                match = re.search(rb"#![^\r\n]+\r?\n", data)
                if script.suffix.lower() != ".exe" or match is None:
                    continue
                start, end = match.span()
            rewritten = data[start:end]
            for source in (staged, current):
                rewritten = re.sub(re.escape(os.fsencode(source)) + rb"(?=[/\\\s'\"]|$)",
                                   lambda _: os.fsencode(active), rewritten)
            if rewritten != data[start:end]:
                script.write_bytes(data[:start] + rewritten + data[end:])

    def _activate_environment(self, staged: Path) -> None:
        active = self._active_environment()
        current = self._environment().resolve()
        retained = self._retention(current, active)
        self._stable_entrypoints(staged, current, active)
        state = {"origin": str(active), "environment": staged.name,
                 "previous": current.name if retained else None,
                 "retired": retained.get("previous")}
        for name, value in ((".divan-update-origin", str(active)),
                            (".divan-update-retention", json.dumps(state))):
            (staged / name).unlink(missing_ok=True)
            (staged / name).write_text(value, encoding="utf-8")
        previous = Path(tempfile.mkdtemp(prefix=".venv-previous-", dir=active.parent))
        previous.rmdir()
        if retained and active.is_symlink():
            # Subsequent POSIX switches keep the stable entrypoint present.
            try:
                previous.symlink_to(staged, target_is_directory=True)
                previous.replace(active)
            finally:
                previous.unlink(missing_ok=True)
        else:
            # A uniquely named rollback copy cannot overwrite an existing backup.
            try:
                active.rename(previous)
            except PermissionError:
                if not self._is_windows() or self._environment_link(active):
                    raise
                self._defer_windows_environment_switch(active, previous, staged)
                return
            try:
                if self._is_windows():
                    subprocess.run(["cmd", "/c", "mklink", "/J", str(active), str(staged)],
                                   check=True, capture_output=True, timeout=10)
                else:
                    active.symlink_to(staged, target_is_directory=True)
            except BaseException:
                previous.rename(active)
                raise
        # Keep the original, unowned environment once. Later backups are only
        # aliases: the record retains the preceding physical environment.
        try:
            if retained:
                if previous.is_symlink():
                    previous.unlink()
                elif self._environment_link(previous):
                    previous.rmdir()
            self._prune_environment(state["retired"], active)
        except OSError:
            # Activation already succeeded. The next update retries cleanup
            # before copying, so a filesystem error cannot grow the backlog.
            log.warning("could not prune the retired environment", exc_info=True)

    @staticmethod
    def _defer_windows_environment_switch(active: Path, previous: Path, staged: Path) -> None:
        """Hand off replacing an unlinked `.venv` directory on Windows until
        this process exits and releases its open executable handles."""
        marker = active.parent / ".venv-switch.json"
        marker.write_text(json.dumps({
            "pid": os.getpid(), "active": str(active),
            "previous": str(previous), "staged": str(staged),
        }), encoding="utf-8")
        ps_marker = str(marker).replace("'", "''")
        script = (
            f"$m = '{ps_marker}'; "
            f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
            "if (-not (Test-Path $m)) { exit 0 }; "
            "$sw = Get-Content $m -Raw | ConvertFrom-Json; "
            "if ((Test-Path $sw.staged) -and (Test-Path $sw.active)) { "
            "  Move-Item -Force -Path $sw.active -Destination $sw.previous; "
            "  cmd /c mklink /J \"$($sw.active)\" \"$($sw.staged)\" | Out-Null; "
            "  if (-not (Test-Path $sw.active)) { Move-Item -Force -Path $sw.previous -Destination $sw.active } "
            "}; "
            "Remove-Item -Force $m -ErrorAction SilentlyContinue"
        )
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-Command", script],
            cwd=str(active.parent),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        # Keep the running flag accurate so `_advance` requests the restart.
        return

    async def _advance(self, before: dict, target: str,
                       pins: tuple[str, ...] = ()) -> dict:
        staged_env = None
        environment_locked = False
        activated = False
        merged = False
        after = {"sha": target, "commit": target[:7]}
        try:
            with tempfile.TemporaryDirectory(prefix="divan-update-") as temp:
                candidate = Path(temp) / "source"
                rc, detail = await _git(self.root, "clone", "--quiet", "--no-hardlinks",
                                        "--no-checkout", str(self.root), str(candidate))
                if rc:
                    raise RuntimeError(f"could not stage the update: {detail[:300]}")
                rc, detail = await _git(candidate, "checkout", "--quiet", "--detach", target)
                if rc:
                    raise RuntimeError(f"could not stage the revision: {detail[:300]}")
                python = self.python
                if pins or await self._deps_changed(before["sha"], target):
                    try:
                        self._lock_environment()
                    except (OSError, RuntimeError) as exc:
                        return {"ok": False, "error": f"environment update unavailable: {exc}"}
                    environment_locked = True
                    current = self._environment()
                    staged_env = Path(tempfile.mkdtemp(prefix=".venv-update-", dir=current.parent))
                    # Do not remove the destination while its owner is still
                    # copying files into it.
                    copying, cancelled = await _finish_in_thread(
                        shutil.copytree, current, staged_env, symlinks=True, dirs_exist_ok=True)
                    copying.result()
                    if cancelled:
                        raise asyncio.CancelledError
                    # Keep the interpreter's path inside the venv without
                    # mixing an aliased parent with the canonical copy path.
                    interpreter = Path(self.python).absolute()
                    python = str(staged_env / interpreter.relative_to(interpreter.parent.parent))
                    ok, detail = await self._install_deps(candidate, python, pins=pins)
                    if not ok:
                        raise CandidateError(f"dependency install failed: {detail}")
                    if pins:
                        names = tuple(p.split("==")[0] for p in pins)
                        wanted = " ".join(p.split("==")[1] for p in pins)
                        got = await self._versions(python, names)
                        if got != wanted:
                            raise CandidateError(f"installed {got or 'nothing'}, not {wanted}")
                        ok, detail = await self._sdk_works(candidate, python)
                        if not ok:
                            raise CandidateError(f"the new SDK's CLI did not start: {detail}")
                ok, detail = await self._smoke(candidate, python)
                if not ok:
                    raise CandidateError(f"new code failed to import: {detail}")

                # Preparation can take minutes. Read all the guards again;
                # merge itself also refuses conflicting edits made afterwards.
                now = await revision(self.root)
                if now.get("dirty") or any(now.get(k) != before.get(k) for k in ("sha", "branch")):
                    return {"ok": False, "error": "the checkout changed while preparing the update",
                            "passing": True}
                # Cancellation or a timed-out hook can arrive after git has
                # moved HEAD but before its caller receives the exit status.
                merged = True
                rc, detail = await _git(self.root, "merge", "--ff-only", target)
                if rc:
                    raise RuntimeError(f"fast-forward failed: {detail[:300]}")
                if staged_env is not None:
                    # The verified candidate is now on disk. Point the editable
                    # install at the real checkout before removing the staging
                    # source; no dependency resolver touches the live venv.
                    ok, detail = await self._install_deps(self.root, python, no_deps=True)
                    if not ok:
                        raise CandidateError(f"could not activate the editable install: {detail}")
                    ok, detail = await self._smoke(self.root, python)
                    if not ok:
                        raise CandidateError(f"activated code failed to import: {detail}")
                    # The switch may run `mklink` (Windows): in a thread, and
                    # never abandoned half way, like the copy above. Whether it
                    # happened decides what the cleanup below may remove.
                    switching, cancelled = await _finish_in_thread(
                        self._activate_environment, staged_env)
                    if switching.exception() is not None:
                        if cancelled:
                            raise asyncio.CancelledError from None
                        switching.result()
                    activated = True
                    if cancelled:
                        raise asyncio.CancelledError
                return {"ok": True}
        except BaseException as exc:
            detail = str(exc) or type(exc).__name__
            # A cancellation that arrives while the switch runs lets it
            # finish; the new code then stays with the new environment.
            if merged and not activated:
                rolled_back = await self._rollback(before, target)
                if not rolled_back:
                    detail += "; checkout rollback refused to preserve concurrent work"
            if isinstance(exc, asyncio.CancelledError):
                raise
            if not isinstance(exc, Exception):
                raise
            if isinstance(exc, CandidateError):
                if target == before["sha"]:
                    # A release, not a commit, failed: the commit is fine.
                    return {"ok": False, "error": detail, "candidate": True}
                return await self._fail_commit(after, detail)
            return {"ok": False, "error": detail}
        finally:
            if staged_env is not None and not activated:
                shutil.rmtree(staged_env, ignore_errors=True)
            if environment_locked and not activated and self._environment_lock is not None:
                os.close(self._environment_lock)
                self._environment_lock = None

    async def _rollback(self, before: dict, target: str) -> bool:
        now = await revision(self.root)
        if now.get("sha") == before.get("sha") and now.get("branch") == before.get("branch"):
            return True
        if now.get("sha") != target or now.get("branch") != before.get("branch"):
            return False
        # --keep preserves unrelated edits and refuses to overwrite edits in
        # changed files. A failed rollback is reported, never forced.
        rc, out = await _git(self.root, "reset", "--keep", before["sha"])
        log.warning("rollback to %s: %s", before["sha"][:8], "ok" if rc == 0 else out[:200])
        return rc == 0

    # ── the loop ───────────────────────────────────────────────────────────
    async def loop(self) -> None:
        if self.root is None:
            log.info("updater: not a git checkout, staying put")
            return
        # Read where we are straight away, so the phone can show a commit
        # rather than a blank the moment it connects.
        self.state["local"] = await revision(self.root)
        self._note_running(self.state["local"])
        self.state["web"] = await panel_state(self.root, self.state["local"].get("sha"))
        self.state["release"] = await release(self.root)
        interval = max(120, int(getattr(self.cfg, "update_interval_s", 900)))
        # Not the fetch, though: a daemon that just restarted may well be a daemon
        # this loop restarted, and a crash loop should not be able to turn into
        # a pull loop.
        await asyncio.sleep(60)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("updater: %s", exc)
            slept = 0.0
            while slept < interval:
                step = min(5.0, interval - slept) if self._sync_restart_pending() else (interval - slept)
                await asyncio.sleep(step)
                slept += step
                if self._sync_restart_pending() and self.is_idle():
                    self.request_restart()

    async def tick(self) -> None:
        """One pass of the loop: look, say what there is, apply it if allowed."""
        await self.check()
        behind = self.state.get("behind", 0)
        local = self.state.get("local") or {}
        web_todo = panel_needs_build(self.state.get("web") or {})
        web_held = bool(self.web_failed and self.web_failed.get("sha") == local.get("sha"))
        auto_web_todo = web_todo and not web_held
        restart_owed = self._sync_restart_pending(local)
        blocked: list[str] = []
        if self.state["auto"] and (behind > 0 or auto_web_todo):
            blocked = [b for b in self.blockers() if b != "restart pending"]
            if self._environment_lock is not None and behind > 0:
                blocked.append("restart pending")
            if self.failed:
                blocked.append(f"the update to {self.failed.get('commit')} failed; "
                               "waiting for a newer commit")
        self.held(blocked)
        if behind > 0 or auto_web_todo:
            await self.announce({"event": "update.available", **self.state})
            if self.state["auto"]:
                if blocked:
                    log.info("update available (%d behind%s) but held: %s",
                             behind, ", panel stale" if auto_web_todo else "",
                             ", ".join(blocked))
                    if restart_owed and self.is_idle():
                        self.request_restart()
                else:
                    log.info("update available (%d behind%s) — applying",
                             behind, ", panel stale" if auto_web_todo else "")
                    res = await self.apply()
                    if not res.get("ok"):
                        log.warning("update failed: %s", res.get("error"))
        elif restart_owed and self.is_idle():
            self.request_restart()
        elif (
            self.state["auto"]
            and self.root is not None
            and self.is_idle()
            and local.get("branch") == "main"
            and not local.get("dirty")
            and not self.state.get("ahead")
        ):
            await self.refresh()

    def _refresh_stamp(self) -> Path | None:
        """The file whose age says when REFRESHED were last looked at: beside
        the venvs, so every restart in between reads the same day. It holds
        the releases that would not install, so they are not tried again."""
        try:
            return self._environment().parent / ".venv-refreshed"
        except (OSError, RuntimeError):
            return None

    async def refresh(self) -> dict:
        """Move REFRESHED to their newest day-old releases, at most once a day.

        The day is spent by any attempt: nothing newer, a switch (its restart
        does not start another), or a failure, tried again tomorrow. A release
        that fails in the copy two days running (a dropped download fails
        once) is written down and not tried again. Only what passes by itself
        leaves the day unspent, so the next interval tries again: PyPI
        unreachable, the versions unreadable, a turn that began, somebody
        working in the checkout (`apply`'s `passing`).
        """
        stamp = self._refresh_stamp()
        if stamp is None:
            return {"ok": False, "error": "no virtual environment to refresh"}
        try:
            if time.time() - stamp.stat().st_mtime < REFRESH_EVERY_S:
                return {"ok": False, "error": "refreshed today"}
            # "name==v" will not run here; "name==v?" failed once.
            marks = set(stamp.read_text(encoding="utf-8").split())
        except (OSError, ValueError):
            marks = set()
        installed = (await self._versions(self.python, REFRESHED) or "").split()
        if len(installed) != len(REFRESHED):
            return {"ok": False, "error": "could not read the installed versions"}
        pins = []
        for name, have in zip(REFRESHED, installed):
            newest = await self._newest(name)
            if newest is None:
                return {"ok": False, "error": "PyPI could not be reached"}
            pin = f"{name}=={newest}"
            if newest and release_key(newest) > release_key(have) and pin not in marks:
                pins.append(pin)
        res = {"ok": False, "error": "already up to date"}
        if pins:
            log.info("updater: installing %s", ", ".join(pins))
            res = await self.apply(pins=tuple(pins))
            if res.get("passing"):
                return res
            if res.get("candidate"):
                again = {p for p in pins if f"{p}?" in marks}
                marks |= again | {f"{p}?" for p in pins}
                log.warning("updater: %s failed in the copy%s: %s", ", ".join(pins),
                            ", not tried again" if again else ", trying again tomorrow",
                            res.get("error"))
            elif not res.get("ok"):
                log.warning("updater: could not install %s, trying again tomorrow: %s",
                            ", ".join(pins), res.get("error"))
        if not res.get("candidate"):
            # A strike counts only in a row.
            marks = {m for m in marks if not m.endswith("?")}
        stamp.write_text(" ".join(sorted(marks)), encoding="utf-8")
        return res
