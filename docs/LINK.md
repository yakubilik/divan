# The link door: a phone that is not on the tailnet

The phone talks to the daemon over Tailscale, in plain `ws://` and `http://`,
and that is still the default. It asks two things of the tailnet: WireGuard
keeps the hop secret, and only a member can reach the port. A phone on the same
Wi-Fi without Tailscale has neither, and the LAN door (`"lan"` in `bind`)
proves the computer to the phone but encrypts nothing.

The phone asks for confirmation of the computer and address for both legacy
and Link pairing codes, after initialization and unlocking. Legacy pairing
still works over a trusted network or VPN. The optional direct LAN shortcut
requires explicit consent per computer in Settings, including for pairings
saved by older app versions. Older pairings are asked after unlock when a LAN
address is known; new pairings start without the shortcut. Turning it off keeps the original paired address;
Link pairings always keep their pinned TLS route. The Link pairing operation
has a 20-second deadline covering dialing and the complete response.

Removing a computer first revokes this phone on that specific computer. A
failed attempt retains the pairing and offers retry or explicit local forgetting;
local forgetting alone cannot revoke a remote token. Both remove cached chats.
An explicit pairing refusal also hides and discards that pairing's cached chat
history, including after relaunch. Re-pairing downloads history from the
computer afresh. An ordinary network outage preserves offline reading.


The link door asks nothing of the network. It is a second listener, off until
`link = true` is written in `~/.divan/config.toml`:

```toml
link = true
# link_port = 8792        # default: two above `port`
```

It listens on every interface. What makes that safe is that both ends check
the other against what they exchanged when they paired, and a connection that
fails the check never reaches the daemon.

## What each end holds

**The daemon** has one identity: a P-256 key and a self-signed certificate,
made on first use in `~/.divan/link/identity.pem` (mode 600). The sha256 of
that certificate is the *pin*. It is in the pairing link, so the phone knows
which certificate to expect before it has spoken to anything. The phone
consults no authority, no hostname and no date: the pin is the whole check.

**The phone** makes a P-256 key of its own, one that does not leave the phone,
and sends the public half when it pairs. The daemon signs a certificate for it
with its identity and keeps that certificate's sha256 on the device's row
(`link_fp` in `config.toml`). The certificate is good for thirty years; the
device list is what says whether it is good today, and `divan revoke <id>`
ends it with the device.

## Pairing

```bash
divan pair --link --name iPhone
```

prints a QR code and the link inside it:

```
divan://link?v=2&fp=<pin, 64 hex>&code=<one-time code>&name=<computer>&a=<ip:port>[&a=<ip:port>…]
```

The code works once and for ten minutes. It is not a token: the device token
is made when the code is spent and comes back inside the pinned connection, so
a photograph of the QR code is worth nothing ten minutes later, and nothing at
all once the phone has used it. Only the code's hash is on disk, as the name
of a file under `~/.divan/link/pending/`; spending the code is removing that
file, which only one caller can do. Every phone already paired, with notifications
on, is told when another one pairs here.

The path is `link`, not `pair`, so an app from before this door says it does
not recognise the code.

A link with no address of this computer in it, only a relay or a tunnel, is
good too: the phone goes that way. A computer with none of the three has no
code to give.

The panel shows the same code as a QR code: Settings, **Connect phone**, beside
a computer's paired devices (`pair.phone`, [PROTOCOL.md](PROTOCOL.md#the-link-door)).
It asks for a new code a minute before the one shown runs out, for as long as
it is open, and says so when the phone has paired. A computer whose door is
open and that no phone is paired with also opens a chat by itself, once, that
says step by step how to install the app and pair it, with a button that
shows that code.

## On the wire

TLS 1.3, nothing older, no session resumption. The daemon presents its identity
certificate and asks for a client certificate without requiring one.

**No client certificate** is a phone that wants to pair. It gets ten seconds to
send one line of at most 4096 bytes:

```json
{"code": "<the code>", "pub": "<base64 of the uncompressed P-256 point, 65 bytes>"}
```

and is answered with one line, after which the connection is closed:

```json
{"ok": true, "device_id": "…", "token": "…", "cert": "<base64 DER>", "name": "<computer>", "port": 8790}
{"ok": false, "error": "bad_code"}
{"ok": false, "error": "bad_key"}
```

