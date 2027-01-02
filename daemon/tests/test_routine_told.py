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


def test_a_one_off_routine_that_fails_is_told_at_once_and_tried_again(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    host = residents.Host()
    host.changed, host.deliver = Mock(), AsyncMock()
    outcomes = iter([residents.Outcome(error="the sign-in expired"), residents.Outcome(error="still expired"),
                     residents.Outcome(error="expired again")])

    async def start(res, routine, prompt, opened):
        opened(f"chat-{len(db.residents.runs(routine['id']))}")
        return "chat"

    async def wait(chat_id, timeout):
        return next(outcomes)
    host.start, host.wait = start, wait
    now = [1_700_000_000.0]
    sched = residents.Scheduler(db.residents, host, clock=lambda: now[0], settles=False)
    import time
    at = time.strftime("%Y-%m-%d %H:%M", time.localtime(now[0] + 3600))
    routine = sched.add("agent", "Renew", "Renew the certificate.", f"at {at}", kind="task")

    async def fire():
        now[0] = float(db.residents.routine(routine["id"])["next_run_at"]) + 1
        assert sched.tick(), "the routine is due"
        for task in list(sched.tasks.values()):
            await task

    asyncio.run(fire())
    # Told of its only run at once, with when it comes back, and armed for then.
    host.deliver.assert_awaited_once()
    said = host.deliver.await_args.args
    assert said[4] == "failed" and "the sign-in expired" in said[3] and "tried again at" in said[3]
    again = db.residents.routine(routine["id"])
    assert again["enabled"] == 1 and again["next_run_at"] == now[0] + residents.ONCE_RETRY_S[0]
    asyncio.run(fire())
    host.deliver.assert_awaited_once()                  # a retry failing again is not said twice
    asyncio.run(fire())
    # Given up after the last retry, and that is said.
    assert host.deliver.await_count == 2 and "not tried again" in host.deliver.await_args.args[3]
    gone = db.residents.routine(routine["id"])
    assert not gone["enabled"] and gone["next_run_at"] is None
    assert [r["status"] for r in db.residents.runs(routine["id"])] == ["failed"] * 3


def test_a_one_off_run_by_hand_before_its_moment_is_told_and_retried_when_its_moment_fails(tmp_path):
    import asyncio
    import time
    from unittest.mock import AsyncMock, Mock
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    host = residents.Host()
    host.changed, host.deliver = Mock(), AsyncMock()

    async def start(res, routine, prompt, opened):
        opened(f"chat-{len(db.residents.runs(routine['id']))}")
        return "chat"

    async def wait(chat_id, timeout):
        return residents.Outcome(error="the sign-in expired")
    host.start, host.wait = start, wait
    now = [1_700_000_000.0]
    sched = residents.Scheduler(db.residents, host, clock=lambda: now[0], settles=False)
    at = time.strftime("%Y-%m-%d %H:%M", time.localtime(now[0] + 3600))
    routine = sched.add("agent", "Renew", "Renew the certificate.", f"at {at}", kind="task")

    async def run(by_hand: bool):
        if by_hand:
            sched.run_now(routine["id"])        # tried by hand, an hour early
        else:
            now[0] = float(db.residents.routine(routine["id"])["next_run_at"]) + 1
            assert sched.tick(), "the routine is due"
        for task in list(sched.tasks.values()):
            await task

    asyncio.run(run(by_hand=True))
    host.deliver.reset_mock()
    asyncio.run(run(by_hand=False))
    # Its moment failing is its first failure: said at once, with the first retry.
    host.deliver.assert_awaited_once()
    assert "tried again at" in host.deliver.await_args.args[3]
    assert db.residents.routine(routine["id"])["next_run_at"] == now[0] + residents.ONCE_RETRY_S[0]


def test_a_check_still_knows_its_reports_after_many_quiet_runs(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    sched = residents.Scheduler(db.residents, residents.Host(), clock=lambda: 1000.0, settles=False)
    routine = sched.add("agent", "Certificate", "Check the certificate.", "every 30m")
    rid = db.residents.claim(routine, 0)
    db.residents.set_run(rid, status="reported", delivered=1, result="The certificate expires on Friday")
    for slot in range(1, 15):
        db.residents.set_run(db.residents.claim(routine, slot), status="quiet" if slot % 3 else "failed")
    db.residents.claim(routine, 15)                      # the run now starting
    assert sched._told(routine) == ["The certificate expires on Friday"]


def test_a_task_report_is_delivered_whatever_its_last_words(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock, Mock
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("agent", home_chat_id="home")
    host = residents.Host()
    host.changed, host.deliver = Mock(), AsyncMock()
    sched = residents.Scheduler(db.residents, host, clock=lambda: 1000.0, settles=False)
    task = sched.add("agent", "Quote", "Did the vendor reply?", "daily 09:00", kind="task")
    check = sched.add("agent", "Inbox", "Anything new?", "daily 09:00")
    text = "Checked the mail for the quote.\nNo reply."

    async def go():
        for routine in (task, check):
            await sched._finish(db.residents.claim(routine, 1), routine, residents.Outcome(text=text))
        # A task its gate ended is still quiet: there was nothing to run.
        await sched._finish(db.residents.claim(task, 2), task,
                            residents.Outcome(text=residents.SILENT_MARKER, gated=True))
    asyncio.run(go())
    assert [(c.args[1]["id"], c.args[3]) for c in host.deliver.await_args_list] == [(task["id"], text)]
    assert [r["status"] for r in db.residents.runs(task["id"])] == ["quiet", "reported"]
    assert db.residents.runs(check["id"])[0]["status"] == "quiet"


def test_a_daily_routine_whose_streak_was_broken_by_a_success_says_nothing(tmp_path):
    host, run = _failing(tmp_path, "daily 09:00")
    run()
    run(ok=True)
    run()
    assert [c.args[4] for c in host.deliver.await_args_list] == ["reported"]
