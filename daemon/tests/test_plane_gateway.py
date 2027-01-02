"""The Plane gateway: what it lets through, and what it changes on the way."""
import asyncio

from divan import plane_gateway as gw


KEY = b"k" * 32


def test_a_pass_holds_until_it_expires_and_only_with_its_key():
    p = gw.mint(KEY, now=1000)
    assert gw.valid(KEY, p, now=1001)
    assert not gw.valid(KEY, p, now=1000 + gw.PASS_TTL_S + 1)
    assert not gw.valid(b"x" * 32, p, now=1001)
    exp, who, dev, sig = p.split(".")
    assert not gw.valid(KEY, f"{int(exp) + 999}.{who}.{dev}.{sig}", now=1001)
    assert not gw.valid(KEY, "", now=1)
    assert not gw.valid(KEY, "garbage", now=1)


def test_the_cookie_domain_is_what_the_panel_and_the_gateway_share():
    assert gw.shared_domain("divan.yakupkeskin.dev", "plane.yakupkeskin.dev") == "yakupkeskin.dev"
    assert gw.shared_domain("divan.a.dev", "plane.b.dev") == ""
    assert gw.shared_domain("100.1.2.3", "100.1.2.3") == ""
    assert gw.shared_domain("a.dev", "b.dev") == ""


def test_the_key_is_kept_between_restarts(tmp_path):
    k = gw.load_key(tmp_path / "plane-gate.key")
    assert gw.load_key(tmp_path / "plane-gate.key") == k
    assert oct((tmp_path / "plane-gate.key").stat().st_mode & 0o777) == "0o600"


def g():
    return gw.PlaneGateway("http://thinkpad:8090/", KEY, ["http://100.1.2.3:8790", "https://*.example.dev"])


def test_plane_may_be_framed_by_the_panel_and_its_redirects_come_back_here():
    out = dict(g()._response_headers([
        ("X-Frame-Options", "DENY"),
        ("Location", "http://thinkpad:8090/?error_code=1"),
        ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'"),
        ("Transfer-Encoding", "chunked"),
    ], "https://plane.example.dev"))
    assert b"x-frame-options" not in out and b"transfer-encoding" not in out
    assert out[b"location"] == b"https://plane.example.dev/?error_code=1"
    csp = [v for k, v in g()._response_headers([], "x") if k == b"content-security-policy"]
    assert csp == [b"frame-ancestors 'self' http://100.1.2.3:8790 https://*.example.dev"]


def test_plane_sees_its_own_origin_and_never_the_pass():
    h = {"origin": "https://plane.example.dev", "referer": "https://plane.example.dev/skola/?a=1",
         "cookie": f"session-id=s; {gw.PASS_COOKIE}=x; csrftoken=t", "cf-connecting-ip": "1.2.3.4",
         "host": "plane.example.dev", "accept-encoding": "gzip"}
    up = dict(g()._upstream_headers(h, gw._HOP))
    assert up["origin"] == "http://thinkpad:8090"
    assert up["referer"] == "http://thinkpad:8090/skola/?a=1"
    assert up["cookie"] == "session-id=s; csrftoken=t"
    assert "cf-connecting-ip" not in up and "host" not in up


def call(app, headers, path="/", peer="127.0.0.1"):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "method": "GET", "path": path, "headers": headers, "query_string": b"",
             "client": (peer, 50000) if peer else None}
    asyncio.run(app(scope, receive, send))
    return sent[0]["status"]


def ws_call(app, headers, peer):
    sent = []

    async def receive():
        return {"type": "websocket.connect"}

    async def send(m):
        sent.append(m)

    scope = {"type": "websocket", "path": "/", "headers": headers, "query_string": b"",
             "client": (peer, 50000) if peer else None}
    asyncio.run(app(scope, receive, send))
    return sent[0]


