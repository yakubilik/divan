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

- **Tools.** `skills_list`, `skill_view`, `skill_manage` and `memory` are
  Hermes's own functions, called with Hermes's own schemas, served to the chat
  over MCP by `daemon/divan/hermes_host.py`, which runs inside the Hermes
  install under Hermes's interpreter. The server is called `divan-hermes`.
- **System prompt.** The guidance for those tools, the memory and user-profile
  blocks and the skill index are built by the Hermes functions that build them
  for Hermes's own prompt, under the switches of Hermes's own config, and are
  taken each time the chat's tool is started.
- **One home.** Skills and memory live in Hermes's home (`~/.hermes`), so they
  are the same on Claude Code and on Codex, and the same ones a `hermes` in a
  terminal reads and writes.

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

## What is not there

The loop is Claude Code's or Codex's. These parts of Hermes Agent are not part
of a chat here:

- its session search (the chats of this app are not in Hermes's session store);
- its review after a session, which is what writes skills and memory without
  being asked;
- its curator, which runs when Hermes itself runs.

A chat's CLI that was already running when Hermes Agent was installed keeps
what it was started with until it is started again.

On an account added to the app (not the computer's own), the skill pack's
files sit in that account's skills folder, where Claude Code finds them by
itself. A Hermes chat there has Hermes's tools and still sees the pack's files.
