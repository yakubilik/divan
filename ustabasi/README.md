# ustabasi

A ticket queue and a dumb supervisor for autonomous coding sessions. You describe a
task once; the supervisor runs a worker session, an independent verifier session and a
mechanical check in a loop until the work is actually done, and only then tells you.
Nothing in between asks you anything.

## Why

Running many agents means babysitting many chats: agents ask empty questions, stop for
no reason, skip tests, or die silently. The fix is not another agent on top (that one
needs babysitting too) but a layer that is *dumber and more reliable* than what it
supervises: a shell-level loop with its state on disk.

```
you ──▶ chat ──▶ ticket in SQLite ◀── ustabasi ls / show / note   (any chat, any time)
                       │
        launchd every N min:  ustabasi tick  (one pass, then exit)
                       │
        worker ─▶ mechanical check ─▶ verifier ─▶ done ✅
           ▲  │          │ fail            │ fail
           │  │ blocked  └─────────────────┘   (max 3 rounds, then the lead)
           │  ▼                                   │
           └ triage ──▶ ⛔ to you                   └ lead ──▶ accept ✅ / one retry / ⛔ one question
             (only the questions it could not answer)
```

- **Worker**: `claude -p` with write access, in its own git worktree, told never to ask
  questions; ambiguities become recorded assumptions. A `done` report has to answer the
  card's done criteria one at a time, with the test or command that proves each — and a
  report that says `done` while its own list says `untested` is handed straight back,
  once per ticket (`criteria_bounces`), without spending a verifier round on it. A criterion
  that only names the card's `verify_cmd`, or a command chained in it (`./check.sh exits 0`
  with verify_cmd `./check.sh && bash X`), is not handed back: the check stage runs that
  command anyway, and when it passes those criteria are counted met on the report (a
  `criteria` event says which). Anything else unclaimed still goes back (#526: #484-#488 each
  resumed an 80-128M-token session just to re-run their own check).
  Worker and triage runs get `BASH_DEFAULT_TIMEOUT_MS` / `BASH_MAX_TIMEOUT_MS` in their env
  (`bash_default_timeout_ms` 10 min, `bash_max_timeout_ms` 30 min; 0 leaves one out), so a
  long test, build or screenshot stays in the foreground instead of being moved to the
  background and parking the run as `waiting` (night watch A63, 27 Oct 2026).
- **Triage**: when the worker says it is blocked, a Hermes session looks at its questions
  before you do. Most of what stops a worker is a fact that is already on this Mac;
  triage finds those and hands them over. Keys, money and which account pays are always
  yours. See below.
- **Check**: the ticket's `verify_cmd` (tests) run by the supervisor. Red → straight back
  to the worker, no LLM spent.
- **Verifier**: a fresh read-only `claude -p` that sees only the ticket, the diff and the
  test output, never the worker's chat. "Done" is its call, not the worker's. It judges
  the card's own criteria and is also the change's code review (bugs, races, security,
  data loss, a helper reimplemented): a criterion not met or a defect fails the ticket,
  whatever its verdict field says; a test the card never asked for is `missing_tests`,
  advisory, recorded as an event and never a reason to send the work back. A defect needs
  a concrete case that goes wrong. From round two it also sees its own previous verdict
  and is held to it: a new objection fails a round only as a concrete bug.
- **Lead**: a ticket that runs out of rounds does not go to your phone as a finding list.
  The triage session (Hermes) reads the card, the last report, the last verdict and the
  diff and decides: accept (merges as it stands), one narrowed retry, or a single one-line
  question to you when the choice is genuinely yours. A round that ran out on its own red
  check is never accepted: the lead reads that check, and an accept becomes the retry, or
  your question once the retry is spent. See *Triage*.
- **Supervisor**: `ustabasi tick`. Reaps finished runs, gets stuck ones out of the way,
  restarts crashed ones, starts the next stage, keeps the concurrency at `slots` (default
  1), pauses the tickets on the shared accounts when none of those is free. See *Interrupting a run* for what
  "stuck" means — it is not the same thing as "quiet".
- **Dead man's switch**: `bin/deadman.sh` only checks the supervisor's heartbeat stamp
  and alerts if it goes quiet. Two dumb things must fail at once for silence to hide a
  problem.

You are notified in exactly three cases: done, blocked/failed (with the reason and the
decision needed), usage limit / deadline. Everything else is silence — and a block only
reaches you after triage failed to answer it.

### Interrupting a run

A run that is thrown away mid-work costs everything it had not written down, and the run
that replaces it pays for the same work twice. Ticket #5 spent roughly ten of its
twenty-one hours that way on 2026-09-28: three worker runs were killed the moment they
crossed the three-hour ceiling, one of them while a 40-minute test suite it had already
finished the work for was still running, and every replacement started from nothing.

So four things hold:

- **One session per ticket, kept.** A worker runs with `--session-id`, and the transcript
  stays on disk. A run that is killed, cut off by a usage limit or crashes is restarted
  with `--resume <id>`: same conversation, so it still knows what it tried, what it ruled
  out and where it stopped. The prompt it gets back is prefixed with `RESUMED_PREFIX`,
  which says so in as many words. `ustabasi attach <id>` prints the command that opens
  that conversation yourself.
- **The ceiling asks before it kills.** At `max_runtime_minutes` the supervisor sends the
  run a message — commit what is finished, report where you are — and gives it
  `grace_minutes` to do it. Only a run that does not answer is killed. A ticket whose work
  does not fit the default can say so with `card.max_runtime_minutes`.
- **A hung command is killed on its own, not the run.** When a worker or verifier run has
  an open tool command in `stdout.log` — an `ACTIVE` `run_command` `step_update` with no
  `DONE` under `agy`, or an open `Bash` `tool_use` with no `tool_result` under Claude Code —
  longer than `command_timeout_minutes` (default 10; negative or null turns it off), the
  supervisor kills only that command's process tree (its descendants, re-parented helpers
  and browsers started for that step, never the wrapper or the agent process), writes a
  `watchdog` event (`events.command_killed` in `words.py`) and a `supervisor.log` line
  naming the command, and drops a note through `_say` telling the model to use an explicit
  timeout or a different approach so the tool call returns an error and the run carries on
  (#182, 14 Dec 2026: a headless Chrome screenshot script hung in `ACTIVE` for 20 minutes).
  Commands matching the ticket's `verify_cmd` or known test/build runners (`scripts/check.sh`,
  `scripts/test.sh`, `pytest`, `npm test`, `xcodebuild`, `playwright`, `ustabasi build-lock`,
  etc.) get `long_command_timeout_minutes` (default 45) instead.
- **Quiet is not stuck; whole-run stale kill is the last resort.** A run with no active
  command inside its timeout whose `stdout.log` has not changed for `stale_minutes` (default
  15) is checked against its process group's CPU (`idle_cpu_percent`); only when it is both
  silent and idle is the whole run killed and restarted.

A round that runs out of clock twice is not a run to retry: the card does not fit in a
round, and more rounds will not change that. The second hit in the same round (the budget is
`max_ceiling_hits`, default 2, counted per round in `ceiling_hits`) still re-queues; past it
the ticket goes ⛔ with what to do instead of answering — split it into a lane. #5 hit the
180-minute ceiling four times over 876 minutes and ~$180 of opus before anyone noticed,
because a ceiling hit used to be filed under `crashes` and any report cleared that.

