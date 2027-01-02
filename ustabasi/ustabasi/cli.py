"""Command line: everything a chat (or a human) needs to talk to the queue."""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

from . import buildlock, config, db, notify, simlock, supervisor, words

RED = ("blocked", "failed")     # the statuses that wait for an answer from the owner

def _fmt_age(ts: float | None) -> str:
    if not ts:
        return "-"
    s = int(time.time() - ts)
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{s // 60}m"
    return f"{s // 3600}h{(s % 3600) // 60:02d}"


def _path_mark(p: dict) -> str:
    """✓ delivered · ✗ tried and failed · – not configured. Never the reason `show` fails."""
    return {True: "✓", False: "✗", None: "–"}.get(p.get("ok"), "?")


def _told_mark(last_delivered, delivered: int, tried: int) -> str:
    """Whether a red ticket ever reached the owner, in three words on the `ls` line.

    Only a delivery may say `told`. An attempt every path refused is a row in
    `notifications` and a WARN in the log, but the owner heard nothing — calling that `told`
    would hide exactly the outage this whole mechanism exists to make visible.
    """
    if last_delivered:
        return f"told {_fmt_age(last_delivered['ts'])} ago ×{delivered}"
    if tried:
        return f"NOT TOLD ({tried} attempt{'s' if tried > 1 else ''} failed)"
    return "NOT TOLD (never tried)"


def _told(conn, tid: int) -> str:
    """The delivery verdict for one red ticket, counting only the block's own notifications.

    Restricted to db.RED_KINDS on purpose: a ticket that once got a delivered `limit` or
    `deadline` notice and then blocked with both paths down would otherwise read as `told`
    on the strength of a message that never mentioned the block.
    """
    return _told_mark(db.last_notification(conn, tid, db.RED_KINDS, delivered_only=True),
                      db.notification_count(conn, tid, db.RED_KINDS, delivered_only=True),
                      db.notification_count(conn, tid, db.RED_KINDS))


#: How long the board's description box holds — the same number Divan counts
#: under it (`SUMMARY_MAX` in the panel's `lib/ticket.ts`). Three or four
#: sentences, which is what that box is for.
SUMMARY_MAX = 220


def default_verify_cmd(cfg: dict, repo: str) -> str | None:
    """The check a repo gets when its ticket was filed without one (config `default_verify_cmd`)."""
    want = Path(repo).expanduser().resolve()
    for path, cmd in (cfg.get("default_verify_cmd") or {}).items():
        if cmd and Path(path).expanduser().resolve() == want:
            return cmd
    return None


def default_lane(cfg: dict, repo: str) -> str | None:
    """The lane a repo's ticket gets when it was filed without one (config `default_lane`)."""
    want = Path(repo).expanduser().resolve()
    for path, lane in (cfg.get("default_lane") or {}).items():
        if lane and Path(path).expanduser().resolve() == want:
            return lane
    return None


def no_lane(value) -> bool:
    """`null` in a ticket's JSON or the word `none`: an explicit "this ticket has no lane".

    It wins over the repo's `default_lane`, so a ticket that may run beside its siblings can
    be filed that way instead of having its lane cleared from the database afterwards (night
    watch A51, 21-23 Oct 2026: a chat did `db.update(c, i, lane=None)` three nights running).
    """
    return value is None or (isinstance(value, str) and value.strip().lower() == "none")


#: Options that only change how a whole-suite run talks, not which tests it runs.
_QUIET_FLAGS = {"-q", "-qq", "-v", "-vv", "-x", "--quiet", "--verbose", "--exitfirst"}


def whole_suite_runner(cmd: str | None) -> bool:
    """True when `cmd` is nothing but the repo's plain full-suite runner.

    `python3 -m pytest -q`, `pytest`, `python3 -m unittest discover -s tests` and the
    like, optionally after `cd . &&`. Those run every module one after another and took
    #327 past the check's 45+25 minute ceiling nine times (night watch, 18 Oct 2026). A
    command that names test files, selects with -k, or chains anything else is narrower
    on purpose and is not one of these. A script told to run everything (`--full`,
    `make ci`) is one wherever it stands in the command.
    """
    if not cmd:
        return False
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        words = list(lex)
    except ValueError:
        return False
    if "--full" in words or ("make", "ci") in zip(words, words[1:]):
        return True
    if words[:3] == ["cd", ".", "&&"] or words[:3] == ["cd", ".", ";"]:
        words = words[3:]
    if any(w and set(w) <= set("&|;<>()") for w in words):
        return False
    if words[:1] == ["pytest"]:
        rest = words[1:]
    elif len(words) >= 3 and words[0] in ("python", "python3") and words[1] == "-m":
        rest = words[3:]
        if words[2] == "unittest":
            if rest[:1] == ["discover"]:
                rest = rest[1:]
            elif rest:
                return False
            # -s/-t only say where the suite lives; -p narrows unless it is the stock pattern
            while rest:
                opt = rest.pop(0)
                if opt in ("-s", "-t", "--start-directory", "--top-level-directory") and rest:
                    rest.pop(0)
                elif opt in ("-p", "--pattern") and rest:
                    if rest.pop(0) not in ("test*.py", "test_*.py"):
                        return False
                elif opt not in _QUIET_FLAGS:
                    return False
            return True
        if words[2] != "pytest":
            return False
    else:
        return False
    return all(w in _QUIET_FLAGS for w in rest)


def prefer_repo_default(cmd: str | None, repo: str) -> str | None:
    """The repo's default check in place of a plain whole-suite runner; `cmd` otherwise.

    Prints one warning line naming both when it swaps them. Only `add` and `edit` call
    this, so tickets already in the database keep the check they were filed with.
    """
    if not whole_suite_runner(cmd):
        return cmd
    default = default_verify_cmd(config.load(), repo)
    if not default or default == cmd:
        return cmd
    print(f"warning: verify_cmd `{cmd}` runs the whole suite; using this repo's"
          f" default `{default}` instead", file=sys.stderr)
    return default


#: Done criteria the queue cannot let a worker meet, and what to write instead.
_IMPOSSIBLE_CRITERIA = (
    (re.compile(r"\breview\w*\s+(sub-?)?agents?\b|\bsub-?agents?\b.{0,60}\breview", re.I | re.S),
     "a worker can start no other agent, and the verifier reviews the whole diff of every ticket;"
     " leave it out"),
    (re.compile(r"(--full|\bmake ci)`?\s+(pass|is green|stays green|ends|exits|green)", re.I),
     "a ticket tests what it changed, and local CI runs the rest after the merge; name the tests"
     " of this ticket, or leave it to verify_cmd"),
)


def impossible_criterion(criteria: list[str] | None) -> str | None:
    """Why a card with these done criteria would only come back blocked; None when it can be done.

    23 Dec 2026: ten cards asked for a reviewer subagent, which rule 2b of the worker's prompt
    forbids, and for the whole suite. Five blocked on the first, each after hours of the second.
    """
    for text in criteria or []:
        for pattern, why in _IMPOSSIBLE_CRITERIA:
            if pattern.search(str(text)):
                return f"done criterion \"{' '.join(str(text).split())[:120]}\": {why}"
    return None


def default_base(repo: str) -> str:
    """Where a ticket lands when the filer names no base: the remote branch the
    checkout's main follows (origin/main), else the local main. A checkout that
    follows a remote is updated from it; a merge into its local main would sit
    there unpushed and hold every later update of that checkout."""
    import subprocess
    try:
        r = subprocess.run(["git", "-C", repo, "rev-parse", "--abbrev-ref", "main@{upstream}"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return "main"
    up = r.stdout.strip()
    return up if r.returncode == 0 and up else "main"


def is_git_repo(path: str) -> bool:
    """Whether git can work in `path`: the supervisor makes the ticket's worktree from it."""
    import subprocess
    try:
        return subprocess.run(["git", "-C", path, "rev-parse", "--git-dir"], capture_output=True,
                              timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def check_models(cfg: dict, card: dict) -> str | None:
    """Why the models the card names cannot run, or None. A Gemini model needs a configured
    Gemini account whose `agy models` offers it (supervisor.gemini_models_offered), and only
    the worker and the verifier take one: triage runs as a Claude agent."""
    named = {role: supervisor.resolve_model(cfg, card, role) for role in (card.get("models") or {})
             if role in ("worker", "verifier", "triage")}
    gemini = {role: m for role, m in named.items() if supervisor.model_engine(m) == "gemini"}
    if not gemini:
        return None
    if "triage" in gemini:
        return (f"triage model {gemini['triage']}: triage runs on Claude (it is a Claude agent); "
                "a Gemini model can be given to the worker and the verifier only")
    which = " and ".join(f"{role} model {m}" for role, m in gemini.items())
    if not cfg.get("gemini_accounts"):
        return (f"{which}: no Gemini account is configured (config gemini_accounts), so nothing "
                "could run a Gemini model. Add one in Divan and to the config, or pick a Claude model.")
    offered, problems = supervisor.gemini_models_offered(cfg)
    if not offered:
        return (f"{which}: could not learn which models the configured Gemini accounts offer ("
                + "; ".join(problems) + "). Sign the account in again in Divan, or pick a Claude model.")
    unknown = [m for m in gemini.values() if m not in offered]
    if unknown:
        return (f"{', '.join(unknown)}: no configured Gemini account offers "
                f"{'this model' if len(unknown) == 1 else 'these models'}. They offer: {', '.join(sorted(offered))}")
    return None


def cmd_add(a) -> None:
    if a.json:
        spec = json.loads(Path(a.json).read_text() if a.json != "-" else sys.stdin.read())
    else:
        if not (a.repo and a.title and a.goal):
            sys.exit("need --repo, --title, --goal (or --json)")
        spec = {
            "title": a.title, "repo": a.repo, "base_branch": a.base, "priority": a.priority,
            "deadline_hours": a.deadline, "depends_on": a.depends,
            "from_branch": getattr(a, "from_branch", None),
            "from_commit": getattr(a, "from_commit", None),
            "card": {"goal": a.goal, "summary": a.summary or "",
                     "done_criteria": a.done or [], "verify_cmd": a.verify,
                     "constraints": a.constraint or [], "allowed": a.allow or []},
        }
        # only a lane that was given is a lane that was said: an absent --lane falls back to
        # the repo's default_lane below, like a JSON spec without the key
        if a.lane is not None:
            spec["lane"] = a.lane
    if getattr(a, "require_idempotency", False):
        key = spec.get("idempotency_key")
        if not isinstance(key, str) or not key.strip():
            sys.exit("--require-idempotency needs a nonempty idempotency_key in the JSON spec")
    # Stored as an absolute path: every later pass runs git in it from wherever that pass
    # was started, so `--repo .` has to mean the folder it was typed in.
    if not isinstance(spec.get("repo"), str) or not spec["repo"].strip():
        sys.exit("a ticket needs the repository it works on (--repo, or \"repo\" in the JSON spec)")
    spec["repo"] = os.path.abspath(os.path.expanduser(spec["repo"].strip()))
    card = spec["card"]
    # a missing check is allowed (the repo default may fill it); a blank one is a check
    # that fails every round with exit 126/127 and is refused here like in `edit`
    if supervisor.blank_command(card.get("verify_cmd")):
        sys.exit("card.verify_cmd is blank; give a command that proves the work, or leave it out")
    gone = supervisor.missing_programs(card.get("verify_cmd"))
    if gone:
        sys.exit(f"card.verify_cmd runs {', '.join(gone)}, which is not on PATH here; every check would exit 127")
    # per-ticket model choice: --model / --verifier-model, or "models" at the top level of the JSON spec
    models = dict(spec.get("models") or card.get("models") or {})
    if getattr(a, "model", None):
        models["worker"] = a.model
    if getattr(a, "verifier_model", None):
        models["verifier"] = a.verifier_model
    if models:
        card["models"] = models
    problem = check_models(config.load(), card)
    if problem:
        sys.exit(problem)
    if getattr(a, "no_merge", False) or spec.get("merge") is False:
        # a comparison run: done with its branch kept, never merged or pushed (supervisor.is_comparison)
        card["merge"] = False
    from_branch = getattr(a, "from_branch", None) or spec.get("from_branch") or card.get("from_branch")
    from_commit = getattr(a, "from_commit", None) or spec.get("from_commit") or card.get("from_commit")
    if from_branch:
        card["from_branch"] = str(from_branch).strip()
    if from_commit:
        card["from_commit"] = str(from_commit).strip()
    lane = getattr(a, "lane", None)
    if lane is None:
        lane = spec.get("lane")
    # `"lane": null`, `"lane": "none"` or `--lane none` says "no lane" out loud; only a lane
    # that was never mentioned falls back to the repo default
    explicit_none = (lane is not None or "lane" in spec) and no_lane(lane)
    lane = None if explicit_none else (lane or None)
    if not lane and not explicit_none:
        lane = default_lane(config.load(), spec["repo"])
        if lane:
            print(f"lane {lane}: this repo's default lane (give an explicit lane to override)")
    depends_on = getattr(a, "depends", None) or spec.get("depends_on") or None
    for k in ("goal",):
        if not card.get(k):
            sys.exit(f"card.{k} is required")
    # The board draws `card.summary` as the ticket's face. It is what a person
    # reads to find out what this one is, so it is English sentences and not a
    # second copy of the brief: the box it lands in is sized for three or four
    # of them, and a paragraph of paths overruns it and says nothing.
    summary = " ".join((card.get("summary") or "").split())
    if len(summary) > SUMMARY_MAX:
        sys.exit(f"card.summary is {len(summary)} characters; the board's box holds"
                 f" {SUMMARY_MAX}. Say what the work is in three or four plain"
                 " sentences and leave the detail to card.goal.")
    card["summary"] = summary
    # Filed from a Divan chat: the daemon sets DIVAN_CHAT_ID in the agent's
    # environment, and the chat is woken with the result when the ticket ends.
    origin = os.environ.get("DIVAN_CHAT_ID", "").strip()
    if origin and not card.get("origin_chat"):
        card["origin_chat"] = origin
    if not card.get("verify_cmd"):
        default = default_verify_cmd(config.load(), spec["repo"])
        if default:
            card["verify_cmd"] = default
    else:
        card["verify_cmd"] = prefer_repo_default(card["verify_cmd"], spec["repo"])
    if not card.get("done_criteria"):
        sys.exit("at least one done criterion is required; a ticket without a definition of done cannot be verified")
    if problem := impossible_criterion(card["done_criteria"]):
        sys.exit(problem)
    with db.tx() as conn:
        if not is_git_repo(spec["repo"]):
            sys.exit(f"{spec['repo']} is not a git repository; a ticket works in a worktree of one")
        if depends_on and not db.get(conn, depends_on):
            sys.exit(f"--depends {depends_on}: no such ticket")
        tid = db.add_ticket(conn, title=spec["title"], repo=spec["repo"], card=card,
                            base_branch=spec.get("base_branch") or default_base(spec["repo"]), priority=spec.get("priority", 5),
                            deadline_hours=spec.get("deadline_hours"), lane=lane, depends_on=depends_on,
                            idempotency_key=spec.get("idempotency_key"))
    cfg = config.load()
    w, v = (_model_line(cfg, card, role) for role in ("worker", "verifier"))
    queue = "".join([f", lane {lane}" if lane else "", f", after #{depends_on}" if depends_on else "",
                     ", comparison run: not merged" if supervisor.is_comparison(card) else ""])
    print(f"#{tid} queued: {spec['title']}  (worker {w}, verifier {v}{queue})")


def _model_line(cfg: dict, card: dict, role: str) -> str:
    """`gemini-4-neon-xhigh on Gemini` for a role the card runs on a Gemini model, else the
    Claude model as `add` always printed it."""
    m = supervisor.resolve_model(cfg, card, role)
    return f"{m} on Gemini" if supervisor.gemini_role(cfg, card, role) else m


def cmd_ls(a) -> None:
    with db.tx() as conn:
        rows = db.all_tickets(conn) if a.all else db.all_tickets(conn, ("queued", "running", "held", *RED))
        paused = db.meta_get(conn, "paused_until")
        last_tick = db.meta_get(conn, "last_tick")
        # a red ticket is only half the news; the other half is whether it ever reached the owner
        told = {t["id"]: _told(conn, t["id"]) for t in rows if t["status"] in RED}
        # why a queued ticket is sitting there: an unfinished dependency is not a block and
        # nothing else would ever say it out loud
        waits = {t["id"]: supervisor.dependency_wait(conn, t) or supervisor.landing_marker(conn, t)
                 for t in rows if t["status"] == "queued"}
        # a check queued behind another ticket's check is waiting its turn, not stuck
        cfg = config.load()
        checks = {t["id"]: supervisor.check_lock_wait(conn, cfg, t) for t in rows
                  if t["status"] == "queued" and t["stage"] == "check"}
        checks = {i: f"#{h}" if h is not None else supervisor.build_lock_wait(cfg, db.get(conn, i))
                  for i, h in checks.items()}
    if paused and time.time() < float(paused):
        print(f"PAUSED until {notify.when(float(paused))} (usage limit)")
    cfg = config.load()
    with db.tx() as conn:
        limits = supervisor.account_limits(conn, cfg)
        names = [a["name"] for a in supervisor.accounts(cfg) + supervisor.gemini_accounts(cfg)]
        signed_out = {n for n in names if db.meta_get(conn, f"auth_lost:{n}")}
        net_down = db.meta_get(conn, "net_down_since")
        local_ci_lines = supervisor.local_ci_status_lines(conn, cfg)

    def _account(n: str) -> str:
        if n in signed_out:
            retry = f", retry {notify.when(limits[n])}" if limits[n] else ""
            return f"{n} signed out (needs /login{retry})"
        return f"{n} limited until {notify.when(limits[n])}" if limits[n] else f"{n} ok"

    if len(names) > 1 or any(limits.values()) or signed_out:
        print("accounts: " + " · ".join(_account(n) for n in names))
    low = supervisor.disk_low(cfg)
    if low is not None:
        print(f"WAITING FOR DISK: {low:.1f} GB free, under min_free_gb {cfg['min_free_gb']:g}; no new runs start")
    if net_down:
        print(f"WAITING FOR NETWORK since {notify.when(float(net_down))}; no new runs start")
    for line in local_ci_lines:
        print(line)
    print(f"last tick: {_fmt_age(float(last_tick)) if last_tick else 'never'} ago")
    if not rows:
        print("queue empty")
        return
    for t in rows:
        flag = {"running": "▶", "queued": "·", "done": "✅", "blocked": "⛔", "failed": "✖", "cancelled": "–",
                "held": "⏸"}.get(t["status"], "?")
        extra = f"{t['stage']} r{t['round']}"
        if t["status"] == "running":
            extra += f" · {_fmt_age(t['started_at'])} running"
        if t["triage"]:
            tr = json.loads(t["triage"])
            if tr.get("kind") == "ceiling":
                extra += f" · lead: {tr.get('decision')}"
            else:
                extra += (f" · triage {len(tr.get('resolved') or []) + len(tr.get('decided') or [])}✓"
                          f"/{len(tr.get('remaining') or [])}?")
        elif t["triage_round"]:
            extra += " · triage ran"
        if t["lane"]:
            extra += f" · lane {t['lane']}"
        if waits.get(t["id"]):
            extra += f" · {waits[t['id']]}"
        if checks.get(t["id"]) is not None:
            extra += f" · check waits for {checks[t['id']]}"
        if t["id"] in told:
            extra += f" · {told[t['id']]}"
        print(f"{flag} #{t['id']:<3} {t['title'][:48]:<48} {t['status']:<8} {extra}")


def cmd_show(a) -> None:
    with db.tx() as conn:
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        evs = db.events_for(conn, a.id, a.events)
        notifs = db.notifications_for(conn, a.id)
        # the verdict belongs in the header of a red ticket (or of one that has ever been
        # notified about being red); for a green one there is nothing to be told about
        red_notifs = db.notification_count(conn, a.id, db.RED_KINDS)
        verdict = _told(conn, a.id) if t["status"] in RED or red_notifs else None
        dep = db.get(conn, t["depends_on"]) if t["depends_on"] else None
        # every run, not only the last --events: which engine and model each one used
        starts = conn.execute("SELECT ts, msg FROM events WHERE ticket_id=? AND kind='start' ORDER BY id",
                              (a.id,)).fetchall()
    card = json.loads(t["card"])
    print(f"#{t['id']} {t['title']}  [{t['status']} · {t['stage']} r{t['round']}]")
    print(f"repo {t['repo']}  base {t['base_branch']}")
    if t["lane"] or t["depends_on"]:
        parts = ([f"lane {t['lane']}"] if t["lane"] else []) + (
            [f"depends on #{t['depends_on']} [{dep['status'] if dep else 'no such ticket'}]"] if t["depends_on"] else [])
        print("  ".join(parts))
    if t["worktree"]:
        print(f"worktree {t['worktree']}  branch {t['branch']}")
    print(f"\nGoal: {card['goal']}")
    print("Done when:")
    for i, c in enumerate(card.get("done_criteria", []), 1):
        print(f"  {i}. {c}")
    if card.get("verify_cmd"):
        print(f"verify: {card['verify_cmd']}")
    cfg = config.load()
    dollars, sessions = db.spend_total(t)
    print(f"spend: ${dollars:.2f} over {sessions} session{'' if sessions == 1 else 's'}" if sessions
          else "spend: none recorded yet")
    print("models: " + " · ".join(f"{role} {supervisor.resolve_model(cfg, card, role)} "
                                  f"({'Gemini' if supervisor.gemini_role(cfg, card, role) else 'Claude'})"
                                  for role in ("worker", "triage", "verifier")))
    fallback = {r: supervisor.gemini_model(cfg, card, r) for r in supervisor.GEMINI_ROLES
                if not supervisor.gemini_role(cfg, card, r)}
    if cfg.get("gemini_accounts") and fallback:
        print("on Gemini while every Claude account is limited: "
              + " · ".join(f"{r} {m or 'agy default'}" for r, m in fallback.items()))
    kept = supervisor.kept_line(t, cfg)
    if kept and t["status"] == "done":
        print(f"merge: {kept}")
    elif kept:
        print("merge: " + ("no, a comparison run: it ends done with its branch kept, not merged and not pushed"
                           if supervisor.is_comparison(card) else "no (no-merge): its branch is kept for you"))
    runs = _runs(cfg, starts)
    if runs:
        print("\nRuns:")
        for line in runs:
            print(f"  {line}")
    notes = json.loads(t["notes"])
    if notes:
        print("\nNotes:")
        for n in notes:
            mark = f", criterion {n['criterion']}" if n.get("criterion") else ""
            print(f"  - [{n['from']}{mark}] {n['text'][:400]}")
    if t["report"]:
        r = json.loads(t["report"])
        print(f"\nWorker report: {r.get('status')} — {r.get('summary','')}")
        for s in r.get("assumptions", []):
            print(f"  assumed: {s}")
    tr = json.loads(t["triage"]) if t["triage"] else {}
    if tr.get("kind") == "ceiling":
        print(f"\nLead (after {tr.get('round')} rounds): {tr.get('decision')} — {tr.get('reason','')}")
    elif t["triage"] or t["triage_round"]:
        res, dec, rem = tr.get("resolved") or [], tr.get("decided") or [], tr.get("remaining") or []
        print(f"\nTriage (round {t['triage_round']}): {len(res) + len(dec)} settled, {len(rem)} left for you")
        for r in res:
            where = str(r.get("where") or "").strip()
            print(f"  ✓ {r.get('question','')} → {r.get('answer','')}" + (f" [{where}]" if where and where != "-" else ""))
        for d in dec:
            print(f"  ✓ {d.get('question','')} → decided: {d.get('decision','')} ({d.get('reason','')})")
        for r in rem:
            print(f"  ? {r.get('question','')} — {r.get('reason','')}")
        if tr.get("fixed"):
            print(f"  ✎ {tr['fixed']}")
    if t["verdict"]:
        v = json.loads(t["verdict"])
        print(f"\nVerifier: {v.get('verdict')} — {v.get('summary','')}")
    ci = supervisor.ci_summary(t)
    if ci:
        print(f"\n{ci}")
    if t["ask"]:
        print(f"\nASKED:\n{t['ask']}")
    if t["escalation"]:
        print(f"\nESCALATION:\n{t['escalation']}")
    if notifs:
        print(f"\nNotifications: {verdict}" if verdict else "\nNotifications:")
        for n in notifs:
            paths = json.loads(n["paths"] or "{}")
            state = " · ".join(f"{k} {_path_mark(v)}" for k, v in paths.items()) or "no path"
            first = (n["text"] or "").splitlines()[0] if n["text"] else ""
            print(f"  {time.strftime('%m-%d %H:%M', time.localtime(n['ts']))} {n['kind']:<9} {state:<24} {first[:60]}")
    else:
        print("\nNotifications: none — the owner was never told about this ticket")
    print("\nEvents:")
    for e in evs:
        # the ticket's end summary is printed whole: it is the one line that says what went
        msg = e["msg"] if e["kind"] == "cleanup" else e["msg"][:160]
        print(f"  {time.strftime('%m-%d %H:%M', time.localtime(e['ts']))} {e['kind']:<9} {msg}")


#: The queue's own line for a run it started (supervisor._spawn): `worker round 1 pid 123
#: model claude-opus-5-5 account main engine claude`. A queue before engines wrote no engine.
START_LINE = re.compile(r"^\s*(\w+)\s+round\s+(\d+)(?:.*?\bmodel\s+(\S+))?(?:.*?\baccount\s+(\S+))?"
                        r"(?:.*?\bengine\s+(\S+))?")


def _runs(cfg: dict, starts) -> list[str]:
    """One line a run: round, stage, engine, model and account. `r1 worker  Gemini
    gemini-4-neon-xhigh  (ultra)`; a check is the card's command, no model."""
    out = []
    for row in starts:
        m = START_LINE.match(row["msg"] or "")
        if not m:
            continue
        stage, rnd, model, account, engine = m.groups()
        model = None if model in (None, "-") else model
        account = None if account in (None, "-") else account
        if stage == "check" or (engine == "-" and not account):
            what = "shell, no model"
        else:
            # a queue before engines: the account says which tool it was
            engine = engine if engine not in (None, "-") else (
                "gemini" if supervisor.is_gemini(cfg, account) else "claude")
            what = (f"{engine.capitalize():<6} {model or ('agy default' if engine == 'gemini' else '-')}"
                    + (f"  ({account})" if account else ""))
        when = time.strftime('%m-%d %H:%M', time.localtime(row["ts"]))
        out.append(f"{when} r{rnd} {stage:<8} {what}")
    return out


def cmd_note(a) -> None:
    """A note, or with `--criterion` a done criterion the owner adds to a ticket mid-run.

    A plain note is read by the next run and is not something the verifier judges. On 15 Oct
    2026 the owner's "a leftover process MUST reach me" went onto #270 as one, the verifier passed
    the ticket while calling it unimplemented, and #274 had to be written for it (night
    watch A37). `--criterion` appends the words to the card's done criteria instead — the
    way `edit --verify` changes a running card, without replacing the list the way
    `edit --criteria` does — so the next verifier is held to a finding on it.
    """
    if a.criterion:
        # only the owner's own words become something the work is judged against: an assistant
        # paraphrasing him, or a session the queue started, would be writing its own bar
        role = os.environ.get("USTABASI_ROLE")
        if a.source != "user" or role:
            sys.exit("only the owner's own words become done criteria; "
                     f"{'a ' + role + ' session' if role else a.source} sends a plain note instead")
        if not a.text.strip():
            sys.exit("an empty criterion cannot be verified")
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        # 24 Oct 2026, #507: the owner's answer to the block, "never mind, skip it", went in as
        # criterion 16 instead of settling the criterion the block asked about, and the
        # ticket bounced once more. An answer is a plain note; #491 settles the criterion.
        if a.criterion and t["status"] == "blocked" and not a.force:
            sys.exit(f"warning: #{a.id} is blocked, waiting for an answer. An answer to the block is a plain note "
                     f"(ustabasi note {a.id} \"...\"): it settles the criterion the block asked about. "
                     f"Nothing was added; to add these words as a new done criterion anyway, repeat with --force.")
        db.add_note(conn, a.id, a.text, a.source, criterion=a.criterion)
        if a.criterion:
            n = len(json.loads(db.get(conn, a.id)["card"])["done_criteria"])
            print(f"criterion {n} added to #{a.id}; the next verifier must judge it")
        # the answer to a leftover nag lands here (a reply in its Hermes chat): it is read
        if supervisor.held_leftovers(conn, a.id).get("nagged_at") \
                and supervisor.ignore_leftovers(conn, a.id, f"a note ({a.source})"):
            print(f"leftover nag for #{a.id} silenced")
        if a.now and t["status"] == "running":
            db.update(conn, a.id, restart_requested=1)
            print("note added; current run will be stopped and restarted on next tick")
        else:
            print("note added; " + (_answered(conn, t) or "picked up at the next stage boundary"))


def _answered(conn, t) -> str | None:
    """A red ticket that was just given a note goes back to the worker: the note is the answer.
    What became of it, or None for a ticket that was not waiting for one (its next run reads
    the note). A held one is answered too, and stays held: `release` then queues it."""
    if not (t["status"] in RED or (t["status"] == "held" and t["held_from"] in RED)):
        return None
    back = {"held_from": "queued"} if t["status"] == "held" else {"status": "queued"}
    db.update(conn, t["id"], **back, stage="worker", escalation=None, ask=None, crashes=0, finished_at=None,
              checkout_held=None, base_check_round=0)
    return (f"ticket stays held until `ustabasi release {t['id']}`" if t["status"] == "held"
            else "ticket re-queued for the worker")


def cmd_priority(a) -> None:
    """Which ticket the supervisor takes next.

    The queue picks by `priority, id` — everything is 5 unless somebody says
    otherwise, so the order is the order they were written. This is how that is
    said: `priority 71 1` puts 71 in front of every 5 without touching what is
    already running.

    A ticket that is finished, cancelled or already running is not re-ordered:
    the number would be written and nothing would come of it, which reads as a
    command that did nothing.
    """
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        if t["status"] not in ("queued", "blocked", "failed"):
            sys.exit(f"#{a.id} is {t['status']} — priority only moves one that is waiting")
        db.update(conn, a.id, priority=a.priority)
        ahead = conn.execute(
            "SELECT count(*) FROM tickets WHERE status='queued'"
            " AND (priority < ? OR (priority = ? AND id < ?))",
            (a.priority, a.priority, a.id)).fetchone()[0]
    print(f"#{a.id} priority {a.priority}"
          + (f"; {ahead} queued ahead of it" if ahead else "; next up"))


def cmd_escalate(a) -> None:
    """Hand a blocked ticket's question to the owner now: push and Telegram, kind `blocked`.

    A question goes to a Hermes chat in Divan first (notify.chat_first, the daemon's queue
    chat) and reaches the owner only when that chat hands it over, or `chat_first_minutes`
    after the block. This is the handing over: the question goes out at once, with the
    chat's own words on why, its push marked `handed` so the daemon does not hold its
    banner back, and the `escalated` event is what the Divan board shows the question to
    him by. The ticket stays blocked; his answer comes back the usual way, `ustabasi note`.
    """
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        if t["status"] != "blocked":
            sys.exit(f"#{a.id} is {t['status']} — escalate only hands over a blocked ticket's question")
        msg = notify.escalation_message(t["id"], t["title"], "blocked",
                                        t["ask"] or t["escalation"] or words.say("notify.no_detail_recorded"))
        why = notify.one_line(a.text or "")
        if why:
            head, _, rest = msg.partition("\n")
            msg = f"{head}\n💬 {why}\n{rest}"
        ok = notify.send(msg, conn=conn, ticket_id=t["id"], kind="blocked", title=t["title"],
                         phone=True, handed=True)
        db.event(conn, t["id"], "escalated", words.say("events.escalated") + (f": {why}" if why else "")
                 + ("" if ok else words.say("events.escalated_unsent")))
    print(f"#{a.id} escalated" + ("" if ok else " — no path took it, see supervisor.log"))


def cmd_cancel(a) -> None:
    """Stop a ticket for good and leave it on the wall. A running one is killed with its
    process group — after a running pass has ended, so that the pass neither starts the run
    this would miss nor finds the killed one and starts it again as a crash."""
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        if t["status"] == "done":
            sys.exit(f"#{a.id} is already done")
        if t["status"] != "cancelled":
            if t["status"] == "running" and t["pid"]:
                supervisor._kill_group(t["pid"])
                supervisor.reap_run(conn, t, "ticket cancelled")
            db.update(conn, a.id, status="cancelled", pid=None, restart_requested=0,
                      grace_at=None, finished_at=db.now())
            db.event(conn, a.id, "cancelled", words.say("events.cancelled"))
    print(f"#{a.id} cancelled")


def _after_tick(conn) -> None:
    """Wait for a running tick and keep the next one out until this command is done. A tick
    writes in one go at its end: a run it is just starting would be missed, and one stopped
    beside it would look to it like a crash. A busy one takes more than the usual 30 s.

    Every command that changes a ticket the supervisor may be working on starts with this,
    before it reads the ticket: what it decides is then decided on what the pass wrote, and
    what it writes is not written over by the pass."""
    conn.execute("PRAGMA busy_timeout=120000")
    conn.execute("BEGIN IMMEDIATE")


def cmd_hold(a) -> None:
    """Put a ticket aside until `release`: nothing starts, merges or reminds about it.

    `held` is a status of its own, so every pass over queued, running or red tickets leaves
    it alone, and it keeps no lane, landing turn or delivery waiting. A running one is
    stopped; its worktree, branch and session stay, and `release` runs that stage again.
    """
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        if t["status"] in ("done", "cancelled"):
            sys.exit(f"#{a.id} is {t['status']} — there is nothing left to hold")
        if t["status"] != "held":
            if t["status"] == "running" and t["pid"]:
                supervisor._kill_group(t["pid"])
                supervisor.reap_run(conn, t, "ticket held")
            back = "queued" if t["status"] == "running" else t["status"]
            db.update(conn, a.id, status="held", held_from=back, pid=None,
                      restart_requested=0, grace_at=None)
            db.event(conn, a.id, "held", words.say("events.held"))
    print(f"#{a.id} held; `ustabasi release {a.id}` lets it go on")


def cmd_release(a) -> None:
    """Let a held ticket go on from the status and stage it was held in."""
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        if t["status"] == "held":
            db.update(conn, a.id, status=t["held_from"])
            db.event(conn, a.id, "released", words.say("events.released"))
            t = db.get(conn, a.id)
    print(f"#{a.id} is {t['status']}")


def cmd_restart(a) -> None:
    """Put a ticket back in the queue: the one a person stopped, or one that gave up.

    `note` already re-queues a blocked or failed ticket, because answering one is
    the ordinary way to restart it. This is the other case — a ticket that was
    cancelled, or one that finished and has to go round again — where there is
    nothing to answer and the only thing being said is "do it again".

    The round is not reset: what has already been tried is what makes the next
    round different, and a ticket that started counting from one again would
    walk into the same wall with no memory of it.
    """
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        if t["status"] == "running":
            sys.exit(f"#{a.id} is running — `note --now` restarts the run it is in")
        # a whole round of work again, the verifier's included: not the merge-only round the
        # ticket may have ended in, and not a wake-up time from before
        already = (t["status"] == "queued" and t["stage"] == "worker"
                   and not t["base_check_round"] and not t["merge_round"] and not t["wake_at"])
        if not already:
            db.update(conn, a.id, status="queued", stage="worker", escalation=None, ask=None,
                      pid=None, crashes=0, finished_at=None, checkout_held=None,
                      base_check_round=0, merge_round=0, wake_at=None)
            db.event(conn, a.id, "restarted", words.say("events.restarted"))
    print(f"#{a.id} back in the queue")


def cmd_edit(a) -> None:
    """Rewrite what a ticket asks for, before somebody works on it.

    The card is the whole brief — the goal, what done means, the command that
    proves it — and until now the only way to change one was to cancel the
    ticket and write another. A ticket that is *running* is refused: the worker
    is reading the card it was given, and changing it underneath would be a
    brief nobody agreed to. Say it as a note instead, which is what notes are.

    `--verify` on its own is the exception, because the worker is not who reads
    it: the supervisor runs the mechanical check after the worker has finished,
    off the card as it stands then. A command naming a tool the repository does
    not have fails every round and no note fixes it, and waiting for the ticket
    to stop — so the card becomes editable — makes waking the owner the way to
    correct a typo (1 Oct 2026, #94: `npm test` in a repository with no
    `package.json`).
    """
    # A session the queue started does not rewrite the card it is being judged against:
    # with --verify open on a running ticket, a worker could make its own check pass by
    # replacing it. The route for a session is its report (`blocked_on`), and triage's own
    # `verify_cmd` field, both of which go through the supervisor and leave a record.
    role = os.environ.get("USTABASI_ROLE")
    if role:
        sys.exit(f"a {role} session does not edit the card; report what is wrong with it instead")
    # an empty check is not a lighter one: the shell exits 126/127 on it and every round
    # fails until somebody puts the old one back (A31: #202 on 13 Oct, #289 on 16 Oct 2026)
    if supervisor.blank_command(a.verify):
        sys.exit("--verify is blank; a ticket's check cannot be emptied — give a command that proves the work")
    gone = supervisor.missing_programs(a.verify)
    if gone:
        sys.exit(f"--verify runs {', '.join(gone)}, which is not on PATH here; every check would exit 127")
    # `--criteria` with nothing after it is a list emptied, not a list left alone: it is
    # refused below like any card without a criterion, and never taken for "no change"
    criteria = None if a.criteria is None else [c for c in a.criteria if str(c).strip()]
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        brief = bool(a.title or a.goal is not None or criteria is not None)
        if t["status"] == "running" and brief:
            sys.exit(f"#{a.id} is running — only --verify, --lane and --after may change now;"
                     " send a note for the rest")
        card_edit = brief or a.verify is not None
        queue_edit = a.lane is not None or a.after is not None
        # Lane and dependency are scheduling, not the brief: they change on a ticket in any
        # state, and without one a chat wrote the queue DB from Python to do it (night watch
        # A51, 21-23 Oct 2026). Both are checked before anything is written.
        if a.lane is not None:
            new_lane = None if no_lane(a.lane) else a.lane.strip()
            if new_lane == "":
                sys.exit("--lane is blank; give a lane name, or `none` to clear it")
        if a.after is not None:
            if no_lane(a.after):
                new_dep = None
            else:
                try:
                    new_dep = int(a.after.lstrip("#"))
                except ValueError:
                    sys.exit(f"--after {a.after}: give a ticket number, or `none` to clear it")
                if new_dep == a.id:
                    sys.exit(f"--after {new_dep}: a ticket cannot wait for itself")
                if not db.get(conn, new_dep):
                    sys.exit(f"--after {new_dep}: no such ticket")
                # walk M's own chain: reaching N means N would wait for M waiting for N
                cur, seen = new_dep, set()
                while cur and cur not in seen:
                    if cur == a.id:
                        sys.exit(f"--after {new_dep}: #{new_dep} already waits for #{a.id};"
                                 " the two would wait for each other for ever")
                    seen.add(cur)
                    row = db.get(conn, cur)
                    cur = row["depends_on"] if row else None
        if a.lane is not None and new_lane != t["lane"]:
            db.update(conn, a.id, lane=new_lane)
            db.event(conn, a.id, "lane", f"{t['lane'] or 'none'} -> {new_lane or 'none'}")
        if a.after is not None and new_dep != t["depends_on"]:
            db.update(conn, a.id, depends_on=new_dep)
            old_dep = f"#{t['depends_on']}" if t["depends_on"] else "none"
            db.event(conn, a.id, "depends", f"{old_dep} -> {f'#{new_dep}' if new_dep else 'none'}")
        if queue_edit and not card_edit:
            said = []
            if a.lane is not None:
                said.append(f"lane {new_lane or 'none'}")
            if a.after is not None:
                said.append(f"after #{new_dep}" if new_dep else "no dependency")
            print(f"#{a.id}: {', '.join(said)}")
            return
        card = json.loads(t["card"])
        if a.goal is not None:
            card["goal"] = a.goal
        if criteria is not None:
            if problem := impossible_criterion(criteria):
                sys.exit(problem)
            card = db.with_done_criteria(card, criteria)
        if a.verify is not None:
            a.verify = prefer_repo_default(a.verify, t["repo"])
            card["verify_cmd"] = a.verify
        if not (card.get("goal") or "").strip():
            sys.exit("a ticket with no goal is not a ticket")
        if not card.get("done_criteria"):
            sys.exit("a ticket with no done criteria cannot be verified")
        fields = {"card": json.dumps(card, ensure_ascii=False)}
        lane = None if t["lane"] or a.lane is not None else default_lane(config.load(), t["repo"])
        if lane:
            fields["lane"] = lane
            db.event(conn, a.id, "lane", f"{lane} (repo default)")
            print(f"lane {lane}: this repo's default lane, the ticket had none")
        if a.title:
            fields["title"] = a.title
        db.update(conn, a.id, **fields)
        only_verify = a.verify is not None and not brief
        db.event(conn, a.id, "edited", f"verify_cmd -> `{a.verify}`" if only_verify else "card rewritten")
    print(f"#{a.id} rewritten")


def cmd_delete(a) -> None:
    """Take a ticket off the queue for good.

    `cancel` stops one and leaves it on the wall, which is right for something
    that was tried: what was attempted is part of the record. This is for the
    other kind — a ticket written by mistake, a duplicate, an experiment — and
    it takes the row, its events and its notifications with it.

    A running ticket is stopped first, and the worktree goes with it unless the
    branch has work nobody merged: unmerged commits are the one thing here that
    cannot be written again, so they are kept and said out loud.

    A ticket others wait for (`--depends`) goes only once it is done: those that
    waited for it are then free to start, and each says so. One that is not done
    yet is refused, naming them, since they would wait for it for ever.
    """
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        waiting = [r["id"] for r in conn.execute(
            "SELECT id FROM tickets WHERE depends_on=? ORDER BY id", (a.id,))]
        if waiting and t["status"] != "done":
            names = ", ".join(f"#{i}" for i in waiting)
            sys.exit(f"#{a.id} is {t['status']} and {names} wait{'s' if len(waiting) == 1 else ''} for it; "
                     f"free {'it' if len(waiting) == 1 else 'them'} first (`ustabasi edit N --after none`) "
                     f"or delete {'it' if len(waiting) == 1 else 'them'}")
        if t["status"] == "running" and t["pid"]:
            supervisor._kill_group(t["pid"])
            supervisor.reap_run(conn, t, "ticket deleted")
        kept = None
        if t["worktree"]:
            ahead = supervisor._git(t["repo"], "rev-list", "--count",
                                    f"{t['base_branch']}..{t['branch']}", check=False)
            unmerged = (ahead or "").strip().isdigit() and int(ahead.strip()) > 0
            if unmerged and not a.force:
                kept = f"{t['branch']} ({ahead.strip()} commits not on {t['base_branch']})"
            else:
                supervisor.remove_worktree(t["repo"], t["worktree"])
        for dep in waiting:
            db.update(conn, dep, depends_on=None)
            db.event(conn, dep, "depends", f"#{a.id} -> none (#{a.id} was done and is deleted)")
        conn.execute("DELETE FROM events WHERE ticket_id=?", (a.id,))
        conn.execute("DELETE FROM notifications WHERE ticket_id=?", (a.id,))
        conn.execute("DELETE FROM meta WHERE key IN (?, ?, ?, ?, ?)",
                     (f"landing_wait:{a.id}", f"check_wait:{a.id}", f"leftover:{a.id}",
                      f"leftover_ignored:{a.id}", f"deadline_notified_{a.id}"))
        conn.execute("DELETE FROM tickets WHERE id=?", (a.id,))
    print(f"#{a.id} deleted"
          + (f"; kept the branch {kept}" if kept else "")
          + (f"; {', '.join(f'#{i}' for i in waiting)} no longer wait for it" if waiting else ""))


def cmd_resume(a) -> None:
    """Clear the global pause AND every per-account limit flag: a stale account flag keeps
    the rotation off an account that is actually fine, and nothing else clears it early."""
    cfg = config.load()
    with db.tx() as conn:
        db.meta_set(conn, "paused_until", None)
        cleared = [n for n, until in supervisor.account_limits(conn, cfg).items() if until]
        for name in cleared:
            db.meta_set(conn, f"limit_until:{name}", None)
    print("queue resumed" + (f" · cleared limit on {', '.join(cleared)}" if cleared else ""))


def cmd_log(a) -> None:
    with db.tx() as conn:
        t = db.get(conn, a.id)
    if not t or not t["run_dir"]:
        sys.exit("no run yet")
    for name in ("stdout.log", "stderr.log"):
        p = Path(t["run_dir"]) / name
        if p.exists():
            print(f"--- {p}")
            lines = p.read_text(errors="replace").splitlines()
            for line in lines[-a.n:]:
                print(line[:400])


def cmd_clean(a) -> None:
    """Remove a ticket's worktree (and its scratch folder; with --branch, its branch).

    For a finished ticket, and for the blocked and failed ones the automatic cleanup keeps.
    A ticket whose work is under way — running, or queued between two of its stages, or held
    from one of those — is refused: its worktree is where the next stage runs."""
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if t and t["status"] in ("queued", "held") and t["stage"] == "merge":
            sys.exit(f"#{a.id} is waiting in the merge stage; its worktree is what lands "
                     f"(`ustabasi cancel {a.id}` first to drop it)")
        scratch = bool(t) and supervisor.scratch_dir(t).exists()
        if t and (t["worktree"] or scratch) and (
                t["status"] in ("running", "queued")
                or (t["status"] == "held" and t["held_from"] not in RED)):
            sys.exit(f"#{a.id} is {t['status']}; its worktree is the work in progress "
                     f"(`ustabasi cancel {a.id}` first to drop it)")
        if not t or not (t["worktree"] or scratch or (a.branch and t["branch"])):
            sys.exit("nothing to clean")
        if t["worktree"]:
            supervisor.remove_worktree(t["repo"], t["worktree"])
            db.update(conn, a.id, worktree=None)
            db.event(conn, a.id, "clean", "worktree removed")
            supervisor.delete_ticket_simulators(conn, t, t["worktree"])
            supervisor.delete_ticket_derived_data(conn, t, t["worktree"])
            print("worktree removed" + ("" if a.branch else " (branch kept)"))
        if t["worktree"] or scratch:
            # asked for by name, so whatever the ticket's status: the scratch folder goes too
            print(supervisor.end_cleanup(conn, t, worktree=t["worktree"]))
        if not a.branch:
            return
        # a branch is where the work is, so this asks twice: once by naming --branch, and
        # again by naming --force when the work was never merged anywhere
        if not t["branch"]:
            sys.exit("this ticket has no branch")
        ahead = supervisor.unmerged_commits(t["repo"], t["branch"], t["base_branch"])
        if ahead and not a.force:
            sys.exit(f"{t['branch']} is {ahead} commit(s) ahead of {t['base_branch']}; "
                     f"--force to delete it anyway")
        supervisor._git(t["repo"], "branch", "-D", t["branch"], check=False)
        db.update(conn, a.id, branch=None)
        db.event(conn, a.id, "clean", f"branch deleted ({ahead} commit(s) unmerged)")
        print(f"branch deleted ({ahead} commit(s) were unmerged)" if ahead else "branch deleted")


def cmd_leftover(a) -> None:
    """The processes a ticket left that the reaper could not stop; `--ignore` ends the nag."""
    with db.tx() as conn:
        if a.ignore:
            _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        held = supervisor.held_leftovers(conn, a.id).get("procs", {})
        if a.ignore:
            if supervisor.ignore_leftovers(conn, a.id, "`ustabasi leftover --ignore`"):
                print(f"#{a.id} leftover nag silenced ({len(held)} process(es) held)")
            else:
                print(f"#{a.id} leftover nag was already silenced")
            return
    if not held:
        print(f"#{a.id} has no leftover process the reaper could not stop")
        return
    for pid, rec in sorted(held.items(), key=lambda kv: int(kv[0])):
        age = supervisor.reap.fmt_age(time.time() - rec["started"])
        print(f"#{a.id} pid {pid:<6} running {age:<7} {supervisor.reap.short_command(rec['command'])}\n      {rec['tried']}")


def cmd_orphans(a) -> None:
    """Every ustabasi branch still carrying work nobody is going to come back for.

    `clean` keeps the branch on purpose, and until now that branch never appeared anywhere
    again: 8 of the first 43 tickets were cancelled and four of them left commits behind
    (#5 sixteen of them). This only looks; deleting is always a command someone types.

    It also lists the processes still running for a done or cancelled ticket (a dev server
    or a probe its worker left in the background); `--kill` stops them, the same sweep
    every pass runs.
    """
    with db.tx() as conn:
        rows = db.all_tickets(conn)
    shown = 0
    for t in rows:
        if t["status"] == "done" or not t["branch"]:
            continue
        ahead = supervisor.unmerged_commits(t["repo"], t["branch"], t["base_branch"])
        if not ahead:
            continue
        shown += 1
        wt = "worktree still there" if t["worktree"] and Path(t["worktree"]).exists() else "no worktree"
        print(f"#{t['id']:<3} {t['status']:<9} {ahead:>3} commit(s) on {t['branch']}  ({wt})")
        print(f"      {t['title'][:70]}")
    if shown:
        print(f"\n{shown} branch(es) with unmerged work; delete one with: ustabasi clean N --branch --force")
    finished = [t for t in rows if t["status"] in supervisor.AUTO_CLEAN and not supervisor.ticket_is_live(t)]
    procs = supervisor.reap.snapshot() if finished else []
    left = 0
    for t in finished:
        found = supervisor.ticket_leftovers(t, procs, finished_only=True)
        if not found:
            continue
        if a.kill:
            with db.tx() as conn:
                n = supervisor.reap_run(conn, t, "stopped by `orphans --kill`", procs, finished_only=True)
            print(f"#{t['id']:<3} {t['status']:<9} {n} leftover process(es) stopped")
            left += n
            continue
        left += len(found)
        for pr in found:
            print(f"#{t['id']:<3} {t['status']:<9} pid {pr.pid:<6} running {supervisor.reap.fmt_age(pr.age):<7} "
                  f"{pr.command[:100]}")
    if left and not a.kill:
        print(f"\n{left} leftover process(es) of finished tickets; stop them with: ustabasi orphans --kill")
    if not shown and not left:
        print("nothing orphaned")


def cmd_say(a) -> None:
    """Send a message into the session that is working right now.

    The worker reads it between tool calls, in the same conversation, so it lands as a
    correction rather than as a note the next run may or may not act on. When nothing is
    listening the text is not dropped: it becomes an ordinary note instead."""
    text = a.text
    with db.tx() as conn:
        _after_tick(conn)
        t = db.get(conn, a.id)
        if not t:
            sys.exit("no such ticket")
        if t["status"] == "running" and supervisor._say(t, f"[OWNER] {text}"):
            db.event(conn, a.id, "say", text[:200])
            print(f"#{a.id} delivered to the running {t['stage']} session")
            return
        db.add_note(conn, a.id, text, "user")
        # a blocked or failed ticket has no next run until it is answered, and this is the answer
        back = _answered(conn, t)
    print(f"#{a.id} nothing is listening right now; recorded as a note"
          + (f"; {back}" if back else " for the next run"))


def cmd_attach(a) -> None:
    """How to open this ticket's own Claude session and talk to it yourself."""
    cfg = config.load()
    with db.tx() as conn:
        t = db.get(conn, a.id)
    if not t:
        sys.exit("no such ticket")
    sid = t["session_id"]
    if not sid:
        sys.exit(f"#{a.id} has no session yet (it has not run since sessions were kept)")
    acct = next((x for x in supervisor.accounts(cfg) + supervisor.gemini_homes(cfg)
                 if x["name"] == t["session_account"]), supervisor.accounts(cfg)[0])
    where = t["worktree"] or t["repo"]
    print(f"#{t['id']} {t['title']}")
    print(f"session {sid} · account {t['session_account']} · {t['status']} ({t['stage']})")
    if t["status"] == "running":
        print(f"\nit is working right now — talking to it from here keeps its context:")
        print(f'  ustabasi say {t["id"]} "..."')
        print(f"  ustabasi log {t['id']} -n 40")
        print("\nto sit in the conversation yourself, stop the run first, then:")
    else:
        print("\nopen the conversation with:")
    if acct.get("provider") == "gemini":
        print(f"  cd {where} && HOME={acct['dir']} {cfg['gemini_bin']} --conversation {sid}")
        return
    cfg_dir = supervisor.config_dir_env(acct["dir"])
    prefix = f"CLAUDE_CONFIG_DIR={cfg_dir} " if cfg_dir else ""
    print(f"  cd {where} && {prefix}claude --resume {sid}")


def cmd_tick(a) -> None:
    supervisor.tick()


def cmd_build_lock(a) -> None:
    argv = list(a.command)
    if argv and argv[0] == "--":
        argv = argv[1:]
    sys.exit(buildlock.run(argv, wait=not a.no_wait))


def cmd_sim(a) -> None:
    argv = list(a.command)
    if argv and argv[0] == "--":
        argv = argv[1:]
    sys.exit(simlock.run(argv, wait=not a.no_wait))


def cmd_deliver(a) -> None:
    """With a name: deliver that app on the next pass its batch is whole (a retry after a
    failure; with --force, also past a delivery that reports busy). Without one: where every
    declared delivery stands."""
    cfg = config.load()
    ds = supervisor.deliveries(cfg)
    if a.name:
        d = next((d for d in ds if d["name"].lower() == a.name.lower()), None)
        if d is None:
            sys.exit(f"no delivery called {a.name!r}; declared: {', '.join(d['name'] for d in ds) or 'none'}")
        with db.tx() as conn:
            st = supervisor._delivery_state(conn, d)
            st["manual"] = True
            st["force"] = bool(a.force)
            supervisor._save_delivery_state(conn, d, st)
        print(f"{d['name']}: delivery requested{' (forced)' if a.force else ''}; it runs on the next pass"
              f" with no ticket of it in flight")
        return
    lock = buildlock.holder()
    print(f"build lock: {'held by pid ' + str(lock.get('pid')) + ' · ' + lock.get('cmd', '') if lock is not None else 'free'}")
    with db.tx() as conn:
        for d in ds:
            st = supervisor._delivery_state(conn, d)
            ids = lambda xs: ", ".join(f"#{i}" for i in xs) or "-"
            line = f"{d['name']} ({d['repo']} {d['branch']}: {', '.join(d['paths']) or 'all'})"
            if st["running"]:
                line += f"\n  running since {_fmt_age(st['running']['started'])} for {ids(st['running']['tickets'])}" \
                        f" · {st['running']['run_dir']}/stdout.log"
            if st["pending"] or st["carried"] or st["manual"]:
                holders = supervisor.delivery_holders(conn, d)
                line += f"\n  pending: {ids(st['carried'] + st['pending'])}" + (
                    f" · waits for {ids([o['id'] for o in holders])}" if holders else "")
            if st["busy"]:
                b = st["busy"]
                line += (f"\n  busy for {_fmt_age(b['since'])}: {b.get('why', '')}"
                         f" · next try in {max(0, int((b.get('retry_at', 0) - time.time()) / 60))} min")
            if st["last"]:
                last = st["last"]
                line += (f"\n  last: {'ok' if last['ok'] else 'FAILED ' + last.get('why', '')}"
                         f" {_fmt_age(last['ts'])} for {ids(last['tickets'])}")
                if last.get("install_pending"):
                    line += f" (not installed: {last['install_pending']})"
            if st["install_pending"]:
                ip = st["install_pending"]
                line += (f"\n  not on the phone yet: {ids(ip['tickets'])} · {ip.get('why', '')} · "
                         + ("install retry running" if ip.get("running") else
                            f"retry {ip.get('tries', 0) + 1} in {max(0, int((ip.get('retry_at', 0) - time.time()) / 60))} min"))
            print(line)


def cmd_setup(a) -> None:
    config.setup_artifact_language()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="ustabasi", description="Ticket queue + supervisor for autonomous coding sessions.")
    sp = ap.add_subparsers(dest="cmd", required=True)

    p = sp.add_parser("add", help="queue a ticket")
    p.add_argument("--json", help="ticket spec file ('-' for stdin)")
    p.add_argument("--require-idempotency", action="store_true",
                   help="require durable deduplication using the JSON spec's idempotency_key")
    p.add_argument("--repo"); p.add_argument("--title"); p.add_argument("--goal")
    p.add_argument("--summary", help="three or four plain sentences saying what the work is,"
                                     " for the person reading the board (not the worker)")
    p.add_argument("--done", action="append", help="done criterion (repeatable)")
    p.add_argument("--verify", help="shell command that must exit 0 (tests)")
    p.add_argument("--constraint", action="append"); p.add_argument("--allow", action="append")
    p.add_argument("--model", help="worker model: opus | sonnet | haiku | full id (default from config);"
                                   " a Gemini model id (gemini-4-neon-xhigh) runs the worker through agy"
                                   " on a Gemini account")
    p.add_argument("--verifier-model", help="verifier model (default from config); a Gemini model id"
                                            " (gemini-4-neon-high) runs that role through agy on a Gemini account")
    p.add_argument("--no-merge", action="store_true",
                   help="a comparison run: worker, check and verifier as usual, then done with its branch"
                        " kept, not merged and not pushed")
    p.add_argument("--base", default=None, help="branch to land on (default: what main follows, e.g. origin/main, else main)")
    p.add_argument("--from", dest="from_branch", default=None,
                   help="branch to start the worktree from, while --base stays the branch to land on")
    p.add_argument("--from-commit", dest="from_commit", default=None,
                   help="exact commit SHA the starting branch must resolve to")
    p.add_argument("--priority", type=int, default=5)
    p.add_argument("--lane", help="run at most one ticket of this lane at a time")
    p.add_argument("--depends", type=int, metavar="N", help="do not start before ticket N is done")
    p.add_argument("--deadline", type=float, help="hours")
    p.set_defaults(fn=cmd_add)

    p = sp.add_parser("ls", help="queue overview"); p.add_argument("--all", action="store_true"); p.set_defaults(fn=cmd_ls)
    p = sp.add_parser("show", help="ticket detail"); p.add_argument("id", type=int); p.add_argument("--events", type=int, default=20); p.set_defaults(fn=cmd_show)
    p = sp.add_parser("note", help="add a note / extra request to a ticket"); p.add_argument("id", type=int); p.add_argument("text")
    p.add_argument("--now", action="store_true", help="stop the current run and restart with this note")
    # who is talking. `user` is the owner and outranks everything; an assistant writing on his
    # behalf says so, or the verifier reads its note as his and the phone quotes it back
    # to him as an order (30 Sep 2026, #57).
    p.add_argument("--from", dest="source", default="user", choices=["user", "hermes"],
                   help="who writes the note: user (the owner, default) or hermes (the chat assistant)")
    p.add_argument("--criterion", action="store_true",
                   help="also append the text to the ticket's done criteria (allowed while it runs);"
                        " the next verifier must give it a finding. Only the owner's words: refused with --from hermes")
    p.add_argument("--force", action="store_true",
                   help="with --criterion on a blocked ticket: add it as a new criterion anyway, not as the answer")
    p.set_defaults(fn=cmd_note)
    p = sp.add_parser("priority", help="which ticket the supervisor takes next")
    p.add_argument("id", type=int)
    p.add_argument("priority", type=int, nargs="?", default=1,
                   help="lower runs sooner; everything is 5 unless said otherwise")
    p.set_defaults(fn=cmd_priority)
    p = sp.add_parser("escalate", help="hand a blocked ticket's question to the owner now (push + Telegram)")
    p.add_argument("id", type=int); p.add_argument("text", nargs="?", default="")
    p.set_defaults(fn=cmd_escalate)
    p = sp.add_parser("cancel"); p.add_argument("id", type=int); p.set_defaults(fn=cmd_cancel)
    p = sp.add_parser("hold", help="put a ticket aside until `release`; a running one is stopped")
    p.add_argument("id", type=int); p.set_defaults(fn=cmd_hold)
    p = sp.add_parser("release", help="let a held ticket go on where it was")
    p.add_argument("id", type=int); p.set_defaults(fn=cmd_release)
    p = sp.add_parser("restart", help="put a stopped or finished ticket back in the queue")
    p.add_argument("id", type=int); p.set_defaults(fn=cmd_restart)
    p = sp.add_parser("edit", help="rewrite a ticket's card before somebody works on it")
    p.add_argument("id", type=int)
    p.add_argument("--title")
    p.add_argument("--goal")
    p.add_argument("--criteria", nargs="*")
    p.add_argument("--verify")
    p.add_argument("--lane", metavar="NAME",
                   help="move the ticket to this lane, or `none` to take it out of its lane (any status)")
    p.add_argument("--after", metavar="N",
                   help="do not start before ticket N is done, or `none` to drop the dependency (any status)")
    p.set_defaults(fn=cmd_edit)
    p = sp.add_parser("delete", help="take a ticket off the queue for good")
    p.add_argument("id", type=int)
    p.add_argument("--force", action="store_true", help="also drop a branch with unmerged work")
    p.set_defaults(fn=cmd_delete)
    p = sp.add_parser("resume", help="clear a usage-limit pause"); p.set_defaults(fn=cmd_resume)
    p = sp.add_parser("log", help="tail the current run's logs"); p.add_argument("id", type=int); p.add_argument("-n", type=int, default=30); p.set_defaults(fn=cmd_log)
    p = sp.add_parser("clean", help="remove a finished ticket's worktree (and, with --branch, its branch)")
    p.add_argument("id", type=int)
    p.add_argument("--branch", action="store_true", help="delete the ticket's branch too")
    p.add_argument("--force", action="store_true", help="with --branch: delete it even unmerged")
    p.set_defaults(fn=cmd_clean)
    p = sp.add_parser("orphans", help="ustabasi branches with unmerged work and no live ticket, "
                                      "and processes finished tickets left running")
    p.add_argument("--kill", action="store_true", help="stop the leftover processes of finished tickets")
    p.set_defaults(fn=cmd_orphans)
    p = sp.add_parser("leftover", help="processes a ticket left that could not be stopped; --ignore silences the nag")
    p.add_argument("id", type=int)
    p.add_argument("--ignore", action="store_true", help="stop sending the leftover nag for this ticket")
    p.set_defaults(fn=cmd_leftover)
    p = sp.add_parser("say", help="send a message into the session working right now")
    p.add_argument("id", type=int); p.add_argument("text"); p.set_defaults(fn=cmd_say)
    p = sp.add_parser("attach", help="this ticket's Claude session: how to open and talk to it")
    p.add_argument("id", type=int); p.set_defaults(fn=cmd_attach)
    p = sp.add_parser("tick", help="one supervisor pass"); p.set_defaults(fn=cmd_tick)
    p = sp.add_parser("build-lock", help="run a heavy build holding the machine-wide build lock: build-lock -- <cmd>")
    p.add_argument("--no-wait", action="store_true",
                   help=f"if another build holds the lock, run nothing and exit {buildlock.BUSY_EXIT}")
    p.add_argument("command", nargs=argparse.REMAINDER); p.set_defaults(fn=cmd_build_lock)
    p = sp.add_parser("sim", help="boot and use an iOS simulator holding the machine-wide simulator lock: "
                      "sim -- <cmd>; what it booted is shut down when <cmd> exits")
    p.add_argument("--no-wait", action="store_true",
                   help=f"if another ticket holds the simulator, run nothing and exit {simlock.BUSY_EXIT}")
    p.add_argument("command", nargs=argparse.REMAINDER); p.set_defaults(fn=cmd_sim)
    p = sp.add_parser("deliver", help="delivery status, or with a name: deliver that app again")
    p.add_argument("name", nargs="?")
    p.add_argument("--force", action="store_true",
                   help="run it even if it reports busy (the Divan daemon restarts mid-turn)")
    p.set_defaults(fn=cmd_deliver)
    p = sp.add_parser("setup", help="ask the settings config.json does not have yet")
    p.set_defaults(fn=cmd_setup)

    a = ap.parse_args(argv)
    # the first run by a person, with nothing set yet, asks once; launchd and the tests
    # have no terminal and get the default
    if a.cmd != "setup" and sys.stdin.isatty() and sys.stdout.isatty() \
            and "artifact_language" not in config.read_user():
        config.setup_artifact_language()
    try:
        a.fn(a)
    except db.NewerState as e:
        # every command, the launchd/systemd tick included, stops here with the reason and
        # exit 3 rather than a traceback, and the database is not touched
        print(f"ustabasi: {e}", file=sys.stderr)
        sys.exit(3)


if __name__ == "__main__":
    main()
