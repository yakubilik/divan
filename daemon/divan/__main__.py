"""CLI: serve | pair | web | peer | ticket | project | demo-seed | devices | revoke | unlock | status"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import socket
from pathlib import Path
import sys
import time

from .config import CONFIG_DIR, CONFIG_PATH, Config, LOG_DIR, DEFAULT_PORT, lan_ip, private_home


def _sanitize_env() -> None:
    """Drop env vars a parent Claude Code session would leak into the CLI
    subprocesses (they point at a session-scoped proxy / expired token)."""
    import os
    for k in list(os.environ):
        if k.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK", "CLAUDE_PREVIEW")) or k in (
            "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "ANTHROPIC_BASE_URL",
        ):
            os.environ.pop(k, None)


def _already_serving(port: int) -> bool:
    """Is another daemon already answering on this port?"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            return b'"ok":true' in r.read(200)
    except Exception:
        return False


def _answers(port: int) -> bool:
    """Whether anything takes a connection on this loopback port."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _listener_mine(port: int, proc: str = "/proc") -> bool | None:
    """Whether what listens on this TCP port runs as this user. None when
    nothing does, or when this computer cannot say (Windows)."""
    uid = os.getuid() if hasattr(os, "getuid") else None
    if uid is None:
        return None
    if sys.platform.startswith("linux"):
        owners: set[int] = set()
        for name in ("net/tcp", "net/tcp6"):
            try:
                rows = Path(proc, name).read_text().splitlines()[1:]
            except OSError:
                continue
            for row in rows:
                f = row.split()
                # local address, remote address, state (0A is LISTEN), ..., uid
                if len(f) > 7 and f[3] == "0A" and int(f[1].rsplit(":", 1)[1], 16) == port:
                    owners.add(int(f[7]))
        return (uid in owners) if owners else None
    if sys.platform == "darwin":
        if not _answers(port):
            return None
        import subprocess
        try:
            r = subprocess.run(["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fu"],
                               capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        # lsof lists only the processes this user may look into: another
        # user's listener is not in it, even though it answers.
        return uid in {int(ln[1:]) for ln in r.stdout.splitlines() if ln[:1] == "u" and ln[1:].isdigit()}
    return None


def _own_daemon(port: int) -> None:
    """Refuse to go on when what answers on the daemon's port is not this
    user's own process. A command hands the daemon a token it mints; on a
    computer with other users, any of them may take the port while the daemon
    is down and keep what is sent to it."""
    if _listener_mine(port) is False:
        raise SystemExit(f"What answers on port {port} is not a process of this user, so it is not this "
                         "user's daemon: nothing was sent to it.")


def _open_panel(url: str) -> None:
    """Open the panel's address in the browser without it becoming a
    program's argument: it carries a lasting token, and every user of the
    computer can read a program's arguments. On a Mac it goes to AppleScript
    on stdin; on Windows to the shell's own call; elsewhere the browser is
    given a private page, readable by this user alone, that sends it on and is
    removed a minute later."""
    import subprocess
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/osascript", "-"], input=f'open location "{url}"\n', text=True,
                       capture_output=True, timeout=30)
        return
    if sys.platform == "win32":
        os.startfile(url)        # noqa: S606 - ShellExecute, no command line of its own
        return
    import html
    import tempfile
    import webbrowser
    where = os.environ.get("XDG_RUNTIME_DIR") or None
    folder = tempfile.mkdtemp(prefix="divan-panel-", dir=where if where and os.path.isdir(where) else None)
    page = Path(folder) / "open.html"
    fd = os.open(page, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f'<!doctype html><meta http-equiv="refresh" content="0;url={html.escape(url)}">'
                f"<script>location.replace({json.dumps(url)})</script>")
    webbrowser.open(page.as_uri())
    subprocess.Popen([sys.executable, "-c", "import shutil, sys, time; time.sleep(60); shutil.rmtree(sys.argv[1], True)",
                      folder], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


async def _serve_board(server) -> None:
    # Binding here keeps a collision on the optional board port from making
    # uvicorn exit the process that also serves chats.
    host, port = server.config.host, server.config.port
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        listener = socket.create_server((host, port), family=family)
    except (OSError, OverflowError) as exc:
        logging.getLogger("rac.plane").warning("Board unavailable on %s:%s: %s", host, port, exc)
        return
    with listener:
        await server.serve(sockets=[listener])


#: How often a daemon whose `auto` or `lan` address was not there at start
#: looks for it again: every `BIND_POLL_S` in the first `BIND_POLL_FAST_S`,
#: when Tailscale or the Wi-Fi is still coming up with the login that started
#: it, and every `BIND_POLL_SLOW_S` after that.
BIND_POLL_S = 15.0
BIND_POLL_FAST_S = 300.0
BIND_POLL_SLOW_S = 120.0


async def _bind_later(look, bound: set[str], start, every: float = BIND_POLL_S,
                      fast_for: float = BIND_POLL_FAST_S, slow: float = BIND_POLL_SLOW_S) -> None:
    """Listen on each address `look()` gives that is not `bound` yet, until it
    says no entry waits for an address and every address there is is listened
    on. `look()` gives `(addresses, waiting)`, as `Config.binds_now`, and runs
    in a thread: finding Tailscale's address runs a command, which on the
    event loop would hold every socket and chat while it ran. `start(host)`
    says whether it is listened on now; one that could not be is tried again."""
    loop = asyncio.get_running_loop()
    began = loop.time()
    while True:
        await asyncio.sleep(every if loop.time() - began < fast_for else slow)
        hosts, waiting = await asyncio.to_thread(look)
        for host in hosts:
            if host not in bound and start(host):
                bound.add(host)
        if not waiting and set(hosts) <= bound:
            return


def _listen(host: str, port: int) -> socket.socket | None:
    """A listening socket on host:port, or None (logged) where it cannot be had."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        return socket.create_server((host, port), family=family)
    except (OSError, OverflowError) as exc:
        logging.getLogger("rac.serve").warning("cannot listen on %s:%s yet: %s", host, port, exc)
        return None


