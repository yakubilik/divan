"""Configuration: defaults, overridable by config.json and environment."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
# The default is the one Divan's reader (daemon/divan/ustabasi.py) looks in, so a queue and
# the screens that show it agree without either being told. Set USTABASI_STATE_DIR for both
# to keep the state anywhere else.
STATE_DIR = Path(os.environ.get("USTABASI_STATE_DIR", Path.home() / "projects" / ".ustabasi"))
# Divan's own home (DIVAN_HOME, as the daemon reads it): its database and config.toml
DIVAN_HOME = Path(os.environ.get("DIVAN_HOME") or Path.home() / ".divan").expanduser()
CONFIG_FILE = Path(os.environ.get("USTABASI_CONFIG", REPO_DIR / "config.json"))


def divan_python(checkout: Path) -> Path | None:
    """The interpreter of the Divan daemon in `checkout`, or None: daemon/.venv312 as the
    developer set-up makes it (CONTRIBUTING.md), else daemon/.venv as `install.sh` and the
    shared-computer set-up (ops/people) do."""
    for name in (".venv312", ".venv"):
        python = checkout / "daemon" / name / "bin" / "python"
        if python.exists():
            return python
    return None


# the interpreter of the Divan daemon beside this copy
_DIVAN_PY = divan_python(REPO_DIR.parent)

DEFAULTS = {
    # the language of everything that lands in git: commit messages, merge messages, code
    # comments, notes written into a repo. A ticket's title is the owner's and stays out of
    # git: the branch slug is folded to ASCII (db.slugify) and the merge commit names the
    # worker's first commit (supervisor.merge_message). Turkish titles once put Turkish into
    # the public Divan history through `Merge ustabasi #N: <title>`.
    "artifact_language": "en",
    # the language of what the owner reads: pushes, notifications, escalations, the questions
    # a triage or lead session asks, the worker's and the verifier's summaries, ticket titles.
    # What the agents write follows it by their prompts; the queue's own lines are English
    # templates (words.py) worded from the language pack `<lang dir>/<code>/ustabasi/*.json`.
    # Unset here, Divan's own `language` (config.toml at `divan_config`) is used, and English
    # without that.
    "owner_language": "en",
    # extra words (regular expressions) that make a blocked question the owner's alone, beside
    # the English keys/money/billing list in supervisor.OWNER_ONLY_WORDS: the same words in the
    # language the owner answers in. Such a question skips triage.
    "owner_only_words": [],
    # the shell a verify_cmd or a string delivery `cmd` runs in, with -lc; "" picks /bin/zsh,
    # then /bin/bash, then /bin/sh, whichever exists first (supervisor.login_shell)
    "shell": "",
    # how many tickets may be in a running stage at the same time
    "slots": 1,
    # whether a finished stage wakes a pass itself instead of waiting for the timer
    # (wrap.py `_nudge`). On, everywhere that is not a test: the timer is then only the
    # sweep for what a nudge cannot cover. Off makes the queue move on ticks alone,
    # which is what a test wants when it is asserting the state between two passes.
    "nudge": True,
    # rights every ticket gets; a card's "allowed": [...] adds to this list, and "no-merge" in it
    # takes "merge" away (supervisor.ticket_allowed).
    # "merge": after the independent verifier passes, the supervisor merges the ticket branch into
    #          base_branch in the main checkout (plain git, no LLM); "push": then pushes base_branch.
    "default_allowed": ["merge"],
    # per-command watchdog for worker/verifier runs: when one open tool command (an ACTIVE
    # agy run_command step, or an open Claude Bash tool_use with no tool_result) runs longer
    # than this, only that command's process tree (browsers included) is killed so the tool
    # call returns an error and the session carries on (#182, 14 Dec 2026: a headless Chrome
    # screenshot script hung in ACTIVE for 20 min; a spinning one would have burned CPU until
    # the 180-minute ceiling). Negative or null turns it off.
    "command_timeout_minutes": 10,
    # the longer per-command allowance for a command matching the card's verify_cmd or a
    # known test/build runner (scripts/check.sh, scripts/test.sh, pytest, npm test,
    # xcodebuild, playwright, ustabasi build-lock, and their equivalents)
    "long_command_timeout_minutes": 45,
    # last-resort whole-run kill: a worker/verifier/triage run whose output log has not
    # changed for this long AND whose process group is under idle_cpu_percent (with no active
    # command still within its allowance) is killed and restarted
    "stale_minutes": 15,
    # a run is only silent-killed when its process group is this idle, in summed %CPU
    "idle_cpu_percent": 8.0,
    # soft ceiling per stage run, minutes: the run is asked to wrap up, not killed
    "max_runtime_minutes": {"worker": 180, "check": 45, "verifier": 30, "triage": 30,
                            "delivery": 120, "local_ci": 120},
    # how long a run gets to commit and report after being asked to wrap up, before the
    # hard kill. Killing a worker mid-work throws the work away, so it is the last resort.
    "grace_minutes": 25,
    # how many times one round may run out of clock before the card itself is the problem.
    # #5 ("test every screen and button") hit the 180-minute ceiling four times over 876
    # minutes, cost ~$180 of opus and was cancelled by hand: the loop had no exit.
    "max_ceiling_hits": 2,
    # worker -> check -> verifier loop repeats at most this many times before escalating
    "max_rounds": 3,
    # same stage crashing (no result) this many times -> failed
    "max_crashes": 2,
    # no new worker/check/verifier/triage run starts while the volume holding the worktrees
    # has less free space than this, in GB; runs already under way are left alone. On
    # 1 Oct 2026 #80 died of ENOSPC mid-run: the disk filled under it and the round was lost.
    # Closing sends nothing; 30 min into an episode the queue frees what it owns, 2 h in the owner
    # is told once what holds the space (supervisor.disk_gate, #284).
    "min_free_gb": 5,
    # once per disk episode, the first pass free space is under this (GB), the owner gets a second
    # push: the free space then and the running tickets that grew most since the episode
    # began, with the /tmp folders they wrote to over 500 MB (night watch A42, 17 Oct 2026:
    # 4.8 GB at the one push, 0.6 GB an hour later under four workers, and nobody heard).
    # Nothing is stopped for it. 0 turns it off.
    "disk_critical_gb": 2,
    # the Mac's own disk cleaner, started the moment the gate closes and again at the critical
    # push instead of at its next hourly turn: on 4 Nov 2026 a chat's build took the disk from
    # 7.5 to 2.0 GB in 14 min and the gate stayed shut 76 min. Cleaning is the
    # cleaner's job, not the chats'. Fire and forget; empty is off. For example
    # ["launchctl", "kickstart", "gui/501/com.example.disk-cleaner"].
    "disk_cleaner_cmd": [],
    # Docker at the 30-minute cleanup (supervisor._docker_cleanup): the build cache, images
    # whose repository starts with a `disk_docker_pushed` prefix (they live in a registry)
    # and dangling images; a running container's image stays. On 9 Nov 2026 one project's
    # image builds filled the disk again a day after a hand prune. Off by default; a prefix
    # looks like "123456789012.dkr.ecr.".
    "disk_docker_prune": False,
    "disk_docker_pushed": [],
    # night watch A65 (28 Oct 2026): the Mac ran on battery from 21:03 to ~07:39, died, and
    # was off until 09:46 with nobody told. After `battery_tell_minutes` on battery the owner gets
    # one push; at `battery_min_percent` or below nothing new starts (running stages carry on)
    # and he gets a second one. 0 turns either off (supervisor.battery_gate).
    "battery_tell_minutes": 10,
    "battery_min_percent": 20,
    # a worker or check run starts only while the one-minute load average is under this many
    # per core, and only while a run of the queue's own is already going (supervisor.load_gate):
    # on 25 Oct 2026 `slots` was 8 on an 8-core, 16 GB Air at load 17/24/26, and most of the
    # week's red checks were suites timing out under it, each costing a worker round. Verifier
    # and triage runs are not held. 0 turns it off.
    "max_load_per_core": 2.0,
    # work that could run, nothing holding it, and nothing moved for this long: Hermes is woken,
    # once until something moves again (supervisor._check_jam). 0 turns it off.
    "jam_minutes": 120,
    # a check killed at its ceiling with no failing test in its output while the one-minute load
    # per core was over `max_load_per_core` is the machine's problem, not the work's: it goes
    # back to the check stage without counting toward max_crashes, any number of times, and
    # never sends a FAILED/blocked push or starts reminders (supervisor._check_killed_on_load).
    # Night watch A23, 25 Oct 2026: 35 such kills, five "check stuck 3x" FAILED pushes for
    # correct code. A ticket that hits this more than this many times sends one plain push, once
    # per ticket, saying the Mac is too loaded to finish its check. 0: never pushes.
    "clock_kill_quiet_max": 6,
    # the machine-wide check lock: at most this many mechanical checks (verify_cmd runs) at a
    # time, the rest wait queued in their check stage with their clock not started and show
    # in `ls` as "check waits for #N" (supervisor.check_lock_wait). The load gate only holds
    # new starts; on 25 Oct 2026 four suites started at load 13-16 on 8 cores and slowed each
    # other past the 45-minute ceiling again and again. Verifier and triage runs never take
    # it. A holder whose process is gone frees it on the next pass. 0 turns it off.
    # Mobile-app checks only (supervisor.is_mobile_check; the owner, 27 Oct 2026): a check whose
    # repo is an Expo/React Native or iOS app, or whose verify_cmd runs xcodebuild/expo/eas.
    # Web, backend and python checks run in parallel, never wait here and never hold it.
    "max_parallel_checks": 1,
    # a suite and a heavy build are the same load: a queued check does not start while a build
    # holds the build lock ("check waits for a build" in `ls`, its clock not started), and a
    # build that got the lock waits for a running check to finish first, at most
    # `build_waits_for_check_minutes`, then builds anyway (0: never waits). A build run by a
    # check's own verify_cmd never waits for that check. On 25 Oct 2026 two xcodebuilds under
    # two suites took the Mac to load 36 and the checks were killed with no red test.
    "checks_wait_for_builds": True,
    "build_waits_for_check_minutes": 60,
    # when a usage/rate limit is detected, pause the whole queue for this long
    "limit_pause_minutes": 30,
    # a limited account whose window reopens within this many minutes is worth waiting for:
    # switching accounts costs a session move, waiting half an hour costs nothing but time
    "limit_wait_minutes": 30,
    # an account that cannot sign in (OAuth expired, logged out) is set aside for this long
    # and then tried again: nothing tells the queue when somebody has run /login, and a
    # failed sign-in costs thirty seconds and no tokens
    "auth_retry_minutes": 30,
    # a run that could not sign in first holds its ticket this long and tries the same account
    # again; only a second failure benches the account and sends the /login message. 0 = off.
    "auth_second_try_seconds": 45,
    # The Divan daemon's database. Every limits row it writes for a sign-in (`limits.at`) came
    # from a request that signed in, so a newer one than an account's `auth_lost` means the
    # account is back; the tick clears the flag (night watch A89, 6 Nov 2026: `ls` said "main
    # needs /login" for 35 h while chats ran on it, because no ticket ran to prove it). "" = off.
    "divan_db": str(DIVAN_HOME / "db.sqlite"),
    # Pre-flight Claude usage threshold read from `divan_db` `limits` (0..1; 0 disables).
    # Any Claude account whose active five-hour or seven-day window is rejected or at/above
    # this utilization is skipped before starting a run so tickets pick a subscription with
    # headroom instead of stopping mid-way.
    "claude_limit_threshold": 0.90,
    # a finished ticket whose merge finds the main checkout busy (uncommitted changes, another
    # branch checked out) retries on every tick for this long before anybody is told: the
    # checkout is usually somebody's chat mid-commit, and #105 sat red 18 minutes for that
    "merge_retry_minutes": 30,
    # the automatic merge-only round runs in a new, small Claude session whose prompt carries the
    # conflict (prompts.merge_round_prompt), not in a resume of the ticket's own session. Night
    # watch A46 (19 Oct 2026): #376's merge rounds were 8-12 turns each and still cost ~$10 apiece,
    # all of it re-reading 100M+ tokens of the worker's history. False restores the resume.
    "merge_round_fresh_session": True,
    # how much of each side's diff (base since the fork, branch since the fork, conflicting files
    # only) that fresh session is shown, in chars
    "merge_round_diff_chars": 40000,
    # repos (keyed by the main checkout, like default_lane) whose round after a failed verifier
    # or failed mechanical check starts the same kind of fresh session: the card, the failure
    # note, the branch diff against the base (merge_round_diff_chars) and the worker's last
    # report, instead of a resume of the ticket session. Night watch A44 (20 Oct 2026): #399 r3
    # fixed a one-line structure warning in 3 turns for +$8.8 by resuming a 115M-token session.
    # One fresh attempt per failure: when that round fails or blocks, the next resumes as before.
    # Empty by default; for example {"/path/to/content-repo": true}.
    "fresh_round_after_failure": {},
    # in those same repos, a worker run that only follows up on the ticket session -- a criteria
    # bounce, the answer to a block (triage's or the owner's), the wake-up after a `waiting` park --
    # also starts fresh with the same handoff (card, notes since the last report, branch diff,
    # last report) when the ticket session's last run read more than this many cached tokens
    # (its result's usage.cache_read_input_tokens). Night watch A52 (24 Oct 2026): ten
    # shop-content resumes of <=30 turns cost $15-98 each, $593 in all, each re-reading an
    # 80-128M-token session. Below it, or in other repos, the follow-up resumes as before; a
    # fresh follow-up that blocks or crashes, or whose round then fails the check or the
    # verifier, hands the next run back to the ticket session. 0 turns it off.
    "fresh_followup_cache_tokens": 40_000_000,
    # after a merge the ticket pushed, how long the CI runs of that commit are watched (one
    # `gh run list` a tick, never a wait inside one) before the watch gives up on the ones
    # still running. Night watch A10 (10 Oct 2026): a push that broke CI went unnoticed,
    # because nothing ever looked at the run after the ticket said done.
    "ci_watch_minutes": 45,
    # repos whose pushed merges are not watched on GitHub, by their main checkout: a repo whose
    # whole merge gate runs here before the merge, when GitHub's runs are not wanted (8 Dec
    # 2026: Actions stopped for billing and every merge of navi rang red with nothing wrong)
    "ci_watch_skip": [],
    # the GitHub CLI the CI watch asks; when it is not installed the watch is skipped
    "gh_bin": "gh",
    # per-repo full CI command run on this machine when GitHub Actions cannot run a pushed
    # commit's CI (no run appears in `ci_watch_minutes`, a run ends `startup_failure`, or
    # GitHub refuses to start jobs for billing/spending limit), keyed by the repo's main
    # checkout like `default_verify_cmd`. A value is a shell command string (`"make ci"`), an
    # argv list, or `{"cmd": "make ci", "only": true}` (`only` skips GitHub and always runs
    # locally; `local_ci_only` below says the same). Runs in a throwaway worktree detached at
    # the pushed commit, never in the live checkout, coalesced to one run per repo at a time on
    # the newest pushed commit, gated by disk/battery/load/slots after ticket starts and under
    # `nice`, with one quiet-machine retry when Docker/stack infra fails before any test runs.
    "local_ci": {},
    # repos (by main checkout) whose pushed merges always run `local_ci` here without asking
    # GitHub Actions first; equivalent to `"only": true` on the repo's `local_ci` entry
    "local_ci_only": [],
    # per-repo command run in a ticket's worktree right after the base was merged into its
    # branch, whether that merge conflicted or not, keyed by the main checkout like
    # `default_verify_cmd`; `{base}` in it is the base's merged commit. It settles what a script can (two
    # branches that took the same next number, a generated file both wrote) and commits. A
    # conflict it settles costs no worker round; anything else goes on as without it. 24 Dec
    # 2026: 78 of 261 merges of navi's main conflicted, most of them over exactly that.
    # For example {"/path/to/repo": "python3 scripts/settle-merge.py --main {base}"}.
    "settle_merge": {},
    # how often the remote main (`git ls-remote origin refs/heads/main`) of each repo with
    # `local_ci` is looked at for commits pushed outside the queue (Divan chats, a local
    # session, another machine); negative turns the look off. On 22 Dec 2026 nineteen commits
    # chats pushed to navi's main never ran `make ci`: only a ticket's landing queued it.
    "outside_push_check_minutes": 10,
    # how long that main must stay unchanged before its newest commit is queued for local CI,
    # so a chat pushing five commits in a row gets one run. A repo whose CI GitHub runs gets
    # the run only when GitHub could not run it (as for a ticket, within `ci_watch_minutes`).
    "outside_push_quiet_minutes": 10,
    # what simulators are listed and deleted with when a worktree goes (#268, 14 Oct 2026: the
    # simulators iOS tickets left behind took the disk from 6 to 17 GB in a day). Missing or
    # failing, it is logged once and the cleanup carries on without it.
    "xcrun_bin": "xcrun",
    # Xcode's DerivedData: folders whose info.plist WorkspacePath is inside a removed worktree,
    # or no longer exists, are deleted (#374, 19 Oct 2026: 3.2 GB of Wordgame-* for dead worktrees)
    "derived_data_dir": "~/Library/Developer/Xcode/DerivedData",
    # what the sim lock asks whether Simulator.app is running, and quits it with, when the lock
    # is released with nothing left booted and the app was not open before the lock (#375)
    "osascript_bin": "osascript",
    # where `net.up()` looks to tell a network outage from a crash: a DNS lookup and a TCP
    # connect to this host, nothing sent. Night watch A7 (10 Oct 2026): a run that died with
    # ENOTFOUND while the Wi-Fi was gone was counted as the ticket crashing.
    "net_probe_host": "api.anthropic.com",
    "net_probe_port": 443,
    # defaults; a ticket may override per role via card.models = {"worker": "sonnet", ...}
    # the verifier is also the change's only code review before it merges (nobody else reads
    # the diff), so it runs on the same model as the session that wrote the code (23 Dec 2026,
    # the owner's call; it was sonnet, judging only the card's list)
    "models": {"worker": "opus", "verifier": "opus", "triage": "opus"},
    # Claude Code's --effort for every run (low, medium, high, xhigh, max). Empty leaves the
    # flag out and Claude Code's own default applies, which put every ticket on medium while
    # the owner's chats ran xhigh (6 Dec 2026). A model without effort levels ignores it.
    "effort": "",
    # a blocked worker goes through this agent before the owner does. It is loaded by name out of
    # the account's own agents/<name>.md, so its rules stay in one place; when the account does
    # not have it, the block is escalated the old way instead.
    "triage_agent": "hermes",
    "model_aliases": {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-4-5-20251001"},
    "claude_bin": "claude",
    # put in front of PATH for every worker/verifier/triage run, when the directory exists.
    # #61 (30 Sep 2026) wrote Maestro flows and reported "Maestro is not installed": it is,
    # in ~/.maestro/bin, which launchd's PATH does not carry.
    "extra_path": ["~/.maestro/bin"],
    # Claude Code's Bash timeouts for worker and triage runs, put in their env as
    # BASH_DEFAULT_TIMEOUT_MS and BASH_MAX_TIMEOUT_MS. Night watch A63 (27 Oct 2026): a Bash
    # call past the 120 s default went to the background, the worker ended its turn to wait
    # for it, was told to report, and parked as `waiting` mid-work; 13 park wake-ups resumed
    # whole sessions for ~$48 of the day's $159 (#591 took three for one screenshot). 0 or
    # empty leaves the variable out, so Claude Code's own default applies.
    "bash_default_timeout_ms": 600_000,
    "bash_max_timeout_ms": 1_800_000,
    # paths symlinked from a repo's main checkout into every new worktree of it, relative to
    # the repo root. #138, #142 and #143 (Oct 2026) each failed the check with exit 127: the
    # worktree had no daemon/.venv312, and the workers built one by hand or linked it and
    # deleted the link again before reporting. A path is only linked when the main checkout
    # has it and git ignores it there (supervisor._link_worktree).
    # Empty by default; for a Divan checkout it is
    # {"/path/to/divan": ["daemon/.venv312", "app/node_modules", "web/node_modules"]}.
    "worktree_links": {},
    # the verify_cmd a ticket gets when it is filed on one of these repos without one, keyed
    # by the repo's main checkout. It runs in the ticket's worktree. Night watch A23 (16 Oct
    # 2026): ustabasi's own suite run one module after another was killed at the 45-minute
    # check ceiling seven times with no failing test; scripts/test.sh runs it six at a time.
    # Empty by default; for a Divan checkout {"/path/to/divan": "sh ustabasi/scripts/test.sh"}
    # would make the queue's own suite the default check.
    "default_verify_cmd": {},
    # the lane a ticket gets when it is filed on one of these repos without one, keyed by
    # the repo's main checkout like default_verify_cmd. An explicit lane wins, and so does an
    # explicit "no lane" (`"lane": null` / `"lane": "none"`). Empty by default; for example
    # {"/path/to/repo": "content-batch"}.
    "default_lane": {},
    # Builds that put a repo's merged work on a device, run by the supervisor rather than by
    # a worker (supervisor "deliveries" section). On 9 Oct 2026 #176 and #185 each ran a full
    # Release xcodebuild of the Divan app at the same time and the load reached 73 on 8 cores.
    # Now a merge that touches `paths` marks the delivery pending, and `cmd` runs once, in the
    # main checkout on `branch`, when no other ticket touching those paths is still under
    # way: one build covers the whole batch. A line `INSTALL-PENDING: <why>` in its output
    # means it built but could not install (the phone was unreachable); that is reported,
    # not counted as a failure. `cmd` is a list (argv) or a string (run by `shell` -lc).
    # `build_dir`: where `cmd` keeps its output between runs (derived data, the last app);
    # the disk gate's cleanup never deletes it, only what is older beside it in builds/.
    # One repo may have several deliveries; a merge marks each whose `paths` it touches.
    # A line `DELIVERY-BUSY: <why>` (exit 75) means it may not run yet: it is retried every
    # `retry_minutes` (default 5) and one push asks the owner after 2 hours of that.
    # `install_cmd`: installs the kept build again without building (night watch A39, 16 Oct
    # 2026: three deliveries ended "phone unreachable" and nothing retried until the next
    # merge). While the last delivery is installed-pending, it runs every
    # `install_retry_minutes` (default 10) when no build holds the build lock; a failed try
    # is silent, a successful one sends one push naming every ticket it put on the phone.
    # Empty by default: a delivery is a machine's own (its phone, its signing team). Divan's
    # app and daemon have scripts in bin/ for one; docs/ustabasi.md shows the entries.
    "deliveries": [],
    # How long a pending delivery waits for the tickets still under way on its paths, counted
    # from the merge of the oldest pending ticket; past it the delivery starts with what is
    # merged, and the ones not waited for get a delivery of their own when they merge. Night
    # watch A40 (19 Oct 2026): the Wordgame app waited 15 h for #348 while eight merged fixes
    # sat off the phone. A delivery may set its own `max_wait_minutes`.
    "delivery_max_wait_minutes": 60,
    # What the disk gate's one message names when the disk has stayed full for 2 hours
    # (#284): each place with its size, biggest first, and what the owner could delete there.
    # Only measured, never deleted from here: the queue deletes only its own things
    # (supervisor.disk_cleanup, Docker's rebuildable leftovers too with disk_docker_prune),
    # disk-cleaner the shared caches. "{state}" is the state dir.
    "disk_report": [
        {"label": "iOS simulators (CoreSimulator/Devices)",
         "path": "~/Library/Developer/CoreSimulator/Devices",
         "hint": "delete the simulators you do not use: xcrun simctl delete unavailable / Xcode > Devices"},
        {"label": "Xcode DerivedData", "path": "~/Library/Developer/Xcode/DerivedData",
         "hint": "all of it can go, Xcode rebuilds it"},
        {"label": "ustabasi builds/", "path": "{state}/builds",
         "hint": "the last delivery's build and its Xcode cache (dd); "
                 "the queue deletes the cache when the disk fills, the build stays"},
        {"label": "ustabasi wt/ (worktrees)", "path": "{state}/wt",
         "hint": "worktrees of finished or cancelled tickets: ustabasi clean <id> (ids in the message)"},
        {"label": "Docker.raw", "path": "~/Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw",
         "hint": "the queue prunes the build cache and pushed images when the disk fills; the rest: "
                 "docker system prune or Docker Desktop > Troubleshoot > Clean / Purge data"},
        {"label": "~/Library/Caches", "path": "~/Library/Caches",
         "hint": "can be deleted by hand; apps rebuild what they need"},
    ],
    # Claude accounts in priority order. A run always uses the first account whose usage
    # limit is not currently exhausted; when one hits its limit the queue moves to the next
    # and only pauses when all of them are limited.
    # An account Divan manages is named by its Divan `label`, never by its directory: Divan
    # makes a new id whenever an account is re-added, and on 25 Nov 2026 a config.json still
    # sent two accounts to ids Divan had dropped. `supervisor.accounts` looks the directory
    # up live through a helper module (`divan_accounts_py`, a file with a
    # `usable(include_limited, config)` function); a label it does not have right now is left
    # out. A `dir` is only for an account Divan does not know.
    # Empty by default: the one account Claude Code itself uses (claude_config_dir).
    # For example [{"name": "main", "dir": "~/.claude"}, {"name": "second", "label": "Work"}].
    "claude_accounts": [],
    # Gemini accounts in priority order, run with Google's Antigravity CLI (`agy`), named the
    # same way ({name, dir} or {name, label}; a name no Claude account has). They are used only
    # while every Claude account is limited or signed out, and only those signed in with Google,
    # whose quota a Google AI subscription pays for: never an API key. The worker and the
    # verifier run there instead of the queue pausing, and the first run after a Claude account
    # is free again goes back to Claude; on each move the run reads the transcript of the session
    # the ticket leaves (the owner, 7 Dec 2026). An account whose Gemini models' 5-hour or weekly
    # bucket is spent (`agy usage`) waits for it like a limited Claude account. Triage stays on
    # Claude: it runs as a Claude agent. An account Divan added has its folder in
    # ~/.divan/accounts/gemini-<hex>, which is agy's HOME for the run.
    # A ticket may also name a Gemini model for its worker or verifier itself (card.models,
    # `ustabasi add --model gemini-4-neon-xhigh`): that role then runs only here, with that
    # model, and the ticket waits while no Gemini account is free (supervisor.gemini_role).
    "gemini_accounts": [],
    # the model (`agy --model`) a fallback run on a Gemini account gets, by role, when the
    # ticket names none of its own; empty leaves agy on its own default. The ids are agy's
    # (`agy models`), each with its thinking level, e.g.
    # {"worker": "gemini-4-neon-xhigh", "verifier": "gemini-4-neon-high"}.
    "gemini_models": {"worker": "", "verifier": ""},
    "gemini_bin": "agy",
    "divan_accounts_py": "",
    "divan_config": str(DIVAN_HOME / "config.toml"),
    # single-account setting; used only when claude_accounts is empty. Claude Code's default.
    "claude_config_dir": str(Path.home() / ".claude"),
    # extra flags applied to every claude -p call (keeps the system prompt small)
    "claude_common_flags": [
        "--mcp-config", '{"mcpServers":{}}', "--strict-mcp-config",
        "--disable-slash-commands",
        # sessions ARE persisted: a killed or limited run is resumed in the same session
        # (see supervisor._session_args) instead of starting over with no context.
        # Input is a stream so a message can be sent into a running worker (`ustabasi say`).
        "--input-format", "stream-json",
    ],
    # how "notify" reaches the owner; stdin text -> command. Empty list = print to stdout only.
    # For example a script that forwards stdin to a Telegram bot or an e-mail.
    "notify_cmd": [],
    # second, independent path: a push notification into the Divan app. Reads a JSON
    # {title, body, data} on stdin and hands it to the daemon's own Expo sender, so it must run
    # with the daemon's interpreter (its venv holds httpx and the package). Empty list disables it.
    # By default the daemon of the Divan checkout this copy lives in, when its venv is there.
    "divan_push_cmd": ([str(_DIVAN_PY), str(REPO_DIR / "bin" / "divan_push.py")]
                     if _DIVAN_PY else []),
    # a blocked/failed ticket nobody answered is re-notified: first after this many minutes,
    # then every reminder_every_minutes, at most reminder_max times. A note or a cancel ends it.
    # A question that needs a device in the owner's hand follows device_reminder_hour instead.
    "reminder_first_minutes": 30,
    # a question goes to a Hermes chat in Divan first (the daemon's queue chat, for every ticket,
    # filed from a chat or not): Hermes settles what he can and the owner hears of it only when
    # it is handed to him. This many minutes after the block is the cap on that: the first
    # reminder — the first push and Telegram he gets — comes then unless the question was answered
    # or handed over sooner (`ustabasi escalate`), and the Divan board shows the question to him at
    # the same moment. A device question keeps device_reminder_hour; a failed ticket, or a Mac with
    # no Divan push path (`divan_push_cmd`), keeps reminder_first_minutes.
    "chat_first_minutes": 45,
    "reminder_every_minutes": 60,
    "reminder_max": 6,
    # a question only a device in the owner's hand answers (unlock the iPad, hold the phone, be at
    # the Mac) does not get closer by repeating it: after the first push it gets exactly one
    # reminder, at this local hour (0-23), and no more. Quiet hours still hold it back.
    "device_reminder_hour": 20,
    # a leftover process the reaper could not stop (supervisor._nag_leftovers) is sent again
    # this often for as long as it is alive; `ustabasi leftover N --ignore` silences it.
    # Not held back by quiet_hours: the owner asked for it to reach him whatever the hour.
    "leftover_nag_minutes": 5,
    # local hours [start, end) in which nothing is ever sent; reminders resume afterwards.
    # Empty list = no quiet window.
    "quiet_hours": [2, 8],
    # a ticket that went red longer ago than this is left alone: the reminders exist to catch a
    # block the owner has not seen yet, not to re-litigate yesterday. Far beyond the ~5.5 h the six
    # reminders span, so it never cuts a live escalation short.
    "reminder_max_age_hours": 24,
    # longest message any path may carry; longer escalations are cut at a sentence boundary
    # four sentences on a phone, not a screen to scroll. The head is one, so the body
    # gets three (notify.MAX_BODY_LINES); everything cut is still in `ustabasi show N`.
    "notify_max_chars": 420,
    # diff/log sizes fed to the verifier
    "verifier_diff_chars": 60000,
    "verifier_check_tail_chars": 8000,
}


#: Set by the dead man's switch for the message it sends: a config.json that cannot be read
#: is logged and the defaults are used instead, so the alert that says the queue stopped —
#: every pass stops on such a file — still goes out on the default Divan push.
LENIENT_ENV = "USTABASI_CONFIG_LENIENT"
_warned_unreadable: list[str] = []


def _user_config() -> dict:
    """config.json as written, {} when there is none. A file that cannot be read stops the
    caller, except where LENIENT_ENV is set: there it is a warning in the supervisor's log."""
    if not CONFIG_FILE.exists():
        return {}
    try:
        user = json.loads(CONFIG_FILE.read_text())
        if not isinstance(user, dict):
            raise ValueError("it is not a JSON object")
        return user
    except (OSError, ValueError) as e:
        if os.environ.get(LENIENT_ENV) != "1":
            raise
        if _warned_unreadable:
            return {}
        _warned_unreadable.append(str(e))       # once a process: load() is called often
        line = (f"{time.strftime('%Y-%m-%d %H:%M:%S')} WARN config: "
                f"{CONFIG_FILE} cannot be read ({e}); using the defaults")
        print(line, file=sys.stderr)
        try:
            ensure_dirs()
            with open(paths()["log"], "a") as f:
                f.write(line + "\n")
        except OSError:
            pass
        return {}


