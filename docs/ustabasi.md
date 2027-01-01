# ustabasi: the ticket queue behind the second wall

`ustabasi/` is a ticket queue and a deliberately dumb supervisor for autonomous coding
sessions. You describe a task once, as a card with done criteria and a check command; the
supervisor runs a worker session (Claude Code, `claude -p`) in its own git worktree, then
the check, then an independent read-only verifier session, round after round, and only
tells you when the work is done or when it needs a decision only you can make. The
ustabasi wall in the app and the panel is Divan's view of that queue.

It is **off by default**. A clone of Divan ships the program and nothing runs it: no job is
installed, no state directory exists, and the daemon's reader (`daemon/divan/ustabasi.py`)
answers `available: false`, which the clients draw as an empty wall. Nothing about the
daemon changes when you leave it off.

The program's own manual, with every knob and the incident behind it, is
[`ustabasi/README.md`](../ustabasi/README.md). This page is what you need to decide whether
to turn it on, and how.

## Read this before you turn it on

**It runs agents with no permission prompts.** Worker and triage sessions are started with
`--dangerously-skip-permissions`: they run any shell command, read any file your user can
read and write anywhere your user can write, without asking. The worker is told to stay in
its worktree; nothing enforces that. Triage is told to look for answers on the machine —
the keychain item names, 1Password references, signed-in CLIs (`gh`, `aws`, `wrangler`,
`firebase`), your Claude memory and skills — and is told never to read or print a secret
value, which is also not enforced. Only the verifier runs read-only (`Read`, `Grep`,
`Glob`). Run it under a user, or on a machine, whose reach you are comfortable handing to
an agent.

**Agents merge code.** `default_allowed` is `["merge"]`: when the verifier passes a ticket,
the supervisor merges its branch into the base branch of your main checkout with plain git,
no person in between. The verifier is a model judging a model's work against the card's
criteria and reviewing its code (bugs, races, security, data loss, duplicated helpers); it
is the only review the change gets. It can be wrong, and a card's criteria can be wrong. A
card that also says `"allowed": ["push"]` gets pushed to `origin`. If that is not what you want:

- `"default_allowed": []` in your config: nothing merges by itself, finished tickets wait
  with their branch for you;
- `"allowed": ["no-merge"]` on one card;
- and keep branch protection on any remote that matters, so a push still needs a review.

**It spends your plan.** Every round is up to three sessions on your Claude account: the
worker (`opus` by default), the verifier (`opus`) and, when a worker blocks or a ticket
runs out of rounds, triage (`opus`). A ticket gets `max_rounds` (3) rounds before it comes to
you. On a subscription that is quota out of the same five-hour and weekly windows your own
chats use; with an API key it is money. The queue reads usage limits from the runs, pauses
or moves to the next account in `claude_accounts` when one is spent, and records each run's
cost (`ustabasi show N`). `slots` (1) is how many tickets run at once; raising it multiplies
the burn.

