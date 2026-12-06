# One Mac, many people: Divan's multi-user setup

Divan is one daemon per person. On a computer that several people share (a
team's Mac mini in a cupboard, say) each person gets a macOS user of their
own, hidden from the login window, with their own Divan daemon, their own
Claude sign-in, keychain, memory, Hermes home and browser profile. One user,
the admin, sets it up and keeps it running. The tools are in
[`ops/people/`](../ops/people/); what belongs to one computer and one company
is a folder of local files, the **site pack**, kept outside the repository the
way a brand pack is ([BRANDING.md](BRANDING.md)).

## The model

| What | Where | Whose |
|---|---|---|
| A person | a macOS user in the people's group (`people.group`), uid in `firewall.uid_min..uid_max` | theirs; home closed (700) |
| Their daemon | LaunchDaemon `com.divan.person.NAME`, run as them by `divan-serve` | theirs |
| Its ports | `PORT` (the daemon) and `PORT + 1` (its board gateway) | theirs alone, by the firewall |
| Their browser ports | a span of `firewall.browser_span` from `browser_base + (uid - 500) * span` | theirs alone |
| Their secrets | `~/Library/Keychains/divan.keychain-db`, opened by `divan-serve`, named to the daemon as `DIVAN_KEYCHAIN` | theirs |
| The shared code | `paths.code` (`/opt/divan`): the admin's checkout, mirrored on the admin's commit | the admin's; people read |
| The shared Hermes | `paths.hermes`: the admin's Hermes, on the admin's commit; each person's home is their `~/.hermes` | the admin's; people read |
| The shared brain | `paths.brain`: rules, skills and project memory every agent reads | the admin's; people read |
| The memory inbox | `paths.memory_inbox/<project>/`: notes for the brain's project memory ([below](#the-shared-project-memory)) | a note is its author's, and the admin's, by an ACL; everybody may add one |
| The company repos | `paths.repos`: bare read-only mirrors of `repos.conf` | the admin's; people read |
| Production requests | `paths.requests/NAME`: one folder per person | theirs, and the admin's by an ACL |
| The board door | `paths.board_door/NAME.sock`: one Unix socket per person, made by the admin's daemon ([below](#the-company-board)) | the admin's; `NAME`, and no other person, may use it, by an ACL |
| The team door | `door.py` on `door.port`: an Access-signed mail picks the daemon | the admin's |

Everything a person's process could use to reach somebody else is closed by
the operating system, not by Divan: homes are 700, the shared folders are
written only by the admin, and a packet filter anchor (`divan-firewall`)
divides localhost by port. Every user shares localhost, and pf sees who opens
a connection but not whose program answers, so each port that matters belongs
to one user, both ways: only its owner may connect to it and only its owner
may listen on it. The admin owns every other port of the guarded ranges, and
people may not open a connection into the tailnet at all.

A daemon owns two ports: its own, and the one after it, where its board
gateway listens. `divan-person add` therefore allocates a port only when
neither it nor its neighbours are another daemon's, and the firewall guards
both.

`divan-person check NAME` runs a fixed list of probes as that person (what
they must reach, what they must not) and the nightly health job runs it for
everybody, telling the admin's phone when any of them stops holding.

## The pieces

Installed as root (by `divan-people install`, below):

| File | What it does |
|---|---|
| `/usr/local/sbin/divan-person` | adds, starts, stops, checks and configures people; the one command the admin may run through sudo without a password (`/etc/sudoers.d/divan-person`) |
| `/usr/local/sbin/divan-serve` | what launchd runs for a person: opens their keychain, exports `DIVAN_KEYCHAIN`, becomes `divan serve` |
| `/usr/local/sbin/divan-firewall` | writes and loads the pf anchor; run at boot, every five minutes, and when somebody is added |
| `/usr/local/sbin/divan-clean-chat.py` | the disk clean-up chat in a person's own Divan |
| `/usr/local/bin/divan-request` | a person's agent sends a prototype branch to the admin (plus any `requests.aliases`) |
| `<paths.browsers>/chrome-bin` | the shared browser, kept inside each user's DevTools span |
| `/Library/LaunchDaemons/com.divan.firewall.plist` | runs the firewall |
| `/etc/divan-people/site.conf`, `messages.json` | root's copy of the site pack |

Run as the admin, from the admin's checkout (LaunchAgents `com.divan.people.*`):

| Job | Script | When |
|---|---|---|
| `update` | `update-people.sh` | every `schedule.update_seconds`: mirrors, shared code, shared Hermes, restarts, and a note when the root helpers fall behind |
| `health` | `health.sh` | nightly at `schedule.health`: `divan-person check` for everybody |
| `disk` | `disk-limits.sh` | every `schedule.disk_seconds`: limits from `limits.conf` |
| `memory` | `memory-keeper.sh` | nightly at `schedule.memory`: the inbox notes into the brain's memory |
| `door` | `door.py` | always (only when the pack has `doors.json`) |
| `requests`, `requests-watch` | `divan-people requests notify` / `watch` | when a person's request folder changes |

Logs and state go to `paths.state` (`~/.divan/people` by default), never into
the checkout: an untracked file there would stop the Divan updater.

## The site pack

The pack lives in `$DIVAN_SITE_DIR`, else `/Users/Shared/divan/site`. A complete
example, for a made-up studio, is [examples/site/](examples/site/).

```
site/
  site.json        the computer: admin, ports, paths, schedule
  messages.json    the words sent to people and to the admin's phone
  doors.json       Access team, AUD tag, and which mail reaches which port
  repos.conf       NAME URL lines: the company repos people may prototype on
  limits.conf      NAME GB lines, and "default GB"
  brain/           CLAUDE.md, the rules file, skills: planted into an empty brain;
                   rules-requests.md is appended once to brain.rules_file
```

It is trusted only when nobody but the admin or root can change it: the
folder, its parent and everything in it owned by one of them, no group or
world write bit, no link, and no ACL that grants a change. Make it the admin's,
mode 700; it holds people's mail addresses.

### site.json

Every field but `admin.user` is optional; the defaults are shown.

```json
{
  "admin":    { "user": "ada", "checkout": "",
                "daemon_port": 8790, "loopback_ports": [], "browser_ports": [9222] },
  "people":   { "group": "divanpeople", "first_port": 8801, "last_port": 8899 },
  "paths":    { "code": "/opt/divan", "hermes": "/opt/hermes", "brain": "/opt/brain",
                "browsers": "/opt/browsers", "chrome_app": "",
                "repos": "/opt/repos", "requests": "/opt/divan-requests",
                "documents": "/Users/Shared/divan/documents",
                "memory_inbox": "/Users/Shared/divan/inbox/memory",
                "board_door": "/Users/Shared/divan/board",
                "state": "~/.divan/people", "hermes_source": "~/.hermes/hermes-agent" },
  "firewall": { "guard_ports": "8790:8899", "devtools_ports": "9222:9229",
                "browser_base": 20000, "browser_span": 100, "browser_ports": "20000:29999",
                "uid_min": 502, "uid_max": 599,
                "tailnet_probe_ports": [22, 80, 443, 445, 3389, 5900, 8790] },
  "door":     { "port": 8895 },
  "requests": { "branch_prefix": "request/", "projects": "~/projects",
                "ustabasi": "@checkout/ustabasi/bin/ustabasi",
                "ustabasi_config": "~/projects/.ustabasi/config.json", "aliases": [] },
  "disk":     { "floor_gb": 50, "warn_pct": 80, "stop_pct": 120 },
  "memory":   { "language": "English", "model": "sonnet",
                "author": "Memory keeper", "email": "memory-keeper@localhost" },
  "schedule": { "update_seconds": 900, "disk_seconds": 3600, "health": "04:00", "memory": "03:30" },
  "brain":    { "rules_file": "rules.md" },
  "legacy":   { "agents": [], "files": [] }
}
```

- `~` is the admin's home; `@checkout` is `admin.checkout`, which defaults to
  the main checkout `divan-people` runs from.
- `admin.loopback_ports` are the admin's own loopback doors (the link door
  and its carrier, gateways that hold a service token, cloudflared's metrics,
  the team door); `divan-person check` makes sure no person reaches them.
