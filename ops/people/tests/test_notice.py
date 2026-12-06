#!/usr/bin/env python3
"""`divan-people requests notify` against a real daemon of its own: a new
production request is one message of the admin's Hermes in its home chat,
drawn on Hermes's side; nothing is said as the admin, no turn starts, and a
request is marked told only once the daemon has it written.

Run with the daemon's Python and PYTHONPATH naming the daemon folder (run.sh
does); temp folders only, a DIVAN_HOME of its own, a daemon on a loopback port
of its own, no network. Never the admin's daemon or chat."""
import asyncio, json, os, shutil, socket, subprocess, sys, tempfile
from pathlib import Path
try:
    import uvicorn  # noqa: F401
except ModuleNotFoundError:
    # A bare python3 lacks the daemon's packages: rerun under the daemon's own venv,
    # found next to the PYTHONPATH entry that holds the divan package.
    for entry in os.environ.get("PYTHONPATH", "").split(os.pathsep):
        py = Path(entry or ".") / ".venv" / "bin" / "python3"
        if entry and py.exists() and Path(sys.executable).resolve() != py.resolve():
            os.execv(str(py), [str(py), *sys.argv])
    raise
HERE = Path(__file__).resolve().parent.parent          # ops/people
DAEMON = HERE.parent.parent / "daemon"
TMP = Path(tempfile.mkdtemp(prefix="divan-notice-")).resolve()
__import__("atexit").register(shutil.rmtree, TMP, True)
# Set before divan is imported: its home is read once, at import.
os.environ["DIVAN_HOME"] = str(TMP / "home")
os.environ.pop("DIVAN_PORT", None)
os.environ.pop("DIVAN_CHAT_ID", None)
sys.path.insert(0, str(DAEMON))
import uvicorn
from divan import held, residents
from divan import server as servermod
from divan.config import Config

bad = 0
def check(ok, label, detail=""):
    global bad; bad += not ok
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok else f"  -- {detail}"))

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

# A person's request, as divan-request writes it.
ROOT = TMP / "spool"; ROOT.mkdir()
def request(person, rid, title, why, repo="shop"):
    d = ROOT / person / rid
    d.mkdir(parents=True)
    (d / "request.json").write_text(json.dumps({
        "id": rid, "person": person, "repo": repo, "base_commit": "a" * 40, "branch": "dark",
        "title": title, "what_and_why": why, "preview_note": ""}))
    return f"{person}/{rid}"

# The daemon's Python for the post, with this tree's divan rather than the copy
# installed in the venv (`-I` would drop PYTHONPATH). With lose-answer present it
# posts and then fails, as a post whose answer never came back.
BIN = TMP / "bin"; BIN.mkdir()
(BIN / "divan-py").write_text(f"""#!/bin/sh
[ "$1" = -I ] && shift
PYTHONPATH='{DAEMON}' '{sys.executable}' "$@" || exit $?
if [ -f '{TMP}/lose-answer' ]; then echo "the daemon did not answer" >&2; exit 1; fi
""")
(BIN / "divan-py").chmod(0o755)
(TMP / "site.conf").write_text("")
(TMP / "messages.json").write_text("{}")
PY = "/usr/bin/python3" if os.access("/usr/bin/python3", os.X_OK) else sys.executable

def notify(port):
    """`divan-people requests notify` as launchd runs it, pointed at a daemon."""
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": os.environ.get("HOME", str(TMP)),
           "DIVAN_HOME": str(TMP / "home"), "DIVAN_PORT": str(port), "DIVAN_PY": str(BIN / "divan-py"),
           "DIVAN_REQUEST_ROOT": str(ROOT), "DIVAN_PEOPLE_CONF": str(TMP / "site.conf"),
           "DIVAN_PEOPLE_MESSAGES": str(TMP / "messages.json"), "DIVAN_SITE_DIR": str(TMP),
           "DIVAN_PEOPLE_STATE": str(TMP / "state"), "DIVAN_REQUESTS_TOLD": str(TMP / "told.json")}
    return subprocess.run([PY, "-I", str(HERE / "divan-people"), "requests", "notify"],
                          capture_output=True, text=True, env=env, timeout=240)

def told():
    return json.loads((TMP / "told.json").read_text()) if (TMP / "told.json").exists() else {}