def _panel_built() -> bool:
    return (Path(__file__).parent / "webui" / "index.html").exists()


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn
    _sanitize_env()
    from .looplag import LoopWatch
    from .server import Server

    cfg = Config.load()
    if args.bind:
        cfg.bind = args.bind
    if args.port:
        cfg.port = args.port
    if _already_serving(cfg.port):
        # Windows lets a second process bind the same port (SO_REUSEADDR), so a
        # duplicate daemon does not fail loudly — it quietly shares the SQLite
        # file and config.toml with the first one and they overwrite each other.
        print(f"divan is already running (127.0.0.1:{cfg.port}).", file=sys.stderr)
        return
    binds, waiting = cfg.binds_now()
    if not binds:
        print("No address to bind to (is Tailscale down?). Try --bind 127.0.0.1.", file=sys.stderr)
        sys.exit(2)
    if waiting:
        why = {"auto": "Tailscale is not up yet", "lan": "no local network yet"}
        said = ("no address yet for bind " + ", ".join(f"{w} ({why.get(w, w)})" for w in waiting)
                + "; listening there as soon as there is one")
        print(said, file=sys.stderr)
        logging.getLogger("rac.serve").warning(said)
    if not cfg.devices:
        print("No paired device yet. Run: divan pair", file=sys.stderr)

    srv = Server(cfg)
    here = lan_ip()
    srv.lan_addrs = [b for b in binds if here and b == here]

    class Uvicorn(uvicorn.Server):
        """A SIGTERM stops every server and lets this process finish its own way.

        uvicorn raises the signal again once its server is down, which killed
        the process before `detach_all` let go of the held CLIs, and each relay
        then stopped its chat's turn (3 Dec 2026). And with one server per
        address, the signal reached only the one whose handler came last."""

        @contextlib.contextmanager
        def capture_signals(self):
            with super().capture_signals():
                yield
                self._captured_signals.clear()

        def handle_exit(self, sig, frame) -> None:
            srv.stopping = True
            super().handle_exit(sig, frame)
            for s in (*servers, *boards):
                s.should_exit = True

    servers: list = []
    boards: list = []
    late: list[asyncio.Task] = []

    async def main() -> None:
        for host in binds:
            # uvicorn's own websocket keepalive tears every connection down at
            # exactly ws_ping_interval + ws_ping_timeout, whether or not the
            # client answered the pings — a plain `websockets` client, which
            # pongs for you, dies on the 40s dot the same as the phone does. And
            # the close never reaches the client, so the phone goes on believing
            # it is online while events quietly stop arriving; the backlog only
            # lands when something else finally times out. The phone sends a
            # `ping` request of its own every 15s (see app/src/ws.ts), which is a
            # liveness check we can actually trust: it proves the app is on the
            # other end and this loop is still serving it.
            # `timeout_graceful_shutdown` because every client here holds a
            # long-lived websocket, and uvicorn's default is to wait for open
            # connections forever. The draining already happened by the time
            # this fires — whatever is still attached is a socket, not work, and
            # a restart must not be hostage to one that will not close.
            # TunnelGate authenticates the actual socket peer. Rewriting it
            # from X-Forwarded-For makes legitimate cloudflared requests
            # look like forged requests from the remote browser.
            uc = uvicorn.Config(srv.app, host=host, port=cfg.port, log_level="warning",
                                proxy_headers=False,
                                ws_ping_interval=None, ws_ping_timeout=None,
                                timeout_graceful_shutdown=10)
            servers.append(Uvicorn(uc))
        # The board (Plane) on port + 1, beside every address the panel is on:
        # its own origin, framed by the panel (plane_gateway.py).
        gateway = srv.plane_gateway(binds)
        if gateway is not None:
            for host in binds:
                boards.append(Uvicorn(uvicorn.Config(
                    gateway, host=host, port=cfg.port + 1, log_level="warning",
                    proxy_headers=False,
                    ws_ping_interval=None, ws_ping_timeout=None, timeout_graceful_shutdown=5)))
        print(f"divan {cfg.host_name} listening on: " + ", ".join(f"ws://{h}:{cfg.port}/ws" for h in binds))

        def start_on(host: str) -> bool:
            """A server on an address that came after the start (Tailscale up
            after the login that started this daemon), beside the others."""
            listener = _listen(host, cfg.port)
            if listener is None:
                return False
            extra = Uvicorn(uvicorn.Config(srv.app, host=host, port=cfg.port, log_level="warning",
                                           proxy_headers=False, ws_ping_interval=None, ws_ping_timeout=None,
                                           timeout_graceful_shutdown=10))
            servers.append(extra)

            async def run() -> None:
                with listener:
                    await extra.serve(sockets=[listener])
            late.append(asyncio.create_task(run()))
            # The board's gateway stays on the addresses of the start: which
            # origins may frame it was settled then (`plane_gateway`).
            here = lan_ip()
            if here and host == here:
                srv.lan_addrs.append(host)
            print(f"divan {cfg.host_name} now also listening on ws://{host}:{cfg.port}/ws")
            logging.getLogger("rac.serve").info("now also listening on %s:%s", host, cfg.port)
            return True

        binder = asyncio.create_task(_bind_later(cfg.binds_now, set(binds), start_on)) if waiting else None
        # The link door (link.py), if it was turned on: TLS on every interface,
        # handing what passes to this daemon's own port. Loopback when the
        # daemon is bound there, which it is unless `--bind` said otherwise.
        door = None
        relayer = None
        carrier = None
        if cfg.link:
            from .link import Door, Identity
            inner = next((b for b in binds if b.startswith("127.")), binds[0])
            try:
                door = Door(cfg, Identity.load(), (inner, cfg.port), on_paired=srv.link_paired)
                await door.start(None, cfg.resolve_link_port())
                print(f"link door on port {cfg.resolve_link_port()}, every interface")
            except (OSError, ValueError) as exc:
                # A port somebody else holds, or an identity file that cannot
                # be read, costs the door and not the daemon: the phones that
                # come over the tailnet are not this door's.
                print(f"link door not opened (port {cfg.resolve_link_port()}): {exc}", file=sys.stderr)
                logging.getLogger("rac.link").error("link door not opened: %s", exc)
                door = None
            from .link import RelayClient, parse_relay
            relay_at = parse_relay(cfg.link_relay)
            if cfg.link_relay and relay_at is None:
                print(f"link_relay is not host:port, ignored: {cfg.link_relay!r}", file=sys.stderr)
            # No door, no relay: there would be nothing to bring a caller to.
            if relay_at is not None and door is not None:
                relayer = asyncio.create_task(
                    RelayClient(door.identity, relay_at, cfg.resolve_link_port(), cfg.link_relay,
                                door=door).run())
            # A tunnel on this machine, for a phone that is away and a house with
            # no server for a relay: its end here is a carrier on loopback.
            from .link import Carrier, parse_tunnel
            if cfg.link_tunnel and parse_tunnel(cfg.link_tunnel) is None:
                print(f"link_tunnel is not a host name, ignored: {cfg.link_tunnel!r}", file=sys.stderr)
            elif cfg.link_tunnel and door is not None:
                try:
                    carrier = Carrier(cfg, door, cfg.resolve_link_port())
                    await carrier.start(cfg.resolve_link_carrier_port())
                    print(f"link door's tunnel carrier on 127.0.0.1:{cfg.resolve_link_carrier_port()}, "
                          f"for {parse_tunnel(cfg.link_tunnel)}")
                except (OSError, ValueError, OverflowError, ImportError) as exc:
                    print(f"tunnel carrier not opened (port {cfg.resolve_link_carrier_port()}): {exc}",
                          file=sys.stderr)
                    logging.getLogger("rac.link").error("tunnel carrier not opened: %s", exc)
                    carrier = None
        linked = asyncio.create_task(srv.link_peers.run())
        reaper = asyncio.create_task(srv.reaper())
        # A device revoked from the CLI loses its open sockets within a second.
        revoked = asyncio.create_task(srv.revocation_watch())
        updater = asyncio.create_task(srv.updater.loop())
        resumer = asyncio.create_task(srv.resume_interrupted())
        follower = asyncio.create_task(srv.follow_tickets())
        usage = asyncio.create_task(srv.usage_loop())
        # Resident agents' routines, and what each agent is doing now.
        routines = asyncio.create_task(srv.residents_loop())
        # Plane's board and the queue: a queue-labelled item moved to In Progress
        # is filed, and what the queue does with it comes back (plane_sync.py).
        planer = asyncio.create_task(srv.plane_sync.loop()) if cfg.plane.get("url") else None
        # The company board for the people who share this Mac: a socket each,
        # while config.toml names a folder for them (`board_door`).
        from .boarddoor import BoardDoor
        people_door = asyncio.create_task(BoardDoor(srv).run())
        # …and on a person's daemon (`board_home`), the company's products as
        # its own read-only copies, for its home page and its chats.
        company = asyncio.create_task(srv.company_loop())
        warmer = asyncio.create_task(srv.warm_models())
        # A loop that wakes seconds late is a phone that gives up on its ping.
        watch = asyncio.create_task(LoopWatch().run())
        learner = asyncio.create_task(srv.learn_transcription())
        # Meetings a restart cut off carry on from the piece they were on.
        meetings = asyncio.create_task(srv.meetings.recover())
        srv.install_starters()
        # Which doors are open, and once, ever, a chat that says how to put this
        # computer on a phone.
        phone = srv.link_opened(door, carrier)

        async def stopper() -> None:
            """Stand down once an update has been staged.

            The new code is already on disk by the time this fires; this process
            is the only thing still running the old code. Exiting hands over to
            whatever keeps the daemon alive on this machine — launchd with
            KeepAlive on macOS, start.ps1 on Windows — and it comes back on the
            new commit within seconds.
            """
            await srv.restart_requested.wait()
            srv.stopping = True
            print("update staged — stopping so the supervisor can restart us")
            for s in (*servers, *boards):
                s.should_exit = True

        stop = asyncio.create_task(stopper())
        try:
            await asyncio.gather(*(s.serve() for s in servers), *(_serve_board(s) for s in boards))
        finally:
            if binder is not None:
                binder.cancel()
            for s in (*servers, *boards):
                s.should_exit = True
            await asyncio.gather(*late, return_exceptions=True)
            linked.cancel()
            reaper.cancel()
            revoked.cancel()
            updater.cancel()
            resumer.cancel()
            recovery_tasks = [t for t in (srv._recovery, *srv._recovery_chats.values()) if t is not None]
            for task in recovery_tasks:
                task.cancel()
            await asyncio.gather(*recovery_tasks, return_exceptions=True)
            follower.cancel()
            usage.cancel()
            routines.cancel()
            if planer is not None:
                planer.cancel()
            people_door.cancel()
            company.cancel()
            warmer.cancel()
            watch.cancel()
            learner.cancel()
            meetings.cancel()
            if phone is not None:
                phone.cancel()
            await srv.meetings.close()
            stop.cancel()
            if relayer is not None:
                relayer.cancel()
            if carrier is not None:
                await carrier.close()
            if door is not None:
                await door.close()
            # Wait for helper owners to reap their children before the loop
            # can cancel the cleanup tasks themselves during final teardown.
            await asyncio.gather(*(t for t in (planer, routines, people_door) if t is not None),
                                 return_exceptions=True)
            requests = [*srv._dispatches, *getattr(srv, "_owned_tasks", ())]
            for task in requests:
                task.cancel()
            await asyncio.gather(*requests, return_exceptions=True)
            # Held CLIs are let go of, not stopped: the next daemon takes them
            # back with their turns still running (`held.py`).
            await srv.sessions.detach_all()
            from . import screen
            await screen.close_inputs()
            await srv.terms.close_all()
            await srv.talk.stop()
            await srv.preview_close()

    asyncio.run(main())


def _here(args: argparse.Namespace) -> dict:
    """Which agent a routine command is about: the chat it is run from, the
    way `ustabasi add` knows its chat, or one named with `--agent`."""
    here = os.environ.get("DIVAN_CHAT_ID")
    if getattr(args, "agent", None):
        return {"agent_id": args.agent, **({"from_chat": here} if here else {})}
    chat = getattr(args, "chat", None) or here
    if not chat:
        raise SystemExit("run this from inside a Divan chat, or name the agent with --agent")
    return {"chat_id": chat, **({"from_chat": here} if here and here != chat else {})}


def _from() -> dict:
    here = os.environ.get("DIVAN_CHAT_ID")
    return {"from_chat": here} if here else {}


def _when(t: float | None) -> str:
    return time.strftime("%a %d %b %H:%M", time.localtime(t)) if t else "-"


def _routine_line(r: dict) -> str:
    state = "on" if r.get("enabled") else "off"
    gated = ", gated" if r.get("gate") else ""
    limit = f", up to {r['max_minutes']} min" if r.get("max_minutes") else ""
    last = f", last {r['last_status']} {_when(r.get('last_run_at'))}" if r.get("last_status") else ""
    return (f"{r['id']}  [{state}] {r['title']} ({r['kind']}, {r['schedule']}{gated}{limit}) "
            f"next {_when(r.get('next_run_at'))}{last}")


def cmd_routine(args: argparse.Namespace) -> None:
    """`divan routine add|edit|list|pause|resume|rm|run`: an agent's own schedule,
    from the chat it lives in. See docs/RESIDENTS.md."""
    cfg = Config.load()
    what = args.what

    def call(typ: str, data: dict) -> dict:
        return asyncio.run(_protocol(cfg, typ, data))

    if what == "add":
        prompt = " ".join(args.prompt).strip()
        if prompt == "-" or not prompt:
            prompt = sys.stdin.read().strip()
        r = call("routine.add", {**_here(args), "title": args.title, "prompt": prompt,
                                 "schedule": args.schedule, "kind": args.kind, "model": args.model,
                                 **({"gate": args.gate} if args.gate is not None else {}),
                                 **({"max_minutes": args.max_minutes}
                                    if args.max_minutes is not None else {})})
        print("added  " + _routine_line(r))
    elif what == "list":
        r = call("routine.list", _here(args))
        for x in r.get("routines") or []:
            print(_routine_line(x))
        if not r.get("routines"):
            print("no routines")
        if args.runs:
            for x in r.get("runs") or []:
                print(f"  run {x['id']}  {x.get('title')}: {x['status']} {_when(x.get('started_at'))}"
                      + (f"  ({x['note']})" if x.get("note") else ""))
    elif what in ("pause", "resume"):
        r = call("routine.update", {**_from(), "id": args.id, "enabled": what == "resume"})
        print(_routine_line(r))
    elif what == "rm":
        call("routine.remove", {**_from(), "id": args.id})
        print(f"removed {args.id}")
    elif what == "run":
        r = call("routine.run", {**_from(), "id": args.id})
        print(f"started run {r['run_id']}; its result arrives in the agent's chat")
    elif what == "edit":
        data = {**_from(), "id": args.id}
        for k in ("title", "schedule", "kind", "model"):
            if getattr(args, k, None):
                data[k] = getattr(args, k)
        if args.gate is not None:
            data["gate"] = args.gate
        if args.max_minutes is not None:
            data["max_minutes"] = args.max_minutes
        if args.prompt:
            prompt = " ".join(args.prompt).strip()
            data["prompt"] = sys.stdin.read().strip() if prompt == "-" else prompt
            if not data["prompt"]:
                raise SystemExit("empty instructions; the routine was not changed")
        print(_routine_line(call("routine.update", data)))


