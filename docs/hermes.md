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
  After the index comes one paragraph of Divan's (`SKILLS_NOTE`): Hermes's index
  tells an agent to load a skill on a partial match, and a chat here opens one
  only for the kind of work its line names.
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
  as Hermes keeps its own fork's tools for the same reason; on Codex, the
  chat's thread forked ephemeral (`thread/fork`) on a `codex app-server` of the
  review's own, in a read-only sandbox, told the chat's instructions over its
  stdin as the chat is. It is asked the prompt Hermes
  picks for what is due, as Hermes's install has it, and a memory review gets a
  paragraph more (`KEEP_TRUE`): an entry the conversation contradicts is changed
  and one it shows to be over is removed, instead of a second one being added
  beside it. What it may call is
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
- **Notes for a company product.** On a shared Mac whose daemon names the
  memory inbox (`memory_inbox` in its `config.toml`), the memory review of a
  chat filed under one of the company's products (any product on the admin's
  daemon; on a person's, only the company's copies its board door keeps) is
  given one tool that is not Hermes's: `shared_note(topic, text)`, served by
  `hermes_host.py` beside the others. The review's prompt gets a paragraph
  more, after Hermes's: call it only for a lasting fact everybody on that
  product needs (a decision, how a part of it works, a pitfall), and never for
  anything personal, a secret or key, or who said what. The tool writes one
  plain-text note for the chat's own product into the inbox,
  `<inbox>/<product>/<user>-<YYYY-MM-DD>-<topic>.md`, which the admin's memory
  keeper works into the brain's memory of that product every night; it can
  write nowhere else, never overwrites and follows no link. Each note it left
  shows as "Shared note left for everyone on PRODUCT". A chat on no product, or
  on a person's own, and a skill review, are not given it.
  [MULTIUSER.md](MULTIUSER.md#shared-project-memory) has the rest, and how to
  turn it on; the rule in the shared brain that asks an agent to write such a
  note itself stays, as the fallback for what no review leaves.

A review spends the chat's sign-in like a turn does. The Codex review has not
been run against a signed-in Codex.

## Every other agent's memory

With Hermes Agent installed, the app's other agents (the ones made on the
panel, by the agent creator, or from the store) get a memory of their own
through the same install and the same `divan-hermes` server
(`daemon/divan/agent_memory.py`). Hermes's memory is not copied or rewritten
for this: the server is started with `DIVAN_AGENT_MEMORY` naming the agent's
folder, and the one function Hermes's `MemoryStore` reads a file's path from
(`_path_for`) is pointed there for the agent's notes. Everything else is
Hermes's: the budget, the checks, the locks, the blocks in the prompt.

- **Whose.** One store per agent, in this app's home
  (`agent-memory/<store>/MEMORY.md`). An agent of the owner's own
  (`user:x`) keeps one, the same on every sign-in, so a chat moved to
  another sign-in keeps it. An agent a repository carries (`project:x`, or
  any `x` in a folder whose `.claude/agents/x.md` is the one that runs
  there) keeps one per folder: never the owner's same-named agent's, never
  another repository's. A name in other letters gets a store of its own too.
  Hermes keeps Hermes's own; the agent creator has none.
- **The profile.** The owner's profile is Hermes's `USER.md`, one for the
  person. Every agent's chat is shown it, and no agent writes it: what holds
  for the owner everywhere is the nightly digest's to keep (below), so a
  preference told to one agent does not land in every agent's prompt.
- **What the chat gets.** After its own definition, a line saying where its
  memory is, Hermes's guidance for a notes-only memory (and that, having no
  skills, its notes are where the owner's preferences for its job go), its
  notes and the profile as Hermes renders them. One tool, `memory`, offered
  with the one target `memory`, as Hermes offers it when only that store is
  on; a write to `user` is refused and says why. Claude Code's own memory is
  off for the chat, as for Hermes; a write is asked about, as Hermes's is.
- **The review.** The same review after a turn as a Hermes chat's, on
  Hermes's memory counter and with Hermes's memory review prompt, told that
  the tool writes the agent's notes only; it writes there and nowhere else.
  These chats have no skills, so there is no skill review.
- **The budget.** Hermes's `memory.memory_char_limit` and
  `memory.user_char_limit`: a write that would pass one is refused with the
  entries to fold it into, as in Hermes.

### The nightly digest

A review sees one chat. Once a day, at `memory_digest` in the daemon's
config (`"23:00"` by default, `"off"` for never), a background run reads what
was said in every chat the owner spoke in since the last digest that worked,
from this app's own record of the chats, and keeps in each agent's notes the
corrections, preferences and facts that matter to that agent's job, and in
the profile what holds for the owner everywhere. It is shown each store with
how full it is, and asked to fold and replace rather than add. Its `memory`
tool takes one more argument, `agent`, and writes nowhere else.

Only the owner's own messages count as the owner speaking. A note another
agent sent into a chat is shown as that agent's, and the daemon's own notices
(the ticket queue's) are left out, along with a chat that had nothing else.
Each message is one line whose words are a single JSON string, so nothing in
an answer can pass for a line of the owner's. A repository's agent is shown
by its name and folder alone, never by what its file says of itself.

It reads the oldest first, up to a fixed size. A day with more than that
(one long chat is enough) is not cut short: the run records how far it read,
and the next one reads on from there, so nothing is skipped and nothing read
twice.

It is a routine of the scheduler (`residents.py`): it fires once per day, a
night the computer was off past the grace window is skipped with one row
and never replayed, and it is kept out of the owner's lists. A run that
worked says nothing. A run that failed says so once, in a chat of its own
called "Memory digest", with a push; that includes a run the install could
not give its memory to (no answer from Hermes Agent, a version this was not
written for), which fails before its run opens a chat, so no model is asked
and no failed chat is left beside the notice. A notice whose chat cannot be
opened yet waits and is tried again until it gets in, once. A night with
nothing said starts nothing. Each person's daemon digests only its own chats
into its own agents' memory.

Without Hermes Agent installed, agents run on Claude Code's memory as they
always did, and no digest is armed.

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
it has been idle. A person's daemon is a launchd daemon with no GUI session, so
Hermes cannot find a service manager there and refuses to start one
(`service_manager_unavailable`); on a shared install the daemon starts the
gateway itself (`gateway run --idle-exit`, which Hermes then finds running)
before the first import or delete of an hour; when that fails it goes without
for five minutes, and the sessions it could not take in are offered again at the
next sync.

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
