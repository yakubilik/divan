# The panel from a browser that is not on the tailnet

The phone talks to the daemon over Tailscale, and so does the panel. That is
the design and it is the right one: WireGuard has already encrypted the hop,
there is no certificate a `100.x` address could present, and nothing is
listening anywhere a stranger can reach.

Sometimes the machine you want the panel on cannot join the tailnet — a laptop
in somebody else's house, a borrowed computer, a browser you do not administer.
This is how to reach it anyway, and what you are giving up.

## What it gives up

`bind` stops being the door. `cloudflared` runs on the same machine as the
daemon, so every request it forwards arrives from `127.0.0.1`: as far as the
socket is concerned, the whole internet is now local. The address that actually
asked is in a header, `CF-Connecting-IP`, written by Cloudflare's edge and not
by whoever connected to it.

So the door moves into the daemon, and it is `tunnel_allow_ips` in
`~/.divan/config.toml`:

```toml
tunnel_allow_ips = ["203.0.113.4"]        # addresses or CIDR, v4 or v6
```

A request that carries `CF-Connecting-IP` is served only if that address is in
the list. **An empty list refuses every one of them** — which is the point:
running a tunnel in front of this daemon opens nothing on its own. Nothing else
changes: a phone on the tailnet and `divan web` on the machine itself
never send that header and never meet the list.

### The header is believed only from this machine

Only `cloudflared` writes `CF-Connecting-IP` honestly, and it runs here, so the
daemon believes the header only on a request whose socket comes from loopback
(`127.0.0.0/8`, `::1`, `::ffff:127.0.0.1`). Anybody on the tailnet or the LAN
can write the header themselves; believed, it would let them use a tunnel-only
token off the tunnel, or send five wrong tokens in a listed household's name and
lock that household out. So a request or a WebSocket handshake that carries the
header from any other peer — or from one the daemon cannot tell — is refused
before any token is looked at: `403`, or the socket closes `1008`. It is not
counted towards the lock below, nobody is notified, and the daemon logs it at
most once per peer address every ten minutes. The board's gateway on
`port + 1` follows the same rule.

Loopback is this machine, not only `cloudflared`: any program on it, another
user's on a shared Mac included, can connect to `127.0.0.1` and write the
header. Without Access such a program can send five wrong tokens in a listed
address's name and lock it out. With `tunnel_access_*` set it cannot: every
tunnelled request must carry an Access token that verifies before a device
token is looked at or counted. On a computer that more than one person uses,
set Access.

**A `cloudflared` on another machine, forwarding to this one over the network,
is therefore not supported**: every request it forwards would be refused. Run
it on the daemon's own machine, pointed at `127.0.0.1`.

The list is re-read when the file changes, so editing it costs nothing. A
restart would drop every phone and every chat, which is too much to ask of
somebody whose provider just handed them a new address. The three
`tunnel_access_*` settings further down are read the same way.

## Which address, exactly

Not the one you think. A machine with working IPv6 will reach Cloudflare over
IPv6, and `CF-Connecting-IP` will then be a v6 address — so a list holding only
the v4 one refuses it, which is a confusing way to spend an afternoon. Open

```
https://www.cloudflare.com/cdn-cgi/trace
```

in the browser you are allowing and read the `ip=` line: that is the address
this list is about. List both families if the machine has both, and give the v6
side a prefix rather than an address — the last half of a v6 address belongs to
the interface and changes on its own:

```toml
tunnel_allow_ips = [
  "203.0.113.4",                 # the v4 address the router presents
  "2001:db8:1234:5600::/56",     # the prefix the provider delegated
]
```

A home address is a household either way. Everyone behind that router is inside
the list; the device token is what tells one machine there from another.

## Setting it up

```bash
brew install cloudflared              # or your platform's package
cloudflared tunnel login              # once, per Cloudflare account
cloudflared tunnel create divan
cloudflared --config ~/.cloudflared/divan.yml \
  tunnel route dns <tunnel-id> divan.example.com
```

`~/.cloudflared/divan.yml`:

```yaml
tunnel: <tunnel-id>
credentials-file: /Users/you/.cloudflared/<tunnel-id>.json
ingress:
  - hostname: divan.example.com
    service: http://127.0.0.1:8790
  - service: http_status:404
```