**When every Claude account is spent**, a ticket can carry on on Gemini, run with Google's
Antigravity CLI (`agy`, Homebrew's `antigravity-cli` cask) instead of the queue pausing: list
Google sign-ins in `gemini_accounts` (an account Divan added has its folder in
`~/.divan/accounts/gemini-<hex>`, agy's HOME for the run; the person's git and gh settings are
named for it). Only a Google sign-in is used, the quota a Google AI subscription pays for,
never an API key: keys, Application Default Credentials, Vertex and other credentials from the
environment are emptied for the run. The worker and the verifier run there (`agy -p` reading
the prompt as a stream-json message on stdin, never on its command line, where every user of the
computer could read it; its stream-json out, the report held to `--json-schema`); triage stays
on Claude, so a blocked question goes straight to you meanwhile. The worker approves its own
tools as Claude's worker does, past a guard Ustabasi puts in the account's agy hooks
(`agy_guard.py`): before every call that runs or changes something it runs the computer's
Claude Code `PreToolUse` hooks (the main-checkout guard among them) and refuses the call when
one refuses or cannot answer, and refuses any change to the account's own agy folder; it runs
with root's Python where that works, so Divan's chats on the same account recognize it. The
verifier only reads (agy set to ask before every edit and
command, and nobody answers a print-mode run). Gemini is not used for a repository with agy
customizations that run code of their own (`hooks.json`, `plugins.json`, `plugins/`,
`mcp_config.json` or `mcp.json` in `.agents/` or `.agent/`, up to the repository's root): a
hook there could approve a call past the guard, so the ticket waits for a Claude account; so
does an account whose own agy folder has another hook, MCP servers, plugins or allow rules. An
account `agy usage` says is not signed in, or that Google still wants verified, is not run. The first run after a Claude account is free again goes back to
Claude. On each move the run starts by reading the transcript of the session the ticket leaves
(a copy in the ticket's scratch folder: Claude Code's session, or the stream-json log of the
Gemini run, since agy keeps no transcript a model reads), and the session it had on the tool it
returns to is resumed, as a Divan chat does when it changes tool. A Gemini account whose
models' 5-hour or weekly bucket is spent (`agy usage --json`, asked every three minutes at
most) waits for that bucket's reset like a limited Claude account. Such a fallback run gets
the model `gemini_models` names for its role; empty leaves agy on its own default.

**A ticket can run on Gemini by choice**, to compare it with Claude on real work: a Gemini
model id for the worker or the verifier (`ustabasi add --model gemini-4-neon-xhigh`) runs
that role through agy on a Gemini account with that model, under the same guards, while the
other roles stay on Claude; while no Gemini account is free the ticket waits by itself. `add`
refuses a model the configured Gemini accounts do not offer (`agy models`). File the same
ticket a second time with `--no-merge`: a comparison run ends done with its branch kept,
never merged and never pushed, and `ustabasi show` and the board say which engine and model
each run used.

## What it needs

- macOS or Linux, Python 3.11 or newer (standard library only, no venv), `git`.
- [Claude Code](https://docs.claude.com/en/docs/claude-code) as `claude` on `PATH`, signed
  in. With no `claude_accounts` configured the queue uses the account in `~/.claude`.
- Optional: `gh` signed in (the CI watch after a push), a notify command of your own
  (`notify_cmd`, anything that reads a message on stdin), a Hermes agent file in the
  account's `agents/` for triage (without one a blocked ticket goes straight to you).
- A git identity (`user.name`, `user.email`): the merge commit is the queue's.

**Windows is not supported.** The entry points are POSIX shell scripts, the scheduler
installers are for launchd and systemd, and the process handling (finding and stopping
what a run left behind) reads `ps` and `lsof`. Nothing has been tried under WSL2; it may
work there as on Linux, untested. Divan itself runs on Windows without it (see
[WINDOWS.md](WINDOWS.md)), with an empty wall.

## Turning it on

From the root of your Divan checkout. The state directory defaults to `~/projects/.ustabasi`,
the same place the daemon's reader looks; to keep it elsewhere, set `USTABASI_STATE_DIR` to
the same path for both the queue and the daemon.

1. Put the CLI on your `PATH` (any directory on it will do):

   ```sh
   ln -s "$PWD/ustabasi/bin/ustabasi" ~/.local/bin/ustabasi
   ustabasi setup              # asks once which language commits and titles are written in
   ```

2. Write a config, if the defaults are not enough. It is `ustabasi/config.json` (gitignored)
   or the file `USTABASI_CONFIG` names. [`ustabasi/config.example.json`](../ustabasi/config.example.json)
   shows the shape, including the entries a Divan checkout itself would use; every key and its
   default is in `ustabasi/ustabasi/config.py`. The ones you are most likely to set:

   | key | default | what |
   |---|---|---|
   | `slots` | 1 | tickets running at the same time |
   | `default_allowed` | `["merge"]` | `[]` to merge nothing by yourself |
   | `command_timeout_minutes`, `long_command_timeout_minutes` | `10`, `45` | per-command watchdog: kills only a hung tool command's process tree (45 min for `verify_cmd` and known test/build runners) so the worker carries on |
   | `stale_minutes` | `15` | last-resort whole-run kill for a silent, idle run |
   | `claude_accounts` | `[]` (`~/.claude`) | accounts in priority order, `{name, dir}` |
   | `gemini_accounts` | `[]` | Gemini (agy) Google sign-ins used while every Claude account is spent, or for a ticket's own Gemini model, `{name, dir}` |
   | `gemini_models` | empty | the agy model a fallback run on Gemini gets, `{"worker": …, "verifier": …}` |
   | `owner_language` | `en` | the language the queue writes to you in: the agents' questions and summaries, and its own notifications, pushes and board notes (from a language pack, `docs/LANGUAGE.md`) |
   | `owner_only_words` | `[]` | your language's words for keys and money (they skip triage) |
   | `notify_cmd` | `[]` | a command that gets each message on stdin |
   | `worktree_links`, `default_verify_cmd`, `local_ci`, `local_ci_only`, `deliveries` | empty | per-repo set-up (`local_ci` runs a pushed commit's full CI in a throwaway worktree when GitHub Actions cannot run it, or always when listed in `local_ci_only`) |
   | `settle_merge` | empty | per-repo command run in a ticket's worktree after the base was merged into its branch, conflicted or not (`{base}` is the merged commit of the base): it settles what needs no agent, such as numbers two branches took and generated files |
   | `outside_push_check_minutes` | `10` | how often the remote main of each `local_ci` repo is looked at (`git ls-remote`, nothing in the live checkout changes) for commits pushed outside the queue — by a chat, your own session or another machine; negative turns it off |
   | `outside_push_quiet_minutes` | `10` | how long that main must stay on the same commit before its newest commit pushed outside the queue goes to the same local CI queue (one run for a burst of pushes); on a repo whose CI GitHub runs, only when GitHub could not run it within `ci_watch_minutes`. A red run rings one `ci` bell naming the range and those commits |

3. Install the scheduler: a tick every minute and a dead man's switch every 15 minutes.

   ```sh
   ustabasi/bin/install-launchd.sh     # macOS (LaunchAgents, label prefix USTABASI_LAUNCHD_PREFIX)
   ustabasi/bin/install-systemd.sh     # Linux (systemd user timers)
   ```

   Without systemd, two crontab lines do the same:

   ```
   * * * * *    /bin/sh /path/to/divan/ustabasi/bin/ustabasi tick
   */15 * * * * /bin/sh /path/to/divan/ustabasi/bin/deadman.sh 30
   ```

4. Let the daemon write to it. Reading needs nothing; answering a ticket from the app runs
   the queue's CLI, which the daemon finds through `USTABASI_CLI`
   (default `~/projects/ustabasi/bin/ustabasi`). Set it to
   `/path/to/divan/ustabasi/bin/ustabasi` in the daemon's environment — the
   `EnvironmentVariables` of its LaunchAgent on macOS, `Environment=` of its unit on Linux —
   and restart the daemon.

5. File a ticket and watch it go:

   ```sh
   ustabasi add --repo ~/code/thing --title "Add a health endpoint" \
     --goal "GET /health answers 200" --done "a test calls /health" --verify "npm test"
   ustabasi ls
   ```

Turning it off again: `install-launchd.sh uninstall` or `install-systemd.sh uninstall`. The
state directory stays; delete it to remove every ticket, run log and worktree.

## What happens when something is wrong

- **No queue on this computer**: the wall is empty, `ustabasi.list` answers
  `available: false`. Not an error.
- **State written by a newer ustabasi** (`PRAGMA user_version` above the one this copy
  knows): every command, the tick included, stops with a message and exit 3, and the
  database is left byte for byte as it was. It is never migrated backwards.
- **CLI missing or the database locked**: as before the move. The daemon reports the CLI's
  own error for a write and reads what it can.

## Tests

`sh ustabasi/scripts/test.sh` runs every module in `ustabasi/tests/` in its own process, six
at a time (`USTABASI_TEST_JOBS`). Nothing in it spends a token or reaches a phone:
`tests/fakebin/` stands in for `claude`, `gh`, `npm`, `xcrun`, `launchctl` and the notify
paths, and `tests/isolate.py` gives every module a throwaway state directory and config;
the script gives them a Divan home (`DIVAN_HOME`) of their own.
`tests/test_fresh_clone.py` is the whole loop from a fresh copy of the folder in an empty
home. CI runs the suite on Linux on every push, as a required job. `sh scripts/check.sh`
runs it as its `ustabasi` part when the change can reach it: anything under `ustabasi/`, the
check itself, a daemon module the queue loads or reads, or this page, as
`scripts/ustabasi-affected.sh` lists them. Otherwise that part's closing line says
`skipped`; `sh scripts/check.sh ustabasi` runs it whatever changed, and so does a run the
queue's local CI starts in place of GitHub.

## For the machine that ran it before the move

Until 29 Nov 2026 ustabasi lived in a private repository of its own and the daemon found it
at `~/projects/ustabasi/bin/ustabasi`. This copy is a fresh import of its source, not of its
history, with the personal settings taken out of the defaults. Moving a running queue onto
it is a separate step, done by its owner, and it is reversible:

1. Keep the state directory where it is. The schema is the same; this copy stamps
   `PRAGMA user_version = 1` on first open, which the older copy ignores.
2. Carry the settings that used to be defaults into your `config.json`: `claude_accounts`
   (and `divan_accounts_py` if accounts are looked up through Divan's labels),
   `owner_language`, `owner_only_words`, `notify_cmd`, `divan_push_cmd` (the push into Divan, under its new name), `worktree_links`,
   `default_verify_cmd`, `fresh_round_after_failure`, `deliveries` (with `DIVAN_DEVICE=<id>` in the
   `cmd` and `install_cmd` of `bin/deliver-divan.sh`, through `/usr/bin/env`, as
   `config.example.json` shows), `disk_cleaner_cmd`, `disk_docker_prune` / `disk_docker_pushed`.
   The queue's own messages are English now.

   **Do this before step 3, not after.** Three of these were defaults in the old copy and
   are empty here, and a queue switched over without them fails quietly:
   `owner_only_words` empty means questions about keys, passwords and money go to triage
   instead of straight to you; `notify_cmd` empty means the Telegram path is off; and
   `deliveries` empty means finished app tickets are no longer put on the device. Copy all
   three into the live `config.json` first.
3. Re-run the installer from this copy with `USTABASI_LAUNCHD_PREFIX` set to the old jobs'
   label prefix, so the jobs are replaced rather than doubled, and point `USTABASI_CLI` at
   `ustabasi/bin/ustabasi` in this checkout.
4. To go back: run the old copy's installer again and restore `USTABASI_CLI`.

Callers of `ustabasi add --json` may supply an optional `idempotency_key` in the
JSON specification. Retrying that key returns the existing ticket number, even
if the original caller stopped before reading the reply. Plane filing uses a
stable key from its project and issue IDs. Ordinary additions without a key
continue to create separate tickets.

The daemon passes `--require-idempotency` for keyed additions. This option
requires a nonempty JSON key and makes legacy CLIs reject the request before
filing anything instead of silently ignoring the key. Plane keeps that work
pending until `USTABASI_CLI` points to a compatible CLI such as this checkout's
`ustabasi/bin/ustabasi`. Unkeyed board additions still work with the legacy CLI.
