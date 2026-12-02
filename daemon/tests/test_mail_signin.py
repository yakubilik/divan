"""The computer finishes a Claude sign-in in its own browser and asks the phone
only for what the e-mail holds (30 Nov 2026). What the person pastes decides
where that browser goes next, and the browser is signed in to claude.ai, so a
pasted address that is not claude.ai's must never be opened in it."""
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