Pass `--config` on every command. With a `config.yml` already in
`~/.cloudflared/`, `tunnel route dns` will quietly point the new hostname at
the tunnel *that* file names — which is how you end up with one hostname
serving somebody else's service. Check what it printed: it tells you the
tunnel id it used.

Then the address the browser gets:

```bash
divan web --at divan.example.com --name "laptop"
```

It prints a link. The token is in the fragment, the part of a URL a browser
never sends to a server; the panel stores it and wipes the address bar. It is
kept under 100 characters, the most Cloudflare Access carries across a
one-time-PIN sign-in. The
device is its own — its own line in `devices`, `revoke <id>` cuts off that
browser and nothing else. Send the link over something you trust, and mind
that anybody who reads it in transit has the token.

## A tunnel device, and only a tunnel device

`--at` is what makes the device the tunnel's: it is written to `config.toml`
with `tunnel = true`, and the two kinds of token do not cross.

- A request that carries `CF-Connecting-IP` is answered only for a tunnel
  device's token. A phone's token, or the token of a panel opened with plain
  `divan web`, is refused there — the socket closes with 4401 and
  `/upload`, `/files` and `/screen.jpg` answer 401. It is refused but not
  counted towards the lock below: it is one of your own tokens at the wrong
  door, not a guess.
- A request without the header is answered only for a token that is *not* a
  tunnel device's. The link you sent to the laptop opens the tunnel and
  nothing on the tailnet.

So what the tunnel exposes is the devices you made for it and no others: a
phone's token that leaks is still worth nothing to anybody who is not on the
tailnet. Nothing changes for a device that was already paired — no phone has
to pair again. A browser that was given a `web --at` link by a daemon older
than this has no `tunnel = true` on its row and is now refused through the
tunnel: `revoke` it and run `web --at` once more.

## Guessing, and being told

An address in the list is a household, so somebody in it can sit and try
tokens. Wrong tokens through the tunnel are counted against the address in
`CF-Connecting-IP` — the one address a request cannot choose — and **five
different ones inside ten minutes lock that address out for the next ten**,
the right token included. A v6 address is counted as its /64, for the reason
given above. The tailnet is never locked this way: a connection without the
header has no address of its own to hold to account, only the socket's.

What counts is a guess, and a browser retrying is not one:

- **A token the daemon knows but that does not open the tunnel** — a phone's,
  or a panel's from plain `divan web` — is refused and not counted.
- **The same unknown token again** inside the window is counted once. A tab
  holding a stale token and reconnecting every few seconds is one strike, not
  five; it takes five *different* wrong tokens to lock.
- **No token at all** is a page not yet paired, and is not counted.

The lock is in the daemon's memory and lifts by itself after ten minutes. To
lift it now, without a restart, on the computer:

```sh
divan unlock 203.0.113.4     # a v6 address may be given whole; its /64 is unlocked
```

It asks the running daemon over loopback, as a device minted for the call and
removed after it. A paired phone can send the same request (`tunnel.unlock`
with `{"addr": …}`); a tunnel device cannot, so a browser behind the tunnel
cannot clear its own count. `tunnel.locks` lists what is locked and until when.

### What the panel is told

A refused socket closes with 4401 and a reason, and a refused `/upload`,
`/files` or `/screen.jpg` answers 401 with the same reason as its `detail`:

| reason | meaning |
|---|---|
| `not_tunnel_device` | a tailnet token at the tunnel — pair this browser with `web --at` |
| `tunnel_only` | a tunnel token off the tunnel |
| `unknown_token` | a token this daemon never made, or has forgotten |
| `revoked` | a token whose device was removed with `revoke` |
| `no_token` | no token at all |
| `locked:<until>:<address>` | the address is locked; `until` is epoch seconds |

The panel says each in its own words (English or Turkish, by the browser's
language) — "access revoked" only for the one that was — and once a token is
refused it stops sending it from that tab: no reconnect, no frame of the
screen, no file, no upload. Reload the page after `unlock` or after pairing
again.

Two things send a notification to every paired device that takes them:

- a tunnel device connecting from an address it has not connected from before
  — the device's name and the address, once per address, remembered across
  restarts;
- an address being locked out — once per lock, with the `unlock` command
  that lifts it.

Neither is behind a switch. If the first one arrives and it was not you,
`revoke` the device it names.