def test_the_tunnel_header_is_believed_only_from_this_machine(caplog):
    good = [(b"cf-connecting-ip", b"1.2.3.4"), (b"cookie", f"{gw.PASS_COOKIE}={gw.mint(KEY)}".encode())]
    gate = g()
    for peer in ("100.101.102.103", "192.168.178.20", None, "testclient"):
        assert call(gate, good, peer=peer) == 403
        assert call(gate, good, peer=peer) == 403
        assert ws_call(gate, good, peer) == {"type": "websocket.close", "code": 1008}
    said = [r.getMessage() for r in caplog.records if "CF-Connecting-IP" in r.getMessage()]
    assert len(said) == 4  # once per peer, however often it asks
    # Without the header, the tailnet is held to its pass as before.
    assert call(gate, [], peer="100.101.102.103") == 401
    for peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        assert call(gate, [(b"cf-connecting-ip", b"1.2.3.4")], peer=peer) == 401
    tunnelled = {"cf-connecting-ip": "1.2.3.4", "host": "plane.example.dev"}
    assert gate._origin({"client": ("127.0.0.1", 1), "scheme": "http"}, tunnelled) == "https://plane.example.dev"
    assert gate._origin({"client": ("100.1.2.3", 1), "scheme": "http"}, tunnelled) == "http://plane.example.dev"


def test_nothing_is_served_without_a_pass_on_any_door():
    assert call(g(), [(b"cf-connecting-ip", b"1.2.3.4")]) == 401
    assert call(g(), [(b"cf-connecting-ip", b"1.2.3.4"), (b"cookie", f"{gw.PASS_COOKIE}=bad".encode())]) == 401
    assert call(g(), []) == 401  # the tailnet too


def test_a_pass_says_whose_it_is():
    assert gw.holder(KEY, gw.mint(KEY, "Bedirhan", now=1000), now=1001) == "Bedirhan"
    assert gw.holder(KEY, gw.mint(KEY, "Zo\u00eb \u00c5sa", now=1000), now=1001) == "Zo\u00eb \u00c5sa"  # carried whole
    assert gw.holder(KEY, gw.mint(KEY, None, now=1000), now=1001) == ""
    exp, who, dev, sig = gw.mint(KEY, "Bedirhan", now=1000).split(".")
    other = "Yakup".encode().hex()
    assert gw.holder(KEY, f"{exp}.{other}.{dev}.{sig}", now=1001) is None  # nobody becomes somebody else


def sessions(**by_person):
    return gw.PlaneGateway("http://thinkpad:8090", KEY, [], session_for=lambda p: by_person.get(p))


def h(**kw):
    return {k.replace("_", "-"): v for k, v in kw.items()}


def test_each_person_is_signed_in_as_themselves_and_nobody_else():
    gate = sessions(Yakup="s-yakup")
    yakup = h(cookie=f"{gw.PASS_COOKIE}={gw.mint(KEY, 'Yakup')}")
    bedirhan = h(cookie=f"{gw.PASS_COOKIE}={gw.mint(KEY, 'Bedirhan')}")
    assert asyncio.run(gate._signed_in(yakup)) == "s-yakup"
    assert asyncio.run(gate._signed_in(bedirhan)) is None  # no Plane session of his: Plane's own sign-in
    # A browser already signed in keeps its own session.
    own = h(cookie=f"session-id=mine; {gw.PASS_COOKIE}={gw.mint(KEY, 'Yakup')}")
    assert asyncio.run(gate._signed_in(own)) is None


def test_session_names_are_keychain_safe():
    from divan import secret_share
    names = ["Alex Smith", "Alex-Smith", "alex smith", "A" * 200, "\u00c1lex Smith"]
    assert len({gw.session_name(n) for n in names}) == len(names)
    for name in names:
        assert secret_share.service_for(gw.session_name(name))


