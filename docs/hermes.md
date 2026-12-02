# The Hermes agent

The agent called Hermes in the app is one of two things, depending on what is
installed on the computer.

## Without Hermes Agent installed

A skill pack: forty-six skill files ported by a third party from
[Hermes Agent](https://github.com/NousResearch/hermes-agent) in April 2026
(`AlexAI-MCP/hermes-CCC`), loaded into Claude Code. It has no memory of its own
and cannot write or fix a skill, and a chat moved to Codex does not have the
files at all. It is not Hermes Agent, and the store says so.

## With Hermes Agent installed

Install Hermes Agent the way its own documentation says (`hermes` ends up on
the PATH). The next time a Hermes chat's tool is started, it runs on the
install. This is only for the Hermes the app installed, as the app wrote it:
a `hermes.md` of your own, one a repository carries, or the installed one
after you have rewritten its opening, is left as written.

- **Tools.** `skills_list`, `skill_view`, `skill_manage`, `memory` and
  `session_search` are Hermes's own functions, called with Hermes's own schemas, served to the chat
  over MCP by `daemon/divan/hermes_host.py`, which runs inside the Hermes
  install under Hermes's interpreter. The server is called `divan-hermes`.
- **System prompt.** The guidance for those tools, the memory and user-profile
  blocks and the skill index are built by the Hermes functions that build them
  for Hermes's own prompt, under the switches of Hermes's own config, and are
  taken each time the chat's tool is started.
- **One home.** Skills and memory live in Hermes's home (`~/.hermes`), so they
  are the same on Claude Code and on Codex, and the same ones a `hermes` in a
  terminal reads and writes.
- **One memory.** Where the install gives Hermes's memory, it is the chat's
  only one: Claude Code's own memory is turned off for the chat
  (`CLAUDE_CODE_DISABLE_AUTO_MEMORY`), so nothing is remembered on one tool
  that the other cannot see, and Hermes's review keeps all of it in order.

Nothing of Hermes is copied into this repository. The daemon asks the launcher
for its runtime command (`hermes --print-runtime-command`) and starts the host
file with it. A launcher that answers in a shape the daemon does not know is
treated as no install, and the chat falls back to the skill pack. So is an
install that cannot serve the tools (the MCP library is an optional part of
Hermes Agent).

On Claude Code, in a chat whose permission mode asks before tools run, listing
skills is not asked about. Opening a skill is, because Hermes fetches the
programs a skill says it needs when the skill is opened; so are `memory` and
`skill_manage`. On Codex the server starts and lists its tools; how Codex's
own approval policy treats them has not been tried against a signed-in Codex.

If `write_approval` is on in Hermes's config, a write is staged and Hermes's
answer names a command of its own interface; approving it is done in Hermes.

## One install for several people

On a computer where each person has a daemon of their own, under their own
user, Hermes Agent can be installed once for all of them. A daemon whose
environment names that install (`DIVAN_HERMES_ROOT`, the `HERMES_HOME` its
installer was given) asks nothing else for Hermes: not a `hermes` on the PATH,
only the install's own launcher. It takes the launcher's bootstrap line as
above, but runs it on the install's dependency environment (named in
`installs/<key>/facts.json`), not on the store interpreter the launcher
prints: that one prepares dependencies per home, and refuses a home that is
not its owner's.

