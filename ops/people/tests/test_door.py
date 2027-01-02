#!/usr/bin/env python3
"""door.py against two stand-in daemons and a stand-in for Access's keys.

Run with the daemon's Python and PYTHONPATH naming the daemon folder (the
divan package); temp folders only, no network."""
import asyncio, base64, contextlib, hashlib, hmac, io, json, os, sys, tempfile, time
from pathlib import Path
try:
    import httpx  # noqa: F401
except ModuleNotFoundError:
    # A bare python3 lacks the daemon's packages: rerun under the daemon's own venv,
    # found next to the PYTHONPATH entry that holds the divan package.
    for entry in os.environ.get("PYTHONPATH", "").split(os.pathsep):
        py = Path(entry or ".") / ".venv" / "bin" / "python3"
        if entry and py.exists() and Path(sys.executable).resolve() != py.resolve():
            os.execv(str(py), [str(py), *sys.argv])
    raise
TMP = Path(tempfile.mkdtemp(prefix="door-")); os.environ["DIVAN_HOME"] = str(TMP / "home")
import httpx, jwt, uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import door
from divan import link as linkmod
from divan.config import Config
from divan.security import TunnelAccess

bad = 0
def check(ok, label, detail=""):
    global bad; bad += not ok
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok else f"  -- {detail}"))

key, other = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())) | {"kid": "k1"}
async def keys(url): return {"keys": [jwk]}
def token(mail, k=key, aud="aud1", exp=600, kid="k1", **extra):
    c = {"iss": "https://team.cloudflareaccess.com", "aud": aud, "exp": time.time() + exp} | extra
    return jwt.encode(c | ({"email": mail} if mail else {}), k, "RS256", headers={"kid": kid})

# Forgeries that need no key: a token that says it is unsigned, and one signed
# with HMAC using the public key as the secret (the old algorithm-confusion trick).
def b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def forged(alg, secret=b""):
    claims = {"iss": "https://team.cloudflareaccess.com", "aud": "aud1", "exp": time.time() + 600, "email": "a@x.com"}
    head = b64(json.dumps({"alg": alg, "kid": "k1", "typ": "JWT"}).encode()) + "." + b64(json.dumps(claims).encode())
    return head + "." + (b64(hmac.new(secret, head.encode(), hashlib.sha256).digest()) if secret else "")
PUBLIC_PEM = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)

def daemon(name):
    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                m = await receive(); await send({"type": m["type"] + ".complete"})
                if m["type"].endswith("shutdown"): return
        h = {n.decode(): v.decode() for n, v in scope["headers"]}
        if scope["type"] == "websocket":
            await receive()
            if "refuse" in scope["path"]: return await send({"type": "websocket.close", "code": 1008})
            await send({"type": "websocket.accept"})
            if "kick" in scope["path"]: return await send({"type": "websocket.close", "code": 4401})
            while True:
                m = await receive()
                if m["type"] == "websocket.disconnect": return
                await send({"type": "websocket.send", "text": f"{name}:{m.get('text')}:{h.get('origin')}:{scope['query_string'].decode()}"})
        n = 0
        while True:
            m = await receive(); n += len(m.get("body") or b"")
            if not m.get("more_body"): break
        if scope["path"] == "/hang":
            await asyncio.sleep(10)
        out = json.dumps({"who": name, "path": scope["raw_path"].decode(), "q": scope["query_string"].decode(), "n": n,
                          "ip": h.get("cf-connecting-ip"), "host": h.get("host"), "auth": h.get("authorization"), "m": scope["method"]}).encode()
        await send({"type": "http.response.start", "status": 206, "headers": [
            (b"content-type", b"application/json"), (b"set-cookie", b"a=1"), (b"set-cookie", b"b=2"),
            (b"cache-control", b"public, max-age=31536000"), (b"cdn-cache-control", b"public"),
            (b"expires", b"Wed, 01 Jan 2099 00:00:00 GMT"), (b"surrogate-control", b"max-age=3600")]})
        await send({"type": "http.response.body", "body": out})
    return app

async def serve(app):
    s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", proxy_headers=False))
    t = asyncio.create_task(s.serve())
    while not s.started: await asyncio.sleep(.02)
    return s, t, s.servers[0].sockets[0].getsockname()[1]

