"""House rules every agent is told, whatever tool runs it: a key never in a
command's text, a shared server that outlives the turn, a draft before anything
leaves the chat, how a phone is connected, and what a push really carries.

Each command a line suggests is put through the command guard, so a line never
tells an agent to run what the guard would refuse.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from divan import preamble, security, server
from divan.config import Config
from divan.providers.base import ProviderConfig

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ("claude", "codex", "gemini")
KC = "/var/keychains/divan.keychain-db"


def _built(tmp_path, tool, cfg=None):
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None)
    return preamble.build(cfg or Config(), pc, tool)


def _guarded(cmd, tmp_path):
    """Neither refused (prints_secret) nor put to the person (destructive_reason)."""
    assert security.prints_secret(cmd) is None, cmd
    return security.destructive_reason(cmd, cwd=str(tmp_path), tmpdir=str(tmp_path / "scratch"))


@pytest.mark.parametrize("keychain_file", [None, KC])
def test_a_key_goes_on_stdin_never_into_a_command_s_text(tmp_path, monkeypatch, keychain_file):
    # Another user reads every running command's arguments with `ps -axww`: a key
    # in `$(security …)` was in the clear there (23 Dec 2026).
    if keychain_file:
        monkeypatch.setenv("DIVAN_KEYCHAIN", keychain_file)
    else:
        monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    find = "security find-generic-password -s NAME -w" + (f" {keychain_file}" if keychain_file else "")
    line = preamble.secret_line()
    for rule in ("Never put a key or password in a command's text or arguments, not even as `$(security …)`",
                 "can read a running command's text with `ps`", "Hand it to the program on stdin",
                 "a mode-600 file the same command writes and deletes", "Never print it",
                 "a command that prints one is refused",
                 # the person's side is unchanged
                 "`[secret-share rac-secret-NAME label]`", "value on stdin", "for one hour"):
        assert rule in line, rule
    stdin = f"{find} | program --password-stdin"
    header = f"{find} | sed 's/^/Authorization: Bearer /' | curl -H @- URL"
    in_file = f'f=$(mktemp) && {find} >"$f" && program --password-file "$f"; rm -f "$f"'
    for cmd in (stdin, header, in_file):
        assert f"`{cmd}`" in line, cmd
    assert _guarded(stdin, tmp_path) is None
    assert _guarded(in_file, tmp_path) is None
    # Never refused; a key piped into curl still leaves the machine, so where
    # exposure asks, the guard puts it to the person (security._send_secret_reason).
    assert _guarded(header.replace("URL", "https://api.example.com/v1/x"), tmp_path) in (
        None, f"{security.EXPOSURE}: sends secrets off the machine")
    # Nowhere in what an agent reads is a key put in a command's text any more.
    doc = (ROOT / preamble.DEEP_DOC).read_text(encoding="utf-8")
    for tool in TOOLS:
        text = _built(tmp_path, tool)
        assert line in text, tool
        for where in (text, doc):
            assert where.count("$(security") == where.count("not even as `$(security"), tool
    assert "never pipe the sudo password into anything" in " ".join(doc.split())


@pytest.mark.skipif(sys.platform == "win32", reason="no setsid on Windows: the line is not said there")
def test_a_server_behind_a_link_outlives_the_turn(tmp_path):
    line = preamble.server_line()
    for rule in ("A server behind a link you gave the person (`divan-share`, a preview) must outlive your turn",
                 "start it detached from the chat",
                 "`perl -e '$SIG{HUP}=\"IGNORE\"; use POSIX; POSIX::setsid(); exec @ARGV' CMD </dev/null "
                 ">LOG 2>&1 & echo $!`",
                 "\"can't detach from console\"", "note the PID it prints",
                 "stop it with `kill PID` when the link closes",
                 "Never as a background task of your tool: that dies with the idle chat"):
        assert rule in line, rule
    for cmd in ("perl -e '$SIG{HUP}=\"IGNORE\"; use POSIX; POSIX::setsid(); exec @ARGV' python3 -m http.server "
                "8123 --bind 127.0.0.1 </dev/null >\"$TMPDIR/server.log\" 2>&1 & echo $!",
                "divan-share 8123", "kill 4242"):
        assert _guarded(cmd, tmp_path) is None, cmd
    for tool in TOOLS:
        assert line in _built(tmp_path, tool), tool


def test_what_leaves_the_chat_is_a_draft_until_the_person_says_send(tmp_path):
    line = preamble.OUTGOING_LINE
    for rule in ("Anything that goes out of this chat to someone else",
                 "a mail or message to another person, a post, an upload, a share, a print",
                 "is shown to the person as a draft first", "goes only after they say to send it",
                 "once it is sent, check it the way the recipient sees it"):
        assert rule in line, rule
    for tool in TOOLS:
        assert line in _built(tmp_path, tool), tool
    # Spending keeps its own rule.
    assert "A command that spends money is put to the person as its description alone" in " ".join(
        _built(tmp_path, "claude").split())


def test_the_phone_app_is_named_where_a_phone_can_pair(tmp_path):
    off = Config()
    off.link = False
    assert preamble.phone_line(off) == ""
    assert "Divan AI" not in _built(tmp_path, "claude", off)
    on = Config()
    on.link = True
    line = preamble.phone_line(on)
    for rule in ("the Divan iPhone app (\"Divan AI\" on the App Store)", "by scanning the QR code",
                 "the \"Connect your phone\" chat", "Settings > Connect phone"):
        assert rule in line, rule
    for tool in TOOLS:
        assert line in _built(tmp_path, tool, on), tool
    # The names are the ones the computer and the panel show (in English; other
    # languages come from the language packs).
    phone_chat = server.PHONE_CHAT_TEXT["en"]
    assert phone_chat["title"] == "Connect your phone" and "[Divan AI]" in phone_chat["text"]
    i18n = (ROOT / "web/src/lib/i18n.ts").read_text(encoding="utf-8")
    assert "phonePairButton: 'Connect phone'" in i18n and "settings: 'Settings'" in i18n


def test_the_doc_says_what_a_push_carries():
    # Since PR #186 a banner is the chat's title over the start of its reply.
    doc = " ".join((ROOT / preamble.DEEP_DOC).read_text(encoding="utf-8").split())
    assert "content-free" not in doc.lower()
    assert "a banner is the chat's title over the start of its reply (180 characters at most)" in doc
    assert "an approval says what is asked (`Approval pending: …`)" in doc
    assert server.PUSH_BODY_MAX == 180 and server.PUSH_TEXT["en"]["approval"] == "Approval pending"
