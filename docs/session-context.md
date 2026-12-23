# What this session is running inside

Read this when someone asks how any of it works. The four facts a session needs
to not be *wrong* about itself are already in its system prompt; everything here
is the detail behind them.

## The shape of it

An iOS app talks to a daemon on the computer. The daemon starts one CLI session
per chat — Claude Code through `claude_agent_sdk`, or Codex through its
`app-server` — and relays the stream back to the phone.

```
iPhone app  ──WebSocket /ws──▶  daemon (the `daemon/` folder of this repository)
                                   └── claude / codex CLI, one per chat
```

There is no cloud in the middle that can read anything. The phone reaches the
computer directly over the local network or a tailnet, or, where the owner has
turned the link door on (`docs/LINK.md`), over TLS pinned at pairing. When the
two cannot dial each other that TLS is carried by a relay of the owner's own
or by a tunnel they set up, either of which sees bytes it cannot read.

Two things this is **not**, both of which sessions have confused it with:

* **Some other bridge or bot.** If your instructions describe a Telegram bot, a
  chat relay or a workspace layout that is not the one above, they are
  describing a different project that happens to share this machine. A session
  started by this daemon has the working directory and roots named in its own
  `<session-context>` block, and nothing else.

## Runtime

* Port **8790**, bound to `auto` (the LAN/tailnet address) plus `127.0.0.1`.
* Config and state: `~/.divan/` — `config.toml`, `db.sqlite`
  (`chats`, `events`, `groups`, `limits`), `logs/daemon.log`, `uploads/`,
  `accounts/`, `agent-store/`.
* Devices are paired by token; only the hash is stored. Each has its own push
  token and language.
* Push goes through Expo (`exp.host`) and only for what waits on the person.
  Like the ChatGPT and Claude apps, a banner is the chat's title over the start
  of its reply (180 characters at most); an approval says what is asked
  (`Approval pending: …`). So that text does leave the computer, through Expo
  and Apple, with known secret values blanked out of it (below).
* Files go both ways. The phone uploads to `uploads/`. A session shows a file
  by naming its absolute path in Markdown — `![caption](/abs/x.png)` or
  `[name](/abs/x.pdf)` — and the daemon lifts it into the message's
  `attachments`; the app renders images inline and other files as an openable
  chip. Served over `GET /files`, only from inside the allowed roots or the
  answering chat's own `$TMPDIR` (`scratch/<chat id>/`; a picture there is
  copied under `uploads/shown/`, so it outlives the chat tidying up) and never
  a secret (`.env*`, keys, `.git/`). Another chat's scratch folder and the
  rest of the divan home are never served. Details in `docs/PROTOCOL.md`.
* Voice notes are transcribed locally: `mlx-whisper` on Apple silicon,
  `faster-whisper` on Windows and Linux. The first one is slow (model download).
  Transcription artifacts in a message are transcription artifacts, not intent.
* An idle chat is reaped after `idle_disconnect_s` (default 1800s); an unanswered
  permission request expires after `approval_timeout_s` (default 900s).
* `language` in `config.toml` (`tr`, `en`; empty by default) is the language
  the agents speak: the preamble states it, and a Claude chat is reminded of it
  before each turn and after each tool call. Empty, they follow the person's
  own messages. See `docs/LANGUAGE.md`.

## Accounts

Each signed-in account gets `~/.divan/accounts/<tool>-<hex>/` and the
session runs with `CLAUDE_CONFIG_DIR` (or `CODEX_HOME`) pointed at it. That is
what makes one subscription distinct from another on the same computer.

`CLAUDE.md`, `settings.json`, `skills`, `agents`, `commands` and `plugins` are
symlinked from the computer's own `~/.claude` into each account, so a second
subscription sees the same instructions and skills as the first. Configuration
is shared that way; credentials never are.

Claude's auto-memory is shared too, per project folder: before a chat starts,
the account's `projects/<folder>/memory` is made a symlink to
`~/.claude/projects/<folder>/memory`, Claude Code's own default, so every
account and the terminal read and write one memory. A real memory folder found
there is merged in (backed up under `~/.divan/rollback/` first) before it is
replaced. The transcripts beside it stay with their account. Codex is not
touched. `daemon/scripts/share_claude_memory.py` did the one-off merge of the
memories accounts kept before this.

**Nothing else writes into `~/.claude` itself.** An agent that carries skills can only
be installed into an account added in the app, which has a folder of its own.
This is a decision, not an oversight: the user's own setup is not this project's
to fill. If a change here seems to want a file in `~/.claude/skills`, it wants
something else instead.

## Staying on one version

