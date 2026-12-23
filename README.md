# Divan

**Your own computer's coding agent, from your phone.** Not a hosted copy of it —
the actual `claude` or `codex` process on your machine, in your repo, signed in
with your own account, reached over your own private network.

https://github.com/user-attachments/assets/2a87d0b9-6c54-484c-ac19-8be4d5e33e7a

<p align="center">
  <img src="docs/screenshots/dashboard.png" width="250" alt="The dashboard: a composer, the projects, the inbox">
  <img src="docs/screenshots/chat.png" width="250" alt="A chat: the agent has read a file and is answering">
  <img src="docs/screenshots/approval.png" width="250" alt="An approval: rm -rf waiting for a decision">
</p>

---

## Why this exists

The agent that can actually change your code lives on your laptop. It has your
repo, your branch, your uncommitted work, your logins, your `node_modules`. It
is also, for that exact reason, chained to your desk.

So you have the idea on the bus, and you write it down, and by the time you are
back at the desk it is smaller than it was. Or the build breaks while you're
out, and you know the fix, and you cannot type it anywhere that matters.

The usual answer is to move the work to someone else's computer. This is the
other answer: leave the work where it is and move the *keyboard*. A small daemon
sits on your machine and speaks WebSocket over your tailnet. The phone is a
client. The agent never leaves home.

What that gets you, in practice:

- **You approve, it runs.** `rm -rf` shows up on your lock screen with the exact
  command. You tap Allow or Deny from the bus. Nothing runs while you decide.
- **Your plan, your account.** No API key in the middle. The daemon drives the
  CLI you already signed into, and the app shows how much of your 5-hour window
  you have left.
- **Turns survive the tunnel.** Close the app, lose signal, get on the subway —
  the turn keeps running on the computer, and the phone catches up on reconnect.
- **Voice, because a bus is not a desk.** Record a message and the computer
  transcribes it; the agent gets text, and the bubble keeps the audio.

---

## What it looks like

| | |
|---|---|
| <img src="docs/screenshots/dashboard.png" width="230"> | **The dashboard.** What needs you, what is working, what is stuck. Tell it what to do and it goes to a project's board; the projects, the inbox and every chat are one tap down. |
| <img src="docs/screenshots/chats.png" width="230"> | **Chats, grouped by project.** One row per conversation, titled with the project it runs in. Group them by hand or let the folder do it, swipe a row aside to archive or delete it, search titles and messages. |
| <img src="docs/screenshots/chat.png" width="230"> | **A turn, streaming.** Text arrives token by token; a run of tool calls folds into one line until you ask for it. The footer is what the turn actually cost. |
| <img src="docs/screenshots/approval.png" width="230"> | **The approval.** In `ask` mode every shell command stops here. A command the guard recognises as dangerous stops here even in `bypass`. |
| <img src="docs/screenshots/new-chat.png" width="230"> | **Starting one.** Pick the tool, the model, how hard it should think, how much rope it gets, and which folder it opens in. |
| <img src="docs/screenshots/settings.png" width="230"> | **Settings.** Several computers, several sign-ins per tool, and a daemon that follows `origin/main` on its own. |
| <img src="docs/screenshots/machines.png" width="230"> | **Machines.** Which computers answer, how much of the plan is left and when it resets, and who is working on what. |

### And a desktop panel

The phone talks to one computer at a time. The panel talks to **all of them at
once** — the answer to "what is running where". It ships with the daemon; no
separate server.