def cmd_chat(args: argparse.Namespace) -> None:
    """`divan chat send --to CHAT [--from-chat CHAT] TEXT`: one agent writes to
    another agent's chat. The message is marked as coming from the sending
    chat, so the screens fold it into one line and its turn sends no push."""
    sender = args.from_chat or os.environ.get("DIVAN_CHAT_ID")
    if not sender:
        raise SystemExit("run this from inside a Divan chat, or name the sending chat with --from-chat")
    text = " ".join(args.text).strip()
    if text == "-" or not text:
        text = sys.stdin.read().strip()
    if not text:
        raise SystemExit("empty message; nothing was sent")
    r = asyncio.run(_protocol(Config.load(), "chat.send",
                              {"chat_id": args.to, "text": text, "from_chat": sender}))
    print(f"sent to {args.to}" + (" (queued behind its running turn)" if r.get("queued") else ""))


def cmd_resident(args: argparse.Namespace) -> None:
    """`divan resident set|show`: how forward the agent is, and when it keeps quiet."""
    cfg = Config.load()
    data = _here(args)
    if args.what == "set":
        if args.proactivity:
            data["proactivity"] = args.proactivity
        if args.quiet is not None:
            data["quiet_hours"] = args.quiet
        if args.pause:
            data["paused"] = True
        if args.unpause:
            data["paused"] = False
        for k in ("model", "effort"):
            if getattr(args, k) is not None:
                data[k] = getattr(args, k)
        r = asyncio.run(_protocol(cfg, "resident.set", data))["resident"]
    else:
        r = asyncio.run(_protocol(cfg, "resident.home", {**data, "create": False}))["resident"]
    p = r.get("presence") or {}
    print(f"{r['agent_id']}: proactivity {r['proactivity']}, quiet hours {r.get('quiet_hours') or 'none'}, "
          f"{'paused' if r.get('paused') else 'active'}, {r.get('routines', 0)} routine(s) on, "
          f"model {r.get('model') or 'default'}, effort {r.get('effort') or 'default'}, "
          f"now {p.get('state', '?')}, home chat {r.get('home_chat_id')}")


def cmd_secret(args: argparse.Namespace) -> None:
    """`divan secret put NAME --label "…"`: a key an agent made or fetched goes
    from stdin into the keychain, and what to write in the chat comes out. The
    value is never an argument (`ps` would show it) and never printed."""
    from . import secret_share
    value = sys.stdin.read().rstrip("\r\n")
    try:
        service = secret_share.put(args.name, value)
    except Exception as exc:
        # the message names the problem, never the value
        print(f"not kept: {exc if isinstance(exc, ValueError) else type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
    print(secret_share.token(service, args.label))


def cmd_vault(args: argparse.Namespace) -> None:
    """`divan vault list` / `divan vault get NAME`: an agent's way to the
    person's passwords, through this computer's daemon (vault.py). `list`
    never prints a password. `get` prints one item's password alone, without
    a newline, for a pipe or `$(...)`; `--notes` prints its notes instead."""
    cfg = Config.load()
    listing = asyncio.run(_protocol(cfg, "vault.list", {}))
    items = listing.get("items") or []
    if args.what == "list":
        for i in items:
            where = ", ".join(i.get("collections") or []) or ("shared" if i.get("shared") else "own")
            print(f"{i['id']}  {i['name']}  {i.get('username') or '-'}  {i.get('uri') or '-'}  [{where}]")
        return
    if not args.name:
        raise SystemExit("name the item: divan vault get NAME (or its id from `divan vault list`)")
    hits = [i for i in items if i["id"] == args.name] or [
        i for i in items if i["name"].casefold() == args.name.casefold()]
    if not hits:
        raise SystemExit(f"no item is named {args.name!r}; see `divan vault list`")
    if len(hits) > 1:
        raise SystemExit(f"{len(hits)} items are named {args.name!r}; give the id from `divan vault list`")
    answer = asyncio.run(_protocol(cfg, "vault.reveal", {"id": hits[0]["id"]}))
    sys.stdout.write(str(answer.get("notes" if args.notes else "password") or ""))


def cmd_handover(args: argparse.Namespace) -> None:
    """`divan handover`: an agent whose browser needs a person — a captcha, a
    site's sign-in page, a one-time code — hands that page to the phone and
    waits. The daemon finds it in the browser (any tab of any browser with a
    DevTools port, or the one `--port` names); the chat shows it as a card the
    person taps, drags and types into; this returns once it is over.

    What comes back is only how it ended — done, cancelled or timeout — and
    never what the person typed: that goes to the page and nowhere else.
    Exit 0 done, 1 not. `divan captcha` is this with `--reason captcha`."""
    import websockets
    cfg = Config.load()
    if not _already_serving(cfg.port):
        print(f"Nothing answers on port {cfg.port}: the daemon is not running.", file=sys.stderr)
        sys.exit(2)
    reason = getattr(args, "reason", None) or "captcha"
    data = {"port": args.port, "selector": args.selector, "url_match": args.url,
            "whole": getattr(args, "whole", False), "reason": reason,
            "until": getattr(args, "until", None), "timeout_s": args.timeout, "wait": True,
            "chat_id": os.environ.get("DIVAN_CHAT_ID") or None}

    async def run() -> dict:
        _own_daemon(cfg.port)
        dev, token = cfg.add_device("cli")
        try:
            uri = f"ws://127.0.0.1:{cfg.port}/ws?token={token}"
            async with websockets.connect(uri, max_size=8 * 1024 * 1024, ping_interval=20) as ws:
                await ws.send(json.dumps({"id": 1, "type": "handover.open", "data": data}))
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), args.timeout + 60)
                    except asyncio.TimeoutError:
                        raise SystemExit("the daemon never answered")
                    msg = json.loads(raw)
                    if msg.get("id") != 1:
                        continue
                    if msg.get("type") == "error":
                        d = msg.get("data") or {}
                        if d.get("code") == "unknown_type" or "unknown type" in str(d.get("message")):
                            raise SystemExit("this daemon is older than `divan handover`; update it")
                        raise SystemExit(f"{d.get('code') or 'refused'}: {d.get('message')}")
                    return msg.get("data") or {}
        finally:
            cfg.drop_call_device(dev.id)

    what = {"captcha": "captcha", "login": "sign-in page", "code": "code prompt"}[reason]
    print(f"{what} handed to the phone; waiting for the person…", flush=True)
    out = asyncio.run(run())
    state = out.get("state")
    outcome = out.get("outcome") or {"solved": "done", "timeout": "timeout"}.get(state, "cancelled")
    print({"solved": "done — carry on",
           "gone": "cancelled — the tab or browser closed first",
           "cancelled": "cancelled — the person gave up on it",
           "timeout": "timeout — nobody came in time"}.get(state, f"{outcome}"))
    print(f"outcome: {outcome}")
    sys.exit(0 if outcome == "done" else 1)


def cmd_captcha(args: argparse.Namespace) -> None:
    """`divan captcha`: the older name of `divan handover --reason captcha`."""
    args.reason = "captcha"
    cmd_handover(args)


def _pair_link(cfg: Config, name: str) -> None:
    """`divan pair --link`: a code for the link door instead of a token.

    What is printed is good once and for ten minutes, and names the daemon's
    certificate, so the QR code is neither a lasting secret nor something a
    phone could be talked into trusting another computer with. The token is
    made when the phone spends the code, and never appears here.
    """
    from . import link
    from .errors import Err
    try:
        # The tunnel's carrier is the running daemon's: one whose port was
        # taken never opened, and its name would lead the phone nowhere.
        text, addrs = link.phone_pairing(cfg, name, _answers(cfg.resolve_link_carrier_port()))
    except Err as exc:
        raise SystemExit(str(exc))
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(text)
        qr.print_ascii(invert=True)
    except Exception:
        pass
    print(f"\nDevice: {name}  Host: {', '.join(addrs)}")
    print(f"Good once, for {link.PAIR_TTL_S // 60} minutes. Or open this link on the phone:")
    print(text)


def cmd_pair(args: argparse.Namespace) -> None:
    cfg = Config.load()
    if getattr(args, "link", False):
        return _pair_link(cfg, args.name)
    dev, token = cfg.add_device(args.name)
    # The phone must reach the Tailscale address even when the daemon only binds
    # 127.0.0.1 (Windows without admin: `tailscale serve` forwards to loopback).
    from .config import tailscale_ip
    binds = [b for b in cfg.resolve_bind() if not b.startswith("127.")]
    host = tailscale_ip() or (binds[0] if binds else "127.0.0.1")
    payload = {"v": 1, "host": host, "port": cfg.port, "token": token,
               "name": cfg.host_name, "device_id": dev.id}
    text = json.dumps(payload, separators=(",", ":"))
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(text)
        qr.print_ascii(invert=True)
    except Exception:
        pass
    from urllib.parse import urlencode
    link = "divan://pair?" + urlencode({"host": host, "port": cfg.port, "token": token,
                                              "name": cfg.host_name, "device_id": dev.id})
    print(f"\nDevice: {dev.name} ({dev.id})  Host: {host}:{cfg.port}")
    print("Token for manual entry (shown once):")
    print(token)
    print("\nOr open this link on the phone:")
    print(link)


