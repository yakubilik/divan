"""The queue's own lines for its owner, in the owner's language.

Everything the queue writes by itself for the person who owns it (a notification, a push, a
question it asks on his phone, a note on a board card) is a template in the tables below, in
English. A language pack overrides them:

    <lang dir>/<owner_language>/ustabasi/<area>.json     e.g. tr/ustabasi/notify.json

`<area>` is one of the tables (`notify`, `push`, `events`), the keys are the ones of that
table and the values are the same templates with the same `{slots}`. The lang dir is found the
way `daemon/divan/lang.py` finds it: `$DIVAN_LANG_DIR`, else `<divan home>/lang`, else the
machine-wide `/Users/Shared/divan/lang`, which is read only when nobody but this user or root
can change it. The queue does not import the daemon, so this is its own small reader.

A missing pack is not an error and neither is a missing key: the English template stands.
So does a pack text that names a `{slot}` the call has no value for. A pack may leave a slot
out (a language with no use for it); it may not bring one the English does not have.

What a program reads stays English whatever the pack says: the head of a notification
(`#7 ✅ title — done`: the ticket number, the emoji, the ` — ` and the bare status word),
the prefixes of the fact lines under a report (`🔀 `, `⏳ `, `🤝 `, `branch <name> · `), the
`ustabasi ...` commands, and the events the daemon or a client picks apart (`start`, `merge`,
`check`, `requeue`, `ci`). docs/ticket-notices.md is the contract for the first two groups.
Code does not translate those, so a pack cannot break them.
"""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

from . import config

#: The machine-wide copy of the packs, for every account of a shared computer
#: (`SHARED_DIR` in daemon/divan/lang.py).
SHARED_DIR = Path(os.environ.get("DIVAN_SHARED_LANG_DIR", "").strip() or "/Users/Shared/divan/lang")

_CODE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
_SLOT = re.compile(r"\{(\w+)\}")

# ---------------------------------------------------------------- English