def test_stored_sessions_do_not_share_colliding_legacy_names(monkeypatch):
    from divan import secret_share
    from divan.config import Config
    names = ["Alex Smith", "Alex-Smith"]
    monkeypatch.setattr(Config, "load", lambda: Config(people={n: [] for n in names}))
    store = {secret_share.service_for(gw._legacy_session_name(names[0])): "dummy-ambiguous"}
    monkeypatch.setattr(secret_share, "read", store.get)
    monkeypatch.setattr(secret_share, "put", lambda name, value: store.__setitem__(secret_share.service_for(name), value))
    assert [gw.stored_session(n) for n in names] == [None, None]
    for i, name in enumerate(names):
        secret_share.put(gw.session_name(name), f"dummy-session-{i}")
    assert [gw.stored_session(n) for n in names] == ["dummy-session-0", "dummy-session-1"]


def test_an_unambiguous_legacy_session_is_migrated(monkeypatch):
    from divan import secret_share
    from divan.config import Config
    monkeypatch.setattr(Config, "load", lambda: Config(people={"Alex Smith": []}))
    old = secret_share.service_for(gw._legacy_session_name("Alex Smith"))
    store = {old: "dummy-legacy"}
    monkeypatch.setattr(secret_share, "read", store.get)
    monkeypatch.setattr(secret_share, "put", lambda name, value: store.__setitem__(secret_share.service_for(name), value))
    assert gw.stored_session("Alex Smith") == "dummy-legacy"
    del store[old]
    assert gw.stored_session("Alex Smith") == "dummy-legacy"


def test_only_an_email_reaches_planes_shell():
    import pytest
    for bad in ["x", "a@b", "a'@b.co", 'a"@b.co', "a@b.co\nimport os"]:
        with pytest.raises(ValueError):
            gw.mint_session("true", bad)


# ── who does it: a new work item must carry the queue's or the person label ─

def test_only_a_create_is_guarded():
    assert gw.CREATE.match("/api/workspaces/skola/projects/p1/issues/").group(1) == "skola"
    assert gw.CREATE.match("/api/workspaces/skola/projects/p1/issues")
    assert not gw.CREATE.match("/api/workspaces/skola/projects/p1/issues/i1/")
    assert not gw.CREATE.match("/api/workspaces/skola/projects/p1/issues/bulk-delete/")


def guarded(names):
    gate = g()
    gate._label_cache["skola"] = (names, 10 ** 12)
    return gate


def test_a_create_without_who_is_refused_and_with_it_goes_through():
    import json as j
    gate = guarded({"l-bot": gw.BOT, "l-hum": gw.HUMAN, "l-web": "web"})
    run = lambda ids: asyncio.run(gate._unowned("skola", j.dumps({"label_ids": ids}).encode(), {}))
    assert run([]) == gw.MUST_SAY_WHO
    assert run(["l-web"]) == gw.MUST_SAY_WHO
    assert run(["l-web", "l-bot"]) is None
    assert run(["l-hum"]) is None


def test_a_create_is_refused_before_it_reaches_plane():
    import json as j
    gate = guarded({"l-web": "web"})
    sent, asked = [], []

    async def receive():
        return {"type": "http.request", "body": j.dumps({"name": "x", "label_ids": ["l-web"]}).encode(),
                "more_body": False}

    async def send(m):
        sent.append(m)

    async def never(*a, **k):
        asked.append(a)
        raise AssertionError("reached Plane")

    gate.client.send = never
    pass_ = gw.mint(KEY, "Yakup")
    scope = {"type": "http", "method": "POST", "path": "/api/workspaces/skola/projects/p1/issues/",
             "headers": [(b"cookie", f"{gw.PASS_COOKIE}={pass_}".encode())], "query_string": b""}
    asyncio.run(gate(scope, receive, send))
    assert sent[0]["status"] == 400 and not asked
    assert gw.BOT in j.loads(sent[1]["body"])["error"]


def test_the_labels_are_the_ones_config_names():
    import json as j
    gate = gw.PlaneGateway("http://thinkpad:8090/", KEY, [], labels=("agents", "people"))
    gate._label_cache["skola"] = ({"l-a": "Agents", "l-b": gw.BOT}, 10 ** 12)
    run = lambda ids: asyncio.run(gate._unowned("skola", j.dumps({"label_ids": ids}).encode(), {}))
    assert run(["l-a"]) is None
    assert run(["l-b"]) == gw.must_say_who("agents", "people") and "people" in run(["l-b"])
    page = gw.with_lock("<head></head>", "agents", "people")
    assert '["agents", "people"]' in page and gw.BOT not in page