def cmd_web(args: argparse.Namespace) -> None:
    """Open the desktop panel in a browser, paired.

    The panel is just another device: it gets its own token, shows up in
    `devices`, and `revoke` cuts it off like it cuts off a phone. The token
    rides in the URL fragment, which browsers never send to a server and which
    the panel wipes out of the address bar once it has stored it.
    """
    from urllib.parse import urlencode
    cfg = Config.load()
    if not _panel_built():
        print("The panel is not built. Run: cd web && npm install && npm run build")
        return
    if not _already_serving(cfg.port):
        print(f"Nothing answers on port {cfg.port}. Start it first: divan serve")
        return
    # `--at` is the panel behind a tunnel (docs/TUNNEL.md): the browser is
    # somewhere else, so the address it dials is the tunnel's hostname on 443
    # and not this machine's loopback, and there is no browser here to open it
    # in. The device is marked as the tunnel's, which is the only door its
    # token opens; otherwise it is a device like any other — its own line in
    # `devices`, revocable on its own.
    if not args.at:
        _own_daemon(cfg.port)
    dev, token = cfg.add_device(args.name, tunnel=bool(args.at))
    host, port = (args.at, 443) if args.at else ("127.0.0.1", cfg.port)
    scheme = "https" if args.at else "http"
    # Token and device id, nothing else: the panel reads the address and the port
    # off the page it was served from. A fragment of 100 characters or more does
    # not survive a Cloudflare Access one-time-PIN sign-in (its form carries only
    # a shorter one over), and the browser then lands on a panel with no key.
    url = f"{scheme}://{host}:{port}/#" + urlencode({"t": token, "d": dev.id})
    print(f"Device: {dev.name} ({dev.id})")
    print(url)
    if args.at and not cfg.tunnel_allow_ips:
        print("\nNote: tunnel_allow_ips is empty, so the tunnel will refuse this"
              "\naddress along with every other. Add the browser's address to"
              "\n~/.divan/config.toml first — see docs/TUNNEL.md.")
    if not args.no_open and not args.at:
        _open_panel(url)


def cmd_preview(args: argparse.Namespace) -> None:
    """Print a link that shows a dev server on this computer's loopback through
    the daemon (`/preview/<port>/`, docs/PREVIEW.md), and the base path the dev
    server has to be started with.

    The link is good once and for ten minutes; opening it leaves a cookie for
    twelve hours. It belongs to a device of its own, `Preview` (or `--name`),
    made the first time and reused after, so `divan revoke` on it ends every
    preview it opened. The link is always on `preview_host`, a hostname of its
    own that the panel never uses, so a previewed page cannot read the panel's
    tokens; without it previews are off. With `--at` the device is the
    tunnel's and the link is https, as for `divan web --at`.
    """
    from . import preview as pv
    cfg = Config.load()
    port = args.port
    rng = pv.allowed_range(cfg.preview_ports)
    if pv.port_of(str(port), cfg.preview_ports) is None:
        where = f"{rng[0]}-{rng[1]}" if rng else "none (set preview_ports in config.toml)"
        print(f"Port {port} is not open to previews. This computer's preview ports: {where}",
              file=sys.stderr)
        sys.exit(2)
    origin = pv.origin_for(cfg.preview_host, bool(args.at), cfg.port)
    if origin is None:
        print("Previews are off: set preview_host in config.toml to a hostname of their own,\n"
              "a second name for this daemon that the panel never uses (docs/PREVIEW.md).",
              file=sys.stderr)
        sys.exit(2)
    if not _already_serving(cfg.port):
        print(f"Nothing answers on port {cfg.port}. Start it first: divan serve", file=sys.stderr)
        sys.exit(2)
    tunnel = bool(args.at)
    dev = next((d for d in cfg.devices.values() if d.name == args.name and d.tunnel == tunnel), None)
    if dev is None:
        # Its token is never shown: the preview cookie names the device, and
        # nothing else ever has to present it.
        dev, _ = cfg.add_device(args.name, tunnel=tunnel)
    ticket = pv.mint_ticket(pv.load_key(pv.key_path(CONFIG_DIR)), port, dev.id, keep=args.keep_prefix)
    base = pv.prefix(port) + "/"
    print(f"Device: {dev.name} ({dev.id})")
    print(f"Link (good once, for {pv.TICKET_TTL_S // 60} minutes):")
    print(f"{origin}{base}?{pv.TICKET_PARAM}={ticket}")
    print(f"Base path: {base}")
    if args.keep_prefix:
        print(f"This link asks the dev server for {base}<path> as it is. Start it with that base")
        print("path, so it serves there and its pages link to it:")
        print(f"  vite --host 127.0.0.1 --port {port} --base {base}")
        print(f"  next dev -H 127.0.0.1 -p {port}   with basePath: '{pv.prefix(port)}' in next.config.js")
    else:
        print(f"This link asks the dev server for {base}<path> as /<path>. Its pages must link")
        print(f"under {base}: relative links, or absolute ones built from X-Forwarded-Prefix.")
        print("A dev server started with the base path (vite --base, Next basePath) wants the")
        print(f"path kept instead: divan preview {port} --keep-prefix" + (f" --at {args.at}" if args.at else ""))
    if not pv.listening(port):
        print(f"\nNote: nothing is listening on 127.0.0.1:{port} yet; the link answers 502 until it is.")
    if args.at and not pv.is_host(args.at, cfg.preview_host):
        print(f"\nNote: the link is on preview_host ({cfg.preview_host}), not on {args.at}: a preview"
              "\nnever shares the panel's host. Route that name through the tunnel too (docs/PREVIEW.md).")
    if args.at and not cfg.tunnel_allow_ips and cfg.tunnel_access() is None:
        print("\nNote: tunnel_allow_ips is empty, so the tunnel will refuse this"
              "\naddress along with every other. See docs/TUNNEL.md.")


def _device_line(d) -> str:
    """One device, on one line: which door it uses, and when and where it last did."""
    seen = (time.strftime("%Y-%m-%d %H:%M", time.localtime(d.last_seen))
            if d.last_seen else "never")
    line = (f"{d.id}  {d.name:20s}  push={'yes' if d.push_token else 'no'}"
            f"  {'tunnel' if d.tunnel else '      '}  seen={seen}")
    if d.tunnel and d.last_addr:
        line += f"  from={d.last_addr}"
    return line.rstrip()


def cmd_peer(args: argparse.Namespace) -> None:
    """The other computers this one speaks for in the panel (fleet.py).

    `add` takes the link `divan pair` printed on that computer, proves it by
    connecting with it, and keeps it in peers.json. The token is never printed
    back: `list` shows names and addresses only. The link carries a lasting
    token, so it is read from stdin (`-` or no link given), or asked for
    without an echo at a terminal, rather than taken as an argument, which
    every user of the computer can read with `ps`.
    """
    from . import fleet, link_peer
    cfg = Config.load()
    peers = fleet.Directory(CONFIG_DIR / "peers.json")
    if args.what == "list":
        for p in peers.all():
            print(f"{p.id}  {p.name:20s}  {p.addr}" + (f"  owner={p.owner}" if p.owner else ""))
        if not peers.all():
            print("(no peers)")
        return
    if args.what == "remove":
        gone = peers.get(args.target)
        if gone is None:
            print("no such peer")
            sys.exit(1)
        peers.remove(gone.id)
        asyncio.run(fleet.retire(gone, None, peers))
        print(f"removed {gone.name} ({gone.id})")
        return
    asked = getattr(args, "replace", None)
    old = peers.get(asked) if asked else None
    if asked and old is None:
        print("no such peer to replace", file=sys.stderr)
        sys.exit(2)
    names = cfg.person_names()
    owner = args.owner or (names[0] if names else None)
    if owner and names and owner not in names:
        print(f"no such person: {owner}", file=sys.stderr)
        sys.exit(2)
    text = _peer_link(args.target)
    from . import link
    identity = link.link_dir() / "identity.pem"
    try:
        fields = asyncio.run(fleet.register(text, link.Identity.load().fp if identity.exists() else ""))
    except fleet.PeerError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        sys.exit(2)
    old = old or peers.match(fields)
    old_pem = None
    if old is not None and old.link and link_peer.pem_path(old.link["fp"]).exists():
        old_pem = link_peer.pem_path(old.link["fp"]).read_bytes()
    try:
        label = fleet.clean_name(fields["info"].get("name"), fields["name"])
        peer, replaced = peers.put(fields, label, owner, cfg.port, asked)
    except (link_peer.LinkPeerError, OSError) as exc:
        asyncio.run(fleet.give_back(fields))
        print(f"not registered: {exc}", file=sys.stderr)
        sys.exit(2)
    if replaced is not None:
        asyncio.run(fleet.retire(replaced, old_pem, peers))
    print(f"{'re-paired' if replaced else 'registered'} {peer.name} ({peer.id}) at {peer.addr}")


def _peer_link(target: str) -> str:
    """The pairing link for `peer add`: from stdin or a prompt that does not
    echo it; an argument still works, with a word about `ps`."""
    if target and target != "-":
        print("note: a link given as an argument is readable by every user of this computer while the "
              "command runs; next time give it on stdin: divan peer add < link.txt", file=sys.stderr)
        return target
    if sys.stdin is not None and sys.stdin.isatty():
        import getpass
        text = getpass.getpass("The link `divan pair` printed on the other computer: ")
    else:
        text = sys.stdin.readline() if sys.stdin is not None else ""
    text = text.strip()
    if not text:
        print("no link: give the one `divan pair` printed on stdin (divan peer add < link.txt)", file=sys.stderr)
        sys.exit(2)
    return text


class _Local(Exception):
    """Why a ticket stays on this computer: one line, after `local: `."""

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


class _Unknown(Exception):
    """Why nobody can say whether the peer queued the ticket: the add was sent
    and its answer did not come back. One line, after `unknown: `."""


#: How long the peer is given to answer `ustabasi.add`: longer than its own
#: queue CLI is given to file it (`ustabasi.CLI_TIMEOUT`), so that an answer
#: that is only slow is still heard.
ADD_TIMEOUT_S = 60.0


