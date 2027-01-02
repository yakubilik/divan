# Contributing

Thanks for looking. This is a small project with three moving parts that have to
agree with each other, so most of this file is about that agreement.

## The shape of it

```
app/     iOS app        (Expo Router, React Native, zustand)
web/     desktop panel  (React + Vite, built into the daemon)
daemon/  the daemon     (Python 3.11–3.13, websockets, SQLite)
ustabasi/ the optional ticket queue (Python, stdlib only; docs/ustabasi.md)
docs/    the protocol, and notes that outlive a session
relay/   the link door's relay: one file, for a server of your own
design/  the artboards the interface was drawn from
```

`docs/PROTOCOL.md` is the contract. Every request, every event, every field.
**If your change touches the wire, change that file in the same commit.** A
client and a daemon that disagree fail in ways that are miserable to debug from
a phone on a bus.

## How a change gets in

Fork the repository, branch off `main`, and open a pull request against `main`.
New here? The issues labelled
[good first issue](https://github.com/yakubilik/divan/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
are small and each says how to check the fix. Questions go to
[Discussions](https://github.com/yakubilik/divan/discussions) rather than to an
issue, and everyone follows the [code of conduct](CODE_OF_CONDUCT.md).

`main` is protected by the ruleset in `.github/rulesets/main.json`: a pull
request needs every CI job green and one approval, and `main` can be neither
force-pushed nor deleted. It matters more than usual here, because every
installed daemon with `auto_update` on follows `main` within a quarter of an
hour, so a bad merge runs on other people's computers. A check is required by
its name, so a renamed job or matrix entry would leave every pull request
waiting for a check that never comes; `scripts/test_required_checks.py` fails
when the ruleset and `.github/workflows/ci.yml` disagree, and runs on CI. If you
rename or add a job, change the ruleset file in the same pull request; the
maintainer then applies it with the command in that script's docstring.

The maintainer's own changes do not wait for the hosted run: they go in on a
green `sh scripts/check.sh` (below) and a review, through the administrator's
bypass the ruleset grants, and the CI run on `main` is read afterwards.

## Getting set up

```bash
cd daemon
uv --no-config venv --python 3.12 .venv312
uv --no-config pip install --python .venv312/bin/python -e .
.venv312/bin/divan pair --name dev     # prints a token
.venv312/bin/divan serve
```

```bash
cd app && npm install --legacy-peer-deps && npx expo run:ios
cd web && npm install && npm run dev            # http://localhost:5177
```

The simulator has no camera. Pair with **Enter IP and token**: `127.0.0.1`,
port `8790`. For the panel, put a `web/public/dev-host.json` in place — it is
gitignored, and it stands in for the token the daemon normally hands over:

```json
{"host": "127.0.0.1", "port": 8790, "token": "…", "name": "This computer", "device_id": "…"}
```

`DIVAN_HOME=/tmp/rac-dev DIVAN_PORT=8791` gives you a second daemon with its own
config, database and devices — useful when you do not want to disturb the one
you actually use.

`sh .claude/skills/verify/daemon.sh start` does that in one step, to try a change
on: this checkout's panel and daemon, a home in `/tmp`, a scripted agent and a
sample product. `.claude/skills/verify/SKILL.md` says what to try and is what
agents follow before they call a change done.

## Before you open a PR

```bash
python scripts/audit.py                        # nothing private, nothing not-English
python scripts/test_audit.py                   # and the scanner still finds what it claims to
python scripts/test_i18n_keys.py               # the app asks for no string that is not there

cd daemon
python scripts/smoke.py --token TOKEN          # 18 protocol checks, no model turns
PYTHON=.venv312/bin/python sh scripts/ci.sh     # all offline scripts and pytest tests/

cd ../app && npx tsc --noEmit
PY=/absolute/path/to/daemon/python npm test    # every app/scripts/test-*.cjs: the wall's judgements,
                                               # the Divan design system, the merged view across
                                               # machines, the i18n table, the sign-in WebView
cd ../web && npm run build                     # typechecks, then builds into the daemon
npm test                                      # the wall's figures, and a ticket as a conversation

cd ..
sh ustabasi/scripts/test.sh                    # the queue itself: every module, a fake claude, no tokens

cd <the repo root>
python3 scripts/check-links.py                 # no dead path in the docs
python3 scripts/test_required_checks.py        # main requires exactly the jobs CI runs
```

**Add a test by adding a file, never by editing `package.json`.** `npm test`
(and `npm run test:ui` in `web/`) is `scripts/run-tests.mjs` at the repo root,
which runs every file whose name its suite matches, one after another, and stops
at the first failure:

| Package | Command | Runs |
|---|---|---|
| `web/` | `npm test` | every `scripts/test-*.mjs` that is not `*-ui.mjs` |
| `web/` | `npm run test:ui` | every `scripts/test-*-ui.mjs` |
| `app/` | `npm test` | every `scripts/test-*.cjs` |

So a new check is `web/scripts/test-<name>.mjs` (or `app/scripts/test-<name>.cjs`)
that exits non-zero when it fails, and nothing else. The package.json lines name
no test file on purpose: when they did, every two tickets that added a test
conflicted on that one line.

The daemon's `scripts/ci.sh` discovers `scripts/test_*.py` and then runs
`pytest -q tests`. `sh scripts/ci.sh --list` prints the selection without running
it; `--scripts` and `--pytest` run one half each, and `scripts/check.sh` runs the
two halves side by side. Named exclusions are `test_live.py`, which needs a real Claude sign-in
and spends model turns, and `test_screen.py`, which reads and writes the actual
OS clipboard and needs a desktop. `test_ask_for_live.py` is an offline config
fixture and is included. `scripts/smoke.py` and `scripts/e2e.py` remain manual live checks.
Local checks, CI and release use the same daemon and app test entrypoints.

The app suite requires the daemon Python for its isolated loopback socket and
outbox fixtures; set `PY` to its absolute path. These use dummy providers and
temporary homes, never an existing daemon or real provider account. Missing
fixture dependencies fail the suite. The app CI job installs only the app's
Node dependencies; phone/web parity resolves shared libraries from that install.

If you moved or renamed anything under `docs/`, that last one is the check that
notices. `scripts/test_check_links.py` is the checker's own test, and it is the
one to run if you touch the checker.

`cd web && npm run test:ui` drives a real browser over the DevTools protocol:
every `web/scripts/test-*-ui.mjs`, which between them cover the board, the
composer, the panes, the chat head, the media, the themes, the usage figures,
the language check and the ustabasi wall, with the layout jsdom cannot see. It
needs a Chrome on the machine (`CHROME=/path/to/chrome`), so it is neither in CI
nor a part of `scripts/check.sh`. Run it, or the one file of the screen, when
you change how a screen of the panel looks or what it does.

`app/scripts/ustabasi.flow.yaml` is the same idea for the phone, driven by
[Maestro](https://maestro.mobile.dev) on a real build: open the wall, find the
ticket under its project's heading, watch a running one fill with what its
agent is printing, look at the steps behind the (i), then answer the one that
is waiting and wait for the queue to re-open it. It needs a device, a paired
app, a blocked ticket and a running one, so it is not in CI either; the header
of the file says how to run it.

`node app/scripts/divan-live.cjs studio=host:port:token mini=host:port:token` is
the same idea for the boards: it asks each paired computer for the real
`divan.snapshot` over a real socket, through the app's own `callOnce`, and prints
the merged view — every machine's freshness, the counters, and each product with
the machines it lives on. A machine given without a token
(`sleeping=10.255.255.1:8790`) is the case that cannot be staged on a desk: a
computer that neither refuses the connection nor answers it, which the view has
to render without, inside the timeout. `--again=20` polls once more after twenty
seconds, so stopping one of the daemons in between shows the rule the whole
feature rests on — its cards stay, marked with how long ago they were true, and
the totals stop claiming to be complete. It needs computers, so it is not in CI.

`node app/scripts/ustabasi-live.cjs` is the cheap half of that flow, without a
device: it asks the real daemon for the real snapshot and a real run's log, and
pushes both through the same pure modules the three screens draw from — so it
prints the grouped wall, the (i) page's checklist with the running step marked,
and the chat's turns, and fails on an empty group, a path used as a heading, a
pid on a card, two steps marked as running, a first open over the byte cap or
two turns sharing a key. `--watch=30` holds one cursor open at the hook's own
interval, which is the only way to see a turn arrive. It needs the queue on the
machine, so it is not in CI; with no queue it says so and exits 0.

Both readings of a run's log — the daemon's, which pages it, and the app's,
which turns those pages into a chat — are checked against one recording,
`app/scripts/fixtures/run.log`. `app/scripts/fixtures/README.md` says where it
came from and `scripts/capture-run-fixture.py` is how to replace it. That
script scrubs a home directory out of the recording in both the forms a run log
writes one — `/Users/<name>` and the dash-joined slug `-Users-<name>-` — and
`scripts/audit.py` fails on either, because a fixture went out carrying the
second one while both sides were only looking for the first.

`scripts/e2e.py` is the one that spends real model turns. Run it when you have
touched the session or the provider adapters.

All of it at once, the way CI runs it, on your own computer:

```bash
sh scripts/check.sh                # audit, docs, daemon, ustabasi, app, web and people, side by side
sh scripts/check.sh daemon web     # only those parts
```

It ends `all parts passed` or names the part that failed and shows the end of
its log. It runs on the one Python you have, so the two ends of the range are
still CI's to check. With no parts named, the ticket queue's suite runs only
when the change can reach it (`scripts/ustabasi-affected.sh` holds the list)
and its line says `skipped` otherwise; CI runs it on every push, and
`sh scripts/check.sh ustabasi` runs it always.

Everything above except `smoke.py` and `e2e.py` also runs on CI
(`.github/workflows/ci.yml`) against the two ends of the supported Python range,
because the middle is what everybody develops on and the ends are where it
breaks. `scripts/audit.py` runs there as well, on the tracked files only — the
history is a report for a person, not a build step (see `docs/audit/`).

If you changed the panel, commit the rebuilt `daemon/divan/webui/`?
**No** — it is gitignored. The daemon builds it, or the installer does.

## Releasing

The tag is the version. Three files carry a copy of the number, and the only
reason they exist is that a wheel installed without git has nothing to ask —
so one script writes all of them and the tag, in one commit:

```bash
python scripts/release.py minor --dry-run   # say what would happen
python scripts/release.py minor             # writes, commits, tags
git push origin main --follow-tags          # yours to do
```

The changelog entries are the commit subjects, which is the other reason this
file asks for subjects that say what is now true. Pushing the tag runs
`.github/workflows/release.yml`, which refuses a tag whose copies of the number
disagree with it, refuses one that is not an ancestor of `origin/main`, runs the
tests, builds the panel, and publishes the release with a wheel attached. Before
upload, `python scripts/check-wheel.py dist/*.whl` opens that exact wheel: it
requires `index.html`, `build.json` and the entrypoint assets, rejects
`dev-host.json`, and compares every built panel file (including lazy chunks)
with its bytes in the archive. The ignored panel is included in both sdist and
wheel; a source-folder check alone is not a packaging check.

Do not tag by hand. A version nothing verifies is a version nobody raises —
`__version__` said `0.1.0` on two computers that were weeks apart, and that is
the whole reason any of this is here.

What a daemon reports is derived, not declared: `git describe` gives `v0.2.0`
on a release and `v0.2.0+7` seven commits past one, so a machine following
`main` between releases says so instead of rounding down.

## House rules

**Language.** Everything is English — code, comments, commit messages,
documentation and every string either client shows. `python scripts/audit.py`
fails on anything else, so this is checked rather than asked for. Words a
feature needs in another language (what a call says and listens for) are data
in a language pack on the computer, outside the repository (`daemon/divan/lang.py`).
No Turkish word and no Turkish-only letter (dotless i, soft g, cedilla s and
c) goes into a tracked file anywhere else, comments, tests and fixtures
included: a test that needs non-English text uses a marked data block. The scan also runs before every push
from a checkout that has run `git config core.hooksPath scripts/hooks` once
(`scripts/hooks/pre-push` reads the commit being pushed), so a red scan is
caught on the machine instead of on main.

The app and the panel each keep their strings in one table (`app/src/i18n.ts`,
`web/src/lib/i18n.ts`) rather than inline. The daemon tags every user-visible
error with a stable `code` in `daemon/divan/errors.py`; a new code
means a new entry in `ERR_KEYS` in both clients.

**Comments explain why.** The codebase leans on comments that say what a piece
of code is defending against, not what the next line does. Match that. A
comment that restates the code is worse than no comment.

**Commit messages are sentences, not labels.** `A reader that outlives the
turn`, not `fix: client.py`. Say what is now true that was not true before.

**No secrets, ever.** Tokens are stored as sha256. Paths under
`~/.divan/` are machine state and are gitignored. `daemon/divan/secrets.py` is
the reference list of credential shapes (`security.py` redacts logs and bubbles
from it, while `ustabasi/ustabasi/redact.py`, `daemon/divan/hermes_host.py` and
`scripts/mac-security-audit.sh` carry standalone copies); if you add a
credential format, add the pattern there and in `scripts/secret_samples.py`.

**Security changes get their own PR.** The permission policy, the dangerous
command list, `allowed_roots` / `denied_paths`, and anything touching pairing
or tokens. Small, readable, and on its own.

## What is welcome

- Android. The protocol is platform-neutral and `app/` is Expo; the work is
  real but nothing in the design is in the way.
- More provider adapters — `daemon/divan/providers/` is a small
  interface and Claude Code and Codex are both implementations of it.
- Bug reports with the daemon log (`~/.divan/logs/daemon.log`) and what
  the phone showed. Scrub paths you would rather not publish.

## What is not

Anything that puts a server of ours between the phone and the computer, or a
server of anybody's that can read what passes. That is the one design decision
the whole project is built around: your machine, your account, your network,
no middle. The relay in `relay/` is the edge of it, not an exception to it:
whoever uses one runs it, and it carries TLS it holds no key to.
