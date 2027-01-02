# Previews: a dev server on this computer, from anywhere

An agent prototyping a change runs a dev server (`vite`, `next dev`, a Flask
app) on this computer's loopback. The person it works for is usually not at the
computer, so `http://localhost:5173` is useless to them. The daemon therefore
shows that server through its own door:

```
https://<preview host>/preview/<port>/<path>   ->   http://127.0.0.1:<port>/<path>
```

The preview host is a second hostname for the same daemon, never the one the
panel is opened on (see "The preview host" below).

HTTP of every method and WebSockets (hot reload) are passed on in both
directions, streamed: a large download or a server-sent event stream is not
read into memory first. The code is `daemon/divan/preview.py`; the routes are
registered in `daemon/divan/server.py`.

## Setting it up

Two settings in `~/.divan/config.toml`: the hostname previews are served on
(required, previews are off without it) and the ports they may reach (with a
default). Beyond that, a preview is only reachable with a link minted for a
device.

### The preview host

```toml
preview_host = "divan-preview.example.dev"
```

**Why a second hostname.** The panel keeps its device tokens in the browser's
storage for the panel's origin (`localStorage` key `rac.hosts`,
`web/src/lib/fleet.ts`). A page under preview runs whatever script the
prototype and every one of its npm dependencies bring. Served on the panel's
own host, that script would be same-origin with the panel: it could read those
tokens, and because the browser already holds the Access cookie for that host,
open `/ws` as the person and drive their agents. Stripping headers cannot fix
that; only a different origin can. So:

* On `preview_host` the daemon serves **only** `/preview/<port>/...`. The
  panel, its assets, `/ws`, `/talk`, `/files`, `/upload`, `/screen.jpg`,
  `/health` and every other route answer **403** (a WebSocket is closed before
  its handshake), with a valid token or without one.
* On **any other** host `/preview/` answers **403**
  (`previews are served on their own host only`).
* With `preview_host` empty, `/preview/` answers **403** everywhere
  (`previews are off`), `preview.open` answers `previews_off` and
  `divan preview` refuses to print a link. Previews never fall back to the
  panel's origin.
* The preview cookie has no `Domain` attribute, so the browser keeps it to the
  preview host and never sends it to the panel's.

A request counts as the preview host's when its `Host` is `preview_host` (a
value without a port matches any port; `name:port` only that port). A
WebSocket also counts when its `Origin` is on the preview host, because a proxy
in front may replace `Host` on a WebSocket (the door on a shared Mac does) but
not the browser's `Origin`. A request that names the preview host as its
`Origin` is refused on every panel route as well, so a previewed page cannot
reach the panel's `/ws` cross-origin either. Plain HTTP to `/preview/` needs
the `Host` itself.

**Through the tunnel.** Add the second hostname to the same Cloudflare Tunnel,
routed to the same daemon port as the panel's hostname, and to the same Access
application (or one with the same policy), so it is signed in the same way.
On a shared Mac the door (`kapi.py`) forwards a person's whole host to their
daemon, so the preview hostname is added beside theirs, pointing at the same
person. `CF_Authorization` is set per hostname, so the person signs in to the
preview host once, the first time they open a link.

**On the tailnet.** Any second name for this computer works, as long as the
panel is opened on another: for example the MagicDNS name as `preview_host`
while the panel is opened by its Tailscale IP. Links off the tunnel are
`http://<preview_host>:<daemon port>/...` unless the setting carries a port.

### The ports

 `preview_ports = "LO-HI"`. Without it
the range is this macOS user's own hundred ports on a shared Mac, the same rule
the shared browser and the packet filter use:

```
lo = 20000 + (uid - 500) * 100
hi = lo + 99                      # uid 501: 20100-20199
```

Where the formula gives no valid port (a Linux uid of 1000, Windows, which has
no uid) no port is allowed until `preview_ports` is written. A value that does
not parse allows no port either: a typo narrows the door, it never widens it.
Both settings are re-read on the next request, like `tunnel_allow_ips`: no
restart.

A port outside the range answers **403**. A port inside it with nothing
listening answers **502** with one line of plain text
(`nothing is listening on port 20105`). Only `127.0.0.1` is ever dialled, never
another host, and an HTTP proxy in the environment is ignored.

### The dev server

Start it on loopback, on a port in the range:

```sh
vite --host 127.0.0.1 --port 20105 --base /preview/20105/
```

## Getting a link