`divan devices` shows the same thing at rest:

```
3f9c2a81d0b4  iPhone                push=yes          seen=2026-10-01 09:12
a1b2c3d4e5f6  laptop                push=no   tunnel  seen=2026-10-01 21:40  from=203.0.113.4
```

## A sign-in in front of it: Cloudflare Access

Everything above knows addresses and machines. None of it knows a person, and
an address is a household. Cloudflare Access puts a sign-in at the edge — here
a one-time code sent to a mail address — and only requests that passed it are
forwarded to the tunnel at all. It needs a Zero Trust team on the Cloudflare
account; the free plan is enough.

In the Zero Trust dashboard (the menu names move around; these are the ones at
the time of writing):

1. **The team.** The first visit asks for a team name. It becomes
   `<team>.cloudflareaccess.com`, the *team domain*, and is shown afterwards
   under Settings. One-time PIN is a login method that is on by default; leave
   it on.
2. **The application.** Access → Applications → Add an application →
   *Self-hosted*. The public hostname is the tunnel's, `divan.example.com`,
   with no path, so that `/ws`, `/upload` and `/files` are behind it too.
3. **How long a sign-in lasts.** *Session duration* on the application, which
   starts at 24 hours. Set it to **1 month**: when it runs out the panel's next
   request is answered with Cloudflare's sign-in page instead of the daemon, and
   once a day is more often than a panel you leave open deserves.
4. **Who may sign in.** One policy, action *Allow*, with a single *Include*
   rule: *Emails*, and the addresses themselves. Not *Everyone*, and not
   *Emails ending in* unless the whole domain is yours. Anybody may type a mail
   address into the sign-in page; a code is only ever sent to one the policy
   names.
5. **The two values the daemon needs.** The team name from step 1, and the
   application's *Application Audience (AUD) Tag* — a long hex string on the
   application's overview page.

Then `~/.divan/config.toml`:

```toml
tunnel_access_team = "your-team"                  # of your-team.cloudflareaccess.com
tunnel_access_aud = "4714c1358e65fe4b408ad6d4…"   # the application's AUD tag
tunnel_access_emails = ["you@example.com"]        # optional, but see below
```

A daemon reached through more than one Access application — two hostnames,
perhaps on two Cloudflare accounts — lists the others as `team:aud`:

```toml
tunnel_access_doors = ["other-team:9c1e7a…"]
```

A token from any of them is checked against its own team's keys and aud, and
held to the same mail list.

Why the daemon needs telling: Access refusing the unsigned at the edge is a
setting in somebody's dashboard, and the day the hostname is edited out of the
application — or a second hostname is routed to the same tunnel — requests
arrive that nobody signed in for and nothing says so. So Access signs what it
lets through, and the daemon checks the signature. Every request Access
forwards carries a token, in the `Cf-Access-Jwt-Assertion` header and in the
`CF_Authorization` cookie the browser sends back, the WebSocket handshake
included. With the team and the aud set, a tunnelled request is served only if
that token

- is signed (RS256) by one of the keys the team publishes at
  `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`,
- was issued by that team (`iss`) for this application (`aud`), and has not
  expired (`exp`),
- and, if `tunnel_access_emails` is not empty, was issued to one of those
  addresses. The policy already says who may sign in; this is the same list
  kept where a mistake in the dashboard cannot widen it.

Anything else is refused the way an unlisted address is — 403, and the socket
closed with 1008 before it is accepted — without the device token being looked
at.

What Access does to the address list depends on the mail list:

- **Team, aud and `tunnel_access_emails` all set: Access replaces the address
  list for the addresses it does not name.** A request from an address that is
  not in `tunnel_allow_ips` is served when its token verifies for a mail on the
  list — a phone on mobile data, or a home line whose provider hands out a new
  address every day, gets in by who it is rather than where it is. Without a
  token, with one that does not verify, or with one for a mail off the list,
  the unlisted address is refused as before, and the log says which:
  `tunnel request from 178.244.204.158 refused: not in tunnel_allow_ips and
  refused by Access: no Access token`. A listed address still needs the token
  too; the list does not let anybody skip the sign-in.
- **Team and aud without a mail list** is "somebody the Access policy let
  through", which is only as narrow as the dashboard. That is not enough to
  stand in for the address list, so the list stays the door: an unlisted
  address is refused whatever token it carries, and Access is one more thing a
  listed one has to pass.