def load() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    user = _user_config()
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    if not user.get("owner_language"):
        cfg["owner_language"] = divan_language(cfg.get("divan_config")) or cfg["owner_language"]
    return cfg


def divan_language(path) -> str:
    """Divan's own `language` (config.toml), the language its owner is spoken to in; ""
    when it sets none or the file cannot be read."""
    try:
        import tomllib
        value = tomllib.loads(Path(path).expanduser().read_text()).get("language")
    except (ImportError, OSError, TypeError, ValueError):
        return ""
    return value.strip() if isinstance(value, str) else ""


def divan_pool(path) -> dict:
    """Divan's `[pool]` table from config.toml, or {} when absent or unreadable."""
    if not path:
        return {}
    try:
        import tomllib
        pool = tomllib.loads(Path(path).expanduser().read_text()).get("pool")
    except (ImportError, OSError, TypeError, ValueError):
        return {}
    return pool if isinstance(pool, dict) else {}


#: language codes the prompts can name; anything else is passed through as written
LANGUAGES = {"en": "English", "tr": "Turkish", "de": "German", "fr": "French", "es": "Spanish",
             "it": "Italian", "nl": "Dutch", "pt": "Portuguese", "ru": "Russian", "ar": "Arabic",
             "ja": "Japanese", "zh": "Chinese", "ko": "Korean"}