Resuming has a price on a huge session: every turn re-reads its whole cached context. In the
repos `fresh_round_after_failure` has on (the round after a failed verifier or check starts in
a fresh session with the card, the failure note, the branch diff and the last report), a run
that only follows up on the ticket session — a criteria bounce, the answer to a block
(triage's or yours), the wake-up after a `waiting` park — starts fresh the same way when the
ticket session's last run read more than `fresh_followup_cache_tokens` (default 40M, from the
run's `usage.cache_read_input_tokens`; 0 turns it off); its brief is the notes written since
the last report. A `session` event says so. The ticket session is kept, and one fresh try is
all it gets: a fresh follow-up that blocks or crashes hands the rest of the round back to the
ticket session, and a round that fails the check or verifier after one is followed by a resume,
not a fresh round. Night watch A52 (24 Oct 2026): ten such resumes of <=30 turns cost $593.

Usage limits follow the same logic. A window that reopens within `limit_wait_minutes`
(30) is waited out rather than switched away from, by the ticket whose session is on that
account: the other tickets carry on on another Claude account. Only when that ticket runs on
the accounts every unpinned ticket shares, and none of their Claude accounts (those not
`pinned_only`) is free, do the other unpinned tickets wait with it rather than move to Gemini
over a short window. A queue pause never holds a ticket pinned to an account (`"account"` on
the card), a role on a Gemini model of its own or a check: those start as ever. A pinned
ticket waits for its own account alone, limited or signed out, and nothing else is held for
it. When the queue does move to another
account, the session moves with it: the transcript is copied into the second account's
config dir, because sessions are stored per config dir and the second account would
otherwise start from nothing. Only when the conversation genuinely cannot travel does the
next worker get the old "here is what is already committed, continue from that" note.

### Talking to a running worker

`ustabasi say <id> "..."` drops a message into the session that is working right now — it
arrives between tool calls, in the same conversation, as `[OWNER] ...`. That is the
difference between a correction and a note: a note is read by the next run, a message is
read by the run that is making the mistake. When nothing is listening (the ticket is
queued, blocked, done) the text is not lost: it becomes an ordinary note instead.

Its card is a different matter: `ustabasi edit` refuses a running ticket, because the
worker is reading the brief it was given and changing that underneath it is a brief nobody
agreed to. `--verify` is the exception — the worker never runs the mechanical check, the
supervisor does once the worker has finished — so `ustabasi edit N --verify '...'` goes
through at any time, and a card that names a command this repository cannot run can be
corrected without stopping anything. See *Triage* for why that matters.

This is why prompts are fed through a FIFO rather than a file, and why runs use
`--input-format stream-json`. A stream has no end of its own, so `wrap.py` watches for the
run's `result` message and closes the input then; that is what lets a finished run exit.

### Getting through

A notification nobody reads is the same as no notification, so a message is not one
send. It goes out over two paths, and they are not interchangeable:

1. **A push into divan** (`divan_push_cmd` → `bin/divan_push.py`, which hands it to
   the daemon's own Expo sender and device registry). This is the primary path: it is
   per ticket, it lands on the panel the owner can answer from, and it is content-free by
   design — the banner says the ticket id, its one-line title and what happened, never a
   word of the escalation, which stays on this Mac. A Mac with no daemon, or no paired
   phone, is not an incident: `divan_push.py` says so with exit 3 or 4, ustabasi records
   the path as `–` and Telegram carries the message alone, silently.
2. **Telegram** (`notify_cmd`), as the backup that always gets through. It is one stream
   for every ticket at once, and there is no replying to a particular message in it —
   which is why every message opens with `#N` and spells the answer out in full.

Neither path gates the other; a path that tried and failed leaves a `WARN notify:` line
in `supervisor.log`.

Every attempt is a row in `notifications` — when, which ticket, which kind, the text and
the per-path outcome — so `ustabasi show N` can prove what the owner was told and when. On the
`ustabasi ls` line and in `show`'s header, only a delivery counts: a red ticket reads
`told 40m ago ×2` when a path took it, `NOT TOLD (2 attempts failed)` when every path
refused, and `NOT TOLD (never tried)` when nothing was even sent. An attempt nobody
received must not look like news that arrived — that is the whole point of writing the
rows down. Only the block's own kinds (`blocked`, `failed`, `reminder` — `db.RED_KINDS`)
answer that question: a `limit` or `deadline` notice that did arrive about the same ticket
says nothing about the block, and must not be read as if it had.

A blocked/failed ticket nobody answered is asked again: 30 min after the block, then
hourly, six reminders at most, and never between 02:00 and 08:00 (`quiet_hours`). A
`ustabasi note N "..."` or a `cancel` ends the reminders on the next pass — the ticket
stops being red, which is the whole condition. Every one of those knobs
(`reminder_first_minutes`, `reminder_every_minutes`, `reminder_max`, `quiet_hours`,
`reminder_max_age_hours`, and `chat_first_minutes` for a question that went to a Hermes chat
in Divan — see "Running it") lives in the config.

That run ends, and its ending is said out loud: one `last_call` message — "no more
reminders", why it stopped, and the `note` / `cancel` to get back in — rather than
going quiet on a ticket that is still waiting. It comes a reminder gap after the last
reminder, never beside it. And while anything is red, one line a day names all of it
(`digest`, outside quiet hours, once per calendar day, nothing at all when nothing is red).
#5 got its six reminders over ten hours and then silence, and sat blocked until it was
cancelled by hand the next morning: from a phone, quiet and forgotten look the same.

A question only a device in the owner's hand answers — unlock the iPad, plug the phone in, tap
Allow on the Mac — does not get closer by being repeated. Triage marks such a `remaining`
question `needs_device`, and when every open question is one, the ticket's `needs_device`
column is set: it gets the block push as usual, then exactly one reminder at
`device_reminder_hour` (default 20, local; at least `reminder_first_minutes` after the
block, so a block after 20:00 is reminded the next evening) and nothing more — no hourly
run and no `last_call`. Quiet hours still hold that reminder back, a note still ends it,
and the daily red line still names the ticket. #340 (18 Oct 2026) asked to have the iPad
unlocked at 17:05 and was repeated hourly until 21:40.

The block message is written to be answered from a phone: it opens with the id, then the
one-line title, the questions the worker actually asked, and the exact
`ustabasi note N "..."` to reply with, under 900 characters — a longer escalation is cut
at a sentence boundary with `…` and a pointer to `ustabasi show N`. `bin/deadman.sh`
uses the same two paths, still at most once per outage.

### Two surfaces

Agents write each other essays, and they should: the `report`, the `verdict` and the notes
are how the next worker and the verifier learn what happened, and nothing there is cut.
The other surface is the one the owner reads on a phone — the escalation, the push and the
Telegram message — and there a question is one line and one sentence, with what got
dropped marked by `…` (`notify.one_line`). So a block carries the questions and not the
worker's summary, and running out of rounds carries `N round(s) did not pass` plus one line per
finding, while the verifier's full detail waits in the verdict column. The prompt asks the
worker for `blocked_on` items in that shape; `escalation_message` enforces it on the way
out, whatever the agent wrote.

## Usage

```sh
bin/ustabasi add --repo ~/code/x --title "Share capsule by link" \
  --goal "..." --done "link opens capsule without login" --done "expired link returns 410" \
  --verify "npm test" [--constraint "..."] [--allow push] [--deadline 6]
bin/ustabasi add --json ticket.json        # same thing, from a chat
bin/ustabasi add ... --lane mobile          # one ticket of this lane runs at a time
bin/ustabasi add ... --depends 3            # not before #3 is done
bin/ustabasi edit 3 --lane content-batch     # move #3 into a lane (`--lane none` takes it out)
bin/ustabasi edit 3 --after 2               # #3 waits for #2 (`--after none` drops it)
bin/ustabasi ls                            # queue overview (what a chat reads for "what is the status")
bin/ustabasi show 3                        # card, notes, report, verdict, events
bin/ustabasi note 3 "link TTL is 7 days"   # extra request; reaches the worker at the next round
bin/ustabasi note 3 "..." --now            # stop the current run, restart with the note
bin/ustabasi note 3 "..."                  # on a blocked/failed ticket: answers it and re-queues
bin/ustabasi note 3 "..." --criterion      # also a done criterion: appended to the card, even mid-run
bin/ustabasi escalate 3 "why"              # a chat hands #3's question to the owner now (push + Telegram)
bin/ustabasi log 3                         # tail the current run
bin/ustabasi hold 3                        # put #3 aside, however long; a running one is stopped
bin/ustabasi release 3                     # let it go on, same session, stage and branch
bin/ustabasi cancel 3 · resume · clean 3 · tick
bin/ustabasi orphans                       # branches with unmerged work and no live ticket, and leftover processes
bin/ustabasi orphans --kill                # ...and stop those processes
bin/ustabasi clean 3 --branch --force      # ...and the only way one of them goes away
bin/ustabasi deliver                       # where each app delivery stands, and the build lock
bin/ustabasi deliver "Divan app"           # deliver it again (after a failure), once the batch is whole
bin/ustabasi deliver "Divan daemon" --force  # restart the daemon now, even with a chat mid-turn
bin/ustabasi build-lock -- xcodebuild ...  # run a heavy build holding the machine-wide lock
bin/ustabasi sim -- <cmd>                  # boot and use an iOS simulator, one booted on the Mac at a time
```

`note`, `say`, `cancel`, `restart`, `delete`, `edit`, `priority`, `hold`, `release` and `clean`
first wait for a pass that is running to end (two minutes at most), and hold the next one
off until they are done: what they decide is decided on what that pass wrote, and a run it
was starting is neither missed nor started twice. `restart` runs a whole round again, the
verifier's included, also for a ticket that ended in a merge-only round. `delete` of a ticket
others wait for (`--depends`) frees them once it is done, and is refused before.

Ticket JSON:

```json
{"title": "...", "repo": "~/code/x", "base_branch": "main", "priority": 5, "deadline_hours": 6,
 "lane": "mobile", "depends_on": 3,
 "card": {"goal": "...", "done_criteria": ["...", "..."], "verify_cmd": "npm test",
          "constraints": ["do not touch auth"], "allowed": ["push"]}}
```

A ticket without `done_criteria` is refused: nothing to verify against. So is a `repo` that is
not a git repository; a relative one (`--repo .`) is stored as the absolute path of the folder
`add` was run in. `"lane": null` (or `"lane": "none"`, or `--lane none`) files it with no
lane on purpose, over the repo's `default_lane`; with no lane named at all, flags or JSON,
the repo's `default_lane` applies.

`edit --lane` and `edit --after` change a ticket's lane and dependency in any state —
queued, blocked or running, since they are scheduling and not the brief — and each leaves a
`lane` / `depends` event with the old and the new value. `--after M` is refused when M does
not exist, is the ticket itself, or already waits for it. **A chat never writes the queue
DB**: everything a ticket can be changed by goes through this CLI, which keeps the record.
Night watch A51 (21-23 Oct 2026): a chat cleared lanes with `db.update(..., lane=None)` from
Python three nights running, and nothing on the ticket said so.

### Models

Defaults are `opus` for the worker, the verifier (it is also the change's code review) and
the triage/lead session (`config.json` → `models`); `opus` is `claude-opus-5-5`, `sonnet` is
`claude-sonnet-5-5`. A ticket overrides per role with
`"models": {"worker": "sonnet", "verifier": "sonnet"}` in the JSON, or `--model` /
`--verifier-model` on the CLI. Aliases `opus`, `sonnet`, `haiku` expand via
`model_aliases`; full model ids pass through. The chat skill picks the model: opus for
anything that writes logic, sonnet for mechanical single-file work.

A model id decides the engine of its role. A Gemini model for the worker or the verifier
(`--model gemini-4-neon-xhigh`, `--verifier-model gemini-4-neon-high`, or the same in
`"models"`) runs that role through Antigravity (`agy --model <id>`) on a Gemini account of
`gemini_accounts`, and every other role stays on Claude. That role never falls back to
Claude: while no Gemini account is free (limited, spent, signed out) the ticket waits by
itself, the way a ticket pinned to a limited account does, and the Claude tickets behind it
run on meanwhile; nothing pauses the queue for it. A card that pins a Gemini account
(`"account"`) gets that one for its Gemini roles. Triage always runs on Claude, as a Claude
agent. `add` asks `agy models` on each configured, signed-in Gemini account and refuses a
Gemini model none of them offers, or any Gemini model when no Gemini account is configured,
saying which models they do offer.

A run that moves to Gemini only because every Claude account is limited gets the model of
`gemini_models` for its role (`{"worker": "gemini-4-neon-xhigh", "verifier":
"gemini-4-neon-high"}`); empty leaves agy on its own default.

To compare two engines on the same work, file the ticket twice, once with
`--no-merge` (`"merge": false` on the card): a comparison run goes through worker, check and
verifier as any ticket and ends done with its branch and worktree kept, never merged and
never pushed, whatever `allowed` says. Merge the better branch by hand. `ustabasi show`
prints the engine and model of each role, the merge (`merge: not merged (comparison run):
branch … kept, not merged and not pushed`) and, under `Runs:`, every run with the engine,
model and account it used; the board shows the same on the ticket's steps and run list,
and marks the card.

`effort` in `config.json` (`"xhigh"`, say) is passed as `--effort` to every run, worker,
triage and verifier alike; left empty, Claude Code's own default applies.

### Languages

Two settings in `config.json`. `artifact_language` (default `en`) is everything that lands in
git: the worker is told to write commit messages and code comments in it. `owner_language` is
what the owner reads: ticket titles and descriptions, the questions triage and the lead
session ask, and what reaches the phone. When `config.json` does not set it, Divan's own
`language` (in the `config.toml` that `divan_config` names) is used, and `en` without that.

In an owner language other than English the prompts also tell the worker and the verifier
to write the fields the owner reads in it: the worker's `summary`, `assumptions` and the
`evidence` of each criterion, the verifier's `summary`, finding `detail`s, `defects` and
`missing_tests`, and the lead's `reason`. Those fields never reach git (the merge commit
names the worker's first commit, nothing pushes a report), and the prompt says so; the
notes written to the next worker (`[triage]`, `[supervisor]`, the lead's `note`) stay
English. The queue's own lines (notifications, pushes, the questions it asks about a merge
or a ticket out of rounds, a board card's step notes) are English templates in
`ustabasi/words.py`; a language pack outside the repository words them in the owner's
language, `<lang dir>/<owner_language>/ustabasi/{notify,push,events}.json`, found the way
`daemon/divan/lang.py` finds a pack (`docs/LANGUAGE.md`). A missing pack, key or slot is
English, never an error. What a program reads stays English whatever the pack says: the
head of a notification (`#N <emoji> <title> — <news>` and its bare status word), the
fact-line prefixes under a report, the `ustabasi ...` commands, and the events the panel or
the daemon pick apart (`start`, `merge`, `check`, `requeue`, `ci`, `depends`).

A ticket's title is in the owner's language and never reaches git: `add` and `edit` take it in
any language, the branch name carries an ASCII fold of it (`db.slugify`), and the merge commit
names the worker's first commit instead (`Merge ustabasi #N: <subject>`, or just
`Merge ustabasi #N`). `bin/install-launchd.sh` runs `ustabasi setup`, which asks for the
artifact language once when it is not set; so does the first `ustabasi` run from a terminal.

## Running it

```sh
bin/install-launchd.sh            # macOS: <prefix>.tick (1 min) + .deadman (15 min, 30 min threshold)
bin/install-launchd.sh uninstall  # <prefix> is USTABASI_LAUNCHD_PREFIX, org.divan.ustabasi by default
bin/install-systemd.sh            # Linux: the same two jobs as systemd user timers
tail -f "${USTABASI_STATE_DIR:-~/projects/.ustabasi}/launchd.log"
```

The whole set-up, with what it costs and what it is allowed to do, is in
[`docs/ustabasi.md`](../docs/ustabasi.md).

The chat side is whatever skill or prompt your chat assistant uses: "do this" → a ticket
card (`add --json`), "what is the status" → `ls`/`show`, "add this too" → `note`.

A ticket filed from a Divan chat remembers it: `add` copies `DIVAN_CHAT_ID`, which the daemon
puts in every agent's environment, into `card.origin_chat`. When the ticket is done, blocked
or failed, the daemon sends the result into that chat and the agent there tells the person —
the chat that said "I'll tell you when it's done" is the one that does.

**A question goes to a Hermes chat first** (the owner, 25 Oct 2026: "if you cannot answer
the message that came to you either, then let it come to me"; and 23 Dec 2026: "if I am not
really needed, I do not want to see it"). The Divan daemon puts every `blocked` with a ticket
in a hidden Hermes chat of its own, where Hermes settles what he can with
`ustabasi note N "…" --from hermes`. The first `blocked` of a ticket with `card.origin_chat`
is recorded for that chat alone — paths `{"chat": {"ok": true}}` — and sent down neither the
push nor Telegram; one without it sends its push, whose banner the daemon holds back while
Hermes has the question. The owner hears of it only when Hermes does not settle it or hands
it over:

- the reminder run starts `chat_first_minutes` (default 45) after the block instead of
  `reminder_first_minutes`, for every question that went to a Hermes chat — filed from a
  chat or not — and its first reminder is the first push and Telegram he gets; after that
  the usual `reminder_every_minutes` gap, `reminder_max` and quiet hours hold. The Divan
  board shows the question to him at that same moment if Hermes has not handed it over
  before; a device question keeps its one evening reminder (`device_reminder_hour`), and a
  Mac with no Divan push path (`divan_push_cmd`) keeps `reminder_first_minutes`;
- `ustabasi escalate N "why"` is the chat saying it cannot answer: the question (the
  ticket's `ask`, else its escalation) plus the chat's one-line why goes out at once as a
  `blocked` push marked `handed` + Telegram, is recorded with its paths, leaves an
  `escalated` event (what the Divan board shows the question by), and the ticket stays
  blocked. A ticket that is not blocked is refused (exit 1).

`done`, `failed`, `leftover` and every other kind are delivered as before.

### What a run's environment holds

Every stage (worker, triage, check, verifier, delivery) gets the same environment whether
launchd ran the tick or someone typed `ustabasi note`, `report` or `show` in a Divan chat or a
worker's Bash. `wrap.run_env` builds it from a list of names, not from whoever started the
pass, and the wrapper and the nudge tick are started the same way:

- `HOME`, `PATH`, `USER`, `LOGNAME`, `SHELL`, `LANG` and every `LC_*`;
- every `USTABASI_*` (the state dir, the config, the fakes the tests set);
- `DIVAN_HOME`, which the delivery stage restarts the daemon from;
- `SSH_AUTH_SOCK` and `__CF_USER_TEXT_ENCODING`, which macOS gives every process of the
  login, launchd's included;
- then the run's own `env` from `cmd.json`: the account (`CLAUDE_CONFIG_DIR`,
  `USTABASI_ACCOUNT`, `USTABASI_KEYCHAIN_KEY`), the role, `TMPDIR` and `USTABASI_TMP` for
  the ticket's scratch folder. A `null` there unsets the name: the default account runs
  without `CLAUDE_CONFIG_DIR`. A paid account's `ANTHROPIC_API_KEY` is still read from the
  keychain by the wrapper at exec time and never written to the run directory; a
  `claude setup-token` token (`sk-ant-oat…`) in that item goes to `CLAUDE_CODE_OAUTH_TOKEN`
  instead, which is how a subscription account signed in with one runs.

Everything else stays behind: a chat's `CLAUDE_CODE_*` session variables (among them
`CLAUDE_CODE_DISABLE_AUTO_MEMORY` and `CLAUDE_CODE_MESSAGING_TOKEN`), `CLAUDE_EFFORT`,
`DIVAN_CHAT_ID`, the chat's `TMPDIR`, a `PYTHONPATH` or `VIRTUAL_ENV`. On 6 Dec 2026 #12's
check ran from a tick started inside a chat, inherited `CLAUDE_CODE_DISABLE_AUTO_MEMORY`, and
failed Divan's own tests three rounds running. `USTABASI_PASS_ENV` (comma-separated names, a
trailing `*` for a prefix) lets more through; the test suite sets it to `FAKE_*` for its fake
`claude`, `gh`, `npm` and `xcrun`.

## State

Everything lives under `~/projects/.ustabasi/` (override with `USTABASI_STATE_DIR`):
A finished ticket's worktree goes by itself, and the branch stays: the commits are the work.
A worktree is a whole checkout — 1-2 GB with `node_modules` in it — and while `clean N` was
the only thing that removed one, nobody typed it: on the night of 2026-10-01 nine of them
filled the disk and every run after that died on ENOSPC. So the supervisor does what `clean N`
does in two places: in the pass that marks a ticket `done` and merges its branch into the
base, and in the first pass after a `cancel`. The ticket's events say so, as
`clean  worktree removed (auto)`, and `git worktree prune` runs after it so that no record of
a missing folder is left to trip the next `worktree add`. Everything else keeps its worktree:
a ticket that is queued, running, blocked or failed is never touched, whatever its branch
looks like, because the next round, the answer to a block and the hand merge all happen
there; and a `done` ticket whose branch never reached the base (no merge right) keeps the
only checkout of that work, as does one whose worktree still holds files no commit has
(changed, staged or new, anything git does not ignore). `clean N` is still there for those, by hand — for a finished,
blocked or failed ticket; one that is running or queued between its stages is refused, since
its worktree is where the next stage runs. A cancelled ticket that is `restart`ed gets a new
worktree on the branch it had, commits and all.

A new worktree has the code but nothing built from it, and #138, #142 and #143 each failed the
check with exit 127 on a missing `daemon/.venv312`. `worktree_links` in the config maps a repo
path to the relative paths symlinked in from its main checkout when a worktree is created
(divan: `daemon/.venv312`, `app/node_modules`, `web/node_modules`). A path the main
checkout lacks is skipped, and one git does not ignore there is refused, both with a line in
the events and the log. A dir-only pattern like `node_modules/` does not match a symlink, so
the exact path is added to the repo's local `.git/info/exclude`. Every removal (`clean`,
`delete`, the automatic one) unlinks them first, so nothing follows a link into the main
checkout.

Cleaning up after a ticket does not stop a disk filling up during one, and #80 lost a round to
ENOSPC on 1 Oct 2026. So no worker, check, verifier or triage run starts while the volume
holding the worktrees has less than `min_free_gb` (default 5) free. The tickets stay queued,
nothing goes red, and runs already under way carry on. `ls` prints `WAITING FOR DISK` with
the free space.

Load has a gate of its own. `slots` says how many tickets may run side by side, not how many
the machine can take: on 25 Oct 2026 it was 8 on an 8-core, 16 GB Air at load averages
17/24/26 with 10 GB in swap, and most of that week's red checks were suites timing out under
it — each costing a worker round to find that out and a check again after it. So a worker or
check run starts only while the one-minute load is under `max_load_per_core` (default 2.0)
× cores, and only while at least one run of the queue's own is going: load the queue did not
cause it cannot wait out, and load it did cause drops when its runs finish, so nothing starves
behind the gate. Verifier and triage runs are not held — they mostly wait on the API and they
finish tickets. The held tickets show in the pass log as `waiting: #N load 23 on 8 cores
(limit 16) ...`; nothing is noted on the ticket. 0 turns it off.

The load gate only holds new starts: at load 13-16 on 8 cores four suites still started
together and slowed each other past the 45-minute ceiling (25 Oct 2026, #526 killed seven times
with no red test). So mechanical checks also take a machine-wide check lock, the way heavy
builds take `build-lock`: at most `max_parallel_checks` (default 1) mobile-app verify_cmd runs
at a time. The limit is for mobile apps only (27 Oct 2026): a check counts as one when its repo,
or the directory its verify_cmd cd's into, is an Expo/React Native or native iOS app (`app.json`
or `app.config.*` with an `expo` key, an `ios/` dir, an `*.xcodeproj`), or when its verify_cmd
runs `xcodebuild`, `expo` or `eas` (`supervisor.is_mobile_check`). Web, backend and python
checks run in parallel: they never wait for the lock and never count as its holders.
A check that cannot get it stays queued in its check stage — its clock has not started, so the
45-minute ceiling counts from the moment it got the lock, and it is never stuck for waiting.
One event per holder says which ticket it waits for, and `ls` shows it as
`check waits for #N`. A holder whose process is gone frees the lock on the next pass. Verifier
and triage runs never take it. 0 turns it off.