Either way the device token and the lock come after, unchanged: whoever Access
lets in still needs a tunnel device's token, and five wrong ones lock the
address they came from. With a mail list that token can come from the sign-in
itself (below), so the mail list, not the token, is then what keeps a person
out.

With all three set the panel needs no link either. A browser that has no
computer paired asks `POST /tunnel/pair` on the page's own origin, and the
daemon answers it only through the tunnel, only for a request whose Access
token verified for a mail on `tunnel_access_emails`, and only from a page that
hostname served (its `Origin`). The answer is a tunnel device's token, the same
kind `--at` makes, named `<mail> at <hostname>`: one device per mail and
hostname, given again to every browser and reload that asks, because its token
is derived from a key kept in `~/.divan/tunnel-pair.key` rather than drawn by
chance. `revoke` it and the next sign-in is given a new one; take the mail off
the list to keep somebody out. Anything else is a 404 and the panel shows its
setup screen.

- **All three empty** is no Access: nothing looks for a token, and the tunnel
  behaves exactly as described above. **Some but not all of team and aud** is
  a refusal of every tunnelled request, not a silent off: whoever wrote one of
  them meant the check to be on.
- The tailnet and the machine itself never meet any of this. A request without
  `CF-Connecting-IP` is not the tunnel's and is not asked for a token.
- The keys are fetched once and kept in memory. Access rotates them, so a token
  signed by a key the daemon has not seen makes it fetch again — at most once a
  minute. If the keys cannot be fetched, tunnelled requests are refused until
  they can; the tailnet carries on.
- The token is checked when a socket opens and not afterwards, like the device
  token. A panel that is already connected stays connected past the end of its
  Access session, until the socket drops.

The mail Access signed in is written to the daemon's log when the device
connects, and is in the notification about a new address:
`Tunnel: laptop (you@example.com) connected from a new address, 203.0.113.4`.

## Why HTTPS is not optional here

The panel is served over HTTPS by the tunnel's hostname, and a page served over
HTTPS may not open an insecure socket — the browser refuses `ws://` before the
daemon hears anything. `lib/ws.ts` handles it: when the computer's address *is*
the page's own address and the page is HTTPS, the socket is `wss://` and
`/upload`, `/files` and `/screen.jpg` are `https://`. Anywhere else, including
the phone, nothing changed.

One consequence worth knowing: a panel opened through a tunnel can only talk to
the computer behind that tunnel. A second machine paired at its `100.x` address
would need a plain socket, and that page cannot open one. The panel that sees
every machine at once is the one on the tailnet.

## What is left standing

In order:

1. **Cloudflare's edge.** TLS, and the hostname is the only way in.
2. **Cloudflare Access**, if you set it up: a person, by a code sent to their
   mail, and a signed token the daemon verifies for itself on every request.
3. **`tunnel_allow_ips`.** An address you named. It is a household, not a
   laptop — everyone behind that router shares it. With Access and a mail
   list, this is no longer the gate for addresses outside it: a verified
   token for a mail on the list lets an unlisted address through to step 4.
   Without a mail list it still refuses every address it does not name.
4. **The device token.** 32 random bytes, this machine only, `revoke` cuts it
   off. This is what tells one computer in that house from another, and it has
   to be one made with `--at`: no other device's token is answered here.
5. **The lock.** Five different wrong tokens from one address in ten minutes
   and that address is refused for ten more — and your phone is told, with
   the `divan unlock <ip>` that lifts it early.

Without Access, what is *not* standing is any notion of a person: the address
list is the cheap version, and it is the one that needs nothing but a tunnel.
With it and a mail list, a request has to come from somebody who can read one
of those mails, holding a token made for that browser — from an address you
named, or from anywhere, since the mail now does the job the address did.
With Access but no mail list, it also has to come from an address you named.

## The board (Plane) through the tunnel

A product's Board tab is Plane, framed in the page. The daemon serves it through a
small gateway on its port + 1 (`daemon/divan/plane_gateway.py`), which the
tunnel reaches under its own name, beside the panel's:

```yaml
  - hostname: plane.example.dev
    service: http://127.0.0.1:8791
```

