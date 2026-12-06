#!/usr/bin/env python3
"""No async def in the daemon waits on a subprocess or a sleep itself.

    python3 scripts/test_async_blocking.py

Everything the daemon does for every client happens on one event loop, and the
phone buries a socket after ten seconds without a pong (app/src/ws.ts). A
`subprocess.run` called from an `async def` holds that loop for as long as the
command takes; `divan/looplag.py` caught it doing so for seconds at a time. The
work belongs in a thread (`asyncio.to_thread(subprocess.run, ...)`) or in
`asyncio.create_subprocess_exec`, and a pause in `asyncio.sleep`.

So every tracked `.py` file under `daemon/divan/` is parsed, and the body of
each `async def` is read for a direct call to one of BLOCKING, under any name
the file imported it as (`import subprocess as sp`, `from time import sleep`).
A function defined inside the body is not part of it: it runs where it is
called, and passing it to a thread is the fix. A call reached through a sync
helper is not seen here; this catches the direct case, which is the one that
keeps coming back.

A call that has to stay goes in ALLOWED with the reason, and an entry that no
longer matches anything fails too, so the list cannot rot. Before reading the
tree the check runs on planted sources, so a check that has stopped seeing
anything fails instead of passing.
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCOPE = "daemon/divan/"

BLOCKING = {
    ("subprocess", "run"), ("subprocess", "check_output"), ("subprocess", "check_call"),
    ("subprocess", "call"), ("os", "system"), ("time", "sleep"),
}

# (path, the async def's qualified name, the call) -> why it may block the loop.
# Every entry needs a reason a reviewer would accept; there are none today.
ALLOWED: dict[tuple[str, str, str], str] = {}

NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def aliases(tree: ast.AST) -> dict[str, tuple[str, str | None]]:
    """Local name -> (module, attribute) for the modules and names in BLOCKING,
    wherever in the file they were imported."""
    modules = {m for m, _ in BLOCKING}
    found: dict[str, tuple[str, str | None]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in modules:
                    found[a.asname or a.name] = (a.name, None)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in modules:
            for a in node.names:
                if (node.module, a.name) in BLOCKING:
                    found[a.asname or a.name] = (node.module, a.name)
    return found


def blocking_name(call: ast.Call, names: dict[str, tuple[str, str | None]]) -> str | None:
    f = call.func
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
        module = names.get(f.value.id, (f.value.id, None))
        if module[1] is None and (module[0], f.attr) in BLOCKING:
            return f"{module[0]}.{f.attr}"
    if isinstance(f, ast.Name) and f.id in names and names[f.id][1] is not None:
        return ".".join(names[f.id])            # type: ignore[arg-type]
    return None


def hits(source: str, path: str) -> list[tuple[str, int, str, str]]:
    """(path, line, async def, call) for each blocking call in an async body."""
    tree = ast.parse(source, path)
    names = aliases(tree)
    out = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = prefix + child.name
                if isinstance(child, ast.AsyncFunctionDef):
                    body = list(child.body)
                    while body:
                        n = body.pop()
                        if isinstance(n, NESTED):
                            continue
                        if isinstance(n, ast.Call) and (what := blocking_name(n, names)):
                            out.append((path, n.lineno, qual, what))
                        body.extend(ast.iter_child_nodes(n))
                visit(child, qual + ".")
            else:
                visit(child, prefix)
    visit(tree, "")
    return sorted(out)


# Planted sources: each must give exactly the hits listed.
PLANTED = [
    ("import subprocess\nasync def f():\n    subprocess.run(['true'])\n", [("f", "subprocess.run")]),
    ("import subprocess as sp\nclass C:\n    async def m(self):\n        return sp.check_output(['true'])\n",
     [("C.m", "subprocess.check_output")]),
    ("from time import sleep as nap\nasync def f():\n    if 1:\n        nap(1)\n", [("f", "time.sleep")]),
    ("import os, time\nasync def f():\n    os.system('true'); time.sleep(1)\n",
     [("f", "os.system"), ("f", "time.sleep")]),
    ("import subprocess\nasync def f():\n    subprocess.call(['true']); subprocess.check_call(['true'])\n",
     [("f", "subprocess.call"), ("f", "subprocess.check_call")]),
    # Not on the loop: a sync def, a thread, a nested def, a lambda, asyncio's own.
    ("import subprocess, time\ndef f():\n    subprocess.run(['true'])\n", []),
    ("import asyncio, subprocess\nasync def f():\n    await asyncio.to_thread(subprocess.run, ['true'])\n", []),
    ("import time\nasync def f():\n    def g():\n        time.sleep(1)\n    g2 = lambda: time.sleep(1)\n", []),
    ("import asyncio\nasync def f():\n    await asyncio.sleep(1)\n", []),
]


def self_test() -> list[str]:
    failed = []
    for n, (source, want) in enumerate(PLANTED):
        got = [(fn, what) for _, _, fn, what in hits(source, f"<planted {n}>")]
        if sorted(got) != sorted(want):
            failed.append(f"planted source {n}: expected {want}, found {got}")
    return failed


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", SCOPE], cwd=ROOT,
                         capture_output=True, check=True).stdout
    return [p for p in out.decode().split("\0") if p.endswith(".py")]


def main() -> int:
    problems = self_test()
    found, used = [], set()
    paths = tracked()
    for path in paths:
        try:
            source = (ROOT / path).read_text(encoding="utf-8")
        except OSError:
            continue                       # deleted but not yet committed
        for _, line, fn, what in hits(source, path):
            key = (path, fn, what)
            if key in ALLOWED:
                used.add(key)
                continue
            found.append(f"{path}:{line}: async {fn} calls {what}; run it in a thread "
                         f"or with asyncio.create_subprocess_exec")
    problems += found
    problems += [f"{p}: {fn} {what} is on the allowlist but no longer found"
                 for (p, fn, what) in sorted(set(ALLOWED) - used)]
    for line in problems:
        print(f"  x   {line}")
    print(f"\n{len(problems)} problem(s)" if problems
          else f"  ok  {len(paths)} files, no async def blocks the event loop on a call in BLOCKING")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