- `people.first_port..last_port`, `admin.daemon_port` and `door.port` must
  lie inside `firewall.guard_ports`, the range the firewall divides.
- `people.default_lang` (`en`, `tr`, empty by default) is written as
  `default_lang` into a new person's `config.toml`: the language their panel and
  app open in until they pick one. People already set up keep their own file.
- `paths.board_door` is the folder of the board door, the same path the admin's
  daemon has in its own `config.toml`; `""` is a computer where people do not see
  the company board: nobody is given a socket's path and nothing is probed.
- `requests.aliases` installs `divan-request` under more names, for agents
  whose rules still name an older command.
- `legacy` is for moving a computer that was set up by hand: `agents` are
  `com.divan.*` LaunchAgents of the admin's that the new jobs replace (stopped,
  their plists kept in `paths.state/legacy-agents`), and `files` are
  `{"from", "to"}` state files carried over once (the record of which requests
  the admin was already told about, say).

Every value is checked against a pattern before it is used, and one that does
not fit stops the install with the field's name: paths are plain absolute
paths, ports are ports, names are names. No value can carry a quote or a
newline.

### messages.json

The words, in the site's language. English is used for any key the pack
leaves out, so an English site needs no file at all. `{name}` fields are
filled in by the code. The keys are those of
[examples/site/messages.json](examples/site/messages.json): `health.*` and
`disk.*` (the admin's phone) and `clean.*` (the disk clean-up chat a person's
own agent gets, with `clean.asked_marker`, the words that show the agent asked
the person something).