def test_the_page_lock_is_in_every_plane_page_before_plane_runs():
    page = gw.with_lock("<!DOCTYPE html><html><head><script src=/a.js></script></head></html>")
    assert page.index("data-divan-lock") < page.index("/a.js")
    assert "label_ids" in gw.LOCK_JS and gw.BOT in gw.LOCK_JS and gw.HUMAN in gw.LOCK_JS


def test_lock_js_folds_dotted_and_dotless_i_label_names():
    # audit: language-data — dotted and dotless I label folding in lock_js
    js = gw.lock_js("USTABA\u015eI", "\u0130nsan")
    assert '"insan"' in js and '"ustaba\\u015f\\u0131"' in js
    # audit: end-language-data
    assert 'dispatchEvent(new Event("error"))' in js
    assert 'dispatchEvent(new Event("loadend"))' in js


def test_a_plane_page_is_never_kept_by_the_browser():
    import httpx
    gate = g()
    page = b"<!doctype html><html><head></head><body></body></html>"

    async def plane(req):
        return httpx.Response(200, headers={"content-type": "text/html", "cache-control": "max-age=600"}, content=page)

    gate.client = httpx.AsyncClient(transport=httpx.MockTransport(plane))
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "method": "GET", "path": "/skola/projects/",
             "headers": [(b"cookie", f"{gw.PASS_COOKIE}={gw.mint(KEY, 'Yakup')}".encode())], "query_string": b""}
    asyncio.run(gate(scope, receive, send))
    hs = dict(sent[0]["headers"])
    assert sent[0]["status"] == 200 and hs[b"cache-control"] == b"no-cache"
    assert b"data-divan-lock" in sent[1]["body"]


def test_a_built_file_is_kept_for_a_year_and_nothing_else_is():
    import httpx
    gate = g()

    async def plane(req):
        if "if-none-match" in req.headers or "if-modified-since" in req.headers:
            return httpx.Response(304, headers={"etag": '"a"'}, stream=httpx.ByteStream(b""))
        if req.url.path.endswith(".html"):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html></html>")
        if req.url.path.endswith("cookie.js"):
            return httpx.Response(200, headers={"content-type": "text/javascript",
                                                "set-cookie": "x=1; Path=/"}, stream=httpx.ByteStream(b"1"))
        if req.url.path.endswith("gone.js"):
            return httpx.Response(404, headers={"content-type": "text/plain"}, stream=httpx.ByteStream(b"no"))
        return httpx.Response(200, headers={"content-type": "text/javascript", "cache-control": "no-store"},
                              stream=httpx.ByteStream(b"1"))

    gate.client = httpx.AsyncClient(transport=httpx.MockTransport(plane))

    def answer(path, *extra):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(m):
            sent.append(m)

        scope = {"type": "http", "method": "GET", "path": path, "query_string": b"",
                 "headers": [(b"cookie", f"{gw.PASS_COOKIE}={gw.mint(KEY, 'Yakup')}".encode()), *extra]}
        asyncio.run(gate(scope, receive, send))
        return sent[0]["status"], dict(sent[0]["headers"]).get(b"cache-control")

    for path in ("/dv-6caafb1d16/root-CzK3JmXp.js", "/assets/root-CzK3JmXp.js",
                 "/god-mode/assets/root-CzK3JmXp.js", "/spaces/assets/root-CzK3JmXp.js"):
        assert answer(path) == (200, gw.KEEP_ASSET), path
    # A copy the browser kept before is sent again whole, now kept for a year.
    for asked in ((b"if-none-match", b'"a"'), (b"if-modified-since", b"Sat, 05 Dec 2026 23:51:00 GMT")):
        assert answer("/assets/root-CzK3JmXp.js", asked) == (200, gw.KEEP_ASSET), asked
    # Uploads, pages, the API, a cookie, a miss, and a path that only looks
    # like a built file until Plane reads it are never kept.
    for path in ("/api/assets/v2/workspaces/x/a.png", "/assets/index.html", "/api/users/me/",
                 "/assets/cookie.js", "/assets/gone.js", "/dv-nothex/root.js", "/sw.js",
                 "/assets/../api/users/me/", "/assets/%2e%2e/api/x.js", "/assets/a/b.js"):
        assert answer(path)[1] != gw.KEEP_ASSET, path


