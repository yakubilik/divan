"""The call's answering model, as a process: one turn at a time, each turn's
own answer, and nothing left running.

`claude` is played by a script that speaks the same stream-json and does what
the words of a turn ask: answers, answers late, never answers, runs into the
plan's limit, or falls over.
"""
from __future__ import annotations

import asyncio
import os
import signal
import stat
import sys
import time
from pathlib import Path

import pytest

from divan import tools
from divan.talk import talker as talker_mod
from divan.talk.talker import Talker

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the talker runs on unix sockets' platforms only")

FAKE = '''#!{python}
import json, os, sys
open({pids!r}, "a").write(str(os.getpid()) + "\\n")
late = None
def out(m):
    sys.stdout.write(json.dumps(m) + "\\n"); sys.stdout.flush()
def answer(text):
    for part in (text[:6], text[6:]):
        out({{"type": "stream_event", "event": {{"type": "content_block_delta",
             "delta": {{"type": "text_delta", "text": part}}}}}})
    out({{"type": "result", "subtype": "success", "is_error": False, "result": text}})
for line in sys.stdin:
    m = json.loads(line)
    if m.get("type") == "control_request":
        if late:      # what a slow model finally writes: it must not answer the next turn
            answer(late)
            late = None
        continue
    said = m["message"]["content"]
    if "crash" in said:
        sys.exit(3)
    elif "hang up" in said:
        # gone, but its exit is heard of late: its output ends now, the process only later
        sys.stdout.flush(); os.close(1)
        import time; time.sleep(20); sys.exit(3)
    elif "goodbye" in said:
        # its output ends now, and the process a moment later, by itself
        sys.stdout.flush(); os.close(1)
        import time; time.sleep(1.0); os._exit(3)
    elif "flood" in said:
        # a line past the talker's stream limit: not heard any more, it goes on running
        sys.stdout.write("x" * (5 << 20) + "\\n"); sys.stdout.flush()
    elif "stuck" in said:
        pass          # never answers, and does not stop when asked
    elif "slow" in said:
        late = "DO send c1 | the sentence before"
    elif "sleepy" in said:
        import time; time.sleep(1.0); answer("SAY awake")
    elif "limit" in said:
        out({{"type": "rate_limit_event", "uuid": "u1", "session_id": "s1", "rate_limit_info": {{
             "status": "rejected", "rateLimitType": "five_hour", "resetsAt": 1, "utilization": 1.0}}}})
        out({{"type": "result", "subtype": "success", "is_error": True,
             "result": "Claude AI usage limit reached, resets at 9pm"}})
    else:
        answer("SAY you said " + said)
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    pids = tmp_path / "pids"
    cli = tmp_path / "claude"
    cli.write_text(FAKE.format(python=sys.executable, pids=str(pids)))
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(tools, "find_cli", lambda name: str(cli))
    # A turn that is meant to stall is given up on in TIMEOUT_S; a turn that is
    # meant to be answered waits ANSWER_S, because a fake that has just been
    # started can take longer than TIMEOUT_S to answer on a busy computer
    # (the full check runs every suite side by side).
    monkeypatch.setattr(talker_mod, "TIMEOUT_S", 0.5)
    monkeypatch.setattr(talker_mod, "DRAIN_S", 0.5)
    # Longer than any of these tests: the restart window is passed by `later`,
    # not by the clock, so a slow start cannot run out the window by itself.
    monkeypatch.setattr(talker_mod, "RESTART_EVERY_S", 60.0)
    return pids


ANSWER_S = 15


def later(t: Talker) -> None:
    """As if RESTART_EVERY_S had gone by since the talker last started again."""
    t.restarted_at -= talker_mod.RESTART_EVERY_S


def running(pids: Path) -> list[int]:
    alive = []
    for pid in map(int, pids.read_text().split() if pids.exists() else []):
        try:
            os.kill(pid, 0)
            alive.append(pid)
        except OSError:
            pass
    return alive


def test_a_turn_gets_its_own_answer_and_a_late_one_is_not_the_next_turns(fake):
    async def go():
        t = Talker("rules", dict(os.environ))
        await t.start()
        seen: list[str] = []
        # The first turn also waits for the process to start, as the call's
        # warm-up question does (WARM_S): on a busy computer starting Python
        # alone can take longer than the turn's TIMEOUT_S.
        line, first = await t.ask("hello", seen.append, timeout=talker_mod.WARM_S)
        assert line == "SAY you said hello" and first is not None and seen[-1] == line
        # a stalled answer is given up on, in a call's time, and interrupted
        t0 = time.monotonic()
        assert await t.ask("slow") == (None, None) and t.error == "timeout"
        assert time.monotonic() - t0 < 2
        # what it wrote once interrupted belonged to that turn, not to this one
        assert (await t.ask("next", timeout=ANSWER_S))[0] == "SAY you said next"
        # a turn nobody wants any more by the time it comes is not asked
        assert await t.ask(lambda: None) == (None, None) and t.error == "unwanted"
        assert (await t.ask("after", timeout=ANSWER_S))[0] == "SAY you said after"
        # the plan's limit is said as such, and its report handed on
        reports = []
        t.on_limits = reports.append
        assert (await t.ask("limit", timeout=ANSWER_S))[0] is None and t.error == "limit"
        assert reports[0]["status"] == "rejected" and reports[0]["window"] == "five_hour"
        await t.close()
    asyncio.run(go())


def test_a_model_that_does_not_stop_is_stopped_and_one_that_died_is_started_again(fake):
    """Started again when it died, by the turn that finds it so, with the
    turn lock held: two turns that find it dead start one process between
    them, and it gets their words in order. Not more often than once in
    RESTART_EVERY_S: one that dies on every start is not started all call."""
    async def go():
        t = Talker("rules", dict(os.environ))
        await t.start()
        assert t.generation == 1
        assert (await t.ask("stuck"))[0] is None and t.error == "timeout"
        assert not t.alive() and not running(fake), "nothing it says later can answer anything"
        made: list[int] = []
        assert (await t.ask(lambda: made.append(t.generation) or "hello", timeout=ANSWER_S))[0] == "SAY you said hello"
        assert made == [2], "the text is made after the start, for the new process"
        assert (await t.ask("crash", timeout=ANSWER_S))[0] is None and t.error == "exited"
        assert (await t.ask("hello"))[0] is None and t.error == "exited", "not again at once"
        later(t)
        assert (await t.ask("crash", timeout=ANSWER_S))[0] is None
        later(t)
        both = await asyncio.gather(t.ask("one", timeout=ANSWER_S), t.ask("two", timeout=ANSWER_S))
        assert [a for a, _ in both] == ["SAY you said one", "SAY you said two"] and t.generation == 4
        assert len(running(fake)) == 1
        # the first question waits for a cold start: it has an allowance of its own
        assert (await t.ask("sleepy"))[0] is None and t.error == "timeout"
        later(t)
        assert (await t.ask("sleepy", timeout=ANSWER_S))[0] == "SAY awake"
        await t.close()
    asyncio.run(go())


def test_a_model_whose_output_has_ended_is_gone_before_its_exit_is_heard_of(fake):
    """Its output ended, so its turn is over (exited), and so is the process,
    even while its exit is still on the way: Python 3.11 hears of an exit
    from a thread, some loop turns after the output ends, and a turn that
    came meanwhile took it for alive, wrote to nobody and waited out its
    whole time (GitHub's Linux runs). The fake that hangs up ends its output
    at once and its process only seconds later, so that window is always open."""
    async def go():
        t = Talker("rules", dict(os.environ))
        await t.start()
        assert (await t.ask("hang up", timeout=ANSWER_S))[0] is None and t.error == "exited"
        assert not t.alive()
        # two turns at once: the first starts it again, and both are answered
        both = await asyncio.gather(t.ask("one", timeout=ANSWER_S), t.ask("two", timeout=ANSWER_S))
        assert [a for a, _ in both] == ["SAY you said one", "SAY you said two"] and t.generation == 2
        assert len(running(fake)) == 1, "the one that hung up was stopped when it was started again"
        # within RESTART_EVERY_S: refused at once, not written to and waited out
        assert (await t.ask("hang up", timeout=ANSWER_S))[0] is None and t.error == "exited"
        assert (await t.ask("hello"))[0] is None and t.error == "exited", "not again at once"
        await t.close()
        assert not running(fake)
    asyncio.run(go())


def test_a_model_that_is_not_heard_any_more_is_stopped_and_started_again(fake):
    """A line past the stream's limit ends the reading while the process goes
    on running. Nothing it says is heard any more, so as far as the call goes
    it is gone (`alive`): the next turn stops it and starts it again, and is
    answered, where it used to be written to nobody and waited out."""
    async def go():
        t = Talker("rules", dict(os.environ))
        await t.start()
        deaf = t.proc
        assert (await t.ask("flood", timeout=ANSWER_S))[0] is None and t.error == "exited"
        assert deaf.returncode is None and not t.alive()
        assert (await t.ask("hello", timeout=ANSWER_S))[0] == "SAY you said hello" and t.generation == 2
        await asyncio.wait_for(deaf.wait(), ANSWER_S)
        assert len(running(fake)) == 1, "the one not heard any more was stopped"
        await t.close()
        assert not running(fake)
    asyncio.run(go())


def test_a_model_is_given_time_to_exit_only_when_its_output_has_ended(fake, monkeypatch):
    """A process is given EXIT_S to exit by itself only when its output has
    ended and it is still there. Here EXIT_S is longer than the test may take
    (each turn is bounded below): a turn that waited it out would fail, so the
    others show that no such wait is added for them."""
    monkeypatch.setattr(talker_mod, "EXIT_S", 3600.0)
    bound = 4 * ANSWER_S

    async def go():
        t = Talker("rules", dict(os.environ))
        await t.start()
        # its output has ended and its exit is a moment away: let go, not signalled
        leaving = t.proc
        assert (await t.ask("goodbye", timeout=ANSWER_S))[0] is None and t.error == "exited"
        assert (await asyncio.wait_for(t.ask("one", timeout=ANSWER_S), bound))[0] == "SAY you said one"
        assert leaving.returncode == 3, "it exited by itself"
        # its output still open and no answer coming: stopped at once
        stuck = t.proc
        assert (await asyncio.wait_for(t.ask("stuck"), bound))[0] is None and t.error == "timeout"
        await asyncio.wait_for(stuck.wait(), ANSWER_S)
        assert stuck.returncode in (-signal.SIGTERM, -signal.SIGKILL), "stopped, not waited for"
        # its exit code known already: started again with nothing to wait for
        later(t)
        assert (await asyncio.wait_for(t.ask("two", timeout=ANSWER_S), bound))[0] == "SAY you said two"
        crashed = t.proc
        assert (await t.ask("crash", timeout=ANSWER_S))[0] is None and t.error == "exited"
        await asyncio.wait_for(crashed.wait(), ANSWER_S)
        later(t)
        assert (await asyncio.wait_for(t.ask("three", timeout=ANSWER_S), bound))[0] == "SAY you said three"
        assert t.generation == 4 and len(running(fake)) == 1
        await t.close()
        assert not running(fake)
    asyncio.run(go())


def test_nothing_is_left_running(fake, monkeypatch):
    async def go():
        t = Talker("rules", dict(os.environ))
        await t.start()
        folder = t.dir
        await t.close()
        assert not running(fake) and not os.path.exists(folder)
        # closed while it was still starting: the process is stopped as it comes up
        t = Talker("rules", dict(os.environ))
        starting = asyncio.ensure_future(t.start())
        await asyncio.sleep(0)
        await t.close()
        await starting
        await asyncio.sleep(0.2)
        assert t.proc is None and not running(fake)
        # no claude on the computer: the call is told so
        monkeypatch.setattr(tools, "find_cli", lambda name: None)
        with pytest.raises(RuntimeError, match="Claude Code"):
            await Talker("rules", {}).start()
    asyncio.run(go())