#: How long the peer's door on the home network has to answer for the peer to
#: count as home.
HOME_TIMEOUT_S = 2.0


def _git(repo: str, *args: str, timeout: float = 10) -> str:
    import subprocess
    try:
        r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        raise _Local(f"git {args[0]} failed in {repo}")
    if r.returncode != 0:
        raise _Local(f"git {args[0]} failed in {repo}: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout.strip()


#: Apple's own netcat. macOS's Local Network privacy refuses a LAN connection
#: from an interpreter it has not been allowed for ("No route to host", 14 Dec
#: 2026, from a ticket worker's shell), and does not hold its own tools to that.
NC = "/usr/bin/nc"


async def _connects(host: str, port: int) -> bool:
    if sys.platform == "darwin" and os.path.exists(NC):
        proc = await asyncio.create_subprocess_exec(
            NC, "-z", "-G", str(int(HOME_TIMEOUT_S)), host, str(port),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            return await asyncio.wait_for(proc.wait(), HOME_TIMEOUT_S + 1) == 0
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return False
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), HOME_TIMEOUT_S)
    except (OSError, asyncio.TimeoutError):
        return False
    w.close()
    return True


async def _home(addrs: list[str]) -> bool:
    """Whether one of a linked peer's addresses on its home network takes a
    TCP connection: the peer is on the same network as this computer."""
    from . import link_peer
    for a in addrs:
        at = link_peer._endpoint(a)
        if at and await _connects(*at):
            return True
    return False


async def _ask(ws, rid: str, typ: str, data: dict | None = None, timeout: float | None = None) -> dict:
    """One request on a peer's socket and its answer, past any events."""
    from . import fleet
    await ws.send(json.dumps({"id": rid, "type": typ, "data": data or {}}))
    async with asyncio.timeout(fleet.ANSWER_TIMEOUT_S if timeout is None else timeout):
        while True:
            msg = json.loads(await ws.recv())
            if isinstance(msg, dict) and msg.get("id") == rid:
                if msg.get("type") == "ok":
                    return msg.get("data") or {}
                d = msg.get("data") or {}
                raise _Local(f"{typ} refused: {d.get('message') or 'no reason'}", str(d.get("code") or ""))


async def forward_ticket(spec: dict, executor: dict, peers) -> str:
    """Hand a ticket to the computer `[executor] peer` names, or raise _Local.

    The peer takes it only when it can do the work as this computer would: it
    has the repository, this computer's commits are all on origin, it is on the
    same network, plugged in and has a free slot. Nothing is sent before every
    one of those holds. Once the ticket is sent, a failure is `_Unknown`, not
    `_Local`: the peer may have filed it, and filing it here as well would be
    the same work done twice. Only a card the peer refuses before its queue is
    asked (`bad_card`) is still this computer's to file.
    """
    from . import fleet, link_peer
    want = str(executor.get("peer") or "").strip()
    if not want:
        raise _Local("no [executor] peer in config.toml")
    peer = next((p for p in peers.all() if want in (p.name, p.id)), None)
    if peer is None:
        raise _Local(f"no paired computer named {want}")
    repo = str(spec.get("repo") or "")
    card = spec.get("card")
    if not repo or not isinstance(card, dict):
        raise _Local("the ticket has no repo or no card")
    folder = Path(repo).expanduser().name
    if folder in (executor.get("keep_local") or []):
        raise _Local(f"{folder} is in keep_local")
    branch = str(spec.get("base_branch") or "main").removeprefix("origin/")
    local = str(Path(repo).expanduser())
    _git(local, "remote", "get-url", "origin")
    _git(local, "fetch", "--quiet", "origin", branch, timeout=60)
    if _git(local, "rev-list", f"origin/{branch}..{branch}"):
        raise _Local(f"{folder} has commits on {branch} that are not on origin")
    route = link_peer.Route.of(peer.link)
    if not route or not route.addrs or not await _home(route.addrs):
        raise _Local(f"{peer.name} is not on this network")
    try:
        async with link_peer.reach(peer.host, peer.port, peer.token, peer.link) as (host, port):
            ws, first = await fleet.dial(host, port, peer.token, once=True)
            try:
                status = json.loads(first)
                power = (status.get("data") or {}).get("power") if status.get("event") == "host.status" else None
                if not (power or {}).get("ac"):
                    raise _Local(f"{peer.name} is on battery" if power else f"{peer.name} does not say it is plugged in")
                projects = (await _ask(ws, "1", "host.projects")).get("projects") or []
                there = next((p for p in projects if p.get("name") == folder and p.get("is_git")), None)
                if there is None:
                    raise _Local(f"{peer.name} has no checkout of {folder}")
                queue = await _ask(ws, "2", "ustabasi.list", {"closed_limit": 0})
                if not queue.get("available"):
                    raise _Local(f"{peer.name} has no ticket queue")
                running = sum(1 for t in queue.get("tickets") or [] if t.get("status") == "running")
                slots = (queue.get("queue") or {}).get("slots")
                if running >= (slots if isinstance(slots, int) and slots > 0 else 1):
                    raise _Local(f"{peer.name} queue is full ({running} running)")
                sent = {**spec, "repo": there["path"], "base_branch": f"origin/{branch}"}
                try:
                    tid = (await _ask(ws, "3", "ustabasi.add", sent, ADD_TIMEOUT_S)).get("id")
                except _Local as exc:
                    if exc.code == "bad_card":
                        raise
                    raise _Unknown(f"{peer.name} answered: {exc}")
                except Exception as exc:
                    raise _Unknown(f"{peer.name} did not answer ({type(exc).__name__}: {exc})")
            finally:
                with contextlib.suppress(Exception):
                    await ws.close()
    except fleet.PeerError as exc:
        raise _Local(f"{peer.name} unreachable: {exc}")
    return f"forwarded {peer.name} #{tid}"


def cmd_ticket(args: argparse.Namespace) -> None:
    """`divan ticket forward --json FILE`: file a ticket on the paired computer
    config.toml's `[executor] peer` names when it is home, plugged in and free.
    Prints `forwarded <name> #N`; or `local: <reason>` and exits 3 having sent
    nothing, so the caller files it here instead; or, when the ticket was sent
    and its answer never came, `unknown: <reason>` and exits 4: the peer may
    have queued it, so it is filed nowhere else until its queue says not."""
    import tomllib
    from . import fleet
    try:
        spec = json.loads(sys.stdin.read() if args.json == "-" else Path(args.json).read_text())
        if not isinstance(spec, dict):
            raise _Local("the ticket JSON is not an object")
        raw = tomllib.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
        executor = raw.get("executor") if isinstance(raw.get("executor"), dict) else {}
        print(asyncio.run(forward_ticket(spec, executor, fleet.Directory(CONFIG_DIR / "peers.json"))))
    except _Local as exc:
        print(f"local: {exc}")
        sys.exit(3)
    except _Unknown as exc:
        print(f"unknown: {exc}; look at its queue before filing it anywhere"[:300])
        sys.exit(4)
    except Exception as exc:
        print(f"local: {type(exc).__name__}: {exc}"[:300])
        sys.exit(3)


def cmd_devices(args: argparse.Namespace) -> None:
    cfg = Config.load()
    if not cfg.devices:
        print("(no devices)")
    for d in cfg.devices.values():
        print(_device_line(d))


def cmd_plane_login(args: argparse.Namespace) -> None:
    """`divan plane-login PERSON EMAIL`: sign one of this computer's people in
    to Plane once, so the Board opens signed in as them (plane_gateway.py).
    The session is made by Plane's own shell (`[plane] shell`) and kept in the
    keychain; it is never printed."""
    from . import plane_gateway as pg
    from . import secret_share
    cfg = Config.load()
    names = cfg.person_names()
    if names and args.person not in names:
        raise SystemExit(f"no such person here: {args.person} (people: {', '.join(names)})")
    key = pg.mint_session(str(cfg.plane.get("shell") or ""), args.email)
    secret_share.put(pg.session_name(args.person), key)
    print(f"{args.person} is signed in to Plane as {args.email} on the Board.")


def cmd_revoke(args: argparse.Namespace) -> None:
    cfg = Config.load()
    print("revoked" if cfg.revoke(args.device_id) else "no such device")


def cmd_unlock(args: argparse.Namespace) -> None:
    """Lift a tunnel lock on the running daemon (docs/TUNNEL.md).

    The lock lives only in the daemon's memory, so this asks the daemon — over
    loopback, as a device minted for the call — rather than editing a file.
    """
    cfg = Config.load()
    if not _already_serving(cfg.port):
        print(f"Nothing answers on port {cfg.port}, so nothing is locked.", file=sys.stderr)
        sys.exit(2)
    out = asyncio.run(_protocol(cfg, "tunnel.unlock", {"addr": args.addr}))
    print(f"unlocked {out.get('addr')}" if out.get("was_locked")
          else f"{out.get('addr')} was not locked")


# ── products, from a shell on the computer they are run from ─────────────────
#
# Divan has no form for making a project and is not getting one. A product is
# something a person decides exists, and the way that is said is a sentence in
# the app's chat — so the thing that has to be able to make one is the agent in
# that chat, which has this shell and no screen at all.
#
# So this is that entrance, and it goes the way the phone goes: the
# `divan.project.*` requests over the daemon's own socket, through the handlers
# that fence a repository path and refuse a field nobody has. Writing to the
# database directly would skip both, on the one table whose rows decide where an
# autonomous worker gets a shell.

#: How long the daemon is given to answer. Generous for a call over loopback,
#: because the first connection to a daemon that has just started costs it a
#: probe of every CLI it can find (seconds, once) — and a request that gave up
#: early would be a product created by a command that printed a timeout, which
#: the next attempt would then refuse as a duplicate.
_ANSWER_TIMEOUT_S = 120


