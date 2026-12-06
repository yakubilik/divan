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
