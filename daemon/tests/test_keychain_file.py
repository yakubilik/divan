"""DIVAN_KEYCHAIN: the keychain file every `security` call names when it is set.

A LaunchDaemon run as a person sees only the System keychain in its search
list, so the daemon must name the person's keychain file itself. These tests
mock `security`; no real keychain is read or written.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from divan import accounts as acct
from divan import keychain, mcp_auth, plane_gateway, preamble, secret_share, secrets
from divan import security

KC = "/var/keychains/divan.keychain-db"


@pytest.fixture
def calls(monkeypatch):
    """Every argv handed to subprocess.run, with a stdin if one was given."""
    seen: list[tuple[list[str], str | None]] = []

    def run(argv, input=None, **kwargs):
        seen.append((list(argv), input))
        if argv[1] == "find-generic-password" and "-g" in argv:
            return SimpleNamespace(returncode=0, stdout="", stderr='password: "v4lue"\n')
        if argv[1] == "find-generic-password":
            return SimpleNamespace(returncode=0, stdout='"mdat"<timedate>=0x00  "20261201120000Z\\000"\n',
                                   stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("subprocess.run", run)
    return seen


@pytest.fixture
def named(monkeypatch):
    monkeypatch.setenv("DIVAN_KEYCHAIN", KC)


def test_unset_names_nothing(monkeypatch):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    assert keychain.path() is None and keychain.args() == [] and keychain.hint() == ""
    monkeypatch.setenv("DIVAN_KEYCHAIN", "  ")
    assert keychain.args() == []


def test_secret_share_read_unset_is_unchanged(monkeypatch, calls):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    assert secret_share.read("rac-secret-xy") == "v4lue"
    assert calls == [(["/usr/bin/security", "find-generic-password", "-s", "rac-secret-xy", "-g"], None)]


def test_secret_share_read_names_the_file(named, calls):
    assert secret_share.read("rac-secret-xy") == "v4lue"
    assert calls == [(["/usr/bin/security", "find-generic-password", "-s", "rac-secret-xy", "-g", KC], None)]


def test_keychain_store_unset_is_unchanged(monkeypatch, calls):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    secrets.Keychain().store("rac-secret-a", "v")
    assert calls == [(["/usr/bin/security", "-i"],
                      f"add-generic-password -U -a {secrets.ACCOUNT} -s rac-secret-a -l rac-secret-a -X 76\n")]


def test_keychain_store_names_the_file(named, calls):
    secrets.Keychain().store("rac-secret-a", "v")
    assert calls == [(["/usr/bin/security", "-i"],
                      f'add-generic-password -U -a {secrets.ACCOUNT} -s rac-secret-a -l rac-secret-a -X 76 "{KC}"\n')]
    long = "x" * secrets.Keychain.LINE_MAX
    secrets.Keychain().store("rac-secret-b", long)
    argv, stdin = calls[-1]
    assert stdin is None and argv[0] == "/usr/bin/security" and argv[1] == "add-generic-password"
    assert argv[-1] == KC and argv[-3:-1] == ["-X", long.encode().hex()]


def test_keychain_store_quotes_an_odd_path(monkeypatch, calls):
    monkeypatch.setenv("DIVAN_KEYCHAIN", '/var/a b/K"c.keychain-db')
    secrets.Keychain().store("rac-secret-a", "v")
    assert calls[0][1].endswith(' -X 76 "/var/a b/K\\"c.keychain-db"\n')


def test_secret_share_put_names_the_file(named, calls):
    assert secret_share.put("xy", "v", keychain=secrets.Keychain()) == "rac-secret-xy"
    assert calls[0][1].rstrip("\n").endswith(f' "{KC}"')


def test_plane_stored_session_names_the_file(named, calls):
    assert plane_gateway.stored_session("Ayla") == "v4lue"
    service = secret_share.service_for(plane_gateway.session_name("Ayla"))
    assert calls == [(["/usr/bin/security", "find-generic-password", "-s", service, "-g", KC], None)]


def test_plane_stored_session_unset_is_unchanged(monkeypatch, calls):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    assert plane_gateway.stored_session("Ayla") == "v4lue"
    assert calls[0][0][-1] == "-g"


def test_mcp_password_names_the_file(named, calls):
    mcp_auth.keychain_password()
    assert calls == [(["security", "find-generic-password", "-s", mcp_auth.PASSWORD_SERVICE, "-w", KC], None)]


def test_accounts_name_the_file_last(named, calls, monkeypatch, tmp_path):
    monkeypatch.setattr(acct.sys, "platform", "darwin")
    monkeypatch.setattr(acct, "machine_home", lambda _: tmp_path)
    monkeypatch.setattr(acct, "machine_home_moved", lambda _: None)
    account = acct.Account(id="fixture", provider="claude", label="Example", logged_in=True)
    service = acct.keychain_service(account)
    acct._keychain_read(service)
    acct._keychain_exists(service)
    acct._keychain_delete(service)
    acct._cred_written_at(account)
    acct._transfer_snapshot(account)
    argvs = [argv for argv, _ in calls]
    assert argvs[:4] == [["security", "find-generic-password", "-s", service, "-w", KC],
                         ["security", "find-generic-password", "-s", service, KC],
                         ["security", "delete-generic-password", "-s", service, KC],
                         ["security", "find-generic-password", "-s", service, KC]]
    # the snapshot reads metadata, then the secret: the file stays after every flag
    assert argvs[4:] == [["security", "find-generic-password", "-s", service, KC],
                         ["security", "find-generic-password", "-s", service, "-w", KC]]


def test_agent_guidance_names_the_file_and_is_still_guarded(named):
    line = preamble.secret_line()
    assert f"`security find-generic-password -s NAME -w {KC} | program --password-stdin`" in line
    # the command an agent is told to use is still refused when it would print the key
    assert security.prints_secret(f"security find-generic-password -s rac-secret-x -w {KC}")
    assert security.prints_secret(f"security find-generic-password -s rac-secret-x -g {KC}")
    assert security.prints_secret(f"security find-generic-password -s x -w {KC} | head -c 4")
    assert not security.prints_secret(f'KEY=$(security find-generic-password -s x -w {KC}) curl -H "a: $KEY" u')


def test_agent_guidance_unset_is_unchanged(monkeypatch):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    assert "`security find-generic-password -s NAME -w | program --password-stdin`" in preamble.secret_line()


SVC = "rac-secret-openai-0123abcd"
OLD_PLACEHOLDER = f"[secret openai {SVC} — read with: security find-generic-password -s {SVC} -w]"


def test_capture_placeholder_unset_is_unchanged(monkeypatch):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    assert secrets.placeholder("openai", SVC) == OLD_PLACEHOLDER


def test_capture_placeholder_names_the_file(named):
    text = secrets.placeholder("openai", SVC)
    assert f"read with: security find-generic-password -s {SVC} -w {KC}]" in text
    # still recognised as a placeholder: not captured again, shown as a lock in titles
    assert secrets._PLACEHOLDER.fullmatch(text)
    assert secrets.shown(f"key: {text}") == "key: 🔒 OpenAI key"
    assert secrets.find(f"key: {text}") == []


def test_capture_placeholder_quotes_a_path_with_spaces(monkeypatch):
    monkeypatch.setenv("DIVAN_KEYCHAIN", "/tmp/my keys/divan.keychain-db")
    text = secrets.placeholder("openai", SVC)
    assert f"-w '/tmp/my keys/divan.keychain-db']" in text
    assert secrets._PLACEHOLDER.fullmatch(text)


def test_prints_secret_refusal_unset_is_unchanged(monkeypatch):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    reason = security.prints_secret("security find-generic-password -s x -w")
    assert reason == security.PRINTS_SECRET
    assert "`security find-generic-password -s NAME -w | program --password-stdin`" in reason


def test_prints_secret_refusal_names_the_file(named):
    for cmd in ("security find-generic-password -s x -w",
                "security find-generic-password -s x -w 2>/dev/null",
                f"security find-generic-password -s x -w {KC} | cat"):
        reason = security.prints_secret(cmd)
        assert f"`security find-generic-password -s NAME -w {KC} | program --password-stdin`" in reason
        assert f"`security find-generic-password -s NAME -w {KC} | sed " in reason
    # the example it gives is itself allowed
    assert not security.prints_secret(f"security find-generic-password -s NAME -w {KC} | program --password-stdin")


def test_scrub_report_names_the_file(named):
    from divan import scrub
    report = scrub.render({}, scrub.Run(apply=False))
    assert f"`security find-generic-password -s <service> -w {KC}`" in report


def test_scrub_report_unset_is_unchanged(monkeypatch):
    from divan import scrub
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    report = scrub.render({}, scrub.Run(apply=False))
    assert "`security find-generic-password -s <service> -w`." in report


def test_accounts_unset_argv_is_unchanged(calls, monkeypatch, tmp_path):
    monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    monkeypatch.setattr(acct.sys, "platform", "darwin")
    monkeypatch.setattr(acct, "machine_home", lambda _: tmp_path)
    monkeypatch.setattr(acct, "machine_home_moved", lambda _: None)
    account = acct.Account(id="fixture", provider="claude", label="Example", logged_in=True)
    service = acct.keychain_service(account)
    acct._keychain_read(service)
    acct._keychain_exists(service)
    acct._keychain_delete(service)
    acct._transfer_snapshot(account)
    assert [argv for argv, _ in calls] == [
        ["security", "find-generic-password", "-s", service, "-w"],
        ["security", "find-generic-password", "-s", service],
        ["security", "delete-generic-password", "-s", service],
        ["security", "find-generic-password", "-s", service],
        ["security", "find-generic-password", "-s", service, "-w"]]