async def _protocol(cfg: Config, typ: str, data: dict) -> dict:
    """One request to the daemon on this computer, as a paired device.

    The token is minted for the call and revoked after it, the way `web` mints
    one for a browser: a command that leaves a permanent key in the device list
    is a key nobody knows is there.
    """
    import websockets
    _own_daemon(cfg.port)
    dev, token = cfg.add_device("cli", cli=True)
    try:
        uri = f"ws://127.0.0.1:{cfg.port}/ws?token={token}"
        async with websockets.connect(uri, max_size=8 * 1024 * 1024) as ws:
            await ws.send(json.dumps({"id": 1, "type": typ, "data": data}))
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), _ANSWER_TIMEOUT_S)
                except asyncio.TimeoutError:
                    raise SystemExit(
                        "the daemon did not answer. It may have done the work"
                        " anyway — check `divan project list` before"
                        " trying again.")
                msg = json.loads(raw)
                if msg.get("id") != 1:
                    # Every connection opens with a `host.status` event.
                    continue
                if msg.get("type") == "error":
                    d = msg.get("data") or {}
                    raise SystemExit(f"{d.get('code') or 'refused'}: {d.get('message')}")
                return msg.get("data") or {}
    finally:
        cfg.drop_call_device(dev.id)


#: The flags, and the fields they are. Kept as a table because the mapping is
#: the whole of this command: `--started` is `started_at`, and a flag nobody
#: passed is not a field set to nothing.
PROJECT_FLAGS = (("name", "name"), ("slug", "slug"), ("kind", "kind"),
                 ("purpose", "purpose"), ("started", "started_at"),
                 ("stage", "stage"), ("sort", "sort"))


def _project_fields(args: argparse.Namespace) -> dict:
    """The fields this invocation actually gives.

    Only what was passed. `--purpose ""` clears a purpose and no `--purpose` at
    all leaves it alone, and the request tells those apart by whether the key is
    in the object — which is also why `--archive` and `--unarchive` are two
    flags and not one with a value.
    """
    out: dict = {}
    for flag, field in PROJECT_FLAGS:
        value = getattr(args, flag, None)
        if value is not None:
            out[field] = value
    if getattr(args, "repo", None) is not None:
        out["repos"] = list(args.repo)
    if getattr(args, "branch", None):
        out["branches"] = list(args.branch)
    if getattr(args, "archive", False):
        out["archived"] = True
    if getattr(args, "unarchive", False):
        out["archived"] = False
    if getattr(args, "admins_only", False):
        out["admins_only"] = True
    if getattr(args, "everyone", False):
        out["admins_only"] = False
    return out


def _project_line(p: dict) -> str:
    """One product, on one line: what it is called, what it is, where it stands."""
    kind = f" ({p['kind']})" if p.get("kind") else ""
    stage = f" · {p['stage']}" if p.get("stage") else ""
    stage += " · admins only" if p.get("admins_only") else ""
    since = (" since " + time.strftime("%Y-%m-%d", time.localtime(p["started_at"]))
             if p.get("started_at") else "")
    where = p.get("summary_line") or ""
    return (f"{p.get('name', '')}{kind}{stage}  [{p.get('slug', '')}]{since}"
            + (f"  — {where}" if where else ""))


def cmd_project(args: argparse.Namespace) -> None:
    cfg = Config.load()
    if not _already_serving(cfg.port):
        print(f"Nothing answers on port {cfg.port}. Start it first: divan serve",
              file=sys.stderr)
        sys.exit(2)
    fields = _project_fields(args)
    if args.what == "list":
        out = asyncio.run(_protocol(cfg, "divan.projects", {}))
        if args.json:
            print(json.dumps(out, indent=2))
            return
        for p in out.get("projects") or []:
            print(_project_line(p))
            for repo in p.get("repos") or []:
                print(f"    {repo}")
        held = sum(((out.get("unfiled") or {}).get("counts") or {}).values())
        if held:
            print(f"\n{held} card(s) no product has claimed yet — `unfiled`.")
        return
    if args.what == "create":
        fields["name"] = args.name
        out = asyncio.run(_protocol(cfg, "divan.project.create", fields))
    else:
        fields["project"] = args.project
        out = asyncio.run(_protocol(cfg, "divan.project.update", fields))
    print(json.dumps(out, indent=2) if args.json else _project_line(out))


def _project_parser(sub) -> None:
    p = sub.add_parser("project", help="create or edit a product on the board")
    what = p.add_subparsers(dest="what", required=True)

    def shared(sp, creating: bool) -> None:
        sp.add_argument("--repo", action="append",
                        help="a repository this product owns; repeatable, and on"
                             " `update` it replaces the list")
        sp.add_argument("--kind", help="app, web, library, client work, research…")
        sp.add_argument("--purpose", help="what it is for, in a sentence or two")
        sp.add_argument("--started", help="when the product began: 2026-03-01")
        sp.add_argument("--stage", help="where it is in its life: idea, build, beta,"
                                       " live, growth")
        sp.add_argument("--json", action="store_true")
        if creating:
            sp.add_argument("--branch", action="append",
                            help="a branch beyond the default five; repeatable")
            sp.add_argument("--slug", help="the key every machine matches it by,"
                                          " when that is not the name")
        else:
            sp.add_argument("--name", help="what a screen calls it; the key stays put")
            sp.add_argument("--sort", type=int)
            sp.add_argument("--archive", action="store_true",
                            help="take it off the board without deleting it")
            sp.add_argument("--unarchive", action="store_true")
            sp.add_argument("--admins-only", action="store_true",
                            help="only admins see it on the company board; to"
                                 " everybody else it is not there")
            sp.add_argument("--everyone", action="store_true",
                            help="the company board shows it to everybody again")

    ls = what.add_parser("list", help="every product, and what is unclaimed")
    ls.add_argument("--json", action="store_true")
    create = what.add_parser("create", help="a product. The only thing that makes one")
    create.add_argument("name")
    shared(create, True)
    update = what.add_parser("update", help="change one, by id, key or name")
    update.add_argument("project")
    shared(update, False)
    p.set_defaults(fn=cmd_project)


# ── a demo machine's first screen ────────────────────────────────────────────
#
# A reviewer pairs a phone with a demo machine (`demo = true`) and the first
# thing they see is Divan. Empty, it explains nothing; so this puts one product
# on it, a few cards across the board and one chat that has run, all through
# the same requests the phone makes. Everything is looked up by name before it
# is made, so running it again changes nothing.

DEMO_PROJECT = ("Sample app", "sample-app")
DEMO_PURPOSE = "A small app to show what a board and a chat look like."
DEMO_CARDS = (
    ("Sign in with Apple", "Let people sign in with their Apple ID.", "done"),
    ("Offline reading", "Keep the last ten articles readable without a connection.",
     "in_progress"),
    ("Fix the README typo", "The first line says 'exmaple'.", "review"),
    ("Export notes as PDF", "One button, one file, shareable.", "queued"),
    ("Home screen widget", "Today's reading time at a glance.", "ice_box"),
)
DEMO_CHAT = "Fix the README typo"
DEMO_README = "# Sample app\n\nA small exmaple project.\n"


class _Link:
    """Several requests over one socket, and the events that arrive between them.

    `_protocol` is one request and done; seeding a chat has to send a message,
    answer the approval it raises and wait for the turn to end, all as the same
    device.
    """

    def __init__(self, ws) -> None:
        self.ws = ws
        self.rid = 0
        self.events: list[dict] = []

    async def call(self, typ: str, data: dict) -> dict:
        self.rid += 1
        rid = self.rid
        await self.ws.send(json.dumps({"id": rid, "type": typ, "data": data}))
        while True:
            msg = await self._recv()
            if msg.get("id") != rid:
                continue
            if msg.get("type") == "error":
                d = msg.get("data") or {}
                raise SystemExit(f"{typ}: {d.get('code') or 'refused'}: {d.get('message')}")
            return msg.get("data") or {}

    async def event(self, chat_id: str, names: tuple[str, ...]) -> dict:
        """The next event of one of these kinds for this chat."""
        while True:
            for i, ev in enumerate(self.events):
                if ev.get("chat_id") == chat_id and ev.get("event") in names:
                    return self.events.pop(i)
            await self._recv()

    async def _recv(self) -> dict:
        try:
            raw = await asyncio.wait_for(self.ws.recv(), _ANSWER_TIMEOUT_S)
        except asyncio.TimeoutError:
            raise SystemExit("the daemon did not answer")
        msg = json.loads(raw)
        if msg.get("type") == "event":
            self.events.append(msg)
        return msg


async def _demo_seed(cfg: Config, folder: Path) -> dict:
    import websockets
    _own_daemon(cfg.port)
    dev, token = cfg.add_device("cli")
    made = {"project": 0, "cards": 0, "chat": 0}
    try:
        uri = f"ws://127.0.0.1:{cfg.port}/ws?token={token}"
        async with websockets.connect(uri, max_size=8 * 1024 * 1024) as ws:
            link = _Link(ws)
            name, slug = DEMO_PROJECT
            listed = await link.call("divan.projects", {})
            project = next((p for p in listed.get("projects") or []
                            if p.get("slug") == slug), None)
            if project is None:
                project = await link.call("divan.project.create", {
                    "name": name, "slug": slug, "kind": "app",
                    "purpose": DEMO_PURPOSE, "repos": [str(folder)]})
                made["project"] = 1
            board = await link.call("divan.board", {"project_id": project["id"]})
            have = {c["title"] for col in (board.get("columns") or {}).values() for c in col}
            # Created bottom of the board first, so each column reads top-down
            # in the order written above.
            for title, summary, column in reversed(DEMO_CARDS):
                if title in have:
                    continue
                await link.call("divan.card.create", {
                    "project_id": project["id"], "title": title,
                    "summary": summary, "column": column})
                made["cards"] += 1
            chats = (await link.call("chat.list", {"include_archived": True})).get("chats") or []
            if not any(c.get("cwd") == str(folder) and DEMO_CHAT in (c.get("title") or "")
                       for c in chats):
                chat = await link.call("chat.create", {
                    "provider": "demo", "cwd": str(folder), "title": DEMO_CHAT})
                await link.call("chat.send", {"chat_id": chat["id"],
                                              "text": "Can you fix the typo in the README?"})
                ask = await link.event(chat["id"], ("approval.request", "turn.done", "turn.error"))
                if ask["event"] == "approval.request":
                    await link.call("approval.respond", {
                        "chat_id": chat["id"], "decision": "allow",
                        "request_id": ask["data"]["request_id"]})
                    ask = await link.event(chat["id"], ("turn.done", "turn.error"))
                if ask["event"] == "turn.error":
                    raise SystemExit(f"the sample chat failed: {(ask.get('data') or {}).get('message')}")
                await link.call("chat.update", {"chat_id": chat["id"],
                                                "project_id": project["id"]})
                made["chat"] = 1
    finally:
        cfg.drop_call_device(dev.id)
    return made