def test_plane_is_dialled_where_via_says_and_asked_by_its_own_name():
    import httpx
    asked = []

    async def plane(req):
        asked.append((str(req.url), req.headers["host"], req.headers.get("origin")))
        return httpx.Response(302, headers={"location": "http://thinkpad:8090/x"}, stream=httpx.ByteStream(b""))

    gate = gw.PlaneGateway("http://thinkpad:8090", KEY, [], via="http://127.0.0.1:8897")
    gate.client = httpx.AsyncClient(transport=gw.Via(gate.via, httpx.MockTransport(plane)))
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "method": "GET", "path": "/y", "query_string": b"q=1",
             "headers": [(b"host", b"100.1.2.3:8791"), (b"origin", b"http://100.1.2.3:8791"),
                         (b"cookie", f"{gw.PASS_COOKIE}={gw.mint(KEY, 'Yakup')}".encode())]}
    asyncio.run(gate(scope, receive, send))
    assert asked == [("http://127.0.0.1:8897/y?q=1", "thinkpad:8090", "http://thinkpad:8090")]
    assert dict(sent[0]["headers"])[b"location"] == b"http://100.1.2.3:8791/x"
    assert gw.via_of({"via": "http://127.0.0.1:8897/"}) == "http://127.0.0.1:8897"
    for bad in ("ftp://x", "http://127.0.0.1:889x", "http://[::1", "http://127.0.0.1:88970", "https://x:1", "http://x", ""):
        assert gw.via_of({"via": bad}) == ""
    assert gw.via_of({}) == ""


def test_a_cookie_plane_sets_for_one_person_is_not_sent_for_the_next():
    import httpx
    gate = g()
    answer = httpx.Response(200, headers={"set-cookie": "session-id=yakup; Path=/"},
                            request=httpx.Request("GET", "http://thinkpad:8090/"))
    gate.client.cookies.extract_cookies(answer)
    assert "cookie" not in gate.client.build_request("GET", "http://thinkpad:8090/").headers


# ── the pass: bound to a device, kept to this host, used by its own pages ──

def _ask(gate, headers, path="/", query=b"", kind="http"):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False} if kind == "http" \
            else {"type": "websocket.connect"}

    async def send(m):
        sent.append(m)

    scope = {"type": kind, "method": "GET", "path": path, "query_string": query,
             "headers": headers, "client": ("100.1.2.4", 50000)}
    asyncio.run(gate(scope, receive, send))
    return sent


def test_a_pass_opens_nothing_once_its_device_is_revoked():
    paired = {"d-phone": "Yakup"}
    gate = gw.PlaneGateway("http://thinkpad:8090", KEY, [], holder_of=paired.get)
    pass_ = gw.mint(KEY, "Yakup", device="d-phone")
    assert gate._holder({"cookie": f"{gw.PASS_COOKIE}={pass_}"}) == "Yakup"
    del paired["d-phone"]               # `divan revoke d-phone`
    sent = _ask(gate, [(b"cookie", f"{gw.PASS_COOKIE}={pass_}".encode())])
    assert sent[0]["status"] == 401
    sent = _ask(gate, [(b"cookie", f"{gw.PASS_COOKIE}={pass_}".encode())], kind="websocket")
    assert sent[0] == {"type": "websocket.close", "code": 4401}


