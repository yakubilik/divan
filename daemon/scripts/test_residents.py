"""Resident agents: the scheduler contract, silence, guard rails and presence.

    python scripts/test_residents.py

No model and no daemon: the scheduler runs against a database of its own in a
temporary folder, a clock this test moves by hand, and a host whose runs say
whatever each case needs. One check per acceptance criterion in
docs/RESIDENTS.md; the number in each heading is that criterion's.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

# The environment a Divan chat hands its tools names the live daemon's home.
# Never that one: a folder made here, set unconditionally, removed by nobody
# but the operating system's temp cleaner.
HOME = tempfile.mkdtemp(prefix="divan-residents-test-")
os.environ["DIVAN_HOME"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import residents as R          # noqa: E402
from divan.db import DB                   # noqa: E402

failures: list[str] = []


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeHost(R.Host):
    """Each run answers with the next scripted outcome."""

    def __init__(self):
        self.script: list[R.Outcome] = []
        self.delivered: list[tuple[str, str, str]] = []
        self.started: list[str] = []
        self.n = 0
        self.during = None
        self.signed_in = True
        self.rechecked: list[set] = []
        self.discarded: list[str] = []

    def can_run(self, resident):
        return self.signed_in

    async def recheck(self, providers):
        self.rechecked.append(set(providers))

    async def discard(self, chat_id):
        self.discarded.append(chat_id)

    def describe(self, resident):
        return "Ada", "watches the mail", "/w"

    async def start(self, resident, routine, prompt, opened):
        self.n += 1
        cid = f"run{self.n}"
        opened(cid)
        self.started.append(prompt)
        return cid

    async def wait(self, chat_id, timeout):
        if self.during:
            self.during()
        return self.script.pop(0) if self.script else R.Outcome(text="[SILENT]")

    async def deliver(self, resident, routine, run, text, status):
        self.delivered.append((routine["title"], status, text))


def local(y, mo, d, h, mi) -> float:
    return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))


def fresh(clock_t: float):
    db = DB(Path(tempfile.mkdtemp(dir=HOME)) / "db.sqlite")
    host = FakeHost()
    sched = R.Scheduler(db.residents, host, clock=Clock(clock_t))
    db.residents.put_resident("user:hermes", home_chat_id="home1", proactivity="normal", settle_at=clock_t)
    return db, host, sched


async def settle(sched: R.Scheduler) -> None:
    for t in list(sched.tasks.values()):
        await t


async def main() -> None:
    # 1. silence
    for text in ("[SILENT]", "  [silent]  ", "SILENT", "NO_REPLY", "`[SILENT]`", "```\n[SILENT]\n```",
                 "Nothing new.\n[SILENT]", "[SILENT]\nchecked the inbox", "[SLENT]", "[",
                 "[SIL", "​[SILENT]", "[SILENT] no changes"):
        check(R.is_silent(text), f"1. silent: {text!r}")
    for text in ("The build is silent about the error.", "[URGENT] the server is down",
                 "[SILVER] price moved", "", "Three new mails need you."):
        check(not R.is_silent(text), f"1. delivered: {text!r}")
    check(R.failure_of("[FAILED]\nno network") == "no network", "3. [FAILED] on its own first line is a failure")
    check(R.failure_of("Report: the [FAILED] tag appeared") is None, "3. a quoted marker is not a failure")

    # schedules
    t0 = local(2026, 12, 1, 7, 30)                         # a Tuesday
    s = R.parse_schedule("daily 08:00")
    check(s.next_after(t0) == local(2026, 12, 1, 8, 0), "daily 08:00 is today at eight")
    check(s.next_after(local(2026, 12, 1, 8, 0)) == local(2026, 12, 2, 8, 0), "and tomorrow after that")
    w = R.parse_schedule("weekdays 09:00")
    check(w.next_after(local(2026, 12, 4, 10, 0)) == local(2026, 12, 7, 9, 0), "weekdays skip the weekend")
    c = R.parse_schedule("30 18 * * mon,thu")
    check(c.next_after(t0) == local(2026, 12, 3, 18, 30), "a cron line with day names")
    e = R.parse_schedule("every 30m")
    check(e.next_after(t0) == t0 + 1800 and e.period() == 1800, "every 30m")
    a = R.parse_schedule("at 2026-12-01 09:00")
    check(a.next_after(t0) == local(2026, 12, 1, 9, 0) and a.next_after(local(2026, 12, 1, 9, 0)) is None,
          "at runs once")
    check(R.parse_schedule("5/20 * * * *").cron[0] == {5, 25, 45}, "a step from a start runs to the end")
    check(R.parse_schedule("0 9 * * mon-sun").cron[4] == set(range(7)), "mon-sun is every day")
    leap = R.parse_schedule("0 0 29 2 *")
    check(leap.next_after(local(2028, 2, 29, 0, 0)) == local(2032, 2, 29, 0, 0),
          "29 February finds the next leap year")
    both = R.parse_schedule("0 8 */2 * 1")
    nxt = both.next_after(t0)
    check(time.localtime(nxt).tm_wday == 0 and time.localtime(nxt).tm_mday % 2 == 1,
          "a starred day field means both must hold, as cron does it")
    for bad in ("sometimes", "every 0m", "61 8 * * *", "daily 25:00"):
        try:
            R.parse_schedule(bad)
            ok = False
        except R.ResidentError:
            ok = True
        check(ok, f"refused schedule {bad!r}")

    # 7. floor and cap, the same for an agent as for a person
    db, host, sched = fresh(t0)
    try:
        sched.add("user:hermes", "too often", "x", "every 2m", created_by="agent")
        ok = False
    except R.ResidentError as exc:
        ok = exc.code == "too_often"
    check(ok, "7. a routine below the five-minute floor is refused")
    try:
        sched.add("user:hermes", "two close", "x", "0,59 7,8 * * *")
        ok = False
    except R.ResidentError as exc:
        ok = exc.code == "too_often"
    check(ok, "7. the floor is the shortest gap, whenever the routine is added")
    for i in range(R.MAX_ENABLED):
        sched.add("user:hermes", f"r{i}", "x", "daily 08:00", created_by="agent")
    try:
        sched.add("user:hermes", "one more", "x", "daily 08:00", created_by="agent")
        ok = False
    except R.ResidentError as exc:
        ok = exc.code == "too_many_routines"
    check(ok, "7. the twenty-first enabled routine is refused")

    # 1 + 2. quiet delivers nothing; a report delivers once
    db, host, sched = fresh(t0)
    r = sched.add("user:hermes", "mail", "look at mail", "daily 08:00")
    sched.clock.t = local(2026, 12, 1, 8, 0, ) + 5
    host.script = [R.Outcome(text="[SILENT]")]
    started = sched.tick()
    await settle(sched)
    run = db.residents.run(started[0])
    check(len(started) == 1 and run["status"] == "quiet" and not host.delivered,
          "1. a quiet check delivers nothing and is recorded as quiet")
    check("[SILENT]" in host.started[0] and "look at mail" in host.started[0],
          "the run is told the contract and the routine's words")
    sched.clock.t = local(2026, 12, 2, 8, 0) + 5
    host.script = [R.Outcome(text="Two mails need you today.")]
    started = sched.tick()
    await settle(sched)
    check(host.delivered == [("mail", "reported", "Two mails need you today.")],
          "2. a report is delivered once")
    check(sched.tick() == [] and len(host.delivered) == 1, "2. the same occurrence is not run again")
    again = db.residents.claim(db.residents.routine(r["id"]), local(2026, 12, 2, 8, 0))
    check(again is None, "2. an occurrence already claimed cannot be claimed twice (a restart included)")

    db, host, sched = fresh(t0)
    c = sched.add("user:hermes", "c", "x", "every 1h")
    t = sched.add("user:hermes", "t", "x", "every 1h", kind="task")
    sched.clock.t = db.residents.routine(c["id"])["next_run_at"] + 1
    host.script = [R.Outcome(text=""), R.Outcome(text="")]
    started = sched.tick()
    await settle(sched)
    st = {db.residents.run(i)["routine_id"]: db.residents.run(i)["status"] for i in started}
    check(st == {c["id"]: "quiet", t["id"]: "failed"},
          f"1. an empty check is quiet, an empty task is a failure (got {st})")

    # 3. failures: said once per streak, switched off at ten
    db, host, sched = fresh(t0)
    r = sched.add("user:hermes", "flaky", "x", "every 1h")
    host.script = [R.Outcome(error="network down")] * R.FAIL_LIMIT
    for i in range(R.FAIL_LIMIT):
        sched.clock.t = db.residents.routine(r["id"])["next_run_at"] + 1
        sched.tick()
        await settle(sched)
    statuses = [d[1] for d in host.delivered]
    check(statuses == ["failed", "failed"], f"3. said on the first failure and when switched off (got {statuses})")
    check(not db.residents.routine(r["id"])["enabled"], "3. ten failures in a row switch the routine off")

    # 4. downtime: inside grace once, outside skipped once
    db, host, sched = fresh(t0)
    r = sched.add("user:hermes", "hourly", "x", "every 1h")
    due = db.residents.routine(r["id"])["next_run_at"]
    sched.clock.t = due + 20 * 60                          # grace is 30 minutes
    host.script = [R.Outcome(text="late but fine")]
    check(len(sched.tick()) == 1, "4. a slightly late occurrence runs")
    await settle(sched)
    nxt = db.residents.routine(r["id"])["next_run_at"]
    sched.clock.t = nxt + 10 * 3600                        # ten missed hours
    check(sched.tick() == [], "4. a long-missed occurrence does not run")
    rows = [x for x in db.residents.runs(routine_id=r["id"]) if x["status"] == "skipped"]
    check(len(rows) == 1 and db.residents.routine(r["id"])["next_run_at"] > sched.clock.t,
          "4. one skipped row, and the next run is in the future")

    # 5 + 6. quiet hours, proactivity off, paused
    db, host, sched = fresh(t0)
    db.residents.put_resident("user:hermes", quiet_start=22 * 60, quiet_end=8 * 60)
    chk = sched.add("user:hermes", "night check", "x", "daily 23:00")
    tsk = sched.add("user:hermes", "night reminder", "x", "daily 23:00", kind="task")
    sched.clock.t = local(2026, 12, 1, 23, 0) + 5
    host.script = [R.Outcome(text="Reminder: take the bins out.")]
    started = sched.tick()
    await settle(sched)
    ran = {db.residents.run(i)["routine_id"] for i in started}
    check(ran == {tsk["id"]}, "5. quiet hours stop the check and not the task")
    once = sched.add("user:hermes", "one night", "x", "at 2026-12-01 23:30")
    sched.clock.t = local(2026, 12, 1, 23, 30) + 5
    sched.tick()
    rows = db.residents.runs(routine_id=once["id"])
    check(len(rows) == 1 and rows[0]["status"] == "skipped" and rows[0]["note"] == "quiet hours",
          "5. a one-shot check held by quiet hours leaves a row saying so")
    db, host, sched = fresh(t0)
    db.residents.put_resident("user:hermes", proactivity="off")
    chk = sched.add("user:hermes", "c", "x", "daily 08:00")
    tsk = sched.add("user:hermes", "t", "x", "daily 08:00", kind="task")
    sched.clock.t = local(2026, 12, 1, 8, 0) + 5
    host.script = [R.Outcome(text="done")]
    started = sched.tick()
    await settle(sched)
    check({db.residents.run(i)["routine_id"] for i in started} == {tsk["id"]},
          "6. proactivity off stops checks, not tasks")
    db.residents.put_resident("user:hermes", paused=1)
    sched.clock.t = local(2026, 12, 2, 8, 0) + 5
    check(sched.tick() == [], "6. paused stops both")

    # 8. the daily cap
    db, host, sched = fresh(t0)
    r = sched.add("user:hermes", "chatty", "x", "every 10m")
    host.script = [R.Outcome(text=f"news {i}") for i in range(R.DAILY_CAP + 1)]
    for i in range(R.DAILY_CAP + 1):
        sched.clock.t = db.residents.routine(r["id"])["next_run_at"] + 1
        sched.tick()
        await settle(sched)
    last = db.residents.runs(routine_id=r["id"], limit=1)[0]
    check(len(host.delivered) == R.DAILY_CAP and last["status"] == "reported" and not last["delivered"],
          "8. past the daily cap a report is kept, not sent")

    # restart: a run left going is finished by the next process
    db, host, sched = fresh(t0)
    r = sched.add("user:hermes", "long", "x", "daily 08:00")
    run_id = db.residents.claim(db.residents.routine(r["id"]), local(2026, 12, 1, 8, 0))
    db.residents.set_run(run_id, chat_id="held-chat")
    host2 = FakeHost()
    host2.script = [R.Outcome(text="finished after the restart")]
    sched2 = R.Scheduler(db.residents, host2, clock=Clock(local(2026, 12, 1, 8, 10)))
    await sched2.recover()
    await settle(sched2)
    check(host2.started == [] and host2.delivered and db.residents.run(run_id)["status"] == "reported",
          "2. a run left going is waited for again, not started again")

    # a delivery cut off by a restart is finished by the next process, once
    db, host, sched = fresh(t0)
    r = sched.add("user:hermes", "cut", "x", "daily 08:00")
    run_id = db.residents.claim(db.residents.routine(r["id"]), local(2026, 12, 1, 8, 0))
    db.residents.set_run(run_id, status="reported", chat_id="c", delivered=2, result="the report")
    host3 = FakeHost()
    sched3 = R.Scheduler(db.residents, host3, clock=Clock(local(2026, 12, 1, 8, 20)))
    await sched3.recover()
    await settle(sched3)
    await sched3.recover()
    await settle(sched3)
    check(host3.delivered == [("cut", "reported", "the report")] and db.residents.run(run_id)["delivered"] == 1,
          "2. a delivery cut off by a restart arrives once afterwards")

    # 13. an agent settles in: once, by itself, with routines of its own
    def newcomer(t: float = t0, **fields):
        db, host, sched = fresh(t)
        db.residents.put_resident("user:ada", **{"home_chat_id": "home2", "created_at": t, **fields})
        return db, host, sched

    async def turn(sched) -> None:
        sched.tick()
        await settle(sched)

    db, host, sched = newcomer()
    refused: list[str] = []
    said = R.Outcome(text="I will watch the mail.")

    def sets_routines() -> None:
        check(db.residents.settling() == {"user:ada": "run1"},
              "13. its run, and only its run, may set routines")
        for n, (sch, kind) in enumerate([("every 30m", "check"), ("daily 08:00", "task"),
                                         ("at 2026-12-03 09:00", "check"), *[("daily 09:00", "check")] * 5]):
            try:
                sched.add("user:ada", f"r{n}", "x", sch, kind=kind, created_by="self")
            except R.ResidentError as exc:
                refused.append(exc.code)
    host.during, host.script = sets_routines, [said]
    await turn(sched)
    host.during = None
    own = [r for r in db.residents.routines("user:ada") if r["created_by"] == "self"]
    check(len(host.started) == 1 and host.delivered == [],
          "13. an agent with a home settles in without being asked, and without a word")
    check("watches the mail" in host.started[0] and "Do not create, change or remove routines" not in host.started[0],
          "13. it is told what it was made for")
    check(refused == ["too_often", "settling", "settling", "too_many_routines"] and len(own) == 4,
          f"13. it may set four recurring checks, an hour apart or more (refused {refused})")
    check(not db.residents.settling(), "13. and no more once it is over")
    sched.clock.t += 30
    await turn(sched)
    check(len(host.started) == 1, "13. once")
    r = sched.add("user:ada", "asked", "x", "every 30m", created_by="agent")
    check(bool(r), "13. what the owner asks for later is not held to that")

    for why, fields in (("paused", {"paused": 1}), ("told not to speak up", {"proactivity": "off"}),
                        ("with no home yet", {"home_chat_id": None})):
        db, host, sched = newcomer(**fields)
        await turn(sched)
        check(host.started == [], f"13. not an agent {why}")
        db.residents.put_resident("user:ada", paused=0, proactivity="normal", home_chat_id="home2")
        await turn(sched)
        check(len(host.started) == 1, f"13. until it is no longer {why}")
    db, host, sched = fresh(t0)
    db.residents.put_resident("chat:c9", home_chat_id="c9")
    await turn(sched)
    check(host.started == [], "13. not a chat with no agent")

    night = local(2026, 12, 1, 3, 0)
    db, host, sched = newcomer(night, created_at=night - 86400)
    await turn(sched)
    check(host.started == [], "13. an agent that was here before is not settled in at night")
    db, host, sched = newcomer(night)
    await turn(sched)
    check(len(host.started) == 1, "13. one made just now is")

    db, host, sched = newcomer()
    host.signed_in = False
    await turn(sched)
    sched._recheck()
    await asyncio.sleep(0)
    check(host.started == [] and db.residents.runs() == [] and host.rechecked == [{"claude"}],
          "13. with nobody signed in it opens no chat and claims no run, and the sign-ins are asked again")
    sched.clock.t += 3 * 3600
    await turn(sched)
    host.signed_in = True
    await turn(sched)
    check(len(host.started) == 1, "13. and it runs once somebody is, hours later too")

    db, host, sched = newcomer()
    host.script = [R.Outcome(error="plan limit"), R.Outcome(error="plan limit"), said]
    await turn(sched)
    sched.clock.t += 60
    await turn(sched)
    check(len(host.started) == 1 and host.delivered == [], "13. a failed one is not tried again at once")
    check(host.discarded == ["run1"], f"13. and the failed attempt's chat is deleted (got {host.discarded})")
    sched.clock.t += R.SETTLE_RETRY_S[0]
    await turn(sched)
    sched.clock.t += R.SETTLE_RETRY_S[1] + 86400
    await turn(sched)
    check(len(host.started) == 3 and host.delivered == [],
          f"13. it comes back, late too, and is quiet about it (got {host.delivered})")

    db, host, sched = newcomer()
    host.script = [R.Outcome(error="plan limit")] * 99
    sched.clock.t += 43200
    for _ in range(30):
        await turn(sched)
        sched.clock.t += 86400
    check(len(host.started) == R.FAIL_LIMIT and len(host.delivered) == 1,
          "13. not for ever, and giving up is said")
    check(f"run{R.FAIL_LIMIT}" not in host.discarded, "13. the chat of the attempt that gives up is kept")

    db, host, sched = newcomer()
    host.script = [R.Outcome(error="x"), said]
    await turn(sched)
    db.residents.put_resident("user:ada", paused=1)
    sched.clock.t += 86400
    await turn(sched)
    check(len(host.started) == 1, "13. a pause holds the retry")
    db.residents.put_resident("user:ada", paused=0)
    await turn(sched)
    check(len(host.started) == 2, "13. and does not lose it")

    db, host, sched = newcomer()
    host.during = lambda: db.residents.drop_resident("user:ada")
    host.script = [said]
    await turn(sched)
    check(host.delivered == [] and db.residents.resident("user:ada") is None,
          "13. an agent removed meanwhile stays removed, and says nothing")

    db, host, sched = newcomer()
    sched._settle_in(t0)
    row = next(r for r in db.residents.routines("user:ada") if r["created_by"] == "settle")
    db.residents.claim(row, t0)
    db.residents.set_routine(row["id"], enabled=0, next_run_at=None)
    await sched.recover()
    sched.clock.t += 30
    await turn(sched)
    check(len(host.started) == 1, "13. a restart before its run had a chat starts it again")

    db, host, sched = newcomer()
    db.residents.put_resident("user:can", home_chat_id="home3", created_at=t0)
    sched.tick()
    check(len(sched.tasks) == 1, "13. one agent settles in at a time")
    await settle(sched)
    await turn(sched)
    check(len(host.started) == 2, "13. and then the next")

    db, host, sched = newcomer(local(2026, 12, 1, 22, 50))
    host.script = [R.Outcome(error="x"), said]
    await turn(sched)
    sched.clock.t += 7200
    await turn(sched)
    check(len(host.started) == 1, "13. a retry does not come at night")
    sched.clock.t += 8 * 3600
    await turn(sched)
    check(len(host.started) == 2, "13. but in the morning")

    # 9. notes reach the next turn once
    db, host, sched = fresh(t0)
    R.push_note(db, "home1", {"at": t0, "title": "mail", "status": "reported", "text": "Two mails."})
    block = R.notes_block(R.pop_notes(db, "home1"))
    check("Two mails." in block and R.notes_block(R.pop_notes(db, "home1")) == "",
          "9. the next turn is told what was delivered, once")

    # an installed agent's look is the roster's to choose, kept on the resident
    db, host, sched = fresh(t0)
    db.residents.put_resident("user:hermes", label="Hermes", character="engineer")
    r = db.residents.resident("user:hermes")
    check(r["label"] == "Hermes" and r["character"] == "engineer", "a resident keeps a name and a look of its own")

    # the panel's own agents: what is written, and what is refused
    from divan import agents as A
    from divan.errors import Err
    acc = tempfile.mkdtemp(dir=HOME)
    a = A.write_own(acc, "Defne", "Defne", "mail and the day", "doctor", "#C2522D", "Be brief.")
    check(A.find(a["id"], acc, None)["character"] == "doctor", "an agent made on the panel is found, with its character")
    for bad in (dict(name="Defne", character="doctor"), dict(name="Ece", character="wizard"), dict(name="!!", character=None)):
        try:
            A.write_own(acc, bad["name"], bad["name"], "", bad["character"], None, "x")
            ok = False
        except Err:
            ok = True
        check(ok, f"refused: {bad}")
    inj = A.write_own(acc, "Inj", "Nice\u2028route: .", "d\u0085model: opus\x0cglyph: x", None, None, "x")
    check(inj.get("route") is None and inj.get("model") is None and A.route("hello there", acc) is None,
          "no header line can be smuggled in through a label")
    import os as _os
    A.PANEL_AGENTS.mkdir(parents=True, exist_ok=True)
    _os.symlink("/nonexistent/elsewhere.md", A.PANEL_AGENTS / "ghost.md")
    try:
        A.write_own(acc, "Ghost", "Ghost", "", None, None, "x")
        ok = False
    except Err:
        ok = True
    check(ok and not Path("/nonexistent/elsewhere.md").exists(), "a dangling link is not written through")
    # audit: language-data — a Turkish personal name whose letters the slug must fold
    check(A._slug("\u00c7a\u011fr\u0131 Kaya") == "cagri-kaya", "a Turkish name keeps its letters in the file name")
    # audit: end-language-data
    other = A.ACCOUNTS_DIR / "claude-other" / "agents"
    other.mkdir(parents=True, exist_ok=True)
    (other / "scout.md").write_text("---\nname: scout\ndescription: x\n---\nx\n")
    try:
        A.write_own(None, "Scout", "Scout", "", None, None, "x")
        ok = False
    except Err:
        ok = True
    check(ok, "a name another sign-in's agent has is refused")
    check(Path(a["path"]).parent == A.PANEL_AGENTS and A.find(a["id"], str(A.ACCOUNTS_DIR / "claude-other"), None),
          "a panel agent is found from any sign-in")
    check("Defne" in R.home_note("Defne", "claude") and "background agent" in R.home_note("Defne", "claude")
          and "background agent" not in R.home_note("Defne", "codex"), "the home note fits the tool")

    ev = lambda kind, i, **d: {"event": kind, "data": {"id": i, **d}}  # noqa: E731
    check(R.doing([ev("tool.use", "2", tool="Read", input={"file_path": "/a/b/server.py"}),
                   ev("tool.result", "1"), ev("tool.use", "1", tool="Bash", input={})]) == "Reading server.py",
          "presence says the step in words")
    check(R.doing([ev("tool.result", "2"), ev("tool.use", "2", tool="Read", input={})]) == "",
          "and nothing between steps")

    # what a sheet promises: the real next time, past quiet hours
    rq = {"enabled": 1, "kind": "check", "schedule": "every 1h", "next_run_at": local(2026, 12, 1, 23, 0)}
    res_q = {"quiet_start": 22 * 60, "quiet_end": 7 * 60}
    why, nxt = R.held(rq, res_q, now=local(2026, 12, 1, 22, 30))
    check(why == "quiet_hours" and nxt == local(2026, 12, 2, 7, 0), f"held by quiet hours until 07:00 (got {why}, {nxt})")
    check(R.held({**rq, "kind": "task"}, res_q)[0] is None, "a task is not held by quiet hours")
    check(R.held(rq, {"paused": 1})[0] == "paused" and R.held(rq, {"proactivity": "off"})[0] == "proactivity_off",
          "paused and proactivity off hold a check")

    # 10. presence
    res = {"agent_id": "user:hermes", "home_chat_id": "home1"}
    home = {"status": "idle", "done_at": 0, "seen_at": 0, "bg": []}
    p = lambda h, runs=(), chats=None: R.presence(res, h, list(runs), chats or {}, now=t0)["state"]  # noqa: E731
    going = [{"status": "running", "chat_id": "c1", "title": "mail", "started_at": t0}]
    check(p(home) == "idle", "10. idle")
    check(p(home, going) == "working", "10. a run going is working")
    check(p(home, going, {"c1": {"status": "awaiting_approval"}}) == "needs_you",
          "10. a run waiting on an approval needs you")
    check(p({**home, "done_at": t0, "seen_at": t0 - 5}) == "news", "10. a delivery not yet seen is news")
    check(p({**home, "done_at": t0, "seen_at": t0 + 5}) == "idle", "10. and idle again once read")
    check(p({**home, "status": "running"}) == "thinking", "10. the home chat in a turn is thinking")
    check(R.presence({**res, "paused": 1}, home, [], {}, now=t0)["state"] == "paused", "10. paused")
    failed = [{"status": "failed", "ended_at": t0, "title": "x"}]
    check(p(home, failed) == "failed", "10. a failure not yet seen shows")
    check(p(home, [{**failed[0], "created_by": "settle"}]) == "idle", "13. but not one of settling in nobody was told of")

    print()
    if failures:
        print(f"{len(failures)} failed")
        sys.exit(1)
    print("all passed")


asyncio.run(main())