#: What reaches the owner as a message: Telegram, the inbox and the chat that follows a ticket.
NOTIFY = {
    # the block / failure message and its reminders (notify.escalation_message)
    "reminder": "reminder {n}/{max}",
    "reminder_open": "reminder {n}",
    "unanswered": "{waiting} unanswered",
    "answer": "Answer: ustabasi note {id} \"...\"",
    "detail": "Detail: ustabasi show {id}",
    "no_detail": "(no detail)",
    "no_detail_recorded": "(no detail recorded)",
    "more": "(+{n} more)",
    "delayed": "delayed, first written {when} (no network then):",
    # a ticket that finished
    "done_tail": "{commits} commit · {where}",
    "done_worktree": "worktree {path}",
    "done_worktree_removed": "worktree removed, branch kept",
    "merge_delivery_queued": "📦 {name} delivery queued; one build once the other tickets are in.",
    "merge_checkout_was_busy": "the main checkout was busy; the merge went through once it was free.",
    "merge_network_was_down": "the network was down; the merge went through once it was back.",
    "merge_settled": "ustabasi resolved the conflict with {base} itself (merge round {round}), nobody waited.",
    "hand_merged": "merged by hand ({sha}), closed.",
    "kept": "not merged ({why}): branch {branch} kept, not merged and not pushed",
    "kept_comparison": "comparison run",
    "kept_no_merge": "no merge allowed",
    # a question about a merge that did not happen (supervisor._merge_ask)
    "merge_ask": "This work is done and checked but could not be added to the main code: {why}. Shall I add it?",
    "merge_why_uncommitted": "part of the work was left uncommitted",
    "merge_why_dirty": "the main checkout has someone else's uncommitted changes, not this ticket's",
    "merge_why_middle": "the project was in the middle of combining other work",
    "merge_why_branch": "the project was on another branch at the time",
    "merge_why_conflict": "another piece of work changed the same places and the two conflict",
    "merge_why_conflict_tried": "another piece of work changed the same places and the two conflict, and my "
                                "own try at resolving it failed",
    "merge_why_check": "the check failed after combining it with newer main changes",
    "merge_why_other": "something went wrong while adding it",
    # a ticket out of rounds, and a verifier that skipped criteria
    "ceiling_stuck": "{rounds} rounds tried, the verifier still does not pass it",
    "ceiling_choice": "Shall I accept it like this, run one more round, or cancel it?",
    "coverage_ask": "The verifier passed the work but twice never looked at the items below. "
                    "Shall I accept it like this, or have it checked once more?",
    "ceiling_hits": "This ticket does not fit in one round: round {round} ran out of the {minutes}-minute "
                    "ceiling {hits} times, about {hours} hours of worker time, and is still not finished.\n\n"
                    "Answering this will not help — the card is too big. Split it into smaller tickets "
                    "(a lane with depends_on) and cancel this one, or say which part of it to keep.",
    "verifier_crashed": "verifier crashed repeatedly; needs a human look",
    "no_questions": "- (worker did not say what it needs)",
    "triage_solved": "Triage solved: {what}",
    # an account that cannot sign in
    "auth_fix_gemini": "a new Google sign-in in Divan",
    "auth_fix_claude": "`claude /login`",
    "auth_gemini_waits": "🔑 account {used} was signed out and no other Gemini account is free; this ticket's "
                         "{stage} runs on a Gemini model, so it waits (the other tickets carry on). "
                         "{used} needs {fix}.",
    "auth_pinned_waits": "🔑 account {used} was signed out; this ticket is pinned to {used}, so its {stage} "
                         "waits until {until} while the other tickets carry on. {used} needs {fix}.",
    "auth_moved": "🔑 account {used} was signed out (OAuth expired). The queue moved to {next} ({stage} "
                  "carries on). {used} needs {fix}; the queue tries it again every {minutes} minutes.",
    "auth_paused": "🔑 account {used} was signed out (OAuth expired) and no other account is free. The queue "
                   "is paused until {until}, then tries again; {used} needs {fix}.",
    # a usage limit
    "limit_five_hour": "five-hour limit",
    "limit_weekly": "weekly limit",
    "limit_unknown": "limit",
    "limit_wait": "⏸ {what} on account {used} until {until}; that is under half an hour, so the queue waits "
                  "instead of switching accounts ({stage} carries on in the same session).",
    "limit_moved": "the queue moved to {next} ({stage} carries on, no answer needed).",
    "limit_moved_gemini": "no Claude account is free, so the queue moved to Gemini ({next}): {stage} carries on "
                          "there{session} and goes back to Claude when an account is free, no answer needed.",
    "limit_from_session": " from the Claude session",
    "limit_switched": "⏭ {what} on account {used} (until {until}); {moved}",
    "limit_own_model": "⏸ {what} on Gemini account {used} (until {until}). Its {stage} runs on {model}, so "
                       "this ticket waits for a Gemini account; the other tickets carry on (no answer needed).",
    "limit_pinned": "⏸ {what} on account {used} (until {until}). This ticket is pinned to {used}, so its "
                    "{stage} waits for {used}; the other tickets carry on (no answer needed).",
    "limit_all": "⏸ Every account is limited ({used}: {what}). The queue is paused until {until} ({stage} "
                 "will be tried again, no answer needed).",
    # the machine
    "load_busy": "the machine is too loaded to finish its check: it ran out of time {n} times (last load "
                 "{load}, {cores} cores) with no failing test. The code is not at fault; it is tried again "
                 "by itself once the load drops.",
    "leftover_cleared": "the left-behind processes are gone, no more messages about them.",
    "leftover": "{n} process(es) left behind that I could not stop. Look soon:",
    "leftover_more": "- (+{n} more: ustabasi leftover {id})",
    "leftover_kill": "Kill: kill -9 {pids}",
    "leftover_silence": "Silence: ustabasi leftover {id} --ignore",
    "held": "{folder}: {n} finished ticket(s) waiting to merge ({ids}); {what}.\nOnce they are committed or "
            "removed, the merge I try every minute goes through by itself; I do not touch the files.",
    "held_reminder": "🔒 reminder — ",
    "held_title": "{folder}: waiting to merge",
    "held_files": "the main checkout has uncommitted changes (not the tickets', in the main checkout): "
                  "{files}{more}",
    "held_more_files": " (+{n} more files)",
    "held_branch": "the main checkout is on another branch: {rest}",
    "held_middle": "the main checkout is in the middle of a {rest}",
    "held_other": "the main checkout has uncommitted changes in files the merge would change (in the main "
                  "checkout)",
    # CI after the push
    "ci_red": "pushed to {base} but CI is red: {names}. The work counts as done; CI needs a look.",
    "ci_red_local": "pushed to {base} but CI is red: local `{cmd}` ({word}; ran locally: {why}). The work "
                    "counts as done; CI needs a look.\nlog: {log}",
    "ci_covering": " (covering {what})",
    "ci_commits": "commits {range}",
    "ci_failure": "failed",
    "ci_cancelled": "cancelled",
    "ci_timed_out": "timed out",
    "ci_startup_failure": "could not start",
    # a local CI run that covered only commits pushed to main outside the queue
    "ci_red_outside": "{branch} of {repo} is red after commits pushed outside the queue ({range}): local "
                      "`{cmd}` {word} (ran locally: {reason}). No ticket of the queue landed them; CI needs "
                      "a look.\nlog: {log}",
    # what the queue's Hermes is asked to look at when no ticket is the reason
    "base_red": "{base} is red by itself, not through a ticket (seen by the check of #{id}): {what}\nrepo: {repo}",
    "flaky": "failed and then passed alone, again and again in the last {days} days: {what}\nrepo: {repo}",
    "jam": "nothing has moved for {minutes} minutes and {n} ticket(s) could run: {ids}",
    "ci_outside_commits": "Pushed outside the queue:",
    # the reminders that stop, the daily digest and a deadline
    "last_call": "{why}, no more reminders.",
    "last_call_how": "When ready: ustabasi note {id} \"...\"  ·  to drop it: ustabasi cancel {id}",
    "last_call_age": "unanswered for {hours} hours",
    "last_call_count": "{n} reminders unanswered",
    "digest": "⛔ {n} ticket(s) waiting for an answer: {who}",
    "digest_title": "tickets waiting",
    "deadline": "deadline passed, still {status} ({stage} r{round}).",
    # deliveries of an app
    "delivery_busy": "⏳ {name} delivery has been waiting {hours} h: {why}.\nI keep waiting. To force it now:",
    "delivery_done": "📦 {name} {done}",
    "delivery_done_text": "installed on the phone",
    "delivery_not_installed": "📦 {name} build ready, not installed on the phone: {why}",
    "delivery_mixed": "📦 {name} build ready: {installed}, {not_installed}",
    "delivery_on": "installed on {device}",
    "delivery_not_on": "not on {device}: {why}",
    "delivery_failed": "✖ {name} build failed ({why}). The tickets stay done and merged.\nlog: {log}",
    "delivery_retried": "📦 {name} installed on the phone: {names}",
    "delivery_by_hand": "asked by hand",
    # the disk and the battery
    "disk": "💾 Disk full for {hours} h: {free} GB free (line {limit} GB). I start no new work; the running "
            "work carries on.",
    "disk_freed": "I deleted my own leftovers ({size}); not enough.",
    "disk_biggest": "The biggest:",
    "disk_room": "Once there is room, the queue carries on by itself.",
    "disk_critical": "🚨 Disk critical: {free} GB free (critical line {critical} GB). I start no new work and "
                     "leave the running work alone.",
    "disk_grew": "What grew most while the disk filled:",
    "disk_none_grew": "None of the running tickets grew measurably (worktree, simulator, DerivedData, builds); "
                      "the space goes to something else. The biggest:",
    "disk_tmp": "What the tickets wrote to /tmp:",
    "battery_back": "🔌 Mac back on power ({pct}%) after {mins} min on battery.",
    "battery_back_title": "Mac back on power ({pct}%)",
    "battery_not_charging": "🔋 Mac not charging for {mins} min, battery {pct}%. Check the charger; below "
                            "{floor}% I start no new work.",
    "battery_not_charging_title": "Mac not charging ({pct}%)",
    "battery_low": "🪫 Mac battery {pct}%, on battery for {mins} min. I start no new work; {running} "
                   "ticket(s) still running will stop halfway if it runs out.",
    "battery_low_title": "Mac battery {pct}%",
}