def test_a_request_from_another_page_of_the_same_site_is_refused():
    gate = g()
    host = (b"host", b"100.1.2.3:8791")
    # Another port of the same host: same site, so the pass would ride along.
    for origin in (b"http://100.1.2.3:9999", b"null", b"https://other.example.dev"):
        assert _ask(gate, [host, (b"origin", origin)])[0]["status"] == 403
        assert _ask(gate, [host, (b"origin", origin)], kind="websocket")[0] == \
            {"type": "websocket.close", "code": 1008}
    # Its own pages, and a navigation (no Origin), go on to the pass check.
    assert _ask(gate, [host, (b"origin", b"http://100.1.2.3:8791")])[0]["status"] == 401
    assert _ask(gate, [host])[0]["status"] == 401


def test_the_pass_is_a_cookie_of_the_gateways_own_host_and_the_session_stays_here():
    import httpx
    gate = gw.PlaneGateway("http://thinkpad:8090", KEY, [], holder_of={"d-phone": "Yakup"}.get,
                           session_for=lambda person: "s-yakup")
    host = (b"host", b"plane.example.dev")
    t = gw.ticket(KEY, "Yakup", "d-phone")
    sent = _ask(gate, [host], path="/skola/", query=f"divan=k1&{gw.TICKET_PARAM}={t}".encode())
    hs = dict(sent[0]["headers"])
    assert sent[0]["status"] == 303 and hs[b"location"] == b"/skola/?divan=k1"
    cookie = hs[b"set-cookie"].decode()
    assert cookie.startswith(f"{gw.PASS_COOKIE}=") and "HttpOnly" in cookie
    assert "domain" not in cookie.lower()   # this host only, not every name beside it
    pass_ = cookie.split(";")[0].split("=", 1)[1]
    assert gw.pass_of(KEY, pass_) == ("Yakup", "d-phone")
    # A ticket is not a pass, nor a pass a ticket, nor an old ticket anything.
    assert gw.pass_of(KEY, t) is None and gw.pass_of(KEY, pass_, kind="ticket") is None
    old = gw.ticket(KEY, "Yakup", "d-phone", now=1000)
    assert _ask(gate, [host], query=f"{gw.TICKET_PARAM}={old}".encode())[0]["status"] == 401

    # Signed in upstream as the person; Plane's renewal of that cookie does not
    # reach the browser.
    async def plane(req):
        assert "session-id=s-yakup" in req.headers["cookie"]
        return httpx.Response(200, headers=[("set-cookie", "session-id=s-yakup; Path=/; HttpOnly"),
                                            ("set-cookie", "csrftoken=c; Path=/")],
                              stream=httpx.ByteStream(b"{}"))

    gate.client = httpx.AsyncClient(transport=httpx.MockTransport(plane))
    sent = _ask(gate, [host, (b"cookie", f"{gw.PASS_COOKIE}={pass_}".encode())], path="/api/x")
    cookies = [v for k, v in sent[0]["headers"] if k == b"set-cookie"]
    assert sent[0]["status"] == 200 and cookies == [b"csrftoken=c; Path=/"]
    # A browser an earlier gateway handed the session to gives it back.
    sent = _ask(gate, [host, (b"cookie", f"session-id=s-yakup; {gw.PASS_COOKIE}={pass_}".encode())],
                path="/api/x")
    cookies = [v for k, v in sent[0]["headers"] if k == b"set-cookie"]
    assert cookies == [b"csrftoken=c; Path=/", b"session-id=; Max-Age=0; Path=/"]