async def main():
    a, b = await serve(daemon("a")), await serve(daemon("b"))
    conf = TMP / "doors.json"
    def write(people): conf.write_text(json.dumps({"team": "team", "aud": "aud1", "people": people,
                                                   "doors": {"second.test": {"team": "second", "aud": "aud9", "people": {"a@x.com": b[2]}}}}))
    write({"A@x.com": a[2], "b@x.com": b[2]})
    front_app = door.Door(conf, TunnelAccess(fetch=keys))
    front = await serve(front_app)
    base, wsb = f"http://127.0.0.1:{front[2]}", f"ws://127.0.0.1:{front[2]}"
    H = lambda t: {"CF-Connecting-IP": "203.0.113.5", "Cf-Access-Jwt-Assertion": t}
    async with httpx.AsyncClient() as c:
        async def who(t, **kw): return await c.get(base + "/x%2Fy/z?q=1%20", headers=H(t) | kw)
        r1, r2 = await who(token("a@x.com"), Authorization="Bearer d"), await who(token("B@x.com"))
        j = r1.json()
        check((j["who"], r2.json()["who"]) == ("a", "b"), "each mail reaches its own daemon, over one connection", (r1.text, r2.text))
        check((j["path"], j["q"], j["ip"], j["auth"], r1.status_code) == ("/x%2Fy/z", "q=1%20", "203.0.113.5", "Bearer d", 206) and r1.headers.get_list("set-cookie") == ["a=1", "b=2"]
              and j["host"] == f"127.0.0.1:{front[2]}", "the request and the answer pass unchanged", r1.text)
        check(r1.headers.get("cache-control") == "private, no-store"
              and not any(k in r1.headers for k in ("expires", "cdn-cache-control", "surrogate-control")),
              "responses on the shared hostname are marked private, no-store and drop upstream cache headers",
              dict(r1.headers))
        async def gen():
            for _ in range(50): yield b"x" * 65536
        r = await c.post(base + "/upload", headers=H(token("a@x.com")), content=gen())
        check(r.json()["n"] == 50 * 65536, "an upload streams through", r.text)
        second = lambda t: H(t) | {"Host": "second.test"}
        r = await c.get(base + "/", headers=second(token("a@x.com", aud="aud9", iss="https://second.cloudflareaccess.com")))
        check(r.json()["who"] == "b", "another door sends the same mail where that door says", r.text)
        for label, t in {"the default door's token": token("a@x.com"),
                         "a mail that door does not list": token("b@x.com", aud="aud9", iss="https://second.cloudflareaccess.com")}.items():
            check((await c.get(base + "/", headers=second(t))).status_code == 403, f"refused on another door: {label}")
        cookie = await c.get(base + "/", headers={"CF-Connecting-IP": "203.0.113.5", "Cookie": f"CF_Authorization={token('b@x.com')}"})
        check(cookie.json()["who"] == "b", "the browser's cookie counts as the header does", cookie.text)
        cases = {"no token": {"CF-Connecting-IP": "203.0.113.5"}, "not through the tunnel": {"Cf-Access-Jwt-Assertion": token("a@x.com")},
                 "a mail not listed": H(token("c@x.com")), "no mail": H(token(None)), "another key": H(token("a@x.com", other)),
                 "another application": H(token("a@x.com", aud="aud2")), "expired": H(token("a@x.com", exp=-600)),
                 "unsigned (alg none)": H(forged("none")), "HMAC with the public key": H(forged("HS256", PUBLIC_PEM)),
                 "another team's issuer": H(token("a@x.com", iss="https://evil.cloudflareaccess.com")),
                 "not valid yet": H(token("a@x.com", nbf=time.time() + 600)), "a key Access does not list": H(token("a@x.com", other, kid="k2")),
                 "a forged cookie": {"CF-Connecting-IP": "203.0.113.5", "Cookie": f"CF_Authorization={forged('none')}"}}
        for label, h in cases.items():
            r = await c.get(base + "/", headers=h)
            check(r.status_code == 403, f"refused: {label}", r.text)
            try:
                async with connect(wsb + "/ws", additional_headers=h): ok = False
            except InvalidStatus as e: ok = e.response.status_code == 403
            check(ok, f"refused on the socket: {label}")
        async with connect(wsb + "/ws?token=t", additional_headers=H(token("b@x.com")), origin="https://divan.example.com") as ws:
            await ws.send("hi"); got = await ws.recv()
        check(got == "b:hi:https://divan.example.com:token=t", "a socket reaches its own daemon", got)
        async with connect(wsb + "/kick", additional_headers=H(token("a@x.com"))) as ws:
            await ws.wait_closed()
        check(ws.close_code == 4401, "the daemon's close code reaches the panel", ws.close_code)
        try:
            async with connect(wsb + "/refuse", additional_headers=H(token("a@x.com"))): ok = False
        except InvalidStatus: ok = True
        check(ok, "a socket the daemon refuses is refused")

        # Somebody whose Divan is on another computer: that computer's real link
        # door in front of the stand-in, paired as the operator pairs it.
        cfg = Config.load()
        over = linkmod.Door(cfg, linkmod.Identity.load(), ("127.0.0.1", b[2]))
        await over.start("127.0.0.1", 0)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            await door.pair(linkmod.pair_link(over.identity.fp, linkmod.mint_code("door"), [f"127.0.0.1:{over.ports[0]}"], "far"))
        check(set(json.loads(said.getvalue())) == {"fp", "addrs", "relay", "tunnel"}, "pairing prints the way there, and no token", said.getvalue())
        await asyncio.sleep(1.1); write({"a@x.com": a[2], "c@x.com": json.loads(said.getvalue())})
        page = {"Sec-Fetch-Dest": "document"}
        rs = await asyncio.gather(*(who(token("c@x.com")) for _ in range(12)), who(token("a@x.com"), **page))
        check([r.json()["who"] for r in rs] == ["b"] * 12 + ["a"] and rs[0].json()["ip"] == "203.0.113.5",
              "somebody on another computer reaches it, and the others their own", [r.text for r in rs])
        async with connect(wsb + "/ws?token=t", additional_headers=H(token("c@x.com")), origin="https://divan.example.com") as ws:
            await ws.send("hi"); got = await ws.recv()
        check(got == "b:hi:https://divan.example.com:token=t", "and so does their socket", got)
        r = await who(token("c@x.com"), **page)
        mark = next((v for v in r.headers.get_list("set-cookie") if v.startswith("divan_far=")), "")
        check(r.headers.get("clear-site-data") == '"storage"' and mark, "what the browser kept from another Divan goes on their first page", dict(r.headers))
        again = await who(token("c@x.com"), Cookie="x=1; " + mark.split(";")[0], **page)
        check("clear-site-data" not in again.headers and "clear-site-data" not in rs[0].headers and "clear-site-data" not in rs[-1].headers,
              "once, on a page, and never for somebody on this computer")
        near = f"http://127.0.0.1:{next(iter(front_app.far.values())).port}/"
        check([(await c.get(near, headers=h)).status_code for h in ({"Authorization": "Bearer d"}, H(token("c@x.com")), {"Divan-Door": "guess"})] == [403] * 3,
              "the port to it here is the door's alone")
        write({"a@x.com": a[2], "c@x.com": {"fp": "cut off"}}); os.utime(conf, (3, 3))
        check(((await who(token("a@x.com"))).status_code, (await who(token("c@x.com"))).status_code) == (206, 403),
              "a way there that cannot be read shuts out its person and nobody else")
        await over.close()

        await asyncio.sleep(1.1); write({"b@x.com": b[2]})
        check((await who(token("a@x.com"))).status_code == 403, "somebody taken out is out at once")
        write({"b@x.com": 1}); os.utime(conf, (1, 1))
        check((await who(token("b@x.com"))).status_code == 502, "a daemon that is down is said so")
        conf.write_text("{"); os.utime(conf, (2, 2))
        check((await who(token("b@x.com"))).status_code == 403, "a broken file lets nobody in")

        # Separate per-person far connection pools, disconnect cancellation, and code-update exit.
        fake_repo = TMP / "checkout"
        (fake_repo / ".git/refs/heads").mkdir(parents=True)
        (fake_repo / ".git/HEAD").write_text("ref: refs/heads/main\n")
        (fake_repo / ".git/refs/heads/main").write_text("1" * 40 + "\n")
        code_changed = asyncio.Event()
        conf2 = TMP / "doors2.json"
        from divan import config as config_mod
        orig_cfg_dir = config_mod.CONFIG_DIR
        config_mod.CONFIG_DIR = TMP / "home-c"; id_c = linkmod.Identity.load()
        config_mod.CONFIG_DIR = TMP / "home-d"; id_d = linkmod.Identity.load()
        config_mod.CONFIG_DIR = orig_cfg_dir
        over_c = linkmod.Door(cfg, id_c, ("127.0.0.1", a[2]))
        over_d = linkmod.Door(cfg, id_d, ("127.0.0.1", b[2]))
        await over_c.start("127.0.0.1", 0)
        await over_d.start("127.0.0.1", 0)
        routes = {}
        for mail, ov in (("c@x.com", over_c), ("d@x.com", over_d)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                await door.pair(linkmod.pair_link(ov.identity.fp, linkmod.mint_code("door"),
                                                  [f"127.0.0.1:{ov.ports[0]}"], mail))
            routes[mail] = json.loads(buf.getvalue())
        conf2.write_text(json.dumps({"team": "team", "aud": "aud1", "people": routes}))
        app2 = door.Door(conf2, TunnelAccess(fetch=keys), far_max_connections=2, far_read_timeout=1.5,
                         far_pool_timeout=0.25, checkout=fake_repo, on_code_change=code_changed.set,
                         code_check_interval=0.05)
        front2 = await serve(app2)
        base2 = f"http://127.0.0.1:{front2[2]}"
        held = [asyncio.create_task(c.get(base2 + "/hang", headers=H(token("c@x.com")), timeout=5.0))
                for _ in range(2)]
        await asyncio.sleep(0.12)
        other_ok = await c.get(base2 + "/ok", headers=H(token("d@x.com")), timeout=2.0)
        third_c = await c.get(base2 + "/ok", headers=H(token("c@x.com")), timeout=2.0)
        check(other_ok.status_code == 206 and other_ok.json()["who"] == "b" and third_c.status_code == 502,
              "each far Divan has its own capped pool with a pool timeout, leaving other far people unblocked",
              (other_ok.status_code, third_c.status_code))
        for h_task in held:
            h_task.cancel()
        await asyncio.gather(*held, return_exceptions=True)

        # Direct ASGI disconnect cancels a waiting upstream request without a body.
        disc_ev = asyncio.Event()
        sent_frames = []
        reqs_seen = [False]
        async def fake_recv():
            if not reqs_seen[0]:
                reqs_seen[0] = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await disc_ev.wait()
            return {"type": "http.disconnect"}
        async def fake_send(msg):
            sent_frames.append(msg)
        scope_hang = {
            "type": "http", "method": "GET", "path": "/hang", "raw_path": b"/hang", "query_string": b"",
            "headers": [(b"cf-connecting-ip", b"203.0.113.5"),
                        (b"cf-access-jwt-assertion", token("c@x.com").encode())],
        }
        req_task = asyncio.create_task(app2(scope_hang, fake_recv, fake_send))
        await asyncio.sleep(0.1)
        disc_ev.set()
        await asyncio.wait_for(req_task, timeout=1.0)
        check(not sent_frames, "client disconnect cancels an in-flight upstream request promptly", sent_frames)

        (fake_repo / ".git/refs/heads/main").write_text("2" * 40 + "\n")
        await asyncio.wait_for(code_changed.wait(), timeout=1.0)
        check(code_changed.is_set(), "updating the checkout's HEAD notifies the door to exit for restart")

        front2[0].should_exit = True
        await front2[1]
        await over_c.close()
        await over_d.close()
    for s, t, _ in (front, a, b): s.should_exit = True
    await asyncio.gather(*(t for _, t, _ in (front, a, b)))

asyncio.run(main())
import shutil; shutil.rmtree(TMP)
print("failed" if bad else "all good"); sys.exit(bool(bad))
