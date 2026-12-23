"""Every agent is told how the person can hand it a password without the agent seeing it,
and whose e-mail address the person signs in with; the advice is the detector's own."""
from divan import preamble, secrets
from divan.config import Config
from divan.providers.base import ProviderConfig


def _build(tmp_path, cfg, tool="claude"):
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None)
    return preamble.build(cfg, pc, tool)


def test_every_agent_is_told_the_safe_way_to_take_a_password(tmp_path):
    line = preamble.take_secret_line()
    for rule in ("`password: <value>`", "in quotes if it ends in a full stop or a comma",
                 "Divan keeps it in your keychain", "on stdin, never printing it or saying it back",
                 "was not caught: say so, and do not use or repeat it"):
        assert rule in line, rule
    for tool in ("claude", "codex", "gemini"):
        assert line in _build(tmp_path, Config(), tool), tool
    assert "Never ask for a password in plain text" in preamble.captcha_line()


def test_the_advice_is_what_the_detector_does():
    # Unquoted, a closing full stop or comma reads as prose and is left out of the value;
    # quoted, it is kept. The line tells the person to quote such a value.
    assert [h.value for h in secrets.find("password: Xy7zq.,")] == ["Xy7zq"]
    assert [h.value for h in secrets.find('password: "Xy7zq.,"')] == ["Xy7zq.,"]
    assert [h.value for h in secrets.find("password: abcd1234")] == ["abcd1234"]


def test_the_person_s_own_address_is_named_when_the_door_knows_it(tmp_path):
    cfg = Config()
    cfg.tunnel_access_emails = []
    assert preamble.mail_line(cfg) == ""
    assert "signs in to this computer's door as" not in _build(tmp_path, cfg)
    cfg.tunnel_access_emails = ["teacher@example.org"]
    line = preamble.mail_line(cfg)
    assert "teacher@example.org" in line and "do not ask them which one it is" in line
    assert line in _build(tmp_path, cfg)