`bad_code` is a code that is unknown, spent or past its ten minutes. `bad_key`
is a `pub` that is not a point on P-256; it is checked first and does not spend
the code. `{"ok": false, "error": "failed"}` is the daemon unable to write the
new device down: the code is spent and nothing was paired. A phone that has
already closed its side when its line is read gets no answer, and its code is
not spent. Anything that is not such a line gets no answer.

A connection counts as a stranger from the moment it is accepted until it has
shown a certificate of a paired device: through the handshake, and through the
pairing line. The door holds at most 48 strangers at once, six from any one
address (a v6 address is counted as its /64), and 24 from loopback, which is
where a relay's callers all arrive from; among those 24 a caller is counted by
the source the relay saw, six each. A newcomer is not the one turned away,
since it may be a paired phone that has not finished its handshake: whichever
of those limits is full, the stranger within it who has proved nothing for
longest is closed instead (only when every one of them is already on its way
out is the newcomer closed). So a crowd spends its own places, as long as it
dials from few addresses; enough addresses at once can still crowd the door,
and nothing here limits how fast one address may come back. A handshake gets
ten seconds, and a stranger's connection is closed without waiting more than
two for a TLS goodbye.

**A client certificate this identity did not sign** fails the handshake.

**A client certificate it did sign, for a device still on the list**, opens a
pipe: every byte is handed, unread, to the daemon's own port on loopback and
every byte of the answer comes back. Inside it the phone speaks exactly what it
speaks on a tailnet — `GET /ws?token=…`, `POST /upload`, `GET /files` — and the
device token is asked for by each of them as before. One device may hold 64
such connections.

## What it changes, and what it does not

- The daemon sees a link connection arrive from `127.0.0.1` (from its first
  bound address, if it was started without loopback). Nothing is granted
  to loopback without a token, so this opens nothing; it does mean a link
  device could send a `CF-Connecting-IP` header and be judged as the tunnel
  would judge it (`docs/TUNNEL.md`). It is a paired device either way.
- A link device is an ordinary device, not a tunnel one: what a tailnet phone
  may ask for, it may ask for.
- By itself the door reaches as far as your network lets it: the same Wi-Fi,
  or a port you forwarded yourself. Further than that is what the relay is
  for, or a tunnel.

## The relay: away from home

A phone on mobile data cannot dial a computer behind a router. Both can dial
out, so a relay is a program somewhere both can reach that joins the two
connections, and nothing else. It is one file, `relay/divan_relay.py`, and you
run it on a server of your own (`relay/README.md`). Then:

```toml
link = true
link_relay = "relay.example.org:8793"
```

and `divan pair --link` adds `&r=relay.example.org:8793` to the link.

The phone's TLS does not end at the relay. It ends at the door, exactly as on
the same Wi-Fi: same pin, same client certificate, same refusals. The relay has
no key and is handed none.

- **The daemon registers.** It dials the relay and sends `DIVAN-RELAY/1 HOST
  <relay>`, the relay as `link_relay` names it, lower-cased. It is given
  `NONCE <64 hex>` and answers `PROOF <base64 certificate> <base64
  signature>`: its identity certificate, and an ECDSA signature by that key
  over `divan-relay-host-v1:<relay>:<nonce>`. The relay's name is in what is
  signed so that a proof made for one relay cannot be passed along to
  another; a relay answers `ERR wrong_name` to any name but its own
  (`--name`), which is why `link_relay` has to be written the way the relay
  was started. Then `OK`, or `ERR not_allowed` from a relay started with
  `--allow` and a list this pin is not on. From then on the relay knows this
  connection by the certificate's sha256, the pin. The daemon sends `PING` every 25
  seconds and is answered `PONG`; it dials again, with a growing pause, when
  the connection goes.
- **The phone calls.** It opens TLS to the relay's address with the server
  name `<first 32 hex of the pin>.<last 32>.divan-link`. A TLS handshake's
  first record carries that name in the clear, so the relay reads it without
  being a party to the handshake, and sends the daemon `CONN <id> <source>`,
  the source being the address the phone came from (a v6 one as its /64). A name
  nobody registered under is answered with the TLS alert `unrecognized_name`.