def test_upstream_requests_stay_on_the_configured_plane_host():
    import httpx
    seen = []

    async def plane(req):
        seen.append((req.url.scheme, req.url.host, req.url.port, req.url.userinfo, req.url.raw_path))
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"))

    gate = g()
    gate.client = httpx.AsyncClient(transport=httpx.MockTransport(plane))
    pass_ = gw.mint(KEY, "Reader")
    for raw in (b"%2F@other.invalid/x", b"//other.invalid/x", b"/\\other.invalid/x"):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(m):
            sent.append(m)

        scope = {"type": "http", "method": "GET", "path": "/x", "raw_path": raw, "query_string": b"",
                 "headers": [(b"cookie", f"{gw.PASS_COOKIE}={pass_}".encode())],
                 "client": ("127.0.0.1", 50000)}
        asyncio.run(gate(scope, receive, send))
        assert sent[0]["status"] == 200
        assert seen[-1][:4] == ("http", "thinkpad", 8090, b"")


def test_board_passes_and_sockets_follow_live_tunnel_lists_lock_people_and_doors(tmp_path, monkeypatch):
    import time as _time
    import tomllib
    import httpx
    import tomli_w
    from starlette.requests import Request
    from divan import config, server as servermod
    from divan.config import Config
    from divan.security import ACCESS_EMAIL, SOCKET_PEER
    from divan.server import Server

    home = tmp_path / "home"
    home.mkdir()
    for mod in (config, servermod):
        monkeypatch.setattr(mod, "CONFIG_DIR", home, raising=False)
    monkeypatch.setattr(config, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", home / "logs")

    cfg = Config.load()
    local_dev, _ = cfg.add_device("desk-browser")
    tunnel_dev, tunnel_tok = cfg.add_device("remote-browser", tunnel=True)

    def write_cfg(**patch):
        raw = tomllib.loads(config.CONFIG_PATH.read_text())
        before = config.CONFIG_PATH.stat().st_mtime_ns
        config.CONFIG_PATH.write_text(tomli_w.dumps({**raw, **patch}))
        if config.CONFIG_PATH.stat().st_mtime_ns <= before:
            import os as _os
            _os.utime(config.CONFIG_PATH, ns=(before + 1, before + 1))

    write_cfg(
        plane={"url": "http://thinkpad:8090", "public": "https://plane.example.dev"},
        tunnel_allow_ips=["203.0.113.4"],
        tunnel_access_team="divan-test",
        tunnel_access_aud="aud-1",
        tunnel_access_emails=["alice@example.com"],
        people={"Owner": [local_dev.id], "Member": [tunnel_dev.id]},
    )
    srv = Server(Config.load())
    gate = gw.PlaneGateway("http://thinkpad:8090", srv.plane_key, ["https://*.example.dev"],
                           holder_of=srv.plane_holder, door_of=srv.board_door)
    gate.RECHECK_S = 0.02

    async def plane(req):
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"))

    gate.client = httpx.AsyncClient(transport=httpx.MockTransport(plane))

    # Mint a tunnel ticket while signed in as alice@example.com.
    req_scope = {"type": "http", "scheme": "https", "server": ("divan.example.dev", 443),
                 "client": ("127.0.0.1", 50000), "path": "/plane/pass",
                 "headers": [(b"host", b"divan.example.dev"), (b"cf-connecting-ip", b"198.51.100.9")]}
    tok_var = ACCESS_EMAIL.set("alice@example.com")
    peer_var = SOCKET_PEER.set("127.0.0.1")
    try:
        issued = asyncio.run(srv.plane_pass(Request(req_scope), f"Bearer {tunnel_tok}", "198.51.100.9"))
    finally:
        SOCKET_PEER.reset(peer_var)
        ACCESS_EMAIL.reset(tok_var)

    def ask_board(headers, query=b""):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(m):
            sent.append(m)

        scope = {"type": "http", "method": "GET", "path": "/skola/", "query_string": query,
                 "headers": headers, "client": ("127.0.0.1", 50000)}
        asyncio.run(gate(scope, receive, send))
        return sent[0]

    host_h = (b"host", b"plane.example.dev")
    via_h = (b"cf-connecting-ip", b"198.51.100.9")
    # Tunnel ticket refused off the tunnel.
    assert ask_board([host_h], query=f"{gw.TICKET_PARAM}={issued['ticket']}".encode())["status"] == 401
    # Traded through the tunnel, it yields a pass bound to the tunnel door and Access mail.
    traded = ask_board([host_h, via_h], query=f"{gw.TICKET_PARAM}={issued['ticket']}".encode())
    assert traded["status"] == 303
    pass_val = dict(traded["headers"])[b"set-cookie"].decode().split(";", 1)[0].split("=", 1)[1]
    cookie_h = (b"cookie", f"{gw.PASS_COOKIE}={pass_val}".encode())
    assert ask_board([host_h, via_h, cookie_h])["status"] == 200
    # Tunnel pass refused off the tunnel, and local pass refused through the tunnel.
    assert ask_board([host_h, cookie_h])["status"] == 401
    local_pass = gw.mint(srv.plane_key, "Owner", device=local_dev.id)
    assert ask_board([host_h, via_h, (b"cookie", f"{gw.PASS_COOKIE}={local_pass}".encode())])["status"] == 401

    # A locked tunnel address refuses the pass at once.
    lock_key = srv.cfg.tunnel_key("198.51.100.9")
    srv.tunnel_lock.until[lock_key] = _time.time() + 600
    assert ask_board([host_h, via_h, cookie_h])["status"] == 401
    srv.tunnel_lock.unlock(lock_key)
    assert ask_board([host_h, via_h, cookie_h])["status"] == 200

    # Removing the mail from tunnel_access_emails refuses HTTP and closes an open WebSocket at once.
    class FakeUpstreamWS:
        subprotocol = None
        closed = False

        async def close(self):
            self.closed = True

        async def send(self, value):
            pass

        async def __aiter__(self):
            if False:
                yield ""
            await asyncio.Event().wait()

    upstream_sockets = []

    async def fake_ws_connect(url, **kw):
        s = FakeUpstreamWS()
        upstream_sockets.append(s)
        return s

    monkeypatch.setattr(gw.websockets, "connect", fake_ws_connect)

    async def check_ws_revocation_on_mail_removal():
        sent = []
        connected = False

        async def receive():
            nonlocal connected
            if not connected:
                connected = True
                return {"type": "websocket.connect"}
            await asyncio.Event().wait()

        async def send(m):
            sent.append(m)

        ws_task = asyncio.create_task(gate({
            "type": "websocket", "path": "/live/", "query_string": b"", "scheme": "wss",
            "headers": [host_h, via_h, cookie_h], "client": ("127.0.0.1", 50000),
        }, receive, send))
        for _ in range(50):
            if sent:
                break
            await asyncio.sleep(0.01)
        assert sent[0]["type"] == "websocket.accept"
        write_cfg(tunnel_access_emails=["other@example.com"])
        await asyncio.wait_for(ws_task, timeout=2.0)
        assert upstream_sockets[-1].closed

    asyncio.run(check_ws_revocation_on_mail_removal())
    assert ask_board([host_h, via_h, cookie_h])["status"] == 401

    # Restoring the mail list admits again; removing the person from people refuses rather than switching user.
    write_cfg(tunnel_access_emails=["alice@example.com"])
    assert ask_board([host_h, via_h, cookie_h])["status"] == 200
    write_cfg(people={"Owner": [local_dev.id]})
    assert ask_board([host_h, via_h, cookie_h])["status"] == 401

    # Without Access configured, tunnel_allow_ips controls the board pass live.
    write_cfg(tunnel_access_team="", tunnel_access_aud="", tunnel_access_emails=[],
              tunnel_allow_ips=["203.0.113.4"], people={"Owner": [local_dev.id, tunnel_dev.id]})
    ip_pass = gw.mint(srv.plane_key, "Owner", device=tunnel_dev.id)
    ip_cookie = (b"cookie", f"{gw.PASS_COOKIE}={ip_pass}".encode())
    listed_via = (b"cf-connecting-ip", b"203.0.113.4")
    assert ask_board([host_h, listed_via, ip_cookie])["status"] == 200
    write_cfg(tunnel_allow_ips=[])
    assert ask_board([host_h, listed_via, ip_cookie])["status"] == 401
