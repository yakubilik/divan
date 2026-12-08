"""What the board reads about which engine a ticket's runs went through, and
whether the queue will merge it.

The owner compares Gemini with Claude on real tickets: the same ticket runs on
both side by side (`ustabasi add --model gemini-4-neon-xhigh --no-merge`) and
only the better branch is merged, by hand. The board has to tell the two apart
run by run, and say which one will not be merged.
"""
import json
import sqlite3

from divan import ustabasi


def _start(msg, ts=1.0):
    return {"kind": "start", "ts": ts, "msg": msg}


def test_a_step_carries_the_engine_the_queue_wrote():
    steps = ustabasi._steps([
        _start("worker round 1 pid 4 model gemini-4-neon-xhigh account ultra engine gemini", 1),
        _start("check round 1 pid 5 model - account - engine -", 2),
        _start("verifier round 1 pid 6 model claude-sonnet-5-5 account main engine claude", 3),
    ], "running")
    assert [(s["stage"], s.get("engine"), s.get("model"), s.get("account")) for s in steps] == [
        ("worker", "gemini", "gemini-4-neon-xhigh", "ultra"),
        ("check", None, None, None),
        ("verifier", "claude", "claude-sonnet-5-5", "main"),
    ]


def test_a_step_from_a_queue_before_engines_is_read_off_its_model():
    steps = ustabasi._steps([
        _start("worker round 1 pid 4 model claude-opus-5-5 account main", 1),
        _start("worker round 2 pid 5 model gemini-4-neon-high account ultra", 2),
        _start("worker round 3 pid 6 model - account ultra", 3),
        _start("worker round 4 pid 7 model m account b", 4),
    ], "running")
    assert [s.get("engine") for s in steps] == ["claude", "gemini", None, None]
    assert "engine" not in steps[-1]


def _row(card):
    row = {"id": 7, "title": "Fixture", "status": "done", "stage": "verifier", "round": 1,
           "repo": "/fixture", "branch": "ustabasi/7-fixture", "created_at": 1, "updated_at": 2,
           "started_at": 1, "finished_at": 2, "escalation": "", "notes": "[]",
           "card": json.dumps(card), "verdict": None}
    with sqlite3.connect(":memory:") as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT " + ", ".join(f"? AS {k}" for k in row), list(row.values())).fetchone()


def test_a_comparison_run_is_one_the_queue_does_not_merge():
    t = ustabasi._ticket(_row({"goal": "x", "merge": False}), None, [], None, [], git=False)
    assert (t["merges"], t["comparison"]) == (False, True)
    t = ustabasi._ticket(_row({"goal": "x", "allowed": ["no-merge"]}), None, [], None, [], git=False)
    assert (t["merges"], t["comparison"]) == (False, False)
    t = ustabasi._ticket(_row({"goal": "x", "allowed": ["push"]}), None, [], None, [], git=False)
    assert (t["merges"], t["comparison"]) == (True, False)


def test_a_run_says_its_engine_and_model_off_the_command_it_was_started_with(tmp_path):
    gemini = tmp_path / "r1-worker-1"
    gemini.mkdir()
    (gemini / "cmd.json").write_text(json.dumps({
        "argv": ["agy", "-p=", "--model", "gemini-4-neon-xhigh"],
        "env": {"USTABASI_PROVIDER": "gemini", "USTABASI_ACCOUNT": "ultra"}}))
    default = tmp_path / "r1-worker-2"
    default.mkdir()
    (default / "cmd.json").write_text(json.dumps({"argv": ["agy", "-p="], "env": {"USTABASI_PROVIDER": "gemini"}}))
    claude = tmp_path / "r1-verifier-3"
    claude.mkdir()
    (claude / "cmd.json").write_text(json.dumps({"argv": ["claude", "-p", "--model", "claude-sonnet-5-5"],
                                                 "env": {"USTABASI_ACCOUNT": "main"}}))
    assert ustabasi._run_engine(gemini) == ("gemini", "gemini-4-neon-xhigh")
    assert ustabasi._run_engine(default) == ("gemini", None)
    assert ustabasi._run_engine(claude) == ("claude", "claude-sonnet-5-5")
    assert ustabasi._run_engine(tmp_path / "gone") == (None, None)