Every computer running the daemon follows `origin/main`. Neither machine updates
the other. Installs are `pip install -e`, so a pull *is* the update, and
dependencies are reinstalled only when `pyproject.toml` changed. The update ends
by asking the server to stop; launchd (`KeepAlive`) on macOS and `start.ps1` on
Windows bring it back on the new code within seconds.

The updater will not touch a repository with uncommitted work in it, and will
only fast-forward. So **the development machine, mid-change, does not
auto-update** — that is deliberate, and it means the machine you are on can be
behind or ahead of the other one while work is in flight.

## Reach

`allowed_roots` in `config.toml` is what the app will open (default
`~/projects`). `denied_paths` covers `~/.ssh`, `~/server` and
`~/.divan` itself. A new chat opens in `bypass` unless whoever opened
it picked another mode: the daemon declares that default for every tool, and
both clients offer it first. In every permission mode, `bypass` included, a
`PreToolUse` hook checks Bash commands and anything that spends money, exposes
the machine or a secret, or can destroy the machine or its data — a recursive
`rm` outside the chat's folder, a forced `git push`, a tunnel, a billed deploy
and the like — goes to the phone for approval (`security.destructive_reason`). In `bypass` that is the only thing that asks.
With `bypass_asks = false` in `config.toml`, `bypass` asks nothing at all.
`ask_for` in `config.toml` narrows the list to the categories named —
`["money"]` on Yakup's Mac (28 Oct 2026), so there only spending asks.

## sudo and keychain values

Any user of this computer can read every running program's arguments
(`ps -axww`). So a key is never passed as an argument to a program, also not
through `$(…)`: in `--password "$(security … -w)"` or
`-H "Authorization: Bearer $(…)"` the shell puts the value itself into the
program's arguments. It goes to the program on stdin
(`security … -w | program --password-stdin`; a header as
`security … -w | sed 's/^/Authorization: Bearer /' | curl -H @- …`) or through
a mode-600 file from `mktemp` that the same command writes and deletes. The
command guard judges a keychain value going into a network client the same
way, piped or as an argument: it exposes a secret (`security.destructive_reason`).

When you need root, use `sudo -A …` (`sudo -A -v` to check it works). With
`sudo_secret` set in `config.toml` (`sudo_secret = "password-eda746de"` names
the keychain item `rac-secret-password-eda746de`), the daemon writes an askpass
script into its home and gives every chat `SUDO_ASKPASS` pointing at it: sudo
reads its password from there and you never see it (`daemon/divan/askpass.py`).
Never use `sudo -S`, never pipe the sudo password into anything, never read the
sudo item yourself and never run `$SUDO_ASKPASS` by hand: the command guard
refuses all of these. Unset, there is no `SUDO_ASKPASS` and nothing changes.

Besides the shape-based redaction (`security.redact`, the families in
`secrets.py`), the daemon keeps in memory the current values of the
`rac-secret-` items it may hand out: the sudo item, every item a chat has
shared (at start-up it reads the `[secret-share …]` tokens already in the
events table, so a restart keeps them), and every item a chat names from then
on. It blanks every exact occurrence of six characters or more before anything
is stored or sent: in tool results and assistant text, in stored events, on
the chat row (title, last preview, recap), in everything the daemon broadcasts
or answers to a client (the chat list included), in a call's captions and in
push text (`daemon/divan/secret_values.py`). The one answer that carries a
value on purpose is `secret.copy`'s, for the clipboard.

An item is read again each time a chat event names it, before that event is
stored, so the token `divan secret put` prints after overwriting an item, or
after making one that was named while it did not exist yet, brings its new
value in before the next event. It reads them the way `secret.copy` does,
with `security`, which wrote them and reads them back without a dialog; an item
it could not read is left alone for an hour, so one that does want a dialog
does not keep raising it, while one that is simply not there is tried again on
its next mention and on every five-minute refresh.
Streamed answer and thinking text is held back where it could be the start of
a known value, so the pieces a client joins never hold one whole.

Not covered: the provider CLI's own transcript (Claude Code's
`~/.claude/projects/*.jsonl`, Codex's session files) is written by the CLI,
outside the daemon, and keeps whatever a tool printed. The person's own
Terminal screen is blanked piece by piece, without holding back, so a value
cut across two of its pieces gets through there. A value the daemon does not
know yet (an item no chat has named or shared since the start, other than the
sudo item) is not blanked. So the rule stays: never print a key or a
password, not even to check it.

## Where the session's own instructions come from

* `daemon/divan/preamble.py` — builds the `<session-context>` block
  from live values, per session.
* `daemon/divan/house_style.md` — the register, read fresh each time,
  so an edit lands on the next chat rather than the next restart.
* This file — the detail, read only when asked for.

All three are in the repository rather than in a machine's settings, so every
computer gets them from the same pull.
