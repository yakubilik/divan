"""Ustabasi's guard for Gemini (Antigravity) runs: a PreToolUse hook in the account's agy hooks
(supervisor._install_gemini_guard). Before a call that runs or changes something it runs the
computer's Claude Code PreToolUse hooks, the main-checkout guard among them, on the call as
Claude Code would hand it to them, as a Claude worker's own run does.

agy lets a call pass when its hook fails, times out or prints something it cannot read, so this
answers on stdout and exits 0 whatever happens, and anything that goes wrong is a refusal:

  {"decision": "deny", "reason": ...}  a hook refused, or could not say
  {"decision": "allow"}                the worker's call, which its run approves anyway
  {"decision": "ask"}                  not one of Ustabasi's runs: a Divan chat on the same
                                       account, which runs these hooks itself when agy asks it

A verifier only reads, so whatever it would run or change is refused here as well.

Standard library only, run with `python -I`: it is started by agy, with the account's folder as
HOME, so the computer's own HOME is handed in (`--home`) for the hooks it runs.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

#: The whole judgement stays inside this, below the time agy gives the hook
#: (supervisor.GEMINI_GUARD_TIMEOUT_S), so it is this that answers, never agy's timeout.
DEADLINE_S = 240
HOOK_TIMEOUT_S = 60
COMMAND_KEYS = ("CommandLine", "command", "cmd")
INPUT_KEYS = ("Input", "Code", "Script", "Javascript", "input", "code")
DIR_KEYS = ("Cwd", "cwd", "dir_path", "directory")
PATH_KEYS = ("TargetFile", "AbsolutePath", "Path", "FilePath", "File", "NotebookPath", "SourcePath",
             "DestinationPath", "Source", "Destination", "file_path", "path", "target_file")
COMMAND_TOOLS = {"run_command", "send_command_input", "run_workflow", "notebook_execution",
                 "execute_browser_javascript"}
FILE_TOOLS = {"write_to_file", "write_file", "edit_file", "replace_file_content", "multi_replace_file_content",
              "sed_file", "notebook_edit"}
#: A command that names an agy account's own folder: a hook written there would answer for
#: every later session on the account, Divan's chats included.
AGY_DIR_RE = re.compile(r"\.gemini\b|antigravity-cli|accounts/gemini-")
WRITE_TOOLS = {"write_to_file", "write_file"}


def _first(raw: dict, keys: tuple) -> str | None:
    return next((str(raw[k]) for k in keys if isinstance(raw.get(k), str) and raw[k]), None)


def _local(path: str, cwd: str) -> str:
    if path.startswith("file://"):
        path = unquote(urlparse(path).path)
    return str((Path(cwd) / Path(path).expanduser()).resolve())


def claude_calls(call: dict, cwd: str) -> list[tuple[str, dict, str]] | None:
    """(tool, input, folder) for each thing agy's call does, as Claude Code names it; None when
    what it acts on cannot be read from it."""
    name, raw = str(call.get("name") or ""), call.get("args")
    raw = raw if isinstance(raw, dict) else {}
    if name in COMMAND_TOOLS:
        command = _first(raw, COMMAND_KEYS) or _first(raw, INPUT_KEYS) or json.dumps(raw, ensure_ascii=False)
        return [("Bash", {"command": command}, _local(_first(raw, DIR_KEYS) or ".", cwd))]
    if name in FILE_TOOLS:
        paths = [_local(raw[k], cwd) for k in PATH_KEYS if isinstance(raw.get(k), str) and raw[k].strip()]
        tool = "Write" if name in WRITE_TOOLS else "Edit"
        return [(tool, {"file_path": p}, cwd) for p in dict.fromkeys(paths)] or None
    return [(name or "Tool", raw, cwd)]


def pre_tool_hooks(claude_dir: Path) -> list:
    groups: list = []
    for name in ("settings.json", "settings.local.json"):
        path = claude_dir / name
        if path.exists():
            found = (json.loads(path.read_text(encoding="utf-8")).get("hooks") or {}).get("PreToolUse") or []
            groups += found if isinstance(found, list) else []
    return groups


def refusal(tool: str, tool_input: dict, at: str, project: str, groups: list, home: str,
            deadline: float) -> str | None:
    """Why the hooks refuse this, or None. Exit 2, an answer that blocks or denies, a hook that
    fails or does not answer in time: each is a refusal."""
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool,
                          "tool_input": tool_input, "cwd": at}).encode()
    env = {**os.environ, "HOME": home, "CLAUDE_PROJECT_DIR": project}
    for group in groups:
        matcher = str(group.get("matcher") or "*") if isinstance(group, dict) else ""
        try:
            hit = matcher == "*" or re.fullmatch(matcher, tool)
        except re.error:
            hit = False
        for hook in (group.get("hooks") or []) if hit else []:
            if not isinstance(hook, dict) or hook.get("type") != "command" or not hook.get("command"):
                continue
            left = deadline - time.monotonic()
            if left <= 0:
                return "the hooks did not all answer in time"
            try:
                r = subprocess.run(str(hook["command"]), shell=True, cwd=project, env=env, input=payload,
                                   capture_output=True, timeout=min(float(hook.get("timeout") or HOOK_TIMEOUT_S), left))
            except subprocess.TimeoutExpired:
                return f"a hook did not answer in time: {hook['command']}"
            said = r.stderr.decode("utf-8", "replace").strip()
            if r.returncode == 2:
                return said or "refused by a hook"
            if r.returncode != 0:
                return said[-500:] or f"a hook failed (exit {r.returncode})"
            try:
                answer = json.loads(r.stdout or b"{}")
            except ValueError:
                answer = {}
            spec = answer.get("hookSpecificOutput") if isinstance(answer, dict) else None
            spec = spec if isinstance(spec, dict) else {}
            if isinstance(answer, dict) and (answer.get("decision") == "block"
                                             or spec.get("permissionDecision") == "deny"):
                return str(answer.get("reason") or spec.get("permissionDecisionReason") or "refused by a hook")
    return None


def decide(payload: dict, role: str, claude_dir: Path, home: str) -> dict:
    if not role:
        return {"decision": "ask"}
    if role != "worker":
        return {"decision": "deny", "reason": "this run only reads"}
    cwd = str(payload.get("cwd") or os.getcwd())
    calls = claude_calls(payload.get("toolCall") or {}, cwd)
    if calls is None:
        return {"decision": "deny", "reason": "no file or folder this call acts on could be read from it"}
    # agy runs with the account's folder as HOME: its own agy folder is not the worker's to change
    agy_dir = str(Path(os.environ.get("HOME") or "/nonexistent").resolve() / ".gemini")
    for tool, tool_input, at in calls:
        if tool == "Bash" and (AGY_DIR_RE.search(tool_input["command"]) or agy_dir in tool_input["command"]):
            return {"decision": "deny", "reason": "the account's own agy folder is not the run's to touch"}
        if tool in ("Write", "Edit") and (tool_input["file_path"] + "/").startswith(agy_dir + "/"):
            return {"decision": "deny", "reason": "the account's own agy folder is not the run's to change"}
    groups, deadline = pre_tool_hooks(claude_dir), time.monotonic() + DEADLINE_S
    for tool, tool_input, at in calls:
        why = refusal(tool, tool_input, at, cwd, groups, home, deadline)
        if why:
            return {"decision": "deny", "reason": why}
    return {"decision": "allow"}


def main() -> None:
    try:
        ap = argparse.ArgumentParser()
        ap.add_argument("--claude-dir", required=True)
        ap.add_argument("--home", required=True)
        a = ap.parse_args()
        payload = json.loads(sys.stdin.read() or "{}")
        answer = decide(payload, os.environ.get("USTABASI_ROLE", ""), Path(a.claude_dir), a.home)
    except BaseException as e:  # noqa: BLE001  anything at all is a refusal, never a pass
        answer = {"decision": "deny", "reason": f"Ustabasi's guard failed: {e!r}"[:500]}
    sys.stdout.write(json.dumps(answer) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