The two locks also know of each other, because a suite and a heavy build are the same load (25
Oct 2026: two xcodebuilds under two suites, load 36, checks killed with no red test). A queued
check does not start while a build holds the build lock (`check waits for a build (pid N)` in
`ls`, clock not started), and a build that got the build lock waits for a running check to
finish before it starts, at most `build_waits_for_check_minutes` (60; 0 never waits), then
builds anyway. A build run by a check's own verify_cmd never waits for that check.
`checks_wait_for_builds: false` turns the check side off. Workers, for their part, run only the
tests for what they changed (worker rule 5): the full verify_cmd is the check stage's, one at a
time, not a second copy in the worker's shell.

The gate opens and closes with each pass's free space, but it belongs to an *episode* that
starts at the first closing and ends only once the disk has stayed at least 1 GB
(`DISK_REARM_GB`) above the limit for 30 minutes without a dip, so a disk hovering on the
line is one episode, not seven (night watch A33: on 15 Oct 2026 it closed seven times and
each closing sent the same push). Closing the gate sends nothing. Once per episode, and only
while the gate is closed:

- **30 minutes in**, the queue deletes what it owns and has finished with: the simulator
  sweep runs at once instead of on its hourly turn; top-level entries of `builds/` last
  written before every delivery's last successful build go (never a delivery's own
  `build_dir`, never anything named after an unfinished ticket, and none while no delivery
  has built successfully); so does each delivery's `build_cache`, the folders inside its
  `build_dir` that only speed up the next build (Divan's xcodebuild derived data `dd/`,
  1.7 GB of the 1.9 GB `builds/` held on 17 Oct 2026, when the cleanup freed 0.0 GB because
  all of `builds/` was that `build_dir`); the build itself (`Divan.app`, what an install
  retry installs) stays; nothing in `builds/` goes while a delivery or an install retry runs;
  and folders under `wt/` that `git worktree list` of their repo no longer knows go (the
  repo is the ticket's, else the one the folder's `.git` points at; a folder of an
  unfinished ticket, or whose repo cannot be told, is kept). Each deletion is a `disk`
  event naming what and how many GB it freed. Nothing outside `~/projects/.ustabasi` is
  deleted besides simulators carrying a finished worktree's owner tag; shared caches and
  browsers are disk-cleaner's business, and Docker is only ever measured.