#: What a push says about a ticket beyond its number and title, by the kind of notification
#: (`notify.PUSH_LINE`); a kind without a line here is pushed as its own name.
PUSH = {
    "blocked": "waiting for an answer",
    "failed": "waiting for an answer",
    "reminder": "still waiting for an answer",
    "done": "done",
    "limit": "queue paused",
    "auth": "an account was signed out, /login needed",
    "deadline": "deadline passed",
    "deadman": "the supervisor went quiet",
    "delivered": "app delivered",
    "delivery_failed": "app build failed",
    "disk": "disk almost full, queue waiting",
    "ci": "CI red after the push",
    "leftover": "a process was left behind, answer soon",
    "leftover_cleared": "the left-behind processes are gone",
    "load": "the machine is too loaded to finish a check",
    "battery": "",                 # the title says it all: "Mac not charging (88%)"
    "checkout_held": "finished work is waiting to merge",
    "last_call": "no more reminders",
    "digest": "tickets are waiting for an answer",
    "delivery_busy": "app delivery is waiting",
}

#: The lines of a ticket's log that the ticket page and the board card draw and that no
#: program picks apart: a step's note on the board, the line under a ticket's title.
EVENTS = {
    "grace": "{stage} hit {minutes} min; asked to wrap up",
    "command_killed": "hung command killed after {minutes} min: {command}",
    "stuck": "{stage} {why}; killed",
    "stuck_silent": "no output for {minutes} min and nothing running",
    "stuck_over": "exceeded {minutes} min (+{grace} min grace)",
    "crash_vanished": "{stage} process vanished without exit code",
    "crash_no_verdict": "verifier exited {code} without verdict",
    "crash_no_report": "worker exited {code} without a report: {what}",
    "ceiling": "round {round} ran out of clock {hits}x",
    # The panel reads the clock time out of these two (`until` in web/src/lib/work.ts): the first
    # `HH:MM` of the line, with its `dd.mm` date in front when it has one. A pack keeps it first.
    "waiting": "worker is waiting {minutes}m (until {until}): {why}",
    "limit_wait": "account {used} {what} until {until}; waiting it out",
    "limit_switch": "account {used} {what} until {until}; switching to {next}",
    "limit_own": "account {used} {what} until {until}; {stage} runs on {model}, so it waits for a Gemini account",
    "limit_pinned": "account {used} {what} until {until}; pinned to {used}, so it waits while other tickets run",
    "limit_all": "all accounts limited ({what} on {used}), queue paused until {until}",
    "deadline": "deadline passed, still not done",
    "reminder": "{n}/{total}, unanswered for {waiting}",
    "reminder_device": " (needs a device: the only reminder)",
    "last_call": "reminders over ({why}); said so and stopped",
    "cancelled": "by user",
    "restarted": "by user",
    "held": "by user",
    "released": "by user",
    "escalated": "handed to the owner",
    "escalated_unsent": " (no path took it)",
}