![The panel's dashboard: what needs you, what is running](docs/screenshots/panel-dashboard.png)

![A chat in the panel](docs/screenshots/panel-chat.png)

![Machines: which computers are reachable, and how much of the plan is left](docs/screenshots/panel-machine.png)

And terminal mode, for the other question — not "what have I got" but "what is
happening". Every chat drawn as the terminal window it would be, on a wall you
hang them on yourself, read by colour from across the room. An approval is
answered from the tile.

![Terminal mode in the panel](docs/screenshots/panel-terminal.png)

---

## What's new

Everything below landed after the first store submission. The pictures above
are the current app; there is deliberately no picture of the remote screen,
for the reason in
[docs/screenshots/README.md](docs/screenshots/README.md).

- **A call to the computer.** Tap the handset on the phone, or Call in the web
  panel, and talk: what is running, what a chat is doing, what is waiting for
  you. Tell a chat what to do, start new
  work, allow an ordinary approval, stop a chat. It answers out loud in about a
  second and you can talk over it. Everything runs on your computer (speech
  recognition, the model that answers, the voice); nothing is sent or run
  until it has read it back and heard a clear yes, and anything destructive is
  left for the app. Turkish and English. See [docs/TALK.md](docs/TALK.md).
- **Your own brand.** A brand pack in a folder on the computer gives the app
  and the panel another name, palette, typeface, icons and logo, with no
  build: every person's daemon on a shared Mac can wear the same one, and
  without a pack nothing changes. See [docs/BRANDING.md](docs/BRANDING.md).
- **The computer's screen, in your hand.** A few frames a second and a
  pointer — enough to press Allow in a dialog no agent can answer, on macOS
  and on Windows. Every monitor is listed, and a tap lands where your finger
  did even zoomed in. Nothing streams until you press Connect, and clicking is
  off until control is armed: `remote_control` starts `false`, and arming it —
  from `config.toml`, or with **Turn on** on the phone and **Take control** in
  the panel — is written back to `config.toml`, logged, and announced to every
  other paired device.
- **Terminal mode in the panel.** Every chat as a window on a wall you arrange
  yourself — see above.
- **A tapped notification opens the chat it is about.** The right chat, on the
  computer it came from, held until the app is unlocked instead of opening an
  empty one.
- **Both of a chat's ids, in full.** The chat id and the session id sit under
  *Identifiers* in the panel's inspector and the phone's chat settings, and a
  tap copies one: the first for a bug report or a row in the database, the
  second for `claude --resume <session>` in a terminal.
- **A turn survives the daemon.** A restart picks up the turns that were in
  flight and the messages nobody answered, in the order they were asked.
- **A message reaches a running turn** at its next step rather than waiting
  behind it, the way typing into a running Claude Code session does.
- **Agents.** The agents defined on the computer are listed on the phone and
  in the panel, and a card can start a chat with one. The one called Hermes
  runs on [Hermes Agent's own skills and memory](docs/hermes.md) when Hermes
  Agent is installed.
- **The app, drawn again.** Every screen matches the artboards in `design/`,
  in light and dark, following the phone's own appearance.

Release by release, with the fixes: [CHANGELOG.md](CHANGELOG.md).

---

## Install

On every computer you want to reach:

**macOS / Linux**

```bash
git clone https://github.com/yakubilik/divan.git
cd divan/daemon && ./install.sh
```

**Windows** (Windows PowerShell 5.1 is enough; no administrator needed)

```powershell
powershell -ExecutionPolicy Bypass -File .\daemon\install.ps1
```

The script builds a virtualenv, installs the daemon, registers it to start at
login (launchd / systemd `--user` / Task Scheduler, falling back to an `HKCU
Run` entry where there is no permission), offers to install the `claude` and
`codex` CLIs with npm, and finishes by printing a pairing link.

Then install the app on your phone (`app/`, Expo — see below), scan the QR, and
you are connected.

**Requirements:** Python 3.11–3.13, and Tailscale connected. `DIVAN_NO_CLIS=1`
skips the CLI install, `DIVAN_YES=1` answers every prompt with yes, and
`DIVAN_HOME` + `DIVAN_PORT` let one machine host a second, fully separate daemon.

Sign-ins are not the installer's job: you add accounts from the phone
(Settings → Accounts) and it walks you through the browser flow.

### Runs on

| | Daemon | Login service | Image resize | Voice transcription |
|---|---|---|---|---|
| macOS | ✓ | launchd | `sips` | mlx-whisper (Apple silicon) |
| Linux | ✓ | systemd `--user`, else manual | Pillow | faster-whisper (CPU) |
| Windows | ✓ | Task Scheduler, else `HKCU Run` + a watchdog | Pillow (+pillow-heif) | faster-whisper (CPU) |

The phone app is iOS. Both CLIs install through npm on every platform.

---

## How it is put together

```
phone (Expo / React Native)  ─┐
                              ├─ WebSocket ─→  daemon (Python)  ─→  claude / codex CLI
desktop panel (React/Vite)   ─┘                      │
                                                     └─ SQLite + uploads in ~/.divan
```

| | |
|---|---|
| `daemon/` | The Python daemon: WebSocket server, session manager, permission policy, provider adapters for Claude Code and Codex, push, transcription, self-update. |
| `app/` | The iOS app (Expo Router, zustand). English, with every string it shows in one table (`app/src/i18n.ts`). |
| `web/` | The desktop panel (React + Vite). Built into `daemon/divan/webui/` and served by the daemon itself. |
| `ustabasi/` | An optional ticket queue that runs Claude Code workers, checks and verifiers on its own, and the ustabasi wall's source. Off by default; [docs/ustabasi.md](docs/ustabasi.md) says what it may do, what it costs and how to turn it on. |
| `design/` | The artboards the interface was drawn from, as standalone HTML. |
| `docs/PROTOCOL.md` | Every request and every event on the wire. Read this before changing either client. |

### The daemon

```bash
cd daemon
uv --no-config venv --python 3.12 .venv312
uv --no-config pip install --python .venv312/bin/python -e . "mlx-whisper>=0.4"

.venv312/bin/divan pair --name iPhone   # QR + token + deep link
.venv312/bin/divan serve                # ws://<tailscale-ip>:8790/ws
.venv312/bin/divan web                  # open the desktop panel, paired
.venv312/bin/divan devices | revoke <id> | status | install | uninstall
.venv312/bin/divan project list | create | update   # the board's products
```

Python 3.11–3.13, and 3.12 is what this is actually run on — the constraint
has always been mlx-whisper, which does voice transcription on Apple silicon and
whose own dependencies have been slow to follow new Python releases. The first
voice message downloads
`mlx-community/whisper-large-v3-turbo` (~1.5 GB); on Windows and Linux it is
`faster-whisper` on the CPU instead (~480 MB). Audio is decoded with
`afconvert`, so there is no ffmpeg dependency.

### The app

```bash
cd app && npm install --legacy-peer-deps
npx expo start                                        # Expo Go
LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 npx expo run:ios  # dev build (CocoaPods needs the locale)
npx expo run:ios --device                             # a real phone, over USB
```

There is no camera in the simulator, so pair with **"Enter IP and token"**:
host `127.0.0.1`, port `8790`.

`app.json` deliberately carries no account of its own: the bundle identifier is
a `com.example.*` placeholder and there is no Apple team, Expo owner or EAS
project in it. To ship a build, add your own:

```jsonc
"ios":   { "bundleIdentifier": "com.you.divan", "appleTeamId": "…" },
"owner": "your-expo-account",
"extra": { "eas": { "projectId": "…" } }
```

### The panel

```bash
cd web && npm install
npm run dev      # http://localhost:5177
npm run build    # → daemon/divan/webui/
```

---

## Security

This is a program that runs shell commands on your computer when your phone
tells it to. The whole design is about that sentence being safe to say.

- **It does not listen on the internet.** The daemon binds the Tailscale
  address and `127.0.0.1`, nothing else. There is no account, no cloud and
  no server of ours. Your phone reaches your computer or it reaches nothing.
  (The link door, off by default, is the way to do without a tailnet: TLS
  pinned at pairing and, for away from home, a relay you run yourself that
  cannot read what it carries. `docs/LINK.md`.) Adding `"lan"`
  to `bind` also opens the computer's private local-network address, so a
  phone at home skips the tunnel; it asks that address to prove it is your
  computer (`/lan/proof`) before it sends its token there. That hop is plain
  `ws://` on your Wi-Fi, which is the trade it makes.
- **Tokens are hashed.** Only a sha256 lives in `config.toml`; the plaintext
  leaves exactly once, in the pairing QR. `revoke <id>` cuts a device off.
  Through the tunnel, five different wrong tokens from one IP in ten minutes
  earn a lockout; on the tailnet and on localhost bad attempts are counted but
  nothing is locked.
- **`allowed_roots` is where a chat may open, not what it may touch.** A chat
  can only be started under `allowed_roots` (minus `denied_paths`: `~/.ssh`,
  `~/.aws`, credential stores), and `/files` serves only the phone's own
  uploads and files that pass the same check. That is all it does. A new chat
  runs in `bypass` mode by default, the Claude CLI is started with
  `--dangerously-skip-permissions`, and the command guard looks at shell
  commands only, so a bypass chat can read and write any path its user can,
  with Write/Edit as much as with `cat`.
- **The command guard is a brake on accidents, with known gaps.** A command that
  spends money, exposes the machine or a secret, or can destroy data asks for
  approval, in `bypass` mode too, and the question can be answered from the lock
  screen. It is a list of known patterns, not a sandbox: `echo ~ | xargs rm -rf`,
  `git clean -fdx` and `python3 -c "import os; os.system('rm -rf ~')"` all pass it.
  `ask_for` in `config.toml` turns whole categories (`money`, `exposure`,
  `destruction`) off, and `bypass_asks = false` makes `bypass` ask about
  nothing at all.
- **Output is scrubbed.** Anything shaped like an API key or a bot token is
  redacted before it is stored or sent.
- **Watching the screen needs only a paired token; clicking needs
  `remote_control`.** `/screen.jpg` answers any paired device with a frame of the
  computer's screen. "Nothing streams until you press Connect" is how the apps
  behave, not something the daemon enforces. Driving the mouse, keyboard and
  clipboard is `remote_control`, which starts `false`. Arming it does not need
  the keyboard of the computer — a paired client can do it over the wire — so
  the daemon persists the change to `config.toml`, writes a warning to the log,
  and tells every paired device that this machine is now drivable. The switch
  guards an idle computer, not one whose paired phone is in the wrong hands.
- **The terminal is a switch too.** `term.*` is a login shell on the
  computer for any paired device, the tunnel's browsers included. It is
  `terminal` in `config.toml`: `false` on a new install (`true` for a config
  from before the switch, so a terminal in use stays). Only an edit of the
  file turns it on; a change is a warning in the log.
- **A sign-in leaves only for the phone.** `account.export` hands over a
  Claude/Codex sign-in to move it to another computer. Only a tailnet device
  may ask (or import one); a tunnel browser is refused, and the machine-list
  gateway refuses both rather than relay them to another computer.
- **Face ID** locks the app by default once a computer is paired, and can be
  required before entering bypass mode. Both are switches in Settings.

One default worth knowing about: **the daemon updates itself.** `auto_update` is
on, which means the daemon runs whatever is pushed to the `origin` it follows:
anyone who can push to that repository (it is public) changes the code on your
computer, and nothing checks a signature. Every 15 minutes it fast-forwards its own checkout to `origin/main` and
asks its supervisor to restart it. That is how a laptop you are not sitting in
front of stays on the same commit as the one you are. It refuses to touch a
checkout with uncommitted work, only ever fast-forwards, never interrupts a
running turn, and never waits on a credential prompt. When a pull changes the
daemon's dependencies and they cannot be installed (with pip, or uv in a venv
that has no pip), it rolls back to the commit it was on and holds there, saying
why in the app, until `origin/main` moves on or you ask for the update by hand.
Once a day it also moves the agent SDK, which carries the Claude CLI and so
decides which model "opus" means, to its newest PyPI release that is a day old:
installed into a copy of the venv, checked by starting that CLI, then switched to
with a restart. If you do
not trust that remote, or run a fork you do not control, set
`auto_update = false` in `~/.divan/config.toml` and it never touches git or PyPI.

It does not defend against someone who already has your unlocked phone, or
against the model being wrong in a way you approve. Read what you approve.

Found something? See [SECURITY.md](SECURITY.md).

---

## Tests

```bash
cd daemon
python scripts/smoke.py --token TOKEN [--cwd ~/projects] [--audio sample.m4a]
```

Protocol checks that spend no model turns: host info, cwd policy,
upload/`/files`, archive, delete. Run it right after installing; `--audio` adds
the transcription round-trip.

```bash
.venv312/bin/python scripts/e2e.py --token TOKEN --image ~/.divan/uploads/<chat>/<img>.jpg
```

End-to-end checks — resume, deny, interrupt, attachments, groups, archive,
delete. This one spends a few real turns.

```bash
.venv312/bin/python scripts/test_preamble.py [--live]
.venv312/bin/python scripts/test_session.py
.venv312/bin/python scripts/test_stream.py
.venv312/bin/python scripts/test_attachments.py
.venv312/bin/python scripts/test_pool.py
.venv312/bin/python scripts/test_agents.py
.venv312/bin/python scripts/test_panel_paths.py
```

```bash
cd web && npm test        # every web/scripts/test-*.mjs (npm run test:ui: the -ui ones)
cd app && npm test        # every app/scripts/test-*.cjs
```

```bash
sh ustabasi/scripts/test.sh   # the ticket queue's suite, with a fake claude: no tokens
```

The web and app commands run `scripts/run-tests.mjs`, which finds the tests by name. Add a test by
adding a file, never by editing `package.json` — see
[CONTRIBUTING.md](CONTRIBUTING.md).

---

## Language

The repository is English: the app, the panel, the daemon, the commit log. The
app and the panel keep every string they show in one table each
(`app/src/i18n.ts`, `web/src/lib/i18n.ts`) rather than inline, which is what
makes that checkable — and what lets them be shown in another language.

Both have a Language setting (System, English, Turkish). The words of a
language other than English come from a language pack on the computer, outside
the repository, read key by key with English for any key it lacks; dates,
error codes and push notifications follow the same setting. Where the packs
are kept and how to check one for missing keys
(`node scripts/lang-missing.cjs tr`) is in [docs/LANGUAGE.md](docs/LANGUAGE.md).

The daemon tags every error the phone can see with a stable `code`
(`daemon/divan/errors.py`) and sends English text next to it; the
client turns the code into its own wording (`app/src/ws.ts`) and falls back to
that text for a code it does not know. Adding a code means adding it to
`ERR_KEYS` in both clients.

A call is answered in the language it was made in. The words that needs in a
language other than English are not in the repository: they come from a
language pack on the computer (`daemon/divan/lang.py`, `daemon/divan/talk/phrases.py`).

## Media

- Photos, camera, video and files go through `+`. The file is uploaded with
  `POST /upload` and rendered from `GET /files?path&token`, which only ever
  serves out of `~/.divan/uploads`.
- A voice message is recorded as m4a, transcribed on the computer, and reaches
  the model as text. The bubble keeps both the player and the transcript.
- The agent reads uploaded files with `Read` — no approval is asked for the
  upload folder.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: `docs/PROTOCOL.md` is the
contract between the three pieces, and a change that touches the wire should
change that file in the same commit.

- **Start small.** Issues labelled
  [good first issue](https://github.com/yakubilik/divan/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
  each say what is wrong, where to look and how to check the fix.
- **Fork, branch, pull request.** Fork the repository, make a branch off `main`,
  and open a pull request against `main`. CI has to be green and a maintainer
  approves before it is merged.
- **Questions** go to [Discussions](https://github.com/yakubilik/divan/discussions),
  security problems to [private reporting](SECURITY.md), never to a public issue.
- Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE). The vendor logos in `app/assets/` are not covered by it — see
[NOTICE](NOTICE.md).

This project is not affiliated with Anthropic or OpenAI.
