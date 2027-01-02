"""The computer finishes a Claude sign-in in its own browser and asks the phone
only for what the e-mail holds (30 Nov 2026). What the person pastes decides
where that browser goes next, and the browser is signed in to claude.ai, so a
pasted address that is not claude.ai's must never be opened in it."""
import asyncio

from divan import mail_signin as M


def test_a_pasted_code_or_claude_link_is_used():
    assert M.classify_reply(" 174 969 ") == ("code", "174969")
    assert M.classify_reply("https://claude.ai/magic-link#t=abc") == ("link", "https://claude.ai/magic-link#t=abc")


def test_a_link_elsewhere_is_never_opened():
    for text in ("https://evil.example/x", "https://claude.ai@evil.example/",
                 "https://claude.ai.evil.example/", "http://claude.ai/magic-link",
                 "https://claude.ai:8443/x", "javascript:alert(1)"):
        assert M.classify_reply(text)[0] == "bad", text


def test_the_authorization_code_is_read_from_the_callback_only():
    assert M.code_from_callback(
        "https://platform.claude.com/oauth/code/callback?code=abcdefghijkl&state=s1") == "abcdefghijkl#s1"
    # the authorize page carries the callback as its redirect_uri, and code=true
    assert M.code_from_callback(
        "https://claude.ai/oauth/authorize?code=true&redirect_uri=https%3A%2F%2Fplatform.claude.com"
        "%2Foauth%2Fcode%2Fcallback%3Fcode%3Dabcdefghijkl") is None


def test_only_the_cli_s_own_consent_page_is_approved():
    mine = "https://claude.ai/oauth/authorize?code=true&client_id=cli1&state=s1&scope=x"
    assert M.same_client("https://claude.ai/oauth/authorize?client_id=cli1&state=s1", mine)
    assert not M.same_client("https://claude.ai/oauth/authorize?client_id=other&state=s1", mine)
    assert not M.same_client("https://claude.ai/oauth/authorize?client_id=cli1&state=s2", mine)


SHORT = "https://claude.ai/oauth/authorize?Zm9vYmFyYmF6&login_hint=a%40b.c"
MINE = "https://claude.ai/oauth/authorize?code=true&client_id=cli1&state=s1"


def test_a_short_link_names_its_sign_in_once_it_has_redirected():
    # Claude Code 2.1.33x prints a short link; claude.ai redirects it to the
    # consent page (signed in) or to the sign-in page that returns there.
    assert M.authorize_request(SHORT) is None
    assert M.authorize_request(MINE) == MINE
    back = "https://claude.ai/login?from=x&returnTo=%2Foauth%2Fauthorize%3Fcode%3Dtrue%26client_id%3Dcli1%26state%3Ds1"
    assert M.same_client(MINE, M.authorize_request(back))
    for url in ("https://claude.ai/login?returnTo=%2F%2Fevil.example%2Foauth%2Fauthorize%3Fclient_id%3Dcli1",
                "https://claude.ai/login?returnTo=https%3A%2F%2Fevil.example%2Foauth%2Fauthorize%3Fclient_id%3Dcli1",
                "https://claude.ai/login?returnTo=%2Fnew",
                "https://evil.example/login?returnTo=%2Foauth%2Fauthorize%3Fclient_id%3Dcli1",
                "https://evil.example/oauth/authorize?client_id=cli1&state=s1",
                # each of these opens another host, or is no address at all
                "https://evil.example\\@claude.ai/oauth/authorize?client_id=cli1&state=s1",
                "https://u:p@claude.ai/oauth/authorize?client_id=cli1&state=s1",
                "https://claude.ai:8443/oauth/authorize?client_id=cli1&state=s1",
                "https://[x/oauth/authorize?client_id=cli1",
                "https://claude.ai/login?returnTo=%2F%2F%5Bx%2Foauth%2Fauthorize%3Fclient_id%3Dcli1"):
        assert M.authorize_request(url) is None, url


class _Tab:
    def __init__(self, pages):
        self.pages, self.clicks = list(pages), 0

    async def eval(self, expr):
        if expr.startswith(f"({M.APPROVE_JS})"):
            if not expr.endswith("true)"):
                return "ready"
            self.clicks += 1
            self.pages.pop(0)                # the click moves the page on
            return "clicked"
        page = self.pages[0] if len(self.pages) == 1 else self.pages.pop(0)
        return __import__("json").dumps(page)


def _drive(monkeypatch, pages, link=SHORT):
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))
    monkeypatch.setattr(M, "STUCK_S", 0.05)
    m = M.MailSignIn(link, "a@b.c", None, None, None, None, browser="x")
    m.tab = _Tab(pages)
    try:
        return asyncio.run(m._drive()), m.tab.clicks
    except M.Unsupported:
        return None, m.tab.clicks


def test_the_consent_page_a_short_link_led_to_is_approved(monkeypatch):
    consent = {"href": MINE, "buttons": ["Authorize", "Decline"]}
    done = {"href": "https://platform.claude.com/oauth/code/callback?code=abcdefghijkl&state=s1"}
    assert _drive(monkeypatch, [consent, consent, done]) == ("abcdefghijkl#s1", 1)


