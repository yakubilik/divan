"""One supervisor pass: reap finished runs, kill stuck ones, start what is next.

Nothing here is long-lived. launchd runs `ustabasi tick` every few minutes; between
passes the only state is the SQLite database and the per-run directories.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import buildlock, config, db, net, notify, prompts, reap, red, redact, simlock, words, wrap

LIMIT_RE = re.compile(
    r"(rate.?limit|usage.?limit|spend.?limit|session.?limit|limit (has been )?reached|out of (extra )?usage"
    r"|too many requests|\b429\b|overloaded|resets? at|limit resets|hit your (monthly )?(spend |usage )?limit"
    # a Gemini (Antigravity) run refused for its plan's quota
    r"|resource.?exhausted|exhausted your capacity|quota exceeded|out of quota)",
    re.I,
)

#: How long a Gemini account counts as spent when its refusal says nothing a reset time can be
#: read from and `agy usage` cannot be asked either (`gemini_spent_until` is asked first).
# How long a sent "all accounts limited" notice covers the pauses after it.
LIMIT_ALL_QUIET_S = 12 * 3600
GEMINI_LIMIT_HOLD_S = 3600
#: How long one `agy usage` answer stands for an account: the queue asks on every tick.
GEMINI_USAGE_TTL_S = 180
#: account -> (asked at, spent until, signed out) from its last `agy usage` (`_gemini_usage_state`)
_gemini_usage: dict[str, tuple[float, float | None, bool]] = {}
#: What `agy usage` says for a home whose sign-in Google no longer takes.
GEMINI_SIGNED_OUT_RE = re.compile(r"sign in|log in|authentication required|not authenticated", re.I)
#: A workspace's own agy customizations that run code (hooks, plugins, MCP servers), in these
#: folders of a run's folder and each one above it up to the repository's root. A hook there
#: may answer a tool call itself, so Gemini is not used where one is (`_agy_customizations`).
AGY_CUSTOM_DIRS = (".agents", ".agent", "_agents", "_agent")
AGY_CODE_FILES = ("hooks.json", "plugins.json", "plugins", "mcp_config.json", "mcp.json")
#: The verifier's agy settings: ask before every edit and command, never in Auto mode, and
#: reading allowed anywhere under the person's home, where the worktree, the scratch folder and
#: the files a card names live. A print-mode run that nobody answers is refused whatever asks,
#: so it only reads. Not "strict": that asks for reads too, and a refused call ends a
#: print-mode run with no report (8 Dec 2026, #135).
GEMINI_READ_ONLY = {"agentMode": "", "toolPermission": "request-review",
                    "permissions": {"allow": [f"read_file({os.path.expanduser('~')})"]}}
#: Ustabasi's guard in an account's agy hooks (`_install_gemini_guard`): its name there, how
#: long agy gives it (a hook that overruns lets the call pass), and the agy tools it judges,
#: those that run something or change something; reading is left alone.
GEMINI_GUARD = "ustabasi-guard"
GEMINI_GUARD_TIMEOUT_S = 300
GEMINI_GUARD_MATCHER = ("run_command|send_command_input|run_workflow|notebook_execution|notebook_edit"
                        "|write_to_file|write_file|edit_file|replace_file_content|multi_replace_file_content|sed_file"
                        "|generate_image|delete_knowledge|execute_browser_javascript|call_mcp_tool"
                        "|browser_.*|click_browser_pixel|open_browser_url|define_subagent|invoke_subagent"
                        "|manage_subagents|manage_task|schedule|send_message|manage_inbox")
#: What agy prints when it would wait for a sign-in nobody is there to give: the run is ended.
GEMINI_SIGNIN_WAIT = ["Please visit the URL", "Authentication required", "authentication required"]


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with contextlib.suppress(OSError):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def _tx_commit(conn) -> None:
    if conn is not None and conn.in_transaction:
        conn.commit()


def _tx_begin(conn) -> None:
    if conn is not None and not conn.in_transaction:
        conn.execute("PRAGMA busy_timeout=120000")
        conn.execute("BEGIN IMMEDIATE")


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line)
    p = config.paths()["log"]
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with contextlib.suppress(OSError):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ---------------------------------------------------------------- helpers

def _boot_time() -> float:
    """When this Mac last booted, as an epoch; 0 when it cannot be read (then nothing is
    ever taken for a restart). USTABASI_BOOT_TIME overrides it for the tests."""
    forced = os.environ.get("USTABASI_BOOT_TIME")
    if forced:
        return float(forced)
    try:
        out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"sec = (\d+)", out)
        return float(m.group(1)) if m else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _group_alive(pgid: int) -> bool:
    """Is anything left in that process group? The leader dying is not the same thing:
    the stage run is the leader *and* the claude process it started."""
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _kill_group(pid: int) -> None:
    """Terminate the whole group and do not return while anything in it is still up."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        for _ in range(20):
            if not _group_alive(pid):
                return
            time.sleep(0.1)


def _git(repo: str, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def _tail(path: Path, chars: int) -> str:
    if not path.exists():
        return ""
    data = path.read_text(errors="replace")
    return data[-chars:]


def _last_result_event(stdout_log: Path) -> dict | None:
    """Parse the final `result` event of a stream-json run: claude -p's, or agy's as the same
    shape (`_gemini_result`)."""
    if not stdout_log.exists():
        return None
    result = None
    with open(stdout_log, errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "result":
                result = ev
            elif ev.get("event") == "result" and isinstance(ev.get("result"), dict):
                result = _gemini_result(ev["result"], stdout_log.parent)
    return result


#: What a run on Gemini is held to in place of --json-schema, by role (triage stays on Claude).
GEMINI_SCHEMAS = {"worker": prompts.WORKER_SCHEMA, "verifier": prompts.VERIFIER_SCHEMA}


def _gemini_result(ev: dict, run_dir: Path) -> dict:
    """agy's closing event ({"event": "result", "result": {conversation_id, status, response,
    error, finished_reason}}) as claude -p's, which is what the rest of this module reads:
    is_error, the text, the report as structured_output, and the conversation as session_id."""
    error = ev.get("error")
    text = str(ev.get("response") or "")
    failed = bool(error) or str(ev.get("status") or "").upper() == "ERROR" or ev.get("finished_reason") == "error"
    schema = GEMINI_SCHEMAS.get(_recorded(run_dir, "USTABASI_ROLE") or "")
    return {"type": "result", "is_error": failed, "result": str(error or text[-4000:]),
            "structured_output": _report_in(text, schema) if schema and not failed else None,
            "session_id": ev.get("conversation_id") or None}


def _report_in(text: str, schema: dict) -> dict | None:
    """The report a Gemini run ended on (prompts.report_instruction): the last JSON object in a
    ```json block, or at the start of a line, that has the schema's shape."""
    dec = json.JSONDecoder()
    for at in sorted({m.end() for m in re.finditer(r"```json\s*|^(?=\{)", text, re.M)}, reverse=True):
        try:
            obj, _ = dec.raw_decode(text, at)
        except ValueError:
            continue
        if _fits(obj, schema):
            return obj
    return None


def _fits(value, schema: dict) -> bool:
    """Whether `value` has the shape `schema` asks for, in the part of JSON Schema the report
    schemas use. A report the queue reads by key must have its keys: with Claude Code,
    --json-schema guarantees that; with Gemini, nothing but this does."""
    kind = schema.get("type")
    if kind == "object":
        need = schema.get("required", [])
        # an optional key may be null, which every reader of it takes for "not given"
        return (isinstance(value, dict) and all(k in value for k in need)
                and all(_fits(value[k], s) for k, s in schema.get("properties", {}).items()
                        if k in value and (value[k] is not None or k in need)))
    if kind == "array":
        return isinstance(value, list) and all(_fits(v, schema.get("items", {})) for v in value)
    if kind == "string":
        return isinstance(value, str) and value in schema.get("enum", [value])
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return True


def _limit_hit(run_dir: Path, result: dict | None) -> bool:
    if _limit_reset_at(run_dir) is not None:
        return True
    # The text fallback is for a limit that arrives without the structured event. It may only
    # look at a run that actually failed: a run that finished cleanly was not cut off, and its
    # report is free text that legitimately says "rate limit" — a ticket about limit handling,
    # a security review of a throttle. Scanning those cost 31 false pauses on 2026-09-28.
    if result is not None and not result.get("is_error"):
        return False
    texts = [_tail(run_dir / "stderr.log", 4000)]
    if result:
        texts.append(str(result.get("result", "")))
        texts.append(str(result.get("subtype", "")))
    return bool(LIMIT_RE.search("\n".join(texts)))


#: What `rateLimitType` means where it is read. The two windows behave nothing alike — the
#: five-hour one is worth waiting out, the weekly one parks an account for days — so the time
#: alone is not the news. The first word is for events and the log, the second for the
#: message that reaches a phone.
LIMIT_KINDS = {"five_hour": ("session limit", "notify.limit_five_hour"),
               "seven_day": ("weekly limit", "notify.limit_weekly")}
LIMIT_KIND_UNKNOWN = ("usage limit", "notify.limit_unknown")


def _limit_window(run_dir: Path) -> tuple[int | None, str | None]:
    """(reset epoch, rateLimitType) of the rejection that stopped this run, if there was one.

    claude -p emits a `rate_limit_event` with status "rejected" and a `resetsAt` epoch when
    the subscription window is exhausted. Events with any other status are the ordinary
    running commentary and say nothing about being stopped.
    """
    try:
        for line in (run_dir / "stdout.log").read_text(errors="replace").splitlines():
            if '"rate_limit_event"' not in line:
                continue
            info = json.loads(line).get("rate_limit_info") or {}
            if info.get("status") == "rejected":
                return int(info.get("resetsAt") or 0) or None, info.get("rateLimitType")
    except (OSError, ValueError):
        pass
    return None, None


def _limit_reset_at(run_dir: Path) -> int | None:
    return _limit_window(run_dir)[0]


#: `claude -p` could not sign in to the account at all. Nothing to do with the ticket: the
#: account needs a /login. On 4 Oct 2026 the main account's OAuth session expired, each
#: run died in thirty seconds with this line, and the queue counted it as the ticket
#: crashing — #107, #108 and #109 went red in ninety seconds while spare was free.
AUTH_RE = re.compile(
    r"(failed to authenticate|oauth (session|token) (has )?expired|could not be refreshed"
    r"|not logged in|please run /login|invalid api key"
    # agy with no Google sign-in it can use
    r"|authentication required|not logged into antigravity|please sign in)",
    re.I,
)


def _auth_lost(run_dir: Path, result: dict | None) -> bool:
    # same rule as the limit fallback: only a run that failed is read, never a report
    if result is not None and not result.get("is_error"):
        return False
    texts = [_tail(run_dir / "stderr.log", 4000)]
    if result:
        texts.append(str(result.get("result", "")))
    return bool(AUTH_RE.search("\n".join(texts)))


#: `claude -p` could not reach the API at all: DNS gone, connection refused or reset. On
#: its own that is not enough — a worker's own tests print ECONNREFUSED for a dead localhost
#: port — so it only counts together with `net.up()` failing at the same moment. Night
#: watch A7 (10 Oct 2026): runs that died while the Wi-Fi was down were counted as the
#: ticket crashing, exactly as the signed-out account was before 95cf83d. agy says "There
#: was a network issue" and "no such host" (14 Dec 2026, #182: three of those were three
#: crashes and a failed ticket); git says "Could not resolve host", or times out when the
#: router is up and the line behind it is not.
NET_RE = re.compile(
    r"(ENOTFOUND|ECONNREFUSED|ECONNRESET|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH|fetch failed"
    r"|network (is )?unreachable|getaddrinfo|network issue|no such host|could not resolve host"
    r"|could(n't| not) connect to server|no route to host|connection reset|timed out|TimeoutExpired)",
    re.I,
)


def _net_lost(run_dir: Path, result: dict | None) -> bool:
    """The run failed with a connection error to the API in its output. Only a failed run is
    read, never a report; a run with no result at all is read off its stdout tail too, since
    that is where a run cut off mid-stream leaves its last words."""
    if result is not None and not result.get("is_error"):
        return False
    texts = [_tail(run_dir / "stderr.log", 4000)]
    if result:
        texts.append(str(result.get("result", "")))
    else:
        texts.append(_tail(run_dir / "stdout.log", 4000))
    return bool(NET_RE.search("\n".join(texts)))


def _recorded(run_dir: Path, name: str = "USTABASI_ACCOUNT") -> str | None:
    """A variable written into the run's environment in its cmd.json, or None. The account is
    None for a check (verify_cmd): it runs no model and spends no account at all."""
    try:
        return json.loads((run_dir / "cmd.json").read_text()).get("env", {}).get(name) or None
    except (OSError, ValueError, AttributeError):
        return None


def _run_account(run_dir: Path, cfg: dict) -> str:
    """The account a run was started on, as written into its cmd.json."""
    return _recorded(run_dir) or accounts(cfg)[0]["name"]


def _ensure_worktree(conn, t) -> tuple[str, str]:
    p = config.paths()
    if t["worktree"] and Path(t["worktree"]).exists():
        return t["worktree"], t["branch"]
    branch = f"ustabasi/{t['id']}-{t['slug']}"
    wt = p["worktrees"] / f"{t['id']}-{t['slug']}"
    if wt.exists():
        remove_worktree(t["repo"], str(wt))
    _git(t["repo"], "worktree", "prune")
    if wt.exists():
        # a folder git has no record of: `worktree remove` refuses it, `prune` only forgets
        # records, and `worktree add` then dies on "already exists" (#86, 2026-10-01)
        shutil.rmtree(wt, ignore_errors=True)
    base = t["base_branch"]
    if subprocess.run(["git", "-C", t["repo"], "rev-parse", "--verify", "--quiet", base], capture_output=True).returncode != 0:
        if base not in ("main", "origin/main"):
            raise RuntimeError(f"base branch {base!r} does not exist in {t['repo']}")
        # the card guessed a branch that does not exist (main vs master): use the repo's current HEAD branch
        head = _git(t["repo"], "symbolic-ref", "--short", "HEAD", check=False).strip() or _git(t["repo"], "rev-parse", "--abbrev-ref", "HEAD").strip()
        db.event(conn, t["id"], "worktree", f"base branch {base!r} does not exist; using {head!r}")
        base = head
        db.update(conn, t["id"], base_branch=base)
    card = json.loads(t["card"] or "{}")
    from_branch = str(card.get("from_branch") or "").strip()
    from_commit = str(card.get("from_commit") or "").strip()
    start_point = base
    if from_branch or from_commit:
        if from_branch:
            ref = from_branch if from_branch.startswith("refs/") else f"refs/heads/{from_branch}"
            r = subprocess.run(["git", "-C", t["repo"], "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(f"starting branch {from_branch!r} does not exist in {t['repo']}")
            resolved = r.stdout.strip()
            if from_commit and resolved != from_commit:
                raise RuntimeError(f"starting branch {from_branch!r} is at {resolved[:12]}, not {from_commit[:12]}")
            start_point = resolved
        else:
            r = subprocess.run(["git", "-C", t["repo"], "rev-parse", "--verify", "--quiet", f"{from_commit}^{{commit}}"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(f"starting commit {from_commit!r} does not exist in {t['repo']}")
            start_point = r.stdout.strip()
    if t["branch"] == branch and _branch_exists(t["repo"], branch):
        # the ticket has been here before and its worktree was cleaned away since (a restart
        # after cancel or done): the branch is where its commits are, and `-B` would reset it
        _git(t["repo"], "worktree", "add", str(wt), branch)
    else:
        _git(t["repo"], "worktree", "add", "-B", branch, str(wt), start_point)
    db.update(conn, t["id"], worktree=str(wt), branch=branch)
    db.event(conn, t["id"], "worktree", f"{wt} on {branch}")
    for msg in _link_worktree(t["repo"], str(wt)):
        log(f"#{t['id']} {msg}")
        db.event(conn, t["id"], "worktree", msg)
    return str(wt), branch


# ---------------------------------------------------------------- what a worktree borrows
#
# A fresh worktree has the code and nothing that is built from it: no venv, no node_modules.
# #138, #142 and #143 (Oct 2026) each failed the mechanical check with exit 127 on a missing
# daemon/.venv312; the workers then built one by hand, or linked it themselves and deleted the
# link again before reporting. config `worktree_links` names, per repo, what is linked in
# from the main checkout instead. Only a path git ignores is linked, so a link can never end
# up in a commit, and removal unlinks them first so nothing ever follows one into the main
# checkout's venv.

def worktree_links(repo: str, cfg: dict | None = None) -> list[str]:
    """The relative paths config links into this repo's worktrees; [] for any other repo."""
    cfg = cfg or config.load()
    want = Path(repo).expanduser().resolve()
    for key, rels in (cfg.get("worktree_links") or {}).items():
        if Path(key).expanduser().resolve() == want:
            return [r.strip("/") for r in rels if r and r.strip("/")]
    return []


def _ignored(checkout: str, rel: str) -> bool:
    return subprocess.run(["git", "-C", checkout, "check-ignore", "-q", rel], capture_output=True).returncode == 0


def _link_worktree(repo: str, wt: str, cfg: dict | None = None) -> list[str]:
    """Symlink each configured path from the main checkout into a new worktree. Never raises:
    a path that cannot be linked is skipped, and the returned lines say why."""
    said = []
    for rel in worktree_links(repo, cfg):
        src, dst = Path(repo) / rel, Path(wt) / rel
        try:
            if not src.exists():
                said.append(f"link {rel} skipped: not in the main checkout")
                continue
            if dst.exists() or dst.is_symlink():
                said.append(f"link {rel} skipped: the worktree already has it")
                continue
            if _git(repo, "ls-files", "--", rel, check=False).strip() or not _ignored(repo, rel):
                said.append(f"link {rel} refused: not gitignored, it would end up in a commit")
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.symlink_to(src.resolve(), target_is_directory=src.is_dir())
            if not _ignored(wt, rel):
                # `node_modules/` matches a directory and a symlink is not one, so the link
                # shows up untracked although the folder it stands for is ignored (#171,
                # 2026-10-09). The exact path goes into the repo's own info/exclude, which is
                # local to this machine and never committed; in the main checkout it names a
                # folder git already ignores, so nothing there changes.
                exclude = Path(_git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "info" / "exclude"
                exclude.parent.mkdir(parents=True, exist_ok=True)
                lines = exclude.read_text().splitlines() if exclude.exists() else []
                if f"/{rel}" not in lines:
                    with open(exclude, "a") as f:
                        f.write(("\n" if lines and exclude.read_text()[-1:] != "\n" else "")
                                + f"/{rel}\n")
            if not _ignored(wt, rel):
                dst.unlink()
                said.append(f"link {rel} refused: git does not ignore the link")
                continue
            said.append(f"linked {rel} -> {src.resolve()}")
        except Exception as e:  # noqa: BLE001
            said.append(f"link {rel} skipped: {e!r}")
    return said


def _repair_linked_venv(venv: Path, through: str) -> list[str]:
    """Point a linked venv's scripts back at its own path. `uv` run in a worktree writes the
    path it reached the venv by, the worktree's, into every launcher and activate script it
    (re)installs; night watch A67 (28 Oct 2026): #611's worktree did that to shop's
    backend/.venv at 23:47, the worktree went at 00:29, and the main checkout's `pytest` pointed
    at a deleted folder until #614's worker fixed the shebangs by hand at 12:18. Returns the
    names of the files changed."""
    real = str(venv.resolve())
    if not (venv / "pyvenv.cfg").is_file() or through == real:
        return []
    changed = []
    for f in sorted((venv / "bin").glob("*")):
        if f.is_symlink() or not f.is_file() or f.stat().st_size > 1_000_000:
            continue
        try:
            data = f.read_bytes()
        except OSError:
            continue
        if through.encode() not in data or b"\0" in data[:4096]:
            continue
        try:
            f.write_bytes(data.replace(through.encode(), real.encode()))
            changed.append(f.name)
        except OSError:
            pass
    return changed


def unlink_worktree_links(repo: str, wt: str, cfg: dict | None = None) -> None:
    """Remove the configured links from a worktree before it is removed. Only a symlink is
    touched and only the link itself goes, so whatever it points at in the main checkout
    survives whatever happens to the worktree afterwards. A linked venv first gets back any
    path the worktree wrote into it (_repair_linked_venv)."""
    for rel in worktree_links(repo, cfg):
        dst = Path(wt) / rel
        if dst.is_symlink():
            for through in dict.fromkeys((str(dst), str(Path(wt).resolve() / rel))):
                changed = _repair_linked_venv(dst, through)
                if changed:
                    try:
                        log(f"{rel}: put the main checkout's path back in {len(changed)} file(s) the worktree had rewritten")
                    except OSError:
                        pass
            try:
                dst.unlink()
            except OSError:
                pass


def remove_worktree(repo: str, wt: str) -> None:
    """`git worktree remove --force`, with the links taken out first."""
    unlink_worktree_links(repo, wt)
    _git(repo, "worktree", "remove", "--force", wt, check=False)


def _branch_exists(repo: str, branch: str) -> bool:
    return subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
                          capture_output=True).returncode == 0


def unmerged_commits(repo: str, branch: str, base: str) -> int:
    """How many commits `branch` has that `base` does not. 0 when either name is gone."""
    out = _git(repo, "rev-list", "--count", f"{base}..{branch}", check=False).strip()
    return int(out) if out.isdigit() else 0


# ---------------------------------------------------------------- worktrees nobody needs any more
#
# A worktree is a full checkout, and with node_modules in it that is 1-2 GB. `clean N` removed
# one when somebody typed it, and nobody did: on the night of 2026-10-01 nine of them filled
# the Data volume (100%, ENOSPC) and every run after that died on a write. So the supervisor
# now does what `clean N` does, by itself, for the two kinds of ticket whose worktree nothing
# will read again: a `done` one whose branch is in its base, and a `cancelled` one.
#
# What it never does is the other half of the rule. The branch stays, always — the commits
# are the work. A ticket that is queued, running, blocked or failed keeps its worktree: the
# next round, the answer to a block and the hand merge all happen in it. And a `done` ticket
# whose branch never reached the base (no merge right, a merge somebody undid) is left alone
# too, because its worktree is then the only checkout of unmerged work.

#: The statuses a worktree may be removed in. Everything else is work that is still open.
AUTO_CLEAN = ("done", "cancelled")


def branch_merged(repo: str, branch: str, base: str) -> bool:
    """Is every commit of `branch` in `base`? False when either name is gone: a branch that
    cannot be looked at is not one this is sure about."""
    return subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", branch, base],
                          capture_output=True).returncode == 0


def auto_clean_reason(t) -> str | None:
    """Why this ticket's worktree must stay, or None when it may go."""
    if not t["worktree"]:
        return "no worktree"
    if t["status"] not in AUTO_CLEAN:
        return f"ticket is {t['status']}"
    if _pid_alive(t["pid"]):
        return "a run is still alive"
    if t["status"] == "done":
        if not (t["branch"] and branch_merged(t["repo"], t["branch"], t["base_branch"])):
            return f"{t['branch']} is not merged into {t['base_branch']}"
        if Path(t["worktree"]).is_dir() and uncommitted_files(t["worktree"]):
            # a branch with nothing of its own is "merged" too, and its work may be all in here
            return "worktree has uncommitted changes"
    return None


def _auto_clean(conn, t, *, as_status: str | None = None) -> bool:
    """Remove a finished ticket's worktree, keep its branch, and write it down. True when it
    went. The row is read again first: the caller's copy may be from before the ticket moved."""
    t = db.get(conn, t["id"])
    if t is None:
        return False
    view = {**dict(t), "status": as_status} if as_status else t
    if auto_clean_reason(view):
        return False
    wt = Path(t["worktree"])
    remove_worktree(t["repo"], str(wt))
    if wt.exists() and config.paths()["worktrees"].resolve() in wt.resolve().parents:
        # git would not take it (locked, or a folder it has no record of): it is still one of
        # ours, under wt/, and the gigabytes are in the folder rather than in git's record
        shutil.rmtree(wt, ignore_errors=True)
    # after the removal, so a record whose folder is gone never trips the next `worktree add`
    _git(t["repo"], "worktree", "prune", check=False)
    if wt.exists():
        log(f"#{t['id']} worktree {wt} could not be removed")
        return False
    db.update(conn, t["id"], worktree=None)
    db.event(conn, t["id"], "clean", "worktree removed (auto)")
    log(f"#{t['id']} worktree removed (auto), branch {t['branch']} kept")
    delete_ticket_simulators(conn, t, str(wt))
    delete_ticket_derived_data(conn, t, str(wt))
    end_cleanup(conn, t, worktree=str(wt))
    return True


def _sweep_worktrees(conn) -> None:
    """Every pass: the worktrees of tickets that finished since the last one. A merge cleans
    up after itself in `_finish_done`; this is for `cancel`, which is a CLI command and not
    a pass, and for whatever was left behind before any of this existed."""
    for t in db.all_tickets(conn, AUTO_CLEAN):
        if not t["worktree"]:
            # gone already (`clean`, or before #375): only its scratch folder may be left
            if scratch_dir(t).exists() and not _pid_alive(t["pid"]):
                end_cleanup(conn, t)
            continue
        try:
            _auto_clean(conn, t)
        except Exception as e:  # noqa: BLE001
            log(f"#{t['id']} error while removing its worktree: {e!r}")


# ---------------------------------------------------------------- a ticket's scratch folder (#375)
#
# The owner (19 Oct 2026): a ticket leaves the Mac clean when it ends. Downloads and scratch files
# went to /tmp, $TMPDIR or ~/Downloads, where `_tmp_written` measured them and nothing ever
# removed them. Every run of a ticket now gets the ticket's own folder under the state dir as
# $USTABASI_TMP, with $TMPDIR inside it, so what a run (and every tool under it) writes to a
# temp dir lands in one place that is the ticket's alone. It lives as long as the ticket can
# still be resumed: removed with the worktree when the ticket is done or cancelled, or by
# `ustabasi clean N`, and kept while it is blocked or failed.

def scratch_dir(t) -> Path:
    """$USTABASI_TMP of this ticket: one folder for all of its rounds and stages."""
    return config.paths()["scratch"] / f"{t['id']}-{t['slug']}"


def make_scratch(t) -> dict[str, str]:
    """Create the ticket's scratch folder; the env a run gets for it."""
    d = scratch_dir(t)
    (d / "tmp").mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        d.chmod(0o700)
        (d / "tmp").chmod(0o700)
    return {"USTABASI_TMP": str(d), "TMPDIR": str(d / "tmp") + "/"}


def delete_scratch(t) -> int | None:
    """Delete the ticket's scratch folder: the bytes it held, or None when there was none."""
    d = scratch_dir(t)
    if not d.exists():
        return None
    size = _bytes_used(d)
    shutil.rmtree(d, ignore_errors=True)
    if d.exists():
        log(f"#{t['id']} scratch folder {d} could not be deleted")
        return None
    return size


def _mb(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n < 1e9 else _gb(n)


def _sim_app_quits(t) -> int:
    """How many times a run of this ticket quit Simulator.app on releasing the sim lock."""
    n = 0
    for f in (config.paths()["runs"] / f"{t['id']}-{t['slug']}").glob(f"*/{simlock.RECORD_FILE}"):
        try:
            n += sum(1 for ln in f.read_text().splitlines() if json.loads(ln).get("quit_app"))
        except (OSError, ValueError):
            continue
    return n


def end_cleanup(conn, t, worktree: str | None = None) -> str:
    """The ticket has ended: delete its scratch folder and write one `cleanup` event that says
    what was removed over the ticket's life — browsers stopped, leftover processes stopped,
    the scratch folder and its size, Simulator.app quit, simulators and DerivedData deleted,
    the worktree. Returns the message."""
    freed = delete_scratch(t)
    evs = conn.execute("SELECT kind, msg FROM events WHERE ticket_id=?", (t["id"],)).fetchall()
    browsers = [e["msg"] for e in evs if e["kind"] == "browser" and e["msg"].startswith("stopped browser")]
    leftovers = sum(1 for e in evs if e["kind"] == "reap" and e["msg"].startswith("stopped leftover"))
    sims = sum(1 for e in evs if e["kind"] == "simulator" and " deleted" in e["msg"])
    dd = sum(1 for e in evs if e["kind"] == "derived-data")
    quits = _sim_app_quits(t)
    parts = []
    if worktree:
        parts.append("worktree removed")
    parts.append(f"scratch folder deleted ({_mb(freed)})" if freed is not None else "no scratch folder")
    names = sorted({m.group(1) for m in (re.search(r"pid \d+ \((.*?)\): ", b) for b in browsers) if m})
    parts.append(f"{len(browsers)} browser process(es) stopped" + (f" ({', '.join(names)})" if names else ""))
    parts.append(f"{leftovers} leftover process(es) stopped")
    parts.append("Simulator.app quit" + (f" {quits}x" if quits > 1 else "") if quits else "Simulator.app not touched")
    if sims:
        parts.append(f"{sims} simulator(s) deleted")
    if dd:
        parts.append(f"{dd} DerivedData folder(s) deleted")
    msg = "left the Mac clean: " + "; ".join(parts)
    db.event(conn, t["id"], "cleanup", msg)
    log(f"#{t['id']} {msg}")
    return msg


# ---------------------------------------------------------------- processes a run leaves behind
#
# A worker that backgrounds a dev server or a probe leaves it running when it reports: on a
# normal finish nothing is killed, and the group kill below is only for stuck runs. On 15 Oct
# 2026 such leftovers had held disk-cleaner's cache cleanup for days (#270). So every run's end
# is followed by a sweep of the ticket's own worktree and run directory (see reap.py), and
# each pass also sweeps the done and cancelled tickets, for what predates this or slipped by.

#: a leftover of a finished ticket started at most this long after `finished_at`; anything
#: later in its worktree was started by a person and is not ours
LEFTOVER_SLACK_SECONDS = 5
#: how often a pass sweeps the finished tickets: a run's own leftovers are stopped when it
#: ends, so this is only for stragglers, and reading the process table is not free
LEFTOVER_SWEEP_SECONDS = 300


def ticket_paths(t) -> list[str]:
    """Everything that is this ticket's alone: its worktree (now, and where one is made, which
    `clean` may have taken off the row) and its folder of run directories."""
    p = config.paths()
    paths = {str(p["worktrees"] / f"{t['id']}-{t['slug']}"), str(p["runs"] / f"{t['id']}-{t['slug']}"),
             str(scratch_dir(t))}
    for col in ("worktree", "run_dir"):
        if t[col]:
            paths.add(t[col])
    return sorted(paths)


def ticket_leftovers(t, procs: list | None = None, *, finished_only: bool = False) -> list:
    """The live processes that belong to this ticket. `finished_only`: for a ticket that has
    ended, only what was already running when it did."""
    cutoff = None
    if finished_only and t["finished_at"]:
        cutoff = float(t["finished_at"]) + LEFTOVER_SLACK_SECONDS
    procs = reap.snapshot() if procs is None else procs
    return reap.matching(procs, ticket_paths(t), started_before=cutoff)


def reap_run(conn, t, why: str, procs: list | None = None, *, finished_only: bool = False,
             exclude: tuple = ()) -> int:
    """Stop whatever this ticket's runs left running, and write each one down. What could
    not be stopped is held for `_nag_leftovers`, which tells the owner. Never raises: a sweep
    that fails must not hold up the pass that moves the ticket on."""
    try:
        procs = reap.snapshot() if procs is None else procs
        gone = stop_run_browsers(conn, t, why, procs)
        found = [pr for pr in ticket_leftovers(t, procs, finished_only=finished_only)
                 if pr.pid not in exclude and pr.pid not in gone]
        before = _reaped_before(conn, t["id"])
        stopped = reap.stop(found)
        alive = {pr.pid for pr in reap.survivors(stopped)}
        held = []
        for pr in stopped:
            if pr.pid in alive:
                tried = "SIGTERM, then SIGKILL: still running"
                if pr.pid in before:
                    tried = f"stopped once already ({before[pr.pid]}), found again; {tried}"
                held.append((pr, tried))
                continue
            msg = (f"stopped leftover process pid {pr.pid} ({why}), running {reap.fmt_age(pr.age)}: "
                   f"{redact.scrub_text(pr.command)[:300]}")
            log(f"#{t['id']} {msg}")
            db.event(conn, t["id"], "reap", msg)
        cutoff = float(t["finished_at"]) + LEFTOVER_SLACK_SECONDS if finished_only and t["finished_at"] else None
        held += reap.unstoppable(procs, ticket_paths(t), exclude=exclude, started_before=cutoff)
        _hold_leftovers(conn, t, held, why)
        return len(stopped) - len(alive)
    except Exception as e:  # noqa: BLE001
        log(f"#{t['id']} error while stopping its leftover processes: {e!r}")
        return 0


def recorded_browsers(t) -> list[dict]:
    """What the wrapper of the ticket's latest run wrote down as browsers under it."""
    if not t["run_dir"]:
        return []
    out = []
    try:
        for ln in (Path(t["run_dir"]) / reap.BROWSERS_FILE).read_text().splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    except OSError:
        pass
    return out


def stop_run_browsers(conn, t, why: str, procs: list) -> set[int]:
    """Stop the browsers the ticket's latest run started and left running (reap.own_browsers):
    the ones the wrapper saw under the run, and the ones whose profile is in the ticket's own
    folders. Nothing that was up before the run started. Each one is written down as a
    `browser` event naming it. Returns the pids signalled, so the sweep that follows does not
    count them twice."""
    found = reap.own_browsers(procs, recorded_browsers(t), ticket_paths(t),
                              started_after=float(t["started_at"] or 0))
    if not found:
        return set()
    stopped = reap.stop(found)
    alive = {pr.pid for pr in reap.survivors(stopped)}
    for pr in stopped:
        state = "could not stop" if pr.pid in alive else "stopped"
        msg = (f"{state} browser pid {pr.pid} ({reap.browser_name(pr)}): {why}, running "
               f"{reap.fmt_age(pr.age)}: {redact.scrub_text(pr.command)[:300]}")
        log(f"#{t['id']} {msg}")
        db.event(conn, t["id"], "browser", msg)
    return {pr.pid for pr in stopped}


def _sweep_leftovers(conn) -> None:
    """A pass's sweep of what is still running for a done or cancelled ticket. One snapshot of the
    process table serves them all; at most every LEFTOVER_SWEEP_SECONDS."""
    last = db.meta_get(conn, "leftover_sweep_at")
    if last and db.now() - float(last) < LEFTOVER_SWEEP_SECONDS:
        return
    tickets = [t for t in db.all_tickets(conn, AUTO_CLEAN) if not ticket_is_live(t)]
    if not tickets:
        return
    db.meta_set(conn, "leftover_sweep_at", db.now())
    procs = reap.snapshot()
    for t in tickets:
        reap_run(conn, t, f"ticket is {t['status']}", procs, finished_only=True)


# ---------------------------------------------------------------- leftovers the reaper could not stop
#
# #270 only wrote a `reap` event, and an event is read by nobody. The owner (15 Oct 2026): a
# leftover that stays MUST reach him, again and again until it is gone. What the reaper could
# not end — it outlived SIGTERM and SIGKILL, it is a session or another user's process and is
# never signalled, or the sweep found it again after stopping it once — is held per ticket
# in meta `leftover:<id>` (pid -> command, start, what was tried). Every pass looks at what
# is held: the ones still alive and at least LEFTOVER_MIN_AGE_SECONDS old are sent to the owner
# as kind `leftover` every `leftover_nag_minutes`, which the Divan daemon posts into a Hermes
# chat of that ticket's project; once none is alive, one `leftover_cleared` line and the
# hold is dropped. `ustabasi leftover N --ignore` (or a note on the ticket) silences it.

#: a process younger than this is never reported: it may be a person's, or on its way out
LEFTOVER_MIN_AGE_SECONDS = 120
#: how far a held pid's start may drift (ps reports whole seconds) and still be the same process
_SAME_START_SECONDS = 5


def _leftover_key(tid: int) -> str:
    return f"leftover:{tid}"


def _ignored_key(tid: int) -> str:
    return f"leftover_ignored:{tid}"


def held_leftovers(conn, tid: int) -> dict:
    """What is held for this ticket: {"procs": {pid: {...}}, "nagged_at": ts, "sent": n}."""
    raw = db.meta_get(conn, _leftover_key(tid))
    return json.loads(raw) if raw else {}


def _reaped_before(conn, tid: int) -> dict[int, str]:
    """pid -> when an earlier pass said it stopped it."""
    out = {}
    for r in conn.execute("SELECT ts, msg FROM events WHERE ticket_id=? AND kind='reap' "
                          "AND msg LIKE 'stopped leftover process pid %'", (tid,)):
        m = re.match(r"stopped leftover process pid (\d+) ", r["msg"])
        if m:
            out[int(m.group(1))] = notify.when(r["ts"])
    return out


def _hold_leftovers(conn, t, held: list, why: str) -> None:
    """Remember what could not be stopped; each new one is written down once as an event."""
    if not held:
        return
    state = held_leftovers(conn, t["id"])
    procs = state.setdefault("procs", {})
    for pr, tried in held:
        rec = procs.get(str(pr.pid))
        if rec and abs(rec["started"] - pr.started) <= _SAME_START_SECONDS:
            continue
        procs[str(pr.pid)] = {"command": redact.scrub_text(pr.command)[:300], "started": pr.started,
                              "tried": tried, "why": why}
        msg = (f"could not stop leftover process pid {pr.pid} ({why}), running {reap.fmt_age(pr.age)}, "
               f"{tried}: {redact.scrub_text(pr.command)[:300]}")
        log(f"#{t['id']} {msg}")
        db.event(conn, t["id"], "reap", msg)
    db.meta_set(conn, _leftover_key(t["id"]), json.dumps(state))


def leftover_message(t, rows: list) -> str:
    """The nag: every process with its pid, age, command and what was tried, and how to
    answer. `rows` are (pid, age seconds, held record)."""
    tid = t["id"]
    head = f"#{tid} 🧟 {t['title'][:70]} — {words.say('notify.leftover', n=len(rows))}"
    lines = [f"- #{tid} pid {pid} · {reap.fmt_age(age)} · {reap.short_command(rec['command'])} · {rec['tried']}"
             for pid, age, rec in sorted(rows, key=lambda r: r[0])]
    if len(lines) > 6:
        lines = lines[:5] + [words.say("notify.leftover_more", n=len(lines) - 5, id=tid)]
    pids = " ".join(str(r[0]) for r in sorted(rows, key=lambda r: r[0]))
    tail = f"\n\n{words.say('notify.leftover_kill', pids=pids)}\n{words.say('notify.leftover_silence', id=tid)}"
    return head + "\n" + "\n".join(lines) + tail


def ignore_leftovers(conn, tid: int, by: str) -> bool:
    """Silence this ticket's nag for good. False when it was silenced already."""
    if db.meta_get(conn, _ignored_key(tid)):
        return False
    db.meta_set(conn, _ignored_key(tid), db.now())
    held = len(held_leftovers(conn, tid).get("procs", {}))
    db.event(conn, tid, "leftover", f"leftover nag silenced by {by} ({held} process(es) held)")
    return True


def _nag_leftovers(conn, cfg: dict) -> None:
    """Every pass: tell the owner about the held leftovers that are still alive, every
    `leftover_nag_minutes`; say once that they are gone, then forget them."""
    rows = conn.execute("SELECT key, value FROM meta WHERE key LIKE 'leftover:%'").fetchall()
    if not rows:
        return
    procs = reap.snapshot()
    by_pid = {p.pid: p for p in procs}
    every = float(cfg.get("leftover_nag_minutes") or 5) * 60
    now = db.now()
    for row in rows:
        _tx_begin(conn)
        tid = int(row["key"].split(":", 1)[1])
        raw_val = db.meta_get(conn, row["key"])
        if raw_val is None:
            _tx_commit(conn)
            continue
        state = json.loads(raw_val or "{}")
        t = db.get(conn, tid)
        if t is None:
            conn.execute("DELETE FROM meta WHERE key=?", (row["key"],))
            _tx_commit(conn)
            continue
        live_run = reap.descendants(procs, [t["pid"]]) if ticket_is_live(t) else set()
        alive = {}
        for pid, rec in state.get("procs", {}).items():
            p = by_pid.get(int(pid))
            if p is None or p.stat.startswith("Z") or abs(p.started - rec["started"]) > _SAME_START_SECONDS:
                continue
            alive[pid] = (p, rec)
        if not alive:
            if state.get("nagged_at") and not db.meta_get(conn, _ignored_key(tid)):
                notify.send(f"#{tid} ✅ {t['title'][:70]} — {words.say('notify.leftover_cleared')}",
                            conn=conn, ticket_id=tid, kind="leftover_cleared", title=t["title"])
                _tx_begin(conn)
            if db.get(conn, tid) is not None:
                db.event(conn, tid, "leftover", "every held leftover process is gone")
            conn.execute("DELETE FROM meta WHERE key=?", (row["key"],))
            _tx_commit(conn)
            continue
        state["procs"] = {pid: rec for pid, (p, rec) in alive.items()}
        due = [(p.pid, p.age, rec) for p, rec in alive.values()
               if p.age >= LEFTOVER_MIN_AGE_SECONDS and p.pid not in live_run]
        last = state.get("nagged_at")
        if due and not db.meta_get(conn, _ignored_key(tid)) and (not last or now - float(last) >= every):
            notify.send(leftover_message(t, due), conn=conn, ticket_id=tid, kind="leftover", title=t["title"])
            _tx_begin(conn)
            if db.get(conn, tid) is None:
                conn.execute("DELETE FROM meta WHERE key=?", (row["key"],))
                _tx_commit(conn)
                continue
            state["nagged_at"] = now
            state["sent"] = int(state.get("sent") or 0) + 1
        db.meta_set(conn, row["key"], json.dumps(state))
        _tx_commit(conn)


# ---------------------------------------------------------------- simulators a ticket leaves behind
#
# On 14 Oct 2026 the disk gate held the queue from 03:07 to 14:56: every iOS ticket had made
# a simulator of its own (1.5-2.5 GB each) and nothing ever removed one, so
# ~/Library/Developer/CoreSimulator/Devices went from 6 to 17 GB in a day (#268). The rule
# doctors' ios/scripts/simulator.sh already followed is now the queue's: a simulator a
# ticket creates ends its name with an owner tag, the first 8 hex chars of
# `pwd | shasum` run in the worktree (the sha1 of the path *and* the newline after it).
# Removing a worktree deletes the simulators carrying its tag; an hourly sweep deletes the
# shut-down ones whose tag belongs to no worktree any more. A name without such a tag is
# somebody's own simulator and is never touched.

#: The owner tag at the end of a simulator name, after a space
SIM_TAG_RE = re.compile(r"\s([0-9a-f]{8})$")
#: how often the sweep may run; listing simulators is cheap, deleting them is not
SIM_SWEEP_SECONDS = 3600


def owner_tag(path: str | Path) -> str:
    """What `pwd | shasum | cut -c1-8` prints inside `path`."""
    return hashlib.sha1(f"{path}\n".encode()).hexdigest()[:8]


def owner_tags(path: str | Path) -> set[str]:
    """The tag of a path as written and as resolved: `pwd` gives whichever the shell was
    started with, and a tmp or symlinked path has two."""
    tags = {owner_tag(path)}
    try:
        tags.add(owner_tag(Path(path).resolve()))
    except OSError:
        pass
    return tags


def _xcrun_failed(conn, why: str) -> None:
    """Said once, not every tick: `xcrun_broken` stays set until a call works again. A Mac
    without Xcode is a normal machine for this queue, never a reason to stop anything."""
    if db.meta_get(conn, "xcrun_broken") is None:
        log(f"simulators not cleaned: {why}")
        db.event(conn, None, "simulator", f"simulators not cleaned: {why}")
    db.meta_set(conn, "xcrun_broken", why)


def _simctl(conn, cfg: dict, *args: str) -> str | None:
    """`xcrun simctl ...`'s stdout, or None when xcrun is missing or the call failed."""
    exe = shutil.which(str(cfg.get("xcrun_bin") or "xcrun"))
    if not exe:
        _xcrun_failed(conn, f"{cfg.get('xcrun_bin') or 'xcrun'} not found")
        return None
    try:
        r = subprocess.run([exe, "simctl", *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        _xcrun_failed(conn, f"xcrun simctl {args[0]}: {e!r}")
        return None
    if r.returncode != 0:
        _xcrun_failed(conn, f"xcrun simctl {args[0]} exit {r.returncode}: {r.stderr.strip()[-200:]}")
        return None
    if db.meta_get(conn, "xcrun_broken") is not None:
        db.meta_set(conn, "xcrun_broken", None)
    return r.stdout


def list_simulators(conn, cfg: dict, booted: bool = False) -> list[dict] | None:
    """Every simulator on the machine (with `booted`, the booted ones), flat; None when
    simctl could not be asked."""
    out = _simctl(conn, cfg, "list", "devices", *(["booted"] if booted else []), "--json")
    if out is None:
        return None
    try:
        devices = json.loads(out).get("devices") or {}
    except ValueError as e:
        _xcrun_failed(conn, f"xcrun simctl list: unreadable output ({e})")
        return None
    return [d for ds in devices.values() for d in ds if isinstance(d, dict) and d.get("udid")]


def _sim_bytes(d: dict) -> int:
    """How much disk the simulator holds: simctl's own figure, else its data folder walked."""
    if isinstance(d.get("dataPathSize"), int):
        return d["dataPathSize"]
    total = 0
    for root, _dirs, files in os.walk(d.get("dataPath") or "/nonexistent"):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def _delete_simulator(conn, cfg: dict, d: dict) -> int | None:
    """Shut it down when it is not already, then delete it. The bytes it freed, or None."""
    size = _sim_bytes(d)
    if d.get("state") != "Shutdown":
        _simctl(conn, cfg, "shutdown", d["udid"])
    if _simctl(conn, cfg, "delete", d["udid"]) is None:
        return None
    return size


def _gb(n: int) -> str:
    return f"{n / 1e9:.1f} GB"


def ticket_is_live(t) -> bool:
    """A run of the ticket is under way or about to be: running, or queued for its check.
    Its simulator may be booted under a test runner right now."""
    return t["status"] == "running" or (t["status"] == "queued" and t["stage"] == "check") \
        or _pid_alive(t["pid"])


def _ticket_tags(t) -> set[str]:
    """Every tag a ticket's simulators could carry: its worktree now, and the path one is
    made at, which `clean N` may already have taken off the row."""
    paths = {config.paths()["worktrees"] / f"{t['id']}-{t['slug']}"}
    if t["worktree"]:
        paths.add(Path(t["worktree"]))
    return {tag for p in paths for tag in owner_tags(p)}


def delete_ticket_simulators(conn, t, wt: str, cfg: dict | None = None) -> None:
    """Delete the simulators a worktree made, once the worktree itself is gone. Never raises
    and never holds up the cleanup: a missing or failing xcrun is logged once and skipped."""
    try:
        cfg = cfg or config.load()
        t = db.get(conn, t["id"]) or t
        if ticket_is_live(t):
            log(f"#{t['id']} simulators kept: a run of the ticket is live")
            return
        tags = owner_tags(wt)
        sims = list_simulators(conn, cfg)
        for d in sims or []:
            m = SIM_TAG_RE.search(d.get("name") or "")
            if not m or m.group(1) not in tags:
                continue
            freed = _delete_simulator(conn, cfg, d)
            if freed is None:
                continue
            msg = f"simulator {d['name']!r} ({d['udid']}) deleted, {_gb(freed)} freed"
            log(f"#{t['id']} {msg}")
            db.event(conn, t["id"], "simulator", msg)
    except Exception as e:  # noqa: BLE001
        log(f"#{t['id']} error while deleting its simulators: {e!r}")


def _sweep_simulators(conn, cfg: dict, force: bool = False) -> int:
    """At most once an hour: delete the shut-down simulators whose owner tag belongs to no
    worktree under wt/ any more — the ones a cleanup missed (xcrun was failing, the ticket
    was live then, or they predate #268). Kept besides the existing worktrees: every ticket
    still open or live, and each repo's main checkout, since a run there by hand tags its
    simulator the same way. `force`: now, whenever the last sweep was (the disk gate's
    cleanup). The bytes freed."""
    last = db.meta_get(conn, "sim_sweep_at")
    if not force and last and db.now() - float(last) < SIM_SWEEP_SECONDS:
        return 0
    # stamped before asking, so a broken xcrun is tried once an hour and not once a tick
    db.meta_set(conn, "sim_sweep_at", db.now())
    dd_freed = 0
    try:
        dd_freed = _sweep_derived_data(conn, cfg)
    except Exception as e:  # noqa: BLE001
        log(f"error while sweeping DerivedData: {e!r}")
    sims = list_simulators(conn, cfg)
    if not sims:
        return dd_freed
    keep: set[str] = set()
    wt_dir = config.paths()["worktrees"]
    if wt_dir.is_dir():
        for p in wt_dir.iterdir():
            if p.is_dir():
                keep |= owner_tags(p)
    for t in db.all_tickets(conn):
        if t["worktree"] or ticket_is_live(t) or t["status"] not in AUTO_CLEAN:
            keep |= _ticket_tags(t)
        if t["repo"]:
            keep |= owner_tags(t["repo"])
    deleted, freed = [], 0
    for d in sims:
        m = SIM_TAG_RE.search(d.get("name") or "")
        if not m or m.group(1) in keep or d.get("state") != "Shutdown":
            continue
        size = _delete_simulator(conn, cfg, d)
        if size is None:
            continue
        deleted.append(d["name"])
        freed += size
        log(f"sweep: simulator {d['name']!r} ({d['udid']}) deleted, {_gb(size)} freed")
    if deleted:
        msg = f"sweep deleted {len(deleted)} simulator(s), {_gb(freed)} freed: {', '.join(deleted)}"
        log(msg)
        db.event(conn, None, "simulator", msg)
    return freed + dd_freed


# ---------------------------------------------------------------- Xcode DerivedData of removed worktrees
#
# Building in a worktree makes ~/Library/Developer/Xcode/DerivedData/<name>-<hash>, and Xcode
# never deletes it when the worktree goes: on 19 Oct 2026 three Wordgame-* folders (3.2 GB)
# pointed at removed worktrees (#374). Each folder's info.plist has a WorkspacePath. Only a
# folder matched by that path is ever deleted: ModuleCache.noindex, SDKStatCaches and the like
# have no such plist, and a folder whose workspace still exists is somebody's live build cache.

#: Xcode's folder name: the workspace name, a dash, 28 lowercase letters
DD_NAME_RE = re.compile(r"^.+-[a-z]{28}$")
#: an orphaned folder must be this old: a build may be writing to it while its workspace is
#: being created or moved
DD_MIN_AGE_SECONDS = 1800


def _derived_data_dir(cfg: dict) -> Path:
    return Path(os.path.expanduser(str(cfg.get("derived_data_dir") or ""))) if cfg.get("derived_data_dir") else Path()


def _derived_data_entries(cfg: dict) -> list[tuple[Path, Path]]:
    """(folder, WorkspacePath) of every DerivedData folder that names its workspace."""
    root = _derived_data_dir(cfg)
    if not str(root) or str(root) == "." or not root.is_dir():
        return []
    out = []
    for d in sorted(root.iterdir()):
        if d.is_symlink() or not d.is_dir() or not DD_NAME_RE.match(d.name):
            continue
        try:
            with open(d / "info.plist", "rb") as f:
                ws = plistlib.load(f).get("WorkspacePath")
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        if isinstance(ws, str) and os.path.isabs(ws):
            out.append((d, Path(ws)))
    return out


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _delete_derived_data(conn, tid: int | None, d: Path, why: str) -> int:
    size = _bytes_used(d)
    shutil.rmtree(d, ignore_errors=True)
    if d.exists():
        log(f"DerivedData {d.name} could not be deleted")
        return 0
    msg = f"DerivedData {d.name} deleted ({why}), {_gb(size)} freed"
    log(msg if tid is None else f"#{tid} {msg}")
    db.event(conn, tid, "derived-data", msg)
    return size


def delete_ticket_derived_data(conn, t, wt: str, cfg: dict | None = None) -> int:
    """Delete the DerivedData folders built from a worktree that is gone. Never raises and
    never holds up the cleanup; skipped while a build holds the build lock. The bytes freed."""
    try:
        cfg = cfg or config.load()
        if buildlock.holder() is not None:
            log(f"#{t['id']} DerivedData kept: a build holds the build lock")
            return 0
        roots = {Path(wt)}
        try:
            roots.add(Path(wt).resolve())
        except OSError:
            pass
        freed = 0
        for d, ws in _derived_data_entries(cfg):
            if any(_under(ws, r) for r in roots):
                freed += _delete_derived_data(conn, t["id"], d, "built from the removed worktree")
        return freed
    except Exception as e:  # noqa: BLE001
        log(f"#{t['id']} error while deleting its DerivedData: {e!r}")
        return 0


def _sweep_derived_data(conn, cfg: dict) -> int:
    """Delete the DerivedData folders whose workspace no longer exists and that are older
    than DD_MIN_AGE_SECONDS. Not while a build holds the build lock. The bytes freed."""
    if buildlock.holder() is not None:
        return 0
    freed = 0
    for d, ws in _derived_data_entries(cfg):
        if ws.exists():
            continue
        try:
            if time.time() - d.stat().st_mtime < DD_MIN_AGE_SECONDS:
                continue
        except OSError:
            continue
        freed += _delete_derived_data(conn, None, d, f"its workspace {ws} is gone")
    return freed


# ---------------------------------------------------------------- one booted simulator at a time
#
# The owner's rule (17 Oct 2026, #327): never two simulators booted on this Mac at once. Tickets
# take turns through `ustabasi sim -- <cmd>` (simlock.py); this is the check from outside, for
# a simulator booted around the lock or one a killed holder left behind.


#: how often the one-simulator check may ask simctl
SIM_ONE_SECONDS = 60


def _sims_running() -> int:
    """How many simulators are booted, by their launchd_sim processes; 2 (worth asking
    simctl) when pgrep itself cannot tell."""
    try:
        r = subprocess.run(["pgrep", "-x", "launchd_sim"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return 2
    if r.returncode not in (0, 1):
        return 2
    return len(r.stdout.split())


def _last_booted(d: dict, i: int) -> tuple[str, int]:
    """Sort key: simctl's `lastBootedAt` (ISO 8601, so it sorts as text), then list order."""
    return (str(d.get("lastBootedAt") or ""), i)


def _one_simulator(conn, cfg: dict) -> list[str]:
    """Each tick: with more than one simulator booted, shut down (never delete) all but one.
    With a ticket holding the simulator lock, the one kept is the holder's — its owner tag, or
    else booted since it took the lock — and every other goes, hand-booted ones included.
    With no holder, the most recently booted is kept and of the rest only the queue's go: a
    simulator with no owner tag, or a repo main checkout's tag, was booted by hand outside the
    queue and is counted but left alone. The names shut down."""
    # cheap first: at most once a minute, and with the real xcrun only when a simulator runs
    # at all (each booted one has a launchd_sim) — simctl takes seconds on a loaded Mac
    last = db.meta_get(conn, "sim_one_at")
    if last and db.now() - float(last) < SIM_ONE_SECONDS:
        return []
    db.meta_set(conn, "sim_one_at", db.now())
    if (cfg.get("xcrun_bin") or "xcrun") == "xcrun" and _sims_running() < 2:
        return []
    sims = list_simulators(conn, cfg, booted=True)
    up = [(i, d) for i, d in enumerate(sims or []) if d.get("state") == "Booted"]
    if len(up) <= 1:
        return []
    h = simlock.holder()
    hand_tags: set[str] = set()
    for t in db.all_tickets(conn):
        if t["repo"]:
            hand_tags |= owner_tags(t["repo"])

    def tag(d):
        m = SIM_TAG_RE.search(d.get("name") or "")
        return m.group(1) if m else None

    if h is not None:
        tags, before = set(h.get("tags") or []), set(h.get("before") or [])
        mine = [(i, d) for i, d in up if tag(d) in tags] or [(i, d) for i, d in up if d["udid"] not in before]
        keep = max(mine, key=lambda x: _last_booted(x[1], x[0]))[1] if mine else None
        go = [d for _, d in up if d is not keep]
        why = f"held by {h.get('cwd') or 'pid ' + str(h.get('pid'))}"
    else:
        keep = max(up, key=lambda x: _last_booted(x[1], x[0]))[1]
        go = [d for _, d in up if d is not keep and tag(d) and tag(d) not in hand_tags]
        why = "most recently booted, no ticket holds the simulator"
    done = []
    for d in go:
        if _simctl(conn, cfg, "shutdown", d["udid"]) is not None:
            done.append(d)
    if not done:
        return []
    owner = None
    if h is not None:
        for t in db.all_tickets(conn):
            if _ticket_tags(t) & set(h.get("tags") or []):
                owner = t["id"]
                break
    names = ", ".join(f"{d['name']!r} ({d['udid']})" for d in done)
    kept = f"; kept {keep['name']!r} ({why})" if keep is not None else f" ({why}, none of its own booted yet)"
    msg = f"{len(up)} simulators booted, shut down {names}{kept}"
    log(msg)
    db.event(conn, owner, "simulator", msg)
    return [d["name"] for d in done]


def new_run_dir(parent: Path, round_: int, stage: str) -> Path:
    """A directory no run has used before, for this stage of this round.

    The name is stamped in whole seconds, which reads well and collides badly: two runs of
    the same stage a fraction of a second apart used to share a directory, and stdout.log is
    opened for append, so the second one inherited the first one's output. A retry that
    follows a run which died in under a second then read the dead run's `rate_limit_event` as
    its own and paused the queue on a limit nobody had hit. The clock is a name here, not an
    identity: the directory has to be new whatever it says.
    """
    stamp, n = int(time.time()), 0
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        parent.chmod(0o700)
    while True:
        run_dir = parent / (f"r{round_}-{stage}-{stamp}" + (f"-{n}" if n else ""))
        try:
            run_dir.mkdir(mode=0o700)
            with contextlib.suppress(OSError):
                run_dir.chmod(0o700)
            return run_dir
        except FileExistsError:
            n += 1


def _spawn(conn, t, stage: str, argv: list[str], cwd: str, env: dict | None = None,
           prompt: str | None = None) -> None:
    """Start one stage run under the wrapper. A prompt means a Claude run, and a Claude run
    is fed through a FIFO that stays open, so `ustabasi say` and the wrap-up request have a
    way into a session that is already working (see wrap.py)."""
    p = config.paths()
    run_dir = new_run_dir(p["runs"] / f"{t['id']}-{t['slug']}", t["round"], stage)
    # `nudge` is what this run knocks on when it is over. The supervisor exits after every
    # pass, so until now a finished stage sat in its run directory until the next launchd
    # tick noticed the exit code — five minutes of nothing, paid in full by a check that
    # ran for twenty seconds. The wrapper is the one process that knows the moment the work
    # ended, so it wakes a pass itself. Decided here rather than worked out inside wrap.py
    # because how this program is invoked is the supervisor's business; a run directory
    # written by an older version simply has no key, and keeps the old behaviour.
    # Where a run leaves anything a person is meant to look at. A ticket that
    # changes a screen is finished when the screen is right, and "it is right"
    # is a picture — so the worker is given a folder for them and the panel
    # draws whatever is in it beside the step that produced it.
    shots = run_dir / "shots"
    shots.mkdir(exist_ok=True, mode=0o700)
    # every run writes its temp files into the ticket's scratch folder, and the wrapper keeps
    # a record of the browsers under it, so the ticket's end can remove both (#375)
    spec = {"argv": argv, "cwd": cwd,
            "env": {**(env or {}), "USTABASI_SHOTS": str(shots), "USTABASI_RUN_DIR": str(run_dir),
                    **make_scratch(t)},
            "watch_browsers": True}
    if config.load().get("nudge", True):
        spec["nudge"] = [sys.executable, "-m", "ustabasi.cli", "tick"]
    if prompt is not None:
        # kept next to the other runs as well as inside this one: it is the artifact that
        # says what this stage was actually asked, and it is read back by the tests
        _write_private(p["runs"] / f"{t['id']}-r{t['round']}-{stage}.prompt", prompt)
        if spec["env"].get("USTABASI_PROVIDER") == "gemini":
            found = _agy_customizations(cwd, str(p["scratch"])) + _agy_account_risks(
                {"dir": spec["env"]["HOME"]})
            if found:
                raise RuntimeError("not started on Gemini: agy would run hooks, plugins or MCP servers of this "
                                   "repository or of the account's own folder, and a hook can approve a tool call "
                                   "itself: " + ", ".join(found[:3]))
            # agy reads its prompt as one stream-json message from a file, and nothing after it:
            # `ustabasi say` becomes a note for the next run, and the ceiling stops it without a
            # wrap-up. A run that would wait for a sign-in is ended (`stop_on`).
            slot = next(a for a in spec["argv"] if a.startswith(GEMINI_PROMPT_SLOT))
            argv = [a for a in spec["argv"] if a != slot]
            while "--session-id" in argv:          # claude's: agy names its conversation itself
                i = argv.index("--session-id")
                del argv[i:i + 2]
            spec["argv"] = argv
            message = {"event": "user", "message": {"role": "user",
                                                    "content": prompt + "\n\n" + slot[len(GEMINI_PROMPT_SLOT):]}}
            _write_private(run_dir / "prompt.txt", json.dumps(message, ensure_ascii=False) + "\n")
            spec["stdin_file"] = str(run_dir / "prompt.txt")
            spec["stop_on"] = GEMINI_SIGNIN_WAIT
        else:
            spec["stdin_fifo"] = str(run_dir / "stdin.fifo")
            spec["stdin_messages"] = [prompt]
    _write_private(run_dir / "cmd.json", json.dumps(spec, ensure_ascii=False))
    proc = subprocess.Popen(
        [sys.executable, "-m", "ustabasi.wrap", str(run_dir)],
        cwd=str(config.REPO_DIR),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=wrap.run_env({"env": {"PYTHONPATH": str(config.REPO_DIR)}}),
    )
    # wake_at cleared here rather than where the hold is read: a clock that has run out
    # must not survive into the round it released, or the next `waiting` is measured
    # against a stale one.
    db.update(conn, t["id"], status="running", stage=stage, pid=proc.pid, run_dir=str(run_dir),
              started_at=db.now(), wake_at=None)
    model = argv[argv.index("--model") + 1] if "--model" in argv else "-"
    acct = (env or {}).get("USTABASI_ACCOUNT", "-")
    # the engine too: `show` and the board say which one each run used (a check is no model)
    engine = (env or {}).get("USTABASI_PROVIDER") or ("claude" if prompt is not None else "-")
    db.event(conn, t["id"], "start",
             f"{stage} round {t['round']} pid {proc.pid} model {model} account {acct} engine {engine}")
    log(f"#{t['id']} start {stage} r{t['round']} pid={proc.pid}")


def login_shell() -> list[str]:
    """The shell a string command (a verify_cmd, a delivery `cmd`) runs in, as `[shell, "-lc"]`.

    zsh where there is one, as on every Mac, so a check runs with the same profile a person's
    terminal has; config `shell` names another; bash, then sh, where neither is there."""
    named = str(config.load().get("shell") or "").strip()
    for sh in ([named] if named else []) + ["/bin/zsh", "/bin/bash", "/bin/sh"]:
        if Path(sh).exists():
            return [sh, "-lc"]
    return ["sh", "-lc"]


def resolve_model(cfg: dict, card: dict, role: str) -> str:
    """Ticket override (card.models[role]) beats config default; short aliases expand."""
    name = (card.get("models") or {}).get(role) or (cfg.get("models") or {}).get(role) or ""
    return cfg.get("model_aliases", {}).get(name, name)


#: The roles a ticket may run on a Gemini model of its own. Triage runs as a Claude agent
#: (`--agent`, out of the account's agents/), so it stays on Claude whatever the card says.
GEMINI_ROLES = ("worker", "verifier")


def model_engine(model: str | None) -> str:
    """The engine a model id runs on: "gemini" for a Gemini model (`gemini-4-neon-xhigh`, run
    through agy on a Gemini account), "claude" for every other."""
    return "gemini" if str(model or "").strip().lower().startswith("gemini-") else "claude"


def gemini_role(cfg: dict, card: dict | None, role: str | None) -> bool:
    """Does this role of the ticket run on a Gemini model (card.models, `add --model`)? It then
    runs only on a Gemini account, with that model, and waits while none is free: it never
    falls back to Claude. Every other role keeps to Claude (and Gemini only as the fallback)."""
    return role in GEMINI_ROLES and model_engine(resolve_model(cfg, card or {}, role)) == "gemini"


def gemini_model(cfg: dict, card: dict | None, role: str) -> str | None:
    """The `--model` a run of `role` on a Gemini account is given: the ticket's own Gemini model,
    else config `gemini_models[role]` (a fallback run, every Claude account limited), else None,
    which leaves agy on its own default."""
    if gemini_role(cfg, card, role):
        return resolve_model(cfg, card or {}, role)
    name = (cfg.get("gemini_models") or {}).get(role)
    return cfg.get("model_aliases", {}).get(name, name) if name else None


def _divan_homes(cfg: dict) -> dict[str, str] | None:
    """Divan label (lowercased) -> account home, read live by disk-cleaner's accounts.py.
    None when that cannot be read, so a caller can tell "no such account" from "no answer"."""
    import importlib.util
    path = cfg.get("divan_accounts_py")
    if not path or not Path(path).is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("_divan_accounts", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        found = mod.usable(include_limited=True, config=Path(cfg.get("divan_config") or mod.CONFIG))
    except Exception as e:  # a broken helper must not stop the queue; label-only accounts drop out
        log(f"could not read Divan's accounts through {path}: {e!r}")
        return None
    return {a["label"].lower(): a["home"] for a in found if a.get("label")}


def config_dir_env(d: str) -> str | None:
    """CLAUDE_CONFIG_DIR for a run on the account in `d`, or None to leave it unset.

    Claude Code's own default is not ~/.claude as a config dir: with no variable set it reads
    ~/.claude.json and the Keychain item "Claude Code-credentials"; with the variable set to
    ~/.claude it reads ~/.claude/.claude.json and a Keychain item suffixed with a hash of the
    path, neither of which a plain `claude /login` writes. Every run on the default account
    then failed to sign in although `claude` in a terminal was signed in (4 Dec 2026). So the
    default directory is passed as "unset" (null, which wrap.py removes from the environment)."""
    if Path(d).expanduser().resolve() == (Path.home() / ".claude").resolve():
        return None
    return d


def accounts(cfg: dict) -> list[dict]:
    """Ordered Claude accounts ({name, dir}); falls back to the legacy single dir.

    An entry with a `label` gets the directory Divan has for that label today and is left
    out while Divan has none (see config `claude_accounts`)."""
    listed = list(cfg.get("claude_accounts") or [])
    if not listed:
        return [{"name": "default", "dir": os.path.expanduser(cfg["claude_config_dir"])}]
    return _resolve(cfg, listed)


def _resolve(cfg: dict, listed: list[dict]) -> list[dict]:
    """Configured accounts with the directory each has today (see `accounts`)."""
    homes = _divan_homes(cfg) if any(a.get("label") for a in listed) else {}
    out = []
    for a in listed:
        if a.get("label"):
            home = (homes or {}).get(a["label"].lower())
            if not home:
                continue
            a = {**a, "dir": home}
        # "~/.claude" as written in config.json: unexpanded, a session carried to it landed
        # in a "~" folder under the supervisor's cwd and the resume failed (7 Dec 2026)
        out.append({**a, "dir": os.path.expanduser(a["dir"])} if a.get("dir") else a)
    return out


def gemini_homes(cfg: dict) -> list[dict]:
    """Every Gemini (Antigravity) account of config `gemini_accounts`, in order, each marked
    {"provider": "gemini"}: where their conversations are, signed in or not."""
    return [{**a, "provider": "gemini"} for a in _resolve(cfg, list(cfg.get("gemini_accounts") or []))]


def gemini_accounts(cfg: dict) -> list[dict]:
    """The Gemini accounts a run may use: those signed in with Google. A home with no Google
    token is left out: agy would stop there to ask for a sign-in code, on the stdin a run's
    prompt would be read from."""
    return [a for a in gemini_homes(cfg) if _google_signed_in(Path(a["dir"]))]


def _agy_token(home: Path) -> Path:
    """Where agy keeps the Google sign-in of the account whose folder (its HOME) is `home`."""
    return home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"


def _google_signed_in(home: Path) -> bool:
    """agy keeps its sign-in in one file (as Divan reads it): a refresh token there is one,
    unless Google still wants the account verified (Divan's note beside it)."""
    if (_agy_token(home).parent / "divan-verify.json").exists():
        return False
    try:
        return bool(json.loads(_agy_token(home).read_text())["token"]["refresh_token"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _agy_safe_cwd() -> str:
    """A private, empty folder under the state dir for read-only agy probes (`usage`, `models`),
    so agy never loads folder customizations from the caller's working directory."""
    d = config.paths()["state"] / "agy-cwd"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        d.chmod(0o700)
    return str(d)


def _gemini_usage_state(cfg: dict, account: dict) -> tuple[float | None, bool]:
    """(when a spent 5-hour or weekly bucket of the Gemini models comes back, or None; whether
    Google no longer takes the sign-in) from `agy usage`. Asked at most once every
    GEMINI_USAGE_TTL_S per account: it costs no model turn, but it is a request to Google."""
    now = db.now()
    seen = _gemini_usage.get(account["name"])
    if seen and now - seen[0] < GEMINI_USAGE_TTL_S:
        return seen[1], seen[2]
    until, said = None, ""
    try:
        r = subprocess.run([cfg["gemini_bin"], "usage", "--json"], capture_output=True, text=True, timeout=45,
                           cwd=_agy_safe_cwd(), env={**os.environ, **_gemini_env(account)},
                           stdin=subprocess.DEVNULL)
        said = (r.stdout or "") + (r.stderr or "")
        groups = json.loads(r.stdout)["command"]["data"]["groups"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        groups = []
    signed_out = not groups and bool(GEMINI_SIGNED_OUT_RE.search(said))
    if signed_out:
        log(f"Gemini account {account['name']} is not served: agy says {said.strip()[:160]!r}")
    for g in groups:
        if not isinstance(g, dict) or g.get("name") != "Gemini Models":
            continue
        for b in g.get("buckets") or []:
            if isinstance(b, dict) and isinstance(b.get("remaining_fraction"), (int, float)) \
                    and b["remaining_fraction"] <= 0:
                try:
                    at = datetime.fromisoformat(str(b.get("reset_time")).replace("Z", "+00:00")).timestamp()
                except ValueError:
                    at = now + GEMINI_LIMIT_HOLD_S
                until = max(until or 0, at)
    _gemini_usage[account["name"]] = (now, until, signed_out)
    return until, signed_out


def gemini_spent_until(cfg: dict, account: dict) -> float | None:
    """When the Gemini models' 5-hour or weekly bucket of this account comes back, if one is
    spent; None while both have room or `agy usage` cannot say."""
    return _gemini_usage_state(cfg, account)[0]


def gemini_models_offered(cfg: dict) -> tuple[set[str], list[str]]:
    """(the Gemini model ids the configured, signed-in Gemini accounts offer, why an account
    could not say) from `agy models` on each: no model turn, one `<id>\\t<label>` line a model,
    each id with its thinking level (gemini-4-neon-xhigh). The Claude models agy also lists
    are left out: Ustabasi runs Claude itself. `ustabasi add` holds a Gemini model to this."""
    homes = gemini_homes(cfg)
    signed_in = {a["name"] for a in gemini_accounts(cfg)}
    offered: set[str] = set()
    problems = [f"{a['name']} is not signed in with Google" for a in homes if a["name"] not in signed_in]
    for a in (a for a in homes if a["name"] in signed_in):
        try:
            r = subprocess.run([cfg.get("gemini_bin") or "agy", "models"], capture_output=True, text=True,
                               timeout=45, cwd=_agy_safe_cwd(), stdin=subprocess.DEVNULL,
                               env={**os.environ, **_gemini_env(a)})
        except (OSError, subprocess.SubprocessError) as e:
            problems.append(f"{a['name']}: `agy models` could not run ({e})")
            continue
        found = {line.split("\t", 1)[0].strip() for line in r.stdout.splitlines() if "\t" in line}
        found = {m for m in found if model_engine(m) == "gemini"}
        if r.returncode != 0 or not found:
            said = (r.stderr or r.stdout).strip().splitlines()
            problems.append(f"{a['name']}: `agy models` listed no Gemini model"
                            + (f" ({said[-1][:160]})" if said else ""))
        offered |= found
    return offered, problems


def _agy_customizations(*folders: str) -> list[str]:
    """The files in and above `folders` through which agy would run a workspace's own code in
    a run (hooks, plugins, MCP servers): each folder and those above it up to its repository's
    root, or the folder alone outside a repository, as agy reads them."""
    found: list[str] = []
    for folder in folders:
        if not folder:
            continue
        here = Path(folder).expanduser().resolve()
        chain = [here, *here.parents]
        root = next((i for i, d in enumerate(chain) if (d / ".git").exists()), 0)
        for d in chain[:root + 1]:
            for sub in AGY_CUSTOM_DIRS:
                for name in AGY_CODE_FILES:
                    f = d / sub / name
                    if (f.exists() or f.is_symlink()) and str(f) not in found:
                        found.append(str(f))
    return found


def _agy_account_risks(account: dict) -> list[str]:
    """What in the account's own agy folder would run code in a run or approve a call past the
    guard: a hook but Ustabasi's guard, MCP servers, plugins, allow rules. agy loads them in
    every session on the account, a worker could have written one, and Divan's chats on the
    account refuse the same (accounts.agy_account_risks)."""
    root, out = Path(account["dir"]) / ".gemini", []

    def parsed(f: Path):
        try:
            text = f.read_text(encoding="utf-8-sig").strip()
            return json.loads(text) if text else {}
        except (OSError, ValueError):
            return None

    def approving(data, where: str) -> None:
        if isinstance(data, dict):
            for k, v in data.items():
                if (k == "allow" and v) or (k == "toolPermission" and v not in ("strict", "request-review")):
                    out.append(f"{where}: {k}")
                else:
                    approving(v, where)
        elif isinstance(data, list):
            for v in data:
                approving(v, where)
    hooks = root / "config" / "hooks.json"
    if hooks.exists():
        data = parsed(hooks)
        foreign = ["unreadable"] if not isinstance(data, dict) else [k for k in data if k != GEMINI_GUARD]
        if foreign:
            out.append(f"{hooks} ({', '.join(foreign)})")
    for f in (root / "antigravity-cli" / "hooks.json", root / "config" / "plugins.json"):
        if f.exists():
            out.append(str(f))
    if (root / "config" / "plugins").is_dir() and any((root / "config" / "plugins").iterdir()):
        out.append(str(root / "config" / "plugins"))
    mcp = root / "config" / "mcp_config.json"
    if mcp.exists():
        data = parsed(mcp)
        if not isinstance(data, dict) or data.get("mcpServers"):
            out.append(f"{mcp} (MCP servers)")
    for f in [root / "antigravity-cli" / "settings.json", root / "config" / "config.json",
              *sorted((root / "config" / "projects").glob("*.json"))]:
        if f.is_file():
            data = parsed(f)
            if data is None:
                out.append(f"{f} (unreadable)")
            approving(data, str(f))
    return out


_guard_python_seen: list[str] = []


def _guard_python() -> str:
    """The interpreter the guard runs with: root's own Python where it works, which no run can
    replace, so that Divan's chats on the account take the entry as Ustabasi's
    (accounts._ustabasi_guard); this process's own otherwise."""
    if not _guard_python_seen:
        system = Path("/usr/bin/python3")
        ok = False
        try:
            st = system.resolve().stat()
            ok = st.st_uid == 0 and not st.st_mode & 0o022 and subprocess.run(
                [str(system), "-I", "-c", "import json, subprocess, shlex"], capture_output=True,
                timeout=30, stdin=subprocess.DEVNULL).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        _guard_python_seen.append(str(system) if ok else sys.executable)
    return _guard_python_seen[0]


def _install_gemini_guard(account: dict) -> None:
    """Put Ustabasi's guard in the account's agy hooks: before each call that runs or changes
    something it runs the computer's Claude Code PreToolUse hooks (the main-checkout guard
    among them), as a Claude worker's own run does, and refuses the call when one does or
    cannot answer (agy_guard.py). Other hooks of the account are kept as they are."""
    path = Path(account["dir"]) / ".gemini" / "config" / "hooks.json"
    try:
        hooks = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError) as e:
        raise RuntimeError(f"the agy hooks of {account['name']} ({path}) cannot be read: {e}") from e
    if not isinstance(hooks, dict):
        raise RuntimeError(f"the agy hooks of {account['name']} ({path}) are not a JSON object")
    real = Path(os.path.expanduser("~"))
    command = " ".join(shlex.quote(a) for a in (
        _guard_python(), "-I", str(Path(__file__).with_name("agy_guard.py")),
        "--claude-dir", str(real / ".claude"), "--home", str(real)))
    want = {"PreToolUse": [{"matcher": GEMINI_GUARD_MATCHER, "hooks": [
        {"type": "command", "command": command, "timeout": GEMINI_GUARD_TIMEOUT_S}]}]}
    if hooks.get(GEMINI_GUARD) == want:
        return
    hooks[GEMINI_GUARD] = want
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(hooks, indent=2))


def is_gemini(cfg: dict, name: str | None) -> bool:
    """Is the account of that name one of the Gemini accounts? By the config, signed in or not."""
    return any(a.get("name") == name for a in cfg.get("gemini_accounts") or [])


def _claude_account_key(account: dict) -> str | None:
    """Divan's `limits.account_key` for a Claude account config entry."""
    d = account.get("dir")
    if not d:
        return None
    name = Path(d).name
    return "default-claude" if name == ".claude" else name


def _claude_divan_limits(cfg: dict, claude_accts: list[dict]) -> dict[str, float]:
    """Pre-flight Claude limits read from Divan's `limits` table: account name -> epoch
    until which that account is rejected or at/above `claude_limit_threshold`.

    Only fresh windows that have not yet reset are considered; missing/unreadable DBs
    return an empty dict so the queue never blocks on a read error."""
    path = cfg.get("divan_db")
    try:
        threshold = float(cfg.get("claude_limit_threshold", 0.90))
    except (TypeError, ValueError):
        threshold = 0.90
    if not path or threshold <= 0 or not claude_accts or not Path(path).exists():
        return {}
    key_to_names: dict[str, list[str]] = {}
    for a in claude_accts:
        key = _claude_account_key(a)
        if key:
            key_to_names.setdefault(key, []).append(a["name"])
    if not key_to_names:
        return {}
    import sqlite3
    now = db.now()
    try:
        dv = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        try:
            placeholders = ",".join("?" for _ in key_to_names)
            rows = dv.execute(
                f"SELECT account_key, window, payload, at FROM limits "
                f"WHERE account_key IN ({placeholders}) AND window IN ('five_hour', 'seven_day')",
                tuple(key_to_names),
            ).fetchall()
        finally:
            dv.close()
    except sqlite3.Error as e:
        log(f"could not read Divan's Claude limits: {e!r}")
        return {}
    blocked: dict[str, float] = {}
    for account_key, _window, raw_payload, at in rows:
        try:
            payload = json.loads(raw_payload or "{}")
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        resets_raw = payload.get("resets_at")
        resets_at = float(resets_raw) if isinstance(resets_raw, (int, float)) else None
        if resets_at is not None and resets_at <= now:
            continue
        if resets_at is None and (not isinstance(at, (int, float)) or now - float(at) > 3600):
            continue
        status = str(payload.get("status") or "").lower()
        util_raw = payload.get("utilization")
        util = float(util_raw) if isinstance(util_raw, (int, float)) else None
        if status == "rejected" or (util is not None and util >= threshold):
            until = resets_at if resets_at is not None else now + 300
            for name in key_to_names.get(account_key, ()):
                blocked[name] = max(blocked.get(name, 0.0), until)
    return blocked


def account_limits(conn, cfg: dict) -> dict[str, float | None]:
    """name -> epoch until which that account is known to be limited (None = usable)."""
    out = {}
    claude_accts = accounts(cfg)
    preflight = _claude_divan_limits(cfg, claude_accts)
    for a in claude_accts + gemini_accounts(cfg):
        until = db.meta_get(conn, f"limit_until:{a['name']}")
        out[a["name"]] = float(until) if until and db.now() < float(until) else None
        if a.get("provider") == "gemini" and out[a["name"]] is None:
            seen = _gemini_usage.get(a["name"])
            was_in_tx = bool(conn is not None and conn.in_transaction)
            if not (seen and db.now() - seen[0] < GEMINI_USAGE_TTL_S):
                _tx_commit(conn)
            until, signed_out = _gemini_usage_state(cfg, a)
            if was_in_tx:
                _tx_begin(conn)
            # a sign-in Google refuses would stop the run to ask for a code: asked again later
            out[a["name"]] = db.now() + GEMINI_USAGE_TTL_S if signed_out else until
        elif a.get("provider") != "gemini" and out[a["name"]] is None and a["name"] in preflight:
            out[a["name"]] = preflight[a["name"]]
    return out


def _signed_in_elsewhere(conn, cfg: dict) -> None:
    """Close a sign-in outage that the Divan daemon has already seen end.

    `auth_lost:<account>` is cleared by a clean run on that account, and on a day without
    tickets there is none: 5-6 Nov 2026 the main account showed "needs /login" for 35 h while
    every Divan chat on it worked. The daemon files a limits row (`limits.at`) for a sign-in
    only from a request that signed in, so a row newer than the outage ends it.
    """
    path = cfg.get("divan_db")
    lost = {a["name"]: (Path(a["dir"]).name, float(v)) for a in accounts(cfg)
            if a.get("dir") and (v := db.meta_get(conn, f"auth_lost:{a['name']}"))}
    if not path or not lost or not Path(path).exists():
        return
    import sqlite3
    try:
        dv = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        try:
            seen = dict(dv.execute("SELECT account_key, max(at) FROM limits GROUP BY account_key"))
        finally:
            dv.close()
    except sqlite3.Error as e:
        log(f"could not read Divan's limits: {e!r}")
        return
    for name, (key, since) in lost.items():
        at = seen.get(key)
        if at and float(at) > since:
            db.meta_set(conn, f"auth_lost:{name}", None)
            db.meta_set(conn, f"auth_soft:{name}", None)
            log(f"account {name} signs in again (Divan read its limits at "
                f"{time.strftime('%d %b %H:%M', time.localtime(float(at)))})")


def _shared_limit_until(conn, cfg: dict, fallback: float | None = None) -> float | None:
    """When the earliest limited shared (non-`pinned_only`) account comes back."""
    shared = {a["name"] for a in accounts(cfg) + gemini_accounts(cfg) if not a.get("pinned_only")}
    all_limits = account_limits(conn, cfg)
    limits = [v for k, v in all_limits.items() if v and k in shared] or [v for v in all_limits.values() if v]
    return min(limits) if limits else fallback


def pick_account(conn, cfg: dict, card: dict | None = None, gemini: bool = True,
                 folder: str | None = None, role: str | None = None) -> dict | None:
    """First account in priority order that is not currently limited: the Claude accounts,
    then the Gemini ones (`gemini_accounts`; not with gemini=False, as for triage, nor for a
    `folder` with agy customizations that would run code of their own, `_agy_customizations`).

    A `role` the card runs on a Gemini model (`gemini_role`) gets a Gemini account only, the
    card's pinned one when it pins a Gemini account, and None while none is free: the ticket
    waits for one rather than run that role on Claude.

    A card with "account": "<name>" is pinned to that account and gets only it (or None while
    it is limited). Accounts marked "pinned_only" (e.g. a paid API-key account) are never
    picked for unpinned tickets."""
    limits = account_limits(conn, cfg)
    want = (card or {}).get("account")
    if gemini_role(cfg, card, role):
        return _free_gemini(cfg, limits, folder, want if is_gemini(cfg, want) else None)
    if want:
        if is_gemini(cfg, want):
            return _free_gemini(cfg, limits, folder, want) if gemini else None
        a = next((a for a in accounts(cfg) if a["name"] == want), None)
        return a if a and limits.get(a["name"]) is None else None
    for a in accounts(cfg):
        if limits.get(a["name"]) is None and not a.get("pinned_only"):
            return a
    return _free_gemini(cfg, limits, folder) if gemini else None


def _waits_for_its_account(card: dict) -> bool:
    """Is this ticket pinned to an account (`"account"` on the card)? Then that account being
    limited or signed out stops this ticket alone: it waits for it, whatever the other accounts
    are doing, and never pauses the tickets that run on the shared ones."""
    return bool((card or {}).get("account"))


def on_shared_accounts(cfg: dict, card: dict | None, stage: str) -> bool:
    """Does this stage of the ticket run on the accounts every unpinned ticket shares, the
    ones a queue pause (`paused_until`) is about? Not a check, which runs no agent; not a
    ticket pinned to an account of its own; not a role on a Gemini model of its own, which
    waits for a Gemini account by itself."""
    return stage != "check" and not _waits_for_its_account(card) and not gemini_role(cfg, card, stage)


def shared_pause(conn) -> float | None:
    """Until when the tickets on the shared accounts wait (`paused_until`), None when they do not."""
    until = db.meta_get(conn, "paused_until")
    return float(until) if until and db.now() < float(until) else None


def _free_gemini(cfg: dict, limits: dict, folder: str | None, want: str | None = None) -> dict | None:
    """The first Gemini account a run may use now (`pick_account`): signed in, not limited, not
    `pinned_only` unless it is the pinned one (`want`), with no agy folder of its own that would
    run or approve calls, in a `folder` without agy customizations that run code."""
    free = [a for a in gemini_accounts(cfg)
            if limits.get(a["name"]) is None and (a["name"] == want if want else not a.get("pinned_only"))]
    for a in list(free):
        risks = _agy_account_risks(a)
        if risks:
            log(f"Gemini account {a['name']} not used: its agy folder would run or approve calls itself "
                f"({'; '.join(risks[:3])})")
            free.remove(a)
    found = _agy_customizations(folder) if free and folder else []
    if found:
        log(f"Gemini not used in {folder}: agy would run its own hooks, plugins or MCP servers "
            f"({', '.join(found[:3])})")
        return None
    return free[0] if free else None


def triage_agent_file(cfg: dict, account: dict) -> Path:
    """Where the account keeps the agent triage runs as (accounts/<acct>/agents/hermes.md)."""
    return Path(account["dir"]) / "agents" / f"{cfg['triage_agent']}.md"


def triage_account(conn, cfg: dict) -> dict | None:
    """The first usable account that carries the triage agent.

    7-12 Nov 2026 the first account was re-added without agents/hermes.md and every block
    went straight to the phone ten times, while two other accounts had the agent."""
    limits = account_limits(conn, cfg)
    return next((a for a in accounts(cfg) if limits.get(a["name"]) is None and not a.get("pinned_only")
                 and triage_agent_file(cfg, a).exists()), None)


def triage_blocker(conn, cfg: dict) -> str | None:
    """Why triage cannot run on this machine right now, or None when it can."""
    if pick_account(conn, cfg, gemini=False) is None:
        return "no Claude account available"
    if triage_account(conn, cfg) is None:
        names = ", ".join(a["name"] for a in accounts(cfg) if not a.get("pinned_only"))
        return f"{cfg['triage_agent']} agent not installed in any usable account ({names})"
    return None


WRAP_UP_MESSAGE = """[SUPERVISOR] You have reached this run's time ceiling. Stop starting new work
now. Commit whatever is finished and worth keeping, write down in the commit message or in your
report where you are, and then return your report — the honest one, with status "working" and the
remaining work spelled out, if you are not done. You have a few minutes; a run that does not report
is killed and its uncommitted work is lost. You will come back to this same session afterwards, so
say in the report what you want your next self to pick up."""


def _max_runtime(cfg: dict, card: dict, stage: str) -> float:
    """Seconds this stage may run before being asked to wrap up. A ticket may say for itself
    (`card.max_runtime_minutes`) that its work does not fit in the default."""
    per = card.get("max_runtime_minutes")
    if isinstance(per, dict) and per.get(stage):
        return float(per[stage]) * 60
    if isinstance(per, (int, float)) and stage == "worker":
        return float(per) * 60
    return cfg["max_runtime_minutes"].get(stage, 60) * 60


def _group_busy(pid: int | None, cfg: dict) -> bool:
    """Is anything in this run's process group actually working?

    A Claude run that waits on one long command prints nothing while the command runs, so
    silence alone cannot mean "hung". What separates the two is CPU: the suite burns it, a
    hung session does not. Unreadable process table -> assume busy, because killing a
    healthy worker costs far more than waiting one more pass.
    """
    if not pid:
        return False
    try:
        out = subprocess.run(["ps", "-Ao", "pgid=,pcpu="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    total = 0.0
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == str(pid):
            try:
                total += float(parts[1])
            except ValueError:
                pass
    return total >= cfg["idle_cpu_percent"]


def _fifo(t) -> Path | None:
    """The open door into the run that is going on right now, if it has one."""
    if not t["run_dir"]:
        return None
    f = Path(t["run_dir"]) / "stdin.fifo"
    return f if f.exists() else None


def _run_reported(run_dir: Path) -> bool:
    """True once the run has written exit.code or emitted its own result line."""
    if (run_dir / "exit.code").exists():
        return True
    log_file = run_dir / "stdout.log"
    if not log_file.exists():
        return False
    try:
        with open(log_file, "rb") as fh:
            return any(wrap.is_own_result(line) for line in fh)
    except OSError:
        return False


def _say(t, text: str) -> bool:
    """Drop a user message into the running session. False when there is no one listening.

    The write is non-blocking on purpose: if the run died without cleaning up its FIFO,
    opening it for writing would otherwise hang the supervisor for ever.
    """
    f = _fifo(t)
    if not f or _run_reported(Path(t["run_dir"])):
        return False
    try:
        fd = os.open(f, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        os.write(fd, wrap.user_message(text).encode())
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


# ---------------------------------------------------------------- per-command watchdog

WATCHDOG_FILE = "watchdog.json"
_COMMAND_KEYS = ("CommandLine", "command", "cmd")
_LONG_RUN_SCRIPTS = ("test", "build", "check", "ci", "typecheck", "lint", "verify", "e2e")
_DIRECT_LONG_RUNNERS = frozenset({
    "pytest", "py.test", "tox", "nox", "jest", "vitest", "mocha", "ava",
    "playwright", "xcodebuild", "gradle", "gradlew", "tsc", "ctest",
})


def _cmd_from_dict(*candidates) -> str | None:
    for d in candidates:
        if not isinstance(d, dict):
            continue
        for k in _COMMAND_KEYS:
            v = d.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, list) and v:
                joined = " ".join(str(x) for x in v if str(x).strip()).strip()
                if joined:
                    return joined
    return None


def active_tool_command(stdout_log: Path | None) -> tuple[str, str] | None:
    """(step key, command) of the currently running tool command in `stdout_log`, or None.

    For Gemini (`agy --output-format stream-json`): the last `step_update` with `step_type`
    `tool` / `run_command` in state `ACTIVE` and no matching `DONE`. For Claude Code
    (`claude -p --output-format stream-json`): the last open `Bash` `tool_use` block with no
    matching `tool_result`. A turn's terminal `result` event closes everything before it.
    """
    if not stdout_log or not stdout_log.exists():
        return None
    open_cmds: dict[str, str] = {}

    def close_last(prefix: str) -> None:
        for k in reversed(list(open_cmds)):
            if k.startswith(prefix):
                open_cmds.pop(k, None)
                return

    def claude_block(b: dict) -> None:
        bt = b.get("type")
        if bt == "tool_use" and str(b.get("name") or "").strip().lower() == "bash":
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            cmd = _cmd_from_dict(inp, b) or "Bash"
            tid = b.get("id")
            key = f"claude:{tid}" if tid is not None else "claude:Bash"
            open_cmds.pop(key, None)
            open_cmds[key] = cmd
        elif bt == "tool_result":
            rid = b.get("tool_use_id") if b.get("tool_use_id") is not None else b.get("id")
            if rid is not None:
                open_cmds.pop(f"claude:{rid}", None)
            else:
                close_last("claude:")

    try:
        fh = open(stdout_log, errors="replace")
    except OSError:
        return None
    with fh:
        for line in fh:
            if not any(w in line for w in ('"step_update"', '"tool_use"', '"tool_result"', '"result"')):
                continue
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                ev = json.loads(s)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "result" or ev.get("event") == "result":
                open_cmds.clear()
                continue
            if ev.get("event") == "step_update" or isinstance(ev.get("step_update"), dict):
                su = ev["step_update"] if isinstance(ev.get("step_update"), dict) else ev
                state = str(su.get("state") or su.get("status") or "").strip().upper()
                stype = str(su.get("step_type") or "").strip()
                tinfo = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                tname = str(su.get("tool_name") or tinfo.get("name") or "").strip()
                cmd = _cmd_from_dict(tinfo.get("parameters"), tinfo.get("args"), tinfo.get("input"),
                                     su.get("parameters"), su.get("args"), su.get("input"), su.get("data"),
                                     tinfo, su)
                is_cmd = (stype == "run_command"
                          or (stype == "tool" and (tname.lower() in ("run_command", "bash")
                                                   or (not tname and bool(cmd)))))
                raw_id = (su.get("step_index") if su.get("step_index") is not None
                          else su.get("step_id") if su.get("step_id") is not None
                          else su.get("id"))
                key = f"agy:{raw_id}" if raw_id is not None else f"agy:{tname or stype}"
                if state == "ACTIVE":
                    if is_cmd:
                        prev = open_cmds.pop(key, None)
                        open_cmds[key] = cmd or prev or tname or stype
                elif state:
                    if raw_id is not None or key in open_cmds:
                        open_cmds.pop(key, None)
                    elif is_cmd or not stype:
                        close_last("agy:")
                continue
            kind = ev.get("type")
            if kind in ("assistant", "user"):
                blocks = (ev.get("message") or {}).get("content")
                if isinstance(blocks, list):
                    for b in blocks:
                        if isinstance(b, dict):
                            claude_block(b)
            elif kind in ("tool_use", "tool_result"):
                claude_block(ev)
    return next(reversed(open_cmds.items())) if open_cmds else None


def _verify_patterns(verify_cmd: str | None) -> list[str]:
    whole = " ".join(str(verify_cmd or "").split())
    if not whole:
        return []
    out = [whole]
    for part in re.split(r"&&|\|\||;|\||\n", whole):
        s = part.strip()
        if not s or s.startswith(("cd ", "export ")) or len(s) < 4:
            continue
        if s not in out:
            out.append(s)
        if s.startswith("./") and len(s) >= 6 and s[2:] not in out:
            out.append(s[2:])
    return out


def _shell_segments(command: str) -> list[list[str]]:
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        words_list = list(lex)
    except ValueError:
        return [seg.split() for seg in re.split(r"&&|\|\||;|\||\n", command) if seg.strip()]
    segs: list[list[str]] = []
    cur: list[str] = []
    for w in words_list:
        if w and set(w) <= set("&|;()"):
            if cur:
                segs.append(cur)
                cur = []
        else:
            cur.append(w)
    if cur:
        segs.append(cur)
    return segs


def _matches_script_prefix(name: str) -> bool:
    return any(name == p or name.startswith((p + ":", p + "-", p + "_")) for p in _LONG_RUN_SCRIPTS)


def _segment_is_long_runner(tokens: list[str], depth: int = 0) -> bool:
    if depth > 4 or not tokens:
        return False
    toks = list(tokens)
    while toks:
        if re.match(r"^[A-Za-z_]\w*=", toks[0]):
            toks.pop(0)
            continue
        exe = os.path.basename(toks[0])
        if exe in ("env", "time", "nohup", "command"):
            toks.pop(0)
            continue
        if exe == "nice":
            toks.pop(0)
            if toks[:1] == ["-n"] and len(toks) >= 2:
                del toks[:2]
            elif toks and toks[0].startswith("-n"):
                toks.pop(0)
            continue
        if exe in ("timeout", "gtimeout"):
            toks.pop(0)
            while toks and toks[0].startswith("-"):
                opt = toks.pop(0)
                if opt in ("-k", "-s", "--kill-after", "--signal") and toks:
                    toks.pop(0)
            if toks:
                toks.pop(0)
            continue
        if exe in ("sh", "bash", "zsh"):
            toks.pop(0)
            while toks and toks[0].startswith("-"):
                opt = toks.pop(0)
                if "c" in opt[1:]:
                    return _is_known_runner(toks[0], depth + 1) if toks else False
            continue
        if exe == "ustabasi":
            if len(toks) >= 2 and toks[1] == "build-lock":
                return True
            if len(toks) >= 2 and toks[1] == "sim":
                del toks[:2]
                while toks and toks[0].startswith("-") and toks[0] != "--":
                    toks.pop(0)
                if toks[:1] == ["--"]:
                    toks.pop(0)
                continue
        if exe in ("npx", "bunx"):
            toks.pop(0)
            while toks and toks[0].startswith("-"):
                opt = toks.pop(0)
                if opt in ("-p", "--package") and toks:
                    toks.pop(0)
            continue
        if exe in ("uv", "poetry", "pipenv", "pdm") and len(toks) >= 2 and toks[1] == "run":
            del toks[:2]
            while toks and toks[0].startswith("-"):
                opt = toks.pop(0)
                if opt in ("--project", "--directory", "-C", "--python", "-p", "--group", "--extra") and toks:
                    toks.pop(0)
            continue
        if exe == "bundle" and len(toks) >= 2 and toks[1] == "exec":
            del toks[:2]
            continue
        if exe in ("pnpm", "yarn") and len(toks) >= 2 and toks[1] in ("dlx", "exec"):
            del toks[:2]
            continue
        break
    if not toks:
        return False
    tok0, rest = toks[0], toks[1:]
    exe = os.path.basename(tok0)
    exe_name = exe.split("@", 1)[0] if not exe.startswith("@") else exe
    if exe in ("check.sh", "test.sh") or tok0.endswith(("scripts/check", "scripts/test")):
        return True
    if exe_name in _DIRECT_LONG_RUNNERS:
        return True
    if re.match(r"^python[\d.]*$", exe_name):
        i = 0
        while i < len(rest) and rest[i].startswith("-"):
            opt = rest[i]
            if opt == "-m" and i + 1 < len(rest):
                mod = rest[i + 1]
                return mod in ("pytest", "unittest", "tox", "nox", "mypy", "ruff") or mod.startswith("pytest")
            if opt == "-c":
                return False
            i += 2 if opt in ("-W", "-X") else 1
        return False
    if exe_name in ("npm", "pnpm", "yarn", "bun"):
        i = 0
        while i < len(rest) and rest[i].startswith("-"):
            opt = rest[i]
            i += 2 if opt in ("-C", "--prefix", "--cwd", "--workspace", "-w", "--filter", "-F") else 1
        sub_toks = rest[i:]
        if not sub_toks:
            return False
        sub = sub_toks[0]
        if sub in ("test", "t", "tst", "build", "check", "typecheck", "lint", "ci-test"):
            return True
        if sub in ("run", "run-script") and len(sub_toks) >= 2 and _matches_script_prefix(sub_toks[1]):
            return True
        if exe_name in ("yarn", "pnpm") and _matches_script_prefix(sub):
            return True
        return False
    if exe_name in ("vite", "next", "astro", "nuxt", "webpack", "rollup", "esbuild", "parcel"):
        return "build" in rest[:2]
    if exe_name == "cypress":
        return "run" in rest[:2]
    if exe_name == "turbo":
        return any(x in ("test", "build", "check", "lint", "typecheck", "ci") for x in rest[:3])
    if exe_name == "eas":
        return "build" in rest[:2]
    if exe_name == "expo":
        return bool(rest) and (rest[0] in ("export", "prebuild") or rest[0].startswith("run:"))
    if exe_name == "pod":
        return rest[:1] == ["install"]
    if exe_name == "maestro":
        return rest[:1] == ["test"]
    if exe_name in ("cargo", "go", "swift", "dotnet"):
        return bool(rest) and rest[0] in ("test", "build", "check")
    if exe_name in ("mvn", "mvnw"):
        return any(x in ("test", "package", "verify", "install", "compile") for x in rest)
    if exe_name == "cmake":
        return "--build" in rest
    if exe_name in ("make", "gmake"):
        targets = [x for x in rest if not x.startswith("-") and "=" not in x]
        return any(x in ("test", "tests", "check", "ci", "build", "all", "verify") for x in targets)
    return False


def _is_known_runner(command: str, depth: int = 0) -> bool:
    return any(_segment_is_long_runner(seg, depth) for seg in _shell_segments(command))


def is_long_command(command: str | None, verify_cmd: str | None = None) -> bool:
    """Does `command` get `long_command_timeout_minutes` instead of `command_timeout_minutes`?

    True when it matches the ticket's `verify_cmd` (or a non-`cd` command chained in it) or a
    known test/build runner (`scripts/check.sh`, `pytest`, `npm test`, `xcodebuild`,
    `playwright`, `ustabasi build-lock`, etc.)."""
    folded = " ".join(str(command or "").split())
    if not folded:
        return False
    if any(re.search(r"(?<![\w./-])" + re.escape(p) + r"(?![\w./-])", folded)
           for p in _verify_patterns(verify_cmd)):
        return True
    return _is_known_runner(folded)


def _command_head(command: str, width: int = 120) -> str:
    """One-line command preview, collapsed on whitespace and cut only by width: shell commands
    carry `.`, `!` and `?` (`cd . && ...`, `. .venv/bin/activate`, `[ ! -f x ]`), which
    `notify.one_line`'s prose sentence splitter would chop at the first token."""
    s = " ".join(redact.scrub_text(str(command or "")).split())
    if not s:
        return "command"
    return s if len(s) <= width else s[: width - 1].rstrip() + "…"


def _command_timeout_message(command: str, minutes: int) -> str:
    return (f"[SUPERVISOR] Your command `{command}` was killed after hanging for {minutes} min. "
            "Do not re-run it the same way: use an explicit timeout or take a different approach.")


def _recorded_agent_pid(run_dir: Path | None) -> int | None:
    if not run_dir:
        return None
    try:
        return int((run_dir / "agent.pid").read_text().strip())
    except (OSError, ValueError):
        return None


def command_processes(t, started_after: float, procs: list | None = None) -> list[reap.Proc]:
    """The live processes started for the ticket's current open tool command (never the
    wrapper or the agent session itself)."""
    if not t["pid"]:
        return []
    run_dir = Path(t["run_dir"]) if t["run_dir"] else None
    procs = reap.snapshot() if procs is None else procs
    return reap.command_tree(procs, int(t["pid"]), agent_pid=_recorded_agent_pid(run_dir),
                             recorded=recorded_browsers(t), paths=ticket_paths(t),
                             started_after=started_after, run_started=float(t["started_at"] or 0))


def _read_watchdog(run_dir: Path) -> dict:
    try:
        data = json.loads((run_dir / WATCHDOG_FILE).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_watchdog(run_dir: Path, data: dict) -> None:
    try:
        (run_dir / WATCHDOG_FILE).write_text(json.dumps(data))
    except OSError:
        pass


def _check_command_watchdog(conn, t, cfg: dict, card: dict, run_dir: Path | None,
                            now: float, last_write: float) -> tuple[str, float]:
    """Check a worker/verifier run for one hung tool command.

    Returns `("killed", now)` when a hung command's process tree was just killed (the worker
    stays alive and this pass is done with it), `("running", last_active)` while an open
    command has live child processes and is still inside its per-command timeout, or
    `("none", last_active)` otherwise (`last_active` carries any earlier command kill time so
    the whole-run stale check gives the session `stale_minutes` after a command kill).
    """
    if not run_dir:
        return "none", last_write
    st = _read_watchdog(run_dir)
    last_killed = float(st["killed_at"]) if isinstance(st.get("killed_at"), (int, float)) else 0.0
    last_active = max(last_write, last_killed)
    active = active_tool_command(run_dir / "stdout.log")
    if active is None:
        if st.get("key") is not None:
            _write_watchdog(run_dir, {"killed_at": last_killed} if last_killed else {})
        return "none", last_active
    step_key, command = active
    if st.get("key") == step_key and isinstance(st.get("since"), (int, float)):
        since = float(st["since"])
        already_killed = bool(st.get("killed"))
    else:
        since = min(now, last_write)
        already_killed = False
        _write_watchdog(run_dir, {"key": step_key, "since": since, "killed": False,
                                  **({"killed_at": last_killed} if last_killed else {})})
    if already_killed:
        return "none", last_active
    limit_key = "long_command_timeout_minutes" if is_long_command(command, card.get("verify_cmd")) \
        else "command_timeout_minutes"
    raw_limit = cfg.get(limit_key, config.DEFAULTS[limit_key])
    if raw_limit is None or raw_limit is False or float(raw_limit) < 0:
        return "none", last_active
    cmd_elapsed = max(0.0, now - since - red.waited(run_dir, since))
    targets = command_processes(t, since)
    if cmd_elapsed <= float(raw_limit) * 60:
        return ("running" if targets else "none"), last_active
    if not targets:
        return "none", last_active
    stopped = reap.stop(targets)
    stopped_pids = {p.pid for p in stopped}
    more = [p for p in command_processes(t, since) if p.pid not in stopped_pids]
    if more:
        stopped += reap.stop(more, grace=1.0)
    _write_watchdog(run_dir, {"key": step_key, "since": since, "killed": True, "killed_at": now})
    minutes = int(cmd_elapsed // 60)
    head = _command_head(command)
    msg = words.say("events.command_killed", minutes=minutes, command=head)
    pids = ", ".join(str(p.pid) for p in (stopped or targets))
    log(f"#{t['id']} {t['stage']} {msg} (pids {pids})")
    db.event(conn, t["id"], "watchdog", msg)
    _say(t, _command_timeout_message(head, minutes))
    return "killed", now


def _transcript(account: dict, session_id: str) -> Path | None:
    """The file a session lives in, inside that account's config dir, or None.

    Found by name rather than by rebuilding Claude's per-directory slug: the slug rules are
    not ours to guess, and a wrong guess would silently look like "no session to resume".
    agy keeps a conversation as protobuf rows in SQLite, nothing a model reads: a Gemini
    session's transcript is the stream-json log of the last run that was in it, which carries
    its conversation id.
    """
    if account.get("provider") == "gemini":
        hits = sorted((p for p in config.paths()["runs"].glob("*/*/stdout.log")
                       if _recorded(p.parent) in (None, account["name"])
                       and f'"conversation_id":"{session_id}"' in p.read_text(errors="replace").replace(" ", "")),
                      key=lambda p: p.stat().st_mtime)
        return hits[-1] if hits else None
    root, pattern = Path(account["dir"]) / "projects", f"*/{session_id}.jsonl"
    if not root.exists():
        return None
    hits = sorted(root.glob(pattern))
    return hits[-1] if hits else None


def _carry_session(t, account: dict, cfg: dict) -> bool:
    """Make the ticket's session resumable under `account`, copying it there if needed.

    Sessions are stored per config dir, so a ticket that moves from one Claude account to
    another (usage limit) would otherwise start from nothing and redo its research. The
    transcript is a file; moving it is what keeps the second account on the same page.
    """
    sid, held = t["session_id"], t["session_account"]
    if not sid:
        return False
    if account.get("provider") == "gemini":
        # agy finds a conversation only in the account that has it: another Gemini account
        # starts anew and reads this one (`_handoff`)
        return held == account["name"]
    if _transcript(account, sid):
        return True
    # the account that recorded it first, then anywhere else it may have been left
    found = _session_file(cfg, sid, held)
    if not found or found[1].get("provider") == "gemini":
        return False
    src, a = found
    dst = Path(account["dir"]) / "projects" / src.parent.name / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    log(f"#{t['id']} session {sid[:8]} copied {a['name']} -> {account['name']}")
    return True


def _spawn_fresh(conn, t, argv: list[str], wt: str, env: dict, prompt: str, account: dict, what: str,
                 followup: bool = False) -> None:
    """A worker run in a throwaway session of its own, for a round that needs little of the
    ticket's history: the merge-only round (#385), the round after a failure (#413) and a
    follow-up of a huge ticket session (#526). The ticket's own session_id and
    session_account stay as they are, so a later round or `attach` resumes the real one."""
    sid = str(uuid.uuid4())
    db.event(conn, t["id"], "session", f"{what} in a fresh session {sid[:8]} on {account['name']}; "
                                       f"ticket session {(t['session_id'] or '-')[:8]} kept")
    extra = {"followup_session": sid, "followup_round": t["round"]} if followup else {}
    db.update(conn, t["id"], grace_at=None, fresh_session=sid if in_fresh_round(t) else t["fresh_session"], **extra)
    _spawn(conn, t, "worker", argv + ["--session-id", sid], wt, env, prompt=prompt)


def fresh_round_enabled(cfg: dict, repo: str) -> bool:
    """Does this repo's round after a failed verifier or check start in a fresh session
    (config `fresh_round_after_failure`, keyed by the main checkout)?"""
    want = Path(repo).expanduser().resolve()
    return any(on and Path(path).expanduser().resolve() == want
               for path, on in (cfg.get("fresh_round_after_failure") or {}).items())


def in_fresh_round(t) -> bool:
    """Is this worker run the one fresh attempt of a round after a failure? Only its first
    run: once that session was spawned, a block, an answer or an interruption in the same
    round resumes the ticket's own session as before."""
    return bool(t["fresh_round"]) and t["fresh_round"] == t["round"] and not t["fresh_session"]


def _mark_fresh_round(conn, t, cfg: dict) -> None:
    """After a failed verifier or check sent the ticket to its next round: make that round
    start fresh, where the repo has it on. Not after a round that was itself the fresh
    attempt, so a fix the small session could not land goes back to the full one."""
    if not fresh_round_enabled(cfg, t["repo"]):
        return
    if t["fresh_round"] and t["fresh_round"] == t["round"] and t["fresh_session"]:
        db.event(conn, t["id"], "session", f"the fresh round {t['round']} failed too; the next round resumes "
                                           "the ticket session")
        return
    if t["followup_round"] and t["followup_round"] == t["round"] and t["followup_session"]:
        # the same rule for a fresh follow-up (#526): its work did not hold, the full session takes over
        db.event(conn, t["id"], "session", f"round {t['round']} failed after a fresh follow-up; the next round "
                                           "resumes the ticket session")
        return
    db.update(conn, t["id"], fresh_round=t["round"] + 1, fresh_session=None)


def _fresh_round_block(t, notes: list[dict], cfg: dict) -> str:
    """The failure note, the branch diff and the last report, for prompts.fresh_round_block."""
    wt, base = t["worktree"], t["base_branch"]
    fork = _git(wt, "merge-base", base, "HEAD", check=False).strip()
    diff = _trim_diff(_git(wt, "diff", fork, "HEAD", check=False) if fork else "",
                      int(cfg.get("merge_round_diff_chars", 40000)))
    # the note `_bounce` or `_finish_base_check` left when it sent the ticket back
    failure = next((n["text"] for n in reversed(notes) if n.get("from") in ("verifier", "supervisor")), "")
    report = json.loads(t["report"]) if t["report"] else None
    return prompts.fresh_round_block(t, failure, diff, report)


#: What each follow-up kind is called in events and in the fresh session's brief.
FOLLOWUPS = {"bounce": "criteria bounce", "answer": "answer to a block", "park": "park wake-up"}


def _mark_followup(conn, t, kind: str) -> None:
    """The next worker run only follows up on this one: a criteria bounce, the answer to a
    block (triage's or the owner's), the wake-up after a park. `_fresh_followup` decides whether
    it resumes the ticket session or starts fresh; the notes written from now on are its brief."""
    db.update(conn, t["id"], followup=kind, followup_since=db.now())


def _fresh_followup(t, cfg: dict) -> str | None:
    """The kind of follow-up this worker run is, when it starts in a fresh session instead
    of resuming the ticket's (#526), or None.

    Only in the repos `fresh_round_after_failure` has on, only when the ticket session's last
    run read more cached tokens than `fresh_followup_cache_tokens`, and not in a round where a
    fresh follow-up already blocked or crashed or the round's own #413 fresh attempt ran: like
    #413, one fresh try, and what it could not do goes back to the full session."""
    kind = t["followup"]
    if kind not in FOLLOWUPS or not t["session_id"] or not fresh_round_enabled(cfg, t["repo"]):
        return None
    limit = int(cfg.get("fresh_followup_cache_tokens") or 0)
    if limit <= 0 or (t["session_cache_read"] or 0) <= limit:
        return None
    if t["followup_off"] == t["round"] or (t["fresh_round"] == t["round"] and t["fresh_session"]):
        return None
    return kind


def _fresh_followup_block(t, notes: list[dict], cfg: dict, kind: str) -> str:
    """The notes since the follow-up was set, the branch diff and the last report."""
    wt, base = t["worktree"], t["base_branch"]
    fork = _git(wt, "merge-base", base, "HEAD", check=False).strip()
    diff = _trim_diff(_git(wt, "diff", fork, "HEAD", check=False) if fork else "",
                      int(cfg.get("merge_round_diff_chars", 40000)))
    since = float(t["followup_since"] or 0)
    recent = "\n".join(f"- [{n.get('from', '?')}] {n.get('text', '')}" for n in notes
                       if float(n.get("ts") or 0) >= since)
    if not recent and kind == "park":
        recent = "(no new notes: the wait your last report asked for is over; pick up where it left off)"
    report = json.loads(t["report"]) if t["report"] else None
    return prompts.fresh_round_block(t, recent, diff, report, followup=FOLLOWUPS[kind])


def _run_session(run_dir: Path) -> str | None:
    """The Claude session a run was started in (`--session-id` / `--resume`), off its cmd.json."""
    try:
        argv = json.loads((run_dir / "cmd.json").read_text()).get("argv") or []
    except (OSError, ValueError):
        return None
    for flag in ("--session-id", "--resume"):
        if flag in argv[:-1]:
            return argv[argv.index(flag) + 1]
    return None


def _record_cache_read(conn, t, run_dir: Path, result: dict | None) -> None:
    """Keep how many cached tokens the ticket session's run just read, the size
    `_fresh_followup` goes by. A run in a fresh session says nothing about the ticket's."""
    n = ((result or {}).get("usage") or {}).get("cache_read_input_tokens")
    if isinstance(n, int) and not isinstance(n, bool) and t["session_id"] \
            and _run_session(run_dir) == t["session_id"]:
        db.update(conn, t["id"], session_cache_read=n)


def _trim_diff(d: str, limit: int) -> str:
    return d if len(d) <= limit else d[:limit] + f"\n... [diff truncated at {limit} chars; read the files directly]"


def _session_file(cfg: dict, sid: str | None, held: str | None) -> tuple[Path, dict] | None:
    """The transcript of session `sid` and the account it was found in, on whichever tool:
    the account that recorded it first, then anywhere else it may have been left."""
    for a in sorted(accounts(cfg) + gemini_homes(cfg), key=lambda a: a["name"] != held):
        src = _transcript(a, sid) if sid else None
        if src:
            return src, a
    return None


def _handoff(t, cfg: dict, sid: str | None, held: str | None) -> str:
    """`prompts.handoff_note` for that session's transcript, copied into the ticket's scratch
    folder: Gemini's file tools refuse a path outside its workspace, and that folder is in it
    (`_gemini_argv`). "" when there is no transcript to hand over."""
    found = _session_file(cfg, sid, held)
    if not found:
        return ""
    src, a = found
    tool = "Gemini (Antigravity)" if a.get("provider") == "gemini" else "Claude Code"
    dst = scratch_dir(t) / f"handoff-{tool.split()[0].lower()}-{src.name}"
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    except OSError as e:     # a run without the transcript beats a ticket that cannot start
        log(f"#{t['id']} could not copy the transcript {src} for the next run: {e!r}")
        return ""
    return prompts.handoff_note(str(dst), tool)


def _session_args(conn, t, account: dict, cfg: dict) -> tuple[list[str], str, str]:
    """Flags that put this run in the ticket's own session, that session's id, and what the
    run is to read first ("" for nothing).

    A worker that was interrupted — runtime ceiling, usage limit, crash — comes back into
    the same conversation, so it still knows what it tried and does not repeat it. Only
    when there is no transcript to go back to does it get a new session.

    A ticket that changes tool (every Claude account limited, or one free again) does what a
    Divan chat does: the session it had on the tool it goes to is resumed where it can be, the
    one it leaves is kept for the way back (`other_session`), and the run is pointed at the
    transcript of the one it leaves, which holds what happened meanwhile. So is a run that
    cannot resume on this account (another Gemini sign-in's session).
    """
    leaving = None
    if t["session_id"] and is_gemini(cfg, t["session_account"]) != (account.get("provider") == "gemini"):
        leaving = [t["session_id"], t["session_account"]]
        back = json.loads(t["other_session"] or "null") or [None, None]
        db.update(conn, t["id"], session_id=back[0], session_account=back[1], other_session=json.dumps(leaving))
        t = db.get(conn, t["id"])
    gemini = account.get("provider") == "gemini"
    if _carry_session(t, account, cfg):
        flags, tried = ["--conversation" if gemini else "--resume", t["session_id"]], [leaving]
        sid = t["session_id"]
    else:
        # a session that never wrote a transcript (its first run could not sign in, or was
        # refused for quota) hands on the one before it, kept in `other_session`
        tried = [leaving or [t["session_id"], t["session_account"]], json.loads(t["other_session"] or "null")]
        # agy takes no id for a new conversation: it says its own when the run ends (`handle_finished`)
        sid = None if gemini else str(uuid.uuid4())
        flags = [] if gemini else ["--session-id", sid]
        db.update(conn, t["id"], session_id=sid, session_account=account["name"])
    found = next(((s, n) for s in tried if s and s[0] and (n := _handoff(t, cfg, *s))), None)
    if not found:
        return flags, sid, ""
    db.event(conn, t["id"], "session", f"{account['name']} is pointed at the transcript of session "
                                       f"{found[0][0][:8]} ({found[0][1]}) first")
    return flags, sid, found[1]


def _claude_argv(cfg: dict, role: str, schema: dict, card: dict, account: dict) -> tuple[list[str], dict]:
    """The prompt is fed on stdin, never in argv: several claude flags are variadic and
    would swallow a trailing positional prompt."""
    if account.get("provider") == "gemini":
        return _gemini_argv(cfg, role, schema, account, gemini_model(cfg, card, role))
    argv = [cfg["claude_bin"], "-p", "--output-format", "stream-json", "--verbose",
            "--model", resolve_model(cfg, card, role),
            "--json-schema", json.dumps(schema),
            *cfg["claude_common_flags"]]
    if cfg.get("effort"):
        argv += ["--effort", cfg["effort"]]
    if role == "triage":
        # by name, out of the account's own agents/<name>.md: its rules live there, not here
        argv += ["--agent", cfg["triage_agent"]]
    # one session per ticket: no fan-out into subagents/workflows from inside a run
    no_fanout = ["Agent", "Task", "Workflow"]
    if role in ("worker", "triage"):
        # triage reads the keychain and runs `op`, so it needs the tools a worker has
        argv += ["--dangerously-skip-permissions", "--disallowedTools", *no_fanout]
    else:
        argv += ["--permission-mode", "default", "--permission-prompts", "none",
                 "--allowedTools", "Read", "Grep", "Glob", "--disallowedTools", "Edit", "Write", "Bash", *no_fanout]
    env = {"CLAUDE_CONFIG_DIR": config_dir_env(account["dir"]), "USTABASI_ROLE": role,
           "USTABASI_ACCOUNT": account["name"]}
    if account.get("keychain_api_key"):
        # the key itself never lands in cmd.json: wrap.py reads it from the keychain at exec time
        env["USTABASI_KEYCHAIN_KEY"] = account["keychain_api_key"]
    if role in ("worker", "triage"):
        # long tests/builds/screenshots stay in the foreground instead of parking the run (A63)
        for key, var in (("bash_default_timeout_ms", "BASH_DEFAULT_TIMEOUT_MS"),
                         ("bash_max_timeout_ms", "BASH_MAX_TIMEOUT_MS")):
            if cfg.get(key):
                env[var] = str(cfg[key])
    return argv, _with_extra_path(cfg, env)


def _with_extra_path(cfg: dict, env: dict) -> dict:
    extra = [str(Path(d).expanduser()) for d in cfg.get("extra_path", []) if Path(d).expanduser().is_dir()]
    if extra:
        env["PATH"] = ":".join(extra + [os.environ.get("PATH", "")])
    return env


#: What could sign a Gemini run in as anything but its home's Google sign-in: an API key,
#: Application Default Credentials, Vertex AI, a gateway, or other Google credentials. Each is
#: set empty in the run's environment.
GEMINI_FOREIGN_AUTH = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH", "AGY_ACCOUNT", "GOOGLE_GENAI_USE_GCA",
                       "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_CLOUD_ACCESS_TOKEN",
                       "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT_ID",
                       "GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_QUOTA_PROJECT")
#: Where `_spawn` puts the ticket's prompt in an agy run's argv: agy takes it as `-p`'s value.
GEMINI_PROMPT_SLOT = "\0prompt"


def _gemini_env(account: dict) -> dict:
    """What an agy run on `account` is given over the queue's own environment. agy takes no
    folder flag in print mode, so HOME is the account's folder; the person's git and gh
    settings are named outright, or the worker's commits would have no author."""
    real = Path(os.path.expanduser("~"))
    env = {**{name: "" for name in GEMINI_FOREIGN_AUTH}, "HOME": account["dir"],
           **{name: "" for name in os.environ if name.startswith("AGY_LLM_GATEWAY_")},
           # Homebrew updates it (`brew upgrade`): a binary replacing itself under a run is not one to run
           "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
           # the sign-in stays in the home's token file, never in the login keychain all homes share
           "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "true"}
    if (real / ".gitconfig").exists():
        env["GIT_CONFIG_GLOBAL"] = str(real / ".gitconfig")
    if (real / ".config" / "gh").is_dir():
        env["GH_CONFIG_DIR"] = str(real / ".config" / "gh")
    return env


def _gemini_argv(cfg: dict, role: str, schema: dict, account: dict,
                 model: str | None = None) -> tuple[list[str], dict]:
    """A headless Gemini (Antigravity) run: `agy -p` reading one stream-json message on stdin,
    the prompt and then the report instruction (`_spawn` writes it there from the
    GEMINI_PROMPT_SLOT entry, which it takes out of argv: an argv is readable by every user of
    the computer), and the report held to `schema`. The worker approves its own tools as
    Claude's worker does, past Ustabasi's guard (`_install_gemini_guard`); the verifier only
    reads. `model` (`gemini_model`) is passed as --model; without one agy picks its own."""
    _install_gemini_guard(account)
    argv = [cfg["gemini_bin"], "-p=", "--input-format", "stream-json", "--output-format", "stream-json",
            "--json-schema", json.dumps(schema),
            # its file tools see only the workspace; the ticket's scratch folder, with the
            # handoff transcript and the run's TMPDIR, is under this one
            "--add-dir", str(config.paths()["scratch"])]
    if model:
        argv += ["--model", model]
    if role == "worker":
        argv.append("--dangerously-skip-permissions")     # Claude's worker runs the same way
    else:
        argv += ["--settings", json.dumps(GEMINI_READ_ONLY)]
    argv.append(GEMINI_PROMPT_SLOT + prompts.report_instruction(schema))
    env = {**_gemini_env(account), "USTABASI_ROLE": role, "USTABASI_ACCOUNT": account["name"],
           "USTABASI_PROVIDER": "gemini"}
    return argv, _with_extra_path(cfg, env)


# ---------------------------------------------------------------- lanes and dependencies

# Two ways a queued ticket can be made to wait for another one, neither of which is a block:
# nobody is asked anything, nothing is notified, the ticket simply is not picked this tick.
#
#   lane       a single file of tickets. At most one of a lane is ever in flight, whatever
#              `slots` says, so "one mobile agent and one web agent at a time" is expressible.
#   depends_on a hard edge: not before that ticket is done.
#
# A ticket without either behaves exactly as it always did.

FINISHED = ("done", "failed", "cancelled")


def _in_flight(t) -> bool:
    """Is this ticket's work under way? Wider than `running`: between two stages (worker ->
    check -> verifier) a ticket is queued for a moment, and it must keep its lane across that."""
    return t["status"] == "running" or (t["status"] == "queued" and t["started_at"])


def _queue_order(t) -> tuple:
    """The order db.all_tickets hands queued tickets to the loop in."""
    return (t["priority"], t["id"])


def lane_blocker(conn, t):
    """The ticket holding this one's lane, or None when the lane is free.

    A running ticket holds its lane against everyone. A ticket merely between stages holds
    it against the tickets behind it in the queue only — two tickets that both got going in
    one lane (an answered block re-queued behind a started one) would otherwise wait for
    each other for ever."""
    if not t["lane"]:
        return None
    for o in conn.execute(
            "SELECT * FROM tickets WHERE lane=? AND id<>? AND status IN ('running','queued')"
            " ORDER BY priority, id", (t["lane"], t["id"])).fetchall():
        if o["status"] == "running":
            return o
        if _in_flight(o) and _queue_order(o) < _queue_order(t):
            return o
    return None


def dependency_wait(conn, t) -> str | None:
    """Why depends_on says "not yet", in the words `ls` puts on the ticket's line.

    Only `done` releases it. A dependency that was cancelled or failed never finished, so
    the ticket keeps waiting and says which it was: starting it would run work whose
    groundwork was thrown away, and calling it blocked would wake the owner about a ticket he
    already has one red line about."""
    dep_id = t["depends_on"]
    if not dep_id:
        return None
    dep = db.get(conn, dep_id)
    if dep is None:
        return f"waiting for #{dep_id} (no such ticket)"
    if dep["status"] == "done":
        return None
    if dep["status"] in FINISHED:
        return f"waiting for #{dep_id} ({dep['status']})"
    return f"waiting for #{dep_id}"


def hold_reason(conn, t) -> str | None:
    """Why this queued ticket may not start yet, or None. Never a block: nothing is
    escalated, nothing is notified, it is simply passed over until the reason goes away."""
    # A worker that reported `waiting` set its own clock. Checked first because it is the
    # cheapest of the three and the only one the ticket asked for itself.
    if t["wake_at"] and db.now() < t["wake_at"]:
        return f"waiting until {notify.when(t['wake_at'])}"
    wait = dependency_wait(conn, t)
    if wait:
        return wait
    holder = lane_blocker(conn, t)
    if holder:
        return f"lane {t['lane']} busy with #{holder['id']}"
    return None


# ---------------------------------------------------------------- stage starts

def start_stage(conn, t, cfg: dict) -> None:
    card = json.loads(t["card"])
    notes = json.loads(t["notes"])
    stage = t["stage"]
    account = (pick_account(conn, cfg, card, gemini=stage != "triage", folder=t["worktree"] or t["repo"],
                            role=stage)
               if stage != "check" else None)
    if stage != "check" and account is None:
        raise RuntimeError("no Gemini account is free" if gemini_role(cfg, card, stage)
                           else "all Claude accounts are limited")
    if stage == "worker":
        wt, _ = _ensure_worktree(conn, t)
        t = db.get(conn, t["id"])
        # from the second round on the verifier's split of the card is the brief
        # (prompts._round_block); the merge-only round is about the merge, not the card
        verdict = json.loads(t["verdict"]) if t["verdict"] and t["round"] > 1 and not in_merge_round(t) else None
        fresh = in_fresh_round(t) and fresh_round_enabled(cfg, t["repo"])
        followup = None if fresh or in_merge_round(t) else _fresh_followup(t, cfg)
        # whatever this run is, the follow-up it was marked for is being taken care of now
        db.update(conn, t["id"], followup=None)
        prompt = prompts.worker_prompt(t, card, notes, verdict, artifact_language=cfg["artifact_language"],
                                       owner_language=cfg["owner_language"],
                                       delivery=delivery_for(cfg, t["repo"], t["base_branch"]),
                                       fresh=_fresh_round_block(t, notes, cfg) if fresh else "")
        argv, env = _claude_argv(cfg, "worker", prompts.WORKER_SCHEMA, card, account)
        if in_merge_round(t) and cfg.get("merge_round_fresh_session", True):
            _spawn_fresh(conn, t, argv, wt, env, _merge_round_prompt(t, card, notes, cfg), account, "merge-only round")
            return
        if fresh:
            _spawn_fresh(conn, t, argv, wt, env, prompt, account, "round after a failure")
            return
        if followup:
            prompt = prompts.worker_prompt(t, card, notes, verdict, artifact_language=cfg["artifact_language"],
                                           owner_language=cfg["owner_language"],
                                           delivery=delivery_for(cfg, t["repo"], t["base_branch"]),
                                           fresh=_fresh_followup_block(t, notes, cfg, followup))
            limit = int(cfg.get("fresh_followup_cache_tokens") or 0)
            _spawn_fresh(conn, t, argv, wt, env, prompt, account,
                         f"{FOLLOWUPS[followup]} (the ticket session's last run read "
                         f"{t['session_cache_read'] / 1e6:.0f}M cached tokens, over {limit / 1e6:.0f}M)",
                         followup=True)
            return
        session_argv, sid, handoff = _session_args(conn, t, account, cfg)
        if "--resume" in session_argv or "--conversation" in session_argv:
            prompt = prompts.RESUMED_PREFIX + prompt
            db.event(conn, t["id"], "session", f"resuming session {sid[:8]} on {account['name']}")
        prompt = handoff + prompt
        db.update(conn, t["id"], session_account=account["name"], grace_at=None)
        _spawn(conn, t, "worker", argv + session_argv, wt, env, prompt=prompt)
    elif stage == "triage":
        if not triage_agent_file(cfg, account).exists():
            account = triage_account(conn, cfg) or account
        agent_file = triage_agent_file(cfg, account)
        if not agent_file.exists():
            raise RuntimeError(f"{cfg['triage_agent']} agent not installed in account {account['name']} ({agent_file})")
        if t["triage_kind"] == "red":
            code, out, log_file = _red_check(t)
            argv, env = _claude_argv(cfg, "triage", prompts.red_schema(cfg["owner_language"]), card, account)
            prompt = prompts.red_prompt(t, card, notes, code, red.read(out)[0], _failing_excerpt(out), log_file,
                                        merged=_base_check_pending(t), owner_language=cfg["owner_language"])
            # not one of the round's looks at a blocked worker's questions: those are counted apart
            _spawn(conn, t, "triage", argv, t["worktree"] or t["repo"], env, prompt=prompt)
            return
        report = json.loads(t["report"]) if t["report"] else {}
        if t["triage_kind"] == "ceiling":
            verdict = json.loads(t["verdict"]) if t["verdict"] else {}
            red_failure = _last_check_red(conn, t)
            if red_failure is None and _ended_red(t):
                rc, rout, _ = _red_check(t)
                red_failure = (rc, _failing_excerpt(rout))
            prompt = prompts.ceiling_prompt(t, card, notes, report, verdict, cfg["max_rounds"],
                                            retry_used=_ceiling_retry_used(t), owner_language=cfg["owner_language"],
                                            check_failure=red_failure)
            argv, env = _claude_argv(cfg, "triage", prompts.ceiling_schema(cfg["owner_language"]), card, account)
        else:
            # only what triage may settle: a key or a spend is never put in front of it (#115)
            prompt = prompts.triage_prompt(t, card, notes, _triageable(_worker_questions(t)), report.get("summary", ""),
                                           owner_language=cfg["owner_language"])
            argv, env = _claude_argv(cfg, "triage", prompts.triage_schema(cfg["owner_language"]), card, account)
        # stamped before the spawn: a triage run that dies still counts as one of this
        # round's attempts. The counter resets when the round does, not here.
        used = (t["triage_runs"] or 0) if t["triage_round"] == t["round"] else 0
        db.update(conn, t["id"], triage_round=t["round"], triage_runs=used + 1)
        # in the worktree, so a value it has to write down lands where the worker will look
        _spawn(conn, t, "triage", argv, t["worktree"] or t["repo"], env, prompt=prompt)
    elif stage == "check":
        cmd = card.get("verify_cmd")
        if not cmd:
            db.update(conn, t["id"], stage="verifier", status="queued", red_round=0)
            db.event(conn, t["id"], "check", "no verify_cmd, skipping to verifier")
            t = db.get(conn, t["id"])
            if ((shared_pause(conn) and on_shared_accounts(cfg, card, "verifier"))
                    or pick_account(conn, cfg, card, folder=t["worktree"] or t["repo"], role="verifier") is None):
                # no account for it now (a verifier on a Gemini model, no Gemini account free;
                # the shared accounts paused): it waits in the queue, where the next pass holds
                # it, rather than fail to start
                return
            start_stage(conn, t, cfg)
            return
        _check_lock_taken(conn, t)
        # marks the check's own processes, so a build its verify_cmd runs under `build-lock`
        # does not sit waiting for the very check it belongs to (buildlock.wait_for_checks)
        _spawn(conn, t, "check", [*login_shell(), cmd], t["worktree"],
               {"USTABASI_CHECK_TICKET": str(t["id"])})
    elif stage == "verifier":
        wt = t["worktree"]
        # working tree vs the merge-base, not vs the base's tip: includes anything the worker
        # forgot to commit, and leaves out what landed on the base after the branch was cut.
        # Against the tip those commits showed up reversed, as if the ticket had deleted them,
        # and #132 lost a round to that on 7 Oct 2026. Same as `git diff <base>...HEAD` plus
        # the working tree.
        fork = _git(wt, "merge-base", t["base_branch"], "HEAD", check=False).strip()
        diff = _git(wt, "diff", fork or t["base_branch"], check=False)
        untracked = [f for f in _git(wt, "ls-files", "--others", "--exclude-standard", check=False).splitlines()
                     if f.strip()]
        if untracked:
            diff += ("\n" if diff and not diff.endswith("\n") else "") + (
                "=== UNTRACKED FILES IN WORKTREE (not staged or committed; excluded from any merge) ===\n"
                + "\n".join(f"?? {f}" for f in untracked) + "\n"
            )
        if len(diff) > cfg["verifier_diff_chars"]:
            # the verifier cannot run git, and it is the code review too: without the rest of the
            # diff it never learns which files past the cut changed (most navi tickets ran into
            # the cut, 23 Dec 2026), so the whole diff waits in a file it reads in parts
            full = config.paths()["runs"] / f"{t['id']}-r{t['round']}-verifier.diff"
            _write_private(full, diff)
            diff = (diff[: cfg["verifier_diff_chars"]]
                    + f"\n... [diff truncated at {cfg['verifier_diff_chars']} chars. The whole diff is in {full}:"
                      " Read the rest of it, in parts, before you judge; every file in it is part of this change]")
        check_dir = _latest_run_dir(t, "check")
        check_out = _tail(check_dir / "stdout.log", cfg["verifier_check_tail_chars"]) + _tail(check_dir / "stderr.log", 2000) if check_dir else ""
        check_exit = int((check_dir / "exit.code").read_text()) if check_dir and (check_dir / "exit.code").exists() else None
        report = json.loads(t["report"]) if t["report"] else None
        # the previous round's verdict is the list the worker was told to fix: this round
        # is held to it (prompts._previous_verdict_block)
        previous = json.loads(t["verdict"]) if t["verdict"] and t["round"] > 1 else None
        # the second run of a round whose first pass skipped criteria is told which ones
        skipped = json.loads(t["coverage_gap"] or "[]") if t["coverage_round"] == t["round"] else None
        prompt = prompts.verifier_prompt(t, card, notes, report, diff, check_out, check_exit, previous,
                                         delivery=delivery_for(cfg, t["repo"], t["base_branch"]),
                                         skipped=skipped, owner_language=cfg["owner_language"])
        argv, env = _claude_argv(cfg, "verifier", prompts.VERIFIER_SCHEMA, card, account)
        _spawn(conn, t, "verifier", argv, wt, env, prompt=prompt)
    else:
        raise RuntimeError(f"unknown stage {stage}")


def _latest_run_dir(t, stage: str) -> Path | None:
    base = config.paths()["runs"] / f"{t['id']}-{t['slug']}"
    if not base.exists():
        return None
    cands = sorted(d for d in base.iterdir() if d.name.startswith(f"r{t['round']}-{stage}-"))
    return cands[-1] if cands else None


# ---------------------------------------------------------------- finishing

def _requeue(conn, t, stage: str, *, next_round: bool, note: str | None, source: str) -> None:
    rnd = t["round"] + (1 if next_round else 0)
    if note:
        db.add_note(conn, t["id"], note, source)
    db.update(conn, t["id"], status="queued", stage=stage, round=rnd, pid=None, checkout_held=None,
              **({} if stage == "check" else {"base_check_round": 0}))   # not in a base check any more
    db.event(conn, t["id"], "requeue", f"-> {stage} round {rnd}")


#: How many times one ticket's `done` report may be handed straight back over its own
#: criteria list. One: the second time a session says the same thing it has made up its mind,
#: and the independent verifier is the cheaper reader of a claim than another argument with
#: the claimant.
CRITERIA_BOUNCES_PER_TICKET = 1


#: A segment of a verify_cmd shorter than this, once normalised, is too little to say a
#: criterion is about that command (`make`, `pytest`): `npm test` is the shortest real one.
CHECK_SEGMENT_MIN = 6


def _check_segments(verify_cmd) -> list[str]:
    """The commands a verify_cmd is made of, normalised, without the `cd` that only puts the
    rest somewhere: `cd app && npm test -- --watchAll=false && npx tsc --noEmit` is the two
    commands a criterion would name, and a card's "full suite" criterion names one of them."""
    segs = []
    for seg in re.split(r"&&|\|\||;|\||\n", str(verify_cmd or "")):
        s = _norm(seg)
        if s and not s.startswith("cd ") and len(s) >= CHECK_SEGMENT_MIN:
            segs.append(s)
    return segs


def check_settles(out: dict, verify_cmd) -> list[int]:
    """Positions in `out["criteria"]` the mechanical check settles instead of a hand-back.

    Two shapes. The worker said so: status `check`, which rule 5b asks for when the full
    verify_cmd did not fit in its shell. Or the criterion *is* the verify_cmd: its text
    names one of the command's segments whole, and the worker called it `untested` or
    `unmet` -- usually with evidence saying the suite was still running when the report was
    due. Either way the check stage runs that command right after this report: green proves
    it, red brings the worker back with the output. A round spent proving it by hand first
    is the round the check stage exists to save.

    Night watch, 25 Oct 2026: of the week's 29 criteria hand-backs, 14 were a worker told by
    rule 5b to report done over a half-run suite, bounced for saying exactly that, then
    running the suite piecemeal for 26 minutes before the check ran it whole.

    Nothing is settled by a card with no verify_cmd: nothing will run it.
    """
    items = out.get("criteria")
    if not isinstance(items, list) or not verify_cmd:
        return []
    segs = _check_segments(verify_cmd)
    settled = []
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        if it.get("status") == "check":
            settled.append(i)
        elif it.get("status") in ("unmet", "untested"):
            crit = f" {_norm(it.get('criterion'))} "
            if any(f" {s} " in crit for s in segs):
                settled.append(i)
    return settled


def criteria_gap(out: dict, settled: set[int] | frozenset[int] = frozenset(), verify_cmd=None) -> list[str]:
    """The done criteria a `done` report does not itself claim as met.

    A report with no `criteria` at all is not a gap: an older worker, or a CLI that dropped
    the field, must go on behaving exactly as before rather than loop here. An entry the
    report calls `settled_by_owner` is a gap unless its position is in `settled`, the ones
    `settle_by_owner` found the owner's own words for (#491). An entry the mechanical check will
    settle (`check_settles`) is not a gap either, when the card has a `verify_cmd`; a `check`
    status on a card with none is a gap, since no check is coming for it.
    """
    return [line for _, line in _gap_entries(out, settled, verify_cmd)]


def _gap_entries(out: dict, settled: set[int] | frozenset[int] = frozenset(),
                 verify_cmd=None) -> list[tuple[str, str]]:
    """criteria_gap's entries as (the criterion as the report words it, the line for the note)."""
    items = out.get("criteria")
    if not isinstance(items, list):
        return []
    by_check = set(check_settles(out, verify_cmd))
    gap = []
    for i, it in enumerate(items):
        if not isinstance(it, dict) or i in by_check:
            continue
        crit = str(it.get("criterion", "?"))
        if it.get("status") in ("unmet", "untested"):
            detail = str(it.get("evidence") or "").strip()
            gap.append((crit, f"{crit} — {it.get('status')}" + (f": {detail}" if detail else "")))
        elif it.get("status") == "check":
            gap.append((crit, f"{crit} — left to the mechanical check, but this card has no "
                              "verify_cmd, so nothing will run it: prove it here, or report `blocked` over it"))
        elif it.get("status") == "settled_by_owner" and i not in settled:
            gap.append((crit, f"{crit} — reported settled by the owner, but the quote is not "
                              "from a [user] note of the owner's written after the last block"))
    return gap


def verify_cmd_commands(verify_cmd: str | None) -> list[str]:
    """The card's verify_cmd and each command chained in it (`&&`, `||`, `;`, `|`), whitespace
    folded: `./check.sh && bash X` -> [`./check.sh && bash X`, `./check.sh`, `bash X`]."""
    whole = " ".join(str(verify_cmd or "").split())
    if not whole:
        return []
    parts = [p.strip() for p in re.split(r"&&|\|\||;|\|", whole)]
    return [whole] + [p for p in parts if len(p) >= 3 and p != whole]


def check_covers(criterion: str, verify_cmd: str | None) -> bool:
    """Does this criterion only say that the card's own verify_cmd, or a command chained in
    it, passes? It names one of them as a whole command, not as part of a longer path or word.

    The supervisor runs that command itself in the check stage, so a `done` report that left
    such a criterion unclaimed is not a gap worth resuming the worker's session for: night watch
    A52 (24 Oct 2026), #484/#485/#486/#488 were bounced over exactly './check.sh exits 0' and
    './check.sh && bash SAMPLE_CHECK exits 0' with verify_cmd `./check.sh && bash <sample check>`,
    and each bounce re-read an 80-128M-token session to run what the check ran anyway. Matching
    by name is loose on purpose: the verifier still judges every criterion after the check."""
    text = " ".join(str(criterion or "").split())
    return any(re.search(r"(?<![\w./-])" + re.escape(c) + r"(?![\w./-])", text)
               for c in verify_cmd_commands(verify_cmd))


def split_gap(out: dict, settled: set[int] | frozenset[int], verify_cmd: str | None) -> tuple[list[str], list[str]]:
    """criteria_gap, split: (the lines a bounce hands back, the criteria the check proves).
    What `check_settles` already takes off the gap is the check's to prove too."""
    items = out.get("criteria") if isinstance(out.get("criteria"), list) else []
    gap = []
    covered = [str(items[i].get("criterion", "?")) for i in check_settles(out, verify_cmd)]
    for crit, line in _gap_entries(out, settled, verify_cmd):
        if check_covers(crit, verify_cmd):
            covered.append(crit)
        else:
            gap.append(line)
    return gap, covered


def _leave_to_check(conn, t, out: dict, covered: list[str]) -> None:
    """Criteria the report left unclaimed that the check proves: written on the report, so a
    passing check can count them met (`_count_check_criteria`)."""
    cmd = json.loads(t["card"]).get("verify_cmd")
    out = {**out, "check_covers": covered}
    db.update(conn, t["id"], report=out)
    db.event(conn, t["id"], "criteria", f"{len(covered)} unclaimed criterion(s) left to the mechanical check "
                                        f"`{notify.one_line(cmd, 80)}`, not handed back: "
                                        + "; ".join(notify.one_line(c, 60) for c in covered))
    log(f"#{t['id']} {len(covered)} unclaimed criterion(s) are the check's own; to the check")


def _count_check_criteria(conn, t) -> None:
    """The check passed: the criteria `_leave_to_check` left to it are met, on the report too."""
    report = json.loads(t["report"]) if t["report"] else None
    covered = (report or {}).pop("check_covers", None)
    if not covered:
        return
    cmd = json.loads(t["card"]).get("verify_cmd")
    for it in report.get("criteria") or []:
        if isinstance(it, dict) and str(it.get("criterion", "?")) in covered:
            it["evidence"] = (f"the supervisor's mechanical check `{cmd}` found nothing against it "
                              f"(the report had it {it.get('status')})")
            it["status"] = "met"
    db.update(conn, t["id"], report=report)
    db.event(conn, t["id"], "criteria", f"verify_cmd passed: {len(covered)} criterion(s) it proves counted as met: "
                                        + "; ".join(notify.one_line(c, 60) for c in covered))


def _last_block_ts(conn, tid: int) -> float | None:
    row = conn.execute("SELECT MAX(ts) m FROM events WHERE ticket_id=? AND kind='blocked'", (tid,)).fetchone()
    return row["m"] if row else None


def _criterion_number(criteria: list[str], reported) -> int | None:
    """Which of the card's criteria (1-based) a report entry names: its text copied, maybe
    cut short or with the card's number in front; failing that, the number alone."""
    text = str(reported or "")
    m = re.match(r"\s*(\d+)[.)]\s*", text)
    r = _norm(text[m.end():] if m else text)
    norm = [_norm(c) for c in criteria]
    if r:
        for i, c in enumerate(norm, 1):
            if c == r:
                return i
        if len(r) >= 20:
            for i, c in enumerate(norm, 1):
                if c.startswith(r) or r.startswith(c):
                    return i
    if m and 1 <= int(m.group(1)) <= len(criteria):
        return int(m.group(1))
    return None


def block_criterion(row) -> int | None:
    """The one card criterion (1-based) a blocked worker report is about, or None.

    Read off the report's own `criteria`: the entries it does not call met. #507 (24 Oct
    2026) blocked over exactly one, "5. PRESCREEN commit precedes the first MANIFEST seed
    commit"; the report after the owner's answer named it by paraphrase, nothing matched, and
    the answer bounced. Exactly one, or nothing: a block over several criteria does not say
    which one an answer settles. A report that is not a worker's block is about none.
    """
    try:
        report = json.loads(row["report"] or "{}")
        criteria = list(json.loads(row["card"]).get("done_criteria") or [])
    except (TypeError, ValueError):
        return None
    if not isinstance(report, dict) or report.get("status") != "blocked":
        return None
    open_ = {_criterion_number(criteria, it.get("criterion")) for it in report.get("criteria") or []
             if isinstance(it, dict) and it.get("status") in ("unmet", "untested")}
    return open_.pop() if len(open_) == 1 and None not in open_ else None


def settle_by_owner(conn, t, out: dict) -> set[int]:
    """Apply the criteria a `done` report says the owner's answer settled. Returns the positions
    in `out["criteria"]` accepted.

    23 Oct 2026, #477: it blocked on "add a cancel-subscription button?", the owner answered by note
    "leave it for now", the resumed worker rightly did not call the criterion that asked for
    the button met, the criteria bounce handed it back, it blocked again and he was asked the
    same thing a second time (the same on #423/#431). An entry is accepted only when its
    quote is in one of his own (`from: user`) notes written after the ticket's last block:
    the worker's, Hermes' or the queue's own words never settle anything. The criterion is
    then rewritten on the card to what he decided, and an `edited` event keeps both wordings.
    """
    items = out.get("criteria")
    if not isinstance(items, list):
        return set()
    claims = [(i, it) for i, it in enumerate(items)
              if isinstance(it, dict) and it.get("status") == "settled_by_owner"]
    if not claims:
        return set()
    since = _last_block_ts(conn, t["id"])
    row = db.get(conn, t["id"])
    notes = [n for n in json.loads(row["notes"] or "[]")
             if n.get("from") == "user" and since is not None and float(n.get("ts") or 0) > since]
    card = json.loads(row["card"])
    criteria = list(card.get("done_criteria") or [])
    # the criterion the block was about stands in for a claim that names none on the card
    # (#507: a paraphrase of criterion 5), when exactly one claim needs it
    fallback = row["block_criterion"]
    unnamed = [i for i, it in claims if _criterion_number(criteria, it.get("criterion")) is None]
    if not (fallback and 1 <= fallback <= len(criteria) and len(unnamed) == 1):
        fallback = None
    accepted = set()
    for i, it in claims:
        quote = " ".join(str(it.get("owner_note") or "").split()).strip("\"'“”‘’«» ")
        q = _norm(quote)
        n = _criterion_number(criteria, it.get("criterion")) or fallback
        note = next((x for x in notes if len(q) >= DROP_QUOTE_MIN and q in _norm(x.get("text"))), None)
        if since is None:
            why = "the ticket was never blocked"
        elif note is None:
            why = "the quote is not from a [user] note of the owner's written after the last block"
        elif n is None:
            why = "it names no criterion on the card"
        else:
            decision = " ".join(str(it.get("evidence") or "").split())[:120].rstrip(" .:") or "settled"
            day = time.strftime("%-d %b", time.localtime(float(note["ts"])))
            new = f"{decision}: settled by the owner {day} — {quote[:200]}"
            old = criteria[n - 1]
            if old != new:
                criteria[n - 1] = new
                db.update(conn, t["id"], card=db.with_done_criteria(card, criteria))
                db.event(conn, t["id"], "edited", f"done criterion {n} settled by the owner's note: "
                                                  f"\"{old}\" -> \"{new}\"")
                log(f"#{t['id']} done criterion {n} settled by the owner's note")
            accepted.add(i)
            continue
        db.event(conn, t["id"], "criteria", f"not settled by the owner: "
                                            f"{notify.one_line(str(it.get('criterion') or '?'), 80)} ({why})")
    return accepted


def _bounce_criteria(conn, t, gap: list[str]) -> None:
    """Hand a `done` report back over its own list, without spending a verifier on it.

    The report says the work is finished and, one field later, that part of it was never
    proven. An independent verifier would find exactly that and cost a full round to say it,
    while the session that wrote it still has the context to close the gap now.
    """
    note = ("You reported `done`, but your own `criteria` list does not claim these as met. "
            "Close them -- write the test, run the check -- or, if one genuinely cannot be "
            "settled on this machine, report `blocked` with that single question:\n"
            + "\n".join(f"  - {g}" for g in gap))
    db.update(conn, t["id"], criteria_bounces=(t["criteria_bounces"] or 0) + 1)
    _mark_followup(conn, t, "bounce")
    db.event(conn, t["id"], "criteria", f"{len(gap)} criterion(s) not claimed as met; handed back")
    log(f"#{t['id']} done report has {len(gap)} unproven criterion(s); back to the worker")
    _requeue(conn, t, "worker", next_round=False, note=note, source="supervisor")


def _ceiling_exhausted(conn, t, cfg: dict, max_rt: float) -> bool:
    """Count this round's runtime-ceiling hits, and stop the loop once they say the card is.

    Running out of clock once is ordinary: a long suite, a slow build, and the next run picks
    the session up where it stopped. Running out of clock again in the same round is a
    different fact — the work asked for does not fit in a round, and no number of further
    rounds changes that. Ticket #5 ("test every screen and button against the deployed API")
    hit the 180-minute ceiling four times across 876 minutes and ~$180 of opus before the owner
    cancelled it by hand; the counter it needed did not exist, because a ceiling hit was
    filed under `crashes` and any successful report cleared that.

    Counted per round on purpose: a ticket that legitimately needs several long rounds is not
    the failure this is looking for. Returns True when it has taken the ticket over.
    """
    hits = (t["ceiling_hits"] or 0) + 1 if t["ceiling_round"] == t["round"] else 1
    db.update(conn, t["id"], ceiling_round=t["round"], ceiling_hits=hits, grace_at=None)
    if hits <= cfg["max_ceiling_hits"]:
        db.event(conn, t["id"], "ceiling", words.say("events.ceiling", round=t["round"], hits=hits))
        _requeue(conn, t, t["stage"], next_round=False, note=None, source="supervisor")
        return True
    hours = hits * max_rt / 3600
    _escalate(conn, t, words.say("notify.ceiling_hits", round=t["round"], minutes=int(max_rt // 60),
                                 hits=hits, hours=f"{hours:.0f}"))
    return True


def _escalate(conn, t, why: str, status: str = "blocked", ask: str | None = None,
              needs_device: bool = False) -> None:
    """Stop the ticket and tell the owner. `why` is the record; `ask` is what he is asked.

    They are not always the same text. A worker's own `blocked_on` already is a question
    and needs no second wording, but a verifier's finding list is the verifier talking to
    the next worker — it names criteria, quotes file:line and phrases everything as an
    instruction — and pasting that on a phone produces a message that asks nothing. When
    the caller knows the question, it passes it here and the findings stay in the column.

    `needs_device` says every open question needs a phone, an iPad or the Mac in his hand;
    it changes the reminder schedule (`reminder_due`). Every escalation writes it, so a
    block that follows a device question does not inherit its single evening reminder.
    """
    # `ask` is kept beside the record so the board can show the question and keep the
    # record behind a disclosure; without one, the record is the question. Status and
    # notification row commit together after external delivery so readers never observe a
    # red ticket before its notification has been sent and recorded.
    _tx_begin(conn)
    cur = db.get(conn, t["id"])
    if cur is None or cur["status"] == "cancelled":
        return
    notes_before = len(json.loads(cur["notes"] or "[]"))
    finished = db.now()
    log(f"#{cur['id']} {status}: {why[:200]}")
    notify.send(notify.escalation_message(cur["id"], cur["title"], status, ask or why),
                conn=conn, ticket_id=cur["id"], kind=status, title=cur["title"])
    _tx_begin(conn)
    cur = db.get(conn, t["id"])
    if cur is None or cur["status"] == "cancelled":
        return
    new_notes = json.loads(cur["notes"] or "[]")[notes_before:]
    answered = any(n.get("from") == "user"
                   and not str(n.get("text") or "").startswith("added as done criterion ")
                   for n in new_notes)
    if cur["status"] == "held":
        db.update(conn, cur["id"], held_from="queued" if answered else status,
                  stage="worker" if answered else cur["stage"],
                  escalation=None if answered else why, ask=None if answered else ask,
                  pid=None, crashes=0 if answered else cur["crashes"],
                  finished_at=None if answered else finished,
                  needs_device=0 if answered else (1 if needs_device else 0),
                  checkout_held=None,
                  block_criterion=None if (answered or status != "blocked") else block_criterion(cur))
        db.event(conn, cur["id"], status, why)
        return
    if answered:
        db.event(conn, cur["id"], status, why)
        db.update(conn, cur["id"], status="queued", stage="worker", escalation=None, ask=None,
                  pid=None, crashes=0, finished_at=None, needs_device=0, checkout_held=None,
                  base_check_round=0, block_criterion=None)
        return
    db.update(conn, cur["id"], status=status, escalation=why, ask=ask, pid=None, finished_at=finished,
              needs_device=1 if needs_device else 0, checkout_held=None,
              block_criterion=block_criterion(cur) if status == "blocked" else None)
    db.event(conn, cur["id"], status, why)


# ---------------------------------------------------------------- triage

def _questions(report: dict | None) -> list[str]:
    """The questions a worker report is blocked on, emptied of blanks."""
    return [str(q).strip() for q in ((report or {}).get("blocked_on") or []) if str(q).strip()]


def _worker_questions(t) -> list[str]:
    """Same, for a ticket row whose report column is already written."""
    return _questions(json.loads(t["report"]) if t["report"] else None)


#: Words that make a question the owner's whatever the machine holds: keys, money, and which
#: account pays. 7 Oct 2026: #115 asked for an Anthropic API key, triage found clinic's in
#: clinic's env file, copied it into a new keychain item for another project, and the
#: worker ran a paid eval on it. Finding an answer is not the same as being allowed to
#: use it, and triage cannot tell the two apart, so these never reach it. An owner who
#: answers in another language adds that language's words with config `owner_only_words`
#: (regular expressions; stems with `\w*` where a suffix carries the case).
OWNER_ONLY_WORDS = (
    r"api[ _-]?keys?|keys?|keychain|tokens?|passwords?|passphrases?|credentials?|secrets?"
    r"|billing|billed|bills?|pay|pays|paid|paying|payments?|spend\w*|spent|money|costs?|charged?"
    r"|subscriptions?|credit card"
)
OWNER_ONLY_RE = re.compile(rf"\b(?:{OWNER_ONLY_WORDS})\b", re.I)


def _owner_only_re() -> re.Pattern:
    """OWNER_ONLY_RE with the configured `owner_only_words` added; a bad one is logged and left out."""
    extra = []
    for w in config.load().get("owner_only_words") or []:
        try:
            re.compile(str(w))
            extra.append(str(w))
        except re.error as e:
            log(f"owner_only_words: ignoring {w!r}: {e}")
    if not extra:
        return OWNER_ONLY_RE
    return re.compile(rf"\b(?:{OWNER_ONLY_WORDS}|{'|'.join(extra)})\b", re.I)

#: The reason a held-back question carries, so the event log says why triage never saw it.
OWNER_ONLY_REASON = "keys, money or which account pays: always the owner's call"


def owner_only(question: str) -> bool:
    """Whether a question is about credentials, spending or billing, and so skips triage."""
    # a dotted capital I lowercases to two code points, which would split a stem written
    # with a plain i; it is folded to i first (written as an escape, see scripts/audit.py)
    return bool(_owner_only_re().search(str(question or "").replace("\u0130", "i")))


def _triageable(questions: list[str]) -> list[str]:
    """The questions triage is allowed to look at."""
    return [q for q in questions if not owner_only(q)]


def _questions_body(questions: list[str]) -> str:
    """What the owner is asked: one line per question, each whole, nothing else. The worker's
    essay stays in the report column, where the next worker and the verifier still read it.

    This is the record (`tickets.escalation`), and the board, the panel, the phone app and the
    chat a question is handed to read it as it is; the push and its reminders shorten it on the
    way out (`notify.escalation_message`). Until 23 Dec 2026 the phone's 160-character cut was what got
    stored, and every one of those surfaces showed half a question (#270, #276, #278).
    """
    return notify.listed(questions) or words.say("notify.no_questions")


def _triage_note(resolved: list[dict], partial: bool = False, fixed: str | None = None,
                 decided: list[dict] | None = None, dropped: list[dict] | None = None) -> str:
    """The answers, as a note on the ticket — the same shape `ustabasi note` writes.

    `decided` are the working choices triage made itself (open a browser to check, retry
    the build): each one travels as an instruction with the one-line reason it was safe.
    `fixed` is the one thing in here the worker cannot have read off the card it was given:
    the card changed under it, so the note says so in its own line."""
    decided = decided or []
    lines = []
    if resolved or decided:
        lines.append(f"Triage {'answered' if resolved else 'decided'} "
                     + ("some of what you were blocked on; the rest went to the owner. Use these:"
                        if partial else "what you were blocked on. Use these and carry on:"))
    for r in resolved:
        where = str(r.get("where") or "").strip()
        lines.append(f"- {r.get('question','')} → {r.get('answer','')}" + (f" [{where}]" if where and where != "-" else ""))
    for d in decided:
        lines.append(f"- {d.get('question','')} → decided: {d.get('decision','')} (why: {d.get('reason','')})")
    if resolved:
        lines.append("Secret values are never written here: where a line points at a keychain item, an "
                     "op:// reference or a file, read the value from there.")
    for d in dropped or []:
        lines.append(f"Done criterion {d['criterion']} (\"{notify.one_line(d['text'], 80)}\") is off the card: "
                     f"The owner's note says \"{d['note']}\". Do not work on it; the rest renumber.")
    if fixed:
        lines.append(("Triage: " if not (resolved or decided) else "") + fixed)
    return "\n".join(lines)


def _triage_escalation(settled: list[dict], remaining: list[dict]) -> str:
    """Only what is still open, one line each, plus one line so the owner does not redo triage's work."""
    body = _questions_body([r.get("question") for r in remaining])
    if settled:
        done = "; ".join(notify.one_line(r.get("question"), 40) for r in settled)
        body += "\n" + words.say("notify.triage_solved", what=notify.one_line(done, 120))
    return body


def _norm(text) -> str:
    return " ".join(str(text or "").lower().split())


def _unanswered(questions: list[str], answered: list[dict], asked: list[str] | None = None,
                reworded: bool = True) -> list[dict]:
    """Questions triage neither answered nor handed back. A dropped question is a question
    nobody is ever asked again, so it counts as one only the owner can settle.

    Triage rewords what it hands back — the worker's essay becomes a one-line Turkish
    question — so the wording alone does not say which question an item is about, and
    matching on it escalated #176, #182 and #161 twice: once as triage's wording and once
    as the worker's, "without an answer". An item is matched to a question by its `q`
    number (an index into `asked`, the list triage was shown), then by wording, and an
    item that matches no question at all is taken as a rewording of one that nothing
    else matched. Only a question left over after that is one triage dropped. `reworded`
    is off for questions triage was never shown: nothing it wrote can be about those.
    """
    asked = asked if asked is not None else questions
    covered: set[int] = set()
    loose = []
    for a in answered:
        hit = False
        num = a.get("q")
        if isinstance(num, int) and not isinstance(num, bool) and 1 <= num <= len(asked):
            target = _norm(asked[num - 1])
            for i, q in enumerate(questions):
                if _norm(q) == target:
                    covered.add(i)
                    hit = True
        s = _norm(a.get("question"))
        for i, q in enumerate(questions):
            n = _norm(q)
            if s and (n == s or n in s or s in n):
                covered.add(i)
                hit = True
        if not hit:
            loose.append(a)
    out = []
    for i, q in enumerate(questions):
        if i in covered:
            continue
        if reworded and loose:
            loose.pop(0)
            continue
        out.append({"question": q, "reason": "triage came back without an answer for this one"})
    return out


#: A `waiting` worker sets its own clock, so the clock needs edges. Below the floor the
#: round is spent on process startup rather than on the thing being waited for; above the
#: ceiling a mistyped number parks a ticket past the night it was meant to be worked in,
#: which is the failure this whole state exists to stop happening quietly.
WAKE_MIN_MINUTES = 1
WAKE_MAX_MINUTES = 120
WAKE_DEFAULT_MINUTES = 15


def _park(conn, t, out: dict) -> None:
    """The worker is not finished and has nothing to ask: it is waiting on something that
    ends by itself. Queue it behind its own clock rather than escalate.

    This is deliberately not a block. Nothing is notified, `escalation` stays empty and
    the ticket never shows red, because there is no question and waking a person for one
    that does not exist is exactly what went wrong before this existed. `hold_reason`
    passes it over until the clock runs out, the same way it passes over a ticket whose
    lane is busy, and then the round resumes the worker's own session.
    """
    asked = out.get("wake_in_minutes")
    minutes = asked if isinstance(asked, int) and not isinstance(asked, bool) else WAKE_DEFAULT_MINUTES
    minutes = max(WAKE_MIN_MINUTES, min(WAKE_MAX_MINUTES, minutes))
    wake_at = db.now() + minutes * 60
    db.update(conn, t["id"], status="queued", stage="worker", pid=None, wake_at=wake_at)
    _mark_followup(conn, t, "park")
    why = notify.one_line(out.get("summary", ""), 120)
    db.event(conn, t["id"], "waiting",
             words.say("events.waiting", minutes=minutes, until=notify.when(wake_at), why=why))
    log(f"#{t['id']} waiting {minutes}m")


#: How many times triage may look at one round. Once was the rule, and it read the round
#: as the unit of work; the unit is actually the block. A worker triage unblocked can hit
#: something else minutes later, and that second thing is a question nobody automated has
#: ever seen — sending it straight to a person is the behaviour, not a safeguard.
TRIAGE_RUNS_PER_ROUND = 2


def _triage_may_rerun(t, questions: list[str]) -> bool:
    """Whether a round that has already been triaged gets another look.

    Only when the last look actually worked — everything answered, nothing handed to
    The owner — and only for questions it has not already answered. Both halves matter: if
    triage left something for a person last time it has already made its judgement and
    asking again would talk over him, and if the questions are the ones it just answered
    the worker is repeating itself and a second identical pass would loop.
    """
    if (t["triage_runs"] or 1) >= TRIAGE_RUNS_PER_ROUND:
        return False
    prev = json.loads(t["triage"] or "{}")
    if prev.get("remaining"):
        return False
    answered = [_norm(r.get("question")) for r in (prev.get("resolved") or []) + (prev.get("decided") or [])
                if isinstance(r, dict)]
    return any(not any(s and _norm(q) == s for s in answered) for q in questions)


def _device_again(t, questions: list[str]) -> bool:
    """Whether a block triage is not run for again repeats a device question: every one of
    `questions` is one the previous triage verdict handed to the owner as `needs_device`.

    Night watch A49 (20 Oct 2026): #384 asked him to try something on his phone, triage
    marked it a device question, and the same question on the second block of the round
    was escalated from here without the flag: six hourly reminders instead of #346's one
    in the evening. A question the previous verdict did not hand back, or no verdict at
    all, is not a device one.
    """
    prev = json.loads(t["triage"] or "{}")
    remaining = [r for r in (prev.get("remaining") or []) if isinstance(r, dict)]
    if not (questions and remaining) or not all(r.get("needs_device") is True for r in remaining):
        return False
    # `asked` (what triage was shown) lets an item's `q` number match the question it reworded;
    # a verdict written before it was kept matches on wording, a rewording counting for one
    asked = prev.get("asked")
    if isinstance(asked, list):
        return not _unanswered(questions, remaining, [str(q) for q in asked], reworded=False)
    return not _unanswered(questions, remaining, [])


def _to_triage(conn, t, cfg: dict, questions: list[str]) -> None:
    """A blocked worker goes to triage first; anything in the way of that goes to the owner instead."""
    if not questions:
        _escalate(conn, t, _questions_body(questions))
        return
    if t["triage_round"] and t["triage_round"] >= t["round"] and not _triage_may_rerun(t, questions):
        db.event(conn, t["id"], "triage", f"already ran in round {t['round']}; escalating")
        _escalate(conn, t, _questions_body(questions), needs_device=_device_again(t, questions))
        return
    if not _triageable(questions):
        # keys, money, which account pays: nothing triage finds settles these (#115)
        db.event(conn, t["id"], "triage", f"skipped: {OWNER_ONLY_REASON}; escalating")
        log(f"#{t['id']} blocked on owner-only question(s); straight to the owner")
        _escalate(conn, t, _questions_body(questions))
        return
    blocker = triage_blocker(conn, cfg)
    if blocker:
        db.event(conn, t["id"], "triage", f"unavailable ({blocker}); escalating")
        log(f"#{t['id']} triage unavailable: {blocker}")
        _escalate(conn, t, _questions_body(questions))
        return
    db.update(conn, t["id"], status="queued", stage="triage", pid=None, triage_kind="blocked")
    held = len(questions) - len(_triageable(questions))
    db.event(conn, t["id"], "triage", f"{len(questions) - held} question(s) to triage before the owner"
             + (f"; {held} held back for him ({OWNER_ONLY_REASON})" if held else ""))
    log(f"#{t['id']} blocked on {len(questions)} question(s) -> triage")


def _triage_failed(conn, t, why: str) -> None:
    """Triage gave nothing usable: today's behaviour, the worker's own questions reach the owner."""
    if t["triage_kind"] == "red":
        db.event(conn, t["id"], "triage", f"no word on the red check ({why}); it goes on as the ticket's own")
        log(f"#{t['id']} red check not looked at: {why}")
        _red_is_the_tickets(conn, t, config.load())
        return
    db.event(conn, t["id"], "triage", f"fell back to escalation: {why}")
    log(f"#{t['id']} triage fallback: {why}")
    if t["triage_kind"] == "ceiling":
        _escalate_ceiling(conn, t, _ceiling_found(t, conn))
        return
    _escalate(conn, t, _questions_body(_worker_questions(t)))


def blank_command(cmd) -> bool:
    """True for a check that runs nothing: empty, whitespace, or only empty quotes (`''`, `""`).

    Such a command is not a lighter check, it is no check: the shell exits 126/127 on it, every
    round fails whatever the worker did (#202 on 13 Oct, #289 on 16 Oct 2026, ~30 min each).
    """
    if cmd is None:
        return False
    text = str(cmd)
    if not text.strip():
        return True
    try:
        return not any(w.strip() for w in shlex.split(text))
    except ValueError:  # unbalanced quotes: a broken command, but not a blank one
        return False


_SHELL_WORDS = {"cd", "export", "test", "[", "true", "false", "set", "unset", ".", "source",
                "exit", "echo", "env", "if", "then", "else", "elif", "fi", "for", "do", "done",
                "while", "until", "case", "esac", "!", "{", "}", "time", "exec", "command"}


def missing_programs(cmd) -> list[str]:
    """The programs a check names that are not on PATH (a bare `python` on a Mac with only
    `python3`). Such a check exits 127 every round whatever the worker did (#12, #15 on
    6 Dec 2026). Paths, variable assignments and shell words are not looked up."""
    if not cmd:
        return []
    try:
        words = shlex.split(re.sub(r"(&&|\|\||[;|()\n])", r" ; ", str(cmd)))
    except ValueError:
        return []
    missing, first = [], True
    for w in words:
        if w == ";":
            first = True
            continue
        if not first or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            continue
        first = False
        if w in _SHELL_WORDS or "/" in w or "$" in w:
            first = w in {"!", "{", "then", "else", "do", "time", "exec", "command"}
            continue
        if not shutil.which(w) and w not in missing:
            missing.append(w)
    return missing


def _fix_verify_cmd(conn, t, out: dict) -> str | None:
    """Let triage correct a `verify_cmd` that cannot run in this repository. Returns the note line.

    1 Oct 2026: #94's card said `npm test` in a repository with no `package.json`, so the
    mechanical check exited 254 whatever the worker did. The worker cannot change the card
    (`edit` refuses a running ticket) and triage had no way to either, so a mistake in the
    card — not a decision — travelled to the owner's phone, and the only thing that made the
    card editable was the ticket blocking, which is the notification he got.

    `verify_cmd` is the only field this touches. The goal and the done criteria are his
    words and no session rewrites those; a command is a mechanism, and a mechanism that
    names a tool the repository does not have is broken rather than disputed.
    """
    raw = str(out.get("verify_cmd") or "")
    new = raw.strip()
    why = str(out.get("verify_cmd_reason") or "").strip()
    if blank_command(raw) and (raw or why):
        # "" with no reason is the schema's "not changing it"; anything else blank is an
        # attempt to empty the check, which this never does (A31: #202, #289)
        old = str(json.loads(t["card"]).get("verify_cmd") or "").strip()
        db.event(conn, t["id"], "triage", f"refused triage's verify_cmd fix: an empty command checks nothing; "
                                          f"card keeps `{old or '(none)'}`")
        log(f"#{t['id']} refused an empty verify_cmd from triage")
        return None
    if not new:
        return None
    card = json.loads(t["card"])
    old = str(card.get("verify_cmd") or "").strip()
    if new == old:
        return None
    if not why:
        # an unexplained rewrite of the brief is exactly what this must not become
        db.event(conn, t["id"], "triage", "proposed a verify_cmd with no reason; card left alone")
        return None
    card["verify_cmd"] = new
    db.update(conn, t["id"], card=json.dumps(card, ensure_ascii=False))
    db.event(conn, t["id"], "edited", f"triage fixed verify_cmd: `{old or '(none)'}` -> `{new}` ({why})")
    log(f"#{t['id']} triage fixed verify_cmd -> {new}")
    return f"The card's mechanical check was `{old or '(none)'}` and could not run here, so it is now `{new}`: {why}"


#: The shortest quote of his note a criterion may be dropped on: "ok" or "yes" is in every
#: note there is, and proves nothing about which one triage read.
DROP_QUOTE_MIN = 8


def _owner_wrote(t, quote: str) -> bool:
    """Whether `quote` comes out of one of the owner's own (`from: user`) notes on the ticket.
    A `[hermes]` or `[triage]` note is the queue talking, never him (#345)."""
    q = _norm(quote).strip("\"'“”‘’«» ")
    if len(q) < DROP_QUOTE_MIN:
        return False
    return any(q in _norm(n.get("text")) for n in json.loads(t["notes"] or "[]") if n.get("from") == "user")


def _drop_criteria(conn, t, out: dict, resolved: list[dict], decided: list[dict],
                   remaining: list[dict]) -> list[dict]:
    """Apply the done criteria triage says the owner's own note dropped. Returns the ones applied.

    17 Oct 2026, #321: the owner wrote "I never said TestFlight, putting it on the phone is
    enough", the TestFlight criteria stayed on the card, the verifier handed back on them and
    triage asked the same thing at 00:03 and 00:31. A drop is applied only when its quote is
    in one of the owner's own notes: one that fails that is not their answer, so the question
    it settled goes back to them (out of `resolved`/`decided`, into `remaining`). Lists are changed in place."""
    asked = _triageable(_worker_questions(t))
    criteria = list(json.loads(t["card"]).get("done_criteria") or [])
    take, refused = [], []
    for d in out.get("dropped_criteria") or []:
        if not isinstance(d, dict):
            continue
        n, num, quote = d.get("criterion"), d.get("q"), str(d.get("note") or "")
        if not (isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= len(criteria)):
            why = f"there is no done criterion {n}"
        elif not _owner_wrote(t, quote):
            why = "the quote is not from one of the owner's own notes"
        else:
            take.append(d)
            continue
        refused.append(d)
        db.event(conn, t["id"], "triage", f"refused to drop done criterion {n}: {why}")
    if take and len({d["criterion"] for d in take}) >= len(criteria):
        # a card with nothing left cannot be verified, the same rule `edit` keeps
        for d in take:
            db.event(conn, t["id"], "triage", f"refused to drop done criterion {d['criterion']}: "
                                              "it would leave the card with no done criteria")
        refused += take
        take = []
    for d in refused:
        num = d.get("q")
        if not (isinstance(num, int) and 1 <= num <= len(asked)):
            continue
        for lst in (resolved, decided):
            lst[:] = [r for r in lst if r.get("q") != num]
        if not any(r.get("q") == num for r in remaining):
            remaining.append({"q": num, "question": asked[num - 1],
                              "reason": "triage read it as dropped, but not in the owner's own words"})
    if not take:
        return []
    texts = dict(zip(sorted({d["criterion"] for d in take}),
                     db.drop_done_criteria(conn, t["id"], [d["criterion"] for d in take])))
    applied = []
    for d in take:
        n, quote = d["criterion"], " ".join(str(d["note"]).split())[:200]
        text = texts.get(n)
        if text is None:  # the same criterion twice: dropped once
            continue
        texts.pop(n)
        applied.append({"criterion": n, "text": text, "note": quote, "q": d.get("q")})
        db.event(conn, t["id"], "edited", f"triage dropped done criterion {n} ({notify.one_line(text, 80)}): "
                                          f"the owner's note says \"{quote}\"")
        log(f"#{t['id']} triage dropped done criterion {n} on the owner's note")
        num = d.get("q")
        if isinstance(num, int) and 1 <= num <= len(asked) \
                and not any(r.get("q") == num for r in resolved + decided + remaining):
            resolved.append({"q": num, "question": asked[num - 1],
                             "answer": f"The owner dropped criterion {n}: \"{quote}\"", "where": "The owner's note"})
    return applied


def _finish_triage(conn, t, out: dict) -> None:
    """Everything answered or decided -> back to the worker, silently. Anything left -> the owner, but only that."""
    resolved = [r for r in (out.get("resolved") or []) if isinstance(r, dict)]
    decided = [d for d in (out.get("decided") or []) if isinstance(d, dict)]
    remaining = [r for r in (out.get("remaining") or []) if isinstance(r, dict)]
    # a ticket queued for triage before the guard existed still has every question in its
    # prompt, and a session can answer a question it was never shown: whatever it did with
    # a key or a spend, the answer is not passed on and the question goes to the owner (#115).
    # A decision about one is the same overreach.
    overreach = [r for r in resolved + decided if owner_only(r.get("question"))]
    if overreach:
        resolved = [r for r in resolved if r not in overreach]
        decided = [d for d in decided if d not in overreach]
        remaining += [{"question": r.get("question"), "reason": OWNER_ONLY_REASON} for r in overreach]
        db.event(conn, t["id"], "triage", f"{len(overreach)} answer(s) about keys or money dropped; "
                                          "those questions go to the owner")
    dropped = _drop_criteria(conn, t, out, resolved, decided, remaining)
    held = [q for q in _worker_questions(t) if owner_only(q)]
    remaining += [{**u, "reason": OWNER_ONLY_REASON} for u in _unanswered(held, resolved + decided + remaining, [], reworded=False)]
    fixed = _fix_verify_cmd(conn, t, out)
    settled = resolved + decided
    if not settled and not remaining:
        if fixed:
            # the card was the whole blocker: there is nothing to ask and nothing to answer
            db.update(conn, t["id"], triage={"resolved": [], "decided": [], "remaining": [], "fixed": fixed}, crashes=0)
            db.add_note(conn, t["id"], _triage_note([], fixed=fixed), "triage")
            _requeue(conn, t, "worker", next_round=False, note=None, source="triage")
            db.event(conn, t["id"], "triage", "fixed the card's check without waking the owner")
            log(f"#{t['id']} triage fixed the card's check; back to the worker")
            return
        _triage_failed(conn, t, "triage answered nothing")
        return
    asked = _triageable(_worker_questions(t))
    remaining += _unanswered(_worker_questions(t), settled + remaining, asked)
    db.update(conn, t["id"], triage={"resolved": resolved, "decided": decided, "remaining": remaining,
                                     "fixed": fixed, "dropped": dropped, "asked": asked}, crashes=0)
    db.event(conn, t["id"], "triage", f"{len(resolved)} resolved, {len(decided)} decided, "
                                      f"{len(remaining)} left for the owner")
    if settled or fixed:
        # the worker gets the answers either way: when the owner settles the rest and re-queues
        # the ticket, the session that resumes should not go looking for these again
        db.add_note(conn, t["id"], _triage_note(resolved, partial=bool(remaining), fixed=fixed, decided=decided,
                                                dropped=dropped), "triage")
    if remaining:
        # only when every open question needs a device: one he can answer in a line still
        # gets closer by being asked again, so it keeps the hourly reminders
        device = all(r.get("needs_device") is True for r in remaining)
        _escalate(conn, t, _triage_escalation(settled, remaining), needs_device=device)
        return
    _requeue(conn, t, "worker", next_round=False, note=None, source="triage")
    db.event(conn, t["id"], "triage", "unblocked the ticket without waking the owner")
    log(f"#{t['id']} triage settled all {len(settled)} question(s); back to the worker")


#: The word a card puts in `allowed` to keep a ticket from being merged.
NO_MERGE = "no-merge"


def ticket_allowed(cfg: dict, card: dict) -> list[str]:
    """Rights for this ticket: the config default plus whatever the card adds.

    The card's list used to replace the default. On 7 Oct 2026 #113-#116 listed only the
    installs they needed, which silently dropped `merge`, and all four finished unmerged.
    A card now only adds; the one way to take merge away is to say `no-merge`, or to be a
    comparison run (`"merge": false`, `add --no-merge`, `is_comparison`)."""
    extra = [str(a) for a in card.get("allowed") or []]
    out = list(cfg.get("default_allowed") or [])
    out += [a for a in extra if a not in out]
    if NO_MERGE in extra:
        out = [a for a in out if a != "merge"]
    if is_comparison(card):
        out = [a for a in out if a not in ("merge", "push")]
    return out


def is_comparison(card: dict) -> bool:
    """A comparison run (`"merge": false`, `ustabasi add --no-merge`): the same ticket on another
    engine or model beside it, and only the better branch is merged, by hand. It goes through
    worker, check and verifier as any ticket and ends done with its branch kept, never merged
    and never pushed, whatever `allowed` and `default_allowed` say."""
    return card.get("merge") is False


def kept_line(t, cfg: dict) -> str | None:
    """What `show`, the done message and the events say about a finished ticket that is not
    merged by the queue: why, and that its branch is kept. None for one that is merged."""
    card = json.loads(t["card"])
    if "merge" in ticket_allowed(cfg, card):
        return None
    why = words.say("notify.kept_comparison" if is_comparison(card) else "notify.kept_no_merge")
    return words.say("notify.kept", why=why, branch=t["branch"] or "-")


def _operation_in_progress(repo: str) -> str | None:
    """Which half-done merge, rebase, cherry-pick or revert the checkout is in, or None.
    The clean-checkout refusal used to catch these by their conflicted files; now that a
    dirty checkout is merged into, they are looked for by name and never merged into."""
    for marker, what in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
                         ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert")):
        path = _git(repo, "rev-parse", "--git-path", marker, check=False).strip()
        if path and (Path(path) if Path(path).is_absolute() else Path(repo) / path).exists():
            return what
    return None


#: How `_merge` says it brought the base in and wants the check to run before going on.
BASE_CHECK_HEAD = "merge held"


def remote_base(repo: str, base: str) -> tuple[str, str] | None:
    """(remote, branch) when `base` names a remote-tracking branch such as `origin/main`,
    else None. `cli.default_base` files tickets on one (#100): the checkout's own main follows
    it and is moved by its updater, so such a ticket lands by a push to the remote and never
    through the main checkout. A local branch that happens to carry that name is what git
    itself resolves the name to, so it stays a local base."""
    if "/" not in base:
        return None
    if subprocess.run(["git", "-C", repo, "show-ref", "--verify", "--quiet", f"refs/heads/{base}"],
                      capture_output=True).returncode == 0:
        return None
    # the longest remote name first: `a/b` is remote `a/b` before it is remote `a`
    for remote in sorted(_git(repo, "remote", check=False).split(), key=len, reverse=True):
        if base.startswith(remote + "/") and len(base) > len(remote) + 1:
            return remote, base[len(remote) + 1:]
    return None


def _landing_cancelled(conn, t) -> str | None:
    """Why landing `t` must stop after a lock release, or None while `t` still owns the landing."""
    if conn is None:
        return None
    cur = db.get(conn, t["id"])
    if cur is None:
        return "merge aborted: ticket is deleted"
    if cur["status"] in ("cancelled", "held"):
        return f"merge aborted: ticket is {cur['status']}"
    if cur["status"] != t["status"] or cur["stage"] != t["stage"]:
        return f"merge aborted: ticket moved to {cur['status']}/{cur['stage']}"
    return None


def uncommitted_files(wt: str) -> list[str]:
    """What the worktree holds that no commit on its branch does: changed, staged and new
    files, the ones git ignores left out. A new file counts as much as an edit: the check and
    the verifier ran with it there, and a merge, a push or the removal of the worktree would
    go on without it."""
    out = _git(wt, "status", "--porcelain", check=False)
    return [line[3:] for line in out.splitlines() if len(line) > 3]


def _uncommitted_refusal(wt: str) -> str | None:
    """The refusal of a landing whose worktree has work outside commits, naming it; None when
    every file the worker left is committed or ignored."""
    left = uncommitted_files(wt)
    if not left:
        return None
    more = f" and {len(left) - 5} more" if len(left) > 5 else ""
    return (f"merge skipped: worktree has uncommitted changes (worker left work outside commits: "
            f"{', '.join(left[:5])}{more})")


def _merge(conn, t, cfg: dict, allowed: list[str]) -> str:
    """Merge the ticket branch into base_branch in the main checkout. Only ever called after the
    independent verifier passed. Refuses (and says why) instead of touching a diverted repo, one
    in the middle of another operation, or a dirty file the merge would overwrite. A base that
    is a remote branch (`origin/main`) is published by a push instead (`_land_on_remote`)."""
    if conn is not None:
        cur = db.get(conn, t["id"])
        if cur is not None:
            t = cur
        else:
            conn = None
    red_check = _last_check_red(conn, t)
    if red_check is not None:
        return f"merge refused: the last mechanical check failed (exit {red_check[0]})"
    repo, base, branch = t["repo"], t["base_branch"], t["branch"]
    remote = remote_base(repo, base)
    if remote:
        return _land_on_remote(conn, t, cfg, *remote)
    head = _git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
    if head != base:
        return f"merge skipped: {repo} is on '{head}', not '{base}'"
    busy = _operation_in_progress(repo)
    if busy:
        return f"merge skipped: {repo} is in the middle of a {busy}"
    left = _uncommitted_refusal(t["worktree"])
    if left:
        return left

    held = _merge_base_into_branch(conn, t, cfg)
    _tx_begin(conn)
    if aborted := _landing_cancelled(conn, t):
        return aborted
    if held:
        return held

    # Uncommitted changes in the checkout used to be a refusal by themselves. On 8 Oct 2026
    # (night watch A17) a chat kept an unrelated file dirty in a checkout for hours and every
    # finished ticket of that repo sat in the merge wait for nothing: git merges around a dirty
    # file it does not touch and leaves it exactly as it was. So git is asked, and only its
    # own "would be overwritten" refusal — which it gives before writing anything, staged
    # changes included — counts as the checkout being busy. LC_ALL=C keeps that text English.
    mmsg = merge_message(repo, base, branch, t["id"])
    _tx_commit(conn)
    r = subprocess.run(["git", "-C", repo, "merge", "--no-ff", "--no-edit", "-m",
                        mmsg, branch], capture_output=True,
                       encoding="utf-8", errors="replace", env={**os.environ, "LC_ALL": "C"})
    if r.returncode != 0 and "would be overwritten by merge" in (r.stderr + r.stdout):
        _tx_begin(conn)
        if aborted := _landing_cancelled(conn, t):
            return aborted
        files = [l.strip() for l in (r.stderr + r.stdout).splitlines() if l.startswith(("\t", "  "))]
        return (f"merge skipped: {repo} has uncommitted changes the merge would overwrite"
                + (f" ({', '.join(files)})" if files else ""))
    if r.returncode != 0:
        files = _git(repo, "diff", "--name-only", "--diff-filter=U", check=False).split()
        subprocess.run(["git", "-C", repo, "merge", "--abort"], capture_output=True)
        _tx_begin(conn)
        if aborted := _landing_cancelled(conn, t):
            return aborted
        return (f"merge failed (aborted, {base} untouched): conflicts in "
                f"{', '.join(files) or (r.stderr or r.stdout).strip()[:200]}")
    _tx_begin(conn)
    if aborted := _landing_cancelled(conn, t):
        return aborted
    sha = _git(repo, "rev-parse", "--short", "HEAD").strip()
    msg = f"merged into {base} ({sha})"
    if "push" in allowed:
        _tx_commit(conn)
        p = subprocess.run(["git", "-C", repo, "push", "origin", base], capture_output=True,
                           encoding="utf-8", errors="replace")
        msg += "; pushed" if p.returncode == 0 else f"; push failed: {(p.stderr or p.stdout).strip()[:200]}"
        _tx_begin(conn)
        if aborted := _landing_cancelled(conn, t):
            return aborted
        if p.returncode == 0:
            _start_ci_watch(conn, t, cfg, _git(repo, "rev-parse", "HEAD").strip())
        return msg
    return msg


#: How long a repo's `settle_merge` command may take before the merge goes on without it. The
#: tick waits for it, so it is a script that ends in seconds, never a test run.
SETTLE_TIMEOUT = 300

#: The files that tell agents how to work. Two rules that contradict each other in different
#: lines are no conflict to git, and both would stand in the base afterwards.
RULE_FILES = re.compile(r"(^|/)(AGENTS|CLAUDE)\.md$|^\.claude/rules/.+\.md$")


def _rules_both_changed(wt: str, base: str) -> list[str]:
    """The rule files the base and the branch have both changed since they parted."""
    fork = _git(wt, "merge-base", base, "HEAD", check=False).strip()
    if not fork:
        return []
    ours, theirs = (
        {f for f in _git(wt, "diff", "--name-only", fork, tip, check=False).splitlines() if RULE_FILES.search(f)}
        for tip in ("HEAD", base))
    return sorted(ours & theirs)


def settle_merge_cmd(cfg: dict, repo: str, base: str) -> str | None:
    """The repo's `settle_merge` command for a merge of `base`, or None."""
    want = Path(repo).expanduser().resolve()
    for raw_repo, cmd in (cfg.get("settle_merge") or {}).items():
        if raw_repo and isinstance(cmd, str) and cmd.strip() and Path(raw_repo).expanduser().resolve() == want:
            return cmd.strip().replace("{base}", shlex.quote(base))
    return None


def _settle_merge(conn, t, cfg: dict, tip: str, back_to: str) -> bool:
    """Run the repo's own `settle_merge` in the worktree after a merge of the base, clean or not:
    what two branches always trip over (the next free number, a generated file) needs a script,
    not a round of an agent. True when it left the merge of `tip`, the base's commit, finished
    and committed, with what it said on the ticket; when it did not, the worktree is put back
    to `back_to` and it is as if it had never run."""
    wt, base = t["worktree"], t["base_branch"]
    cmd = settle_merge_cmd(cfg, t["repo"], tip)
    if not cmd:
        return False
    _tx_commit(conn)
    try:
        p = subprocess.Popen([*login_shell(), cmd], cwd=wt, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", start_new_session=True,
                             env=wrap.run_env({"env": _with_extra_path(cfg, {})}))
        try:
            said = p.communicate(timeout=SETTLE_TIMEOUT)[0]
        except subprocess.TimeoutExpired:
            # the whole group: a generator it started would hold the pipe open. Asked first,
            # so a git command in it takes its index.lock away
            os.killpg(p.pid, signal.SIGTERM)
            time.sleep(2)
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(p.pid, signal.SIGKILL)
            said = f"{p.communicate()[0]}\nstopped after {SETTLE_TIMEOUT} s"
        code = p.returncode
    except OSError as e:
        code, said = 1, repr(e)
    _tx_begin(conn)
    if _landing_cancelled(conn, t) is not None:
        if Path(wt).is_dir():
            _git(wt, "reset", "--hard", "--quiet", back_to, check=False)
        return False
    if (code == 0 and Path(wt).is_dir() and not _operation_in_progress(wt)
            and not _git(wt, "status", "--porcelain", check=False).strip()
            and not _git(wt, "log", "--oneline", f"HEAD..{tip}", check=False).strip()):
        if said.strip():
            db.event(conn, t["id"], "merge", f"`{cmd}`: {said.strip()[-1500:]}")
        return True
    if Path(wt).is_dir():
        _git(wt, "reset", "--hard", "--quiet", back_to, check=False)
    log(f"#{t['id']} `{cmd}` did not settle the merge of {base}: {' '.join(said.split())[-300:]}")
    return False


def _merge_base_into_branch(conn, t, cfg: dict) -> str | None:
    """Bring the base into the branch FIRST, in the worktree, where a conflict costs the base
    nothing. A ticket that ran for hours is usually only behind, and resolving that here is
    what makes the merge into the base a formality. Only a real textual conflict survives,
    and it survives in the worktree, named — not as a blind "merge failed" against main.

    None when the merge into the base may go on (nothing to bring in, or brought in and there
    is no check to run); otherwise the outcome `_merge` returns: the conflict, with the
    worktree as it was, or BASE_CHECK_HEAD."""
    base, branch, wt = t["base_branch"], t["branch"], t["worktree"]
    if not _git(wt, "log", "--oneline", f"HEAD..{base}", check=False).strip():
        return None
    # Rules both sides changed are read by somebody before they stand side by side: the same
    # merge-only round as for a conflict, once per base, and never a reason not to land.
    rules = _rules_both_changed(wt, base)
    if rules:
        outcome = (f"merge blocked: {base} moved on and changed the same rules as the branch, which can "
                   f"conflict without git saying so, in {', '.join(rules)}; {base} untouched")
        if _may_merge_round(t, outcome):
            return outcome
    before = _git(wt, "rev-parse", "HEAD").strip()
    tip = _git(wt, "rev-parse", f"{base}^{{commit}}").strip()   # a fetch may move the name meanwhile
    r = subprocess.run(["git", "-C", wt, "merge", "--no-ff", "--no-edit",
                        "-m", f"Merge branch '{base}' into {branch}", tip],
                       capture_output=True, encoding="utf-8", errors="replace")
    files = _git(wt, "diff", "--name-only", "--diff-filter=U", check=False).splitlines()
    if r.returncode == 0:
        _settle_merge(conn, t, cfg, tip, _git(wt, "rev-parse", "HEAD").strip())
        if aborted := _landing_cancelled(conn, t):
            return aborted
    elif not (files and _settle_merge(conn, t, cfg, tip, before)):
        if aborted := _landing_cancelled(conn, t):
            return aborted
        subprocess.run(["git", "-C", wt, "merge", "--abort"], capture_output=True)
        return (f"merge blocked: {base} moved on and conflicts with the branch in "
                f"{', '.join(files) or 'files git did not name'}; {base} untouched")
    # The verifier and the check passed the branch, not the branch plus what landed on
    # the base since: two changes that merge cleanly can still break each other, and on
    # 8 Oct 2026 (night watch A8) that combined tree went into the base unchecked. So
    # the ticket's own verify_cmd runs on it first, as an ordinary check stage.
    if json.loads(t["card"]).get("verify_cmd"):
        return f"{BASE_CHECK_HEAD}: {base} merged into the branch; re-running the check first"
    return None


# ---------------------------------------------------------------- landing on a remote branch
#
# PR #100 (6 Dec 2026) files a ticket on what the checkout's main follows, `origin/main`,
# because a merge into the local main of a checkout that follows a remote sat there unpushed
# and held every later update of it. `_merge` then refused every such ticket ("is on 'main',
# not 'origin/main'"), the held-checkout push told the owner the checkout was on another
# branch, and #22 and #11 were landed by hand. A remote base is never merged into the main
# checkout: the fresh remote branch is merged into the ticket branch in the worktree (the
# same step and the same re-check as a local base), and the verified head is pushed to the
# remote as a fast-forward. The checkout's updater fast-forwards the live checkout from there.

#: How long one fetch or push of the base may take before the merge counts as failed. A push
#: runs the repo's pre-push hook too (Divan's scans the pushed commit: 12 s on a quiet Mac).
REMOTE_GIT_TIMEOUT = 300

#: How many pushes one `_merge` makes when each finds the remote moved on meanwhile. With a
#: verify_cmd the first such find already goes back to the check; this only bounds a card
#: without one against a remote that keeps moving.
REMOTE_PUSH_TRIES = 3


def _remote_git(wt: str, *args: str) -> tuple[int, str]:
    """A network git command in the worktree: (exit code, what it said, on one line). Never
    raises; a hung remote is a failure after REMOTE_GIT_TIMEOUT. LC_ALL=C keeps it English.
    Of a refusal by the remote, only its verdict is kept — the `! [rejected] ... (fetch first)`
    line and what the remote said; otherwise (a local pre-push hook, a fetch) everything but
    the `To <url>` line and git's hints."""
    try:
        r = subprocess.run(["git", "-C", wt, *args], capture_output=True, encoding="utf-8", errors="replace",
                           timeout=REMOTE_GIT_TIMEOUT, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, repr(e)[:200]
    lines = [l.strip() for l in (r.stderr + "\n" + r.stdout).splitlines() if l.strip()]
    said = ([l for l in lines if l.startswith(("!", "remote:"))]
            or [l for l in lines if not l.startswith(("hint:", "To "))])
    return r.returncode, " ".join("; ".join(said).split())[:300]


def _fetch_base(wt: str, remote: str, rbranch: str) -> str | None:
    """Bring `<remote>/<rbranch>` up to date with the remote. None when it is; else why not.
    Only the remote-tracking ref and the shared object store are written, never the main
    checkout's HEAD, index, files or branches. Tried twice: the checkout's updater fetches
    into the same refs, and a lock it holds for a moment is not a reason to stop."""
    err = None
    for attempt in range(2):
        code, out = _remote_git(wt, "fetch", "--quiet", "--no-tags", remote,
                                f"+refs/heads/{rbranch}:refs/remotes/{remote}/{rbranch}")
        if code == 0:
            return None
        err = out or f"exit {code}"
        if attempt == 0:
            time.sleep(1)
    return err


def merge_message(repo: str, base: str, branch: str, tid: int) -> str:
    """The merge commit's message: the worker's first commit subject, which is written in
    `artifact_language`, never the ticket's title, which is in the owner's language."""
    first = _git(repo, "log", "--reverse", "--no-merges", "--format=%s", f"{base}..{branch}",
                 check=False).strip().splitlines()
    return f"Merge ustabasi #{tid}: {first[0]}" if first else f"Merge ustabasi #{tid}"


def _land_on_remote(conn, t, cfg: dict, remote: str, rbranch: str) -> str:
    """`_merge` for a base that is a remote branch: fetch it, merge it into the branch in the
    worktree (re-checking a moved base like any other), and push the verified head to the
    remote as a fast-forward. A push refused because the remote moved on in between is never
    forced: the new remote head goes through the same merge and check before another push."""
    red_check = _last_check_red(conn, t)
    if red_check is not None:
        return f"merge refused: the last mechanical check failed (exit {red_check[0]})"
    wt, base = t["worktree"], t["base_branch"]
    left = _uncommitted_refusal(wt)
    if left:
        return left
    _tx_commit(conn)
    err = _fetch_base(wt, remote, rbranch)
    _tx_begin(conn)
    if aborted := _landing_cancelled(conn, t):
        return aborted
    if err:
        return f"merge failed ({base} untouched): could not fetch {base}: {err}"
    for _ in range(REMOTE_PUSH_TRIES):
        held = _merge_base_into_branch(conn, t, cfg)
        _tx_begin(conn)
        if aborted := _landing_cancelled(conn, t):
            return aborted
        if held:
            return held
        head = _git(wt, "rev-parse", "HEAD").strip()
        _tx_commit(conn)
        code, refused = _remote_git(wt, "push", remote, f"{head}:refs/heads/{rbranch}")
        _tx_begin(conn)
        if aborted := _landing_cancelled(conn, t):
            return aborted
        if code == 0:
            # the push moved <remote>/<rbranch> here too, so `branch_merged` and the
            # worktree's removal see the ticket in its base without another fetch
            _start_ci_watch(conn, t, cfg, head)
            return (f"merged into {base} ({head[:7]}): pushed to {remote} as a fast-forward; "
                    f"the main checkout is left to its updater")
        _tx_commit(conn)
        err = _fetch_base(wt, remote, rbranch)
        _tx_begin(conn)
        if aborted := _landing_cancelled(conn, t):
            return aborted
        if err:
            return (f"merge failed ({base} untouched): {remote} refused the push ({refused}) "
                    f"and {base} could not be fetched again: {err}")
        if subprocess.run(["git", "-C", wt, "merge-base", "--is-ancestor", base, "HEAD"],
                          capture_output=True).returncode == 0:
            # the remote has not moved past the branch: it refused for a reason of its own
            return f"merge failed ({base} untouched): {remote} refused the push: {refused}"
        db.event(conn, t["id"], "merge", f"push to {base} refused, {base} moved on meanwhile ({refused}); "
                                         f"merging it in again, never forcing")
        log(f"#{t['id']} {base} moved on during the push; merging it in again")
    return f"merge failed ({base} untouched): {base} moved on during each of {REMOTE_PUSH_TRIES} pushes"


def _hand_merge_cmd(t) -> str:
    """The command an escalation offers for doing the merge by hand. For a remote base it
    works in the ticket's worktree and pushes, like the queue does: never the main checkout."""
    remote = remote_base(t["repo"], t["base_branch"])
    if not remote:
        return f"git -C {t['repo']} merge --no-ff {t['branch']}"
    name, rbranch = remote
    wt = t["worktree"]
    if not wt:
        return f"git -C {t['repo']} push {name} {t['branch']}:{rbranch}"
    return f"git -C {wt} pull --no-rebase {name} {rbranch} && git -C {wt} push {name} HEAD:{rbranch}"


# ---------------------------------------------------------------- CI after a pushed merge
#
# Night watch A10 (10 Oct 2026): a ticket whose card allowed `push` merged, pushed, said ✅,
# and the CI run of that push went red with nobody looking. The ticket is still done — the
# verifier passed it and the base has it — but the owner should hear that the base is red, once,
# naming the workflow. The watch is a few columns on the ticket and one `gh run list` per
# tick: a tick never waits for CI, it only asks how far it has got.

#: Conclusions that count as red. GitHub has a few more ways to say "it did not pass" than
#: failure and cancelled, and each of them leaves the base just as unverified.
CI_RED = ("failure", "cancelled", "timed_out", "startup_failure")

#: What GitHub's check-run annotations say when Actions refuses to start any job for billing,
#: a failed payment, a spending limit or exhausted minutes. Such runs finish in seconds as
#: `conclusion="failure"` with zero job steps rather than `startup_failure`.
_GITHUB_BILLING_REFUSAL = re.compile(
    r"account payments have failed"
    r"|spending limit"
    r"|billing\s*(?:&|and)\s*plans"
    r"|job was not started because[^\n]*(?:payment|billing|spending|minutes|quota|disabled)",
    re.IGNORECASE,
)

#: Lines in a local CI log that name an actual failing test case or assertion, as opposed to
#: Docker, colima or an e2e backend failing during start-up before any test ran.
LOCAL_CI_TEST_FAILURE_RE = re.compile(
    r"^FAIL(?::|\s)\S"
    r"|^FAILED\b"
    r"|\b[1-9]\d*\s+failed\b"
    r"|^\s*✕\s"
    r"|^\s*\d+\)\s+\[[^\]]+\]\s+›",
    re.MULTILINE,
)

#: Signatures of stack/container/Docker infrastructure breaking during local CI start-up under
#: machine load (colima socket recreated mid-run, Docker daemon unreachable, testcontainers or
#: Keycloak failing to resolve or reach its database container before tests run).
LOCAL_CI_INFRA_RE = re.compile(
    r"Cannot connect to the Docker daemon"
    r"|Is the docker daemon running"
    r"|Error while fetching server API version"
    r"|docker\.errors\.DockerException"
    r"|colima[^\n]*(?:docker\.sock|socket|Connection refused|No such file|aborted|reset)"
    r"|docker\.sock[^\n]*(?:No such file|Connection refused|aborted|reset|FileNotFoundError|ConnectionRefusedError)"
    r"|ContainerStartupException"
    r"|(?:backend|e2e[_ -]?stack|next start):\s+(?:exited with|not ready after)[^\n]*"
    r"|Keycloak (?:exited during start-up|not ready after)[^\n]*"
    r"|UnknownHostException:\s*[A-Za-z0-9_.-]+"
    r"|could not translate host name\s+\"[^\"]+\"\s+to address[^\n]*"
    r"|Temporary failure in name resolution"
    r"|failed to bind host port[^\n]*address already in use",
    re.IGNORECASE,
)

#: How long an infra-failure retry waits on external load alone once no queue run is active.
LOCAL_CI_QUIET_MAX_WAIT_SECONDS = 3600


def _cmd_label(cmd: str | list[str]) -> str:
    return " ".join(str(c) for c in cmd) if isinstance(cmd, list) else str(cmd).strip()


def local_cis(cfg: dict) -> list[dict]:
    """Every per-repo `local_ci` entry configured, in config order."""
    only_set = {Path(p).expanduser().resolve() for p in (cfg.get("local_ci_only") or []) if p}
    out = []
    for raw_repo, raw in (cfg.get("local_ci") or {}).items():
        if not raw_repo or not raw:
            continue
        only = False
        if isinstance(raw, dict):
            cmd = raw.get("cmd")
            only = bool(raw.get("only") or raw.get("always") or raw.get("mode") == "only")
        else:
            cmd = raw
        if not cmd or (isinstance(cmd, str) and not cmd.strip()):
            continue
        resolved = Path(raw_repo).expanduser().resolve()
        out.append({
            "repo": str(resolved),
            "name": resolved.name,
            "cmd": cmd.strip() if isinstance(cmd, str) else list(cmd),
            "label": _cmd_label(cmd),
            "only": only or (resolved in only_set),
        })
    return out


def local_ci_for(cfg: dict, repo: str) -> dict | None:
    """The configured local CI entry for `repo`, or None."""
    try:
        want = Path(repo).expanduser().resolve()
    except OSError:
        return None
    return next((entry for entry in local_cis(cfg) if Path(entry["repo"]) == want), None)


def _local_ci_key(repo: str) -> str:
    return f"local_ci:{Path(repo).expanduser().resolve()}"


def _local_ci_state(conn, repo: str) -> dict:
    try:
        raw = json.loads(db.meta_get(conn, _local_ci_key(repo)) or "{}")
    except ValueError:
        raw = {}
    return {
        "pending": [],
        "running": None,
        "runs": 0,
        "last_sha": None,
        "wait_quiet": False,
        "quiet_since": None,
        "infra_retried": False,
        # what the last finished run tested and how it ended (`ustabasi ls` shows it)
        "last_run": None,
        # the look at the remote main for pushes outside the queue (`_check_outside_pushes`):
        # when it last looked, the sha it saw and since when, the sha it settled, the baseline
        "outside": {},
        **raw,
    }


def _save_local_ci_state(conn, repo: str, st: dict) -> None:
    db.meta_set(conn, _local_ci_key(repo), json.dumps(st, ensure_ascii=False))


def _all_local_ci_states(conn, cfg: dict) -> list[tuple[str, dict]]:
    """(resolved_repo, state) for every configured or persisted `local_ci:*` state."""
    repos: list[str] = []
    seen: set[str] = set()
    for entry in local_cis(cfg):
        if entry["repo"] not in seen:
            seen.add(entry["repo"])
            repos.append(entry["repo"])
    for row in conn.execute("SELECT key FROM meta WHERE key LIKE 'local_ci:%' ORDER BY key").fetchall():
        repo = row["key"].split(":", 1)[1]
        if repo and repo not in seen:
            seen.add(repo)
            repos.append(repo)
    return [(repo, _local_ci_state(conn, repo)) for repo in repos]


def _local_ci_tickets(conn, cfg: dict) -> set[int]:
    """Ticket ids already handed over to local CI (pending or running), so `_check_ci` does
    not keep polling GitHub for them."""
    tids: set[int] = set()
    for _, st in _all_local_ci_states(conn, cfg):
        for item in st.get("pending") or []:
            if item.get("ticket"):
                tids.add(int(item["ticket"]))
        for tid in (st.get("running") or {}).get("tickets") or []:
            tids.add(int(tid))
    return tids


def running_local_ci_count(conn, cfg: dict | None = None) -> int:
    """How many repos have a local CI process running right now (each counts as one slot)."""
    cfg = cfg or {}
    n = 0
    for _, st in _all_local_ci_states(conn, cfg):
        run = st.get("running")
        if run and _pid_alive(run.get("pid")):
            n += 1
    return n


def local_ci_infra_failure(output: str, *, timed_out: bool = False) -> str | None:
    """Short description when `output` is a Docker/stack start failure with no failing test,
    or None when a real test failed (or the failure is ordinary code/lint/typecheck breakage)."""
    text = output or ""
    if LOCAL_CI_TEST_FAILURE_RE.search(text):
        return None
    m = LOCAL_CI_INFRA_RE.search(text)
    if m:
        hit = " ".join(m.group(0).split())[:120]
        return hit
    if timed_out:
        return "timed out under load before any test failed"
    return None


def _github_slug(repo: str) -> str | None:
    """owner/name of the repo's origin when it is on GitHub, else None."""
    url = _git(repo, "remote", "get-url", "origin", check=False).strip()
    m = re.search(r"github\.com[:/]+([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else None


def _gh(cfg: dict) -> str | None:
    return shutil.which(str(cfg.get("gh_bin") or "gh"))


def _gh_api_json(gh: str, endpoint: str, cwd: str):
    """Call `gh api <endpoint>` and return parsed JSON, or None on error."""
    try:
        r = subprocess.run([gh, "api", endpoint], capture_output=True, text=True, timeout=60, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"gh api {endpoint}: {e!r}")
        return None
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout or "null")
    except ValueError:
        return None


def _github_billing_refusal(cfg: dict, repo: str, runs: list[dict]) -> str | None:
    """Inspect failed runs via `gh api` to tell a GitHub billing/spending-limit refusal
    (failed jobs with zero steps and a billing annotation) from a real workflow failure."""
    gh, slug = _gh(cfg), _github_slug(repo)
    if not (gh and slug):
        return None
    for run in runs:
        if run.get("conclusion") != "failure":
            continue
        rid = run.get("databaseId")
        if not rid:
            continue
        data = _gh_api_json(gh, f"repos/{slug}/actions/runs/{rid}/jobs", repo)
        jobs = (data.get("jobs") if isinstance(data, dict) else None) or []
        if any(j.get("conclusion") == "startup_failure" for j in jobs if isinstance(j, dict)):
            return "GitHub Actions ended with startup_failure"
        for job in jobs:
            if not isinstance(job, dict) or job.get("conclusion") != "failure":
                continue
            if job.get("steps"):
                # Steps executed on a runner: an actual step failed, not a start refusal.
                continue
            jid = job.get("id") or job.get("databaseId")
            if not jid:
                continue
            anns = _gh_api_json(gh, f"repos/{slug}/check-runs/{jid}/annotations", repo)
            for ann in anns if isinstance(anns, list) else ():
                if not isinstance(ann, dict):
                    continue
                blob = " ".join(str(ann.get(k) or "") for k in ("title", "message", "raw_details"))
                if _GITHUB_BILLING_REFUSAL.search(blob):
                    return "GitHub Actions refused to start jobs (billing/spending limit)"
    return None


def _github_cannot_run(cfg: dict, repo: str, runs: list[dict], mins: int, gh_failed: bool) -> str | None:
    """Why GitHub Actions could not run the CI of a commit of `repo` whose runs (from
    `_ci_runs`) are `runs`, or None when GitHub actually ran it."""
    if not runs:
        return (f"no GitHub Actions run seen in {mins} min"
                + (" (gh could not list the runs)" if gh_failed else ""))
    if any(r.get("conclusion") == "startup_failure" for r in runs):
        return "GitHub Actions ended with startup_failure"
    if any(r.get("conclusion") == "failure" for r in runs):
        return _github_billing_refusal(cfg, repo, runs)
    return None


def _queue_local_ci(conn, cfg: dict, lci: dict, t, sha: str, why: str, **extra) -> bool:
    """Hand a pushed commit to the repo's local CI queue; coalesces with any other pending
    merges of the same repo while a run is under way or gates hold. `t` is None for a commit
    pushed outside the queue: a ticketless item (`"source": "push"`, plus `extra`), of which
    a repo keeps one, the newest. True when something was queued."""
    st = _local_ci_state(conn, lci["repo"])
    if t is None:
        running = st.get("running") or {}
        if running.get("sha") == sha or any(it.get("sha") == sha for it in st["pending"]):
            return False
        # the newest push covers an older one still waiting: one ticketless item per repo, last
        st["pending"] = [it for it in st["pending"] if it.get("ticket")]
        st["pending"].append({"ticket": None, "sha": sha, "why": why, "source": "push", **extra})
        _save_local_ci_state(conn, lci["repo"], st)
        behind = f" behind running {running['sha'][:10]}" if running.get("sha") else ""
        reason = f" (ran locally: {extra['reason']})" if extra.get("reason") else ""
        log(f"local CI of {lci['name']}: {sha[:10]} {why}{reason}; queued (`{lci['label']}`){behind}")
        return True
    already = {int(it["ticket"]) for it in st["pending"] if it.get("ticket")}
    already |= {int(i) for i in (st.get("running") or {}).get("tickets") or []}
    if int(t["id"]) in already:
        return False
    st["pending"].append({"ticket": int(t["id"]), "sha": sha, "why": why})
    _save_local_ci_state(conn, lci["repo"], st)
    behind = (f" behind running {st['running']['sha'][:10]}"
              if st.get("running") else "")
    db.event(conn, t["id"], "ci", f"{why}; queued for local CI (`{lci['label']}`){behind}")
    log(f"#{t['id']} {why}; queued for local CI (`{lci['label']}`) on {sha[:10]}{behind}")
    return True


def _start_ci_watch(conn, t, cfg: dict, sha: str) -> None:
    """Begin watching the CI of a pushed merge, or queue local CI right away when the repo is
    configured local-only (or has `local_ci` without GitHub CLI/remote). Silent when there is
    nothing to watch: no GitHub remote and no `local_ci`, no gh on this Mac, or a repo in
    `ci_watch_skip`. Never lets an error reach the merge that called it."""
    try:
        repo = Path(t["repo"]).expanduser().resolve()
        if any(Path(p).expanduser().resolve() == repo for p in cfg.get("ci_watch_skip") or []):
            return
        lci = local_ci_for(cfg, t["repo"])
        has_gh = bool(_gh(cfg) and _github_slug(t["repo"]))
        if lci and (lci["only"] or not has_gh):
            db.update(conn, t["id"], ci_sha=sha, ci_since=db.now(), ci_result=None)
            why = "configured local-only" if lci["only"] else "GitHub Actions unavailable here"
            _queue_local_ci(conn, cfg, lci, t, sha, why)
            return
        if not has_gh:
            return
        db.update(conn, t["id"], ci_sha=sha, ci_since=db.now(), ci_result=None)
        db.event(conn, t["id"], "ci", f"watching CI of {sha[:10]} for up to {cfg.get('ci_watch_minutes', 45)} min")
    except Exception as e:  # noqa: BLE001
        log(f"#{t['id']} could not start the CI watch: {e!r}")


def _ci_runs(cfg: dict, repo: str, sha: str, who: str = "") -> list[dict] | None:
    """The GitHub runs of commit `sha` of `repo`, newest run per workflow; None when gh could
    not say. `who` starts the log line (`#12` for a ticket's watch)."""
    gh, slug = _gh(cfg), _github_slug(repo)
    if not (gh and slug):
        return None
    who = f"{who} " if who else ""
    try:
        r = subprocess.run([gh, "run", "list", "--repo", slug, "--commit", sha, "--limit", "100",
                            "--json", "databaseId,workflowName,name,status,conclusion,url"],
                           capture_output=True, text=True, timeout=60, cwd=repo)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"{who}gh run list: {e!r}")
        return None
    if r.returncode != 0:
        log(f"{who}gh run list failed ({r.returncode}): {(r.stderr or r.stdout).strip()[:200]}")
        return None
    try:
        runs = json.loads(r.stdout or "[]")
    except ValueError:
        return None
    # a re-run is a second run of the same workflow; the newest one is the answer
    newest: dict[str, dict] = {}
    for run in sorted(runs, key=lambda x: x.get("databaseId") or 0):
        newest[run.get("workflowName") or run.get("name") or "?"] = run
    return [{**run, "workflow": wf} for wf, run in newest.items()]


def _cleanup_local_ci_run(repo: str, run: dict) -> None:
    """Stop any browsers or child processes left by a local CI run and delete its throwaway
    worktree and scratch directory. Never touches the live checkout."""
    pid = run.get("pid")
    if _pid_alive(pid):
        _kill_group(pid)
    wt = run.get("worktree") or ""
    scratch = run.get("scratch") or ""
    run_dir = run.get("run_dir") or ""
    paths = [p for p in (wt, scratch, run_dir) if p]
    browsers_file = Path(run_dir) / reap.BROWSERS_FILE if run_dir else None
    if paths and ((browsers_file and browsers_file.exists())
                  or db.now() - float(run.get("started") or 0) >= 3.0):
        try:
            procs = reap.snapshot()
            recorded = []
            if browsers_file and browsers_file.exists():
                for ln in browsers_file.read_text().splitlines():
                    try:
                        recorded.append(json.loads(ln))
                    except ValueError:
                        continue
            browsers = reap.own_browsers(procs, recorded, paths,
                                         started_after=float(run.get("started") or 0))
            if browsers:
                reap.stop(browsers)
            found = reap.matching(procs, paths)
            if found:
                reap.stop(found)
        except Exception as e:  # noqa: BLE001
            log(f"local CI process sweep for {repo}: {e!r}")
    if wt:
        try:
            remove_worktree(repo, wt)
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(wt, ignore_errors=True)
        _git(repo, "worktree", "prune", check=False)
    if scratch:
        shutil.rmtree(scratch, ignore_errors=True)


def _record_local_ci_outcome(conn, repo: str, st: dict, run: dict, conclusion: str,
                             out_log: Path) -> None:
    """Write `ci_result` and `ci` events on every covered ticket and ring one red CI bell
    when `conclusion` is red: the ticket bell when the run covered a ticket (listing the
    commits pushed outside the queue it covered too), else one ticketless bell for the
    commits pushed outside the queue."""
    tids = [int(i) for i in (run.get("tickets") or [])]
    pushes = list(run.get("pushes") or [])
    cmd = run.get("cmd") or "local"
    why = run.get("why") or "local fallback"
    sha = run.get("sha") or ""
    commit_range = run.get("range")
    st["running"] = None
    st["last_sha"] = sha or st.get("last_sha")
    st["last_run"] = {"sha": sha, "conclusion": conclusion, "at": db.now(), "tickets": tids,
                      "pushed": bool(pushes), "range": commit_range, "log": str(out_log)}
    _save_local_ci_state(conn, repo, st)

    entry = {
        "workflow": f"local ({cmd})",
        "conclusion": conclusion,
        "local": True,
        "cmd": cmd,
        "why": why,
        "tested_sha": sha,
        "log": str(out_log),
    }
    if commit_range:
        entry["range"] = commit_range
    range_note = f", commits {commit_range}" if commit_range else ""
    for tid in tids:
        db.update(conn, tid, ci_result=[entry])
        db.event(conn, tid, "ci",
                 f"local ({cmd}): {conclusion} (ran locally: {why}; tested {sha[:10]}{range_note})")
    covers = [f"#{i}" for i in tids] + ([OUTSIDE_PUSH_WHY] if pushes else [])
    log(f"local CI ({cmd}) of {Path(repo).name} at {sha[:10]} ({', '.join(covers)}): {conclusion}")

    if conclusion not in CI_RED:
        return
    # the commits since the last tested one that no ticket of the queue landed: a ticket's
    # landing can bring in what a chat pushed just before it, and that is named too
    outside = _outside_commit_lines(conn, repo, run.get("from_sha"), sha) if sha else ""
    if not tids:
        if pushes:
            _ring_outside_red(conn, repo, run, conclusion, out_log, outside)
        return
    newest = db.get(conn, tids[-1])
    if newest is None:
        return
    word = _ci_word(conclusion)
    covered = ""
    if len(tids) > 1 or commit_range:
        parts = [", ".join(f"#{i}" for i in tids)]
        if commit_range:
            parts.append(words.say("notify.ci_commits", range=commit_range))
        covered = words.say("notify.ci_covering", what="; ".join(parts))
    notify.send(
        f"#{newest['id']} 🔴 {newest['title']}{covered} — "
        + words.say("notify.ci_red_local", base=newest["base_branch"], cmd=cmd, word=word, why=why, log=out_log)
        + (f"\n{outside}" if outside else "")
        + f"\n\n{notify.detail_line(newest['id'])}",
        conn=conn, ticket_id=newest["id"], kind="ci", title=newest["title"],
    )


def _ring_outside_red(conn, repo: str, run: dict, conclusion: str, out_log: Path, outside: str) -> None:
    """The one red `ci` bell of a local run that covered only commits pushed outside the
    queue: no ticket to name, so it names the repo, the range, those commits, the command
    and the log."""
    name = Path(repo).name
    sha = run.get("sha") or ""
    from_sha = run.get("from_sha")
    commit_range = (f"{from_sha[:10]}..{sha[:10]}" if from_sha and from_sha != sha
                    else run.get("range") or sha[:10])
    reason = next((it.get("reason") for it in reversed(run.get("pushes") or []) if it.get("reason")),
                  None) or run.get("why") or OUTSIDE_PUSH_WHY
    notify.send(
        f"🔴 {name} — "
        + words.say("notify.ci_red_outside", branch=OUTSIDE_PUSH_BRANCH, repo=name, range=commit_range,
                    cmd=run.get("cmd") or "local", word=_ci_word(conclusion), reason=reason, log=out_log)
        + (f"\n{outside}" if outside else ""),
        conn=conn, ticket_id=None, kind="ci", title=f"{name}: {OUTSIDE_PUSH_BRANCH}",
    )


def _reap_local_ci(conn, cfg: dict) -> None:
    """Reap finished, vanished or timed-out local CI runs; retry once on a quieter machine
    when Docker/stack infra broke before any test failed."""
    ceiling_min = float((cfg.get("max_runtime_minutes") or {}).get("local_ci", 120))
    for repo, st in _all_local_ci_states(conn, cfg):
        run = st.get("running")
        if not run:
            continue
        try:
            run_dir = Path(run["run_dir"])
            exit_file = run_dir / "exit.code"
            timed_out = False
            if exit_file.exists():
                code: int | None = int(exit_file.read_text().strip() or "1")
            elif not _pid_alive(run.get("pid")):
                code = None
            elif ceiling_min >= 0 and db.now() - float(run.get("started") or 0) > ceiling_min * 60:
                _kill_group(run["pid"])
                code = None
                timed_out = True
            else:
                continue

            out = _check_output(run_dir)
            _cleanup_local_ci_run(repo, run)

            if code == 0:
                _record_local_ci_outcome(conn, repo, st, run, "success", run_dir / "stdout.log")
                continue

            infra_why = (None if run.get("infra_retry")
                         else local_ci_infra_failure(out, timed_out=timed_out))
            if infra_why:
                requeued = []
                existing = {int(it["ticket"]) for it in (st.get("pending") or []) if it.get("ticket")}
                for tid in run.get("tickets") or []:
                    if int(tid) in existing:
                        continue
                    row = db.get(conn, int(tid))
                    requeued.append({
                        "ticket": int(tid),
                        "sha": (row["ci_sha"] if row and row["ci_sha"] else run["sha"]),
                        "why": run["why"],
                    })
                    db.event(conn, int(tid), "ci",
                             f"local ({run['cmd']}) hit a stack/infra start failure ({infra_why}); "
                             "retrying once when the machine is quiet")
                # a push outside the queue the run covered goes back too, unless a newer one
                # is already waiting (it covers this one)
                if not any(not it.get("ticket") for it in (st.get("pending") or [])):
                    requeued += [dict(it) for it in (run.get("pushes") or [])][-1:]
                st["pending"] = requeued + list(st.get("pending") or [])
                st["running"] = None
                st["wait_quiet"] = True
                st["quiet_since"] = db.now()
                st["infra_retried"] = True
                _save_local_ci_state(conn, repo, st)
                log(f"local CI ({run['cmd']}) of {Path(repo).name} hit infra failure ({infra_why}); "
                    "queued one quiet-machine retry")
                continue

            conclusion = "timed_out" if timed_out else "failure"
            _record_local_ci_outcome(conn, repo, st, run, conclusion, run_dir / "stdout.log")
        except Exception as e:  # noqa: BLE001
            log(f"error while reaping local CI for {repo}: {e!r}")


def _local_ci_quiet_hold(conn, cfg: dict, repo: str, st: dict, load: float) -> str | None:
    """Why an infra-failure local CI retry must keep waiting for a quieter machine, or None."""
    active_tickets = [t for t in db.all_tickets(conn, ("running",))
                      if t["stage"] in LOAD_GATED_STAGES]
    if active_tickets:
        ids = ", ".join(f"#{t['id']}" for t in active_tickets)
        return f"local CI retry of {Path(repo).name} waits for quiet machine ({ids} running)"
    for other_repo, other_st in _all_local_ci_states(conn, cfg):
        if other_repo != repo and (other_st.get("running") or {}).get("pid") and _pid_alive(other_st["running"]["pid"]):
            return f"local CI retry of {Path(repo).name} waits for {Path(other_repo).name} local CI"
    per_core = float(cfg.get("max_load_per_core") or 0)
    if per_core > 0:
        cores = os.cpu_count() or 1
        quiet_limit = min(per_core, 1.0) * cores
        waited = db.now() - float(st.get("quiet_since") or db.now())
        if load >= quiet_limit and waited < LOCAL_CI_QUIET_MAX_WAIT_SECONDS:
            return (f"local CI retry of {Path(repo).name} waits for quiet machine "
                    f"(load {load:.1f} >= {quiet_limit:.0f})")
    return None


def _ensure_commit_present(repo: str, sha: str) -> None:
    """Make sure `sha` is in `repo`'s object store before detaching a throwaway worktree at it.
    Only fetches into the shared object store/remote refs, never touches `repo`'s HEAD or files."""
    if subprocess.run(["git", "-C", repo, "cat-file", "-e", f"{sha}^{{commit}}"],
                      capture_output=True).returncode == 0:
        return
    subprocess.run(["git", "-C", repo, "fetch", "--quiet", "--no-tags", "origin"],
                   capture_output=True, timeout=REMOTE_GIT_TIMEOUT)


def _start_local_ci(conn, cfg: dict, lci: dict, st: dict) -> bool:
    """Detach a throwaway worktree at the newest pending commit of `lci['repo']` and spawn
    `lci['cmd']` under `nice` and `ustabasi.wrap`. Coalesces all pending merges of this repo,
    and the commits pushed outside the queue (a ticketless item) with them."""
    items = list(st.get("pending") or [])
    if not items:
        return False
    repo = lci["repo"]
    tickets = [it for it in items if it.get("ticket")]
    pushes = [it for it in items if not it.get("ticket")]
    tids = [int(it["ticket"]) for it in tickets]
    sha = items[-1]["sha"]
    if pushes and tickets:
        # a ticket whose GitHub watch gave up can be handed over after a push outside the
        # queue that already sits on top of it: the run is on the commit that has them all
        top = next((it["sha"] for it in reversed(items)
                    if all(o["sha"] == it["sha"] or _is_ancestor(repo, o["sha"], it["sha"]) for o in items)),
                   None)
        sha = top or sha
    # a run covering a ticket says why the ticket's CI ran here, not why a push did
    why = (tickets or items)[-1]["why"]
    first_sha = items[0]["sha"]
    parent_first = _git(repo, "rev-parse", "--verify", "--quiet", f"{first_sha}^1", check=False).strip()
    from_sha = (st.get("last_sha") or next((it["from"] for it in pushes if it.get("from")), None)
                or parent_first or None)
    # a push outside the queue always names the range since the last tested commit: those
    # are the commits nobody else tested
    if (len(items) > 1 or (from_sha and from_sha != sha and first_sha != sha)
            or (pushes and from_sha and from_sha != sha)):
        base_for_range = from_sha if (from_sha and from_sha != sha) else first_sha
        commit_range: str | None = f"{base_for_range[:10]}..{sha[:10]}"
    else:
        commit_range = None

    slug = db.slugify(lci["name"])
    p = config.paths()
    wt = p["worktrees"] / f"ci-{slug}-{sha[:10]}"
    scratch = p["scratch"] / f"ci-{slug}-{sha[:10]}"
    run_dir = new_run_dir(p["runs"] / f"ci-{slug}", int(st.get("runs") or 0) + 1, "ci")
    was_infra_retry = bool(st.get("infra_retried"))

    if wt.exists():
        try:
            remove_worktree(repo, str(wt))
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(wt, ignore_errors=True)
    _git(repo, "worktree", "prune", check=False)

    try:
        _ensure_commit_present(repo, sha)
        _git(repo, "worktree", "add", "--detach", str(wt), sha)
        _link_worktree(repo, str(wt), cfg)
        (scratch / "tmp").mkdir(parents=True, exist_ok=True, mode=0o700)
        cmd = lci["cmd"]
        inner = [os.path.expanduser(c) for c in cmd] if isinstance(cmd, list) else [*login_shell(), cmd]
        nice = shutil.which("nice")
        argv = [nice, "-n", "10", *inner] if nice else inner
        env = _with_extra_path(cfg, {
            "USTABASI_LOCAL_CI": "1",
            "USTABASI_CI_SHA": sha,
            "USTABASI_RUN_DIR": str(run_dir),
            "USTABASI_TMP": str(scratch),
            "TMPDIR": str(scratch / "tmp") + "/",
        })
        spec: dict = {"argv": argv, "cwd": str(wt), "env": env, "watch_browsers": True}
        if cfg.get("nudge", True):
            spec["nudge"] = [sys.executable, "-m", "ustabasi.cli", "tick"]
        _write_private(run_dir / "cmd.json", json.dumps(spec, ensure_ascii=False))
        proc = subprocess.Popen(
            [sys.executable, "-m", "ustabasi.wrap", str(run_dir)],
            cwd=str(config.REPO_DIR),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=wrap.run_env({"env": {"PYTHONPATH": str(config.REPO_DIR)}}),
        )
    except Exception as e:  # noqa: BLE001
        _cleanup_local_ci_run(repo, {"worktree": str(wt), "scratch": str(scratch), "run_dir": str(run_dir)})
        err_log = run_dir / "stdout.log"
        err_log.write_text(f"could not start local CI on {sha}: {e!r}\n")
        st["pending"] = []
        st["wait_quiet"] = False
        st["quiet_since"] = None
        st["infra_retried"] = False
        _record_local_ci_outcome(conn, repo, st, {
            "tickets": tids, "pushes": pushes, "cmd": lci["label"], "why": why, "sha": sha,
            "from_sha": from_sha, "range": commit_range,
        }, "failure", err_log)
        return False

    run_record = {
        "pid": proc.pid,
        "run_dir": str(run_dir),
        "worktree": str(wt),
        "scratch": str(scratch),
        "tickets": tids,
        "pushes": pushes,
        "sha": sha,
        "from_sha": from_sha,
        "range": commit_range,
        "cmd": lci["label"],
        "why": why,
        "started": db.now(),
        "infra_retry": was_infra_retry,
    }
    st.update(pending=[], wait_quiet=False, quiet_since=None, infra_retried=False,
              runs=int(st.get("runs") or 0) + 1, running=run_record)
    _save_local_ci_state(conn, repo, st)

    extra = []
    if len(tids) > 1:
        extra.append("covers " + ", ".join(f"#{i}" for i in tids))
    if commit_range:
        extra.append(f"commits {commit_range}")
    if pushes:
        extra.append(OUTSIDE_PUSH_WHY)
    if was_infra_retry:
        extra.append("quiet-machine retry")
    note = f" ({'; '.join(extra)})" if extra else ""
    for tid in tids:
        db.event(conn, tid, "ci",
                 f"local CI (`{lci['label']}`) started on {sha[:10]} in {wt}{note}; "
                 f"log {run_dir / 'stdout.log'}")
    log(f"local CI (`{lci['label']}`) of {lci['name']} started on {sha[:10]} pid={proc.pid}{note}")
    return True


def _start_pending_local_ci(conn, cfg: dict, *, running: int, load: float,
                            held: list[str] | None = None) -> int:
    """Start at most one local CI run per repo for pending commits, after ticket stages have
    taken first pick of slots. Respects the build lock, `slots`, `load_gate`, and the quiet-
    machine wait of an infra retry."""
    held = held if held is not None else []
    for lci in local_cis(cfg):
        st = _local_ci_state(conn, lci["repo"])
        if st.get("running") or not st.get("pending"):
            continue
        if cfg.get("checks_wait_for_builds", True) and buildlock.holder() is not None:
            held.append(f"local CI ({lci['name']}) waits for a build")
            continue
        if st.get("wait_quiet"):
            hold = _local_ci_quiet_hold(conn, cfg, lci["repo"], st, load)
            if hold:
                held.append(hold)
                continue
        else:
            if running >= cfg["slots"]:
                held.append(f"local CI ({lci['name']}) waits for a free slot")
                break
            hold = load_gate(cfg, running, load)
            if hold:
                held.append(f"local CI ({lci['name']}): {hold}")
                continue
        if _start_local_ci(conn, cfg, lci, st):
            running += 1
    return running


# ---------------------------------------------------------------- pushes outside the queue
#
# On 22 Dec 2026 navi's last local CI ran on 8057056 (#267, green at 11:35); the 19 commits
# chats pushed to the same main after it, up to 963f6ead, never ran `make ci`: local CI was
# only ever queued from a ticket's own landing. Now every tick may also look at the remote
# main of each repo with `local_ci` (`git ls-remote`, at most every
# `outside_push_check_minutes`), and once main has stayed put for `outside_push_quiet_minutes`
# with commits on it that no ticket of this queue landed and nothing has tested or queued,
# hands its newest commit to the same local CI queue as a ticketless item. A repo whose CI
# GitHub runs gets that only when GitHub could not run it, by the same detection as a
# ticket's watch. The live checkout is only read: its remote ref is fetched, nothing else.

#: Why a ticketless local CI item is there.
OUTSIDE_PUSH_WHY = "pushed outside the queue"

#: The remote and branch whose pushes are looked at.
OUTSIDE_PUSH_REMOTE = "origin"
OUTSIDE_PUSH_BRANCH = "main"

#: How long the look at the remote may take before it counts as failed (it runs inside a tick).
OUTSIDE_PUSH_GIT_TIMEOUT = 60

#: How many commits pushed outside the queue a red bell lists by name; the rest are counted.
OUTSIDE_PUSH_LIST = 10


def _push_url(repo: str) -> str:
    """Where this queue's landings on `origin` are pushed (`git remote get-url --push`: the
    fetch URL unless a push URL is set). The remote main is read there, because that is
    where the commits it is compared with landed. "" when there is no such remote."""
    return _git(repo, "remote", "get-url", "--push", OUTSIDE_PUSH_REMOTE, check=False).strip()


def _remote_main_sha(repo: str, url: str) -> str | None:
    """The sha the remote main at `url` points at, by `git ls-remote`: nothing local is
    written. None when it cannot be read (no such branch, no network, a hung remote)."""
    ref = f"refs/heads/{OUTSIDE_PUSH_BRANCH}"
    try:
        r = subprocess.run(["git", "-C", repo, "ls-remote", "--quiet", url, ref],
                           capture_output=True, text=True, timeout=OUTSIDE_PUSH_GIT_TIMEOUT,
                           env={**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"local CI of {Path(repo).name}: could not read {OUTSIDE_PUSH_REMOTE}/{OUTSIDE_PUSH_BRANCH}: {e!r}")
        return None
    if r.returncode != 0:
        log(f"local CI of {Path(repo).name}: could not read {OUTSIDE_PUSH_REMOTE}/{OUTSIDE_PUSH_BRANCH}: "
            f"{' '.join((r.stderr or r.stdout).split())[:200]}")
        return None
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40,64}", parts[0]):
            return parts[0]
    return None


def _has_commit(repo: str, sha: str) -> bool:
    return subprocess.run(["git", "-C", repo, "cat-file", "-e", f"{sha}^{{commit}}"],
                          capture_output=True).returncode == 0


def _is_ancestor(repo: str, older: str, newer: str) -> bool:
    return subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", older, newer],
                          capture_output=True).returncode == 0


def _ticket_commits(repo: str, t, floor: str | None) -> set[str]:
    """The commits ticket `t`'s landing at `t['ci_sha']` brought into its base: the branch's
    own commits and the merge commits the queue made. A local base is landed by
    `git merge --no-ff` in the checkout, so the base before it is the merge's first parent. A
    remote base is landed by pushing the branch head, so the base before it is the second
    parent of the newest merge of the base into the branch on its first-parent line; with no
    such merge, the branch's first-parent line down to `floor` (which may count a commit the
    base already had before the branch started as the ticket's)."""
    head = t["ci_sha"]
    if remote_base(repo, t["base_branch"]) is None:
        parents = _git(repo, "rev-list", "--parents", "-n", "1", head, check=False).split()
        if len(parents) >= 3:
            return set(_git(repo, "rev-list", head, f"^{parents[1]}", check=False).split())
        return {head}
    chain = _git(repo, "rev-list", "--first-parent", "--parents", head,
                 *([f"^{floor}"] if floor else ["-n", "200"]), check=False).splitlines()
    for line in chain:
        parts = line.split()
        if len(parts) >= 3:
            return set(_git(repo, "rev-list", head, f"^{parts[2]}", check=False).split())
    return {line.split()[0] for line in chain if line.strip()} or {head}


def _outside_commits(conn, repo: str, base: str | None, sha: str) -> list[str]:
    """The commits of `base..sha` (newest first) that no ticket of this queue landed: the ones
    pushed to the base from anywhere else. `sha` alone when there is no `base` (or it is not
    in the object store any more)."""
    if base and not _has_commit(repo, base):
        base = None
    listed = (_git(repo, "rev-list", sha, f"^{base}", check=False).split() if base
              else [sha] if _has_commit(repo, sha) else [])
    if not listed:
        return []
    in_range = set(listed)
    want = Path(repo).expanduser().resolve()
    landed: set[str] = set()
    for t in conn.execute("SELECT * FROM tickets WHERE ci_sha IS NOT NULL").fetchall():
        if t["ci_sha"] not in in_range:
            continue
        try:
            if Path(t["repo"]).expanduser().resolve() != want:
                continue
        except OSError:
            continue
        landed |= _ticket_commits(repo, t, base)
    return [c for c in listed if c not in landed]


def _outside_commit_lines(conn, repo: str, base: str | None, sha: str) -> str:
    """The commits pushed outside the queue in `base..sha`, for a red bell: a heading, one
    `<short sha> <author> <subject>` line each for the newest OUTSIDE_PUSH_LIST, then how many
    more. "" when there are none."""
    try:
        shas = _outside_commits(conn, repo, base, sha)
    except Exception as e:  # noqa: BLE001  — a bell without the list beats no bell
        log(f"local CI of {Path(repo).name}: could not list the commits pushed outside the queue: {e!r}")
        return ""
    if not shas:
        return ""
    shown = _git(repo, "log", "--no-walk=unsorted", "--format=%h %an %s", *shas[:OUTSIDE_PUSH_LIST],
                 check=False).strip().splitlines()
    lines = [words.say("notify.ci_outside_commits"), *shown]
    if len(shas) > len(shown):
        lines.append(words.say("notify.more", n=len(shas) - len(shown)))
    return "\n".join(lines)


def _open_watch_shas(conn, repo: str) -> set[str]:
    """The shas whose own ticket CI watch is still open in `repo`: the ticket path covers them."""
    want = Path(repo).expanduser().resolve()
    out = set()
    for t in conn.execute("SELECT repo, ci_sha FROM tickets WHERE ci_sha IS NOT NULL "
                          "AND ci_since IS NOT NULL AND ci_result IS NULL").fetchall():
        try:
            if Path(t["repo"]).expanduser().resolve() == want:
                out.add(t["ci_sha"])
        except OSError:
            continue
    return out


def _check_outside_pushes(conn, cfg: dict) -> None:
    """Hand the newest commit pushed to a `local_ci` repo's remote main outside the queue to
    that repo's local CI queue (see the section comment above). At most one look per repo
    every `outside_push_check_minutes` (negative: never)."""
    every = float(cfg.get("outside_push_check_minutes", 10))
    if every < 0:
        return
    quiet = max(0.0, float(cfg.get("outside_push_quiet_minutes", 10))) * 60
    skip = set()
    for p in cfg.get("ci_watch_skip") or []:
        try:
            skip.add(Path(p).expanduser().resolve())
        except OSError:
            continue
    for lci in local_cis(cfg):
        if Path(lci["repo"]) in skip:
            continue
        try:
            _look_for_outside_push(conn, cfg, lci, every * 60, quiet)
        except Exception as e:  # noqa: BLE001
            log(f"local CI of {lci['name']}: error while looking for pushes outside the queue: {e!r}")


def _look_for_outside_push(conn, cfg: dict, lci: dict, every: float, quiet: float) -> None:
    repo = lci["repo"]
    st = _local_ci_state(conn, repo)
    seen = dict(st.get("outside") or {})
    now = db.now()
    if now - float(seen.get("looked") or 0) < every:
        return
    url = _push_url(repo)
    if not url:
        return                                  # no remote main to look at
    sha = _remote_main_sha(repo, url)
    seen["looked"] = now
    if sha and sha != seen.get("sha"):
        seen.update(sha=sha, since=now)

    def keep(**more) -> None:
        latest = _local_ci_state(conn, repo)
        latest["outside"] = {**seen, **more}
        _save_local_ci_state(conn, repo, latest)

    keep()
    if not sha or sha == seen.get("done"):
        return
    running = st.get("running") or {}
    pending = [it["sha"] for it in st.get("pending") or [] if it.get("sha")]
    tested = [x for x in (st.get("last_sha"), running.get("sha"), *pending) if x]
    if sha in tested or sha in _open_watch_shas(conn, repo):
        keep(done=sha)                          # tested, under way, queued, or a ticket's own watch
        return
    if any(_is_ancestor(repo, sha, x) for x in tested if _has_commit(repo, sha)):
        log(f"local CI of {lci['name']}: {OUTSIDE_PUSH_REMOTE}/{OUTSIDE_PUSH_BRANCH} went back to "
            f"{sha[:10]}, which is already covered; nothing to run")
        keep(done=sha)
        return
    base = (pending[-1] if pending else None) or running.get("sha") or st.get("last_sha") or seen.get("base")
    if not base:
        # nothing has ever been tested here: the first look is where the count starts from
        log(f"local CI of {lci['name']}: {OUTSIDE_PUSH_REMOTE}/{OUTSIDE_PUSH_BRANCH} is at {sha[:10]}; "
            f"pushes outside the queue after it run `{lci['label']}`")
        keep(done=sha, base=sha)
        return
    if seen["looked"] - float(seen.get("since") or now) < quiet:
        if seen.get("since") == now:            # still moving, or not seen standing still long enough
            log(f"local CI of {lci['name']}: {OUTSIDE_PUSH_REMOTE}/{OUTSIDE_PUSH_BRANCH} moved to {sha[:10]}; "
                f"queued for local CI once it stays there {quiet / 60:g} min, unless it is covered")
        return
    if not _has_commit(repo, sha):
        # the remote ref only, into its remote-tracking ref and the shared object store: never
        # the checkout's HEAD, index, branches or files, and no --prune
        code, said = _remote_git(repo, "fetch", "--quiet", "--no-tags", url,
                                 f"+refs/heads/{OUTSIDE_PUSH_BRANCH}:"
                                 f"refs/remotes/{OUTSIDE_PUSH_REMOTE}/{OUTSIDE_PUSH_BRANCH}")
        err = None if code == 0 else (said or f"exit {code}")
        if err or not _has_commit(repo, sha):
            log(f"local CI of {lci['name']}: could not fetch {sha[:10]} to look at it: {err or 'not there'}")
            return
    outside = _outside_commits(conn, repo, base, sha)
    if not outside:
        keep(done=sha)                          # every commit since `base` came from a ticket of the queue
        return
    if lci["only"] or not (_gh(cfg) and _github_slug(repo)):
        reason = "configured local-only" if lci["only"] else "GitHub Actions unavailable here"
    else:
        since = float(seen.get("since") or now)
        runs = _ci_runs(cfg, repo, sha, f"local CI of {lci['name']}:")
        watch = float(cfg.get("ci_watch_minutes", 45)) * 60
        if not ((runs and all(r.get("status") == "completed" for r in runs)) or now - since >= watch):
            return                              # GitHub still has time to run it
        reason = _github_cannot_run(cfg, repo, runs or [], int((now - since) // 60), runs is None)
        if not reason:
            log(f"local CI of {lci['name']}: GitHub ran CI of {sha[:10]} ({len(outside)} commit(s) "
                f"{OUTSIDE_PUSH_WHY}): "
                + ", ".join(f"{r['workflow']} {r.get('conclusion') or r.get('status')}" for r in runs or []))
            keep(done=sha)
            return
    _queue_local_ci(conn, cfg, lci, None, sha, OUTSIDE_PUSH_WHY, reason=reason,
                    commits=len(outside), **{"from": st.get("last_sha") or seen.get("base")})
    keep(done=sha)


def _check_ci(conn, cfg: dict) -> None:
    """One look per open watch, per tick. Reaps any running local CI first; for GitHub watches,
    over when every run is completed (and there is at least one) or when ci_watch_minutes has
    passed. When GitHub could not run CI and the repo declares `local_ci`, hands the commit to
    the local CI queue instead of reporting an unverified/billing-refused GitHub failure."""
    _reap_local_ci(conn, cfg)
    in_local = _local_ci_tickets(conn, cfg)
    for snap in conn.execute("SELECT * FROM tickets WHERE ci_since IS NOT NULL AND ci_result IS NULL").fetchall():
        if int(snap["id"]) in in_local:
            continue
        try:
            _tx_commit(conn)
            runs = _ci_runs(cfg, snap["repo"], snap["ci_sha"], f"#{snap['id']}")
            _tx_begin(conn)
            t = db.get(conn, snap["id"])
            if t is None or not t["ci_since"] or t["ci_result"] is not None:
                _tx_commit(conn)
                continue
            timed_out = db.now() - t["ci_since"] >= float(cfg.get("ci_watch_minutes", 45)) * 60
            done = bool(runs) and all(r.get("status") == "completed" for r in runs)
            if not (done or timed_out):
                _tx_commit(conn)
                continue
            gh_failed, runs = runs is None, runs or []
            mins = int((db.now() - t["ci_since"]) // 60)
            lci = local_ci_for(cfg, t["repo"])
            if lci:
                cannot_why = _github_cannot_run(cfg, t["repo"], runs, mins, gh_failed)
                if cannot_why:
                    _tx_begin(conn)
                    t = db.get(conn, snap["id"])
                    if t is not None and t["ci_since"] and t["ci_result"] is None:
                        _queue_local_ci(conn, cfg, lci, t, t["ci_sha"], cannot_why)
                    _tx_commit(conn)
                    continue
            result = []
            for r in runs:
                state = r.get("conclusion") if r.get("status") == "completed" else f"still {r.get('status')} after {mins} min"
                result.append({"workflow": r["workflow"], "conclusion": state or "?", "url": r.get("url")})
                db.event(conn, t["id"], "ci", f"{r['workflow']}: {state or '?'}")
            if not runs:
                db.event(conn, t["id"], "ci", f"no CI run seen for {t['ci_sha'][:10]} in {mins} min"
                         + (" (gh could not list the runs)" if gh_failed else ""))
            db.update(conn, t["id"], ci_result=result)
            red = [r for r in result if r["conclusion"] in CI_RED]
            log(f"#{t['id']} CI of {t['ci_sha'][:10]}: " + (", ".join(f"{r['workflow']} {r['conclusion']}" for r in result) or "no runs"))
            if red:
                names = ", ".join(f"{r['workflow']} ({_ci_word(r['conclusion'])})" for r in red)
                notify.send(f"#{t['id']} 🔴 {t['title']} — "
                            + words.say("notify.ci_red", base=t["base_branch"], names=names)
                            + f"\n\n{notify.detail_line(t['id'])}",
                            conn=conn, ticket_id=t["id"], kind="ci", title=t["title"])
        except Exception as e:  # noqa: BLE001
            log(f"#{snap['id']} error while watching CI: {e!r}")
        _tx_commit(conn)
    _tx_begin(conn)
    # after the watches, so a commit one of them just handed to local CI counts as queued
    _check_outside_pushes(conn, cfg)


def _ci_word(conclusion: str) -> str:
    """How a red conclusion reads in the message to the owner: the conclusion itself when
    there is no word for it."""
    key = f"notify.ci_{conclusion}"
    return words.say(key) if words.has(key) else conclusion


def _format_ci_entry(r: dict, sha: str) -> str:
    base = f"{r['workflow']} {r['conclusion']}"
    if not r.get("local"):
        return base
    parts = []
    if r.get("why"):
        parts.append(f"ran locally: {r['why']}")
    if r.get("range"):
        parts.append(f"commits {r['range']}")
    elif r.get("tested_sha") and r["tested_sha"][:10] != sha:
        parts.append(f"tested at {r['tested_sha'][:10]}")
    if r.get("conclusion") in CI_RED and r.get("log"):
        parts.append(f"log {r['log']}")
    return f"{base} ({'; '.join(parts)})" if parts else base


def ci_summary(t, conn=None) -> str | None:
    """One line for `show`: where the CI watch of this ticket stands, or None if it never had one."""
    keys = t.keys()
    if "ci_since" not in keys or not t["ci_since"]:
        return None
    sha = (t["ci_sha"] or "")[:10]
    if not t["ci_result"]:
        own = conn is None and "repo" in keys and bool(t["repo"])
        c = db.connect() if own else conn
        try:
            if c is not None and "repo" in keys and t["repo"]:
                st = _local_ci_state(c, t["repo"])
                run = st.get("running")
                if run and int(t["id"]) in {int(i) for i in (run.get("tickets") or [])}:
                    return (f"CI {sha}: running local `{run['cmd']}` ({run['why']}) "
                            f"since {notify.when(run['started'])}")
                item = next((it for it in (st.get("pending") or [])
                             if int(it.get("ticket") or 0) == int(t["id"])), None)
                if item:
                    lci = local_ci_for(config.load(), t["repo"])
                    cmd = lci["label"] if lci else "local"
                    state = "waiting for a quiet machine to retry" if st.get("wait_quiet") else "queued for"
                    return f"CI {sha}: {state} local `{cmd}` ({item['why']})"
        except Exception:  # noqa: BLE001
            pass
        finally:
            if own and c is not None:
                c.close()
        return f"CI {sha}: watching since {notify.when(t['ci_since'])}"
    result = json.loads(t["ci_result"])
    if not result:
        return f"CI {sha}: no run seen"
    red = any(r["conclusion"] in CI_RED for r in result)
    return (f"CI {sha}: {'RED' if red else 'ok'} — "
            + ", ".join(_format_ci_entry(r, sha) for r in result))


def local_ci_status_lines(conn, cfg: dict) -> list[str]:
    """Lines for `ustabasi ls`: active or queued per-repo local CI runs, and what the last
    finished run of each repo tested."""
    lines = []
    for lci in local_cis(cfg):
        st = _local_ci_state(conn, lci["repo"])
        run = st.get("running")
        if run:
            covers = [f"#{i}" for i in (run.get("tickets") or [])]
            covers += [OUTSIDE_PUSH_WHY] if run.get("pushes") else []
            lines.append(f"local CI: {lci['name']} running `{run['cmd']}` on {run['sha'][:10]}"
                         + (f" ({', '.join(covers)})" if covers else ""))
        if st.get("pending"):
            what = ", ".join(f"#{it['ticket']}" if it.get("ticket")
                             else f"{it['sha'][:10]} {it.get('why') or OUTSIDE_PUSH_WHY}"
                             for it in st["pending"])
            kind = "waiting for quiet machine" if st.get("wait_quiet") else "queued"
            lines.append(f"local CI: {lci['name']} {kind} (`{lci['label']}` for {what})")
        last = st.get("last_run")
        if not run and isinstance(last, dict) and last.get("sha"):
            verdict = "RED" if last.get("conclusion") in CI_RED else "ok"
            covers = [f"#{i}" for i in (last.get("tickets") or [])]
            covers += [OUTSIDE_PUSH_WHY] if last.get("pushed") else []
            detail = "; ".join(x for x in (", ".join(covers),
                                            f"commits {last['range']}" if last.get("range") else "",
                                            notify.when(float(last.get("at") or db.now()))) if x)
            lines.append(f"local CI: {lci['name']} last tested {last['sha'][:10]}: {verdict}"
                         + (f" ({detail})" if detail else ""))
    return lines


# ---------------------------------------------------------------- the automatic merge round
#
# A conflict between the base and a finished branch is work, not a decision: somebody has to
# read both sides and write the lines that keep them. Until now that somebody was always
# The owner, and a one-line conflict in TOKENS.md held the divan-mobile lane for hours (#32,
# 2026-09-29). It is also work a worker can do, and `_finish_done` already writes the whole
# brief for it — "the work is done, get the branch into the base, nothing else". All that
# was missing was starting that round without waiting to be told to.
#
# The round is an ordinary worker round with two differences: its prompt is that note (no new
# prompt language exists for it), and when it comes back the verifier does not run again. The
# verifier already passed this work and the round is forbidden from changing it; what has to
# be true afterwards is that the ticket's own verify_cmd is still green, and that is the check
# stage. Green -> the merge is retried and the ticket is done. Red, blocked, crashed, or a
# second conflict -> the owner, with exactly the message he would have got before this existed.

#: How many of those rounds a ticket ever gets. It was one, on the reasoning that a second
#: would be the same session reading the same note against the same base — a loop, not a
#: retry. On 13 Oct 2026 the base was not the same: main moved again during each 9-15 min
#: check, #228 and #229 conflicted a second time on a one-line package.json scripts line,
#: The owner's answer was "yes" every time and #228 took four passes. So another round starts
#: when the base has moved since the previous one (`_base_moved_since_merge_round`), and a
#: base that has not moved still escalates at once; this is only the stop for a base that
#: keeps moving.
MERGE_ROUNDS_PER_TICKET = 3


def in_merge_round(t) -> bool:
    """Is the round this ticket is in right now the automatic merge-only one?"""
    return bool(t["merge_round"]) and t["merge_round"] == t["round"]


def _is_conflict(outcome: str) -> bool:
    """Whether that `_merge` outcome is a textual conflict — the only kind a round of work
    in the worktree can fix. Everything else it refuses on ("merge skipped: ...") is the
    state of the checkout itself: dirty, on the wrong branch, uncommitted work in the
    worktree. No amount of merging inside the worktree makes any of those go away, so they
    keep going straight to the owner, worded exactly as before."""
    return outcome.startswith(("merge blocked", "merge failed")) and "conflict" in outcome


def _base_sha(t) -> str:
    return _git(t["repo"], "rev-parse", "--verify", "--quiet", f"{t['base_branch']}^{{commit}}",
                check=False).strip()


def _base_moved_since_merge_round(t) -> bool:
    """Whether the base is somewhere else than when the previous merge-only round was started.
    If it is not, a new conflict is the one that round already failed to resolve, and another
    round would read the same note against the same base. A row with no sha recorded (one from
    before 13 Oct 2026) counts as not moved: it escalates the way it always did."""
    before = t["merge_base_sha"] if "merge_base_sha" in t.keys() else None
    now = _base_sha(t)
    return bool(before and now and now != before)


def _may_merge_round(t, outcome: str) -> bool:
    done = t["merge_rounds"] or 0
    return (_is_conflict(outcome) and done < MERGE_ROUNDS_PER_TICKET
            and (done == 0 or _base_moved_since_merge_round(t)))


def _start_merge_round(conn, t, outcome: str) -> None:
    """Queue the ticket for one more worker round whose only job is the conflict.

    Not a block: nothing is notified, `escalation` stays empty, and `finished_at` is cleared
    because the ticket is working again. The note `_finish_done` just wrote is already on the
    ticket, so the session that resumes reads the brief the same way it does when the owner
    answers the block by hand."""
    rnd = t["round"] + 1
    db.update(conn, t["id"], merge_round=rnd, merge_rounds=(t["merge_rounds"] or 0) + 1,
              merge_base_sha=_base_sha(t) or None, finished_at=None, escalation=None, ask=None)
    db.event(conn, t["id"], "merge", f"{outcome}; merge-only round {rnd} before the owner hears about it")
    log(f"#{t['id']} conflict with {t['base_branch']}; merge-only round {rnd}")
    _requeue(conn, t, "worker", next_round=True, note=None, source="supervisor")


def _conflict_files(wt: str, base: str) -> list[str]:
    """The files merging `base` into the worktree's HEAD conflicts in, asked of git without
    touching the worktree. Where `merge-tree --write-tree` is missing (git < 2.38), the files
    both sides changed since the fork: a superset, never one short."""
    r = subprocess.run(["git", "-C", wt, "merge-tree", "--write-tree", "--name-only", "--no-messages",
                        "HEAD", base], capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode in (0, 1):
        return [l for l in r.stdout.splitlines()[1:] if l.strip()]
    fork = _git(wt, "merge-base", base, "HEAD", check=False).strip()
    if not fork:
        return []
    ours = set(_git(wt, "diff", "--name-only", fork, "HEAD", check=False).split())
    return sorted(f for f in _git(wt, "diff", "--name-only", fork, base, check=False).split() if f in ours)


def _merge_round_prompt(t, card: dict, notes: list[dict], cfg: dict) -> str:
    """Everything the fresh merge-only session gets: the conflict and the two diffs that made it."""
    wt, base = t["worktree"], t["base_branch"]
    files = _conflict_files(wt, base)
    rules = _rules_both_changed(wt, base)
    shown = [*files, *(f for f in rules if f not in files)]
    fork = _git(wt, "merge-base", base, "HEAD", check=False).strip()
    limit = int(cfg.get("merge_round_diff_chars", 40000))

    def side(tip: str) -> str:
        if not (fork and shown):
            return ""
        return _trim_diff(_git(wt, "diff", fork, tip, "--", *shown, check=False), limit)

    # the note `_finish_done` wrote: what the merge said, in the words the worker would have read
    merge_note = next((n["text"] for n in reversed(notes) if n.get("from") == "supervisor"
                       and "WORK IS DONE" in n.get("text", "")), "")
    return prompts.merge_round_prompt(t, card, files, side(base), side("HEAD"), merge_note,
                                      artifact_language=cfg["artifact_language"],
                                      owner_language=cfg["owner_language"], rules=rules,
                                      settle_cmd=settle_merge_cmd(cfg, t["repo"], base))


def _gave_up(conn, t, why: str) -> None:
    """A stage that ran out of retries — crashed, vanished, stuck. In the automatic merge round
    that is not a failed ticket: the work is finished and the verifier passed it, only the base
    is missing, so the news is the merge news and the ticket is blocked rather than failed."""
    if in_merge_round(t):
        if not _merge_without_round(conn, t, why):
            _merge_round_failed(conn, t, f"the merge-only round gave up — {why}")
        return
    _escalate(conn, t, why, status="failed")


def _merge_without_round(conn, t, why: str) -> bool:
    """A merge-only round that was only to read rules both sides changed, and died. Git merges
    the base by itself there, so the ticket goes on to that merge and its re-check instead of to
    the owner: the reading was a precaution. False when there is a conflict to resolve."""
    wt, base = t["worktree"], t["base_branch"]
    if _operation_in_progress(wt) == "merge":
        subprocess.run(["git", "-C", wt, "merge", "--abort"], capture_output=True)
    if (_conflict_files(wt, base) or not _git(wt, "log", "--oneline", f"HEAD..{base}", check=False).strip()
            or _git(wt, "status", "--porcelain", check=False).strip()):
        return False
    db.event(conn, t["id"], "merge", f"nobody read the rules both sides changed ({why}); merging, as git can")
    log(f"#{t['id']} merge-only round for rules died; merging without it")
    db.update(conn, t["id"], status="queued", stage="merge", merge_round=0, pid=None, finished_at=None)
    return True


def _merge_round_failed(conn, t, why: str) -> None:
    """The one automatic attempt did not land the merge. Now it is the owner's, and what he
    reads is today's message — what happened and the merge command — plus one line saying
    the queue already tried, so he does not start by wondering why nothing did."""
    commits = _git(t["worktree"], "log", "--oneline", f"{t['base_branch']}..HEAD", check=False).strip()
    db.event(conn, t["id"], "merge", f"merge-only round {t['round']} failed: {why}")
    log(f"#{t['id']} merge-only round failed: {why[:160]}")
    # the automatic attempt is over. `merge_rounds` and `merge_base_sha` remember it happened
    # (so nothing starts another against the same base), but the round itself stops being the merge-only one: when the owner answers the
    # ticket, the round his note starts is an ordinary one and goes through the verifier again.
    db.update(conn, t["id"], merge_round=0)
    _escalate(conn, t, _merge_escalation(t, why, len(commits.splitlines()) if commits else 0,
                                         auto_tried=True), ask=_merge_ask(t, why, auto_tried=True))


def _checkout_busy(outcome: str) -> bool:
    """Whether that `_merge` outcome is the main checkout being in somebody else's hands —
    uncommitted changes there, or another branch checked out. Not the ticket's doing and
    usually gone in minutes: on 2 Oct 2026 #105 went red because a chat in the Divan checkout
    was mid-commit, and the checkout was clean four minutes later. Uncommitted work in the
    ticket's own worktree is not this: nobody else is going to commit that."""
    return outcome.startswith("merge skipped:") and "worktree has uncommitted" not in outcome


def _wait_for_checkout(conn, t, cfg: dict) -> bool:
    """Hold a finished ticket in the `merge` stage instead of escalating, while the window
    lasts. True when it is held; False once the window is spent and the owner has to hear
    (`_hold_for_checkout`, which still retries the merge every tick)."""
    since = t["merge_wait_since"] or db.now()
    until = since + cfg["merge_retry_minutes"] * 60
    if db.now() >= until:
        db.update(conn, t["id"], merge_wait_since=None)
        return False
    db.update(conn, t["id"], status="queued", stage="merge", finished_at=None, merge_wait_since=since)
    if not t["merge_wait_since"]:
        db.event(conn, t["id"], "merge", f"checkout busy; retrying every tick until {notify.when(until)}")
        log(f"#{t['id']} checkout busy; merge retried until {notify.when(until)}")
    return True


def _retry_merges(conn, cfg: dict) -> None:
    """Try again the merges `_wait_for_checkout` is holding, and the ones held blocked by a
    checkout that stayed busy past it (`_hold_for_checkout`). No account and no slot needed:
    a merge is plain git, so this runs even while the queue is paused."""
    offline = bool(db.meta_get(conn, "net_down_since")) and not net.up()
    for snap in db.all_tickets(conn, ("queued", "blocked")):
        _tx_begin(conn)
        t = db.get(conn, snap["id"])
        if t is None or not (t["stage"] == "merge" if t["status"] == "queued" else _checkout_held(t)):
            _tx_commit(conn)
            continue
        if offline and _waits_for_network(t) and not landing_marker(conn, t):
            _tx_commit(conn)
            continue
        try:
            _finish_done(conn, t, cfg, json.loads(t["verdict"] or "{}"))
        except Exception as e:  # noqa: BLE001
            log(f"#{t['id']} error while retrying the merge: {e!r}")
            _tx_begin(conn)
            if db.get(conn, t["id"]) is not None:
                db.event(conn, t["id"], "error", repr(e))
        _tx_commit(conn)


def _waits_for_network(t) -> bool:
    """Held in the merge stage by `_merge_offline`: the checkout wait sets merge_wait_since."""
    return t["status"] == "queued" and t["stage"] == "merge" and not t["merge_wait_since"]


def _merge_offline(conn, t, outcome: str) -> None:
    """The merge could not reach the remote because the network is gone. The finished ticket
    waits in the merge stage, tried again by `_retry_merges` once the network is back, instead
    of going to the owner as a blocked merge: 14 Dec 2026 #183 was blocked on "Could not
    resolve host: github.com" at 20:50 and sat there until it was restarted by hand at 00:09."""
    if not db.meta_get(conn, "net_down_since"):
        db.meta_set(conn, "net_down_since", db.now())
    if not _waits_for_network(t):
        db.event(conn, t["id"], "network", f"{outcome}; the merge is tried again when the network is back")
        log(f"#{t['id']} merge could not reach the remote offline; waiting for the network")
    db.update(conn, t["id"], status="queued", stage="merge", pid=None, finished_at=None)


# ---------------------------------------------------------------- a checkout held past the wait
#
# Night watch A57 (25 Oct 2026): a chat's reels work sat uncommitted in shop's main
# checkout, in files #540 and #541 both touched. After the 30-minute wait each went blocked
# with its own push and five hourly reminders (12 pushes), saying only "there were other
# uncommitted changes", and nothing tried the merge again: both were merged by hand at 13:00.
# Now a ticket held by the checkout stays blocked but its merge is still retried every tick,
# and the owner hears of it per repo: one push naming the folder, the files and the tickets, then
# at most one reminder a day at `device_reminder_hour`. Nothing here ever touches the files.

#: How many of the files git named a push lists.
HELD_FILES_SHOWN = 5


def _checkout_held(t) -> bool:
    """A blocked ticket whose only missing step is a merge the main checkout is holding up."""
    return (t["status"] == "blocked" and bool(t["checkout_held"])
            and (t["escalation"] or "").startswith(MERGE_ESCALATION_HEAD))


def _held_files(outcome: str) -> list[str]:
    """The files git named in its "would be overwritten" refusal, as `_merge` wrote them."""
    m = re.search(r"would overwrite \((.*)\)$", outcome)
    return [f.strip() for f in m.group(1).split(", ") if f.strip()] if m else []


def _held_key(repo: str) -> str:
    return f"checkout_held:{repo}"


def _held_state(conn, repo: str) -> dict:
    try:
        return json.loads(db.meta_get(conn, _held_key(repo)) or "{}")
    except ValueError:
        return {}


def _hold_for_checkout(conn, t, outcome: str, commits: int) -> None:
    """The wait is spent and the checkout is still busy: blocked, but quietly. The merge is
    still retried every tick (`_retry_merges`), and the push is `_check_held_checkouts`'s,
    one per repo. The note is written as for any merge block, for when the owner answers."""
    db.add_note(conn, t["id"],
                f"This ticket's WORK IS DONE and the verifier passed it. The only thing left is "
                f"getting {t['branch']} into {t['base_branch']}, which did not happen: {outcome}. "
                f"Those are changes in the main checkout, not in this worktree: never stash, commit, "
                f"reset or otherwise touch them. Do not add features, do not refactor, do not revert "
                f"finished work, do not re-run the ticket.", "supervisor")
    now = db.now()
    db.update(conn, t["id"], status="blocked", pid=None, finished_at=now, merge_wait_since=None,
              escalation=_merge_escalation(t, outcome, commits), ask=_merge_ask(t, outcome),
              needs_device=0, checkout_held=now, block_criterion=None)
    state = _held_state(conn, t["repo"])
    state["outcome"] = outcome
    db.meta_set(conn, _held_key(t["repo"]), json.dumps(state))
    db.event(conn, t["id"], "blocked", f"checkout still busy after {_fmt_wait(now - (t['merge_wait_since'] or now))}; "
                                       f"held, merge retried every tick: {outcome}")
    log(f"#{t['id']} checkout still busy; held, retried every tick: {outcome[:160]}")


def _still_held(conn, t, outcome: str) -> None:
    """One more tick on which the checkout was busy: nothing to say, only the latest
    refusal kept for the next message about this repo."""
    state = _held_state(conn, t["repo"])
    if state.get("outcome") != outcome:
        state["outcome"] = outcome
        db.meta_set(conn, _held_key(t["repo"]), json.dumps(state))


def _held_message(repo: str, outcome: str, tickets: list, reminder: bool = False) -> str:
    folder = Path(repo).name
    files = _held_files(outcome)
    if files:
        shown = ", ".join(files[:HELD_FILES_SHOWN])
        more = (words.say("notify.held_more_files", n=len(files) - HELD_FILES_SHOWN)
                if len(files) > HELD_FILES_SHOWN else "")
        what = words.say("notify.held_files", files=shown, more=more)
    elif " is on '" in outcome:
        what = words.say("notify.held_branch", rest=outcome.split(" is on ", 1)[1])
    elif "in the middle of" in outcome:
        what = words.say("notify.held_middle", rest=outcome.split("in the middle of a ", 1)[-1])
    else:
        what = words.say("notify.held_other")
    ids = ", ".join(f"#{t['id']}" for t in tickets)
    head = words.say("notify.held_reminder") if reminder else "🔒 "
    return (head + words.say("notify.held", folder=folder, n=len(tickets), ids=ids, what=what)
            + f"\n\n{notify.detail_line(tickets[0]['id'])}")


def _held_reminder_due(cfg: dict, state: dict, now: float) -> bool:
    """One reminder a day: the first when a device question's would come
    (`device_reminder_at` after the push), then once on each later day at
    `device_reminder_hour`. Quiet hours hold it back like any other."""
    if in_quiet_hours(cfg, now) or now < device_reminder_at(cfg, float(state["pushed"])):
        return False
    lt = time.localtime(now)
    if state.get("reminded") == time.strftime("%Y-%m-%d", lt):
        return False
    return not state.get("reminded") or lt.tm_hour >= int(cfg.get("device_reminder_hour", 20)) % 24


def _check_held_checkouts(conn, cfg: dict) -> None:
    """The one push per repo for the tickets `_hold_for_checkout` holds, and its daily
    reminder. A ticket held while the repo's push is out adds nothing; the episode ends,
    and the next one gets a push of its own, when no ticket of the repo is held any more."""
    held: dict[str, list] = {}
    for t in db.all_tickets(conn, ("blocked", "queued", "running")):
        if t["checkout_held"]:
            held.setdefault(t["repo"], []).append(t)
    for row in conn.execute("SELECT key FROM meta WHERE key LIKE 'checkout_held:%'").fetchall():
        if row["key"].split(":", 1)[1] not in held:
            conn.execute("DELETE FROM meta WHERE key=?", (row["key"],))
    for repo, tickets in held.items():
        _tx_begin(conn)
        waiting = [cur for w in tickets if (cur := db.get(conn, w["id"])) is not None and _checkout_held(cur)]
        if not waiting:
            _tx_commit(conn)
            continue                    # only back from a base check; nobody to name yet
        now = db.now()
        state = _held_state(conn, repo)
        outcome = state.get("outcome") or ""
        ids = ", ".join(f"#{t['id']}" for t in waiting)
        if not state.get("pushed"):
            notify.send(_held_message(repo, outcome, waiting), conn=conn, kind="checkout_held",
                        title=words.say("notify.held_title", folder=Path(repo).name))
            _tx_begin(conn)
            state["pushed"] = now
            for t in waiting:
                if db.get(conn, t["id"]) is not None:
                    db.event(conn, t["id"], "notify", f"one push for {Path(repo).name} ({ids}): checkout busy")
            log(f"checkout of {repo} holds {ids}; told the owner once")
        elif _held_reminder_due(cfg, state, now):
            notify.send(_held_message(repo, outcome, waiting, reminder=True), conn=conn, kind="checkout_held",
                        title=words.say("notify.held_title", folder=Path(repo).name))
            _tx_begin(conn)
            state["reminded"] = time.strftime("%Y-%m-%d", time.localtime(now))
            for t in waiting:
                if db.get(conn, t["id"]) is not None:
                    db.event(conn, t["id"], "reminder", f"daily reminder for {Path(repo).name} ({ids}): checkout busy")
            log(f"checkout of {repo} still holds {ids}; daily reminder")
        else:
            _tx_commit(conn)
            continue
        db.meta_set(conn, _held_key(repo), json.dumps(state))
        _tx_commit(conn)


# ---------------------------------------------------------------- merged by hand
#
# The escalation of a merge block offers the owner the command to do it himself, and he does.
# Nothing told the queue: on 8 Oct 2026 (night watch A14) a ticket he had merged by hand
# stayed blocked, kept its worktree, drew reminders, and the ticket depending on it never
# started. So each pass looks at the tickets held at the merge — blocked by it, or still in
# the checkout wait — and closes the ones whose branch is already in the base.

def _held_at_merge(t) -> bool:
    if t["status"] == "queued":
        return t["stage"] == "merge"
    return t["status"] == "blocked" and (t["escalation"] or "").startswith(MERGE_ESCALATION_HEAD)


def _hand_merge_sha(repo: str, branch: str, base: str) -> str:
    """The base commit that brought the branch in: the oldest merge on the path between the
    two, or the branch tip itself when the base was fast-forwarded onto it."""
    merges = _git(repo, "rev-list", "--ancestry-path", "--merges", "--reverse", f"{branch}..{base}",
                  check=False).split()
    return _git(repo, "rev-parse", "--short", merges[0] if merges else branch, check=False).strip()


def _close_hand_merged(conn) -> None:
    for snap in db.all_tickets(conn, ("blocked", "queued")):
        _tx_begin(conn)
        t = db.get(conn, snap["id"])
        if t is None or t["status"] not in ("blocked", "queued") or not (_held_at_merge(t) and t["branch"]):
            _tx_commit(conn)
            continue
        try:
            if not branch_merged(t["repo"], t["branch"], t["base_branch"]):
                _tx_commit(conn)
                continue
            # a branch with nothing of its own is "merged" too; if the work is still sitting
            # uncommitted in the worktree, closing would throw it away with the worktree
            if t["worktree"] and Path(t["worktree"]).is_dir() and _git(
                    t["worktree"], "status", "--porcelain", check=False).strip():
                _tx_commit(conn)
                continue
            sha = _hand_merge_sha(t["repo"], t["branch"], t["base_branch"])
            db.event(conn, t["id"], "merge", f"merged by hand ({sha})")
            mark_delivery_pending(conn, config.load(), t, sha)
            log(f"#{t['id']} {t['branch']} found in {t['base_branch']}: merged by hand ({sha}); done")
            _auto_clean(conn, t, as_status="done")
            finished = db.now()
            notify.send(f"#{t['id']} ✅ {t['title']} — {words.say('notify.hand_merged', sha=sha)}",
                        conn=conn, ticket_id=t["id"], kind="done", title=t["title"])
            _tx_begin(conn)
            if db.get(conn, t["id"]) is not None:
                db.update(conn, t["id"], status="done", pid=None, finished_at=finished, escalation=None,
                          ask=None, merge_wait_since=None, merge_round=0, checkout_held=None)
        except Exception as e:  # noqa: BLE001
            log(f"#{t['id']} error while looking for a hand merge: {e!r}")
        _tx_commit(conn)


def _base_check_pending(t) -> bool:
    """Is this round's check the one re-run after the base was merged into the branch?"""
    return bool(t["base_check_round"]) and t["base_check_round"] == t["round"]


def _start_base_check(conn, t) -> None:
    """Queue the ticket's check on the branch with the base merged in. The ordinary check
    stage, so the same command, timeout and environment; only what follows it differs
    (`_finish_base_check`). Nothing is notified: the ticket is not done yet."""
    db.update(conn, t["id"], status="queued", stage="check", pid=None, finished_at=None,
              merge_wait_since=None, base_check_round=t["round"])
    log(f"#{t['id']} {t['base_branch']} merged into the branch; re-running the check before the merge")


def landing_marker(conn, t) -> str | None:
    """What this ticket waits in the merge stage for, as `_wait_for_landing` last said it."""
    return db.meta_get(conn, f"landing_wait:{t['id']}") if t["stage"] == "merge" else None


def _landing(conn, t) -> bool:
    """Is this ticket the one landing, or on its way to it: in its base check or its merge-only
    round, or past them with the landing deferred for a moment (the main checkout busy inside
    its wait, the network gone: `_wait_for_checkout`, `_merge_offline`)? A ticket blocked by a
    checkout that stayed busy (`_hold_for_checkout`) is not: that can last for days, and the
    tickets behind it must not wait for it (night watch A17, 8 Oct 2026)."""
    if t["status"] not in ("queued", "running"):
        return False                    # failed, cancelled, done or blocked: nothing is landing
    if t["stage"] == "merge":
        return t["status"] == "queued" and not landing_marker(conn, t)
    return in_merge_round(t) or (t["stage"] in ("check", "triage") and _base_check_pending(t))


def landing_wait(conn, t) -> str | None:
    """Why this verified ticket may not start landing yet, in the words `ls` puts on its
    line, or None: one landing at a time per repo and base.

    A base check takes 30-60 minutes on this Mac, and whatever lands meanwhile moves the base
    under it, so the check starts over or the merge conflicts. 17 Dec 2026: #228 passed its
    base check three times and #231 three times, each time to find the base had moved because
    a ticket beside it had landed. So while another ticket of this repo and base is landing
    (`_landing`), this one waits in the merge stage instead of merging the base in and starting
    a base check of its own, and so does a ticket that needs no check, since landing moves the
    base too. Failed, cancelled and gave-up tickets (the check ceiling, a vanished process) are
    no longer queued or running and release it. A queued one that cannot start for its own
    reason (`hold_reason`: a lane, a dependency) holds nothing, so two tickets never wait for
    each other. The ticket that is itself landing never waits. Waiters go in queue order: a
    ticket that has just passed its verifier waits behind an older one already waiting.
    Pushes from outside the queue still move the base; that is what the base check guards."""
    if _landing(conn, t) or _checkout_held(t):      # held by the checkout: retried on its own
        return None
    repo = Path(t["repo"]).expanduser().resolve()
    for o in conn.execute("SELECT * FROM tickets WHERE base_branch=? AND id<>?"
                          " AND status IN ('running','queued') ORDER BY priority, id",
                          (t["base_branch"], t["id"])).fetchall():
        if not o["worktree"] or Path(o["repo"]).expanduser().resolve() != repo:
            continue                    # no worktree (`ustabasi clean`): its landing cannot run
        queued = o["status"] == "queued"
        landing = _landing(conn, o) and not (queued and o["stage"] != "merge" and hold_reason(conn, o))
        ahead = queued and bool(landing_marker(conn, o)) and _queue_order(o) < _queue_order(t)
        if landing or ahead:
            return f"waits for #{o['id']} to land"
    return None


def _wait_for_landing(conn, t) -> bool:
    """Keep a verified ticket in the merge stage while another one lands; True when it did.
    `_retry_merges` asks again every tick, in queue order, so when the landing one has landed,
    failed or been cancelled the oldest waiting ticket (by priority, then id) goes next. Said
    once per holder; the marker is what `ls` and the tick's waiting line read."""
    wait, key = landing_wait(conn, t), f"landing_wait:{t['id']}"
    said = db.meta_get(conn, key)
    if wait is None:
        if said:
            db.meta_set(conn, key, None)
        return False
    if said != wait:
        db.meta_set(conn, key, wait)
        db.event(conn, t["id"], "merge", f"{wait}: merging {t['base_branch']} in now would "
                                         f"invalidate its base check")
        log(f"#{t['id']} {wait}")
    db.update(conn, t["id"], status="queued", stage="merge", pid=None, finished_at=None)
    return True


def _check_passed(conn, t, cfg: dict) -> None:
    """The check found nothing against this ticket: on to the merge or the verifier."""
    if t["red_round"]:
        db.update(conn, t["id"], red_round=0)      # the red check that ended a round is behind it
    if _base_check_pending(t):
        _finish_base_check(conn, t, cfg, 0, "")
        return
    _count_check_criteria(conn, t)
    if in_merge_round(t):
        # the conflict resolution did not break the ticket's own check, and the
        # verifier passed this work a round ago: the only thing left is the merge
        _finish_done(conn, t, cfg, json.loads(t["verdict"] or "{}"))
        return
    db.update(conn, t["id"], status="queued", stage="verifier", pid=None)


def _check_tail(run_dir: Path) -> str:
    return _tail(run_dir / "stdout.log", 3000) + _tail(run_dir / "stderr.log", 2000)


def _last_check_red(conn, t) -> tuple[int, str] | None:
    """(exit code, failing excerpt) when this round's latest check run failed and was not
    settled as the base's own failure; None when the last check passed or none ran."""
    if not json.loads(t["card"]).get("verify_cmd"):
        return None
    d = _latest_run_dir(t, "check")
    if d is None:
        return None
    try:
        code = int((d / "exit.code").read_text().strip())
    except (OSError, ValueError):
        code = 1
    if code == 0:
        return None
    if conn is not None:
        row = conn.execute(
            "SELECT msg FROM events WHERE ticket_id=? AND kind='check' "
            "AND (msg LIKE 'verify_cmd %' OR msg LIKE 'red only where %' "
            "OR msg LIKE '%handled as a failed check%') ORDER BY id DESC LIMIT 1",
            (t["id"],),
        ).fetchone()
        if row and row["msg"].startswith("red only where ") and row["msg"].endswith("taken as passed"):
            return None
    return code, _failing_excerpt(_check_output(d))


def _red_check(t) -> tuple[int, str, Path | None]:
    """This round's last check: its exit code, its output and where the output is."""
    d = _latest_run_dir(t, "check")
    try:
        code = int((d / "exit.code").read_text())
    except (AttributeError, OSError, ValueError):
        code = 1
    return code, _check_output(d), d / "stdout.log" if d else None


def _red_is_the_tickets(conn, t, cfg: dict) -> None:
    """A red check that goes back to the worker (or, in a merge round, to a person). A check
    that names its reds hands over all of them at once, and where to read them."""
    code, out, log_file = _red_check(t)
    tail = _check_tail(log_file.parent) if log_file else ""
    if reds := red.read(out)[0]:
        tail = (tail[-1200:] + "\n\nEvery red file of this run, fix all of yours in one go (own: green without "
                f"this change; main: red on {t['base_branch']} without it too, leave it; unknown: could not be told):\n"
                + "\n".join(f"RED {whose} {what}" for what, whose in sorted(
                    reds.items(), key=lambda r: ("own", "unknown", "main").index(r[1]))[:10])
                + (f"\n... and {len(reds) - 10} more, at the end of it" if len(reds) > 10 else "")
                + f"\nThe whole output: {log_file}")
    if _base_check_pending(t):
        _finish_base_check(conn, t, cfg, code, tail)
        return
    _check_failed(conn, t, cfg, f"failed with exit {code}", f"fails with exit {code}", tail)


#: how often a round's red check is put before Hermes, and how the event of it starts
RED_LOOKS = 2
RED_LOOK = "Hermes looks at a red check no code could explain"


def _only_the_bases(t, reds: dict[str, str]) -> bool:
    """May this red check count as passed once its reds are the base's? Only when the check itself
    saw every one of them red without the change, and got to its end: a step that never ran
    (`unknown`: an install, a suite that stopped) or a command after this one is not green."""
    cmd = json.loads(t["card"]).get("verify_cmd") or ""
    return set(reds.values()) == {"main"} and not re.search(r"[;&|\n]", cmd)


def _judge_red(conn, t, cfg: dict) -> bool:
    """A red check that says of itself that the ticket's change may not be why. True when it
    was handled here: it is the base's (known), or Hermes looks at it before a worker is sent
    after it. 17-24 Dec 2026: 130 red checks and 32 killed ones, most of them the machine's or
    main's, and 88 of them bought a worker round at some fourteen times what a look costs."""
    reds, _ = red.read(_red_check(t)[1])
    if not reds or "own" in reds.values():
        return False
    if _only_the_bases(t, reds) and all(red.of_the_base(conn, t, w) for w in reds):
        _red_is_the_bases(conn, t, cfg, list(reds), "")
        return True
    tag = f"{RED_LOOK} (round {t['round']})"
    looks = conn.execute("SELECT COUNT(*) FROM events WHERE ticket_id=? AND kind='triage' AND msg LIKE ?",
                         (t["id"], tag + "%")).fetchone()[0]
    if looks >= RED_LOOKS or triage_blocker(conn, cfg):
        return False
    db.update(conn, t["id"], status="queued", stage="triage", pid=None, triage_kind="red")
    db.event(conn, t["id"], "triage", f"{tag}: {', '.join(list(reds)[:6])}")
    log(f"#{t['id']} red check -> Hermes")
    return True


def _finish_red(conn, t, cfg: dict, out: dict) -> None:
    """What Hermes made of the red: the ticket's -> the worker; flaky or the machine -> the
    check again; the base's -> as good as green for this ticket."""
    verdict = str(out.get("verdict") or "").strip()
    reason = notify.one_line(out.get("reason", ""), 240)
    if verdict not in ("ticket", "flaky", "main", "environment"):
        _triage_failed(conn, t, f"no verdict ({verdict or 'empty'})")
        return
    db.event(conn, t["id"], "triage", f"red check: {verdict} — {reason}")
    log(f"#{t['id']} red check: {verdict}")
    reds, _ = red.read(_red_check(t)[1])
    if verdict == "main":
        _ring_the_base(conn, t, list(reds))
        _tx_begin(conn)
        t = db.get(conn, t["id"])
        if t is None or t["status"] != "running" or t["stage"] != "triage":
            return
        if _only_the_bases(t, reds):
            for what in reds:
                db.event(conn, t["id"], "red-main", red.key(t, what))
            _red_is_the_bases(conn, t, cfg, list(reds), reason)
            return
        verdict = "ticket"      # part of the check did not run: nobody knows that part is green
    db.add_note(conn, t["id"], f"Hermes on the red check: {out['verdict']} — {reason}", "triage")
    if verdict == "ticket":
        _red_is_the_tickets(conn, db.get(conn, t["id"]), cfg)
        return
    if verdict == "flaky":
        for what in reds:
            _flaky(conn, t, what)
        _tx_begin(conn)
        t = db.get(conn, t["id"])
        if t is None or t["status"] != "running" or t["stage"] != "triage":
            return
    _requeue(conn, t, "check", next_round=False, note=None, source="triage")


def _ring_the_base(conn, t, reds: list[str]) -> None:
    """One bell gets the base repaired; the same base rings again only hours later."""
    told, name = f"base_red_told:{t['repo']}:{t['base_branch']}", Path(t["repo"]).name
    if db.now() - float(db.meta_get(conn, told) or 0) < red.MAIN_FOR:
        return
    db.meta_set(conn, told, db.now())
    notify.send(f"🔴 {name} — " + words.say("notify.base_red", what=", ".join(reds[:6]), repo=t["repo"],
                                            base=t["base_branch"], id=t["id"]),
                conn=conn, kind="ci", title=f"{name}: {t['base_branch']}", phone=False)


def _red_is_the_bases(conn, t, cfg: dict, reds: list[str], reason: str) -> None:
    """The files that are red are red on the base too: nothing against this ticket."""
    db.add_note(conn, t["id"], f"The red check is not this ticket's: {', '.join(reds)} "
                               f"{'is' if len(reds) == 1 else 'are'} red on {t['base_branch']} too, and that is "
                               f"being repaired apart from it.{' ' + reason if reason else ''}", "triage")
    db.event(conn, t["id"], "check", f"red only where {t['base_branch']} is red too; taken as passed")
    _check_passed(conn, db.get(conn, t["id"]), cfg)


def _note_flaky(conn, t, run_dir: Path | None) -> None:
    """Write down the files this check saw fail and then pass alone."""
    for what in red.read(_check_output(run_dir))[1]:
        _flaky(conn, t, what)


def _flaky(conn, t, what: str) -> None:
    db.event(conn, t["id"], "flaky", what)
    if red.needs_repair(conn, what):
        db.meta_set(conn, f"flaky_told:{what}", db.now())
        name = Path(t["repo"]).name
        notify.send(f"🎲 {name} — " + words.say("notify.flaky", what=what, repo=t["repo"], days=red.FLAKY_DAYS),
                    conn=conn, kind="flaky", title=f"{name}: {what}", phone=False)


def _check_failed(conn, t, cfg: dict, why: str, headline: str, output: str) -> None:
    """A red mechanical check: back to the worker with its output, or, in a merge-only
    round, left for a person. `why` finishes "`cmd` ..." for the note, `headline` the same
    for the owner's phone."""
    cmdline = json.loads(t["card"]).get("verify_cmd")
    if in_merge_round(t):
        if check_shows_failure(output) and not _merge_repair_used(t):
            _start_merge_repair_round(conn, t, cfg, cmdline, why, output)
            return
        # a conflict resolution that breaks the check is worse than the conflict: the
        # base stays untouched and a person looks at it, rather than another round
        _merge_round_failed(conn, t, f"the merge-only round resolved the conflict but `{cmdline}` "
                                     f"then {why}, so nothing was merged")
        return
    _bounce(conn, t, cfg, f"Mechanical check `{cmdline}` {why}. Output tail:\n{output[-2500:]}",
            headline=[f"mechanical check `{cmdline}` {headline}"], source="supervisor", red=True)


#: how the event of a red-on-load rerun starts; one per round
RED_ON_LOAD = "red on a loaded Mac with a timeout"
TIMEOUT_RE = re.compile(r"timed? ?out|timeout|deadline exceeded", re.I)


def _check_red_on_load(conn, t, cfg: dict, output: str) -> bool:
    """A check that went red on a timeout while the Mac was loaded: run it once more,
    uncounted, before it counts as red. The load gate holds the rerun until the Mac can
    take it. A second red in the same round counts as before.

    Night watch A94, 22 Nov 2026: #678's merge-only check failed on two vitest tests timing
    out at 5000 ms while six tickets ran side by side, went to the owner and sat 16 h; the rerun
    passed unchanged. #666 spent four check runs on another lane's live-room tests timing out
    under load. Returns True when the rerun was queued."""
    per_core = float(cfg.get("max_load_per_core") or 0)
    if per_core <= 0 or not TIMEOUT_RE.search(output or ""):
        return False
    cores = os.cpu_count() or 1
    load = load1()
    if load / cores <= per_core:
        return False
    suffix = " base check" if _base_check_pending(t) else ""
    tag = f"{RED_ON_LOAD} (round {t['round']}{suffix})"
    if conn.execute("SELECT 1 FROM events WHERE ticket_id=? AND kind='check' AND msg LIKE ?",
                    (t["id"], tag + "%")).fetchone():
        return False
    db.update(conn, t["id"], grace_at=None)
    db.event(conn, t["id"], "check", f"{tag}, load {load:.0f} on {cores} cores; rerun once, not counted")
    log(f"#{t['id']} check red on timeouts at load {load:.0f}; one uncounted rerun")
    _requeue(conn, t, "check", next_round=False, note=None, source="supervisor")
    return True


def _merge_repair_used(t) -> bool:
    return bool(t["merge_repair_round"]) if "merge_repair_round" in t.keys() else False


def _start_merge_repair_round(conn, t, cfg: dict, cmdline, why: str, output: str) -> None:
    """A merge-only round resolved the conflict and the check then named a failing test: that
    is work, not a decision, so the worker gets one ordinary round with the output, once per
    ticket. The next red check of a merge-only round goes to the owner as before.

    Night watch A48 (20 Oct 2026): #375's merge-only round resolved the conflict, then
    scripts/test.sh failed in one module, and it went straight to the owner: a push at 06:03, six
    reminders, a last call and a hand merge at 21:08. #387 already sends a ceiling-killed
    check that names a failing test back to the worker; this is the same for the merge round.
    """
    base = t["base_branch"]
    # the merge-only round is over; the next is ordinary and goes through the verifier again
    db.update(conn, t["id"], merge_round=0, merge_repair_round=t["round"] + 1)
    db.event(conn, t["id"], "merge", f"merge-only round {t['round']} resolved the conflict but the check "
                                     f"named a failing test; back to the worker once, with its output")
    log(f"#{t['id']} merge-only round's check named a failing test; one worker round with its output")
    _requeue(conn, t, "worker", next_round=True, source="supervisor", note=(
        f"The verifier passed this work, and the merge-only round merged {base} into the branch and "
        f"resolved the conflict, but then the mechanical check `{cmdline}` {why} on the combined "
        f"tree, so nothing was merged into {base}. Make the check pass with what is now in {base}; "
        f"do not revert {base}'s changes and do not undo the conflict resolution. "
        f"{prompts.BASE_BROKE_CHECK_RULE} Output:\n{_failing_excerpt(output)}"))
    _mark_fresh_round(conn, t, cfg)


BASE_CHECK_BROKE = "merged into the branch broke the check"


def _base_check_bounce_used(conn, t) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM events WHERE ticket_id=? AND kind='merge' AND msg LIKE ?",
        (t["id"], f"%{BASE_CHECK_BROKE}%"),
    ).fetchone())


def _finish_base_check(conn, t, cfg: dict, code: int, tail: str, why: str | None = None) -> None:
    """Green: the merge goes on. Red: the base is untouched and the worker gets at most one
    more round while below `max_rounds`; once at the ceiling or already bounced once, escalate
    instead of looping past `max_rounds`."""
    if code == 0:
        _finish_done(conn, t, cfg, json.loads(t["verdict"] or "{}"))
        return
    cmdline = json.loads(t["card"]).get("verify_cmd")
    base = t["base_branch"]
    reason = why or f"failed with exit {code}"
    already_bounced = _base_check_bounce_used(conn, t)
    db.update(conn, t["id"], base_check_round=0, merge_round=0)
    if t["round"] >= cfg["max_rounds"] or already_bounced:
        commits = _git(t["worktree"], "log", "--oneline", f"{base}..HEAD", check=False).strip()
        outcome = f"after merging {base} cleanly, `{cmdline}` {reason}; {base} untouched"
        db.event(conn, t["id"], "merge",
                 f"{base} {BASE_CHECK_BROKE} (round {t['round']} ceiling reached); {base} untouched")
        log(f"#{t['id']} check failed after merging {base} into the branch; escalating at round {t['round']}")
        _escalate(conn, t,
                  _merge_escalation(t, outcome, len(commits.splitlines()) if commits else 0, auto_tried=True),
                  ask=_merge_ask(t, outcome, auto_tried=True))
        return
    db.event(conn, t["id"], "merge", f"{base} {BASE_CHECK_BROKE}; {base} untouched")
    log(f"#{t['id']} check failed after merging {base} into the branch; back to the worker")
    _requeue(conn, t, "worker", next_round=True, source="supervisor", note=(
        f"The verifier passed this work, but {base} has moved on since. {base} was merged into "
        f"the branch cleanly, and then the mechanical check `{cmdline}` {reason} "
        f"on the combined tree, so nothing was merged into {base}. Make the branch work with "
        f"what is now in {base}; do not revert {base}'s changes. "
        f"{prompts.BASE_BROKE_CHECK_RULE} Output tail:\n{tail[-2500:]}"))
    _mark_fresh_round(conn, t, cfg)


def _finish_done(conn, t, cfg: dict, verdict: dict) -> None:
    auto = in_merge_round(t)
    commits = (_git(t["worktree"], "log", "--oneline", f"{t['base_branch']}..HEAD", check=False).strip()
               if t["worktree"] else "")       # `ustabasi clean` empties the column: _merge then fails, told
    rechecked = _base_check_pending(t)         # back from the check `_start_base_check` asked for
    # blocked past the wait and still retried (#558); also when a retry of it brought the
    # base into the branch and is back from that check
    held = _checkout_held(t) or (rechecked and bool(t["checkout_held"]))
    waited = bool(landing_marker(conn, t))      # held by _wait_for_landing for another landing
    offline = _waits_for_network(t) and not waited
    retrying = bool(t["merge_wait_since"]) or held or offline or waited   # held by _wait_for_checkout, _merge_offline or _wait_for_landing, said once already
    if rechecked:
        db.update(conn, t["id"], base_check_round=0)
    allowed = ticket_allowed(cfg, json.loads(t["card"]))
    if "merge" in allowed:
        if held:
            # put back exactly as it was if this try finds the checkout busy again
            db.update(conn, t["id"], status="blocked", pid=None,
                      finished_at=t["finished_at"] or t["checkout_held"])
        else:
            db.update(conn, t["id"], status="queued", stage="merge", pid=None)
    else:
        db.update(conn, t["id"], status="queued", stage="merge", pid=None)
    if not (retrying or rechecked):
        db.event(conn, t["id"], "done", verdict.get("summary", ""))
        log(f"#{t['id']} done")
    n = len(commits.splitlines()) if commits else 0
    merge_line = ""
    if "merge" in allowed:
        landing_row = None
        try:
            if _wait_for_landing(conn, t):
                return
            landing_row = db.get(conn, t["id"])
            if landing_row is None:
                return
            outcome = _merge(conn, landing_row, cfg, allowed)
        except Exception as e:  # noqa: BLE001
            _tx_begin(conn)
            outcome = f"merge failed: {e!r}"
        _tx_begin(conn)
        if outcome.startswith("merge aborted:") or _landing_cancelled(conn, landing_row or t):
            return
        if outcome.startswith("merge failed") and NET_RE.search(outcome) and not net.up():
            if not held:
                _merge_offline(conn, t, outcome)
            return
        if not (retrying and _checkout_busy(outcome)):
            db.event(conn, t["id"], "merge", outcome)
            log(f"#{t['id']} {outcome}")
        if outcome.startswith(BASE_CHECK_HEAD):
            _start_base_check(conn, t)
            return
        if not outcome.startswith("merged"):
            if _checkout_busy(outcome):
                if held:
                    _still_held(conn, t, outcome)
                    return
                if _wait_for_checkout(conn, t, cfg):
                    return
                _hold_for_checkout(conn, t, outcome, n)
                return
            if held:
                # the checkout is free but the merge now fails for another reason: that is
                # an ordinary merge block from here on, told the ordinary way
                db.update(conn, t["id"], status="queued", stage="merge", checkout_held=None)
            # A ✅ on work that never reached the base is a lie: the branch is finished and
            # nothing will ever come back for it. Say it is waiting on the owner, and say what to do.
            # The note is what makes "a worker will do the merge and nothing else" true: whenever
            # the ticket is answered and re-queued, the session that resumes reads this first.
            db.add_note(conn, t["id"],
                        f"This ticket's WORK IS DONE and the verifier passed it. The only thing "
                        f"left is getting {t['branch']} into {t['base_branch']}, which did not "
                        f"happen: {outcome}. Merge {t['base_branch']} into the branch, resolve "
                        f"exactly those conflicts, commit. Do not add features, do not refactor, "
                        f"do not revert finished work, do not re-run the ticket.",
                        "supervisor")
            # That note is the whole prompt a merge-only round needs, so the first try at it
            # is ustabasi's own: nobody is woken for a conflict that has not been attempted.
            if _may_merge_round(t, outcome):
                _start_merge_round(conn, t, outcome)
                return
            if auto:
                db.update(conn, t["id"], merge_round=0)   # see _merge_round_failed
            _escalate(conn, t, _merge_escalation(t, outcome, n, auto_tried=auto),
                      ask=_merge_ask(t, outcome, auto_tried=auto))
            return
        merge_line = "🔀 " + outcome + "\n"
        sha = re.search(r"\(([0-9a-f]{4,})\)", outcome)
        for name in mark_delivery_pending(conn, cfg, t, sha.group(1) if sha else None):
            merge_line += words.say("notify.merge_delivery_queued", name=name) + "\n"
        db.update(conn, t["id"], pid=None, merge_wait_since=None,
                  checkout_held=None, escalation=None, ask=None)
        if retrying and not waited:
            merge_line += "⏳ " + words.say("notify.merge_network_was_down" if offline
                                            else "notify.merge_checkout_was_busy") + "\n"
        if held:
            db.event(conn, t["id"], "merge", f"checkout free again: merged by itself after being held "
                                             f"{_fmt_wait(db.now() - t['checkout_held'])}")
        if auto:
            merge_line += "🤝 " + words.say("notify.merge_settled", base=t["base_branch"], round=t["round"]) + "\n"
    else:
        # said out loud: a done ticket whose work is not in the base is the owner's to merge
        # or drop (a comparison run: the better of the two branches)
        kept = kept_line(t, cfg)
        if not (retrying or rechecked):
            db.event(conn, t["id"], "kept", kept)
        merge_line = f"🌿 {kept}\n"
    # the work is in the base now, so the checkout it was done in is only disk
    where = words.say("notify.done_worktree", path=t["worktree"])
    try:
        if _auto_clean(conn, t, as_status="done"):
            where = words.say("notify.done_worktree_removed")
    except Exception as e:  # noqa: BLE001
        log(f"#{t['id']} error while removing its worktree: {e!r}")
    _tx_begin(conn)
    finished = db.now()
    notify.send(
        f"#{t['id']} ✅ {t['title']} — done\n{verdict.get('summary','')}\n{merge_line}"
        f"branch {t['branch']} · {words.say('notify.done_tail', commits=n, where=where)}\n\nustabasi show {t['id']}",
        conn=conn, ticket_id=t["id"], kind="done", title=t["title"],
    )
    _tx_begin(conn)
    cur = db.get(conn, t["id"])
    if cur is not None and ("merge" in allowed or cur["status"] != "cancelled"):
        db.update(conn, t["id"], status="done", pid=None, finished_at=finished, merge_wait_since=None,
                  checkout_held=None, escalation=None, ask=None)


#: How every merge escalation starts; `_close_hand_merged` knows a merge block by it, which
#: works for the rows already blocked before it existed.
MERGE_ESCALATION_HEAD = "The work is finished and the verifier passed it"


def _merge_escalation(t, outcome: str, commits: int, *, auto_tried: bool = False) -> str:
    """What the owner is actually being asked: the work is done and verified, only the merge is left."""
    tried = ("A merge-only round already tried this by itself and did not get there, so this "
             "is not an untouched conflict.\n\n") if auto_tried else ""
    return (
        f"{MERGE_ESCALATION_HEAD} — {commits} commit(s) on "
        f"{t['branch']} — but it never reached {t['base_branch']}: {outcome}.\n\n"
        f"{tried}"
        f"Either resolve it by hand:\n"
        f"  {_hand_merge_cmd(t)}\n\n"
        f"or answer this ticket and a worker will do the merge and nothing else."
    )


def _merge_ask(t, outcome: str, *, auto_tried: bool = False) -> str:
    """The same situation as `_merge_escalation`, asked the way the owner reads it on his phone.

    On 6 Oct 2026 the record above reached him as the question itself — a branch name, a
    path and a git command in English — and the owner could not tell what it wanted. What it wants
    is one yes: the work is done and checked, may it go in. The why is one plain clause;
    the branch, the path and the command stay in the record behind it.
    """
    if "uncommitted" in outcome and outcome.startswith("merge skipped: worktree"):
        why = "uncommitted"
    elif "uncommitted" in outcome:
        why = "dirty"
    elif "in the middle of" in outcome:
        why = "middle"
    elif " is on '" in outcome:
        why = "branch"
    elif "conflict" in outcome:
        why = "conflict_tried" if auto_tried else "conflict"
    elif outcome.startswith("after merging "):
        why = "check"
    else:
        why = "other"
    return words.say("notify.merge_ask", why=words.say(f"notify.merge_why_{why}"))


def _account_signed_out(conn, t, cfg: dict, used: str, stage: str) -> None:
    """The run could not sign in: set the account aside, not the ticket.

    The account is benched like a limited one for `auth_retry_minutes` and then simply tried
    again, since nothing tells the queue that somebody ran /login. The owner hears about it once
    per outage (`auth_lost:<account>` until a run on that account comes back clean), and the
    ticket's crash count is left alone: the ticket never got to run.
    """
    # One failed sign-in is not yet an outage. On 5 Nov 2026 the main account failed here
    # three times (10:49, 12:17, 13:53) while Divan chats on the same account finished turns
    # minutes later, and the owner was told to /login for nothing: the daemon and the queue share
    # the account's OAuth token, and a run that starts while the other one is refreshing it
    # loses. So the first failure in a while only holds the ticket a moment and tries the same
    # account again; the second one benches the account and tells him.
    second = cfg.get("auth_second_try_seconds", 0)
    last = db.meta_get(conn, f"auth_soft:{used}")
    if second and not (last and db.now() - float(last) < 15 * 60):
        db.meta_set(conn, f"auth_soft:{used}", db.now())
        db.update(conn, t["id"], status="queued", pid=None, wake_at=db.now() + second)
        db.event(conn, t["id"], "auth", f"account {used} could not sign in; trying it once more "
                                        f"in {second:g} s before switching")
        log(f"#{t['id']} account {used} could not sign in; one more try in {second:g} s")
        return
    until = db.now() + cfg["auth_retry_minutes"] * 60
    db.meta_set(conn, f"limit_until:{used}", until)
    first = not db.meta_get(conn, f"auth_lost:{used}")
    if first:
        db.meta_set(conn, f"auth_lost:{used}", db.now())
    db.update(conn, t["id"], status="queued", pid=None)
    fix = words.say("notify.auth_fix_gemini" if is_gemini(cfg, used) else "notify.auth_fix_claude")
    card = json.loads(t["card"])
    nxt = pick_account(conn, cfg, card, gemini=stage != "triage", role=stage)
    if not nxt and gemini_role(cfg, card, stage):
        # its own Gemini model: it waits for a Gemini account by itself, the queue is not paused
        db.event(conn, t["id"], "auth", f"account {used} cannot sign in; {stage} runs on "
                                        f"{resolve_model(cfg, card, stage)}, so it waits for a Gemini account")
        log(f"#{t['id']} account {used} cannot sign in; {stage} waits for a Gemini account")
        if first:
            notify.send(f"#{t['id']} " + words.say("notify.auth_gemini_waits", used=used, stage=stage, fix=fix),
                        conn=conn, ticket_id=t["id"], kind="auth", title=t["title"])
        return
    if not nxt and _waits_for_its_account(card):
        db.event(conn, t["id"], "auth", f"account {used} cannot sign in; the ticket is pinned to it and "
                                        f"waits, the other tickets carry on")
        log(f"#{t['id']} account {used} cannot sign in; pinned to it, so it waits")
        if first:
            notify.send(f"#{t['id']} " + words.say("notify.auth_pinned", used=used, stage=stage, fix=fix),
                        conn=conn, ticket_id=t["id"], kind="auth", title=t["title"])
        return
    if nxt:
        db.event(conn, t["id"], "auth", f"account {used} cannot sign in; switching to {nxt['name']}")
        log(f"#{t['id']} account {used} cannot sign in; next runs use {nxt['name']}")
        if first:
            notify.send(f"#{t['id']} " + words.say("notify.auth_moved", used=used, next=nxt["name"], stage=stage,
                                                   fix=fix, minutes=cfg["auth_retry_minutes"]),
                        conn=conn, ticket_id=t["id"], kind="auth", title=t["title"])
        return
    until = _shared_limit_until(conn, cfg, until)
    hhmm = notify.when(until)
    db.meta_set(conn, "paused_until", until)
    db.event(conn, t["id"], "auth", f"account {used} cannot sign in and no other account is free; "
                                    f"queue paused until {hhmm}")
    log(f"#{t['id']} account {used} cannot sign in, no account free; paused until {hhmm}")
    if first:
        notify.send(f"#{t['id']} " + words.say("notify.auth_paused", used=used, until=hhmm, fix=fix),
                    conn=conn, ticket_id=t["id"], kind="auth", title=t["title"])


def _network_down(conn, t, stage: str) -> None:
    """The run died because the network did: requeue the ticket on the same stage, leave
    its crash count alone and close the queue to new runs until `network_gate` sees the
    probe succeed. Nobody is told — there is no network to tell them over."""
    if not db.meta_get(conn, "net_down_since"):
        db.meta_set(conn, "net_down_since", db.now())
    db.update(conn, t["id"], status="queued", pid=None)
    db.event(conn, t["id"], "network", f"{stage} lost the network mid-run; requeued, "
                                       "no new runs until it is back")
    log(f"#{t['id']} {stage} died offline; requeued, queue waits for the network")


#: The API refused to send what the model wrote. 13 Oct 2026: #235 quoted a book back into
#: its own output, each run died on this line, and it was counted as a crash and resumed in
#: the same context three times in two minutes before it went FAILED and reached the owner. It
#: finished in one round once a note told it to stop reproducing the text. A refusal is
#: deterministic, so a plain retry is wasted: one retry with that note, then triage.
REFUSAL_MARK = "Output blocked by content filtering policy"

REFUSAL_NOTE = ("Your previous run ended with 'API Error: Output blocked by content filtering policy': "
                "the API refused to send what you wrote. Retrying the same thing will be refused again. "
                "Do not reproduce long source text (a book, an article, lyrics, a whole document) in your "
                "own output, not in messages, not in tool calls that write files. Build files with scripts "
                "that read from the existing files instead (cp, sed, a short python script that copies or "
                "transforms them), and refer to text by file and line rather than quoting it.")

REFUSAL_QUESTION = ("The content filter stopped the model twice for repeating the text it works on; "
                    "how should it be done without copying the text?")


def _refused(result: dict) -> bool:
    """A run that ended on the content filter. Only the result text of a run that brought
    no report is read: a report that merely talks about the filter is not a refusal."""
    return REFUSAL_MARK.lower() in str(result.get("result", "")).lower()


def _refusal(conn, t, cfg: dict, result: dict) -> None:
    """The first refusal on a ticket is retried once with REFUSAL_NOTE; any later one goes to
    triage as a blocked question. Neither touches `crashes`: it is not a crash. Counted off
    the events table, so rows and tickets already in flight need no new column."""
    seen = conn.execute("SELECT COUNT(*) FROM events WHERE ticket_id=? AND kind='refusal'",
                        (t["id"],)).fetchone()[0]
    db.event(conn, t["id"], "refusal", f"worker output blocked by the content filter ({seen + 1}x): "
                                       + notify.one_line(str(result.get("result", "")), 200))
    if not seen:
        log(f"#{t['id']} worker refused by the content filter; one retry with a note")
        _requeue(conn, t, "worker", next_round=False, note=REFUSAL_NOTE, source="supervisor")
        return
    log(f"#{t['id']} worker refused by the content filter again; to triage")
    if in_merge_round(t):
        why = "the merge-only round was refused by the content filter twice"
        if not _merge_without_round(conn, t, why):
            _merge_round_failed(conn, t, why)
        return
    report = {"status": "blocked",
              "summary": f"The worker's output was blocked by the content filter {seen + 1} times, the "
                         "last one after a note told it not to reproduce source text in its own output. "
                         "Decide how it gets the work done without writing that text out itself.",
              "assumptions": [], "tests_run": [], "blocked_on": [REFUSAL_QUESTION], "commits": []}
    db.update(conn, t["id"], report=report)
    _to_triage(conn, t, cfg, _questions(report))


def _record_spend(conn, t, run_dir: Path, result: dict | None) -> None:
    """Keep what this run's session has cost so far, for `ustabasi show`.

    Only recorded, never acted on: there is no spend cap, pause or block for cost (The owner,
    20 Oct 2026). A run without a session id in its result counts as a session of its own."""
    if not result or not isinstance(result.get("total_cost_usd"), (int, float)):
        return
    sid = str(result.get("session_id") or f"run:{run_dir.name}")
    db.record_spend(conn, t["id"], sid, result["total_cost_usd"])


def handle_finished(conn, t, cfg: dict) -> None:
    run_dir = Path(t["run_dir"])
    code = int((run_dir / "exit.code").read_text().strip() or "1")
    stage = t["stage"]
    # first, whatever the outcome: the next stage may start in this same worktree within
    # this pass, and the worktree may be removed before it is over. The wrapper is left
    # out; it has written its exit code and is on its way out by itself.
    reap_run(conn, t, f"{stage} run ended", exclude=(t["pid"],))
    result = _last_result_event(run_dir / "stdout.log") if stage != "check" else None
    _record_spend(conn, t, run_dir, result)

    if stage != "check" and _limit_hit(run_dir, result):
        # prefer the exact reset time claude reported (+2 min slack); fall back to the config pause
        reset, kind = _limit_window(run_dir)
        used = _run_account(run_dir, cfg)
        if not reset and is_gemini(cfg, used):
            # agy's own buckets say when; asked afresh, the cached answer is from before the run
            _gemini_usage.pop(used, None)
            reset = next((gemini_spent_until(cfg, a) for a in gemini_homes(cfg) if a["name"] == used), None)
        until = (max(reset + 120 if reset else 0, db.now() + 5 * 60) if reset
                 else db.now() + (GEMINI_LIMIT_HOLD_S if is_gemini(cfg, used) else cfg["limit_pause_minutes"] * 60))
        hhmm = notify.when(until)
        what, phone_key = LIMIT_KINDS.get(kind or "", LIMIT_KIND_UNKNOWN)
        what_phone = words.say(phone_key)
        db.meta_set(conn, f"limit_until:{used}", until)
        db.update(conn, t["id"], status="queued", pid=None)
        # A limit read only off the run's words has no reset time and is waited out for
        # `limit_pause_minutes`. Refused the same way right after that wait, the window is a
        # long one: the second in a row moves on (to Gemini when no Claude account is free)
        # instead of waiting again, for ever.
        blind = None if reset else db.meta_get(conn, f"limit_blind:{used}")
        again = bool(blind) and db.now() < float(blind) + cfg["limit_pause_minutes"] * 60
        if not reset:
            db.meta_set(conn, f"limit_blind:{used}", until)
        card = json.loads(t["card"])
        # a role on a Gemini model of its own goes to another Gemini account or waits for one,
        # by itself: never to Claude, and never a pause of the queue the Claude tickets run in
        own_model = gemini_role(cfg, card, stage)
        pinned = bool(card.get("account"))
        # a window that reopens in a few minutes is worth waiting for: switching accounts
        # means moving the session across, and waiting costs nothing but the wait. It is this
        # ticket that waits, for the account its session is on, while another Claude account
        # runs the rest. Only when this ticket runs on the shared accounts and none of their
        # Claude ones is free do the other tickets on them wait with it (`paused_until`),
        # rather than carry on to Gemini over a short window; a pinned ticket, a role on a
        # Gemini model of its own and a check run meanwhile.
        if until - db.now() <= cfg["limit_wait_minutes"] * 60 and not again and not own_model:
            if not _waits_for_its_account(card) and pick_account(conn, cfg, gemini=False) is None:
                db.meta_set(conn, "paused_until", until)
            else:
                db.update(conn, t["id"], wake_at=until)
            db.event(conn, t["id"], "limit", words.say("events.limit_wait", used=used, what=what, until=hhmm))
            log(f"#{t['id']} {what} on {used} until {hhmm}; waiting rather than switching")
            notify.send(f"#{t['id']} " + words.say("notify.limit_wait", what=what_phone, used=used, until=hhmm,
                                                   stage=stage),
                        conn=conn, ticket_id=t["id"], kind="limit", title=t["title"])
            return
        nxt = pick_account(conn, cfg, card, gemini=stage != "triage", role=stage)
        if (stage == "worker" and t["worktree"] and not (own_model and not nxt) and not (pinned and not nxt)
                and not (nxt and _session_file(cfg, t["session_id"], t["session_account"]))):
            # neither the session nor its transcript (`_handoff`) can travel to the next
            # account, so the next worker is a stranger: what this note says is the only thing
            # it will know
            dirty = _git(t["worktree"], "status", "--short", check=False).strip()
            commits = _git(t["worktree"], "log", "--oneline", f"{t['base_branch']}..HEAD", check=False).strip()
            db.add_note(conn, t["id"],
                        f"The previous worker session ({used} account) was cut off by a usage limit at "
                        f"{notify.when(db.now())}, mid-work. Its partial work is already in this worktree: "
                        f"{len(commits.splitlines())} commit(s) on the branch and {len(dirty.splitlines())} uncommitted file(s). "
                        "Start by reading `git log " + t["base_branch"] + "..HEAD`, `git status` and `git diff`, "
                        "then CONTINUE from that state. Do not redo finished parts, do not revert them.",
                        "supervisor")
        if nxt:
            db.event(conn, t["id"], "limit", words.say("events.limit_switch", used=used, what=what, until=hhmm,
                                                       next=nxt["name"]))
            log(f"#{t['id']} {what} on {used} until {hhmm}; next runs use {nxt['name']}")
            moved = words.say("notify.limit_moved", next=nxt["name"], stage=stage)
            if nxt.get("provider") == "gemini" and not is_gemini(cfg, used):
                moved = words.say("notify.limit_moved_gemini", next=nxt["name"], stage=stage,
                                  session=words.say("notify.limit_from_session") if stage == "worker" else "")
            notify.send(f"#{t['id']} " + words.say("notify.limit_switched", what=what_phone, used=used,
                                                   until=hhmm, moved=moved),
                        conn=conn, ticket_id=t["id"], kind="limit", title=t["title"])
            return
        if _waits_for_its_account(card):
            db.event(conn, t["id"], "limit", words.say("events.limit_pinned", used=used, what=what, until=hhmm))
            log(f"#{t['id']} {what} on {used} until {hhmm}; pinned to it, so it waits")
            notify.send(f"#{t['id']} " + words.say("notify.limit_pinned", what=what_phone, used=used, until=hhmm,
                                                   stage=stage),
                        conn=conn, ticket_id=t["id"], kind="limit", title=t["title"])
            return
        if own_model:
            model = resolve_model(cfg, card, stage)
            db.event(conn, t["id"], "limit", words.say("events.limit_own", used=used, what=what, until=hhmm,
                                                       stage=stage, model=model))
            log(f"#{t['id']} {what} on {used} until {hhmm}; {stage} waits for a Gemini account")
            notify.send(f"#{t['id']} " + words.say("notify.limit_own_model", what=what_phone, used=used,
                                                   until=hhmm, stage=stage, model=model),
                        conn=conn, ticket_id=t["id"], kind="limit", title=t["title"])
            return
        until = _shared_limit_until(conn, cfg, until)
        hhmm = notify.when(until)
        # One pause is one notice: every ticket the pause catches, and every hourly retry
        # that is refused again, used to send its own "all accounts limited", which says
        # nothing new and needs no answer (11 of 25 notices in two days, 21 Dec 2026).
        told = db.meta_get(conn, "limit_all_told")
        db.meta_set(conn, "paused_until", until)
        db.event(conn, t["id"], "limit", words.say("events.limit_all", used=used, what=what, until=hhmm))
        log(f"#{t['id']} all accounts limited; paused until {hhmm}")
        if told and db.now() < float(told) + LIMIT_ALL_QUIET_S:
            return
        db.meta_set(conn, "limit_all_told", db.now())
        notify.send(f"#{t['id']} " + words.say("notify.limit_all", used=used, what=what_phone, until=hhmm,
                                               stage=stage),
                    conn=conn, ticket_id=t["id"], kind="limit", title=t["title"])
        return

    if stage != "check" and _net_lost(run_dir, result) and not net.up():
        _network_down(conn, t, stage)
        return
    if stage != "check" and _auth_lost(run_dir, result):
        _account_signed_out(conn, t, cfg, _run_account(run_dir, cfg), stage)
        return
    if (stage == "worker" and result and result.get("session_id") and is_gemini(cfg, _run_account(run_dir, cfg))
            and not t["session_id"]):
        # agy names a new conversation only when the run ends; the next worker resumes it
        db.update(conn, t["id"], session_id=result["session_id"], session_account=_run_account(run_dir, cfg))
        t = db.get(conn, t["id"])
    if stage != "check" and result and not result.get("is_error"):
        used = _run_account(run_dir, cfg)
        db.meta_set(conn, f"limit_blind:{used}", None)
        if db.meta_get(conn, f"auth_soft:{used}"):
            db.meta_set(conn, f"auth_soft:{used}", None)
        if db.meta_get(conn, f"auth_lost:{used}"):
            db.meta_set(conn, f"auth_lost:{used}", None)
            db.event(conn, t["id"], "auth", f"account {used} signs in again")
            log(f"#{t['id']} account {used} signs in again")

    if stage == "worker":
        out = (result or {}).get("structured_output")
        _record_cache_read(conn, t, run_dir, result)
        if t["followup_session"] and _run_session(run_dir) == t["followup_session"] \
                and (not isinstance(out, dict) or out.get("status") == "blocked"):
            # one fresh try, as for #413: what it could not do goes back to the full session
            db.update(conn, t["id"], followup_off=t["round"])
            db.event(conn, t["id"], "session", f"the fresh follow-up {'blocked' if isinstance(out, dict) else 'ended without a report'}; "
                                               f"the rest of round {t['round']} resumes the ticket session")
        if result and not isinstance(out, dict) and _refused(result):
            _refusal(conn, t, cfg, result)
            return
        if not result or result.get("is_error") or not isinstance(out, dict):
            crashes = t["crashes"] + 1
            db.update(conn, t["id"], crashes=crashes)
            what = (result or {}).get("result", _tail(run_dir / "stderr.log", 500))[:400]
            why = f"worker exited {code} without a report: {what}"
            db.event(conn, t["id"], "crash", words.say("events.crash_no_report", code=code, what=what))
            if crashes > cfg["max_crashes"]:
                # one sentence, so trimming it for the phone still leaves the reason in
                _gave_up(conn, t, f"worker crashed {crashes}x, last: {notify.one_line(why, 90)}")
            else:
                _requeue(conn, t, "worker", next_round=False, note=None, source="supervisor")
            return
        db.update(conn, t["id"], report=out, crashes=0)
        if out.get("status") == "waiting":
            _park(conn, t, out)
            return
        if out.get("status") == "blocked":
            if in_merge_round(t):
                # a merge-only round has no questions worth triaging: the one thing it was
                # asked to do is the thing it says it could not do
                _merge_round_failed(conn, t, "the merge-only round stopped without landing the "
                                             "merge: " + notify.one_line(out.get("summary", ""), 120))
                return
            # not straight to the owner any more: triage looks at the questions first, and
            # _questions_body keeps #7's shape for whatever is still his when it is done.
            # `t` still holds the row from before the report was written, so read the
            # questions off the report that just came in, not off the stale column.
            _mark_followup(conn, t, "answer")
            _to_triage(conn, t, cfg, _questions(out))
            return
        # what the card's verify_cmd proves is the check's to settle, not a bounce (#526);
        # `_leave_to_check` writes the event for those, `check` statuses included
        gap, covered = split_gap(out, settle_by_owner(conn, t, out), json.loads(t["card"]).get("verify_cmd"))
        if gap and not in_merge_round(t) and (t["criteria_bounces"] or 0) < CRITERIA_BOUNCES_PER_TICKET:
            _bounce_criteria(conn, t, gap)
            return
        if covered:
            _leave_to_check(conn, t, out, covered)
        db.event(conn, t["id"], "report", out.get("summary", "")[:300])
        if in_merge_round(t) and not json.loads(t["card"]).get("verify_cmd"):
            # nothing mechanical to re-run and nothing to verify again: straight back to the merge
            _finish_done(conn, t, cfg, json.loads(t["verdict"] or "{}"))
            return
        db.update(conn, t["id"], status="queued", stage="check", pid=None)
        return

    if stage == "triage":
        out = (result or {}).get("structured_output")
        if not result or result.get("is_error") or not isinstance(out, dict):
            _triage_failed(conn, t, f"triage exited {code} without a result")
            return
        # the one choke point: nothing from a triage run reaches a note, an event, an
        # escalation, a notification or the report column without passing through here
        if t["triage_kind"] == "ceiling":
            _finish_ceiling(conn, t, cfg, redact.scrub(out))
            return
        if t["triage_kind"] == "red":
            _finish_red(conn, t, cfg, redact.scrub(out))
            return
        _finish_triage(conn, t, redact.scrub(out))
        return

    if stage == "check":
        base = f" with {t['base_branch']} merged in" if _base_check_pending(t) else ""
        db.event(conn, t["id"], "check", f"verify_cmd {'passed' if code == 0 else f'failed ({code})'}{base}")
        _note_flaky(conn, t, run_dir)
        _tx_begin(conn)
        t = db.get(conn, t["id"])
        if t is None or t["status"] != "running" or t["stage"] != "check":
            return
        if code == 0:
            _check_passed(conn, t, cfg)
            return
        # a check that names its reds has run them again already, alone and without the change
        if (not red.read(_red_check(t)[1])[0] and _check_red_on_load(conn, t, cfg, _check_tail(run_dir))
                or _judge_red(conn, t, cfg)):
            return
        _red_is_the_tickets(conn, t, cfg)
        return

    if stage == "verifier":
        out = (result or {}).get("structured_output")
        if not result or result.get("is_error") or not isinstance(out, dict):
            crashes = t["crashes"] + 1
            db.update(conn, t["id"], crashes=crashes)
            db.event(conn, t["id"], "crash", words.say("events.crash_no_verdict", code=code))
            if crashes > cfg["max_crashes"]:
                _escalate(conn, t, words.say("notify.verifier_crashed"), status="failed")
            else:
                _requeue(conn, t, "verifier", next_round=False, note=None, source="supervisor")
            return
        red_check = _last_check_red(conn, t)
        if red_check is not None:
            db.event(conn, t["id"], "verifier",
                     f"refused to pass over a red mechanical check (exit {red_check[0]})")
            _red_is_the_tickets(conn, t, cfg)
            return
        unmet = [f for f in out.get("findings", []) if f.get("status") != "met"]
        defects = [str(d) for d in out.get("defects", []) if str(d).strip()]
        advisory = [str(m) for m in out.get("missing_tests", []) if str(m).strip()]
        # a defect or a criterion that is not `met` fails the ticket whatever the verdict field
        # says: the code review lists bugs there, and a `pass` beside one would merge the bug,
        # or the unfinished criterion, with the finding dropped unread
        card_criteria = list(json.loads(t["card"]).get("done_criteria") or [])
        passing = not defects and not unmet and (out.get("verdict") == "pass" or bool(out.get("findings")))
        if not passing:
            # stored as what happened: `show`, the panel and the lead out of rounds read it
            out = {**out, "verdict": "fail"}
        out = {**out, "round": t["round"], "done_criteria": card_criteria}
        # No unmet finding is not the same as every criterion met: a verdict that never
        # mentions a criterion has not checked it. Night watch A5 (10 Oct 2026) found passes
        # accepted on findings that covered only part of the card. Only a pass is held to
        # it — a fail goes back to the worker either way.
        skipped = uncovered_criteria(card_criteria, out.get("findings")) if passing else []
        if skipped and _coverage_rerun(conn, t, out, skipped):
            return
        db.update(conn, t["id"], verdict=out, crashes=0)
        if skipped:
            _escalate_coverage(conn, t, skipped)
            return
        if passing:
            # What fails a ticket is a criterion not met or a defect — the verifier's own
            # verdict field is held to that. A `fail` carried only by `missing_tests` is
            # the verifier asking for a test the card never did (three rounds of #57, a
            # new one each time), and that is advice, recorded and not acted on.
            if out.get("verdict") != "pass":
                db.event(conn, t["id"], "verifier",
                         "failed only on missing tests, which are advisory: passing")
            if advisory:
                db.event(conn, t["id"], "advisory",
                         "verifier suggests, not required by the card: " + "; ".join(advisory)[:600])
            _finish_done(conn, t, cfg, out)
            return
        met = [f.get("criterion", "") for f in out.get("findings", []) if f.get("status") == "met"]
        findings = [f"{f['criterion']}: {f['status']} — {f['detail']}" for f in unmet]
        findings += [f"defect: {d}" for d in defects]
        findings += [f"advisory (not required by the card, do not fail on it): {m}" for m in advisory]
        if met:
            findings.append("passed, leave alone: " + "; ".join(met))
        # the worker gets the whole verdict; the owner gets one line per finding, if it ever
        # reaches them — the long detail stays in the verdict column either way
        headline = [f.get("criterion") or f.get("detail") for f in unmet]
        headline += [f"defect: {d}" for d in defects]
        _bounce(conn, t, cfg, f"Verifier round {t['round']} failed:\n- " + "\n- ".join(findings or [out.get("summary", "")]),
                headline=headline or [out.get("summary", "")])


#: What may stand in front of a criterion's number in a finding: `1`, `1.`, `#1`, `[1]`,
#: `Criterion 1:`, `DoD item 1 -`. The `(?!\d)` keeps `12` from covering criterion 1.
_FINDING_INDEX = re.compile(r"^\W*(?:(?:done\s+)?(?:criterion|criteria|dod|item|madde)\W*)*#?\s*(\d+)(?![\d.]\d)",
                            re.IGNORECASE)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", str(text or "").lower()).split())


def uncovered_criteria(criteria: list, findings) -> list[str]:
    """The done criteria no finding of a verdict speaks to, in card order.

    A finding covers a criterion when its `criterion` names it by number (`2`, `[2]`,
    `Criterion 2: ...`) or by text: the criterion's words inside the finding's, or the
    finding's inside the criterion's — a verifier quoting the start of a long item. Loose on
    purpose: a false "covered" behaves as before this check existed, a false "skipped" costs a
    verifier run and can end at the owner's phone.
    """
    labels = [str(f.get("criterion") or "") for f in (findings or []) if isinstance(f, dict)]
    numbers = set()
    for label in labels:
        m = _FINDING_INDEX.match(label)
        if m:
            numbers.add(int(m.group(1)))
    texts = [_plain(label) for label in labels]
    missing = []
    for i, c in enumerate(criteria, 1):
        want = _plain(c)
        if not want or i in numbers:
            continue
        if any(want in got or (len(got) >= 12 and got in want) for got in texts if got):
            continue
        missing.append(str(c).strip())
    return missing


def _coverage_rerun(conn, t, out: dict, skipped: list[str]) -> bool:
    """Run the verifier once more over the criteria its pass left out. False once used.

    Once per round: the second run is told the names, and one that still leaves them out is
    not going to be talked into it by a third. The skipping verdict is kept out of the
    verdict column, which the next round reads as the previous round's list.
    """
    if t["coverage_round"] == t["round"]:
        return False
    db.update(conn, t["id"], coverage_round=t["round"], coverage_gap=json.dumps(skipped, ensure_ascii=False),
              crashes=0)
    db.event(conn, t["id"], "coverage",
             f"verifier passed without a finding for {len(skipped)} criterion(s); re-running it: "
             + "; ".join(skipped)[:600])
    log(f"#{t['id']} verifier skipped {len(skipped)} criterion(s); running it again")
    _requeue(conn, t, "verifier", next_round=False, note=None, source="supervisor")
    return True


def _escalate_coverage(conn, t, skipped: list[str]) -> None:
    """The verifier passed twice without looking at these criteria: the owner decides."""
    why = ("The verifier passed this work twice, and both times said nothing about these done "
           "criteria, even after being told their names:\n" + "\n".join(f"- {c}" for c in skipped))
    # three lines, the phone's budget (notify.MAX_BODY_LINES), and the question first: a
    # cut always takes the end, and the full list is in the record behind `show`
    lines = [words.say("notify.coverage_ask")]
    lines += [f"- {notify.one_line(c, 110)}" for c in skipped[:2]]
    if len(skipped) > 2:
        lines[-1] += " " + words.say("notify.more", n=len(skipped) - 2)
    _escalate(conn, t, why, ask="\n".join(lines))


def _ceiling_ask(t, cfg: dict, found: list[str], question: str | None = None) -> str:
    """What the owner is actually being asked when a ticket runs out of rounds.

    Not "here are six findings". Running out of rounds is one situation with three answers
    — go on, narrow it, drop it — and the message has to put that choice on the screen. On
    30 Sep 2026 it did the opposite: the findings list named the criteria it was checking
    (`[user round 3 · 3] merge main…`), which are the words of the note the owner had sent
    in, so the queue read as if it were ordering them to go and merge a branch. The owner
    said it twice: nothing in it says what is being asked.

    To choose, the owner has to know one thing first: whether the work is usable. That is the
    worker's own summary — plain prose, written by the session that did it, saying what
    got built. #57's said "the four remaining findings are all closed, main is merged,
    the count now comes from one source"; the message that went out instead was a verifier
    fragment ending in `but after the merge…`. The answer to that was "so ????", and it
    was right: a sentence that stops mid-clause carries nothing. So the state leads, the
    objection follows, and a fragment that will not fit whole is left out rather than cut.
    """
    # Three lines exactly, because the body budget is three and the question is the last
    # one: a fourth line would be cut off and the cut always takes the end.
    lines = []
    state = _worker_state(t)
    if state:
        lines.append(state)
    context = _stuck_line(found)
    stuck = words.say("notify.ceiling_stuck", rounds=cfg["max_rounds"])
    lines.append(f"{stuck}: {context}" if context else stuck + ".")
    # the lead's own question when it looked and found a decision only the owner can make;
    # otherwise the generic choice a ticket out of rounds always comes down to
    lines.append(question or words.say("notify.ceiling_choice"))
    return "\n".join(lines)


def _worker_state(t) -> str:
    """The worker's own first sentence: what the ticket has actually produced.

    The only text in the whole exchange written in plain language by whoever did the work.
    Everything else on this surface is the verifier addressing the next worker.
    """
    try:
        report = json.loads(t["report"]) if t["report"] else None
    except (TypeError, ValueError):
        return ""
    return notify.one_line((report or {}).get("summary", ""), 120)


#: What the verifier puts in front of a finding to say what it is looking at: the criterion
#: it is checking (`[user round 3 · 3]`) and its own kind (`defect:`, `missing test:`). Both are
#: addressed at the next worker and neither means anything on a phone.
_FINDING_LABEL = re.compile(r"^\s*(\[[^\]]{1,40}\]\s*|(defect|missing test)\s*:\s*)+",
                            re.IGNORECASE)


def _stuck_line(found: list[str]) -> str:
    """One line of "where it is stuck", out of the verifier's list and into plain words.

    A real defect says more about being stuck than a missing check does, so `defect:` wins
    when there is one. The label in front is stripped either way: left on, it turns the
    line into an order — the note the owner sent in came back to him as `[user round 3 · 3]
    merge main`, which reads as the queue telling them to go and merge something.
    """
    ranked = sorted(found, key=lambda f: 0 if re.match(r"\s*defect\s*:", f, re.I) else 1)
    for f in ranked:
        line = notify.one_line(_FINDING_LABEL.sub("", f), 90)
        # a line cut by width stops mid-clause — `… it says, but after the merge…` — and says
        # less than no line at all. Only a whole sentence earns the space.
        if line and not (line.endswith("…") and line[-2:-1] not in ".!?"):
            return line
    return ""


def _bounce(conn, t, cfg: dict, note: str, *, headline: list[str] | None = None,
            source: str = "verifier", red: bool = False) -> None:
    """Send the ticket back to the worker for another round, or escalate when out of rounds.

    `note` is the agent surface and keeps every detail. `headline` is the same news for
    The owner in case this was the last round: one line per finding, no pasted transcript.
    `red` says the round ended on its own red mechanical check: out of rounds, the check's
    output stays on the ticket for the lead (and a retry round) to read, and the round is
    marked as one that does not merge as it stands (`_ended_red`).
    """
    if t["round"] >= cfg["max_rounds"]:
        if note:
            db.add_note(conn, t["id"], note, source)
        found = [str(h).strip() for h in (headline or []) if str(h).strip()]
        if red:
            db.update(conn, t["id"], red_round=t["round"])
            t = db.get(conn, t["id"])
        _to_ceiling_triage(conn, t, cfg, found)
        return
    _requeue(conn, t, "worker", next_round=True, note=note, source=source)
    _mark_fresh_round(conn, t, cfg)


# ---------------------------------------------------------------- out of rounds

def _ended_red(t) -> bool:
    """Did this round run out of rounds on its own red mechanical check (`_bounce`)? Its
    work does not merge as it stands, whatever an earlier verdict said."""
    return bool(t["red_round"]) and t["red_round"] == t["round"]


def _ceiling_found(t, conn=None) -> list[str]:
    """The last verdict's findings as one-liners, the shape `_bounce` builds them in, behind
    the red check when the round ended on one: the verdict is then an earlier round's."""
    v = json.loads(t["verdict"] or "{}")
    found = [f.get("criterion") or f.get("detail") for f in v.get("findings", []) if f.get("status") != "met"]
    found += [f"defect: {d}" for d in v.get("defects", [])]
    red_check = _last_check_red(conn, t) if conn is not None else None
    if red_check is not None or _ended_red(t):
        code = red_check[0] if red_check is not None else _red_check(t)[0]
        cmd = json.loads(t["card"]).get("verify_cmd")
        found.insert(0, f"mechanical check `{cmd}` fails with exit {code}")
    return [str(h).strip() for h in found if str(h).strip()]


def _ceiling_retry_used(t) -> bool:
    prev = json.loads(t["triage"] or "{}")
    return prev.get("kind") == "ceiling" and prev.get("decision") == "retry"


def _escalate_ceiling(conn, t, found: list[str], question: str | None = None) -> None:
    n = t['round']
    lines = [f"{n} round{'' if n == 1 else 's'} did not pass, the findings left:"]
    lines.append(notify.bullets(found[:6]) or "- (the verifier gave no reason)")
    _escalate(conn, t, "\n".join(lines), ask=_ceiling_ask(t, {"max_rounds": t["round"]}, found, question))


def _to_ceiling_triage(conn, t, cfg: dict, found: list[str]) -> None:
    """A ticket out of rounds is looked at by the lead before the owner hears of it.

    Until 30 Sep 2026 the round ceiling went straight to the owner's phone as the verifier's
    finding list. Three times that day the list held nothing for him to decide: the work
    was done and the last objection was the scope of one check. Deciding that is the
    lead's job; the triage stage already is a Hermes session with the tools for it.
    """
    blocker = triage_blocker(conn, cfg)
    if blocker:
        db.event(conn, t["id"], "triage", f"unavailable ({blocker}); escalating")
        log(f"#{t['id']} ceiling triage unavailable: {blocker}")
        _escalate_ceiling(conn, t, found)
        return
    db.update(conn, t["id"], status="queued", stage="triage", pid=None, triage_kind="ceiling")
    db.event(conn, t["id"], "triage", f"out of rounds ({t['round']}); the lead looks before the owner")
    log(f"#{t['id']} out of rounds -> ceiling triage")


def _finish_ceiling(conn, t, cfg: dict, out: dict) -> None:
    """accept -> merged as it stands; retry -> one narrowed round, once; ask -> the owner, one question.

    A round that ended on its own red check is never accepted: red work does not merge, and
    an accept of it is the one retry when that is still there (its brief is the check), the
    owner's question otherwise."""
    decision = str(out.get("decision") or "").strip()
    reason = notify.one_line(out.get("reason", ""), 240)
    red_check = _last_check_red(conn, t)
    red_code = red_check[0] if red_check is not None else (_red_check(t)[0] if _ended_red(t) else None)
    red = decision == "accept" and red_code is not None
    if red:
        cmd = json.loads(t["card"]).get("verify_cmd")
        decision = "ask" if _ceiling_retry_used(t) else "retry"
        db.event(conn, t["id"], "triage", f"accept refused: round {t['round']} ended on a red `{cmd}`, and red "
                                          f"work does not merge; {'the owner decides' if decision == 'ask' else 'one narrowed round'}")
        log(f"#{t['id']} ceiling triage asked to accept over a red check (exit {red_code}); "
            f"{'escalating' if decision == 'ask' else 'retrying once'}")
        out = {**out, "note": f"Make `{cmd}` pass (the note that starts `Mechanical check` has its output). "
                              "Everything else is out of scope.", "question": ""}
    if decision == "retry" and _ceiling_retry_used(t):
        db.event(conn, t["id"], "triage", "asked for a second retry; the budget is one, so this is an ask")
        decision = "ask"
    if decision not in ("accept", "retry", "ask"):
        _triage_failed(conn, t, f"ceiling triage gave no decision ({decision or 'empty'})")
        return
    db.update(conn, t["id"], triage={"kind": "ceiling", "decision": decision, "reason": reason,
                                     "round": t["round"]}, crashes=0)
    lead_head = (f"Lead, after {t['round']} rounds: {decision} "
                 f"(refused accept: the last mechanical check failed, exit {red_code})"
                 if red else f"Lead, after {t['round']} rounds: {decision}")
    db.add_note(conn, t["id"], f"{lead_head} — {reason}", "triage")
    if decision == "accept":
        db.event(conn, t["id"], "triage", f"accepted after {t['round']} rounds: {reason}")
        log(f"#{t['id']} ceiling triage: accept")
        _finish_done(conn, t, cfg, json.loads(t["verdict"] or "{}"))
        return
    if decision == "retry":
        brief = str(out.get("note") or "").strip() or reason
        db.event(conn, t["id"], "triage", f"one more round, narrowed: {notify.one_line(brief, 200)}")
        log(f"#{t['id']} ceiling triage: retry")
        _requeue(conn, t, "worker", next_round=True, note="Scope for this extra round (from the lead): " + brief,
                 source="triage")
        return
    # an accept that was refused has no question of its own, and its reason argues for the
    # merge: the owner gets the usual choice of a ticket out of rounds instead
    question = notify.one_line(out.get("question", ""), 200) or (None if red_code is not None else reason)
    db.event(conn, t["id"], "triage", f"left for the owner: {question or 'go on, narrow it or drop it'}")
    log(f"#{t['id']} ceiling triage: ask")
    _escalate_ceiling(conn, t, _ceiling_found(t, conn), question or None)


#: what a test runner prints when a test has failed: unittest (`FAIL: test_x`, `ERROR:`,
#: `FAILED (failures=1)`), scripts/test.sh (`FAIL test_x.py`), pytest (`FAILED tests/...`,
#: `1 failed`), jest/vitest (`Tests: 1 failed`, `✕`), a check that names its reds (`red`)
FAILING_TEST_RE = re.compile(
    r"^(FAIL|ERROR):? \S|^FAILED\b|^RED \w+ \S|\b[1-9]\d* failed\b|^\s*✕ ", re.MULTILINE)


def check_shows_failure(text: str) -> bool:
    """Does this check output name a failing test?"""
    return bool(FAILING_TEST_RE.search(text or ""))


def _check_output(run_dir: Path | None) -> str:
    out = ""
    for name in ("stdout.log", "stderr.log") if run_dir else ():
        try:       # unittest reports on stderr, most other runners on stdout
            out += (run_dir / name).read_text(errors="replace")
        except OSError:
            pass
    return out


def _failing_excerpt(out: str) -> str:
    """The part of a check's output to hand the worker: its tail when that shows the
    failure, otherwise from the first failing-test line on (scripts/test.sh prints a
    failing module the moment it finishes, so a long run buries it under `ok` lines)."""
    tail = out[-2500:]
    if check_shows_failure(tail):
        return tail
    m = FAILING_TEST_RE.search(out)
    start = out.rfind("\n", 0, m.start()) + 1 if m else 0
    return out[start:start + 2500]


def _check_failed_at_ceiling(conn, t, cfg: dict, run_dir: Path | None, max_rt: int) -> bool:
    """A check killed at its ceiling whose output already names a failing test is a failed
    check, not a stuck one: the worker gets the next round with that output.

    Night watch A23, 19 Oct 2026: #375's check was killed at 45+25 min twice with `FAIL
    test_clean_mac.py` already printed, a real bug in the worker's new test. It was counted
    as stuck and re-run, and a third kill would have sent the owner a FAILED push for something
    the worker fixes in a minute. Returns True when it was handled here; crashes untouched.
    """
    out = _check_output(run_dir)
    if not check_shows_failure(out):
        return False
    excerpt = _failing_excerpt(out)
    why = f"was killed at its {max_rt // 60}-minute ceiling after a test had already failed"
    db.update(conn, t["id"], grace_at=None)
    db.event(conn, t["id"], "check", "ran out of clock with a failing test in its output; handled as a failed check")
    log(f"#{t['id']} check timed out showing a failing test; back to the worker")
    if _base_check_pending(t):
        _finish_base_check(conn, t, cfg, 1, excerpt, why=why)
        return True
    _check_failed(conn, t, cfg, why, "already had a failing test when time ran out", excerpt)
    return True


def _check_retry(conn, t, run_dir: Path | None) -> bool:
    """A check killed at its ceiling with no failing test in its output: run it once more.

    Night watch A23 (16 Oct 2026): seven checks were killed at the 45-minute ceiling with
    nothing failed, and #301 went to the owner as FAILED ("check stuck 3x") for correct code. A
    suite that was still passing when the clock ran out says the machine was slow, not the
    work wrong, so the first such kill in a round is retried without counting toward
    max_crashes. A second one in the same round counts as before; a kill whose output
    already shows a failing test never gets here (`_check_failed_at_ceiling`). Returns True
    when the retry was queued.
    """
    if t["check_retry_round"] == t["round"]:
        return False
    if check_shows_failure(_check_output(run_dir)):
        return False
    db.update(conn, t["id"], check_retry_round=t["round"], grace_at=None)
    db.event(conn, t["id"], "check", "ran out of clock with no failing test; retried once, not counted as stuck")
    log(f"#{t['id']} check timed out with no failing test; one uncounted retry")
    _requeue(conn, t, "check", next_round=False, note=None, source="supervisor")
    return True


#: how the event of an uncounted kill on a loaded Mac starts; `_clock_kills_on_load` counts them
CLOCK_KILL_LOADED = "ran out of clock on a loaded Mac"


def _clock_kills_on_load(conn, tid: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM events WHERE ticket_id=? AND kind='check' AND msg LIKE ?",
                        (tid, CLOCK_KILL_LOADED + "%")).fetchone()[0]


def _check_killed_on_load(conn, t, cfg: dict, run_dir: Path | None) -> bool:
    """A check killed at its ceiling with no failing test while the Mac was loaded: the
    machine's problem, not the work's, so it goes back to the check stage, uncounted, as
    often as it happens.

    Night watch A23, 25 Oct 2026: 35 check kills at 45+25 min with no red test, five
    "check stuck 3x" FAILED pushes (#525, #489, #526, #546, #545) and hourly reminders for
    correct code. `_check_retry` frees one such kill a round; on a Mac whose one-minute load
    per core is over `max_load_per_core` at kill time, none counts, none turns the ticket red
    and none starts reminders. Past `clock_kill_quiet_max` of them the ticket sends one plain
    push (kind "load", not a red kind), once per ticket, saying the Mac is too loaded to
    finish its check. A kill whose output shows a failing test never gets here
    (`_check_failed_at_ceiling`); one on an unloaded Mac falls through to `_check_retry`.
    Returns True when the check was requeued here.
    """
    per_core = float(cfg.get("max_load_per_core") or 0)
    if per_core <= 0 or check_shows_failure(_check_output(run_dir)):
        return False
    cores = os.cpu_count() or 1
    load = load1()
    if load / cores <= per_core:
        return False
    db.update(conn, t["id"], grace_at=None)
    db.event(conn, t["id"], "check", f"{CLOCK_KILL_LOADED} (load {load:.0f}); requeued, not counted")
    log(f"#{t['id']} check ran out of clock at load {load:.0f} on {cores} cores; requeued, not counted")
    _requeue(conn, t, "check", next_round=False, note=None, source="supervisor")
    quiet_max = int(cfg.get("clock_kill_quiet_max") or 0)
    if (quiet_max > 0 and _clock_kills_on_load(conn, t["id"]) > quiet_max
            and not db.last_notification(conn, t["id"], ("load",))):
        n = _clock_kills_on_load(conn, t["id"])
        notify.send(f"#{t['id']} 🐢 {t['title']} — "
                    + words.say("notify.load_busy", n=n, load=f"{load:.0f}", cores=cores)
                    + f"\n\nustabasi show {t['id']}",
                    conn=conn, ticket_id=t["id"], kind="load", title=t["title"])
    return True


# ---------------------------------------------------------------- the pass

def _check_running(conn, t, cfg: dict) -> None:
    run_dir = Path(t["run_dir"]) if t["run_dir"] else None
    if run_dir and (run_dir / "exit.code").exists():
        handle_finished(conn, t, cfg)
        return
    if t["restart_requested"]:
        if _pid_alive(t["pid"]):
            _kill_group(t["pid"])
        reap_run(conn, t, f"{t['stage']} run stopped for a restart")
        db.update(conn, t["id"], restart_requested=0)
        db.event(conn, t["id"], "restart", "stopped on request, restarting worker with updated notes")
        _requeue(conn, t, "worker", next_round=False, note=None, source="user")
        return
    if not _pid_alive(t["pid"]):
        reap_run(conn, t, f"{t['stage']} run vanished")
        if (t["started_at"] or 0) < _boot_time():
            # The Mac restarted under this run. Auto-login brings launchd and this pass
            # back by itself; the run is gone but its session transcript and its worktree
            # are on disk, so the same stage resumes where it was. Not a crash: two
            # restarts in a night must not turn a healthy ticket into a failed one.
            db.event(conn, t["id"], "restart", f"the Mac restarted while {t['stage']} ran; resuming it")
            log(f"#{t['id']} {t['stage']} lost to a restart, resuming")
            _requeue(conn, t, t["stage"], next_round=False, note=None, source="supervisor")
            return
        db.event(conn, t["id"], "crash", words.say("events.crash_vanished", stage=t["stage"]))
        if t["stage"] == "triage":
            _triage_failed(conn, t, "triage process vanished without a result")
            return
        crashes = t["crashes"] + 1
        db.update(conn, t["id"], crashes=crashes)
        if crashes > cfg["max_crashes"]:
            _gave_up(conn, t, f"{t['stage']} died {crashes}x without result")
        else:
            _requeue(conn, t, t["stage"], next_round=False, note=None, source="supervisor")
        return
    now = db.now()
    started = float(t["started_at"] or now)
    elapsed = now - started - red.waited(run_dir, started)      # its turn on the machine is not its work
    card = json.loads(t["card"])
    max_rt = _max_runtime(cfg, card, t["stage"])
    stdout = run_dir / "stdout.log" if run_dir else None
    last_write = stdout.stat().st_mtime if stdout and stdout.exists() else (t["started_at"] or now)
    over = elapsed > max_rt
    grace_at = t["grace_at"]
    hard_over = over and bool(grace_at) and (now - grace_at) >= cfg["grace_minutes"] * 60
    cmd_state, last_active = ("none", last_write)
    if not hard_over and t["stage"] in ("worker", "verifier"):
        cmd_state, last_active = _check_command_watchdog(conn, t, cfg, card, run_dir, now, last_write)
        if cmd_state == "killed":
            return
    silent = (now - last_active) > cfg["stale_minutes"] * 60 and t["stage"] != "check"
    # silence is only evidence of a hang when nothing is actually running: a worker waiting
    # on a 40-minute test suite prints nothing for 40 minutes and is perfectly healthy.
    stale = silent and cmd_state != "running" and not _group_busy(t["pid"], cfg)
    if silent and not stale:
        why_busy = "a command is within its timeout" if cmd_state == "running" else "its group is busy"
        log(f"#{t['id']} {t['stage']} quiet for {int((now - last_active) // 60)} min but {why_busy}; leaving it")
    if over and not stale:
        # the ceiling asks for a wrap-up before it kills: a worker that is told to stop can
        # commit what it has and report it, and the next run resumes from something.
        if not grace_at:
            if _say(t, WRAP_UP_MESSAGE):
                db.update(conn, t["id"], grace_at=now)
                db.event(conn, t["id"], "grace", words.say("events.grace", stage=t["stage"], minutes=max_rt // 60))
                log(f"#{t['id']} {t['stage']} over {max_rt // 60} min; asked to wrap up")
                return
        elif now - grace_at < cfg["grace_minutes"] * 60:
            return          # it was asked; it is finishing
    if over or stale:
        why = (words.say("events.stuck_silent", minutes=(now - last_active) // 60) if stale
               else words.say("events.stuck_over", minutes=max_rt // 60, grace=cfg["grace_minutes"]))
        log(f"#{t['id']} {t['stage']} stuck ({why}), killing pid {t['pid']}")
        _kill_group(t["pid"])
        reap_run(conn, t, f"{t['stage']} run killed")
        db.event(conn, t["id"], "stuck", words.say("events.stuck", stage=t["stage"], why=why))
        if t["stage"] == "triage":
            _triage_failed(conn, t, f"triage {why}")
            return
        if over and not stale and t["stage"] == "worker" and _ceiling_exhausted(conn, t, cfg, max_rt):
            return
        if over and not stale and t["stage"] == "check" and (
                _check_failed_at_ceiling(conn, t, cfg, run_dir, max_rt)
                or _check_killed_on_load(conn, t, cfg, run_dir) or _check_retry(conn, t, run_dir)):
            return
        crashes = t["crashes"] + 1
        db.update(conn, t["id"], crashes=crashes, grace_at=None)
        if crashes > cfg["max_crashes"]:
            _gave_up(conn, t, f"{t['stage']} stuck {crashes}x ({why})")
        else:
            _requeue(conn, t, t["stage"], next_round=False, note=None, source="supervisor")


# ---------------------------------------------------------------- reminders

def _fmt_wait(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m}dk" if m < 90 else f"{m // 60}s{m % 60:02d}"


def in_quiet_hours(cfg: dict, ts: float) -> bool:
    """Local [start, end) in which nothing is ever sent. A window that wraps midnight works."""
    qh = list(cfg.get("quiet_hours") or [])
    if len(qh) != 2:
        return False
    start, end = int(qh[0]), int(qh[1])
    if start == end:
        return False
    h = time.localtime(ts).tm_hour
    return start <= h < end if start < end else (h >= start or h < end)


def reminder_anchor(conn, t) -> float | None:
    """When this ticket went red, as far as notifications are concerned."""
    first = db.last_notification(conn, t["id"], ("blocked", "failed"))
    return first["ts"] if first else t["finished_at"]


def _answered_since(t, anchor: float) -> bool:
    """Whether the owner has said anything on this ticket since it went red."""
    return any(n.get("from") == "user" and (n.get("ts") or 0) >= anchor
               for n in json.loads(t["notes"] or "[]"))


def _needs_device(t) -> bool:
    return bool(t["needs_device"]) if "needs_device" in t.keys() else False


def device_reminder_at(cfg: dict, anchor: float) -> float:
    """When the one reminder of a device question is sent: the first `device_reminder_hour`
    at least `reminder_first_minutes` after the block, local time.

    A block that comes during that hour is reminded inside it rather than a day later, so
    the reminder always lands within a day of the block (before `reminder_max_age_hours`).
    """
    hour = int(cfg.get("device_reminder_hour", 20)) % 24
    earliest = anchor + cfg["reminder_first_minutes"] * 60
    lt = time.localtime(earliest)
    today = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, 0, 0, 0, 0, -1))
    if earliest <= today:
        return today
    if earliest < today + 3600:
        return earliest
    # mktime normalises day 32 into the next month and finds the right DST offset itself
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, hour, 0, 0, 0, 0, -1))


def reminders_for(t, cfg: dict) -> int:
    """How many reminders this red ticket gets in all: one for a device question."""
    return 1 if _needs_device(t) else cfg["reminder_max"]


def _first_gap(conn, t, cfg: dict) -> float:
    """Minutes from the block to the first reminder.

    A question goes to a Hermes chat in Divan before it goes to the owner: the daemon puts
    every `blocked` with a ticket in a queue chat of its own, filed from a chat or not, and
    shows it to him only once Hermes hands it over, or `chat_first_minutes` after the block
    with the ticket still blocked. The first reminder comes at that same moment, so neither
    a reminder nor a banner reaches him before the panel does (23 Dec 2026: "if I am not
    really needed, I do not want to see it"). A question handed over with `ustabasi
    escalate` already reached his phone; it, a failed ticket, and a question on a Mac with
    no Divan to go to keep `reminder_first_minutes`.
    """
    first = db.last_notification(conn, t["id"], ("blocked", "failed"))
    if first is not None and first["kind"] == "blocked" and _went_to_hermes(conn, t, first, cfg):
        return cfg.get("chat_first_minutes", 45)
    return cfg["reminder_first_minutes"]


def _went_to_hermes(conn, t, row, cfg: dict) -> bool:
    """Whether this `blocked` went to a Divan chat for Hermes rather than to the owner.

    Every one does where Divan follows this queue: recorded for a chat alone
    (notify.chat_first), or sent with a Divan push path configured, whose banner the daemon
    holds back while Hermes has the question. Not one `ustabasi escalate` sent: that is the
    question handed to the owner, after the block it belongs to.
    """
    paths = json.loads(row["paths"] or "{}")
    if set(paths) != set(notify.CHAT_ONLY) and not cfg.get("divan_push_cmd"):
        return False
    handed = conn.execute(
        "SELECT 1 FROM events WHERE ticket_id=? AND kind='escalated' AND ts>=? LIMIT 1",
        (t["id"], t["finished_at"] or 0)).fetchone()
    return handed is None


def reminder_due(conn, t, cfg: dict, now: float) -> int | None:
    """Which reminder (1-based) is due for this red ticket right now, or None.

    None as soon as anything answered it: a user note, or a status that is no longer red
    (a `note` re-queues the ticket, a `cancel` cancels it — both reach here as a status
    change, so the reminders stop on the next pass without any extra bookkeeping).
    """
    if t["status"] not in ("blocked", "failed"):
        return None
    if _checkout_held(t):
        return None                 # reminded per repo, once a day (_check_held_checkouts)
    anchor = reminder_anchor(conn, t)
    if not anchor:
        return None
    if now - anchor > cfg["reminder_max_age_hours"] * 3600:
        return None
    if _answered_since(t, anchor):
        return None
    sent = db.notifications_since(conn, t["id"], "reminder", anchor)
    if len(sent) >= reminders_for(t, cfg):
        return None
    if _needs_device(t):
        # a device question does not get closer by asking hourly: one, in the evening
        if now < device_reminder_at(cfg, anchor):
            return None
    else:
        gap = cfg["reminder_every_minutes"] if sent else _first_gap(conn, t, cfg)
        if now < (sent[-1]["ts"] if sent else anchor) + gap * 60:
            return None
    if in_quiet_hours(cfg, now):
        return None
    return len(sent) + 1


def _check_reminders(conn, cfg: dict) -> None:
    """Keep asking while a red ticket sits unanswered. One message per pass at most."""
    for snap in db.all_tickets(conn, ("blocked", "failed")):
        _tx_begin(conn)
        t = db.get(conn, snap["id"])
        now = db.now()
        if t is None:
            _tx_commit(conn)
            continue
        n = reminder_due(conn, t, cfg, now)
        if not n:
            _tx_commit(conn)
            continue
        anchor = reminder_anchor(conn, t) or now
        total = reminders_for(t, cfg)
        waiting = _fmt_wait(now - anchor)
        msg = notify.escalation_message(
            t["id"], t["title"], t["status"],
            t["ask"] or t["escalation"] or words.say("notify.no_detail_recorded"),
            reminder=n, reminder_max=total, waiting=waiting)
        notify.send(msg, conn=conn, ticket_id=t["id"], kind="reminder", title=t["title"])
        _tx_begin(conn)
        cur = db.get(conn, snap["id"])
        if cur is not None and cur["status"] in ("blocked", "failed") and not _answered_since(cur, anchor):
            db.event(conn, cur["id"], "reminder", words.say("events.reminder", n=n, total=total,
                                                            waiting=waiting)
                     + (words.say("events.reminder_device") if _needs_device(cur) else ""))
            log(f"#{cur['id']} reminder {n}/{total} ({cur['status']}, {waiting} unanswered)")
        _tx_commit(conn)


def _reminders_are_over(conn, t, cfg: dict, now: float) -> str | None:
    """Why this red ticket will get no more reminders, or None while it still gets them.

    The two ends of the reminder run, named rather than implied: the count is spent, or the
    block is older than the window reminders cover at all.
    """
    anchor = reminder_anchor(conn, t)
    if not anchor or _answered_since(t, anchor) or _checkout_held(t):
        return None
    if _needs_device(t):
        # the first push and the evening reminder are the whole of it: a third message
        # saying "I will stop asking" would be one more than the two he was promised
        return None
    if now - anchor > cfg["reminder_max_age_hours"] * 3600:
        return words.say("notify.last_call_age", hours=cfg["reminder_max_age_hours"])
    sent = db.notifications_since(conn, t["id"], "reminder", anchor)
    if len(sent) >= cfg["reminder_max"]:
        # not in the same breath as the last reminder: that one is still waiting for its own
        # answer, and "I will stop asking" arriving beside it answers nothing
        if now >= sent[-1]["ts"] + cfg["reminder_every_minutes"] * 60:
            return words.say("notify.last_call_count", n=cfg["reminder_max"])
    return None


def _check_last_call(conn, cfg: dict) -> None:
    """One last message when the reminders run out, instead of going quiet on a red ticket.

    #5 got six reminders over ten hours, none of them answered, and then the queue never
    mentioned it again; it sat blocked until the owner cancelled it by hand the next day. Going
    quiet was deliberate — reminder spam is worse — but silence and forgetting look identical
    from a phone, so the run ends with a sentence that says which it is.
    """
    for snap in db.all_tickets(conn, ("blocked", "failed")):
        _tx_begin(conn)
        t = db.get(conn, snap["id"])
        now = db.now()
        if t is None or t["status"] not in ("blocked", "failed"):
            _tx_commit(conn)
            continue
        why = _reminders_are_over(conn, t, cfg, now)
        anchor = reminder_anchor(conn, t)
        if not why or db.notifications_since(conn, t["id"], "last_call", anchor):
            _tx_commit(conn)
            continue
        notify.send(
            f"#{t['id']} 🔕 {t['title']} — {words.say('notify.last_call', why=why)}\n"
            f"{notify.one_line(notify.questions_cut(t['escalation'] or words.say('notify.no_detail')), 220)}\n\n"
            f"{words.say('notify.last_call_how', id=t['id'])}",
            conn=conn, ticket_id=t["id"], kind="last_call", title=t["title"])
        _tx_begin(conn)
        cur = db.get(conn, snap["id"])
        if cur is not None and cur["status"] in ("blocked", "failed") and not _answered_since(cur, anchor):
            db.event(conn, cur["id"], "last_call", words.say("events.last_call", why=why))
            log(f"#{cur['id']} reminders over ({why})")
        _tx_commit(conn)


def _check_red_digest(conn, cfg: dict) -> None:
    """Once a day, one line naming every red ticket. Nothing at all when none are red.

    The reminder run is per ticket and it ends. This does not: as long as something is
    waiting on the owner it stays on the list, which is the difference between quiet and
    forgotten. One message a day, so it never becomes the spam the reminders are capped for.
    """
    now = db.now()
    if in_quiet_hours(cfg, now):
        return
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    if db.meta_get(conn, "red_digest_day") == today:
        return
    # a ticket held by a busy checkout has its own daily line (_check_held_checkouts), and one
    # its first reminder is not due for yet may still be settled without the owner (_first_gap)
    red = [t for t in db.all_tickets(conn, ("blocked", "failed")) if not _checkout_held(t)
           and now >= (reminder_anchor(conn, t) or 0) + _first_gap(conn, t, cfg) * 60]
    if not red:
        # the day is only spent by a line that was actually sent; marking a quiet morning
        # would hand the day's one message to the first tick before anything went red
        return
    db.meta_set(conn, "red_digest_day", today)
    who = " · ".join(f"#{t['id']} {notify.one_line(t['title'], 40)}" for t in red)
    notify.send(words.say("notify.digest", n=len(red), who=who) + "\n\nustabasi ls",
                conn=conn, kind="digest", title=words.say("notify.digest_title"))
    log(f"red digest: {len(red)} waiting")


def _check_deadlines(conn) -> None:
    for snap in db.all_tickets(conn, ("queued", "running")):
        _tx_begin(conn)
        t = db.get(conn, snap["id"])
        now = db.now()
        if (t is None or t["status"] not in ("queued", "running")
                or not t["deadline_at"] or now <= t["deadline_at"]
                or db.meta_get(conn, f"deadline_notified_{t['id']}")):
            _tx_commit(conn)
            continue
        db.meta_set(conn, f"deadline_notified_{t['id']}", "1")
        db.event(conn, t["id"], "deadline", words.say("events.deadline"))
        notify.send(f"#{t['id']} ⏰ {t['title']} — "
                    + words.say("notify.deadline", status=t["status"], stage=t["stage"], round=t["round"])
                    + f"\n\n{notify.answer_line(t['id'])}\n{notify.detail_line(t['id'])}",
                    conn=conn, ticket_id=t["id"], kind="deadline", title=t["title"])
        _tx_commit(conn)


# ---------------------------------------------------------------- deliveries
#
# Putting a repo's merged work on a device is the supervisor's job, not a worker's. On
# 9 Oct 2026 #176 and #185, both on the Divan app, each ran a full Release xcodebuild from
# its own worktree at the same time; the load reached 73 on 8 cores and the phone's
# connection kept dropping. Two builds of the same app at once is pointless: the tickets
# merge, and then ONE build of the base covers all of them.
#
# A merge that touches a delivery's `paths` marks that delivery pending. A pass starts it
# only when no other ticket of that repo touching those paths is still under way (started
# and queued between stages, running, in check, verifier or the merge wait), so the batch
# is whole; a ticket blocked on the owner is not under way and does not hold it. The run is a
# detached process like a stage run, inside the build lock. A merge that lands while it
# runs marks it pending again, and the next pass after it ends starts exactly one more.
# A failed delivery un-merges nothing and reopens nothing: the tickets stay done, the owner
# gets the log, and those tickets ride along with the next delivery.
#
# A repo may declare more than one delivery (the Divan app on the phone, the Divan daemon
# on this Mac); a merge marks each one whose paths it touches.
#
# A delivery that may not run yet says so with a `DELIVERY-BUSY: <why>` line and exit 75
# (the Divan daemon while a chat is mid-turn: restarting it would drop the turn). That is
# neither delivered nor failed: its tickets stay with it and it is tried again on a pass
# `retry_minutes` later, and once it has been busy for BUSY_ASK_SECONDS, one push asks
# The owner (`ustabasi deliver <name> --force` runs it regardless; the command sees
# USTABASI_DELIVERY_FORCE=1).
#
# A delivery that built but could not install (INSTALL-PENDING) leaves `install_pending` in
# its state when it declares an `install_cmd`: the tickets the kept build carries, and when
# to try again. Night watch A39 (16 Oct 2026): three Divan app deliveries in a row ended
# "phone unreachable" and nothing tried again until the next merge. A pass runs
# `install_cmd` alone — never a rebuild — every `install_retry_minutes`, only when no
# delivery of it is running and no build holds the build lock (it takes the lock itself
# without waiting, so a build that starts meanwhile is not raced either). A failed try is
# only logged; the one that installs clears `install_pending`, records an event on every
# ticket it covers and sends one push naming them. A newer delivery replaces it: its build
# is the one kept, and its tickets join the pending ones (or install them all).

#: printed by a delivery command that built but could not install (the phone was
#: unreachable): reported as such, not counted as a failed batch
INSTALL_PENDING = "INSTALL-PENDING:"
#: printed by a delivery command that may not run now; tried again later
DELIVERY_BUSY = "DELIVERY-BUSY:"
#: how long a delivery may stay busy before the owner is asked, once
BUSY_ASK_SECONDS = 2 * 3600


def deliveries(cfg: dict) -> list[dict]:
    out = []
    for d in cfg.get("deliveries") or []:
        if d.get("repo") and d.get("cmd"):
            out.append({"branch": "main", "paths": [], **d, "repo": str(Path(d["repo"]).expanduser()),
                        "name": d.get("name") or Path(d["repo"]).name})
    return out


def deliveries_for(cfg: dict, repo: str, branch: str | None = None) -> list[dict]:
    """Every delivery declared for this repo (and base branch), in config order."""
    repo = Path(repo).expanduser().resolve()
    return [d for d in deliveries(cfg)
            if Path(d["repo"]).resolve() == repo and (branch is None or d["branch"] == branch)]


def delivery_for(cfg: dict, repo: str, branch: str | None = None) -> dict | None:
    """The first delivery declared for this repo (and base branch), or None: the one the
    worker and verifier prompts name."""
    ds = deliveries_for(cfg, repo, branch)
    return ds[0] if ds else None


def touches(files, paths: list[str]) -> bool:
    """Does any of these repo-relative files fall under the delivery's paths? No paths at
    all means the whole repo."""
    files = [f for f in files if f]
    if not paths:
        return bool(files)
    for f in files:
        for p in paths:
            p = p.strip("/")
            if not p or f == p or f.startswith(p + "/"):
                return True
    return False


def _merged_files(repo: str, rev: str) -> list[str] | None:
    """What a merge commit brought into the base: its diff against its first parent. None
    when `rev` is not a merge (a fast-forward by hand) and the answer is not known."""
    parents = _git(repo, "rev-list", "--parents", "-n", "1", rev, check=False).split()
    if len(parents) < 3:
        return None
    return _git(repo, "diff", "--name-only", f"{rev}^1", rev, check=False).split()


def _worktree_files(t) -> list[str]:
    """What an unfinished ticket has changed so far: its commits since it forked off the
    base, uncommitted edits and new files included."""
    wt = t["worktree"]
    if not wt or not Path(wt).is_dir():
        return []
    fork = _git(wt, "merge-base", t["base_branch"], "HEAD", check=False).strip()
    files = _git(wt, "diff", "--name-only", fork or t["base_branch"], check=False).split()
    files += _git(wt, "ls-files", "--others", "--exclude-standard", check=False).split()
    return files


def _delivery_state(conn, d: dict) -> dict:
    try:
        st = json.loads(db.meta_get(conn, f"delivery:{d['name']}") or "{}")
    except ValueError:
        st = {}
    st = {"pending": [], "carried": [], "manual": False, "force": False, "running": None, "runs": 0,
          "last": None, "busy": None, "install_pending": None, "pending_since": {}, **st}
    # A build kept before install retries existed is recorded only as a string in
    # `last.install_pending`: lift it so it is retried too. Night watch A39 (17 Oct 2026): the
    # 16 Oct build carrying #291/#292 was never retried because of this.
    last = st["last"] or {}
    if st["install_pending"] is None and d.get("install_cmd") and isinstance(last.get("install_pending"), str):
        st["install_pending"] = {"tickets": list(last.get("tickets") or []), "why": last["install_pending"],
                                 "since": last.get("ts") or db.now(), "retry_at": 0, "tries": 0,
                                 "running": None}
    return st


def _save_delivery_state(conn, d: dict, st: dict) -> None:
    db.meta_set(conn, f"delivery:{d['name']}", json.dumps(st))


def mark_delivery_pending(conn, cfg: dict, t, rev: str | None) -> list[str]:
    """A ticket was merged at `rev`: every delivery of its repo whose paths it touched is
    pending, and covers this ticket. The names of those deliveries."""
    ds = deliveries_for(cfg, t["repo"], t["base_branch"])
    if not ds:
        return []
    files = _merged_files(t["repo"], rev) if rev else None
    names = []
    for d in ds:
        if files is not None and not touches(files, d["paths"]):
            continue
        st = _delivery_state(conn, d)
        if t["id"] not in st["pending"]:
            st["pending"].append(t["id"])
        st["pending_since"].setdefault(str(t["id"]), db.now())
        _save_delivery_state(conn, d, st)
        busy = " (one is running; another follows it)" if st["running"] else ""
        db.event(conn, t["id"], "delivery", f"waiting for the next {d['name']} delivery{busy}")
        log(f"#{t['id']} {d['name']} delivery pending{busy}")
        names.append(d["name"])
    return names


def delivery_holders(conn, d: dict) -> list:
    """The tickets the pending delivery waits for: same repo and base, under way, and
    already touching the delivery's paths."""
    out = []
    # By resolved path: a ticket filed before its repo folder was renamed still names the
    # old path, which a symlink keeps pointing at the same checkout.
    repo = Path(d["repo"]).resolve()
    for o in conn.execute("SELECT * FROM tickets WHERE base_branch=? AND status IN ('running','queued')"
                          " ORDER BY id", (d["branch"],)).fetchall():
        if Path(o["repo"]).expanduser().resolve() != repo:
            continue
        if not (_in_flight(o) or o["stage"] == "merge"):
            continue
        if touches(_worktree_files(o), d["paths"]):
            out.append(o)
    return out


def _delivery_argv(d: dict) -> list[str]:
    cmd = d["cmd"]
    inner = [os.path.expanduser(c) for c in cmd] if isinstance(cmd, list) else [*login_shell(), cmd]
    return [sys.executable, "-m", "ustabasi.cli", "build-lock", "--", *inner]


def _start_delivery(conn, cfg: dict, d: dict, st: dict) -> None:
    covered = st["carried"] + [i for i in st["pending"] if i not in st["carried"]]
    run_dir = new_run_dir(config.paths()["runs"] / f"delivery-{db.slugify(d['name'])}", st["runs"] + 1, "delivery")
    spec = {"argv": _delivery_argv(d), "cwd": d["repo"],
            "env": {"USTABASI_DELIVERY": d["name"], "USTABASI_DELIVERY_OUT": str(run_dir),
                    "USTABASI_DELIVERY_TICKETS": ",".join(str(i) for i in covered),
                    "USTABASI_DELIVERY_FORCE": "1" if st["force"] else "",
                    "PYTHONPATH": str(config.REPO_DIR)}}
    if cfg.get("nudge", True):
        spec["nudge"] = [sys.executable, "-m", "ustabasi.cli", "tick"]
    _write_private(run_dir / "cmd.json", json.dumps(spec, ensure_ascii=False))
    proc = subprocess.Popen(
        [sys.executable, "-m", "ustabasi.wrap", str(run_dir)],
        cwd=str(config.REPO_DIR),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=wrap.run_env({"env": {"PYTHONPATH": str(config.REPO_DIR)}}),
    )
    st.update(pending=[], pending_since={}, carried=[], manual=False, force=False, runs=st["runs"] + 1,
              running={"pid": proc.pid, "run_dir": str(run_dir), "tickets": covered, "started": db.now()})
    _save_delivery_state(conn, d, st)
    for tid in covered:
        db.event(conn, tid, "delivery", f"{d['name']} delivery started (covers "
                 f"{', '.join(f'#{i}' for i in covered)}); log {run_dir / 'stdout.log'}")
    log(f"{d['name']} delivery started for {', '.join(f'#{i}' for i in covered)} pid={proc.pid}")


def _ticket_list(conn, tids: list[int]) -> str:
    out = []
    for tid in tids:
        t = db.get(conn, tid)
        out.append(f"#{tid} {t['title']}" if t else f"#{tid}")
    return "\n".join(out)


def _finish_delivery(conn, cfg: dict, d: dict, st: dict, code: int | None, why: str = "") -> None:
    run = st["running"]
    run_dir = Path(run["run_dir"])
    tids = run["tickets"]
    out_log = run_dir / "stdout.log"
    pending_install = busy = ""
    out = _tail(out_log, 20000)
    installed, not_installed = _device_installs(out)
    for line in out.splitlines():
        if line.startswith(INSTALL_PENDING):
            pending_install = line[len(INSTALL_PENDING):].strip() or "not installed"
        if line.startswith(DELIVERY_BUSY):
            busy = line[len(DELIVERY_BUSY):].strip() or "busy"
    if busy and code is not None:
        _delivery_busy(conn, cfg, d, st, busy)
        return
    st["busy"] = None
    if code == 0:
        # a build that was kept but never installed is superseded by this one, which
        # carries its tickets too: installed now, or pending again together
        earlier = [i for i in ((st["install_pending"] or {}).get("tickets") or []) if i not in tids]
        if pending_install and d.get("install_cmd"):
            st["install_pending"] = {"tickets": tids + earlier, "why": pending_install, "since": db.now(),
                                     "retry_at": db.now() + _install_retry_seconds(d), "tries": 0,
                                     "running": None}
        else:
            st["install_pending"] = None
            if not pending_install:
                for tid in earlier:
                    db.event(conn, tid, "delivery", f"{d['name']} installed with a newer delivery "
                             f"(with {', '.join(f'#{i}' for i in tids) or 'asked by hand'})")
        tids = tids + earlier
    names = ", ".join(f"#{i}" for i in tids) or words.say("notify.delivery_by_hand")
    if code == 0:
        msg = (f"{d['name']} delivered (with {names})" if not pending_install
               else f"{d['name']} built, not installed: {pending_install} (with {names})")
        head = (words.say("notify.delivery_done", name=d["name"],
                          done=d.get("done_text") or words.say("notify.delivery_done_text"))
                if not pending_install
                else words.say("notify.delivery_not_installed", name=d["name"], why=pending_install))
        if pending_install and installed and not_installed:
            # some devices got it and some did not: name both (night watch A40, 19 Oct 2026:
            # "not installed on the phone" although one iPhone had it and only the other did not)
            head = words.say("notify.delivery_mixed", name=d["name"],
                             installed=", ".join(words.say("notify.delivery_on", device=n) for n in installed),
                             not_installed="; ".join(words.say("notify.delivery_not_on", device=n, why=why)
                                                     for n, why in not_installed))
            msg = (f"{d['name']} installed on {', '.join(installed)}, not on "
                   + "; ".join(f"{n}: {why}" for n, why in not_installed) + f" (with {names})")
        kind = "delivered"
        st["last"] = {"ok": True, "ts": db.now(), "tickets": tids, "install_pending": pending_install or None}
        # kept apart from `last`, which a failed build overwrites: the disk gate's cleanup
        # deletes what is older than this in builds/
        st["last_ok"] = st["last"]["ts"]
    else:
        why = why or f"exit {code}"
        msg = f"{d['name']} delivery failed ({why}); log {out_log}"
        head = words.say("notify.delivery_failed", name=d["name"], why=why, log=out_log)
        kind = "delivery_failed"
        # nothing is reopened; the next delivery, whatever starts it, carries these along
        st["carried"] = [i for i in tids if i not in st["pending"]]
        st["last"] = {"ok": False, "ts": db.now(), "tickets": tids, "why": why, "log": str(out_log)}
    st["running"] = None
    _save_delivery_state(conn, d, st)
    for tid in tids:
        db.event(conn, tid, "delivery", msg)
    log(msg)
    notify.send(f"{head}\n{_ticket_list(conn, tids)}", conn=conn, ticket_id=None, kind=kind,
                title=f"{d['name']}: {names}")


def _device_installs(out: str) -> tuple[list[str], list[tuple[str, str]]]:
    """The per-device lines of a multi-device delivery: `INSTALLED <name>` (maybe followed by
    a parenthesised remark) and `INSTALL-PENDING <name>: <why>`. The names installed, and
    (name, why) of those not."""
    installed, pending = [], []
    for line in out.splitlines():
        if line.startswith("INSTALLED "):
            name = re.sub(r"\s*\(.*\)\s*$", "", line[len("INSTALLED "):]).strip()
            if name and name not in installed:
                installed.append(name)
        elif line.startswith("INSTALL-PENDING ") and ":" in line:
            name, why = line[len("INSTALL-PENDING "):].split(":", 1)
            if name.strip():
                pending.append((name.strip(), why.strip() or "not installed"))
    return installed, pending


def _delivery_busy(conn, cfg: dict, d: dict, st: dict, why: str) -> None:
    """The delivery said it may not run yet: keep its tickets, try again `retry_minutes`
    later, and the first time it has been busy for BUSY_ASK_SECONDS, ask the owner once."""
    run = st["running"]
    tids = run["tickets"]
    now = db.now()
    busy = st["busy"] or {"since": run["started"], "asked": False, "tries": 0}
    busy.update(why=why, tries=busy.get("tries", 0) + 1,
                retry_at=now + float(d.get("retry_minutes", 5)) * 60)
    st["busy"] = busy
    st["carried"] = tids + [i for i in st["carried"] if i not in tids]
    st["carried"] = [i for i in st["carried"] if i not in st["pending"]]
    st["running"] = None
    _save_delivery_state(conn, d, st)
    first = busy["tries"] == 1
    if first:
        for tid in tids:
            db.event(conn, tid, "delivery", f"{d['name']} delivery waits: {why}; tried again every "
                     f"{d.get('retry_minutes', 5)} min")
    log(f"{d['name']} delivery busy ({why}); retry {busy['tries']} after {d.get('retry_minutes', 5)} min")
    if not busy["asked"] and now - busy["since"] >= BUSY_ASK_SECONDS:
        busy["asked"] = True
        _save_delivery_state(conn, d, st)
        hours = (now - busy["since"]) / 3600
        names = ", ".join(f"#{i}" for i in tids) or words.say("notify.delivery_by_hand")
        notify.send(words.say("notify.delivery_busy", name=d["name"], hours=f"{hours:.0f}", why=why)
                    + f"\nustabasi deliver \"{d['name']}\" --force\n{_ticket_list(conn, tids)}".rstrip(),
                    conn=conn, ticket_id=None, kind="delivery_busy", title=f"{d['name']}: {names}")


#: how long one install retry may run before it is killed (devicectl itself gives up at 120 s)
INSTALL_RETRY_MAX_SECONDS = 15 * 60


def _install_retry_seconds(d: dict) -> float:
    return float(d.get("install_retry_minutes", 10)) * 60


def _start_install_retry(conn, cfg: dict, d: dict, st: dict) -> None:
    """Install the kept build again: `install_cmd` alone, holding the build lock without
    waiting for it. Nothing is built here."""
    ip = st["install_pending"]
    cmd = d["install_cmd"]
    inner = [os.path.expanduser(c) for c in cmd] if isinstance(cmd, list) else [*login_shell(), cmd]
    run_dir = new_run_dir(config.paths()["runs"] / f"delivery-{db.slugify(d['name'])}", ip["tries"] + 1, "install")
    spec = {"argv": [sys.executable, "-m", "ustabasi.cli", "build-lock", "--no-wait", "--", *inner],
            "cwd": d["repo"],
            "env": {"USTABASI_DELIVERY": d["name"], "USTABASI_DELIVERY_OUT": str(run_dir),
                    "USTABASI_DELIVERY_TICKETS": ",".join(str(i) for i in ip["tickets"]),
                    "USTABASI_DELIVERY_FORCE": "",
                    "PYTHONPATH": str(config.REPO_DIR)}}
    if cfg.get("nudge", True):
        spec["nudge"] = [sys.executable, "-m", "ustabasi.cli", "tick"]
    _write_private(run_dir / "cmd.json", json.dumps(spec, ensure_ascii=False))
    proc = subprocess.Popen(
        [sys.executable, "-m", "ustabasi.wrap", str(run_dir)],
        cwd=str(config.REPO_DIR),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=wrap.run_env({"env": {"PYTHONPATH": str(config.REPO_DIR)}}),
    )
    ip["running"] = {"pid": proc.pid, "run_dir": str(run_dir), "started": db.now()}
    _save_delivery_state(conn, d, st)
    log(f"{d['name']} install retry {ip['tries'] + 1} started for "
        f"{', '.join(f'#{i}' for i in ip['tickets'])} pid={proc.pid}")


def _finish_install_retry(conn, d: dict, st: dict, code: int | None, why: str = "") -> None:
    ip = st["install_pending"]
    run = ip["running"]
    ip["running"] = None
    out = _tail(Path(run["run_dir"]) / "stdout.log", 20000)
    pending = next((l[len(INSTALL_PENDING):].strip() for l in out.splitlines() if l.startswith(INSTALL_PENDING)), None)
    if code == buildlock.BUSY_EXIT:
        # a build took the lock first: not a try; the next pass looks again
        _save_delivery_state(conn, d, st)
        log(f"{d['name']} install retry skipped: a build holds the build lock")
        return
    if code != 0 or pending is not None:
        ip["tries"] += 1
        ip["why"] = pending or why or f"exit {code}"
        ip["retry_at"] = db.now() + _install_retry_seconds(d)
        _save_delivery_state(conn, d, st)
        log(f"{d['name']} install retry {ip['tries']} failed ({ip['why']}); next in "
            f"{int(_install_retry_seconds(d) // 60)} min")
        return
    tids = sorted(ip["tickets"])
    names = ", ".join(f"#{i}" for i in tids)
    st["install_pending"] = None
    if st["last"] and st["last"].get("ok"):
        st["last"]["install_pending"] = None
    _save_delivery_state(conn, d, st)
    for tid in tids:
        db.event(conn, tid, "delivery", f"{d['name']} installed on the phone (retry {ip['tries'] + 1} of the kept build;"
                 f" with {names})")
    log(f"{d['name']} installed on retry {ip['tries'] + 1} for {names or '-'}")
    said = names or words.say("notify.delivery_by_hand")
    notify.send(f"{words.say('notify.delivery_retried', name=d['name'], names=said)}\n{_ticket_list(conn, tids)}".rstrip(),
                conn=conn, ticket_id=None, kind="delivered", title=f"{d['name']}: {said}")


def _check_install_retry(conn, cfg: dict, d: dict, st: dict) -> bool:
    """Reap a finished install retry and start the next one when it is due. True while a
    retry is running: no delivery of this name starts under it."""
    ip = st["install_pending"]
    if not ip or not d.get("install_cmd"):
        return False
    run = ip.get("running")
    if run:
        exit_file = Path(run["run_dir"]) / "exit.code"
        if exit_file.exists():
            _finish_install_retry(conn, d, st, int(exit_file.read_text().strip() or "1"))
        elif not _pid_alive(run["pid"]):
            _finish_install_retry(conn, d, st, None, "the install process vanished")
        elif db.now() - run["started"] > INSTALL_RETRY_MAX_SECONDS:
            _kill_group(run["pid"])
            _finish_install_retry(conn, d, st, None, f"killed after {INSTALL_RETRY_MAX_SECONDS // 60} min")
        else:
            return True
        return False
    if st["running"] or db.now() < ip.get("retry_at", 0):
        return False
    lock = buildlock.holder()
    if lock is not None:
        log(f"{d['name']} install retry waits: a build holds the build lock (pid {lock.get('pid')})")
        return False
    _start_install_retry(conn, cfg, d, st)
    return True


def _check_deliveries(conn, cfg: dict) -> None:
    """Every pass: reap a finished delivery, then start a pending one whose batch is whole,
    or else retry the install of a build that is kept but not on the phone.
    No account and no slot needed, so it runs while the queue is paused too."""
    for d in deliveries(cfg):
        try:
            st = _delivery_state(conn, d)
            run = st["running"]
            if run:
                exit_file = Path(run["run_dir"]) / "exit.code"
                if exit_file.exists():
                    code = int(exit_file.read_text().strip() or "1")
                    _finish_delivery(conn, cfg, d, st, code)
                elif not _pid_alive(run["pid"]):
                    _finish_delivery(conn, cfg, d, st, None, "the delivery process vanished")
                elif db.now() - run["started"] > cfg["max_runtime_minutes"].get("delivery", 120) * 60:
                    _kill_group(run["pid"])
                    _finish_delivery(conn, cfg, d, st, None,
                                     f"killed after {cfg['max_runtime_minutes'].get('delivery', 120)} min")
                else:
                    continue
                st = _delivery_state(conn, d)
            if (st["install_pending"] or {}).get("running"):
                if _check_install_retry(conn, cfg, d, st):
                    continue
                st = _delivery_state(conn, d)
            if not _maybe_start_delivery(conn, cfg, d, st):
                _check_install_retry(conn, cfg, d, st)
        except Exception as e:  # noqa: BLE001
            log(f"{d['name']} delivery error: {e!r}")


def _delivery_max_wait_seconds(cfg: dict, d: dict) -> float:
    minutes = d.get("max_wait_minutes", cfg.get("delivery_max_wait_minutes", 60))
    return float(minutes) * 60


def _delivery_waited(conn, st: dict) -> tuple[int, float] | None:
    """The oldest pending ticket and how long since it merged, or None when nothing merged
    is pending (asked by hand, a busy retry). A ticket marked before the merge time was kept
    counts from its finished_at."""
    oldest = None
    for tid in st["pending"]:
        ts = st["pending_since"].get(str(tid))
        if ts is None:
            t = db.get(conn, tid)
            ts = t["finished_at"] if t and t["finished_at"] else None
        if ts is not None and (oldest is None or ts < oldest[1]):
            oldest = (tid, ts)
    return (oldest[0], db.now() - oldest[1]) if oldest else None


def _maybe_start_delivery(conn, cfg: dict, d: dict, st: dict) -> bool:
    """Start the pending delivery when its batch is whole; True when it started."""
    if not (st["pending"] or st["manual"] or st["busy"]):
        return False
    if st["busy"] and not st["force"] and db.now() < st["busy"].get("retry_at", 0):
        return False
    holders = delivery_holders(conn, d)
    if holders:
        waited = _delivery_waited(conn, st)
        cap = _delivery_max_wait_seconds(cfg, d)
        names = ", ".join(f"#{o['id']}" for o in holders)
        if waited is None or waited[1] < cap:
            log(f"{d['name']} delivery waits for {names}")
            return False
        # Night watch A40 (19 Oct 2026): the Wordgame app waited 15 h for #348. Past the cap
        # it goes with what is merged; the holders, once merged, mark it pending again.
        msg = (f"{d['name']} delivery waited {int(waited[1] // 60)} min (cap {int(cap // 60)}) and starts "
               f"without waiting for {names}; they get a delivery of their own when they merge")
        db.event(conn, waited[0], "delivery", msg)
        log(msg)
    head = _git(d["repo"], "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
    if head != d["branch"]:
        log(f"{d['name']} delivery waits: {d['repo']} is on '{head}', not '{d['branch']}'")
        return False
    _start_delivery(conn, cfg, d, st)
    return True


# ---------------------------------------------------------------- disk gate

# how far above min_free_gb the disk has to come back, and for how long, before the episode
# is over. Night watch A33 (15 Oct 2026): with only the margin, a disk hovering around 5 GB
# opened seven episodes in a day, each with the same push, while #257 waited 73 minutes.
DISK_REARM_GB = 1.0
DISK_REARM_SECONDS = 30 * 60
#: how long into an episode, with the gate closed, the queue deletes what it owns
DISK_CLEANUP_SECONDS = 30 * 60
#: how long into an episode, with the gate still closed, the owner is told what holds the space
DISK_TELL_SECONDS = 2 * 3600
#: how many growing tickets the critical push names, and how big a /tmp folder a running
#: ticket wrote to has to be before it is named too
DISK_GROWTH_TOP = 3
DISK_TMP_MIN_BYTES = 500_000_000
#: what a ticket must have grown to be named growing: under it the push would say +0.0 GB
DISK_GROWTH_MIN_BYTES = 50_000_000
#: the meta keys of one episode; all cleared together when it ends
DISK_EPISODE_KEYS = ("disk_low_since", "disk_ok_since", "disk_cleaned_at", "disk_freed", "disk_told_at",
                     "disk_critical_at", "disk_sizes")


def load1() -> float:
    """The machine's one-minute load average.

    USTABASI_FAKE_LOAD stands in for the real number: the tests have to close the gate
    without loading a Mac, and keep it open on a Mac that is loaded."""
    fake = os.environ.get("USTABASI_FAKE_LOAD")
    if fake:
        return float(fake)
    try:
        return os.getloadavg()[0]
    except OSError:
        return 0.0


#: The stages the load gate holds: the ones that put a test suite or a build on the machine.
#: A verifier or triage run is a Claude session waiting on the API, and it finishes a
#: ticket that is holding a worktree.
LOAD_GATED_STAGES = ("worker", "check")


def load_gate(cfg: dict, running: int, load: float | None = None) -> str | None:
    """Why no worker or check may start right now because of machine load, or None.

    The queue ran `slots` tickets side by side whatever the machine could take: on 25 Oct
    2026 that was 8 on an 8-core, 16 GB Air at load averages 17/24/26 with 10 GB in swap.
    Nothing broke outright; the suites did. A check that is red because its tests timed
    out under load costs what red costs -- a worker round to find that out and a check
    again after it -- and most of that week's ~24 failed checks were that, not the code.

    So a worker or a check starts only while the one-minute load is under
    `max_load_per_core` × cores, and only while at least one of the queue's own runs is in
    flight: load it did not cause it cannot wait out, and load it did cause drops when those
    runs finish, so nothing starves behind the gate. On a pass that finds nothing running,
    the first start goes through and the next ones see it as a run going. `slots` stays the
    upper bound; this is the one the machine sets. 0 turns it off.
    """
    per_core = float(cfg.get("max_load_per_core") or 0)
    if per_core <= 0 or running <= 0:
        return None
    cores = os.cpu_count() or 1
    limit = per_core * cores
    load = load1() if load is None else load
    if load < limit:
        return None
    return f"load {load:.0f} on {cores} cores (limit {limit:.0f}) with {running} run(s) going"


# a verify_cmd that drives a mobile toolchain: xcodebuild, expo or eas as a command word
# (`npx expo ...`, `eas build`), not as part of a path or a longer name
_MOBILE_CMD = re.compile(r"(?<![\w./-])(xcodebuild|expo|eas)(?![\w.-])")
# `cd <dir>` in a verify_cmd: the directory its suite actually runs in
_CD_ARG = re.compile(r"(?:^|[;&|(]|&&|\|\|)\s*cd\s+(\"[^\"]*\"|'[^']*'|[^\s;&|)]+)")


def _is_mobile_dir(d: Path) -> bool:
    """An Expo/React Native or native iOS app lives in `d`."""
    try:
        if (d / "ios").is_dir() or any(d.glob("*.xcodeproj")):
            return True
        app_json = d / "app.json"
        if app_json.is_file():
            try:
                if "expo" in (json.loads(app_json.read_text()) or {}):
                    return True
            except (ValueError, AttributeError, TypeError):
                pass
        for f in d.glob("app.config.*"):
            if f.is_file() and "expo" in f.read_text(errors="replace"):
                return True
    except OSError:
        pass
    return False


def is_mobile_check(t) -> bool:
    """Whether this ticket's mechanical check builds or tests a mobile app.

    Only those take the check lock (The owner, 27 Oct 2026: checks may run in parallel; the
    lock is for mobile apps). A mobile check is the one whose suite drags a simulator, an
    xcodebuild or the Metro/Expo toolchain onto the Mac -- the load the lock was made for.
    A web, backend or python suite is light enough to run beside others, and holding it
    behind someone else's 40-minute iOS check only delays its ticket. So: the repo (its
    worktree when it has one), or a directory the verify_cmd cd's into, holds an Expo app
    (app.json / app.config.* with an expo key), an ios/ dir or an *.xcodeproj; or the
    verify_cmd itself runs xcodebuild, expo or eas. This is the one place that rule lives.
    """
    card = json.loads(t["card"]) if isinstance(t["card"], str) else (t["card"] or {})
    cmd = card.get("verify_cmd") or ""
    if _MOBILE_CMD.search(cmd):
        return True
    base = t["worktree"] if t["worktree"] and Path(t["worktree"]).is_dir() else t["repo"]
    if not base:
        return False
    base = Path(base)
    dirs = [base]
    for arg in _CD_ARG.findall(cmd):
        arg = os.path.expanduser(arg.strip("\"'"))
        dirs.append(base / arg)     # an absolute arg replaces base
    return any(_is_mobile_dir(d) for d in dirs)


def check_lock_holders(conn, mobile_only: bool = False) -> list:
    """The check runs holding the check lock right now: running checks whose process is
    still there. A holder whose pid is gone holds nothing, from the very pass that finds it
    gone, whether or not that pass has reaped it yet.

    `mobile_only`: only the mobile-app checks (is_mobile_check), the ones that count against
    `max_parallel_checks`. Without it every running check, which is what a heavy build waits
    for (buildlock.wait_for_checks)."""
    return [t for t in db.all_tickets(conn, ("running",))
            if t["stage"] == "check" and _pid_alive(t["pid"])
            and (not mobile_only or is_mobile_check(t))]


def check_lock_wait(conn, cfg: dict, t) -> int | None:
    """The ticket this queued check waits for because the check lock is full, or None.

    The load gate only holds new starts, and at load 13-16 on 8 cores four suites still
    started together and slowed each other past the 45-minute ceiling (25 Oct 2026: #526
    killed seven times with no red test). A check is the one run that puts a whole test
    suite on the machine, so like heavy builds (`build-lock`) they take turns: at most
    `max_parallel_checks` (default 1) at a time. A check waiting here has not started: its
    clock is not running and it cannot be stuck. 0 turns the lock off. Verifier and triage
    runs never take it, and neither does a check stage with no verify_cmd, which runs nothing.

    Only mobile-app checks take it and only they count as holders (is_mobile_check; the owner,
    27 Oct 2026): a web, backend or python check never waits here and never makes one wait.
    """
    limit = int(cfg.get("max_parallel_checks") or 0)
    if limit <= 0 or t["status"] != "queued" or t["stage"] != "check":
        return None
    if not json.loads(t["card"]).get("verify_cmd"):
        return None
    if not is_mobile_check(t):
        return None
    holders = [h for h in check_lock_holders(conn, mobile_only=True) if h["id"] != t["id"]]
    if len(holders) < limit:
        return None
    # the one most likely to let go first: the longest-running
    return min(holders, key=lambda h: h["started_at"] or 0)["id"]


def build_lock_wait(cfg: dict, t) -> str | None:
    """What heavy build this queued check waits for, or None.

    The check lock kept suites apart and the build lock kept builds apart, but neither knew
    of the other: on the night of 25 Oct 2026 #552's Debug and #554's Release xcodebuild ran
    under #545's and #553's suites, the load reached 36 on 8 cores, and checks with no red
    test were killed at the ceiling until the tickets failed. A suite and a build are the
    same kind of load, so a check does not start while a build holds the build lock, and a
    build does not start while a check runs (buildlock.wait_for_checks). Its clock has not
    started while it waits. `checks_wait_for_builds` false turns it off."""
    if not cfg.get("checks_wait_for_builds", True):
        return None
    if t["status"] != "queued" or t["stage"] != "check" or not json.loads(t["card"]).get("verify_cmd"):
        return None
    lock = buildlock.holder()
    if lock is None:
        return None
    return f"a build (pid {lock.get('pid', '?')})"


def _check_lock_waiting(conn, t, holder, why: str = "the check lock is taken (max_parallel_checks)") -> None:
    """One event per holder a check waits for, not one a pass. `holder` is a ticket id, or
    a description of the build it waits for."""
    key = f"check_wait:{t['id']}"
    prev = db.meta_get(conn, key)
    prev = json.loads(prev) if prev else None
    if prev and prev.get("holder") == holder:
        return
    db.meta_set(conn, key, json.dumps({"holder": holder, "since": (prev or {}).get("since") or db.now()}))
    what = f"#{holder}" if isinstance(holder, int) else holder
    db.event(conn, t["id"], "check", f"check waits for {what}: {why}; its clock has not started")


def _check_lock_taken(conn, t) -> None:
    key = f"check_wait:{t['id']}"
    prev = db.meta_get(conn, key)
    if not prev:
        return
    since = json.loads(prev).get("since") or db.now()
    db.meta_set(conn, key, None)
    db.event(conn, t["id"], "check", f"got the check lock after {int((db.now() - since) // 60)} min of waiting")


def free_gb(path: Path | None = None) -> float:
    """Free space on the volume holding the worktrees, in GB.

    USTABASI_FAKE_FREE_GB stands in for the real number: the tests have to close the gate
    without filling a disk."""
    fake = os.environ.get("USTABASI_FAKE_FREE_GB")
    if fake:
        return float(fake)
    path = path or config.paths()["worktrees"]
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free / 1e9


def disk_low(cfg: dict) -> float | None:
    """The free GB when it is under min_free_gb (the gate is closed), else None."""
    limit = float(cfg.get("min_free_gb") or 0)
    if limit <= 0:
        return None
    free = free_gb()
    return free if free < limit else None


def disk_gate(conn, cfg: dict) -> float | None:
    """Close the queue to new runs while the disk is nearly full; None when it is open.

    A closed gate is a hold, not a block: no ticket is touched, nothing goes red, running
    stages carry on. #80 lost a round to ENOSPC on 1 Oct 2026 because nothing looked.

    The gate opens and closes with every tick's free space, but the episode it belongs to
    starts at the first closing (`disk_low_since`) and ends only once the disk has stayed
    DISK_REARM_GB above the limit for DISK_REARM_SECONDS, so a disk hovering on the line is
    one episode. Closing sends nothing. Once per episode, with the gate closed: after
    DISK_CLEANUP_SECONDS the queue deletes what it owns (`disk_cleanup`), and after
    DISK_TELL_SECONDS the owner gets one message naming what uses the space.

    And once per episode, the first pass free space is under `disk_critical_gb` (default 2),
    whenever that is: a second push with the free space of that moment, naming the running
    tickets that grew most since the episode began (`disk_growth`). Night watch A42 (17 Oct
    2026): the disk went from 4.8 GB to 0.6 GB under four workers and nobody heard of it.
    Nothing is stopped for it."""
    limit = float(cfg.get("min_free_gb") or 0)
    if limit <= 0:
        return None
    free = free_gb()
    now = db.now()
    since = db.meta_get(conn, "disk_low_since")
    if free >= limit:
        if not since:
            return None
        if free < limit + DISK_REARM_GB:
            db.meta_set(conn, "disk_ok_since", None)
            return None
        ok = db.meta_get(conn, "disk_ok_since")
        if not ok:
            db.meta_set(conn, "disk_ok_since", now)
        elif now - float(ok) >= DISK_REARM_SECONDS:
            for key in DISK_EPISODE_KEYS:
                db.meta_set(conn, key, None)
            mins = int((now - float(since)) // 60)
            db.event(conn, None, "disk", f"disk recovered: {free:.1f} GB free; the episode lasted {mins} min")
            log(f"disk recovered: {free:.1f} GB free")
        return None
    db.meta_set(conn, "disk_ok_since", None)
    if not since:
        since = now
        db.meta_set(conn, "disk_low_since", since)
        db.event(conn, None, "disk", f"{free:.1f} GB free, under min_free_gb {limit:g}; no new runs")
        kick_disk_cleaner(conn, cfg, "gate closed")
    since = float(since)
    try:
        _disk_baseline(conn, cfg)
    except Exception as e:  # noqa: BLE001
        log(f"error while measuring the running tickets: {e!r}")
    if now - since >= DISK_CLEANUP_SECONDS and not db.meta_get(conn, "disk_cleaned_at"):
        # stamped first: a cleanup that raises is not retried every tick
        db.meta_set(conn, "disk_cleaned_at", now)
        try:
            db.meta_set(conn, "disk_freed", disk_cleanup(conn, cfg))
        except Exception as e:  # noqa: BLE001
            log(f"error while freeing disk: {e!r}")
            db.event(conn, None, "disk", f"disk cleanup failed: {e!r}")
        free = free_gb()
    if now - since >= DISK_TELL_SECONDS and free < limit and not db.meta_get(conn, "disk_told_at"):
        db.meta_set(conn, "disk_told_at", now)
        notify.send(disk_message(conn, cfg, free, limit, now - since), conn=conn, kind="disk")
    critical = float(cfg.get("disk_critical_gb") or 0)
    if free < min(critical, limit) and not db.meta_get(conn, "disk_critical_at"):
        db.meta_set(conn, "disk_critical_at", now)
        db.event(conn, None, "disk", f"{free:.1f} GB free, under disk_critical_gb {critical:g}")
        kick_disk_cleaner(conn, cfg, "critical")
        notify.send(disk_critical_message(conn, cfg, free, critical), conn=conn, kind="disk")
    return free if free < limit else None


def kick_disk_cleaner(conn, cfg: dict, why: str) -> None:
    """Start the Mac's disk cleaner now (`disk_cleaner_cmd`), not at its next hourly turn.

    Fire and forget: the tick does not wait for it, and a cleaner that cannot be started is
    an event, never an error. The owner, 5 Nov 2026: freeing space is the cleaner's job."""
    cmd = cfg.get("disk_cleaner_cmd") or []
    if not cmd:
        return
    try:
        subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        db.event(conn, None, "disk", f"disk cleaner started ({why})")
    except OSError as e:
        db.event(conn, None, "disk", f"disk cleaner could not be started ({why}): {e!r}")


# ---------------------------------------------------------------- battery

BATTERY_KEYS = ("battery_since", "battery_told_at", "battery_low_at")
_PMSET_PERCENT = re.compile(r"(\d{1,3})%")


def parse_pmset_batt(out: str) -> tuple[bool, int] | None:
    """`pmset -g batt` -> (on battery, percent); None when the Mac has no battery or the
    output says nothing usable."""
    m = _PMSET_PERCENT.search(out or "")
    if "InternalBattery" not in (out or "") or not m:
        return None
    return "'Battery Power'" in out, int(m.group(1))


def battery_state() -> tuple[bool, int] | None:
    """The Mac's power source and charge. USTABASI_FAKE_BATTERY stands in for it, as the
    other gates' fakes do: "ac", "none", or "battery:<percent>"."""
    fake = os.environ.get("USTABASI_FAKE_BATTERY")
    if fake is not None:
        if fake.startswith("battery:"):
            return True, int(fake.split(":", 1)[1])
        return (False, 100) if fake == "ac" else None
    try:
        r = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_pmset_batt(r.stdout) if r.returncode == 0 else None


def battery_gate(conn, cfg: dict, state: tuple[bool, int] | None = None) -> int | None:
    """Close the queue to new runs while the Mac is on a nearly empty battery; None when open.

    Night watch A65 (28 Oct 2026): the Mac ran on battery from 21:03, died at ~07:39 and was
    off until 09:46; nothing said so, and the deadman's push after the reboot read
    "supervisor went quiet". An episode starts with the first tick on battery (`battery_since`).
    After `battery_tell_minutes` the owner gets one push; the first tick at or under
    `battery_min_percent` closes the gate and sends a second one. Like the disk gate it only
    holds starts. Back on power the episode ends, with one line if he was told."""
    state = battery_state() if state is None else state
    if state is None:
        return None
    on_battery, pct = state
    now = db.now()
    since = db.meta_get(conn, "battery_since")
    if not on_battery:
        if since:
            told = db.meta_get(conn, "battery_told_at") or db.meta_get(conn, "battery_low_at")
            for key in BATTERY_KEYS:
                db.meta_set(conn, key, None)
            mins = int((now - float(since)) // 60)
            db.event(conn, None, "battery", f"back on power at {pct}% after {mins} min on battery")
            if told:
                notify.send(words.say("notify.battery_back", pct=pct, mins=mins), conn=conn,
                            kind="battery", title=words.say("notify.battery_back_title", pct=pct))
        return None
    if not since:
        since = now
        db.meta_set(conn, "battery_since", since)
        db.event(conn, None, "battery", f"on battery at {pct}%")
    mins = int((now - float(since)) // 60)
    tell = float(cfg.get("battery_tell_minutes") or 0)
    if tell > 0 and now - float(since) >= tell * 60 and not db.meta_get(conn, "battery_told_at"):
        db.meta_set(conn, "battery_told_at", now)
        notify.send(words.say("notify.battery_not_charging", mins=mins, pct=pct,
                              floor=int(cfg.get("battery_min_percent") or 0)),
                    conn=conn, kind="battery", title=words.say("notify.battery_not_charging_title", pct=pct))
    floor = int(cfg.get("battery_min_percent") or 0)
    if floor <= 0 or pct > floor:
        return None
    if not db.meta_get(conn, "battery_low_at"):
        db.meta_set(conn, "battery_low_at", now)
        running = len(db.all_tickets(conn, ("running",)))
        db.event(conn, None, "battery", f"battery {pct}%, at or under battery_min_percent {floor}; no new runs")
        notify.send(words.say("notify.battery_low", pct=pct, mins=mins, running=running),
                    conn=conn, kind="battery", title=words.say("notify.battery_low_title", pct=pct))
    return pct


# ---------------------------------------------------------------- what is growing

def _disk_live_tickets(conn) -> list:
    return [t for t in db.all_tickets(conn) if ticket_is_live(t)]


def _delivery_caches(conn, cfg: dict, holder: dict | None) -> dict[int, list[Path]]:
    """{ticket id: the build caches (`build_cache`, builds/*/dd) its delivery or build holds}:
    a delivery or install retry that is running holds its caches for every ticket it covers,
    and a build under the build lock started in a ticket's worktree holds the caches of each
    delivery whose build_dir its command names."""
    out: dict[int, list[Path]] = {}
    for d in deliveries(cfg):
        if not d.get("build_dir"):
            continue
        bd = Path(os.path.expanduser(d["build_dir"]))
        caches = [bd / c for c in d.get("build_cache") or [] if (bd / c).is_dir()]
        if not caches:
            continue
        st = _delivery_state(conn, d)
        tids = list((st["running"] or {}).get("tickets") or [])
        ip = st["install_pending"] or {}
        if ip.get("running"):
            tids += ip.get("tickets") or []
        if holder and str(bd) in str(holder.get("cmd") or ""):
            cwd = Path(str(holder.get("cwd") or "/nonexistent"))
            for t in db.all_tickets(conn):
                if t["worktree"] and _under(cwd, Path(t["worktree"])):
                    tids.append(t["id"])
        for tid in tids:
            out.setdefault(int(tid), [])
            out[int(tid)] += [c for c in caches if c not in out[int(tid)]]
    return out


def _disk_context(conn, cfg: dict) -> dict:
    """Which tickets hold which build caches, asked once a pass; the simulators and the
    DerivedData folders are asked for only when a ticket is measured (`_disk_ctx_full`)."""
    try:
        holder = buildlock.holder()
    except Exception:  # noqa: BLE001
        holder = None
    return {"conn": conn, "cfg": cfg, "caches": _delivery_caches(conn, cfg, holder)}


def _disk_ctx_full(ctx: dict) -> dict:
    if "sims" not in ctx:
        ctx["sims"] = list_simulators(ctx["conn"], ctx["cfg"]) or []
        ctx["dd"] = _derived_data_entries(ctx["cfg"])
    return ctx


def _disk_measured_tickets(conn, ctx: dict) -> list:
    """The tickets whose growth is measured: the live ones, and those a running delivery or
    build holds build caches for."""
    tickets = _disk_live_tickets(conn)
    seen = {t["id"] for t in tickets}
    for tid in ctx["caches"]:
        t = db.get(conn, tid)
        if t is not None and tid not in seen:
            tickets.append(t)
            seen.add(tid)
    return tickets


def _ticket_disk_paths(t) -> list[Path]:
    """The ticket's worktree and its folder of run directories."""
    p = config.paths()
    return [Path(t["worktree"]) if t["worktree"] else p["worktrees"] / f"{t['id']}-{t['slug']}",
            p["runs"] / f"{t['id']}-{t['slug']}"]


def _ticket_disk_parts(t, ctx: dict) -> dict[str, int]:
    """What a ticket takes on disk, by kind: its worktree and runs; its scratch folder (the
    $TMPDIR the queue gives it); the simulators carrying its owner tag; the DerivedData
    folders built from its worktree; builds/<id>-* folders of its own and the build caches
    its delivery or build holds (`_delivery_caches`). Night watch A42 (25 Oct 2026): three
    tickets were named "most growing" at +0.0 GB each while the disk filled with their
    simulator builds, because only the worktree and runs were counted."""
    _disk_ctx_full(ctx)
    wt, runs = _ticket_disk_paths(t)
    parts = {"worktree": _bytes_used(wt), "runs": _bytes_used(runs), "tmp": _bytes_used(scratch_dir(t))}
    tags = _ticket_tags(t)
    parts["simulator"] = sum(_sim_bytes(d) for d in ctx["sims"]
                             if (m := SIM_TAG_RE.search(d.get("name") or "")) and m.group(1) in tags)
    roots = {wt}
    try:
        roots.add(wt.resolve())
    except OSError:
        pass
    parts["DerivedData"] = sum(_bytes_used(d) for d, ws in ctx["dd"] if any(_under(ws, r) for r in roots))
    builds = config.paths()["builds"]
    own = sorted(builds.glob(f"{t['id']}-*")) if builds.is_dir() else []
    parts["builds"] = sum(_bytes_used(b) for b in own) + sum(_bytes_used(c) for c in ctx["caches"].get(t["id"], []))
    return parts


def _disk_baseline(conn, cfg: dict) -> None:
    """What each measured ticket takes, by kind (`_ticket_disk_parts`), measured the first
    pass of the episode it is seen in (`disk_sizes`), so growth is counted from there."""
    sizes = json.loads(db.meta_get(conn, "disk_sizes") or "{}")
    ctx = _disk_context(conn, cfg)
    new = {str(t["id"]): _ticket_disk_parts(t, ctx)
           for t in _disk_measured_tickets(conn, ctx) if str(t["id"]) not in sizes}
    if new:
        db.meta_set(conn, "disk_sizes", json.dumps({**sizes, **new}))


def _tmp_roots() -> list[str]:
    """/tmp and $TMPDIR."""
    return ["/tmp", os.environ.get("TMPDIR") or ""]


def _tmp_top(path: str, roots: list[str]) -> str | None:
    """The top-level folder of a tmp root that `path` is in, or None."""
    for r in roots:
        if path.startswith(r + "/"):
            return r + "/" + path[len(r) + 1:].split("/", 1)[0]
    return None


def _open_paths(pids) -> list[str]:
    """Every file the processes have open, by lsof; nothing when it cannot be asked."""
    lsof = reap._lsof()
    if not lsof or not pids:
        return []
    try:
        r = subprocess.run([lsof, "-n", "-P", "-a", "-p", ",".join(str(p) for p in sorted(pids)), "-Fn"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return []
    return [line[1:] for line in r.stdout.splitlines() if line.startswith("n/")]


def _tmp_written(tickets, procs=None) -> dict[str, list[int]]:
    """The /tmp and $TMPDIR folders the running tickets' processes are in, name on their
    command line or hold a file open in: {top-level folder: the ids of the tickets in it}. A process is the
    ticket's when it runs under its run (its pid), or its cwd or command line is the
    ticket's worktree or runs, or it runs under one that is. Only looked at, so unlike
    `ticket_leftovers` a Claude session and what runs under it count too."""
    roots = reap.variants(_tmp_roots())       # each as written and resolved, longest first
    if not roots or not tickets:
        return {}
    procs = reap.snapshot() if procs is None else procs
    by_pid = {pr.pid: pr for pr in procs}
    uid = os.getuid()
    out: dict[str, list[int]] = {}
    for t in tickets:
        paths = reap.variants(ticket_paths(t))
        mine = reap.descendants(procs, [t["pid"]] + [pr.pid for pr in procs
                                                     if pr.uid == uid and reap._belongs(pr, paths, None)])
        mine.discard(os.getpid())
        seen = []
        for pid in mine:
            pr = by_pid.get(pid)
            if pr is None:
                continue
            if pr.cwd:
                seen.append(pr.cwd)
            seen += [w.strip("'\"") for w in pr.command.split() if w.strip("'\"").startswith("/")]
        seen += _open_paths(mine & set(by_pid))
        for path in seen:
            top = _tmp_top(path, roots)
            if top and t["id"] not in out.setdefault(top, []):
                out[top].append(t["id"])
    return out


def disk_growth(conn, cfg: dict) -> tuple[list[tuple[int, str, int, dict[str, int]]],
                                          list[tuple[str, list[int], int]]]:
    """([(ticket id, slug, bytes grown, {kind: bytes grown})] of the measured tickets that grew
    at least DISK_GROWTH_MIN_BYTES, most first, at most DISK_GROWTH_TOP; [(tmp folder, ids of
    the tickets in it, bytes)] of the /tmp folders those tickets wrote to that are over
    DISK_TMP_MIN_BYTES, biggest first). A kind is in the dict when it grew that much too."""
    sizes = json.loads(db.meta_get(conn, "disk_sizes") or "{}")
    ctx = _disk_context(conn, cfg)
    tickets = _disk_measured_tickets(conn, ctx)
    grown = []
    for t in tickets:
        parts = _ticket_disk_parts(t, ctx)
        base = sizes.get(str(t["id"]), 0)
        if not isinstance(base, dict):          # measured before the kinds were kept
            base = {"worktree": int(base)} if base else {}
        g = sum(parts.values()) - sum(int(v) for v in base.values())
        if g >= DISK_GROWTH_MIN_BYTES:
            kinds = {k: v - int(base.get(k, 0)) for k, v in parts.items()
                     if v - int(base.get(k, 0)) >= DISK_GROWTH_MIN_BYTES}
            grown.append((t["id"], t["slug"], g, dict(sorted(kinds.items(), key=lambda x: -x[1]))))
    grown.sort(key=lambda x: -x[2])
    tmp = []
    for folder, tids in _tmp_written(tickets).items():
        size = _bytes_used(Path(folder))
        if size > DISK_TMP_MIN_BYTES:
            tmp.append((folder, tids, size))
    tmp.sort(key=lambda x: -x[2])
    return grown[:DISK_GROWTH_TOP], tmp


def disk_critical_message(conn, cfg: dict, free: float, critical: float) -> str:
    lines = [words.say("notify.disk_critical", free=f"{free:.1f}", critical=f"{critical:g}")]
    try:
        grown, tmp = disk_growth(conn, cfg)
    except Exception as e:  # noqa: BLE001
        log(f"error while measuring what grows: {e!r}")
        grown, tmp = [], []
    if grown:
        lines.append(words.say("notify.disk_grew"))
        for tid, slug, g, kinds in grown:
            what = ", ".join(f"{k} +{_gb(v)}" for k, v in kinds.items())
            lines.append(f"• #{tid} {slug}: +{_gb(g)}" + (f" ({what})" if what else ""))
    else:
        lines.append(words.say("notify.disk_none_grew"))
        try:
            report = disk_report(cfg, conn)[:DISK_GROWTH_TOP]
        except Exception as e:  # noqa: BLE001
            log(f"error while measuring the disk report: {e!r}")
            report = []
        for label, size, _hint in report:
            lines.append(f"• {label}: {_gb(size)}")
    if tmp:
        lines.append(words.say("notify.disk_tmp"))
        for folder, tids, size in tmp:
            lines.append(f"• {folder} (" + ", ".join(f"#{i}" for i in tids) + f"): {_gb(size)}")
    lines.append(words.say("notify.disk_room"))
    return "\n".join(lines)


# ---------------------------------------------------------------- what the disk gate frees

def _bytes_used(path: Path) -> int:
    """What a file or folder takes on disk: allocated blocks, so a sparse file like
    Docker.raw counts what it holds, not what it could grow to. Symlinks are not followed."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if not os.path.isdir(path) or os.path.islink(path):
        return st.st_blocks * 512
    try:
        r = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, timeout=300)
        return int(r.stdout.split()[0]) * 1024
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        total = 0
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_blocks * 512
                except OSError:
                    pass
        return total


def _newest_mtime(path: Path) -> float:
    """The latest modification anywhere under `path`: a folder whose top was made long ago
    but whose contents were written an hour ago is an hour old."""
    try:
        newest = os.lstat(path).st_mtime
    except OSError:
        return 0.0
    if path.is_dir() and not path.is_symlink():
        for root, dirs, files in os.walk(path):
            for n in dirs + files:
                try:
                    newest = max(newest, os.lstat(os.path.join(root, n)).st_mtime)
                except OSError:
                    pass
    return newest


def _inside_state(path: Path) -> bool:
    """The one place the disk gate may delete: under the state dir, never the dir itself."""
    try:
        state = config.paths()["state"].resolve()
        p = path.parent.resolve() / path.name
    except OSError:
        return False
    return p != state and state in p.parents


def _remove_owned(conn, path: Path, what: str) -> int:
    """Delete one thing under the state dir and write down what and how much. The bytes freed."""
    if not _inside_state(path):
        log(f"disk cleanup refused {path}: not under {config.paths()['state']}")
        return 0
    size = _bytes_used(path)
    if path.is_dir() and not path.is_symlink():
        _unlink_symlinks_in(path)
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink()
        except OSError:
            pass
    freed = max(size - _bytes_used(path), 0)
    msg = f"disk cleanup: {what} {path.name} deleted, {_gb(freed)} freed"
    log(msg)
    db.event(conn, None, "disk", msg)
    return freed


def _unlink_symlinks_in(path: Path) -> None:
    """Take out the symlinks `_link_worktree` made before a folder goes, as `clean` does,
    so nothing is followed into the main checkout. rmtree does not follow them either;
    this is the belt to its braces."""
    for root, dirs, files in os.walk(path):
        for n in list(dirs) + files:
            p = os.path.join(root, n)
            if os.path.islink(p):
                try:
                    os.unlink(p)
                except OSError:
                    pass
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]


def _ticket_of(conn, name: str):
    """The ticket a `<id>-<anything>` folder name belongs to, or None."""
    m = re.match(r"(\d+)-", name)
    return db.get(conn, int(m.group(1))) if m else None


def _ticket_keeps(t) -> bool:
    """A ticket that is not finished, or has a run alive, keeps everything it has."""
    return t is not None and (t["status"] not in AUTO_CLEAN or ticket_is_live(t))


def _stale_builds(conn, cfg: dict) -> list[Path]:
    """What in builds/ no delivery needs any more:

    - top-level entries every delivery's last successful build has superseded: last written
      before the oldest of those builds. A delivery's own `build_dir` is never one, nor is
      anything of an unfinished ticket, nor anything while no delivery has built successfully;
    - each delivery's `build_cache`: folders inside its `build_dir` that only make the next
      build faster (Xcode derived data). Night watch A42 (17 Oct 2026): builds/ was 1.9 GB and
      the cleanup freed 0.0 GB, because all of it was the Divan delivery's build_dir and 1.7 GB
      of that was its derived data `dd/`. The build itself (`Divan.app`, what an install retry
      installs) is not in the cache and is never deleted.

    Nothing at all while a delivery or an install retry of one is running."""
    builds = config.paths()["builds"]
    ds = deliveries(cfg)
    if not builds.is_dir() or not ds:
        return []
    last_ok, keep, cache = [], set(), []
    for d in ds:
        if d.get("builds") is False:
            continue        # puts nothing into builds/ (the Divan daemon)
        st = _delivery_state(conn, d)
        if st["running"] or (st["install_pending"] or {}).get("running"):
            return []
        ts = st.get("last_ok") or ((st["last"] or {}).get("ts") if (st["last"] or {}).get("ok") else None)
        if ts:
            last_ok.append(float(ts))
        if d.get("build_dir"):
            bd = Path(os.path.expanduser(d["build_dir"])).resolve()
            keep.add(bd)
            for c in d.get("build_cache") or []:
                cp = (bd / c).resolve()
                if bd in cp.parents and cp.is_dir() and not cp.is_symlink():
                    cache.append(cp)
    out = []
    if last_ok:
        cutoff = min(last_ok)
        for p in sorted(builds.iterdir()):
            if p.name.startswith(".") or p.resolve() in keep or any(p.resolve() in k.parents for k in keep):
                continue
            if _ticket_keeps(_ticket_of(conn, p.name)):
                continue
            if _newest_mtime(p) < cutoff:
                out.append(p)
    return out + cache


def _orphan_worktrees(conn) -> list[Path]:
    """Folders under wt/ that `git worktree list` of their repo no longer knows. The repo is
    the ticket's (by the `<id>-` of the name), else the one the folder's `.git` file points
    at; a folder whose repo cannot be told, or cannot be asked, is left alone. So is every
    folder of an unfinished ticket, known or not."""
    wt_dir = config.paths()["worktrees"]
    if not wt_dir.is_dir():
        return []
    known: dict[str, set[Path] | None] = {}
    out = []
    for p in sorted(wt_dir.iterdir()):
        if not p.is_dir() or p.is_symlink():
            continue
        t = _ticket_of(conn, p.name)
        if _ticket_keeps(t):
            continue
        repo = t["repo"] if t is not None else None
        if not repo:
            try:
                gitdir = (p / ".git").read_text().strip()
            except OSError:
                gitdir = ""
            if gitdir.startswith("gitdir:"):
                g = Path(gitdir[len("gitdir:"):].strip())
                if g.parent.name == "worktrees":
                    repo = str(g.parent.parent.parent)
        if not repo:
            continue
        if repo not in known:
            r = subprocess.run(["git", "-C", repo, "worktree", "list", "--porcelain"],
                               capture_output=True, encoding="utf-8", errors="replace")
            known[repo] = None if r.returncode != 0 else {
                Path(line[len("worktree "):]).resolve()
                for line in r.stdout.splitlines() if line.startswith("worktree ")}
        if known[repo] is None:
            continue
        if p.resolve() not in known[repo]:
            out.append(p)
    return out


def disk_cleanup(conn, cfg: dict) -> int:
    """Delete what the queue itself owns and no longer needs, once per disk episode: the
    simulator sweep now rather than on its hourly turn, builds/ superseded by a successful
    delivery and the deliveries' build caches, and wt/ folders git has forgotten. Nothing outside the state dir but the
    queue's own tagged simulators and, with `disk_docker_prune`, Docker's rebuildable
    leftovers is touched; shared caches are disk-cleaner's (#271, #276). The bytes freed."""
    freed = 0
    builds = config.paths()["builds"]
    for p in _stale_builds(conn, cfg):
        what = "build" if p.parent in (builds, builds.resolve()) else f"the {p.parent.name} build's cache"
        freed += _remove_owned(conn, p, what)
    for p in _orphan_worktrees(conn):
        freed += _remove_owned(conn, p, "worktree folder git no longer knows")
    # last: a folder still under wt/ keeps its simulators, so the ones of the folders just
    # removed go in this same sweep
    try:
        freed += _sweep_simulators(conn, cfg, force=True)
    except Exception as e:  # noqa: BLE001
        log(f"error while sweeping simulators: {e!r}")
    try:
        freed += _docker_cleanup(conn, cfg)
    except Exception as e:  # noqa: BLE001
        log(f"error while cleaning Docker: {e!r}")
    msg = f"disk cleanup freed {_gb(freed)} in all"
    log(msg)
    db.event(conn, None, "disk", msg)
    return freed


def _docker_cleanup(conn, cfg: dict) -> int:
    """With `disk_docker_prune`, what Docker can rebuild or pull again: the whole build cache,
    the images under a `disk_docker_pushed` registry prefix that no container uses, and
    dangling images. A running container's image is never removed (`rmi` without -f refuses).
    The owner, 9 Nov 2026: the atlas tickets' builds refilled 24 GB a day after a hand prune.
    The bytes freed, as the volume's free space measures it."""
    if not cfg.get("disk_docker_prune") or not shutil.which("docker"):
        return 0
    _tx_commit(conn)
    before = shutil.disk_usage(config.paths()["state"]).free

    def docker(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=600)

    if docker("info", "--format", "{{.ID}}").returncode != 0:
        _tx_begin(conn)
        db.event(conn, None, "disk", "Docker cleanup skipped: the Docker daemon is not running")
        return 0
    docker("builder", "prune", "-a", "-f")
    prefixes = tuple(p for p in cfg.get("disk_docker_pushed") or [] if p)
    removed = 0
    if prefixes:
        refs = [r for r in docker("images", "--format", "{{.Repository}}:{{.Tag}}").stdout.split()
                if r.startswith(prefixes) and not r.endswith(":<none>")]
        if refs:
            removed = docker("rmi", *refs).stdout.count("Untagged:")
    docker("image", "prune", "-f")
    freed = max(0, shutil.disk_usage(config.paths()["state"]).free - before)
    msg = f"Docker cleanup: build cache pruned, {removed} pushed image(s) removed, {_gb(freed)} freed"
    log(msg)
    _tx_begin(conn)
    db.event(conn, None, "disk", msg)
    return freed


def _cleanable_worktrees(conn) -> list[int]:
    """The ids of the done or cancelled tickets, with no run alive, whose worktree is still
    on disk: what `ustabasi clean N` may take."""
    return [t["id"] for t in db.all_tickets(conn)
            if t["status"] in AUTO_CLEAN and not ticket_is_live(t)
            and t["worktree"] and Path(t["worktree"]).is_dir()]


def _worktree_hint(conn) -> str:
    """The wt/ line's hint: `clean` with the ids it may take, or none at all. Night watch A42
    (25 Oct 2026): the push said "finished/blocked tickets' worktrees: ustabasi clean N" while
    every worktree belonged to a running or queued ticket."""
    ids = _cleanable_worktrees(conn)
    if ids:
        return ("worktrees of finished or cancelled tickets can go: "
                + "; ".join(f"ustabasi clean {i}" for i in ids))
    return "all belong to running, queued or blocked tickets; no worktree to delete"


def disk_report(cfg: dict, conn=None) -> list[tuple[str, int, str]]:
    """(label, bytes, what could be deleted) of each `disk_report` place that exists,
    biggest first. With `conn`, the wt/ place's hint names the tickets `clean` may take."""
    state = str(config.paths()["state"])
    wt_dir = config.paths()["worktrees"]
    out = []
    for item in cfg.get("disk_report") or []:
        path = Path(os.path.expanduser(str(item.get("path") or "").replace("{state}", state)))
        if not str(item.get("path") or "") or not os.path.lexists(path):
            continue
        hint = item.get("hint") or ""
        if conn is not None and (path == wt_dir or path.resolve() == wt_dir.resolve()):
            hint = _worktree_hint(conn)
        out.append((item.get("label") or path.name, _bytes_used(path), hint))
    return sorted(out, key=lambda x: -x[1])


def disk_message(conn, cfg: dict, free: float, limit: float, held: float) -> str:
    hours = held / 3600
    lines = [words.say("notify.disk", hours=f"{hours:.0f}", free=f"{free:.1f}", limit=f"{limit:g}")]
    freed = db.meta_get(conn, "disk_freed")
    if freed is not None:
        lines.append(words.say("notify.disk_freed", size=_gb(int(float(freed)))))
    lines.append(words.say("notify.disk_biggest"))
    for label, size, hint in disk_report(cfg, conn):
        lines.append(f"• {label}: {_gb(size)}" + (f" — {hint}" if hint else ""))
    lines.append(words.say("notify.disk_room"))
    return "\n".join(lines)


def network_gate(conn) -> float | None:
    """Close the queue to new runs during a network outage; None when it is open.

    An outage is opened by a run that died offline (`_network_down`) or a message no path
    could take while the probe failed (`notify._mark_offline`), and stays open until the
    probe succeeds on a later tick — probed only while one is open, so a quiet network costs
    nothing. The tick it closes, every notification that failed during it is sent once more,
    oldest first and carrying the time it was first written. Night watch A7, 10 Oct 2026."""
    since = db.meta_get(conn, "net_down_since")
    if not since:
        return None
    since = float(since)
    if not net.up():
        return since
    db.meta_set(conn, "net_down_since", None)
    pending = db.undelivered_since(conn, since)
    mins = int((db.now() - since) // 60)
    db.event(conn, None, "network", f"network back after {mins} min; resending {len(pending)} notification(s)")
    log(f"network back after {mins} min; resending {len(pending)} notification(s)")
    for row in pending:
        try:
            notify.resend(conn, row)
        except Exception as e:  # noqa: BLE001
            log(f"resending notification {row['id']} failed: {e!r}")
    return None


#: what a ticket filed, answered or moving on leaves in the events
PROGRESS = ("created", "note", "start", "report", "check", "verdict", "requeue", "merge", "done", "ci")


def _at_work(t, cfg: dict) -> bool:
    """Is a session of this ticket printing or computing? A long worker run is no jam."""
    if t["status"] != "running" or t["stage"] == "check" or not t["run_dir"]:
        return False
    try:
        printed = (Path(t["run_dir"]) / "stdout.log").stat().st_mtime
    except OSError:
        printed = 0
    return db.now() - printed < cfg["stale_minutes"] * 60 or _group_busy(t["pid"], cfg)


def _has_an_account(conn, cfg: dict, t) -> bool:
    """Could this queued ticket's next stage get an account now? A check runs no agent and
    needs none; one on the shared accounts has none while the queue is paused; any other has
    the one `pick_account` would give it."""
    if t["stage"] == "check":
        return True
    card = json.loads(t["card"])
    if shared_pause(conn) and on_shared_accounts(cfg, card, t["stage"]):
        return False
    return pick_account(conn, cfg, card, gemini=t["stage"] != "triage",
                        folder=t["worktree"] or t["repo"], role=t["stage"]) is not None


def _check_jam(conn, cfg: dict) -> None:
    """Work is there, nothing holds it, and nothing has moved for `jam_minutes`: wake Hermes,
    once until something moves again. A ticket waiting for a usage window (no account it may
    use is free) is held, not jammed."""
    minutes = float(cfg.get("jam_minutes") or 0)
    stuck = [t for t in db.all_tickets(conn, ("running", "queued"))
             if t["status"] == "running" or (not hold_reason(conn, t) and _has_an_account(conn, cfg, t))]
    if minutes <= 0 or not stuck or any(_at_work(t, cfg) for t in stuck):
        return
    last = conn.execute(f"SELECT MAX(ts) FROM events WHERE kind IN ({','.join('?' * len(PROGRESS))})",
                        PROGRESS).fetchone()[0] or 0
    if db.now() - last < minutes * 60 or float(db.meta_get(conn, "jam_told") or 0) >= last:
        return
    db.meta_set(conn, "jam_told", db.now())
    mins = int((db.now() - last) // 60)
    log(f"nothing has moved for {mins} min with {len(stuck)} ticket(s) to run; waking Hermes")
    notify.send("🧱 ustabasi — " + words.say("notify.jam", minutes=mins, n=len(stuck),
                                            ids=", ".join(f"#{t['id']}" for t in stuck[:8])),
                conn=conn, kind="jam", title="ustabasi", phone=False)


def tick() -> None:
    cfg = config.load()
    config.ensure_dirs()
    p = config.paths()
    lock = open(p["lock"], "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another tick is running; skipping")
        return
    p["heartbeat"].write_text(str(time.time()))
    net.reset()                 # one probe a tick at most, shared by everything below
    with db.tx() as conn:
        _tx_begin(conn)
        db.meta_set(conn, "last_tick", db.now())
        _tx_commit(conn)
        # Warm any signed-in Gemini account's usage cache before per-ticket transactions start,
        # so `account_limits` inside ticket handlers never needs to release `BEGIN IMMEDIATE`.
        for a in gemini_accounts(cfg):
            until = db.meta_get(conn, f"limit_until:{a['name']}")
            if not (until and db.now() < float(until)):
                _gemini_usage_state(cfg, a)
        for snap in db.all_tickets(conn, ("running",)):
            _tx_begin(conn)
            t = db.get(conn, snap["id"])
            if t is None or t["status"] != "running":
                _tx_commit(conn)
                continue
            try:
                _check_running(conn, t, cfg)
            except Exception as e:  # noqa: BLE001
                log(f"#{t['id']} error while checking: {e!r}")
                _tx_begin(conn)
                if db.get(conn, t["id"]) is not None:
                    db.event(conn, t["id"], "error", repr(e))
            _tx_commit(conn)
        # before the worktrees go: a leftover is easiest to tell by a cwd that still exists
        try:
            _tx_begin(conn)
            _sweep_leftovers(conn)
        except Exception as e:  # noqa: BLE001
            log(f"error while sweeping leftover processes: {e!r}")
        _tx_commit(conn)
        try:
            _tx_begin(conn)
            _nag_leftovers(conn, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"error while reporting leftover processes: {e!r}")
        _tx_commit(conn)
        _tx_begin(conn)
        _sweep_worktrees(conn)
        _tx_commit(conn)
        try:
            _tx_begin(conn)
            _sweep_simulators(conn, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"error while sweeping simulators: {e!r}")
        _tx_commit(conn)
        try:
            _tx_begin(conn)
            _one_simulator(conn, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"error while keeping to one booted simulator: {e!r}")
        _tx_commit(conn)
        try:
            _tx_begin(conn)
            _signed_in_elsewhere(conn, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"error while checking sign-ins in Divan: {e!r}")
        _tx_commit(conn)
        for step in (
            lambda: _check_deadlines(conn),
            lambda: _check_reminders(conn, cfg),
            lambda: _check_last_call(conn, cfg),
            lambda: _check_red_digest(conn, cfg),
            lambda: _close_hand_merged(conn),
        ):
            _tx_begin(conn)
            step()
            _tx_commit(conn)
        _retry_merges(conn, cfg)
        _tx_commit(conn)
        for step in (
            lambda: _check_held_checkouts(conn, cfg),
            lambda: _check_deliveries(conn, cfg),
            lambda: _check_ci(conn, cfg),
        ):
            _tx_begin(conn)
            step()
            _tx_commit(conn)
        # every pass, paused or offline: the episode's clock, its cleanup and its one message
        # do not wait for the queue to be able to start something
        try:
            _tx_begin(conn)
            low = disk_gate(conn, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"error in the disk gate: {e!r}")
            low = disk_low(cfg)
        _tx_commit(conn)
        try:
            _tx_begin(conn)
            flat = battery_gate(conn, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"error in the battery gate: {e!r}")
            flat = None
        _tx_commit(conn)
        # before the usage pause: the messages an outage swallowed go out on the first tick
        # the network is back, paused queue or not; and while it is down nothing starts,
        # since every run would only die of it
        _tx_begin(conn)
        offline = network_gate(conn)
        _tx_commit(conn)
        if offline is not None:
            log(f"network down since {notify.when(offline)}; nothing started")
            return
        # A queue pause holds the tickets that run on the shared accounts (`on_shared_accounts`)
        # until a usage window reopens; a ticket pinned to a free account, a role on a Gemini
        # model of its own and a check start as ever.
        _tx_begin(conn)
        paused = shared_pause(conn)
        _tx_commit(conn)
        if paused:
            # a queue pause is the "no account to give triage" case found one step earlier,
            # and a ticket already waiting for triage would otherwise sit on a block nobody
            # has been told about until the usage window reopens
            for snap in db.all_tickets(conn, ("queued",)):
                _tx_begin(conn)
                t = db.get(conn, snap["id"])
                if t is not None and t["status"] == "queued" and t["stage"] == "triage":
                    t_card = json.loads(t["card"])
                    if not (t_card.get("account") and pick_account(
                            conn, cfg, t_card, gemini=False,
                            folder=t["worktree"] or t["repo"], role="triage") is not None):
                        _tx_begin(conn)
                        t = db.get(conn, snap["id"])
                        if t is not None and t["status"] == "queued" and t["stage"] == "triage":
                            _triage_failed(conn, t, "queue paused: no Claude account available")
                _tx_commit(conn)
            log(f"paused until {notify.when(paused)} for the tickets on the shared accounts")
        else:
            _tx_begin(conn)
            if db.meta_get(conn, "paused_until"):
                db.meta_set(conn, "paused_until", None)
            _tx_commit(conn)
        # after the pause, so a paused queue on a full disk still frees its triage tickets;
        # before any start, and only starts: everything above (reaping, merges) runs as usual
        if low is not None:
            queued = len(db.all_tickets(conn, ("queued",)))
            log(f"disk low: {low:.1f} GB free < {cfg['min_free_gb']} GB; nothing started ({queued} queued)")
            return
        if flat is not None:
            queued = len(db.all_tickets(conn, ("queued",)))
            log(f"battery {flat}% <= {cfg['battery_min_percent']}%; nothing started ({queued} queued)")
            return
        running = len(db.all_tickets(conn, ("running",))) + running_local_ci_count(conn, cfg)
        load = load1()              # once a pass: every start below is judged on the same number
        held = [f"#{t['id']} {wait}" for t in db.all_tickets(conn, ("queued",))
                if (wait := landing_marker(conn, t))]   # waiting in the merge stage, slots or not
        for snap in db.all_tickets(conn, ("queued",)):
            if running >= cfg["slots"]:
                break
            _tx_begin(conn)
            t = db.get(conn, snap["id"])
            if t is None or t["status"] != "queued":
                _tx_commit(conn)
                continue
            if t["stage"] == "merge":
                _tx_commit(conn)
                continue            # _retry_merges' business, above
            card = json.loads(t["card"])
            hold = hold_reason(conn, t)
            if not hold and t["stage"] == "check":
                holder = check_lock_wait(conn, cfg, t)
                if holder is not None:
                    _check_lock_waiting(conn, t, holder)
                    hold = f"check waits for #{holder}"
                elif (build := build_lock_wait(cfg, t)) is not None:
                    _check_lock_waiting(conn, t, build, "a heavy build holds the build lock")
                    hold = f"check waits for {build}"
            if not hold and t["stage"] in LOAD_GATED_STAGES:
                hold = load_gate(cfg, running, load)
            if not hold and paused and on_shared_accounts(cfg, json.loads(t["card"]), t["stage"]):
                hold = f"{t['stage']} waits for the shared accounts (paused until {notify.when(paused)})"
            if hold:
                # not a block: skipped, not broken out of, so the tickets behind it still run
                _tx_commit(conn)
                held.append(f"#{t['id']} {hold}")
                continue
            if t["stage"] != "check" and pick_account(conn, cfg, card, gemini=t["stage"] != "triage",
                                                      folder=t["worktree"] or t["repo"], role=t["stage"]) is None:
                _tx_begin(conn)
                t = db.get(conn, snap["id"])
                if t is None or t["status"] != "queued":
                    _tx_commit(conn)
                    continue
                if t["stage"] == "triage":
                    # a blocked ticket waiting behind a queue pause helps nobody: ask the owner now
                    _triage_failed(conn, t, "no Claude account available")
                    _tx_commit(conn)
                    continue
                if gemini_role(cfg, card, t["stage"]):
                    # a role on a Gemini model waits for a Gemini account by itself: the
                    # tickets behind it run on Claude meanwhile, and the queue is not paused
                    _tx_commit(conn)
                    held.append(f"#{t['id']} {t['stage']} waits for a Gemini account")
                    continue
                if _waits_for_its_account(card):
                    # pinned to an account that is limited: that account holds this ticket
                    # and no other, the tickets behind it run on the accounts still free
                    _tx_commit(conn)
                    held.append(f"#{t['id']} waits for account {card.get('account')}")
                    continue
                # nothing free for the tickets on the shared accounts: they wait, from here on
                # in this pass too, and a pinned ticket or an own-model role behind them still starts
                pause_to = _shared_limit_until(conn, cfg)
                _tx_begin(conn)
                if pause_to:
                    db.meta_set(conn, "paused_until", pause_to)
                    paused = pause_to
                _tx_commit(conn)
                log("all shared accounts limited; only pinned tickets and own-model roles start")
                held.append(f"#{t['id']} {t['stage']} waits for the shared accounts")
                continue
            _tx_begin(conn)
            t = db.get(conn, snap["id"])
            if t is None or t["status"] != "queued":
                _tx_commit(conn)
                continue
            try:
                start_stage(conn, t, cfg)
                running += 1
            except Exception as e:  # noqa: BLE001
                log(f"#{t['id']} failed to start {t['stage']}: {e!r}")
                _tx_begin(conn)
                t = db.get(conn, snap["id"])
                if t is not None and t["status"] == "queued":
                    if t["stage"] == "triage":
                        # a triage that cannot even start is not a failed ticket: it is the old path
                        _triage_failed(conn, t, f"could not start triage: {e}")
                    else:
                        _gave_up(conn, t, f"could not start {t['stage']}: {e}")
            _tx_commit(conn)
        _tx_begin(conn)
        running = _start_pending_local_ci(conn, cfg, running=running, load=load, held=held)
        _tx_commit(conn)
        if held:
            # one line a tick, not a note and not an event: a ticket that merely waits its
            # turn must leave the ticket itself untouched
            log("waiting: " + " · ".join(held))
        _tx_begin(conn)
        _check_jam(conn, cfg)
        _tx_commit(conn)