- **The daemon fetches.** It dials the relay a second time, `DIVAN-RELAY/1
  ACCEPT <id>`, and joins that connection to its own door on loopback. The
  relay releases the phone's handshake into it and carries bytes both ways
  until either side closes, or neither has sent anything for ten minutes
  (noticed within another ten).
  The daemon carries at most 128 such connections at once.

The relay carries at most 128 connections for one daemon and lets one source
address hold 16 of them, so that no one address can take every place a daemon
has. It cannot tell a paired phone from a stranger, which is the price of
being blind: several addresses together can still fill a daemon's places at
the relay. At the door they are strangers from loopback, sharing its 24
places, six to each source the relay named. A connection that has not said
what it is gets ten seconds in all to do so; the relay holds 512 of those, 16
from one source, and closes the longest-silent one to admit the next.

What the relay can do: refuse to carry, and see the pin a phone asked for, the
two addresses, and the size and timing of what went by. What it cannot: read
it, change it without ending the connection, or stand in for either end. A
relay open to any daemon can be used by strangers to carry bytes between two
machines of their own, which is why one you run for yourself should be started
with `--allow`.

`daemon/scripts/test_link_relay.py` runs a real relay between a real door and
a phone.

## A tunnel: away from home, with no server

A relay needs a machine with an address of its own. A tunnel does not: a small
program on the computer itself dials out to somebody's edge and is given a
public name there. Cloudflare's (`cloudflared`) is the one this was built
against; all that is asked of a tunnel is that it carries a WebSocket to a
port on loopback.

A tunnel carries HTTP and not bare TCP, so the phone's TLS to the door travels
as the binary frames of a WebSocket. The phone opens `wss://<name>/`; that TLS
is to the tunnel's edge and is the edge's to read. Inside it the phone begins
the same handshake it would on the same Wi-Fi, one frame per write, and the
*carrier* on this machine (`link.Carrier`, loopback only, one port above the
door) turns the frames back into a connection to the door. The pin, the client
certificate and every refusal are the door's, exactly as before; the tunnel's
operator carries TLS they cannot read.

```toml
link = true
link_tunnel = "link.example.org"
```

and `divan pair --link` adds `&w=link.example.org` to the link, as long as the
carrier answers on loopback: one whose port was taken never opened, and its name
would lead nowhere. The name is a host name and nothing else: the phone dials
it on 443. Setting the tunnel up,
with the daemon on its default port:

```bash
cloudflared tunnel login                     # once, per Cloudflare account
cloudflared tunnel create divan-link
cloudflared --config ~/.cloudflared/divan-link.yml \
  tunnel route dns <tunnel-id> link.example.org
cloudflared --config ~/.cloudflared/divan-link.yml tunnel run
```

`~/.cloudflared/divan-link.yml`:

```yaml
tunnel: <tunnel-id>
credentials-file: /Users/you/.cloudflared/<tunnel-id>.json
ingress:
  - hostname: link.example.org
    service: http://127.0.0.1:8793       # the carrier: the door's port + 1
  - service: http_status:404
```

This is a different tunnel from the panel's (`docs/TUNNEL.md`) and wants
nothing of that one: no address list and no Cloudflare Access in front of it,
which a phone's socket could not sign in to. Its name leads to the carrier and
the carrier leads only to the door, so what a stranger finds there is what
they find at the door's own port. Do not point this name at the daemon's port.

- The carrier pings every 25 seconds, because a tunnel's edge drops a
  WebSocket that has been silent for 100. It does not wait for the answer: on
  a slow line a ping queues behind the download it is keeping alive.
- Callers arrive from loopback, as a relay's do. The carrier reads who the
  tunnel says they are (`CF-Connecting-IP`) and the door counts strangers by
  that, six to a source, so a crowd behind one address spends only its own
  places. The header is believed because nothing but loopback can reach the
  carrier, and it is used for nothing else: a program on this computer, or a
  tunnel that lets callers set it, can lie about who to count.
- The door is dialled when the phone's first frame arrives, not when the
  WebSocket opens. A phone's system opens a second WebSocket if the first is
  slow to come up and drops the loser; those never say anything, so they
  never stand at the door as strangers. One that says nothing for ten
  seconds is closed.