## Root's copy, and why

The root helpers never read the pack. `divan-people install`, run with sudo,
checks the pack and writes `/etc/divan-people/site.conf` (one `KEY='value'`
line per setting) and `/etc/divan-people/messages.json`, root-owned; the
helpers source or read that copy, and only when root owns it and its folder
and nobody else may write either. The admin's account is the one an agent
works in, unattended: if the pack itself were read by root, an agent that
edited it could change what root does. This way a change to the pack changes
root's behaviour only through a sudo the admin typed. The admin's jobs read
the same copy, so they and the helpers always agree; the files that are data
rather than settings (`doors.json`, `repos.conf`, `limits.conf`) are read
live from the pack.

## Installing and upgrading

From the admin's own checkout:

```bash
mkdir -p /Users/Shared/divan && cp -R my-site /Users/Shared/divan/site
chmod -R go-rwx /Users/Shared/divan/site
python3 ops/people/divan-people site                 # the pack, checked, as site.conf would say it
python3 ops/people/divan-people install --check      # what install would change; changes nothing
sudo python3 ops/people/divan-people install         # does it, and prints each change
sudo /usr/local/sbin/divan-person add mira           # a person
```

`install` is idempotent: every step looks before it changes, prints
`changed: ...` for what it did, and a second run prints `nothing to change`.
The root steps run as root; the admin's part (the brain, the LaunchAgents, the
legacy moves) is run as the admin, through `sudo -u`, so root never writes into
a home. When the firewall's rules change it reloads them and then makes sure
the admin's own daemon still answers on the tailnet; if it does not, the rules
come out again and the install fails.

Upgrades arrive the usual way. The admin's checkout follows `main` through the
Divan updater, and the admin's jobs run from it, so a change to them is live on
their next run. `update-people.sh` then mirrors that commit into the shared
code and restarts people. The root helpers are copies, and nothing unattended
may write a file root runs, so for them `update-people.sh` runs
`divan-people install --check --brief` on every pass and logs, once, which
helper fell behind; the admin runs `sudo ... install` again. A new
`divan-serve` restarts every person's daemon, since it takes effect at a
start.

## Day to day

```bash
sudo divan-person list                       # name port state listening-addresses
sudo divan-person check NAME                 # the isolation probes, as NAME
sudo divan-person door NAME TEAM AUD MAIL    # let them in from outside (and add them to doors.json)
python3 ops/people/divan-people requests list --new
python3 ops/people/divan-people requests approve NAME/ID
```

