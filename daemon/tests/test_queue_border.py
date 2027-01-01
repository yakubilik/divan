"""The border with the ticket queue, crossed with the queue's own code on the far side.

The queue (ustabasi/, a program of its own) writes events, run folders and their logs; this
daemon reads them back by their words and names (`divan.ustabasi`). Each side's suite has
its own hand-typed rows, so here the rows are written by the queue itself: its database from
its own `db.connect()`, a check that waits for the build lock and then gets it, a check run
started by its `_spawn` and finished by its `handle_finished`, and a worker run folder from
its `new_run_dir`. What the wall, the ticket page and the usage figures read out of that is
what the queue did, not what its sentences happen to contain.

And the daemon's side of the CLI: every command that changes a ticket waits for the queue's
pass, so it is given that long.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from divan import ustabasi as u

QUEUE = Path(__file__).resolve().parents[2] / "ustabasi"

#: Run in a process of its own with the queue's package on the path, the way the queue runs.
WRITER = textwrap.dedent("""
    import json, sys, time
    from pathlib import Path
    from ustabasi import config, db, supervisor

    repo = sys.argv[1]
    card = {"goal": "g", "done_criteria": ["it works"], "verify_cmd": "true"}
    with db.tx() as conn:
        tid = db.add_ticket(conn, title="Border", repo=repo, card=card)
        db.update(conn, tid, status="queued", stage="check", worktree=repo)
        t = db.get(conn, tid)
        runs = config.paths()["runs"] / f"{tid}-{t['slug']}"
        worker = supervisor.new_run_dir(runs, 1, "worker")
        (worker / "stdout.log").write_text("".join(json.dumps(l) + "\\n" for l in (
            {"type": "system", "subtype": "init", "session_id": "s1", "apiKeySource": "none"},
            {"type": "result", "session_id": "s1", "uuid": "u1", "total_cost_usd": 0.5,
             "modelUsage": {"opus": {"inputTokens": 10, "outputTokens": 20,
                                     "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}}})))
        (worker / "exit.code").write_text("0")
        time.sleep(1.1)                  # the check's run folder is named a second later
        supervisor._check_lock_waiting(conn, t, "a build (pid 123)", "the build lock is taken")
        supervisor._check_lock_taken(conn, t)
        supervisor._spawn(conn, t, "check", ["/bin/sh", "-c", "echo fine"], repo)
    with db.tx() as conn:
        run_dir = Path(db.get(conn, tid)["run_dir"])
    for _ in range(300):
        if (run_dir / "exit.code").exists():
            break
        time.sleep(0.1)
    with db.tx() as conn:
        supervisor.handle_finished(conn, db.get(conn, tid), config.load())
    print(tid)
""")


@pytest.fixture
def queue(tmp_path, monkeypatch):
    state = tmp_path / "state"
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"nudge": False, "notify_cmd": [], "divan_push_cmd": [], "divan_db": "",
                               "claude_accounts": [{"name": "a", "dir": str(tmp_path / "acct")}]}))
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "PYTHONPATH": str(QUEUE), "USTABASI_STATE_DIR": str(state),
           "USTABASI_CONFIG": str(cfg), "DIVAN_LANG_DIR": str(tmp_path / "lang"),
           "USTABASI_FAKE_NET": "up", "USTABASI_FAKE_FREE_GB": "100", "USTABASI_FAKE_LOAD": "0",
           "USTABASI_FAKE_BATTERY": "ac"}
    env.pop("USTABASI_ROLE", None)
    r = subprocess.run([sys.executable, "-c", WRITER, str(repo)], cwd=str(tmp_path), env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    monkeypatch.setattr(u, "STATE_DIR", state)
    monkeypatch.setattr(u, "DB_PATH", state / "ustabasi.db")
    monkeypatch.setattr(u, "HEARTBEAT", state / "supervisor.heartbeat")
    return int(r.stdout.split()[-1])


def test_what_the_queue_writes_is_read_back_as_what_it_did(queue):
    snap = u.snapshot(git=False)
    ticket = next(t for t in snap["tickets"] if t["id"] == queue)
    # the check waited for a lock and got it, then ran once and passed: one step, not three
    steps = [(s["stage"], s["round"], s.get("outcome")) for s in ticket["steps"]]
    assert steps == [("check", 1, "ok")], ticket["steps"]
    assert "ended_at" in ticket["steps"][0] and ticket["steps"][0].get("pid")
    assert u.ticket_steps(queue) == ticket["steps"]
    # on to the verifier, as the queue's own handling of the passed check put it
    assert (ticket["status"], ticket["stage"]) == ("queued", "verifier")
    usage = u.telemetry(queue)
    assert [(r["stage"], r["model"]) for r in usage["runs"]] == [("worker", True), ("check", False)]
    assert usage["tokens"]["output"] == 20 and usage["cost_usd"] == 0.5
    assert usage["unreported"] == 0


def test_every_command_that_changes_a_ticket_is_given_the_time_a_pass_takes(tmp_path, monkeypatch):
    """The queue's CLI waits for a running pass before it touches a ticket; a CLI stopped
    while it waits is a cancel or an answer that did not happen."""
    cli = tmp_path / "ustabasi"
    cli.write_text("#!/bin/sh\nsleep 0.6\necho \"#$2 done\"\n")
    cli.chmod(0o755)
    monkeypatch.setattr(u, "CLI", cli)
    monkeypatch.setattr(u, "CLI_TIMEOUT", 0.2)

    async def main():
        for call in (u.note(7, "use the second"), u.cancel(7), u.restart(7), u.delete(7),
                     u.edit(7, title="t"), u.prioritise(7), u.hold(7), u.release(7)):
            assert (await call)["message"] == "#7 done"

    asyncio.run(main())