- At most 128 connections are carried at once, 48 of them one source's; the
  next is answered `503` before the WebSocket is agreed. Of those, 64 may have
  said nothing yet, 16 of them one source's: past that, or when the carrier is
  full, the one silent longest is cut to make room. A connection that carries
  nothing either way for ten minutes is let go.
- A request with an `Origin` is refused: that is a page in a browser.
- When the daemon has finished a download and hung up, a connection that has
  carried more than a stranger's could is given two minutes for the phone to
  take the rest and say goodbye, as at the door, before the socket is cut.

What the tunnel's operator can do: refuse to carry, and see the two addresses
and the size and timing of what went by. Not the pin: that is inside.

`daemon/scripts/test_link_tunnel.py` runs a real door and a real carrier
against the phone's side of both. The tunnel itself is not in the test.

## On a shared Mac

Every person on a shared Mac has a daemon of their own, and a door leads to
one daemon, so each of them has a door of their own too: its port and its
tunnel's name come from their launchd job, not from their config.toml.

```
DIVAN_LINK_PORT=8903                     # the door; its carrier is 8904
DIVAN_LINK_TUNNEL=mira-link.example.org
```

With `DIVAN_LINK_PORT` set to a port, the daemon runs as if config.toml said
`link = true`, `link_port` that port and `link_tunnel` that name (the file's own
`link_tunnel` when the variable is empty); a value that is not a port is
ignored, and so is a tunnel without a port. Neither is written into the file,
whose link lines stay what the person wrote. `divan-person` writes both,
`docs/MULTIUSER.md` says which ports and names, and the admin's tunnel carries
each name to its carrier.

## Handing a ticket to a paired computer

`divan ticket forward --json FILE` takes the spec `ustabasi add --json` takes
and files it on the paired computer config.toml names, when that one can do the
work as this one would:

```toml
[executor]
peer = "Worker Mac"                # a name or id from `divan peer list`
keep_local = ["divan"]             # repo folders that never leave this computer
```

It is sent only when the peer has a git checkout of the same folder, this
checkout has an `origin` and no commits on the base branch that origin lacks,
one of the peer's door addresses takes a TCP connection within 2 s (it is on
this network), its `host.status` says `power.ac`, and its queue has fewer
tickets running than its slots (none, when it names no slots). The repo is
rewritten to the peer's path and the base to `origin/<branch>`, and it prints
`forwarded <name> #N`. A condition that does not hold prints one line,
`local: <reason>`, exits 3 and sends nothing, so the caller files the ticket
here. Once the ticket is sent, an answer that never comes (the link drops, the
peer restarts, its queue is slow) or an error other than a refused card prints
`unknown: <reason>` and exits 4: the peer may have queued it, so it is filed
nowhere else until a look at the peer's queue says it is not there. The peer
is given a minute to answer, longer than its own queue takes to file one.

## Another computer, instead of a phone

A computer that shows this one in its panel (`docs/PROTOCOL.md`, Peers) can
come through the door too, so that the two need no network in common. On this
one, `divan pair --link`; on the other:

```bash
divan peer add                  # a new row; paste the link when asked
divan peer add --replace <id>   # the row it had on the tailnet
pbpaste | divan peer add -      # or the link on stdin
```

The link is read from stdin or asked for without an echo, never taken as
an argument: every user of a computer can read a program's arguments.

The other daemon then does what a phone does (`daemon/divan/link_peer.py`): a
key of its own, in `~/.divan/link/peers/`, the pin checked before a byte is
said, the door's addresses first and the relay and the tunnel 0.4 s after.
Unlike the phone, which always waits, this daemon dials every way at once for
a door whose own addresses lost the last dial to a way round, and goes back to
waiting when one of them wins: away from the door the wait would otherwise be
paid on every connection. It
keeps a port on loopback for each such computer, in `peers.json` as its
address, and gives every connection to it a connection of its own to the door.
The port answers only a request that carries the token this daemon holds for
that computer. When another program holds it nothing is sent to it, and the
computer counts as unreachable until the port is free.

`daemon/scripts/test_link.py` holds a real door to the pairing rules, the
three kinds of connection and the limits on strangers. It does not check the
TLS version floor, the 4096-byte line or the 64 connections per device.

`daemon/scripts/test_link_peer.py` pairs a daemon with a real door, directly
and through a carrier, and dials it the way the panel does.