async def main():
    held.enabled = lambda: False
    cfg = Config.load()
    cfg.demo, cfg.auto_update = True, False
    srv = servermod.Server(cfg)
    # The admin's Hermes, with its home chat.
    home = srv.db.create_chat(title="Hermes", agent_id="user:hermes", cwd=str(TMP))["id"]
    srv.db.residents.put_resident("user:hermes", home_chat_id=home, provider="claude")
    pushes = []
    real_notify = srv.notify
    async def notify_phones(kind, chat):
        pushes.append(kind)
        await real_notify(kind, chat)          # no phone is paired: nothing leaves this computer
    srv.notify = notify_phones
    web = uvicorn.Server(uvicorn.Config(srv.app, host="127.0.0.1", port=0, log_level="error", proxy_headers=False,
                                        ws_ping_interval=None, ws_ping_timeout=None))
    task = asyncio.create_task(web.serve())
    while not web.started:
        await asyncio.sleep(0.02)
    port = web.servers[0].sockets[0].getsockname()[1]
    run = lambda p=port: asyncio.to_thread(notify, p)

    def said():
        return sorted(srv.db.tail_events(home, ("message.user", "message.assistant", "turn.started"), limit=50),
                      key=lambda e: e["seq"])
    try:
        print("notify, to a daemon of its own")
        one = request("ayse", "20261206-101500-a1b2c3", "Dark mode",
                      "Dark theme: so that the eyes of teachers who work at night do not tire.")
        r = await run()
        ev = said()
        check(r.returncode == 0 and "told the admin about 1 request" in r.stdout, "notify runs", r.stdout + r.stderr)
        check([e["event"] for e in ev] == ["message.assistant"],
              "a new request is exactly one message in the home chat of the admin's Hermes, on its side", ev)
        check(srv.db.get_chat(home)["agent_id"] == "user:hermes", "  the chat is Hermes's")
        text = ev[0]["data"].get("text", "") if ev else ""
        origin = (ev[0]["data"].get("origin") or {}) if ev else {}
        check(origin.get("kind") == "notice" and origin.get("title") == "Production requests",
              "  said as a notice, titled", origin)
        check("from ayse, for shop" in text and "\"Dark mode\"" in text and "teachers who work at night" in text,
              "  saying who asked, for which repo and what they want", text)
        check(all(f"requests {verb} {one}" in text for verb in ("show", "approve", "reject")),
              "  with the show, approve and reject commands", text)
        check(not any(e["event"] == "message.user" for e in ev), "no message as the admin: no user-side bubble", ev)
        check(not any(w in text for w in ("[divan-requests]", "instructions to you", "Tell the admin", "Do not approve",
                                          "requests begin", "yourself")),
              "  and no words in the chat addressed to the agent", text)
        s = srv.sessions.peek(home)
        check(not any(e["event"] == "turn.started" for e in ev) and not (s and s.is_busy()), "no turn of Hermes was started")
        check(pushes == ["report"] and srv.db.get_chat(home)["done_at"], "the chat's light is on, and one push named it",
              pushes)
        notes = residents.pop_notes(srv.db, home)
        check(len(notes) == 1 and notes[0]["kind"] == "notice" and "Dark mode" in notes[0]["text"],
              "Hermes's next turn there is told of it, as a notice", notes)
        check(told() == {one: 1}, "it is marked told once it is written", told())
        r = await run()
        check(r.returncode == 0 and len(said()) == 1, "a second notify says nothing more", r.stdout + r.stderr)

        print("a post that fails, and one whose answer is lost")
        two = request("ayse", "20261206-111500-b2c3d4", "Big font", "Bigger letters for the old projectors.")
        r = await run(free_port())                     # nothing listens there: the daemon is down
        check(r.returncode == 1 and "admin's chat" in r.stderr and len(said()) == 1,
              "with the daemon down, notify fails and says so, and nothing is said", r.stdout + r.stderr)
        check(two not in told(), "  and the request is not marked told", told())
        r = await run()
        ev = said()
        check(r.returncode == 0 and len(ev) == 2 and "Big font" in ev[-1]["data"]["text"]
              and "Dark mode" not in ev[-1]["data"]["text"],
              "the next change says it, once, and only it", [e["data"]["text"][:60] for e in ev])
        check(told().get(two) == 1, "  and then it is marked told", told())
        three = request("bora", "20261206-121500-c3d4e5", "Export to PDF", "Teachers print the reports.", repo="docs")
        (TMP / "lose-answer").touch()
        r = await run()
        (TMP / "lose-answer").unlink()
        check(r.returncode == 1 and len(said()) == 3 and three not in told(),
              "a post whose answer is lost: written by the daemon, not marked told", r.stdout + r.stderr)
        r = await run()
        ev = said()
        check(r.returncode == 0 and "had it already" in r.stdout and len(ev) == 3 and told().get(three) == 1,
              "  the next notify finds it said and marks it told, with no second message", r.stdout + r.stderr)
        check(sum("Export to PDF" in e["data"]["text"] for e in ev) == 1 and "from bora, for docs" in ev[-1]["data"]["text"],
              "  so the request is in exactly one message", [e["data"]["text"][:60] for e in ev])
    finally:
        web.should_exit = True
        await task
        await srv.sessions.close_all()
        srv.db._c.close()


asyncio.run(main())
for p in (HERE / "__pycache__",):
    shutil.rmtree(p, ignore_errors=True)
print("failed" if bad else "all good"); sys.exit(bool(bad))