def cmd_demo_seed(args: argparse.Namespace) -> None:
    cfg = Config.load()
    if not cfg.demo:
        # Off a demo machine the chat below would be a real agent's turn,
        # on somebody's real subscription, editing a real folder.
        print("This is not a demo machine. Set `demo = true` in config.toml first"
              " (daemon/README.md, 'Demo machine').", file=sys.stderr)
        sys.exit(2)
    if not _already_serving(cfg.port):
        print(f"Nothing answers on port {cfg.port}. Start it first: divan serve",
              file=sys.stderr)
        sys.exit(2)
    # The chat needs a folder to sit in, inside the roots a chat may open. The
    # demo agent never touches it; this is the one write, and only once.
    folder = Path(cfg.allowed_roots[0]).expanduser().resolve() / DEMO_PROJECT[1]
    folder.mkdir(parents=True, exist_ok=True)
    readme = folder / "README.md"
    if not readme.exists():
        readme.write_text(DEMO_README)
    made = asyncio.run(_demo_seed(cfg, folder))
    if not any(made.values()):
        print("Already seeded; nothing to add.")
        return
    print(f"Seeded: {made['project']} project, {made['cards']} card(s),"
          f" {made['chat']} chat — in {folder}")


PLIST_LABEL = "com.yakup.divan"


def service_suffix(config_dir: Path, home: Path | None = None) -> str:
    """Short stable suffix for a daemon with its own DIVAN_HOME, or '' for the
    default home (`~/.divan`) so a second daemon gets its own service entry."""
    import hashlib
    base = ((home if home is not None else Path.home()).expanduser().resolve()) / ".divan"
    target = config_dir.expanduser().resolve()
    if target == base:
        return ""
    return hashlib.sha256(str(target).encode("utf-8")).hexdigest()[:8]


def _plist_label(config_dir: Path | None = None, home: Path | None = None) -> str:
    suffix = service_suffix(config_dir, home) if config_dir is not None else ""
    return f"{PLIST_LABEL}.{suffix}" if suffix else PLIST_LABEL


def _plist_path(config_dir: Path | None = None, home: Path | None = None):
    from pathlib import Path
    root = home if home is not None else Path.home()
    return root / "Library" / "LaunchAgents" / f"{_plist_label(config_dir, root)}.plist"


def _plist_labels(user: str, config_dir: Path | None = None, home: Path | None = None) -> list[str]:
    """Every label this daemon has been registered under on macOS: the one
    `install` and daemon/install.sh write, and the ones from before the rename."""
    suffix = service_suffix(config_dir, home) if config_dir is not None else ""
    if suffix:
        return [f"{PLIST_LABEL}.{suffix}"]
    from . import legacy
    return [PLIST_LABEL, *legacy.plist_labels(user)]


def _uninstall_launchd(home: Path, uid: str, user: str, run,
                       config_dir: Path | None = None) -> list[str]:
    """Boot out and delete whichever of the labels has a plist. Returns the
    labels it removed. `run` is subprocess.run, passed in so a test can see
    the launchctl calls without making them."""
    removed = []
    for label in _plist_labels(user, config_dir, home):
        path = home / "Library" / "LaunchAgents" / f"{label}.plist"
        if not path.exists():
            continue
        run(["launchctl", "bootout", f"gui/{uid}/{label}"], capture_output=True)
        path.unlink()
        removed.append(label)
    return removed


WIN_RUN_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
WIN_TASK = "divan"


def _win_uninstall(config_dir: Path | None = None) -> None:
    """Undo what daemon/install.ps1 set up: autostart (task or Run key), the
    Tailscale Serve forward, and the running daemon. No admin needed."""
    import os
    import subprocess
    from pathlib import Path
    cfg = Config.load()
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    target = config_dir if config_dir is not None else CONFIG_DIR
    suffix = service_suffix(target, home)
    task = f"{WIN_TASK}-{suffix}" if suffix else WIN_TASK
    subprocess.run(["reg", "delete", WIN_RUN_KEY, "/v", task, "/f"], capture_output=True)
    subprocess.run(["schtasks", "/Delete", "/TN", task, "/F"], capture_output=True)
    for ts in ("tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
        r = subprocess.run([ts, "serve", f"--tcp={cfg.port}", "off"], capture_output=True)
        if r.returncode == 0:
            break
    # The supervisor (start.ps1) restarts the daemon on exit, so stop it first.
    launcher = Path(LOG_DIR).parent / "start.ps1"
    launcher_str = str(launcher).replace("'", "''")
    ps = (f"$l = '{launcher_str}'; "
          "$sups = @(Get-CimInstance Win32_Process | Where-Object { "
          "$_.Name -match '^powershell' -and $_.CommandLine -like \"*$l*\" "
          f"-and $_.ProcessId -ne {os.getpid()} }}); "
          "foreach ($s in $sups) { "
          "Get-CimInstance Win32_Process | Where-Object { $_.ParentProcessId -eq $s.ProcessId } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
          "Stop-Process -Id $s.ProcessId -Force -ErrorAction SilentlyContinue }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True)
    launcher.unlink(missing_ok=True)
    print("Removed: autostart, tailscale serve, and the running daemon.")


def cmd_install(args: argparse.Namespace) -> None:
    """Register the daemon so it starts with the machine and restarts on crash.

    macOS uses a launchd agent, Linux a systemd --user unit. On Windows the
    logon task is created by install.ps1, which also handles the firewall."""
    if sys.platform == "linux":
        return _install_systemd()
    if sys.platform == "win32":
        print("On Windows, use this instead: powershell -ExecutionPolicy Bypass -File .\\daemon\\install.ps1",
              file=sys.stderr)
        sys.exit(2)
    import os, plistlib, subprocess
    from pathlib import Path
    exe = Path(sys.argv[0]).resolve()
    label = _plist_label(CONFIG_DIR, Path.home())
    env_vars = {
        "DIVAN_HOME": str(CONFIG_DIR),
        "PATH": str(Path.home() / ".local/bin") + ":/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(Path.home()),
    }
    if os.environ.get("DIVAN_PORT"):
        env_vars["DIVAN_PORT"] = os.environ["DIVAN_PORT"]
    plist = {
        "Label": label,
        "ProgramArguments": [str(exe), "serve"],
        "RunAtLoad": True,
        "KeepAlive": True,
        # Without this launchd runs the job as "Standard": every thread of the
        # daemon, and of whatever it starts, is clamped to Utility QoS and its
        # disk I/O to a lower tier. On a busy computer that is an event loop
        # that wakes half a minute late and every client frozen meanwhile.
        "ProcessType": "Interactive",
        # launchd's default is 256 open files, and each client, relay and
        # held CLI takes a few: a daemon at the limit refuses connections.
        "SoftResourceLimits": {"NumberOfFiles": 8192},
        "WorkingDirectory": str(Path.home()),
        "StandardOutPath": str(LOG_DIR / "launchd.out.log"),
        "StandardErrorPath": str(LOG_DIR / "launchd.err.log"),
        "EnvironmentVariables": env_vars,
    }
    path = _plist_path(CONFIG_DIR, Path.home())
    from .config import make_home
    path.parent.mkdir(parents=True, exist_ok=True)
    make_home()
    LOG_DIR.mkdir(exist_ok=True)
    with path.open("wb") as f:
        plistlib.dump(plist, f)
    uid = subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip()
    import time
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{label}"], capture_output=True)
    # bootout is asynchronous; a bootstrap right after it can fail with EIO. Retry briefly.
    for attempt in range(6):
        time.sleep(1)
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(path)], capture_output=True, text=True)
        if r.returncode == 0:
            break
    else:
        print("launchctl bootstrap failed:", r.stderr.strip(), file=sys.stderr); sys.exit(1)
    print(f"Installed and started: {path}\nLogs: {LOG_DIR}/launchd.*.log")


SYSTEMD_UNIT = Path.home() / ".config" / "systemd" / "user" / "divan.service"


def _systemd_unit(config_dir: Path | None = None, home: Path | None = None) -> Path:
    root = home if home is not None else Path.home()
    suffix = service_suffix(config_dir, root) if config_dir is not None else ""
    name = f"divan-{suffix}.service" if suffix else "divan.service"
    return root / ".config" / "systemd" / "user" / name


