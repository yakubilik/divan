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