def language_name(code: str) -> str:
    """"en" -> "English"; a name already spelled out ("Swedish") comes back as it is."""
    code = (code or "").strip()
    return LANGUAGES.get(code.lower(), code or "English")


def read_user() -> dict:
    return json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else {}


def for_repo(cfg: dict, key: str, repo: str):
    """Look up `repo` (resolved main checkout path) in `cfg[key]`, or None."""
    want = Path(repo).expanduser().resolve()
    for raw_repo, val in (cfg.get(key) or {}).items():
        if raw_repo and Path(raw_repo).expanduser().resolve() == want:
            return val
    return None


def setup_artifact_language(inp=None, out=None) -> str:
    """Ask once which language artifacts are written in, when config.json does not say.

    Called by `ustabasi setup` (bin/install-launchd.sh runs it) and by the first
    interactive `ustabasi` run. An answer already in config.json is never asked again;
    an empty answer takes the default. Returns the language in effect."""
    user = read_user()
    if user.get("artifact_language"):
        return user["artifact_language"]
    inp = inp or sys.stdin
    out = out or sys.stderr
    default = DEFAULTS["artifact_language"]
    out.write("Which language should commits, branches and code comments be written in?\n"
              f"Language code or name [{default}]: ")
    out.flush()
    answer = (inp.readline() or "").strip() or default
    user = read_user()
    user["artifact_language"] = answer
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(user, indent=1, ensure_ascii=False) + "\n")
    out.write(f"artifact_language = {answer} (written to {CONFIG_FILE})\n")
    return answer