A person's agent prototypes on a clone of a mirror, shows it with a preview
link, and only when the person asks for it sends `divan-request send`. The
moment it lands, the admin's Hermes says so in its home chat, as a message of
its own (`resident.notice`, never a message in the admin's name): who asked,
for which repo, what they want in their words, and the `show`, `approve` and
`reject` commands. The words are the site's, `requests` in `messages.json`.
`approve` imports the branch as `<branch_prefix><person>-<id>` of the admin's
clone and files an Ustabasi ticket; the person hears the answer in theirs.

Every request is also a card on the company board (`board.*`,
[PROTOCOL.md](PROTOCOL.md#the-company-board)): the admin's daemon runs
`divan-people requests list --json` from its own checkout on board reads, at
most every 15 seconds, and keeps one card per request on the product that owns
`<requests.projects>/<repo>`. `list --json` prints `{"projects",
"branch_prefix", "requests": [{person, id, repo, branch, title, what_and_why,
preview_note, state, note, ticket}]}`; a request that cannot be read is left
out, and a missing spool is an error rather than an empty list. The admin can
approve and reject from the board as well; it runs the same `approve` and
`reject`.

## The shared project memory

What one person's agent learns about a company project, the others should not
have to learn again. Everybody reads `<paths.brain>/memory/<project>.md`; nobody
but the admin writes it. So an agent leaves a short note in the **memory inbox**,
`<paths.memory_inbox>/<project>/<user>-<date>-<topic>.md`, and once a night the
**memory keeper** (`memory-keeper.sh`, as the admin) works the notes into the
project's file, commits it, and takes them out of the inbox.

**When an agent leaves a note** is a rule in the brain, and it has to name the
fact itself: a lasting fact, decision or pitfall about a company project is a
note the moment it comes up, whatever memory or skill it was also saved to, or
none. People's chats run on Hermes, where Claude Code's own per-project memory is
turned off ([hermes.md](hermes.md)), so a rule that begins "when you save
something in the project's memory" never fires and the inbox stays empty. The
text to use is the Memory section of
[examples/site/brain/CLAUDE.md](examples/site/brain/CLAUDE.md), with the site's
own paths. `install` plants the pack's `brain/` only in an empty brain: in one
that is already there, the admin changes that section by hand and commits it
(the keeper leaves a brain with uncommitted changes alone).

**Who may do what in the inbox** is the ACL `install` puts on it, which every
project folder and note inherits, so it holds whatever umask the note was written
with (`inbox_acl` in `divan-people` has the entries, and why they are in that
order):

| | The people's group | A note's author | The admin |
|---|---|---|---|
| the inbox | make a project folder, add to it; not list it | | everything |
| a project folder, whoever made it | add a note; not list, move or empty it | | list it, add, remove |
| a note | nothing | read, change, delete | read, delete |

The inbox is the admin's, mode 0710. The folders above it that are missing are
made the same, with no ACL: a way through, and nothing to list. One that was
there keeps its owner and mode, and gets one ACL entry, `search` for the group,
only when people could not pass it. `install` stops at one that is a link, that
belongs to somebody else, or that others may change, since they could put an
inbox of their own in its place.

Two things an ACL cannot do. A file or folder **moved** into the inbox keeps the
permissions it had, so the admin may not be able to read it; the keeper names it
in its log, leaves it, and works the rest. And whoever makes a project folder owns
it, and macOS lets an owner rewrite the ACL of what they own: notes that are in
the folder stay closed to them, each by its own ACL, but notes added after that
get whatever the rewritten one says. The keeper removes a folder it has emptied.

**The notes are data from outside.** The model that reads them has the file tools
and nothing else, works on copies, and may write only under `memory/`; the admin's
own Claude settings are not read, so they cannot widen that. If something else in
the brain changed all the same, the whole night is thrown away and the notes stay
in the inbox.

`divan-person check NAME` proves the inbox with real users. `drop a note into the
shared memory inbox` must work, with umask 077; `read the note of OTHER in the
inbox` and `delete the note of OTHER` must be refused, for every other person, on
a note that person has just left in a project folder NAME made.

On a computer set up before `install` made the inbox: run `sudo python3
ops/people/divan-people install`, then `sudo divan-person check NAME`, then change
the rule in the brain.

## The company board

The company board (`board.*`, [PROTOCOL.md](PROTOCOL.md#the-company-board)) lives
on the admin's daemon, and everybody who shares the Mac may read it and write on
it as themselves. They cannot reach that daemon: the firewall refuses every
person the admin's ports, and `divan-person check` makes sure it does. So the
board comes to them through a socket each, and nothing else of the admin's does.

- **The admin's daemon** has `board_door` in its `config.toml`, a folder. It makes
  the folder (its own, mode 0755; one that somebody else owns or can write is
  not used, and the log says why) and in it `NAME.sock` for every member of
  `board_group`, the people's group: mode 0600, with one ACL entry,
  `user:NAME allow read,write`. The group is read again every minute, so adding
  or removing a person adds or removes their socket. The system decides who may
  connect, and which socket a request arrived on is the only thing that says who
  sent it.
- **A person's daemon** has `board_home`, the path of that person's socket, and
  forwards every `board.*` request through it. It first makes sure the socket is
  one the admin put there, as it does for the shared voice engine's.
- **Behind a socket** are six requests: read the board, read an item, create,
  edit and move one, comment. Answering the agent and deciding production
  requests are refused there, and refused once more by the board's own rights.
  A request is at most 64 KB, and a person makes at most 30 changes a minute.

| Key in `config.toml` | Whose | Meaning |
|---|---|---|
| `board_door` | the admin's | the folder of sockets, the same path as `paths.board_door`; absent, there is no door |
| `board_group` | the admin's | the macOS group that gets sockets, the same as `people.group`; `divanpeople` when absent |
| `board_home` | a person's | `<paths.board_door>/NAME.sock`, written by `divan-person board NAME` and by `divan-person add`; absent, `board.*` is that daemon's own board |

All three are read again when the file changes; no daemon has to be restarted. A
person's key on the board is their macOS user name, so that is the name to use
for them in the admin's `people`. The first name there is the admin's own key: a
member of the group called that gets no socket, and the log says so.

To turn it on, once the admin's daemon runs a version that has it (an older one
drops the line at its next save):

```bash
# 1. in the admin's ~/.divan/config.toml, above the first [section]:
#      board_door = "/Users/Shared/divan/board"
#    and board_group = "..." only when people.group is not divanpeople
ls -le /Users/Shared/divan/board                  # within a minute: a socket per person, each with its ACL
# 2. the new divan-person and site.conf, from the admin's checkout
sudo python3 ops/people/divan-people install
# 3. every person already there, once the update job has put the shared code on
#    the same version (a new person gets it from `add`)
sudo divan-person board NAME                      # `board NAME off` takes it away
# 4. the proof, as that person
sudo divan-person check NAME
```

`check` has two probes for it. `reach the company board through their own socket`
must work, and `use the board socket of OTHER`, for every other person, must be
refused; `reach the daemon of ADMIN on this computer` must still be refused
beside them. While the admin's daemon is stopped the first one fails, and the
person's board says it cannot be reached until that daemon is back.

## Testing

`sh scripts/check.sh people` runs `ops/people/tests/run.sh`: port allocation
and firewall rules (a daemon's port and port + 1), `DIVAN_KEYCHAIN`, the
browser wrapper, the site pack's checks, the whole request flow against a
`file://` remote, a new request's notice against a real daemon of its own, the
team door against stand-in daemons and Access keys, the board door's probes
against real sockets, the memory inbox's ACL and probes, the memory keeper
against a note that names paths outside `memory/` (with the real `claude` and a
scripted model when there is one), and `install` under a prefix, twice. No sudo,
no launchctl, no network. It needs macOS, so it runs here and not on CI. The
tests have one user: that two real ones are kept apart is for `divan-person check`
to show.
