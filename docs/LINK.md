# The link door: a phone that is not on the tailnet

The phone talks to the daemon over Tailscale, in plain `ws://` and `http://`,
and that is still the default. It asks two things of the tailnet: WireGuard
keeps the hop secret, and only a member can reach the port. A phone on the same
Wi-Fi without Tailscale has neither, and the LAN door (`"lan"` in `bind`)
proves the computer to the phone but encrypts nothing.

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
pairing line. The door holds at most 48 strangers at once and six from any one
address (a v6 address is counted as its /64; loopback is spared that one
limit, not the 48, since a relay on the same machine would hand every caller
over from there). A seventh from
one address is closed at once. When all 48 places are taken the newcomer is
still let in, since it may be a paired phone that has not finished its
handshake, and the stranger who has proved nothing for longest is closed
instead. A handshake gets ten seconds, and a stranger's connection is closed
without waiting more than two for a TLS goodbye.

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
- There is still no server in the middle. The door is on your computer and the
  phone dials it directly, so it reaches as far as your network lets it: the
  same Wi-Fi, or a port you forwarded yourself.

`daemon/scripts/test_link.py` holds a real door to the pairing rules, the
three kinds of connection and the limits on strangers. It does not check the
TLS version floor, the 4096-byte line or the 64 connections per device.

This is the daemon's half. No released app pairs through the door yet.