TABLES = {"notify": NOTIFY, "push": PUSH, "events": EVENTS}

# ---------------------------------------------------------------- reading a pack

_cache: dict[Path, tuple[float, dict]] = {}


def lang_dir() -> Path:
    """Where the packs are: `$DIVAN_LANG_DIR`, else `<divan home>/lang`, else the machine-wide copy."""
    env = os.environ.get("DIVAN_LANG_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    home = config.DIVAN_HOME / "lang"
    return home if home.is_dir() else SHARED_DIR


def _closed(path: Path) -> bool:
    """Whether nobody but this user or root can change `path` and the folder it is in."""
    try:
        return all(not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and st.st_uid in (0, os.getuid())
                   for st in (path.parent.stat(), path.stat()))
    except OSError:
        return False


def _read(path: Path) -> dict:
    """One pack file as a dict; {} when there is none, it is not a JSON object, or it is in the
    machine-wide folder and somebody else could have written it. Read again when it changes,
    so a corrected pack needs no restart of a long-lived process."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    data: object = {}
    if SHARED_DIR not in path.parents or _closed(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    data = data if isinstance(data, dict) else {}
    _cache[path] = (mtime, data)
    return data


def pack(area: str, lang: str) -> dict:
    """The pack of one area in one language: `<lang dir>/<lang>/ustabasi/<area>.json`. {} for
    English, for anything that is not a language code, and where there is no such pack."""
    code = str(lang or "").strip()
    code = code.strip().lower()
    if not _CODE.match(code) or code == "en" or area not in TABLES:
        return {}
    return _read(lang_dir() / code / "ustabasi" / f"{area}.json")


def owner_language() -> str:
    """The language the queue talks to its owner in (config `owner_language`)."""
    return str(config.load().get("owner_language") or "")


def fill(text: str, values: dict) -> str:
    """`text` with each `{slot}` replaced; KeyError when it names one `values` lacks."""
    return _SLOT.sub(lambda m: str(values[m.group(1)]), text)


def say(key: str, lang: str | None = None, **values) -> str:
    """The line `key` (`area.name`) in the owner's language, or in `lang`, with its slots filled.
    The English template when the language has no pack, no such key, or a text that does not
    fit the values."""
    area, _, name = key.partition(".")
    english = TABLES[area][name]
    said = pack(area, owner_language() if lang is None else lang).get(name)
    for text in (said, english):
        if isinstance(text, str):
            try:
                return fill(text, values)
            except KeyError:
                continue
    return english


def has(key: str) -> bool:
    """Whether `key` (`area.name`) is a line of the tables."""
    area, _, name = key.partition(".")
    return name in TABLES.get(area, {})
