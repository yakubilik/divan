"""Find and stop the processes a run left behind.

On 15 Oct 2026 three were found with PPID 1, days after their tickets were done: two vite
dev servers a clinic worker had backgrounded (#254, 22 h), a probe server (#269, 20 h) and
a `python -m ustabasi.wrap` the test suite had started (5 d 16 h). None of them had escaped
anything: on a normal finish nothing is killed at all — the group kill is only for a stuck
or restarted run — so whatever a worker put in the background simply stays up, and once
the worktree is removed it keeps running with a deleted cwd and holds caches open.

So a run's end is followed by a sweep: every process whose cwd is inside the ticket's
worktree, or whose command line names the worktree or the ticket's run directory, is asked
to stop and then made to. The group kill stays where it was; this is on top of it.

What is never touched, whatever its cwd: processes of another user, this process and its
ancestors and descendants (the pass doing the sweep, and the wrapper whose nudge started
it), and Claude / Codex sessions and the Divan daemon together with everything under them
— a person may well have a session open inside a ticket's worktree.

macOS keeps the last path of a deleted cwd, so the kernel (and `lsof`) still names the worktree a leftover
was started in after the folder is gone; that is what lets the per-tick sweep find the
ones from before this existed.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

#: how long a process gets between SIGTERM and SIGKILL
GRACE_SECONDS = 3.0

#: executables that are a session a person (or Divan) is in, never a leftover
PROTECTED_EXE = {"claude", "codex", "divan", "agy"}
#: the same, when started through an interpreter (`node .../codex`, `python3 .../divan serve`)
PROTECTED_SCRIPT = {"codex", "divan", "agy"}
PROTECTED_INTERPRETERS = re.compile(r"^(node|python[\d.]*|bun|deno)$", re.I)


@dataclass
class Proc:
    pid: int
    ppid: int
    uid: int
    age: float              # seconds since it started
    command: str
    cwd: str | None = None
    stat: str = ""          # `ps -o stat`: Z is a zombie, already gone
    seen: float = field(default_factory=time.time)   # when `age` was read
    pgid: int = 0

    @property
    def started(self) -> float:
        """When it started, as an epoch: with the pid, what tells it from a later process
        that was given the same pid."""
        return self.seen - self.age


def _seconds(etime: str) -> float:
    """`ps -o etime` ([[dd-]hh:]mm:ss) as seconds."""
    days = 0
    if "-" in etime:
        d, etime = etime.split("-", 1)
        days = int(d)
    parts = [int(x) for x in etime.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts
    return float(((days * 24 + h) * 60 + m) * 60 + s)


def fmt_age(seconds: float) -> str:
    s = int(seconds)
    if s >= 86400:
        return f"{s // 86400}d {s % 86400 // 3600}h"
    if s >= 3600:
        return f"{s // 3600}h {s % 3600 // 60}m"
    if s >= 60:
        return f"{s // 60}m {s % 60}s"
    return f"{s}s"


def short_command(command: str, width: int = 100) -> str:
    """A command line as a phone shows it: the executable by its name, not its full path
    (a framework Python's alone is 100 characters), then as much of the rest as fits."""
    head, _, rest = command.strip().partition(" ")
    s = f"{os.path.basename(head) or head} {rest}".strip()
    return s if len(s) <= width else s[: width - 1] + "…"


def _lsof() -> str | None:
    return shutil.which("lsof") or next((p for p in ("/usr/sbin/lsof", "/usr/bin/lsof") if os.path.exists(p)), None)


#: libproc's PROC_PIDVNODEPATHINFO: struct proc_vnodepathinfo is the cwd's vnode_info_path
#: (a 152-byte vnode_info, then a MAXPATHLEN path) followed by the root dir's
_PIDVNODEPATHINFO, _VNODE_INFO, _MAXPATHLEN = 9, 152, 1024
_VNODEPATHINFO_SIZE = 2 * (_VNODE_INFO + _MAXPATHLEN)


def _libproc_cwds(pids) -> dict[int, str] | None:
    """pid -> cwd straight from the kernel, a few ms for the whole table where `lsof` takes
    a third of a second, which every pass of every test paid. None off macOS."""
    try:
        import ctypes
        lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    except (ImportError, OSError):
        return None
    buf = ctypes.create_string_buffer(_VNODEPATHINFO_SIZE)
    out = {}
    for pid in pids:
        n = lib.proc_pidinfo(pid, _PIDVNODEPATHINFO, ctypes.c_uint64(0), buf, _VNODEPATHINFO_SIZE)
        if n < _VNODEPATHINFO_SIZE:
            continue
        path = buf.raw[_VNODE_INFO:_VNODE_INFO + _MAXPATHLEN].split(b"\0", 1)[0]
        if path:
            out[pid] = path.decode(errors="replace")
    return out


def _cwds(uid: int, pids) -> dict[int, str]:
    """pid -> cwd for this user's processes. Empty when it cannot be read: then only the
    command lines are matched, which is less, never more."""
    fast = _libproc_cwds(pids)
    if fast is not None:
        return fast
    out: dict[int, str] = {}
    exe = _lsof()
    if exe:
        try:
            r = subprocess.run([exe, "-nP", "-w", "-a", "-u", str(uid), "-d", "cwd", "-Fpn"],
                               capture_output=True, encoding="utf-8", errors="replace", timeout=60)
            pid = None
            for line in r.stdout.splitlines():
                if line.startswith("p"):
                    pid = int(line[1:])
                elif line.startswith("n") and pid is not None:
                    out[pid] = line[1:]
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        return out
    proc = Path("/proc")
    if proc.is_dir():
        for d in proc.iterdir():
            if d.name.isdigit():
                try:
                    out[int(d.name)] = os.readlink(d / "cwd").removesuffix(" (deleted)")
                except OSError:
                    pass
    return out


def snapshot(cwds: bool = True) -> list[Proc]:
    """Every process: pid, parent, owner, age, state, full command line, and for this
    user's own the cwd (not with cwds=False). Another user's are listed so that one naming a
    worktree can be reported (`unstoppable`); they are never signalled."""
    uid = os.getuid()
    try:
        r = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,pgid=,uid=,etime=,stat=,command="],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return []
    procs = []
    for line in r.stdout.splitlines():
        parts = line.split(None, 6)
        if len(parts) < 6:
            continue
        try:
            p = Proc(int(parts[0]), int(parts[1]), int(parts[3]), _seconds(parts[4]),
                     parts[6] if len(parts) > 6 else "", stat=parts[5], pgid=int(parts[2]))
        except ValueError:
            continue
        procs.append(p)
    if not cwds:
        return procs
    found = _cwds(uid, [p.pid for p in procs if p.uid == uid])
    for p in procs:
        if p.uid == uid:
            p.cwd = found.get(p.pid)
    return procs


def variants(paths) -> list[str]:
    """Each path as written and as resolved (a tmp dir is /var/... and /private/var/...),
    longest first, without a trailing slash."""
    out: set[str] = set()
    for p in paths:
        if not p:
            continue
        s = str(p).rstrip("/")
        if len(s) < 2:
            continue              # never "/": that would match everything
        out.add(s)
        out.add(os.path.realpath(s).rstrip("/"))
    return sorted(out, key=len, reverse=True)


def _is_protected(p: Proc) -> bool:
    argv = p.command.split()
    if not argv:
        return False
    exe = os.path.basename(argv[0])
    if exe in PROTECTED_EXE:
        return True
    if PROTECTED_INTERPRETERS.match(exe):
        i = 1
        while i < len(argv):
            arg = argv[i]
            if arg == "-m" and i + 1 < len(argv):
                mod = argv[i + 1]
                if mod == "divan" or mod.startswith("divan."):
                    return True
                break
            if arg.startswith("-m") and len(arg) > 2:
                mod = arg[2:]
                if mod == "divan" or mod.startswith("divan."):
                    return True
                break
            if arg in ("-c", "--"):
                break
            if arg in ("-W", "-X"):
                i += 2
                continue
            if arg.startswith("-"):
                i += 1
                continue
            if os.path.basename(arg) in PROTECTED_SCRIPT:
                return True
            break
    return "@anthropic-ai/claude-code" in p.command


def descendants(procs: list[Proc], roots, *, not_through=frozenset()) -> set[int]:
    """`roots` and everything under them, never descending into a pid in `not_through`."""
    children: dict[int, list[int]] = {}
    for p in procs:
        children.setdefault(p.ppid, []).append(p.pid)
    out: set[int] = set()
    stack = [r for r in roots if r]
    while stack:
        pid = stack.pop()
        if pid in out:
            continue
        out.add(pid)
        stack.extend(c for c in children.get(pid, []) if c not in not_through)
    return out


def _ancestors(procs: list[Proc]) -> set[int]:
    """pid 0 and 1 and every ancestor of this process."""
    by_pid = {p.pid: p for p in procs}
    keep = {0, 1}
    pid = os.getppid()
    while pid > 1 and pid not in keep:
        keep.add(pid)
        pid = by_pid[pid].ppid if pid in by_pid else 0
    return keep


def _ours(procs: list[Proc]) -> set[int]:
    """pid 0 and 1, us, our ancestors and our descendants: the pass doing the looking."""
    return _ancestors(procs) | descendants(procs, [os.getpid()])


def _sessions(procs: list[Proc]) -> set[int]:
    """Every protected process and what runs under it, not counting what hangs off our own
    ancestors: a pass started from inside a session (a test suite a worker runs) still
    judges its siblings on their own."""
    return descendants(procs, [p.pid for p in procs if _is_protected(p)], not_through=_ancestors(procs))


def _untouchable(procs: list[Proc]) -> set[int]:
    """pids that are never signalled: pid 1, us, our ancestors, and every protected
    process with all of its descendants (ours included)."""
    return _ours(procs) | _sessions(procs)


def _mentions(command: str, path: str) -> bool:
    # the substring test first: a tick asks this thousands of times over long command lines,
    # and with the scratch folder among a ticket's paths (#375) the regexes alone took seconds
    if path not in command:
        return False
    return re.search(re.escape(path) + r"(?=$|[/\s'\":=])", command) is not None


def matching(procs: list[Proc], paths, *, exclude=(), started_before: float | None = None) -> list[Proc]:
    """The processes that belong to `paths`: cwd inside one of them, or a command line that
    names one. `started_before` (an epoch) leaves alone what was started after it — a
    process somebody opened in a finished ticket's worktree by hand is not a leftover."""
    roots = variants(paths)
    if not roots:
        return []
    keep = _untouchable(procs) | {pid for pid in exclude if pid}
    uid = os.getuid()
    return [p for p in procs if p.pid not in keep and p.uid == uid and _belongs(p, roots, started_before)]


def _belongs(p: Proc, roots: list[str], started_before: float | None) -> bool:
    if started_before is not None and p.started > started_before:
        return False
    in_cwd = p.cwd is not None and any(p.cwd == r or p.cwd.startswith(r + "/") for r in roots)
    return in_cwd or any(_mentions(p.command, r) for r in roots)


#: why `unstoppable` left one alone, as the owner reads it
NOT_SIGNALLED_SESSION = "not signalled: a Claude/Codex/Divan session, or under one"
NOT_SIGNALLED_OWNER = "not signalled: another user's process"


def unstoppable(procs: list[Proc], paths, *, exclude=(), started_before: float | None = None) -> list[tuple[Proc, str]]:
    """What belongs to `paths` the way `matching` means it but is never signalled, with why:
    a session a person may be in (and what runs under it), or another user's process. Only
    a person can end those. Never us, our ancestors or descendants, nor `exclude` and what
    runs under it (a run that is still under way)."""
    roots = variants(paths)
    if not roots:
        return []
    skip = _ours(procs) | descendants(procs, exclude)
    sessions = _sessions(procs)
    uid = os.getuid()
    out = []
    for p in procs:
        if p.pid in skip or p.stat.startswith("Z") or not _belongs(p, roots, started_before):
            continue
        if p.uid != uid:
            out.append((p, NOT_SIGNALLED_OWNER))
        elif p.pid in sessions:
            out.append((p, NOT_SIGNALLED_SESSION))
    return out


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie has stopped already; it only waits for its parent to read it
    try:
        r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
        return not r.stdout.strip().startswith("Z")
    except (OSError, subprocess.SubprocessError):
        return True


def _signal(pid: int, sig: int) -> None:
    """Every signal the reaper sends goes through here (a test makes a process unkillable)."""
    os.kill(pid, sig)


def stop(procs: list[Proc], grace: float = GRACE_SECONDS) -> list[Proc]:
    """SIGTERM every one, SIGKILL whatever is still up after `grace`. Returns the ones that
    were signalled (a process that was already gone is not among them)."""
    sent = []
    for p in procs:
        try:
            _signal(p.pid, signal.SIGTERM)
            sent.append(p)
        except (ProcessLookupError, PermissionError):
            pass
    deadline = time.time() + grace
    while time.time() < deadline and any(_alive(p.pid) for p in sent):
        time.sleep(0.1)
    for p in sent:
        if not _alive(p.pid):
            continue
        try:
            _signal(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    return sent


def survivors(sent: list[Proc], wait: float = 2.0) -> list[Proc]:
    """Of what `stop` signalled, what is still running `wait` seconds after the SIGKILL."""
    deadline = time.time() + wait
    left = [p for p in sent if _alive(p.pid)]
    while left and time.time() < deadline:
        time.sleep(0.1)
        left = [p for p in left if _alive(p.pid)]
    return left


# ---------------------------------------------------------------- browsers a run started (#375)
#
# On 15 Oct 2026 agent-driven Chrome ate ~20 GB of RAM. A browser chrome-devtools-mcp,
# Playwright or Puppeteer starts runs under the worker's claude process — protected, with all
# of its descendants — and keeps its profile outside the worktree, so `matching` never sees
# it, and when the session ends it is simply re-parented to launchd. So the wrapper writes
# down every browser it finds among its descendants while the run is under way
# (`BROWSERS_FILE` in the run directory), and the run's end stops those, and any browser
# whose profile or user data dir is in one of the run's folders. A browser that was already
# running when the run started is never one of them, nor is one that is neither: the owner's own
# Brave or Chrome is in neither list.

#: the run directory's record of the browsers seen under the run, one JSON object per line
BROWSERS_FILE = "browsers.jsonl"

#: an executable path that is a browser: Chrome, Chrome for Testing, Chromium, Brave,
#: chrome-headless-shell, and the browsers Playwright and Puppeteer download
_BROWSER_EXE = re.compile(
    r"(Google Chrome|Chromium|Brave Browser|chrome-headless-shell|headless_shell|/ms-playwright/"
    r"|/\.cache/puppeteer/|(^|/)(chrome|chromium|brave)$)", re.I)


def browser_name(p: Proc) -> str | None:
    """What browser this process is ("Google Chrome", "chrome-headless-shell"), or None. Only
    the executable is looked at — the command line before its first option, or its first
    word — so an argument naming Chrome (`grep Chrome`, `open -a`) is not a browser."""
    exe = re.split(r"\s-", p.command.strip(), maxsplit=1)[0].strip()
    if exe and not _BROWSER_EXE.search(exe):
        exe = exe.split()[0]          # `chrome 300`: a path without spaces, then arguments
    if not exe or not _BROWSER_EXE.search(exe):
        return None
    m = re.search(r"/([^/]+)\.app/Contents/MacOS/", exe)
    return m.group(1) if m else os.path.basename(exe)


def own_browsers(procs: list[Proc], recorded: list[dict], paths, *, started_after: float,
                 same_start: float = 5.0) -> list[Proc]:
    """The browsers a run started and left running: one in `recorded` (pid and start, as the
    wrapper wrote them down) that is still the same process, or one whose command line names
    one of `paths` (`--user-data-dir=<scratch>/...`), together with the processes under them.
    Never one started before `started_after` (a browser that was up when the run began), never
    another user's, never us or our ancestors, never a Claude/Codex/Divan process itself."""
    roots = variants(paths)
    uid = os.getuid()
    skip = _ours(procs)
    by_pid = {p.pid: p for p in procs}
    picked: set[int] = set()
    for rec in recorded:
        p = by_pid.get(int(rec.get("pid") or 0))
        if p and abs(p.started - float(rec.get("started") or 0)) <= same_start:
            picked.add(p.pid)
    for p in procs:
        if browser_name(p) and any(_mentions(p.command, r) for r in roots):
            picked.add(p.pid)
    picked = descendants(procs, picked)
    out = []
    for pid in sorted(picked):
        p = by_pid.get(pid)
        if (p is None or pid in skip or p.uid != uid or p.stat.startswith("Z") or _is_protected(p)
                or not browser_name(p) or p.started < started_after - same_start):
            continue
        out.append(p)
    return out


def command_tree(procs: list[Proc], wrap_pid: int, *, agent_pid: int | None = None,
                 recorded: list[dict] | tuple = (), paths=(), started_after: float,
                 run_started: float = 0.0, same_start: float = 5.0) -> list[Proc]:
    """The processes an open tool command started under `wrap_pid`'s run: the command's
    descendants below the agent process, processes re-parented inside its process group(s) or
    `paths` started for this step, and browsers started for this step (`own_browsers`). Never
    `wrap_pid`, never the agent process itself, never us or our ancestors, never another user's."""
    if not wrap_pid:
        return []
    uid = os.getuid()
    by_pid = {p.pid: p for p in procs}
    trunk = {wrap_pid}
    agents: set[int] = set()
    if agent_pid and agent_pid in by_pid and by_pid[agent_pid].ppid == wrap_pid:
        agents.add(agent_pid)
    else:
        for p in procs:
            if p.ppid == wrap_pid and os.path.basename((p.command.split() or [""])[0]) not in ("ps", "lsof"):
                agents.add(p.pid)
    # a wrapper script around claude/agy that forked without exec at run start is part of
    # the agent trunk too, never a tool command to kill
    for aid in list(agents):
        ap = by_pid.get(aid)
        for p in procs:
            if (p.ppid == aid and "--output-format" in p.command and "stream-json" in p.command
                    and (ap is None or abs(p.started - ap.started) <= same_start)):
                agents.add(p.pid)
    trunk |= agents
    skip = _ours(procs) | trunk

    # direct children of the agent process(es): when there is only one, it is the active
    # command whatever ps's 1s rounding says; when an earlier backgrounded daemon also sits
    # under the agent, only what started for this step (or the newest child) is picked
    direct = [p for p in procs if p.ppid in agents and p.pid not in skip
              and p.uid == uid and not p.stat.startswith("Z")]
    if len(direct) <= 1:
        roots = direct
    else:
        recent = [p for p in direct if p.started >= started_after - same_start]
        roots = recent if recent else [max(direct, key=lambda p: p.started)]

    floor = min([started_after] + [p.started for p in roots])
    picked = descendants(procs, [p.pid for p in roots], not_through=skip)

    # re-parented children that stayed in a picked child's process group (agy puts each
    # run_command in its own pgid) or, re-parented to launchd/init, in the wrapper's group
    trunk_pgids = {by_pid[pid].pgid for pid in trunk if pid in by_pid and by_pid[pid].pgid} | {wrap_pid}
    cmd_pgids = {by_pid[pid].pgid for pid in picked if pid in by_pid and by_pid[pid].pgid > 1} - trunk_pgids
    for p in procs:
        if p.pid in skip or p.uid != uid or p.stat.startswith("Z"):
            continue
        if cmd_pgids and p.pgid in cmd_pgids:
            picked.add(p.pid)
        elif p.ppid <= 1 and p.pgid in trunk_pgids and p.started >= floor - same_start:
            picked.add(p.pid)
    picked = descendants(procs, picked, not_through=skip)

    # detached processes in the ticket's own folders started for this step, plus browsers
    for p in matching(procs, paths, exclude=trunk):
        if p.started >= floor - same_start:
            picked.add(p.pid)
    for p in own_browsers(procs, list(recorded), paths, started_after=max(run_started, floor),
                          same_start=same_start):
        picked.add(p.pid)
    picked = descendants(procs, picked, not_through=skip)

    out = []
    for pid in sorted(picked):
        p = by_pid.get(pid)
        if p is None or pid in skip or p.uid != uid or p.stat.startswith("Z"):
            continue
        out.append(p)
    return out