def test_the_first_sign_in_the_link_led_to_is_the_only_one_approved(monkeypatch):
    login = {"href": "https://claude.ai/login?returnTo=%2Foauth%2Fauthorize%3Fclient_id%3Dcli1%26state%3Ds1"}
    other = {"href": "https://claude.ai/oauth/authorize?client_id=evil&state=e1", "buttons": ["Authorize"]}
    assert _drive(monkeypatch, [login, other]) == (None, 0)
    # a CLI that prints the full request (claude.com/cai) is held to it from the start
    full = "https://claude.com/cai/oauth/authorize?code=true&client_id=cli1&state=s1"
    assert _drive(monkeypatch, [other], link=full) == (None, 0)


def test_a_mailed_link_s_page_gives_the_code_to_type_where_the_sign_in_began():
    page = ("Use verification code to continue Enter this verification code where you first "
            "tried to sign in 250131 Copy code Sign in here instead")
    assert M.code_on_link_page("https://claude.ai/magic-link#t:e=", page) == "250131"
    assert M.code_on_link_page("https://claude.ai/magic-link", "Couldn't verify this link") is None
    assert M.code_on_link_page("https://evil.example/magic-link", page) is None
    assert M.code_on_link_page("https://claude.ai/magic-link", "verification code for user123456@x.com") is None


def test_a_pasted_link_s_code_goes_in_and_a_link_without_one_is_asked_again():
    said, typed = [], []

    async def waiting(err):
        said.append(err)

    class Tab:
        async def eval(self, expr):
            typed.append(expr)
            return True

    async def run(code):
        m = M.MailSignIn(SHORT, "a@b.c", None, waiting, None, None, browser="x")
        m.tab = Tab()

        async def read(link):
            return code
        m._code_from_link = read
        real_sleep = asyncio.sleep
        M.asyncio.sleep = lambda s: real_sleep(0)
        try:
            return await m._use("https://claude.ai/magic-link#t:e=")
        finally:
            M.asyncio.sleep = real_sleep
    assert asyncio.run(run("250131")) is True
    assert any("250131" in e and "input#code" in e for e in typed) and not said
    typed.clear()
    assert asyncio.run(run(None)) is False
    assert not typed and said and "no code" in said[0]


def test_a_link_that_cannot_be_read_costs_only_the_link():
    m = M.MailSignIn(SHORT, "a@b.c", None, None, None, None, browser="x")
    m.port = 1                               # nothing answers there
    assert asyncio.run(m._code_from_link("https://claude.ai/magic-link#t:e=")) is None


def test_a_refused_e_mail_is_not_asked_for_again(monkeypatch):
    # Clicking Continue every 15 s for 15 minutes only kept claude.ai's
    # "Too many login attempts" going while the panel said it was e-mailing.
    ask = {"href": "https://claude.ai/login", "email": True, "emailValue": "a@b.c"}
    refused = dict(ask, err="Too many login attempts. Try again later.")
    tab = _Tab([ask, refused])
    clicks = []

    async def eval_(expr):
        if expr == M.CLICK_CONTINUE_JS:
            clicks.append(1)
            return True
        return await _Tab.eval(tab, expr)
    tab.eval = eval_
    clock = iter(range(0, 10 ** 6, 6))
    monkeypatch.setattr(M.time, "time", lambda: next(clock))
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))
    m = M.MailSignIn(SHORT, "a@b.c", None, None, None, None, browser="x")
    m.tab = tab
    try:
        asyncio.run(m._drive())
        raise AssertionError("it kept going")
    except M.Unsupported as exc:
        assert "Too many login attempts" in str(exc)
    assert len(clicks) == 1


def test_a_computer_set_up_for_several_people_signs_in_only_with_the_site_browser(tmp_path, monkeypatch):
    """Its DevTools port is reachable by any local process, so on a shared
    computer only the site's wrapper, which keeps it in this user's
    firewalled span, drives a sign-in; anywhere else a browser it finds does."""
    other = tmp_path / "chromium"
    other.write_text("#!/bin/sh\n")
    other.chmod(0o755)
    monkeypatch.delenv("DIVAN_BROWSER", raising=False)
    monkeypatch.setattr(M.shutil, "which", lambda name: str(other) if name == "chromium" else None)
    conf = tmp_path / "site.conf"
    monkeypatch.setenv("DIVAN_PEOPLE_CONF", str(conf))
    assert M.find_browser() is not None                 # no site here: any browser found
    wrapper = tmp_path / "browsers" / "chrome-bin"
    conf.write_text(f"ADMIN='root'\nCHROME='{wrapper}'\n")
    assert M.find_browser() is None                     # the site's wrapper is not there: no other one
    wrapper.parent.mkdir()
    wrapper.write_text("#!/bin/sh\n")
    wrapper.chmod(0o755)
    assert M.find_browser() == str(wrapper)