and `[plane] public = "https://plane.example.dev"` in `config.toml`. The two
names must share a parent domain, so that the frame is the same site as the
panel and the browser keeps the gateway's cookie. The panel fetches
`/plane/pass`, and the daemon answers it with a ticket that lives two minutes;
the frame's first address carries it to the gateway, which trades it for the
pass: a signed cookie of the gateway's own host, naming the device it was made
for. The gateway looks that device up on every request, so `divan revoke`
closes the board too, and it refuses a request whose `Origin` is any page but
its own. On the tunnel the gateway serves nothing without that pass, so do
**not** put the gateway's name behind Cloudflare Access: Access's sign-in
cannot run inside a frame, and the pass already stands for a device that got
through the panel's own door. On the tailnet it is the same, on the panel's
host and port + 1: the gateway serves nothing without a pass on any door.

One sign-in: `divan plane-login <person> <email>` makes a Plane session for
that person with Plane's own Django shell (`[plane] shell`, e.g.
`ssh me@plane-host docker exec -i plane-api-1 python manage.py shell`) and keeps
it in the keychain as `rac-secret-plane-session-v2-<identity hash>`, using the
exact configured person name. Legacy entries are migrated only when their
folded name belongs to one configured person; colliding names need separate
`plane-login` calls. The pass names whose
device asked, and a request with no Plane session of its own is signed in as
that person on its way to Plane. The session itself never reaches the browser.
A person with none sees Plane's own sign-in.

## Who does a work item: the queue's label or the person label

Every Plane work item carries one of two labels, named in the board's language
(`plane_sync.BOT` for the queue and `HUMAN` for a person). The gateway refuses a create
without either (`plane_gateway.CREATE`, answered 400 before Plane sees it), and
the page it serves keeps Save off until a label is chosen (`LOCK_JS`). The first
layer reads Plane's API, not its pages, so it holds across Plane upgrades; if an
upgrade moves the create form, only the greyed Save is lost.

`plane_sync.py` polls Plane every 20 s with the key in `rac-secret-plane-api`:
an item with the queue's label moved to In Progress is filed with ustabasi (number on the
item, a comment), an item with no label moved there goes back to Todo, and what
the queue finishes moves its item to Done.

The poll checkpoint distinguishes a downloaded batch from a processed watermark.
Pending items and ticket links live in `plane-sync.json`; each acknowledged step
is saved atomically before continuing. A restart retries unfinished items with
the queue's stable idempotency key. Plane links, status changes and comments are
acknowledged before their delivery records advance; a failed write retains the
record. Comments are read back before retrying a POST whose response may have
been lost. An unreadable checkpoint pauses this sync until repaired, without
resetting the board baseline or stopping the daemon.
Keyed filing requires a CLI that supports `add --require-idempotency` (the
bundled queue does). An older CLI rejects the request before filing; pending
work resumes after `USTABASI_CLI` is pointed at a compatible installation.

## Applying Plane's logo patch

`sh ops/plane/apply.sh` uploads logos, covers and patch scripts into a fresh
`~/plane/divan-patch/releases/` directory on `PLANE_HOST` (the ThinkPad by default).
It extracts the pristine frontend image and finishes the patched site before
changing any active mount. Compose resolves the installation's existing file
list and overrides; Divan adds only its web mount in `docker-compose.divan.yml`.
The general `docker-compose.override.yml` is left untouched.
Every Compose invocation keeps the installation as its project directory, so
relative mounts in a previous Divan override resolve there during rollback.

The web container is recreated and checked with Compose's wait option and an
HTTP request inside the container. A failed activation restores the previous
Divan Compose file and recreates the previous service. Previous HTML and assets
remain on disk, including on failure, so an unsuccessful rollback can be repaired
from the retained release and configuration. Old releases are not pruned by the
patch script. A later manual Compose invocation must include the same operator
files followed by `-f docker-compose.divan.yml` to retain the patch; rerun the
patch script after upgrading Plane's image.

## A dev server through the tunnel

`divan preview <port> --at <hostname>` prints a link to a dev server on this
computer's loopback, served under `/preview/<port>/` by the same door and
held to the same rules as `/files`. The link is on a second hostname of its
own, `preview_host`, routed through the same tunnel and Access application to
the same daemon port; the panel's hostname never serves a preview. See
[PREVIEW.md](PREVIEW.md).
