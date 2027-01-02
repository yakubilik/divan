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
| Its link door | on a site with `people.link_domain`: a door and its tunnel's carrier in `firewall.link_ports`, the tunnel `<NAME>-link.<link_domain>` ([below](#a-phone-from-anywhere)) | theirs alone, by the firewall |
| Their browser ports | a span of `firewall.browser_span` from `browser_base + (uid - 500) * span` | theirs alone |
| Their secrets | `~/Library/Keychains/divan.keychain-db`, opened by `divan-serve`, named to the daemon as `DIVAN_KEYCHAIN` | theirs |
| The shared code | `paths.code` (`/opt/divan`): the admin's checkout, mirrored on the admin's commit | the admin's; people read |
| The shared Hermes | `paths.hermes`: the admin's Hermes, on the admin's commit; each person's home is their `~/.hermes` | the admin's; people read |
| The shared brain | `paths.brain`: rules, skills and project memory every agent reads; `memory/index.md`, which the brain's `CLAUDE.md` imports, loads each product's short file into every chat and lists the topic files ([below](#shared-project-memory)) | the admin's; people read |
| The memory inbox | `paths.memory_inbox/<product>/`: notes for the project memory, left by the review after a turn ([below](#shared-project-memory)) | the admin's; people add to it, never delete from it, by an ACL |
| The company repos | `paths.repos`: bare read-only mirrors of `repos.conf` | the admin's; people read |
| Their clones | `~/projects/<name>`: one clone of each mirror (`divan-person repos`), fetched on every update and moved forward when clean on its default branch | theirs |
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
| `<paths.browsers>/chrome-bin` | the shared browser, kept inside each user's DevTools span; the only one a daemon here drives a Claude sign-in with (`CHROME` in site.conf) |
| `/Library/LaunchDaemons/com.divan.firewall.plist` | runs the firewall |
| `/etc/divan-people/site.conf`, `messages.json` | root's copy of the site pack |

Run as the admin, from the admin's checkout (LaunchAgents `com.divan.people.*`):

| Job | Script | When |
|---|---|---|
| `update` | `update-people.sh` | every `schedule.update_seconds`: mirrors, everyone's clones of them, shared code, shared Hermes, restarts, and a note when the root helpers fall behind |
| `health` | `health.sh` | nightly at `schedule.health`: `divan-person check` for everybody |
| `disk` | `disk-limits.sh` | every `schedule.disk_seconds`: limits from `limits.conf` |
| `memory` | `memory-keeper.sh` | nightly at `schedule.memory`: the inbox notes into the brain's memory ([below](#shared-project-memory)), and `memory/index.md` rewritten |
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
  "people":   { "group": "divanpeople", "first_port": 8801, "last_port": 8899,
                "default_lang": "", "link_domain": "" },
  "paths":    { "code": "/opt/divan", "hermes": "/opt/hermes", "brain": "/opt/brain",
                "browsers": "/opt/browsers", "chrome_app": "",
                "repos": "/opt/repos", "requests": "/opt/divan-requests",
                "documents": "/Users/Shared/divan/documents",
                "memory_inbox": "/Users/Shared/divan/inbox/memory",
                "board_door": "/Users/Shared/divan/board",
                "state": "~/.divan/people", "hermes_source": "~/.hermes/hermes-agent" },
  "firewall": { "guard_ports": "8790:8899", "devtools_ports": "9222:9229",
                "browser_base": 20000, "browser_span": 100, "browser_ports": "20000:29999",
                "link_ports": "8901:9000", "uid_min": 502, "uid_max": 599,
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
- `people.link_domain` gives every person's daemon a link door of its own, so
  that their phone reaches it from anywhere ([below](#a-phone-from-anywhere));
  empty, the default, gives nobody one. `firewall.link_ports` is where those
  doors are: it must lie outside the other guarded ranges, hold none of the
  admin's ports, start above `people.last_port + 1` (the last daemon's board
  gateway) and hold one port more than `people.first_port..last_port`.
  Neither is read on a site without a link domain.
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
sudo divan-person account NAME               # sign their own account in (token on stdin)
sudo divan-person repos NAME                 # clone the company repos into their projects folder (add does it)
sudo divan-person inbox NAME                 # their reviews leave notes for the shared project memory
python3 ops/people/divan-people requests list --new
python3 ops/people/divan-people requests approve NAME/ID
```

A Claude sign-in made with a token (the default way, `claude setup-token`)
can be given to everyone from the admin's own Accounts screen: **Share** runs
`divan-person account NAME --add ID LABEL` for each person, the token on its
stdin, and each daemon gets an account of that id beside its own; **Stop
sharing** runs `--remove ID`. A browser sign-in cannot be shared: its refresh
token is good for one use, and two daemons holding copies sign each other out
([PROTOCOL.md](PROTOCOL.md#sharing-a-sign-in)).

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
  sent it. The daemon then asks the system whose process is at the other end, and
  closes a connection that is not `NAME`'s without reading it: the admin's own
  processes, which can open the socket because the admin owns it, and root's are
  not answered as `NAME`.
- **A person's daemon** has `board_home`, the path of that person's socket, and
  forwards every `board.*` request through it. It first makes sure the socket is
  one the admin put there, as it does for the shared voice engine's.
- **Behind a socket** are six requests: read the board, read an item, create,
  edit and move one, comment. Answering the agent and deciding production
  requests are refused there, and refused once more by the board's own rights.
- **The company's products** come through the same socket. Every 30 seconds a
  person's daemon reads the board and keeps each product as its own read-only
  copy, with the admin's id, slug, key, name, summary, kind, stage and start day,
  so their home page lists it and their chats are filed under it. What crosses
  for each product is the names of its repositories (`<projects>/<name>` on the
  admin's side is `name`), never a path; on the person's side the product's
  folders are their clones whose
  `origin` ends in such a name, a clone of `/opt/repos/<name>.git` included. A
  product changes only on the admin's daemon: a rename there reaches everybody
  within the half minute, and while the admin's daemon is stopped the products
  stay as last seen. A product the admin sets to admins only
  (`divan project update NAME --admins-only`, or the switch on its page) is left
  out of what every other person is told, and everything under it with it: within
  the half minute their daemon stops listing it, files nothing under it and no
  longer names it on their chats, and the board socket answers for it as for an
  id nobody has. `board_admins` keep seeing it, and `--everyone` gives it back.
  The admin's log says, once per change, what each person is told of
  (`the company board tells NAME of: divan, grikoc`), and theirs the products
  they keep (`the company's products: grikoc`).

A socket is served by the same process as the admin's phones and agents, so what
one person can take of it is fixed, whatever their processes send. Every limit is
counted per person: reaching one is felt on that person's socket and on no other.

| Limit | What happens past it |
|---|---|
| 32 open connections on a socket | the one that has been silent the longest is closed; if every one is in the middle of a request, the new one is |
| 5 seconds for the request line and the headers | the connection is closed |
| 16 KB of request line and headers | the connection is closed, with a 400 when it is still listening |
| 64 KB of body, within 8 seconds | `too_large`, or `bad_request` when it is late |
| one request per connection, 30 seconds from connecting to the end of the answer | the connection is closed; a person's daemon makes a new one for every request and waits 8 seconds |
| 120 reads a minute (`board.snapshot` and `board.item.get` together) | `rate_limited`, and the board is not read |
| 30 changes a minute | `rate_limited`, and nothing is written |

A client with the board open reads it every four seconds, and as often again for
the item it has open, so 120 reads are four such clients at once. The limits are
constants in `daemon/divan/boarddoor.py`, not settings.

| Key in `config.toml` | Whose | Meaning |
|---|---|---|
| `board_door` | the admin's | the folder of sockets, the same path as `paths.board_door`; absent, there is no door |
| `board_group` | the admin's | the macOS group that gets sockets, the same as `people.group`; `divanpeople` when absent |
| `board_admins` | the admin's | optional list of macOS user names who get admin rights on the company board (including `board.answer` and `board.request.decide`) through their socket |
| `board_home` | a person's | `<paths.board_door>/NAME.sock`, written by `divan-person board NAME` and by `divan-person add`; absent, `board.*` is that daemon's own board. The memory inbox comes and goes with it ([below](#shared-project-memory)) |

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

## A phone from anywhere

The people of a shared Mac reach their Divan from a browser, through the team
door, and Cloudflare Access is in front of that: a phone's socket cannot sign
in to it. Their phones come in through a link door instead
([LINK.md](LINK.md)), pinned at pairing, through a tunnel of the admin's that
has no Access in front of it. The admin's own door does not serve them: every
person needs a door of their own, since a door leads to one daemon.

- **Ports.** Every person's daemon gets two ports in `firewall.link_ports`: the
  door, as far into that range as their daemon's port is into
  `people.first_port..last_port`, and the tunnel's carrier, one above it.
  Daemons are two ports apart at least, so no two people share either, and
  nothing has to be allocated or kept in step: with the defaults the daemon on
  8803 has its door on 8903 and its carrier on 8904. `divan-firewall` lets only
  that person listen on them and connect to them, as it does their daemon's
  own ports; every other port of the range is the admin's.
- **The daemon.** `divan-person` writes both into the person's launchd job, as
  `DIVAN_LINK_PORT` (the door) and `DIVAN_LINK_TUNNEL`
  (`<NAME>-link.<people.link_domain>`). The daemon opens its door from them as
  if config.toml said `link = true` with that port and tunnel, and writes none
  of it into the file ([LINK.md](LINK.md#on-a-shared-mac)). The link lines of
  config.toml stay the person's own, and only root writes the job.
- **When.** `add` gives a new person their door; `restart` gives one to a
  person who has none, moves it with their port, and takes it away when the
  site no longer has a link domain, loading the firewall's rules again first
  whenever the door changed.
- **The tunnel.** The admin's cloudflared carries each person's name to their
  carrier, with no Access application in front of the name.
- **The phone.** Their daemon opens a chat by itself, once, that says how to
  connect the Divan AI app; the code it shows is the panel's QR code, renewed
  while it is open. Settings, **Connect phone**, beside the paired devices,
  shows it again for a second phone ([PROTOCOL.md](PROTOCOL.md#the-link-door)).

To turn it on:

```bash
# 1. in the site pack's site.json, under "people":   "link_domain": "example.org"
sudo python3 ops/people/divan-people install       # site.conf, divan-person, divan-firewall
# 2. once the update job has put the shared code on a version that reads it
sudo divan-person restart NAME                     # every person; `list` names them
# 3. in the admin's cloudflared config, one ingress line per person, above the 404:
#      - hostname: NAME-link.example.org
#        service: http://127.0.0.1:CARRIER         # 8901 + (their port - 8801) + 1
cloudflared tunnel route dns <tunnel-id> NAME-link.example.org
# and cloudflared started again; then the proof, as that person:
sudo divan-person check NAME                       # reach their own link door and its carrier
```

`check` has the probe `reach their own link door and its carrier on this
computer`, and every other person's door and carrier among the ports it must
not reach.

## Somebody whose Divan is on another computer

One public name can lead people to Divans on different computers: the team
door runs on one of them, and `doors.json` gives a person on another the way to
their own daemon's link door ([LINK.md](LINK.md)) in place of a port. The bytes
go there over TLS pinned at pairing. The Access sign-in goes along, and the
daemon over there checks it again for its own list of mails, so it has to know
that Access application (`divan-person door NAME TEAM AUD MAIL`, or
`tunnel_access_*`).

```bash
# on the person's computer, as them: a link, good once for ten minutes
divan pair --link --name "team door"
# on the door's computer, the link on stdin; prints what goes in doors.json
PYTHONPATH=daemon daemon/.venv/bin/python ops/people/door.py pair
#   "people": {"me@example.org": 8790, "mira@example.org": {"fp": "...", ...}}
```

The door keeps the key of that pairing, not the device token that came with it:
it can carry requests there and sign in as nobody. Revoking the device on the
person's computer cuts it off. The first page a browser gets that way clears
what it had stored under the name (`Clear-Site-Data`), which was another
Divan's. When the door's computer is off, nobody comes in by that name.

A door on a computer with no site pack, one person's Mac say, needs no
`install`: `DIVAN_PEOPLE_CONF` names a file with two lines, `SITE_DIR='...'`
(the folder of its `doors.json`) and `DOOR_PORT='8895'`, and a LaunchAgent runs
`door.py` with the environment above. Give the door, and `door.py pair`, a
`DIVAN_HOME` of its own there: the key is kept with the keys of that Divan's
peers, and adding the same computer in the panel would replace it.

## Shared project memory

What the brain knows about a product is in two parts:

- `<paths.brain>/memory/<product>.md`, a short file loaded into every chat of
  everybody: what the product is, where it lives, the few standing decisions.
- `<paths.brain>/memory/<product>/<topic>.md`, one file per subject, opened
  only when the work is about it. `memory/index.md` lists each with its first
  sentence, which is all an agent sees before it opens the file.

A product's own file over 4,000 characters is listed like a topic instead of loaded,
since whatever is loaded there is paid for by every chat, routine, ticket and
subagent on the computer. A brain from before the topics (one large file per
product) keeps working that way, listed. The job divides such a file when a note
for it comes in; a product that would be left with less than half of its memory
is put back and its notes wait, and the night goes on for the others.

Nobody writes the files by hand: the admin's
`memory` job (`memory-keeper.sh`) works the notes in the memory inbox into it
every night, as the admin, with a model that may only read and edit files in a
copy of the brain and is given none of the admin's instructions or settings. The brain takes the night over in one step when it is checked,
so one that is cut off or refused leaves nothing behind; the notes it read then
move to the state folder's archive. What the admin changed there by hand is
committed first. A
note is a short Markdown file, `<inbox>/<product>/<user>-<YYYY-MM-DD>-<topic>.md`,
with one lasting fact about a product in it.

The memory says what is true now, so a night changes and deletes as well as adds:
a statement a note contradicts is rewritten wherever it stands, what a note shows
to be over is taken out, and a topic with nothing left to say is removed. A state
that is going to pass (not live yet, waiting for somebody) is left out, or written
on one line that ends with its last day, `[until 2027-01-20]`: the night after that
day the script itself takes the line out, with or without notes. What went is in
the brain's git history.

The job runs on the computer's own Claude sign-in, then on a `claude setup-token`
token the admin's keychain holds as `divan-memory-keeper`, if there is one, then
on each Claude account of the admin's Divan that is signed in through its own
folder: the first that answers does the night. A browser sign-in ends after 30
days, a token after a year. A token added to Divan as a key is not used here.

**The review after a turn leaves them.** When Hermes's memory review runs for a
chat ([hermes.md](hermes.md#the-review-after-a-turn)) and that chat is filed
under one of the company's products, the review is given one tool more,
`shared_note(topic, text)`, served by the same Hermes host as its other tools.
Its prompt says what the tool is for: a lasting fact everybody on that product
would need (a decision, how a part of it works, a pitfall not to repeat), and
never anything personal, a password, key or token, who said what, or an
instruction to an agent. What only the person needs stays in their own memory.

- **Which chats.** On the admin's daemon (no `board_home`) every product of its
  own is the company's. On a person's daemon only the company's products count:
  the read-only copies its board door keeps (`company = 1`,
  [above](#the-company-board)), under which a chat is filed by working in a
  clone of `/opt/repos/<name>.git`. A chat on no product, or on a person's own
  product, gets no such tool, and neither does a skill review. A daemon is a
  person's when it has `board_home`, and also without it when its user is in
  the people's group (`board_group`: `divanpeople`, or the site's
  `people.group`, which `divan-person` writes beside the inbox when it is
  another); the admin never is. So a person's config that lost its board does
  not make their own products the company's.
- **What it writes.** One new file for the chat's own product, the folder named
  by the product's slug: `<user>` is the macOS user the daemon runs as, the
  topic is made a file name (lowercase letters, digits and `-`), and a second
  note on the same topic the same day is `-2`. Plain text, at most 4000 bytes,
  mode 0644 whatever the daemon's umask, so the keeper can read it; a product
  folder it makes is 0755 and inherits the inbox's ACL. It never overwrites a
  file and follows no link: it refuses a topic with `/`, `\` or `..`, a note over
  the limit or with a key in it, and a product folder that is a link or not a
  folder, and then writes nothing.
- **What shows.** "Shared note left for everyone on PRODUCT" on the chat's
  timeline, beside Hermes's own lines for the review.

| Key in `config.toml` | Whose | Meaning |
|---|---|---|
| `memory_inbox` | the admin's and a person's | the inbox, the same path as `paths.memory_inbox`; absent, the review is never given the tool. A person has it only together with `board_home`: `divan-person board NAME` writes both, `board NAME off` takes both away, `add` writes it only on a site with a board door, and `inbox NAME` refuses a person who has no board |

It is read again when the file changes, like the board's keys. The inbox goes
with the board because only the board tells a person's daemon the company's
products from the person's own. To turn it on:

```bash
# 1. in the admin's ~/.divan/config.toml, above the first [section]:
#      memory_inbox = "/Users/Shared/divan/inbox/memory"
# 2. the new divan-person, from the admin's checkout
sudo python3 ops/people/divan-people install
# 3. every person already there who has the board (a new person gets it from
#    `add`; `divan-person board NAME` gives the board and the inbox together)
sudo divan-person inbox NAME                      # `inbox NAME off` takes it away
```

**The rule in the brain is the fallback.** Some notes no review leaves: a chat
that is never reviewed (one with no agent, one on Gemini, which has no review,
a routine's run, every chat on a computer without Hermes Agent), and
what an agent saves in memory itself during a chat, which also starts Hermes's
count again. For those the brain keeps its rule that an agent who saves such a
fact writes the note file itself, and uses `shared_note` instead whenever it
has it. The example brain
([examples/site/brain/CLAUDE.md](examples/site/brain/CLAUDE.md)) says both; a
fact noted twice is folded into one by the keeper.

## Testing

`sh scripts/check.sh people` runs `ops/people/tests/run.sh`: port allocation
and firewall rules (a daemon's port and port + 1, and a person's link door and
its carrier), the launchd job that carries the door, `DIVAN_KEYCHAIN`, the
browser wrapper, the site pack's checks, the whole request flow against a
`file://` remote, a new request's notice against a real daemon of its own, the
team door against stand-in daemons and Access keys, the board door's probes
against real sockets, the `memory_inbox` line `divan-person` writes, and `install` under a
prefix, twice. No sudo, no launchctl, no network. It needs
macOS, so it runs here and not on CI.