def paths() -> dict[str, Path]:
    return {
        "state": STATE_DIR,
        "db": STATE_DIR / "ustabasi.db",
        "runs": STATE_DIR / "runs",
        "worktrees": STATE_DIR / "wt",
        # what deliveries (and, before them, tickets by hand) build into; the disk gate's
        # cleanup removes what a later successful delivery has superseded
        "builds": STATE_DIR / "builds",
        "heartbeat": STATE_DIR / "supervisor.heartbeat",
        "lock": STATE_DIR / "supervisor.lock",
        # machine-wide: one heavy build at a time, whichever ticket or delivery runs it
        "build_lock": STATE_DIR / "build.lock",
        # machine-wide: one booted iOS simulator at a time, whichever ticket uses it
        "sim_lock": STATE_DIR / "sim.lock",
        # one scratch folder per ticket ($USTABASI_TMP, with $TMPDIR inside it): deleted when
        # the ticket is done or cancelled, kept while it is blocked or failed (#375)
        "scratch": STATE_DIR / "tmp",
        "log": STATE_DIR / "supervisor.log",
    }


def ensure_dirs() -> None:
    """The state directory and the two below it. The state directory is the owner's alone
    (0700): cards, notes, prompts, run logs and worktrees are all under it."""
    p = paths()
    for key in ("state", "runs", "worktrees"):
        p[key].mkdir(mode=0o700, parents=True, exist_ok=True)
    for key in ("state", "runs"):
        try:
            if p[key].stat().st_mode & 0o777 != 0o700:
                p[key].chmod(0o700)
        except OSError:
            pass