From a shell on this computer (an agent's chat has one):

```sh
divan preview 20105                                  # tailnet: http://<preview_host>:<daemon port>/...
divan preview 20105 --at divan-preview.example.dev   # through the tunnel: https://<preview_host>/...
divan preview 20105 --keep-prefix                    # for a dev server started with the base path
```

It prints the link, the base path, and the command lines for Vite and Next.js.
The link is always built on `preview_host`; `--at` makes it an `https` link for
the tunnel (and the device a tunnel device). Given the panel's hostname,
`--at` still prints a link on `preview_host`, with a note saying so. The
daemon must be running. A client can ask for the same link over the socket
with `preview.open` (see `docs/PROTOCOL.md`), for the device it is; its `url`
is on `preview_host` too.

## How a browser is let in

A browser cannot put a device token on the requests a page makes on its own
(scripts, images, the hot-reload socket), so a preview runs on a cookie:

1. `divan preview` or `preview.open` mints a **ticket**: bound to one device
   and one port, good **once**, for **ten minutes**. The link is
   `/preview/<port>/?divan_ticket=<ticket>`.
2. Opening it sets an **HttpOnly** cookie, `SameSite=Lax`, `Secure` when the
   request came over HTTPS (the tunnel), `Path=/preview/<port>/`, for **twelve
   hours**, and redirects to the same address without the ticket.
3. Every later request, the WebSocket included, is let in by that cookie.

The device is looked up on every request. `divan revoke <id>` ends its previews
at once: the next request is a **401**, and an open WebSocket is closed within a
couple of seconds. No cookie, a cookie for another port, a ticket used before,
expired, forged or minted before the daemon last started is a **401** as well.
The list of spent tickets lives in memory, so a restart refuses every ticket
minted before it rather than forget which were spent: mint a new link.

`divan preview` makes a device named `Preview` the first time (`--name` to
choose another) and reuses it afterwards; `--at` makes it the tunnel's. It is
listed by `divan devices` and revoked like any other. Tickets and cookies are
signed with `~/.divan/preview.key` (mode 600), so the command and the daemon
agree without asking each other.

**The tunnel.** A preview request through the tunnel obeys exactly the rules
`/files` does (`docs/TUNNEL.md`): `CF-Connecting-IP` is believed only from
loopback and refused with a 403 from anywhere else; the address must be in
`tunnel_allow_ips` or signed in by Access; with `tunnel_access_*` configured a
request without a valid Access token is refused; a locked address is refused.
A device made with `--at` opens a preview only through the tunnel, and any
other device only off it, just as their tokens do.

## What the dev server sees, and what it does not

* **Never** this daemon's credentials: a `Bearer` that is a device token, the
  `divan_preview` cookie, Cloudflare Access's cookies (`CF_Authorization` and
  every other `CF_*`) and its `Cf-Access-*` headers are taken off. A page's
  own `Authorization` and its own cookies pass.
* Hop-by-hop headers (`Connection` and whatever it names, `Keep-Alive`, `TE`,
  `Transfer-Encoding`, `Upgrade`, `Proxy-*`) are dropped both ways.
* `Host` is `127.0.0.1:<port>`, because Vite and Next refuse a host they do not
  know. The browser's host is in `X-Forwarded-Host`, the scheme it used in
  `X-Forwarded-Proto`, the prefix in `X-Forwarded-Prefix: /preview/<port>`, its
  address in `X-Forwarded-For`. An `Origin` that is the preview's own page
  (on the request's `Host`, or on `preview_host` when a door such as the
  shared Mac's has replaced `Host` with loopback) is rewritten to
  `http://127.0.0.1:<port>`, on plain requests and WebSockets alike, so a dev
  server that checks it on its hot-reload socket accepts it; any other is
  passed as it came.
* A `Location` that points at the dev server's own origin
  (`http://localhost:<port>/x`, `http://127.0.0.1:<port>/x`) or at an absolute
  path (`/login`) is moved under `/preview/<port>`. One that is already there,
  relative, or to another site is left alone.
* A cookie the dev server sets with `Path=/x` is given `Path=/preview/<port>/x`.
  One named like the daemon's own (`divan_preview`, `CF_*`) is dropped.

## The base-path rule

A page that links to `/assets/app.js` makes the browser ask for
`https://<door>/assets/app.js`, which is the panel, not the dev server: under a
prefix, absolute links break. So the dev server must know its base path,
`/preview/<port>/`, and build every link with it:

| Dev server | How | Link |
|---|---|---|
| Vite | `vite --base /preview/<port>/` | `--keep-prefix` |
| Next.js | `basePath: '/preview/<port>'` in `next.config.js` | `--keep-prefix` |
| Anything that reads `X-Forwarded-Prefix`, or uses only relative links | nothing | default |

A link has one of two modes, fixed when it is minted and carried in its cookie:

* **default:** `/preview/<port>/<path>` is asked for as `/<path>`. For a
  server that serves at `/` and builds its links from `X-Forwarded-Prefix`, or
  uses relative links only.
* **`--keep-prefix`** (`preview.open {port, keep_prefix: true}`):
  `/preview/<port>/<path>` is asked for unchanged. Vite's `--base` and Next's
  `basePath` change both the links a page carries and the paths the server
  answers on, so a server started with them expects the prefix on every
  request; without `--keep-prefix` it answers with a 404 or a redirect to its
  base instead of the page.

## Limits

* Only ports in `preview_ports`, only on `127.0.0.1`.
* A link is good once, for ten minutes; a cookie for twelve hours.
* An answer is passed on as it comes, without a size limit and without a read
  timeout (a hot-reload socket or an event stream stays open); connecting to the
  dev server gives up after five seconds.
* A WebSocket the dev server refuses, or one without a valid cookie, is refused
  at the handshake: the browser sees it fail, not a status code.
* A CORS preflight (`OPTIONS` with `Access-Control-Request-Method`) is answered
  by the daemon's own CORS layer, not the dev server. A page calling its own
  API on the same preview origin never sends one.

## Out of scope

* **Rewriting HTML, CSS or JavaScript bodies.** Bodies are passed through
  byte for byte. A page with absolute links is fixed by the base-path rule, not
  by the proxy.
* **The phone app's UI for previews.** The link opens in any browser; a
  button for it in the app is a later change.
* **Host-based (subdomain) previews, a hostname per port** (`5173.preview.example.dev`): one subdomain per port
  needs a wildcard certificate and DNS name per person. Previews share one
  preview host, a path per port under it. Two previews on that host are
  same-origin with each other (not with the panel); their cookies are kept
  apart by path only.