- **Theirs alone.** Each person's `HERMES_HOME` is their own, and
  `HERMES_INSTALL_STATE_DIR` (Hermes's variable for a launcher that is not
  the install's owner) keeps their locks out of the install. The daemon
  passes both to every Hermes process it starts. What people share is code,
  interpreter and dependencies; memory, skills, sessions, config and gateway
  are each person's.
- **What the install's owner owes them.** The install readable by every
  person: its folder, the checkout, `tools/` and `installs/`, records
  included (the installer leaves its HERMES_HOME and its records to its
  owner alone); `python -m hermes_cli.post_update --scope home` run as each
  person after an update, and their daemons restarted after it; and in each
  person's config `cli.expose_on_path: false`, since a `hermes` shim in
  their own `~/.local/bin` would be one that cannot prepare its
  dependencies, with a `_config_version` stamp, since Hermes never migrates
  a config that has none.
- **After an update.** A chat's CLI that was already running keeps its
  server on the previous environment until the CLI is started again. The
  install's collector removes that environment when no process of the owner
  holds it, so tools in such a chat may fail until then: a new chat, or the
  CLI reaped after thirty idle minutes, has the new one.
- **Not usable here.** An install that is not there yet, has no readable
  install record, or names an interpreter the person may not run, is no
  install: the chat is the skill pack, and the daemon's log says why.
- **Codex.** On a person's daemon, a Hermes chat on Codex runs on that
  person's own Codex sign-in, never the owner's.

## The review after a turn

Hermes Agent learns without being asked: after a turn, on two counters, it
forks the agent, hands it the conversation and one of its review prompts, and
lets it write skills and memory. The same happens to a Hermes chat here, on
the chat's own tool and sign-in.

- **When.** Hermes's counters and its config: the memory review after
  `memory.nudge_interval` messages from the person, the skill review after
  `skills.creation_nudge_interval` tool calls, each counted since that review
  last ran or since the chat itself last wrote memory or a skill.
  `auxiliary.background_review.enabled: false` turns it off.
- **What runs.** A copy of the chat's session that is not saved: on Claude
  Code, the session resumed with `fork_session` and the chat's own options, so
  that the conversation is read from the prompt cache instead of sent again,
  as Hermes keeps its own fork's tools for the same reason; on Codex, `codex
  exec fork --ephemeral` in a read-only sandbox. It is asked the prompt Hermes
  picks for what is due, as Hermes's install has it. What it may call is
  decided when it calls, as Hermes decides it for its review: Hermes's skill
  tools, memory when memory is reviewed, and reading files; anything else is
  refused, in every permission mode. Hermes's tools are served by
  `hermes_host.py` under Hermes's review origin, so Hermes's own guards for a
  review answer: a skill is read before it is changed, and the only one it
  deletes is one it made itself and folded into another, which Hermes
  archives rather than removes. The review is marked attended, as Hermes
  marks one a person asked for, so it patches and removes memory entries
  itself instead of staging them for an approval nobody here would give; that
  is also what lets it tidy a store that is full.
- **What shows.** What it changed, in Hermes's words ("User profile
  updated"), as one line on the chat's timeline (`hermes.review`). A review
  that changed nothing shows nothing.

A review spends the chat's sign-in like a turn does. The Codex review has not
been run against a signed-in Codex.

## Skills that change during a chat

A chat keeps the skill index it started with in its system prompt, so that the
prompt stays cached. When a skill is written, archived or installed after
that, Hermes tells its own agent on the next turn with a note behind the
message instead of rebuilding the prompt (`stage_skills_index_note`). The same
note, made by the same function, goes with the next message here. It is asked
for after each turn and after each review, off the turn's path, because
starting Hermes takes a few seconds.

## Upkeep

Hermes Agent tends its skill library itself: its curator marks skills nobody
uses as stale and archives them (recoverable, never deleted). It runs from
Hermes's own maintenance timers, which do not run here, so the daemon asks
once an hour the way `hermes serve` does: not while a turn runs, with the time
since the last chat activity as the idle time, through Hermes's own entry
point (`maybe_run_curator`), which decides by Hermes's interval (a week by
default) whether a pass is due. Skills used from a chat here count as used:
the tools are Hermes's, and so is the usage record they keep. The curator's
consolidation pass needs a model Hermes calls itself; with
`curator.consolidate` on, the curator is not run here at all.

## Past chats

Hermes searches its past conversations itself (`session_search`), in its own
session store. This app's Hermes chats are taken into that store once an hour,
as part of the upkeep, by Hermes's own importer (`hermes sessions import`,
which reads Claude Code's transcripts and Codex's rollouts). Each CLI session a
chat has had is its own copy there: a chat the pool moved to another sign-in
began a new session that holds only a recap, so the one where it began is kept
too. A session that changed since it was last taken in is deleted there
(`hermes sessions delete`) and imported again; one Hermes would not take is not
offered again until it changes; a chat deleted here is deleted there. A chat in
the middle of a turn waits for the next hour. Which Hermes sessions each chat
became is kept in `hermes-sessions.json` in this app's home, so that a search
from a chat leaves that chat out, as Hermes's own does. Hermes's importer
writes through Hermes's gateway, which it starts itself and which exits when
it has been idle.

What a search sees is what Hermes's importer takes from a session: what was
said, and which tools ran, not their input or output. Two things to know:
Hermes's store is a copy this app's secret scrub (`divan scrub`) does not reach
(a scrubbed transcript is imported again, but SQLite may keep the old text in
free pages), and a copy imported again has a new Hermes id, so a session link
Hermes gave earlier stops working.

## What is not there

The loop is Claude Code's or Codex's. These parts of Hermes Agent are not part
of a chat here:

- its curator's consolidation pass (see Upkeep).

A chat's CLI that was already running when Hermes Agent was installed keeps
what it was started with until it is started again.

On an account added to the app (not the computer's own), the skill pack's
files sit in that account's skills folder, where Claude Code finds them by
itself. A Hermes chat there has Hermes's tools and still sees the pack's files.