def _install_systemd() -> None:
    import os, subprocess
    exe = Path(sys.argv[0]).resolve()
    from .config import make_home
    unit = _systemd_unit(CONFIG_DIR, Path.home())
    unit.parent.mkdir(parents=True, exist_ok=True)
    make_home()
    LOG_DIR.mkdir(exist_ok=True)
    port_line = f"Environment=DIVAN_PORT={os.environ['DIVAN_PORT']}\n" if os.environ.get("DIVAN_PORT") else ""
    unit.write_text(f"""[Unit]
Description=divan daemon
After=network-online.target

[Service]
ExecStart={exe} serve
Environment=DIVAN_HOME={CONFIG_DIR}
{port_line}Restart=always
RestartSec=3

[Install]
WantedBy=default.target
""")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    r = subprocess.run(["systemctl", "--user", "enable", "--now", unit.name],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("systemctl failed:", r.stderr.strip(), file=sys.stderr)
        sys.exit(1)
    subprocess.run(["loginctl", "enable-linger", os.environ.get("USER", "")], capture_output=True)
    print(f"Installed and started: {unit}")


def _uninstall_systemd() -> None:
    import subprocess
    unit = _systemd_unit(CONFIG_DIR, Path.home())
    subprocess.run(["systemctl", "--user", "disable", "--now", unit.name], capture_output=True)
    if unit.exists():
        unit.unlink()
    print("Removed.")


def cmd_uninstall(args: argparse.Namespace) -> None:
    if sys.platform == "linux":
        return _uninstall_systemd()
    if sys.platform == "win32":
        return _win_uninstall(CONFIG_DIR)
    import getpass, subprocess
    uid = subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip()
    removed = _uninstall_launchd(Path.home(), uid, getpass.getuser(), subprocess.run,
                                 config_dir=CONFIG_DIR)
    print(f"Removed: {', '.join(removed)}" if removed else "Nothing installed.")


def cmd_status(args: argparse.Namespace) -> None:
    cfg = Config.load()
    print(f"host={cfg.host_name} port={cfg.port} bind={cfg.resolve_bind()} devices={len(cfg.devices)}")
    print(f"roots={cfg.allowed_roots}")


LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_BACKUPS = 5


def setup_logging(log_dir: Path, stderr=None) -> list[logging.Handler]:
    """daemon.log, rotated at 10 MB with five old files kept. The same lines go
    to stderr only when it is a terminal: under launchd stderr is
    launchd.err.log, which used to receive every line a second time and never
    rotated."""
    from logging.handlers import RotatingFileHandler
    from .config import make_home
    stderr = sys.stderr if stderr is None else stderr
    # Usually the first thing any command makes: the data home around the
    # logs is made private first, not by the logs folder's `parents=True`.
    make_home(log_dir.parent)
    log_dir.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [RotatingFileHandler(
        log_dir / "daemon.log", maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")]
    try:
        tty = stderr.isatty()
    except Exception:
        tty = False
    if tty:
        handlers.append(logging.StreamHandler(stderr))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        handlers=handlers, force=True)
    return handlers


def main() -> None:
    if sys.argv[1:2] == ["talk-engine"]:
        # A process of its own, logging to its own stderr: never into the
        # daemon's rotating log, which another process owns.
        from .talk.engine import main as engine_main
        sys.argv = [sys.argv[0] + " talk-engine", *sys.argv[2:]]
        engine_main()
        return
    p = argparse.ArgumentParser(prog="divan")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve"); s.add_argument("--bind", nargs="*"); s.add_argument("--port", type=int)
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("pair"); s.add_argument("--name", default="iPhone")
    s.add_argument("--link", action="store_true",
                   help="pair through the link door: a one-time code, no tailnet needed")
    s.set_defaults(fn=cmd_pair)
    s = sub.add_parser("web", help="open the desktop panel in a browser")
    s.add_argument("--name", default="Panel"); s.add_argument("--no-open", action="store_true")
    s.add_argument("--at", metavar="HOSTNAME",
                   help="a tunnel's hostname: print a link for a browser elsewhere (docs/TUNNEL.md)")
    s.set_defaults(fn=cmd_web)
    s = sub.add_parser("preview", help="a link to a dev server on this computer's loopback (docs/PREVIEW.md)")
    s.add_argument("port", type=int)
    s.add_argument("--at", metavar="HOSTNAME",
                   help="through the tunnel: an https link on preview_host, for a browser elsewhere (docs/PREVIEW.md)")
    s.add_argument("--name", default="Preview", help="the device the link belongs to (default: Preview)")
    s.add_argument("--keep-prefix", action="store_true",
                   help="ask the dev server for /preview/PORT/<path> unchanged: one started with that base path")
    s.set_defaults(fn=cmd_preview)
    _project_parser(sub)
    s = sub.add_parser("demo-seed", help="put a sample product, cards and chat on a demo machine")
    s.set_defaults(fn=cmd_demo_seed)
    s = sub.add_parser("peer", help="the other computers this one shows in the panel")
    s.add_argument("what", choices=["add", "list", "remove"])
    s.add_argument("target", nargs="?", default="",
                   help="remove: the peer id. add: - (or nothing) reads the link `divan pair` or "
                        "`divan pair --link` printed from stdin, or asks for it at a terminal")
    s.add_argument("--owner", help="whose credential it is (a name in `people`); default the first")
    s.add_argument("--replace", metavar="ID", help="add: the row this is another way to reach, which keeps its id")
    s.set_defaults(fn=cmd_peer)
    s = sub.add_parser("ticket", help="hand a ticket to the paired computer [executor] peer names")
    s.add_argument("what", choices=["forward"])
    s.add_argument("--json", required=True, metavar="FILE", help="the spec `ustabasi add --json` takes; - for stdin")
    s.set_defaults(fn=cmd_ticket)
    s = sub.add_parser("devices"); s.set_defaults(fn=cmd_devices)
    s = sub.add_parser("revoke"); s.add_argument("device_id"); s.set_defaults(fn=cmd_revoke)
    s = sub.add_parser("plane-login", help="sign a person in to Plane once, for the Board")
    s.add_argument("person"); s.add_argument("email"); s.set_defaults(fn=cmd_plane_login)
    s = sub.add_parser("unlock", help="lift a tunnel lock on an address, without a restart")
    s.add_argument("addr"); s.set_defaults(fn=cmd_unlock)
    s = sub.add_parser("status"); s.set_defaults(fn=cmd_status)
    s = sub.add_parser("routine", help="an agent's own schedule: add, edit, list, pause, resume, rm, run")
    rt = s.add_subparsers(dest="what", required=True)
    for name in ("add", "list", "pause", "resume", "rm", "run", "edit"):
        q = rt.add_parser(name)
        q.add_argument("--agent", help="the agent, when not run from its chat")
        q.add_argument("--chat", help="the chat, when DIVAN_CHAT_ID is not set")
        if name in ("pause", "resume", "rm", "run", "edit"):
            q.add_argument("id")
        if name in ("add", "edit"):
            q.add_argument("--title", required=name == "add")
            q.add_argument("--schedule", required=name == "add",
                           help="every 30m | daily 08:00 | weekdays 09:00 | mon,thu 09:30 | at 2026-12-01 09:00 | cron")
            q.add_argument("--kind", choices=["check", "task"], default="check" if name == "add" else None)
            q.add_argument("--model")
            q.add_argument("--gate", help="shell command run before the model; empty or unchanged stdout skips the run (\"\" clears)")
            q.add_argument("--max-minutes", type=int,
                           help="how long one run may take before it is stopped (0 clears: the default applies)")
            q.add_argument("prompt", nargs="*", help="the instructions; '-' or nothing reads stdin")
        if name == "list":
            q.add_argument("--runs", action="store_true", help="the newest runs too")
    s.set_defaults(fn=cmd_routine)
    s = sub.add_parser("chat", help="write to another agent's chat, marked as a note from this one")
    ch = s.add_subparsers(dest="what", required=True)
    q = ch.add_parser("send")
    q.add_argument("--to", required=True, help="the id of the chat to write to")
    q.add_argument("--from-chat", help="the sending chat, when DIVAN_CHAT_ID is not set")
    q.add_argument("text", nargs="*", help="the message; '-' or nothing reads stdin")
    s.set_defaults(fn=cmd_chat)
    s = sub.add_parser("resident", help="an agent's proactivity, quiet hours, pause, model and effort")
    rs = s.add_subparsers(dest="what", required=True)
    for name in ("set", "show"):
        q = rs.add_parser(name)
        q.add_argument("--agent")
        q.add_argument("--chat")
        if name == "set":
            q.add_argument("--proactivity", choices=["off", "low", "normal", "high"])
            q.add_argument("--quiet", help="22:00-08:00, or off")
            q.add_argument("--pause", action="store_true")
            q.add_argument("--unpause", action="store_true")
            q.add_argument("--model", help="the model its routines run on; \"\" for the default")
            q.add_argument("--effort", help="its effort; \"\" for the default")
    s.set_defaults(fn=cmd_resident)
    s = sub.add_parser("secret", help="keep a key from stdin in the keychain, to share in a chat")
    s.add_argument("what", choices=["put"])
    s.add_argument("name", help="a-z, 0-9 and '-': the item becomes rac-secret-<name>")
    s.add_argument("--label", default="", help="what the chip in the chat says, e.g. 'OpenAI key'")
    s.set_defaults(fn=cmd_secret)
    s = sub.add_parser("vault", help="the person's passwords: list the items, or print one item's password")
    s.add_argument("what", choices=["list", "get"])
    s.add_argument("name", nargs="?", default="", help="for get: the item's name or id")
    s.add_argument("--notes", action="store_true", help="for get: print the item's notes instead")
    s.set_defaults(fn=cmd_vault)
    s = sub.add_parser("captcha", help="hand a captcha in a browser to the phone and wait until it is solved")
    s.add_argument("--port", type=int, help="the browser's DevTools port (default: every one found)")
    s.add_argument("--url", help="only a tab whose address contains this")
    s.add_argument("--selector", help="a CSS selector for a captcha no built-in rule knows")
    s.add_argument("--whole", action="store_true", help="show the whole tab instead of a box")
    s.add_argument("--timeout", type=float, default=600, help="seconds to wait (default 600)")
    s.set_defaults(fn=cmd_captcha)
    s = sub.add_parser("handover", help="hand a captcha, a site sign-in or a 2FA code in a browser to the "
                                        "person's phone and wait; prints only how it ended")
    s.add_argument("--reason", choices=["captcha", "login", "code"], default="captcha",
                   help="captcha: the box alone; login: the sign-in page, the person types their own "
                        "password; code: a page asking for a one-time code")
    s.add_argument("--url-match", dest="url", help="only a tab whose address contains this")
    s.add_argument("--port", type=int, help="the browser's DevTools port (default: every one found)")
    s.add_argument("--selector", help="a CSS selector for the part of the page to show")
    s.add_argument("--until", help="when it is over: url:SUBSTRING, selector:CSS or gone (default: the "
                                   "captcha box goes; for login and code, the page leaves its address). "
                                   "A url: match the opening address already has does not count")
    s.add_argument("--timeout", type=float, default=600, help="seconds to wait (default 600)")
    s.set_defaults(fn=cmd_handover)
    # Parsed by talk.engine.main itself (see above); listed here for --help.
    sub.add_parser("talk-engine", help="the call's models as one process for the whole computer: every daemon "
                                       "whose config names its socket uses it (docs/TALK.md)")
    s = sub.add_parser("install", help="start automatically at login"); s.set_defaults(fn=cmd_install)
    s = sub.add_parser("uninstall"); s.set_defaults(fn=cmd_uninstall)
    args = p.parse_args()
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass
    private_home()
    setup_logging(LOG_DIR)
    args.fn(args)


if __name__ == "__main__":
    main()
