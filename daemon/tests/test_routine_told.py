from divan import residents
from divan.db import DB


def test_a_check_run_is_shown_what_earlier_runs_already_reported(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    sched = residents.Scheduler(db.residents, residents.Host(), clock=lambda: 1000.0, settles=False)
    routine = sched.add("agent", "Dummy", "Dummy", "every 10m")
    for i, (text, delivered) in enumerate([("Server is down", 1), ("Kept, not sent", 0), ("Still down", 1)]):
        rid = db.residents.claim(routine, i)
        db.residents.set_run(rid, status="reported", delivered=delivered, result=text)
    told = sched._told(routine)
    assert told == ["Server is down", "Still down"]
    prompt = residents.run_prompt(routine, "normal", 1000.0, told)
    assert "- Server is down\n- Still down" in prompt
    assert "already told" not in residents.run_prompt(routine, "normal", 1000.0, [])


def test_the_owner_hears_of_a_failing_routine_only_when_it_keeps_failing(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    host = residents.Host()
    host.changed, host.deliver = Mock(), AsyncMock()
    sched = residents.Scheduler(db.residents, host, clock=lambda: 1000.0, settles=False)
    routine = sched.add("agent", "Dummy", "Dummy", "every 10m")
    async def fail(times):
        for i in range(times):
            rid = db.residents.claim(routine, len(db.residents.runs(routine["id"])))
            await sched._finish(rid, routine, residents.Outcome(error="it took longer than 45 minutes"))
    asyncio.run(fail(residents.FAIL_TELL - 1))
    host.deliver.assert_not_awaited()
    asyncio.run(fail(1))
    host.deliver.assert_awaited_once()


def _failing(tmp_path, schedule, now=1000.0):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    host = residents.Host()
    host.changed, host.deliver = Mock(), AsyncMock()
    sched = residents.Scheduler(db.residents, host, clock=lambda: now, settles=False)
    routine = sched.add("agent", "Dummy", "Dummy", schedule)

    def run(ok=False):
        rid = db.residents.claim(routine, len(db.residents.runs(routine["id"])))
        outcome = residents.Outcome(text="Done.") if ok else residents.Outcome(error="it took longer than 45 minutes")
        asyncio.run(sched._finish(rid, routine, outcome))
    return host, run


def test_a_daily_routine_tells_its_owner_at_the_second_failure_in_a_row(tmp_path):
    host, run = _failing(tmp_path, "daily 09:00")
    run()
    host.deliver.assert_not_awaited()
    run()
    host.deliver.assert_awaited_once()
    assert host.deliver.await_args.args[4] == "failed"
    assert "failed 2 times in a row" in host.deliver.await_args.args[3]


def test_a_routine_every_30_minutes_still_tells_at_the_third_failure(tmp_path):
    host, run = _failing(tmp_path, "every 30m")
    run()
    run()
    host.deliver.assert_not_awaited()
    run()
    host.deliver.assert_awaited_once()


def test_a_one_off_routine_failing_once_says_nothing_as_before(tmp_path):
    import time
    at = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 86400))
    host, run = _failing(tmp_path, f"at {at}", now=time.time())
    run()
    host.deliver.assert_not_awaited()


def test_a_daily_routine_whose_streak_was_broken_by_a_success_says_nothing(tmp_path):
    host, run = _failing(tmp_path, "daily 09:00")
    run()
    run(ok=True)
    run()
    assert [c.args[4] for c in host.deliver.await_args_list] == ["reported"]