- **2 hours in**, if the gate is still closed, the owner gets one message: the free space, what
  the cleanup freed, and the biggest users with their sizes, biggest first, each with what
  he could delete there. The places are `disk_report` in the config (CoreSimulator devices,
  Xcode DerivedData, `builds/`, `wt/`, Docker.raw, `~/Library/Caches`). The `wt/` line
  suggests `ustabasi clean <id>` only with the ids of done or cancelled tickets, with no run
  alive, whose worktree is still there; when there are none it says the worktrees belong to
  running, queued or blocked tickets and suggests nothing.

And once per episode, whenever it happens, the first pass with less than `disk_critical_gb`
(default 2) free sends a second push: the free space of that moment, the three tickets that
grew most since the episode began, and the `/tmp` and `$TMPDIR` folders over 500 MB that a
running ticket's processes are in, name on their command line or hold a file open in. Nothing
is stopped for it (night watch A42: on 17 Oct 2026 the disk went from 4.8 GB at the one push to
0.6 GB under four workers, and nobody heard of it).

A ticket's growth is measured by kind, each first the pass of the episode the ticket is seen
in, and named with the kinds that grew: its worktree, its runs, its scratch folder (the
`$TMPDIR` the queue gives it), the simulators carrying its owner tag, the Xcode DerivedData
folders whose workspace is in its worktree, its own `builds/<id>-*` folders, and the build
caches (`build_cache`, e.g. `builds/*/dd`) a delivery or install retry holds while it runs
for the tickets it covers, or a build under the build lock started in the ticket's worktree
holds. So the tickets measured are the live ones and those a running delivery covers. A
ticket that grew less than 50 MB (`DISK_GROWTH_MIN_BYTES`, what the push would print as
+0.0 GB) is not named; when none grew that much, the push lists the three biggest
`disk_report` places instead (night watch A42, 25 Oct 2026: three tickets named "most growing"
at +0.0 GB each while #538's simulator build filled the disk).

iOS tickets leave simulators behind (1.5-2.5 GB each), and on 14 Oct 2026 those held the
queue at the disk gate from 03:07 to 14:56 (#268). A simulator a ticket creates ends its name
with the worktree's owner tag, the 8 chars `pwd | shasum | cut -c1-8` prints in it (worker
rule 10 says so). When a worktree is removed (`clean N`, or automatically) the simulators with
its tag are shut down if booted and deleted; once an hour the tick also deletes shut-down
simulators whose tag belongs to no worktree under `wt/`, no open ticket and no repo's main
checkout, and logs each with the space freed. A name without an 8-hex-char tag is never
touched, nor is anything of a ticket that is running or waiting for its check. No `xcrun`
(`xcrun_bin` in the config), or one that fails, is logged once and skipped.

At most one iOS simulator is booted on this Mac at a time, never two (the owner's rule, 17 Oct
2026, after #318 and #319 each had one booted at once). A ticket boots and uses its simulator
only inside `ustabasi sim -- <cmd>` (worker rule 10): an flock on `sim.lock` in the state
directory, so a second ticket waits for the first the way builds wait for the build lock. When
`<cmd>` exits, the simulators carrying the holder's owner tag, and any booted during its
session, are shut down before the lock passes on. A build inside nests as
`ustabasi sim -- ustabasi build-lock -- <build>`, never the other way round; the build lock
itself is unchanged. At most once a minute the tick also lists the booted simulators (`xcrun simctl list
devices booted`; with the default `xcrun`, only when `pgrep -x launchd_sim` shows two or
more running, since simctl takes seconds on a loaded Mac) and, when there is more than one, shuts down every one but the holder's (with no
holder, all but the most recently booted) and logs which. Simulators are only ever shut down
here, never deleted; deleting stays with the worktree cleanup above.

`simctl shutdown` leaves Simulator.app open (#375), so a release that leaves no simulator booted
also quits the app (`osascript`, config `osascript_bin`) — only when it was not running when the
lock was taken: an app that was already open is the owner's and stays. The quit is noted in the run
directory (`sim.jsonl`) for the ticket's `cleanup` event.

The exception: a simulator the owner booted by hand outside the queue — one with no owner tag, or
with a repo main checkout's tag — is counted, but while no ticket holds the simulator lock the
supervisor never shuts it down. While a ticket holds it, the rule wins and every simulator but
the holder's is shut down.

A worker that backgrounds a dev server or a probe used to leave it running for days after the
ticket was done (#270: vite servers, a probe, a test suite's `ustabasi.wrap`), holding caches
open. When any run ends (done, failed, killed, restarted, cancelled) the supervisor stops every
process whose cwd is inside that ticket's worktree or whose command line names the worktree or
its run directory: SIGTERM, then SIGKILL after 3 s, each one written to the ticket's events as
a `reap` (pid, how long it ran, command). The tick, every 5 min at most, does the same for done and cancelled
tickets, also when the worktree is already deleted (macOS keeps a deleted cwd's path), but only
for processes started before the ticket finished — one a person opened there later is theirs.
Never touched: other users' processes, the pass itself with its ancestors and children, and
Claude/Codex sessions and the Divan daemon with everything under them. `orphans` lists what is
left and `orphans --kill` stops it.

A browser a run starts escapes that sweep: chrome-devtools-mcp, Playwright or Puppeteer run it
under the worker's (protected) claude session with a profile outside the worktree (#375; on 15
Oct 2026 agent-driven Chrome ate ~20 GB). So the wrapper writes down every browser among its
descendants while the run is under way (`browsers.jsonl` in the run directory), and the run's
end stops those that are still the same process, and any browser whose command line names the
ticket's folders (`--user-data-dir` in its scratch folder), with their helpers — never one that
was running before the run started, never the owner's own Brave or Chrome. Each is a `browser`
event naming it.

Every run of a ticket gets the ticket's scratch folder, `tmp/<id>-<slug>/` in the state dir, as
`$USTABASI_TMP`, with `$TMPDIR` inside it; worker rule 12 tells the worker
to keep downloads and scratch files there, never in `~/Downloads`, and to close what it opened.
The folder is deleted with the worktree when the ticket is done (merged) or cancelled, and by
`clean N`; a blocked or failed ticket keeps it for the resume. That end writes one `cleanup`
event, printed whole by `show`: worktree removed, scratch folder and its size, browsers and
leftover processes stopped, Simulator.app quit, simulators and DerivedData deleted.

What the reaper cannot end reaches the owner, and keeps reaching him until it is gone (#274): a
process still alive after SIGTERM and SIGKILL, one found again by the sweep after it was stopped
once, and one that matched but is never signalled (a session, or another user's process) is
held for its ticket and written down as a `reap` event ("could not stop ..."). Every tick looks
at what is held, and while any of it is alive it is sent as `notify.send(kind='leftover')` every
`leftover_nag_minutes` (default 5, not held back by `quiet_hours`): each process with its pid,
age, command and ticket, and what was tried. The Divan daemon posts that into a Hermes chat in
the ticket's project and the push (id, title and kind only) opens it. The tick after the last of
them is gone sends one `leftover_cleared` line and forgets them. Never sent: a process the
reaper stopped (that stays an event), one younger than 2 minutes, one of a run still under way.
`ustabasi leftover N` lists what is held for a ticket; `ustabasi leftover N --ignore`, or any
`ustabasi note N` while the nag is on (a reply in its chat), silences that ticket's nag for good,
written down as a `leftover` event.

`orphans` is the other half of keeping the branch — every branch still ahead of its base whose
ticket is not `done`, which is where a cancelled ticket's work ends up (#5 left sixteen
commits nobody could see). It only looks; a branch goes away when someone types
`clean N --branch`, and `--force` on top of that when the work was never merged.

`ustabasi.db`, `runs/<ticket>/<round-stage>/{cmd.json,stdout.log,stderr.log,exit.code}`,
`wt/<ticket>` worktrees, `supervisor.heartbeat`, `supervisor.log`.

Config: `config.json` next to this file (see `ustabasi/config.py` for defaults): slots,
stale/runtime limits, rounds, models per role, Claude accounts, notify command.

### Lanes and dependencies

Two optional fields on a ticket, so a long queue runs itself in order instead of being
released one ticket at a time:

- `lane` — at most one ticket of a lane is ever in flight, whatever `slots` says. A lane
  is held from the moment its ticket starts until it is done, failed or cancelled, across
  the worker → check → verifier stages. Two lanes run in parallel: "one mobile agent and
  one web agent at a time" is `--lane mobile` on one file of tickets and `--lane web` on
  the other. Within a lane the order is the queue's own: priority, then id.
  A repo can have a default lane (`default_lane` in the config, keyed by the repo's main
  checkout like `default_verify_cmd`): `add` and `edit` give it to a ticket that has none
  and print one line saying so. An explicit lane wins, and so does an explicit "no lane".
  None ships by default: shop-content had `content-batch` until the owner decided on
  24 Oct 2026 that content tickets may run in parallel.
- `depends_on` — the ticket is not started before that one is `done`. A dependency that
  was cancelled or failed never finished, so the dependent keeps waiting and its `ls` line
  says which it was.

Neither is a block: a waiting ticket is queued, not red. Nothing is escalated, nobody is
notified, the tickets behind it still start, and `ustabasi ls` says on its line why it is
sitting there (`lane mobile`, `waiting for #3 (cancelled)`). A ticket with neither field
behaves exactly as before.

`ustabasi show` has a `spend:` line: what the ticket's Claude sessions have cost, the sum
of each session's latest `total_cost_usd` (a resumed session reports its cost so far, so
it is counted once, not once per run). It is only reported; nothing stops, pauses or
blocks a ticket for cost.

### Merge

`default_allowed` in the config is `["merge"]`: once the independent verifier passes, the
supervisor itself (plain git, no model) merges the ticket branch into `base_branch` in the
main checkout with `--no-ff` (a base that is a remote branch is pushed to instead, below),
and says so in the done notification. It refuses, and tells
you why, if the checkout is on another branch, is in the middle of a merge, rebase,
cherry-pick or revert, has uncommitted changes in a file the merge would overwrite (git's
own refusal; a dirty file the branch does not touch is merged around and left as it was),
or the worker left work outside its commits (a changed, staged or new file git does not
ignore, named in the refusal: the check ran with it there, the merge would go on without it);
a conflicting merge is aborted and the base branch is left untouched.
Add `"push"` to push the base branch afterwards. A card's own `allowed` list is added to the
default, never used instead of it: a card that lists only `["pip installs"]` is still merged.
To keep a ticket from being merged, put `"no-merge"` in its `allowed` list
(`--allow no-merge` on the command line); the branch is then left for you, with or without
`push`. A comparison run (`--no-merge`, `"merge": false`, under Models) is never merged
nor pushed either; either way the done message, `show` and the board say the branch is kept.

When the base has moved on, it is merged into the branch in the worktree first, and if the
card has a `verify_cmd` that runs once more on the combined tree — an ordinary check stage,
same command, timeout and environment, tracked in the `base_check_round` column — before
anything goes into the base. Green, the merge goes ahead. Red, the base is left alone and
the worker gets one more round with the failing output as its note; you are not asked.
A branch already up to date with the base costs no extra run.

One landing at a time per repo and base (17 Dec 2026: on a loaded Mac the check takes 30-60
minutes, and a ticket that landed meanwhile threw away #228's three passes and #231's three).
While a ticket of the repo is landing, any other ticket whose verifier passed waits in the
`merge` stage, even one that needs no base check, since landing moves the base under the check.
Landing means its base check queued or running, its merge-only round, or a landing deferred
for a moment by a busy checkout (inside its wait) or the network; a ticket blocked by a checkout
that stayed busy holds nothing. `ls` shows `waits for #N to land`, the tick's `waiting:`
line says it, and its events say it once. When that ticket has landed, failed, been cancelled
or given up (the check ceiling and the vanished-process reaping free it like any other check),
the next one waiting goes, in queue order (priority, then id), and a ticket that has just
passed its verifier queues behind an older one already waiting. A queued ticket that cannot
start for its own reason (a lane or dependency) holds nothing. Pushes from outside the queue
still move the base, and the base check is what catches them.

A base that is a remote branch, such as `origin/main` (what `add` picks when the checkout's
main follows one), is never merged into the main checkout: its updater moves the live
checkout, and a merge into its local main would sit there unpushed and hold every later
update. The supervisor fetches the remote branch, merges it into the ticket branch in the
worktree when it has moved (the same step and the same re-check as above), and pushes the
verified head to the remote as a fast-forward, `git push origin <sha>:refs/heads/main`.
Nothing in the main checkout is looked at or written: whichever branch it is on and
whatever is uncommitted there, the ticket lands, and no held-checkout push is ever about
it. A push the remote refuses because someone pushed in between is never forced: the new
remote head is merged into the branch, the check runs again, and only then is it pushed.
A push refused for any other reason, or a fetch that fails, is an ordinary merge block,
and the way out by hand it offers works in the worktree (pull the remote branch there,
push `HEAD` to it). `push` in `allowed` adds nothing here, since landing is a push, and its
CI is watched like that of any pushed merge. Until 6 Dec 2026 these tickets were refused
with "is on 'main', not 'origin/main'" and #22 and #11 were landed by hand; one still held
like that lands on the next tick by itself.

A conflict is not a question, so it is no longer escalated on sight. When the base and the
finished branch disagree about the same lines, the supervisor starts one **merge-only
round**: an ordinary worker round whose prompt is the note it already writes for this ("the
work is done, get the branch into the base, resolve exactly those conflicts, nothing else").
When that round comes back, the ticket's own `verify_cmd` runs again — the verifier does
not, it already passed this work — and if it is green the merge is retried and the done
notification says in one line that the conflict was resolved automatically.

Two kinds of conflict never get that far. A repository can name a `settle_merge` command, keyed
by its main checkout: it runs in the ticket's worktree right after the base was merged in,
conflicted or not (`{base}` in it is the merged commit of the base), and settles what needs no agent, such as
a number two branches both took or a generated file both wrote. When it ends well with the merge
committed the ticket goes straight to its re-check; when it does not, the worktree is put back
and everything goes on as described here. The other way round, two rules that contradict each
other in different lines are no conflict to git: when the base and the branch both changed the
same `AGENTS.md`, `CLAUDE.md` or `.claude/rules/*.md`, the merge-only round starts anyway and
reads both sides. The later decision of the owner holds; a contradiction nothing settles is a
question. Once the rounds are spent, or the round dies, such a ticket lands without it.

The budget is one round per base, counted in the `merge_rounds` column, so nothing loops:
the base sha each round started against is kept in `merge_base_sha`, and a new conflict
gets another round only if the base has moved since (it did, during every check, on 13 Oct
2026 — #228 and #229). Three rounds per ticket at most; the fourth conflict is yours.
A round that comes back with the conflict still there against the same base, that goes red on the check, that
stops with questions or that crashes out takes the ticket to `blocked` with the message it
always had — what happened, which files, and the `git merge --no-ff` to do it by hand —
plus one line saying the queue already tried. The base branch is untouched in every one of
those paths. The refusals above (`merge skipped: ...`) are about the state of the checkout
rather than about the code, and no round of work in the worktree fixes those. A main
checkout that is dirty or on another branch is usually somebody's chat mid-commit, so the
ticket first waits in a `merge` stage and the merge is retried on every tick for
`merge_retry_minutes` (30); only then does it come to you. Uncommitted files in the
ticket's own worktree still come to you at once.

Coming to you does not end the retry. A ticket still held by the checkout after that window
is `blocked` (its `checkout_held` column says since when), and its merge is tried again on
every tick, until it merges or you answer it (`note`, `restart`, `cancel`); the moment the
files are committed or gone it merges by itself, with a `checkout free again: merged by
itself` event and the usual done message. You hear about it per repo, not per ticket: one
push naming the repo folder, up to five of the files git named, the ticket ids waiting, and
that these are uncommitted changes in the main checkout, not the tickets' own. A second
ticket held by the same repo while that push is out adds no push. There are no hourly
reminders and no last call for it, and it is left out of the daily red digest: at most one
reminder a day, at `device_reminder_hour` (20), the first no sooner than a device question's
would come, while the checkout still holds them. The queue never stashes, commits, resets or
otherwise touches those files. Night watch A57 (25 Oct 2026): a chat's reels work in the
shop checkout held #540 and #541, they drew twelve pushes between them, nothing retried
the merge, and both were merged by hand at 13:00. A real conflict, or uncommitted files in
the ticket's own worktree, still go the ordinary way.

If you do the merge by hand, nothing has to be told: every tick looks at the tickets blocked
on a merge or waiting in the `merge` stage, and one whose branch is already in its base is
closed as done with a `merged by hand (<sha>)` event, its worktree removed, and whatever
depends on it free to start.

### CI watch and local CI fallback

Every pushed merge on a GitHub repository (when `gh` is on `PATH` and the repository is not
in `ci_watch_skip`) is watched for up to `ci_watch_minutes` (default 45): one
`gh run list --commit <sha>` per tick, never waiting inside a pass. Once every workflow run
has completed — or the watch window has elapsed — each workflow's conclusion is recorded on
the ticket (`ci_result`, `ci` events, `ustabasi show`), and if any workflow is red one red
`ci` bell goes out to the owner and the ticket's `origin_chat`. The ticket itself stays
`done`.

A repository can declare a full local CI command in `local_ci` in the config, keyed by its
main checkout like `default_verify_cmd`:

- `{"/path/to/repo": "make ci"}` (or an argv list) runs as a fallback whenever GitHub
  Actions cannot run the watched commit's CI: no run appears within `ci_watch_minutes`, a
  run ends `startup_failure`, or GitHub refuses to start jobs for billing or a spending
  limit (detected from `gh api` on failed runs whose jobs executed zero steps and carry
  GitHub's payment/spending-limit check-run annotation). When GitHub runs normally — green
  or a real test failure — the local command does not run.
- Put the repository in `local_ci_only` (or write `{"cmd": "make ci", "only": true}` in
  `local_ci`) to skip GitHub Actions altogether and always run CI locally after a push.
- The command always runs in a throwaway detached worktree under `wt/ci-<repo>-<sha>` with
  its own scratch `TMPDIR`, never in the live main checkout, and both folders (together with
  any leftover child processes or browsers) are deleted as soon as the run ends.
- Runs coalesce per repository: at most one local CI process runs per repository at a time,
  and merges landing meanwhile are covered together by a single following run on the newest
  pushed commit. Every covered ticket receives the `ci_result` and `ci` event (`ustabasi
  show`), and a red coalesced run sends one red CI bell naming the covered tickets, the
  commit range (`<prev>..<newest>`), that it ran locally, and why.
- Local CI respects the disk, battery, network, build-lock and load gates. Queued ticket
  stages always take free slots ahead of pending local CI runs; once started, an active
  local CI run counts as one slot and executes under `nice -n 10` so it does not starve
  ticket workers (soft ceiling `max_runtime_minutes.local_ci`, default 120).
- If a run fails from a Docker, colima or e2e stack start-up failure before any test fails
  (or times out under load with no failing test), it is retried once when the machine is
  quiet — no ticket worker or mechanical check running and one-minute load under one per
  core — before ringing a red bell. A real test failure, or a second failure on the retry,
  rings red at once.

Commits pushed to the same main **outside the queue** (a Divan chat, the owner's own
session, another Mac) go through the same local CI. On 22 Dec 2026 navi's last local run
was on 8057056 and the 19 commits chats pushed after it never ran `make ci`, because only a
ticket's landing ever queued one.

- Every repository with a `local_ci` entry (and not in `ci_watch_skip`) has its remote main
  looked at by the tick at most every `outside_push_check_minutes` (default 10; negative
  turns it off): one `git ls-remote` of `refs/heads/main` where this queue's own landings are
  pushed (`git remote get-url --push origin`). The live checkout is only read: when the new
  commit is not in its object store yet, only `origin`'s main is fetched into
  `refs/remotes/origin/main`, never its HEAD, index, branches or files, and never `--prune`.
- Nothing is queued when that commit is the last tested one, the one a local run is on, a
  pending one, the commit of a ticket whose own CI watch is still open (the ticket covers
  it), behind any of those (main was rewound), or when every commit since the last tested or
  queued one was landed by a ticket of this queue. The very first look at a repository
  that was never tested only records where counting starts.
- Otherwise, once main has stayed on the same commit for `outside_push_quiet_minutes`
  (default 10), its newest commit is queued — a chat pushing five commits in a row gets one
  run. A local-only repository (or one with no `gh` or no GitHub remote) queues it then; a
  repository whose CI GitHub runs queues it only when GitHub could not run it, by the same
  detection as a ticket's watch: no run within `ci_watch_minutes`, `startup_failure`, or a
  billing or spending-limit refusal. When GitHub ran it, green or red, nothing runs here.
- The commit becomes one ticketless pending item (`"ticket": null`, `"source": "push"`,
  `"why": "pushed outside the queue"`), at most one per repository, the newest, and from there
  it is an ordinary local CI run: the same coalescing with the tickets landing meanwhile, the
  same gates, `nice`, throwaway worktree, infra retry and `max_runtime_minutes.local_ci`.
- Green: recorded in the repository's local CI state and the log line, and `ustabasi ls`
  shows `local CI: <repo> last tested <sha>: ok`. Red: one red `ci` bell with no ticket
  naming the repository, the range `<last tested>..<sha>`, the commits pushed outside the
  queue (`<short sha> <author> <subject>`, the newest ten, then how many more), the command
  and the log. A run that also covered a landed ticket rings that ticket's bell as before,
  which then lists the commits pushed outside the queue it covered too.

### Delivery and builds

Putting an app on the phone is the supervisor's job, not a worker's. On 9 Oct 2026 two
Divan tickets each ran a full Release `xcodebuild` from their own worktree at the same
time; the load reached 73 on 8 cores and the phone's connection kept dropping. Now:

- `deliveries` in the config declares, per repo, the `paths` that make up the app and the
  `cmd` that builds and installs it (`bin/deliver-divan.sh` for the Divan app: Release
  build of the main checkout, `xcrun devicectl device install app` onto the paired iPhone).
- A merge whose diff touches those paths marks the delivery pending. A pass runs `cmd` in
  the main checkout, on the base branch, only when no other ticket of that repo touching
  those paths is under way (started, running, in check, verifier or the merge wait). A
  ticket blocked on you does not hold it. One run covers every ticket merged since the last
  one; a merge that lands while it runs makes exactly one more run afterwards. It waits at
  most `delivery_max_wait_minutes` (60; a delivery may set `max_wait_minutes`) from the merge
  of the oldest pending ticket: past that it starts with what is merged, a log line and an
  event name the tickets it did not wait for, and they get a delivery of their own when they
  merge. The build lock still runs one build at a time.
- Each covered ticket gets a `delivery` event, and one notification names them all. A
  failed run sends the log path, leaves the tickets done and merged, and its tickets ride
  along with the next delivery; `ustabasi deliver <name>` asks for one by hand. A run that
  printed `INSTALL-PENDING: <why>` built but could not install (phone unreachable): it is
  reported as such, not as a failure.
- A repo may have more than one delivery, and a merge marks each one whose paths it touches.
  Divan has two: "Divan app" (`app/`) and "Divan daemon" (`daemon/`, `web/`). The daemon one
  runs `bin/deliver-divan-daemon.py`: it rebuilds the web panel the way the daemon's own
  updater does (`npm ci`, `npm run build -- --outDir <sibling> --emptyOutDir`, stamped with
  `build.json`, swapped in for `daemon/divan/webui/`; only when `web/` moved since the
  stamp), then `launchctl kickstart -k gui/<uid>/<label>` (the label the daemon installs itself under, read from `daemon/divan/__main__.py`). Afterwards it waits for
  `/health` to answer, for the daemon's `started_at` in `$DIVAN_HOME/db.sqlite` to be newer
  than the restart, and for `/build.json` to name the merged commit (or one `web/` has not
  changed since); a failed build, restart or check is a failed delivery with a push.
- Restarting the daemon drops any chat turn in progress, so the script first checks that no
  chat is mid-turn. The daemon has no endpoint for that, so it reads its DB read-only: a
  chat whose `status` is not `idle`, or whose newest `message.user`/`turn.done`/`turn.error`
  event is an unanswered `message.user` written since the daemon started. While one is, it
  prints `DELIVERY-BUSY: <which chats>` and exits 75: not delivered, not failed; its tickets
  stay with it and the supervisor tries again every `retry_minutes` (5). After 2 hours of
  that, one push asks you; `ustabasi deliver "Divan daemon" --force` restarts regardless,
  and `ustabasi deliver` shows how long it has been waiting.
- A delivery that installs on several devices prints one line per device: `INSTALLED <name>`
  or `INSTALL-PENDING <name>: <why>`. When some devices got the build and some did not, the
  push names both ("installed on Phone A, not on Phone B: <why>").
- No delivery is configured by default: which phone, which signing team and which builds are
  a machine's own. `config.example.json` declares Divan's two. `bin/deliver-divan.sh` needs
  `DIVAN_DEVICE` (the phone's `xcrun devicectl` id), and it is set in the delivery's own
  `cmd` and `install_cmd` (`/usr/bin/env DIVAN_DEVICE=<id> /bin/sh …/deliver-divan.sh`, as
  the example has it): a delivery runs with the allowlisted environment of every run, which
  no `DIVAN_*` name exported in a shell or the tick's job gets through.
- Workers on a repo with a delivery do not make device or Release builds and do not install
  anything; a done criterion about delivering to the phone is the delivery stage's, and the
  worker and verifier prompts say so.
- Every heavy build — a worker's compile check (`xcodebuild`, `gradle`, `eas build`) and the
  delivery itself — goes through `ustabasi build-lock -- <cmd>`, an flock on
  `build.lock` in the state directory: one at a time on the whole Mac. Slots are unchanged;
  only builds queue up.

### Triage

A worker that stops and asks for "a decision" is usually asking for something that exists
already: a Cloudflare zone id, an Apple Team ID in App Store Connect, a
setting he wrote down months ago. Waking him for those wastes the one resource the queue
is supposed to protect.

So `status=blocked` no longer escalates. The ticket goes to stage `triage`: a session on
the same account as the other stages, running that account's own agent — `agents/hermes.md`,
loaded by name with `--agent`, not re-typed into the prompt — so his skills and memory are
on hand. It gets a worker's tools, Bash included, because reading a keychain item or
running `op` is the whole point; like every other stage it cannot fan out into subagents.
It takes the worker's questions one at a time and either answers one or declares that only
a person can settle it.

- **Everything answered** → the ticket goes back to the worker with a note carrying the
  answers, the same shape `ustabasi note` writes, and you are never told. `ustabasi ls`
  shows `triage 3✓/0?`, `ustabasi show` lists what it settled and where.
- **Something left** → you get that, and only that: one line per open question, plus one
  line naming what triage already handled so you do not redo it. Its answers still go onto
  the ticket as a note, so the worker that resumes after you reply does not redo them
  either. A question triage neither answered nor handed back counts as handed back: a
  dropped question is one nobody asks again.
- **Keys, money and which account pays are always yours.** 7 Oct 2026, #115: the worker
  asked for an Anthropic API key, triage found clinic's in clinic's env file, copied it into
  a new keychain item for another project, and the worker ran a paid eval on it. Finding a
  key is not permission to use it. A question that mentions a key, token, password,
  credential, billing, paying, spending or a subscription (English, plus the words of
  your own language you list in config `owner_only_words`; `OWNER_ONLY_WORDS` in
  `supervisor.py`) never
  reaches the triage session: if every question is like that the ticket goes straight to
  you, otherwise triage sees only the rest and these are added to what you get. An answer
  triage gives to one anyway is dropped and the question goes to you. The prompt says the
  same and forbids copying a secret from one project into another.
- **Secrets never leave the machine.** A value goes where the worker can use it — a
  keychain item, an `op://` reference, a git-excluded file in the worktree — and the note
  says *where* it is, never *what* it is. Everything a triage run produces is run through
  `ustabasi/redact.py` before it becomes a note, an event, an escalation, a notification or
  the report column, so a session that forgets still cannot leak one. The pointers survive
  it intact — paths, branch names, keychain item names, `op://` references, commit shas —
  because a note whose pointer got blanked is worth no more than no note.
- **A check the repository cannot run is a mistake in the card, not a question.** 1 Oct
  2026, #94: the card said `npm test` in a repository with no `package.json`, so the
  mechanical check exited 254 whatever the worker did; the worker cannot change the card
  (`edit` refuses a running ticket) and triage could not either, so a typo travelled to
  your phone — and the only thing that made the card editable was the ticket blocking,
  which is to say the notification was the fix. Triage may now correct `verify_cmd` itself:
  it puts the working command in its report with a reason, the card is updated, the event
  log keeps the old command and the reason, and the note the worker resumes on says the
  check changed under it. Only that one field — the goal and the done criteria are your
  words. Only for a command that cannot run at all (a tool the repository does not use, a
  path that is not there), never to weaken or empty one that runs and fails, and a proposed
  change with no reason is dropped. The same reasoning opens `ustabasi edit N --verify` on a
  *running* ticket: the worker never runs the check, the supervisor does when it is done.
- Triage runs **at most once per round**. A triage session that crashes, hangs, answers
  nothing, or cannot start at all (no account free, the queue paused on a usage limit, no
  hermes agent in the account) falls back to the old behaviour: the worker's own questions
  go straight to you. A block waits for nothing.
- A crash and a usage limit never go through triage. They are not questions.
- **A red check nobody can place** goes through triage too (`triage_kind = red`, prompt
  `red_prompt`, `ustabasi/red.py`). A repository's check may end its output with one line per red
  test file, `RED own|main|unknown <kind> <name>` (`own`: green without the ticket's change;
  `main`: red without it too), and one `FLAKY <kind> <name>` per file that failed and then passed
  alone. Any `own` goes to the worker as always, with every red file and the path of the whole
  output. With none, Hermes reads the failure and the machine and gives one of four verdicts:
  `ticket` (the worker), `flaky` or `environment` (the check runs again, uncounted; Hermes may
  first start a stopped test container, remove unused Docker networks or clear old build
  cache), `main` (one `ci` bell to the queue chat gets the base
  repaired; the check counts as passed for this ticket, but only when it saw every red file red
  without the change itself and nothing of it was left unrun, else the worker gets it; for six
  hours the same files on the same base ask nobody again). At most twice a round; no
  account, no answer or a crash: the worker gets it, as before. The reason is a note on the
  ticket. A file flaky three times over two tickets in fourteen days is put up for repair once
  (`flaky` notice). A check that prints no such line is judged by its exit code alone.
- **Waiting is not working.** A check that waits for its turn on the machine keeps `<from> <until>`
  in `$USTABASI_RUN_DIR/turn-<pid>`; that time counts neither toward the stage's ceiling nor
  toward a command's.
- **Nothing moves.** When a ticket could run, nothing holds it, and no ticket has moved for
  `jam_minutes` (120), the queue chat's Hermes is woken, once until something moves (`jam` notice).
- **Out of rounds** goes through triage too, as the lead (`triage_kind = ceiling`, prompt
  `ceiling_prompt`). Three outcomes: `accept` — the criteria hold in substance and the
  verifier's last objection is a test the card never asked for or a scope it kept widening
  (never a real bug); the ticket is done and merges. Not after a last round that ended on
  its own red check: the lead is told the check failed and that the verdict is an earlier
  round's, and an accept there is the retry (brief: make the check pass) or, once that is
  spent, your question. `retry` — one concrete thing is
  missing, or a real bug is still there; one more round with the lead's brief as a
  `[triage]` note, once per ticket. `ask` — only you can settle it, which includes a real
  bug left after the retry; you get the worker's own sentence, where it is stuck, and the lead's one-line
  question. If the lead crashes or cannot start, the old message goes out instead.
- Notes carry who wrote them. `ustabasi note N "…"` is you; a chat assistant writing on
  your behalf uses `--from hermes`, so the verifier and the lead do not read its words as
  yours (30 Sep 2026: a Hermes note came back to your phone as `[user …] merge main`).
- A plain note is not a done criterion: the verifier judges the card's list, not the notes. A
  requirement you add mid-ticket goes in with `ustabasi note N "…" --criterion`: the text is
  appended to `done_criteria` (also while a run is live, the way `edit --verify` is — `edit
  --criteria` would replace the whole list), the note is marked `criterion N`, a `criteria`
  event is written, and the next verifier must give it a finding or the pass is not accepted
  (the coverage gate). The next worker round sees it as open. Only your words become
  criteria: `--from hermes` with `--criterion` is refused (night watch A37: on 15 Oct 2026
  "a leftover process MUST reach me" went onto #270 as a note, #270 passed without it, and
  #274 had to be written).

Set `triage_agent` in the config to run it as a different agent.

### Accounts and limits

`claude_accounts` is an ordered list of `{name, dir}` Claude profiles (default: main,
then spare). Every worker/verifier run uses the first account that is not currently
limited. When a run ends with a usage limit (`rate_limit_event` with `resetsAt`, or a
limit message in the result) that account is marked limited until the reported reset time
plus two minutes, the ticket is re-queued and the next run uses the next account. Only
when every account an unpinned ticket may use is limited does the queue pause, and then for
those tickets alone: one pinned to a free account (a `pinned_only` one included), a role on
a Gemini model of its own and a check still start. `ustabasi ls` shows the per-account
state; `ustabasi resume` clears a queue pause.

Which window it was matters as much as when it reopens: `five_hour` is worth waiting out,
`seven_day` parks an account for days. The event and the log name it ("session limit",
"weekly limit"), the message to the phone names it in Turkish, and every time the queue
prints is dated whenever it is not today — a weekly reset shown as a bare `15:02` reads
like this afternoon.

An account that cannot sign in at all (`Failed to authenticate`, an expired OAuth session)
is not the ticket crashing. The account is set aside for `auth_retry_minutes` (30) and then
tried again, the run moves to the next account, the crash count is left alone, and you are
told once per outage that it needs a `/login`. `ls` shows it as `signed out`; the first
clean run on it clears that.

## Tests

```sh
sh scripts/test.sh                  # every tests/test_*.py module, 6 at a time
sh scripts/test.sh test_loop.py     # just these
```

Each module runs in its own process; a failing one prints its whole output as soon as it
finishes, and the script exits non-zero. Every `ok`/`FAIL` line ends with that module's
wall-clock seconds (`ok   test_loop.py 312s`), and the run ends with the five slowest
modules, so a suite creeping toward the ceiling shows where the time goes. One module after another took past the check's
45-minute ceiling (night watch A23, 16 Oct 2026), so this is also the `verify_cmd` a ticket
on this repo gets when it names none (`default_verify_cmd` in the config). The default
also replaces a card's plain whole-suite runner (`python3 -m pytest -q`, `pytest`,
`python3 -m unittest discover ...`, with or without a leading `cd .`) on `add` and
`edit --verify`, with one warning line naming both commands (night watch, 18 Oct 2026:
#327's serial `python3 -m pytest -q` was killed at the ceiling nine times). A narrower
command — test files named, `-k`, or anything chained with `&&` — is kept as written, and
tickets already in the queue keep the check they have. A script told to run everything
(`--full`, `make ci`) is replaced the same way: a ticket tests what it changed, and `local_ci`
runs the rest after the merge. `add` and `edit` refuse a done criterion that asks for either,
or for a reviewer subagent, which no worker can start (the verifier is the review). A check that
does run out of clock with no failing test in its output is run once more in that round
without counting as stuck. One whose output already names a failing test is a failed
check, not a stuck one: the worker gets its next round with that output in the note, and
`crashes` is untouched (night watch A23, 19 Oct 2026: #375 was re-run as stuck twice with
`FAIL test_clean_mac.py` already printed).

A clean ceiling kill on a loaded Mac is not counted at all. When the one-minute load per
core was over `max_load_per_core` at kill time and the output names no failing test, the
check goes back to its stage without touching `crashes`, as many times as it happens, with
the event `ran out of clock on a loaded Mac (load X); requeued, not counted`. It never sends
a FAILED or blocked push and never starts reminders: the Mac was too busy, the code was not
wrong (night watch A23, 25 Oct 2026: 35 such kills, five "check stuck 3x" FAILED pushes for
correct code). A ticket that hits this more than `clock_kill_quiet_max` (default 6) times
sends one plain push (🐢, "the machine is too loaded to finish its check"), once per ticket; 0 turns that
push off. A kill whose output shows a failing test, or one on an unloaded Mac (or with
`max_load_per_core` 0), is handled exactly as above.

`tests/fakebin/claude` stands in for the real CLI, so the whole loop (two rounds,
hang→kill→fail, usage-limit pause, note→requeue, a whole lane running in order behind one
dependency, and every branch of triage including a triage session that tries to print a
token) runs offline, no model and no tokens.
`tests/fakebin/notify` stands in for both notify paths, so no test ever reaches a phone;
elapsed time for the reminder tests is simulated by moving timestamps backwards in the
test's own database, never by waiting. `bin/divan_push.py` is tested against a stub of the
daemon package, which is how its exit codes (delivered / absent / failed) stay a
contract rather than a comment.

## Not yet

- `slots` may be raised past 1; runs never fan out (Agent/Task/Workflow disabled inside a run), so the cost is bounded by slots × one session.
