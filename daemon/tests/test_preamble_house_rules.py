"""House rules every agent is told, whatever tool runs it: a key never in a
command's text, a shared server that outlives the turn, a draft before anything
leaves the chat, how a phone is connected, and what a push really carries.

Each command a line suggests is put through the command guard, so a line never
tells an agent to run what the guard would refuse.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from divan import preamble, secrets, security, server
from divan.config import Config
from divan.providers.base import ProviderConfig

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ("claude", "codex", "gemini")
KC = "/var/keychains/divan.keychain-db"


def _built(tmp_path, tool, cfg=None):
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd=str(tmp_path), session_id=None)
    return preamble.build(cfg or Config(), pc, tool)


@pytest.mark.parametrize("keychain_file", [None, KC])
def test_a_key_goes_on_stdin_never_as_a_program_s_argument(tmp_path, monkeypatch, keychain_file):
    # Another user reads every running program's arguments with `ps -axww`: a key
    # passed as `-H "Bearer $(security …)"` was in the clear there (23 Dec 2026).
    if keychain_file:
        monkeypatch.setenv("DIVAN_KEYCHAIN", keychain_file)
    else:
        monkeypatch.delenv("DIVAN_KEYCHAIN", raising=False)
    find = "security find-generic-password -s NAME -w" + (f" {keychain_file}" if keychain_file else "")
    stdin = f"{find} | program --password-stdin"
    header = f"{find} | sed 's/^/Authorization: Bearer /' | curl -H @- URL"
    in_file = f'f=$(mktemp) && {find} >"$f" && program --password-file "$f"; rm -f "$f"'
    line = preamble.secret_line()
    for rule in ("Never pass a key or password as an argument to a program (also not through `$(…)`)",
                 "anyone on this computer reads a program's arguments with `ps`", "Hand it to the program on stdin",
                 "a mode-600 file the same command writes and deletes", "Never print it",
                 "a command that prints one is refused",
                 "Where this computer is set to ask, a call that sends a key waits for the person's approval: an "
                 "unattended run should not depend on one",
                 # the person's side is unchanged
                 "`[secret-share rac-secret-NAME label]`", "value on stdin", "for one hour"):
        assert rule in line, rule
    for cmd in (stdin, header, in_file):
        assert f"`{cmd}`" in line, cmd
    # The guard's refusal, read exactly when an agent was refused, teaches the same.
    refusal = security.prints_secret("security find-generic-password -s x -w")
    for cmd in (stdin, header):
        assert f"`{cmd}`" in refusal, cmd
    assert "Never pass it as an argument to a program (also not through `$(…)`)" in refusal
    assert "KEY=$(" not in refusal and "your-command" not in refusal
    # What the person's pasted key is replaced by says only how to read it.
    assert secrets.placeholder("openai", "rac-secret-openai-0123abcd").endswith(
        f"read with: security find-generic-password -s rac-secret-openai-0123abcd -w"
        + (f" {keychain_file}" if keychain_file else "") + "]")
    # Nothing it suggests is refused; the stdin and file forms are not even put to the person.
    for cmd in (stdin, in_file):
        assert security.prints_secret(cmd) is None, cmd
        assert security.destructive_reason(cmd, cwd=str(tmp_path)) is None, cmd
    # A keychain value going into a network client is the same exposure piped in or
    # put in its arguments (the worse of the two): judged alike, never refused.
    url = "https://api.example.com/v1/x"
    exposed = f"{security.EXPOSURE}: sends secrets off the machine"
    for cmd in (header.replace("URL", url), f'curl -H "Authorization: Bearer $({find})" {url}',
                f'KEY=$({find}); curl -H "Authorization: Bearer $KEY" {url}',
                # as easily written: through a second variable, on a here-string, the answer kept
                f'A=$({find}); B="Bearer $A"; curl -H "$B" {url}',
                f'curl -H @- {url} <<< "Authorization: Bearer $({find})"',
                f'curl -H @- <<< "Authorization: Bearer $({find})" {url}',
                f"sed 's/^/Bearer /' <<< \"$({find})\" | curl -H @- {url}",
                f'A=$({find}); echo "Authorization: Bearer $A" | curl -H @- {url}',
                f'R=$(curl -s -H "Authorization: Bearer $({find})" {url}); echo "$R"',
                f'A=$({find}); R=$(curl -s -H "Authorization: Bearer $A" {url})',
                f"bash -lc 'A=$({find}); B=\"Bearer $A\"; curl -H \"$B\" {url}'"):
        assert security.prints_secret(cmd) is None, cmd
        assert security.destructive_reason(cmd, cwd=str(tmp_path)) == exposed, cmd
    # Everyday commands stay quiet, beside a key that goes nowhere too.
    for cmd in (f"curl -s {url}", f'curl -H "Authorization: Bearer $TOKEN" {url}',
                f'A=$(git rev-parse HEAD); B="sha $A"; curl -d "$B" {url}',
                f"curl -d @- {url} <<< '{{\"a\": 1}}'", f'R=$(curl -s -H "X-Date: $(date +%s)" {url}); echo "$R"',
                "npm install && npm test", "git push origin $(git branch --show-current)",
                f'A=$({find}); git commit -m "a note"; npm run build; curl -s {url}',
                f'A=$({find}); echo "$A" | program --password-stdin',
                f"git commit -m 'no more curl -H \"$({find})\" {url}'"):
        assert security.destructive_reason(cmd, cwd=str(tmp_path)) is None, cmd
    # Nowhere in what an agent reads is a key put in a program's arguments any more.
    doc = " ".join((ROOT / preamble.DEEP_DOC).read_text(encoding="utf-8").split())
    assert "a key is never passed as an argument to a program, also not through `$(…)`" in doc
    assert doc.count("$(security") == 1 and "in `--password \"$(security … -w)\"`" in doc
    assert "never pipe the sudo password into anything" in doc
    for tool in TOOLS:
        text = _built(tmp_path, tool)
        assert line in text and "$(security" not in text, tool


@pytest.mark.skipif(sys.platform == "win32", reason="no setsid on Windows: the line is not said there")
def test_a_server_behind_a_link_outlives_the_turn_and_stops_by_itself(tmp_path, monkeypatch):
    # The link closes by itself (divan-share: 60 minutes) and nobody wakes the idle
    # chat then: the server must end on its own deadline, its whole group with it.
    recipe = ("`perl -e '$SIG{HUP}=\"IGNORE\"; use POSIX; setsid(); $SIG{ALRM}=sub{kill \"TERM\", -$$}; "
              "alarm 3900; system(@ARGV)==-1 and die \"cannot start $ARGV[0]: $!\\n\"' CMD </dev/null >LOG 2>&1 "
              "& echo $! >\"$TMPDIR/NAME.pid\"`")
    monkeypatch.setattr(preamble.shutil, "which", lambda name: None)
    line = preamble.server_line()
    for rule in ("A server behind a link you gave the person (a public link, a preview) must outlive your "
                 "turn and stop by itself", "bind it to 127.0.0.1", "start it detached from the chat with a "
                 "deadline", recipe, "3900 s is a 60-minute link and a margin: match a longer link",
                 "variables go through `env` (`env PORT=3000 npm start`); LOG says when it could not start",
                 "\"can't detach from console\"", "To stop it sooner, `kill -- -$(cat \"$TMPDIR/NAME.pid\")`",
                 "Never as a background task of your tool: that dies with the idle chat"):
        assert rule in line, rule
    assert "divan-share" not in line
    # `divan-share` is this Mac's own command, outside the repository: named only where it is.
    monkeypatch.setattr(preamble.shutil, "which", lambda name: "/usr/local/bin/divan-share"
                        if name == "divan-share" else None)
    assert "(a `divan-share` link, a preview)" in preamble.server_line()
    for cmd in ("perl -e '$SIG{HUP}=\"IGNORE\"; use POSIX; setsid(); $SIG{ALRM}=sub{kill \"TERM\", -$$}; "
                "alarm 3900; system(@ARGV)==-1 and die \"cannot start $ARGV[0]: $!\\n\"' "
                "env PORT=8123 python3 -m http.server 8123 --bind 127.0.0.1 </dev/null "
                ">\"$TMPDIR/site.log\" 2>&1 & echo $! >\"$TMPDIR/site.pid\"",
                'kill -- -$(cat "$TMPDIR/site.pid")', "divan-share 8123"):
        assert security.prints_secret(cmd) is None, cmd
        assert security.destructive_reason(cmd, cwd=str(tmp_path), tmpdir=str(tmp_path / "scratch")) is None, cmd
    for tool in TOOLS:
        assert preamble.server_line() in _built(tmp_path, tool), tool


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("perl"), reason="the recipe is perl and setsid")
def test_the_recipe_for_a_shared_server_ends_it_and_its_children(tmp_path):
    # The line's own commands, with a shorter deadline. CMD is a wrapper that keeps a
    # child, as `npm run` does: an alarm before `exec` ended the wrapper alone.
    recipe = re.search(r"`(perl .*?NAME\.pid\")`", preamble.server_line()).group(1)
    child = tmp_path / "child.pid"
    wrapper = f"env PORT=3000 sh -c 'echo port $PORT; sleep 60 & echo $! >\"{child}\"; wait'"

    def run_it(cmd, deadline):
        run = (recipe.replace("alarm 3900", f"alarm {deadline}").replace("CMD", cmd)
               .replace("LOG", f'"{tmp_path}/log"'))
        subprocess.run(["sh", "-c", run], env={**os.environ, "TMPDIR": str(tmp_path)}, check=True, timeout=20)
        return int((tmp_path / "NAME.pid").read_text())

    def start(deadline):
        child.unlink(missing_ok=True)
        leader = run_it(wrapper, deadline)
        until(lambda: child.exists() and child.read_text().strip())
        return leader, int(child.read_text())

    def until(true, limit=15.0):
        end = time.monotonic() + limit
        while not true():
            assert time.monotonic() < end, "still waiting"
            time.sleep(0.05)

    def alive(pid):
        # A zombie (a container whose init does not reap) is over too.
        stat = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(stat) and not stat.startswith("Z")

    # A CMD that cannot start says so in LOG and is gone: `PORT=3000 npm start` is no program,
    # and used to leave an empty log behind.
    leader = run_it("PORT=3000 sleep 60", 60)
    until(lambda: not alive(leader))
    assert "cannot start PORT=3000: No such file" in (tmp_path / "log").read_text()
    leader, kid = start(60)
    assert "port 3000" in (tmp_path / "log").read_text()    # through `env` it gets its variable
    assert os.getpgid(kid) == leader != os.getpgid(0)       # a group of its own, not this one's
    os.killpg(leader, signal.SIGHUP)                        # the terminal going away ends nothing
    time.sleep(0.2)
    assert alive(leader) and alive(kid)
    stop = re.search(r"To stop it sooner, `(.+?)`", preamble.server_line()).group(1)
    subprocess.run(["sh", "-c", stop], env={**os.environ, "TMPDIR": str(tmp_path)}, check=True, timeout=20)
    until(lambda: not alive(leader) and not alive(kid))
    leader, kid = start(3)
    until(lambda: not alive(leader) and not alive(kid))     # nobody stops it: the deadline ends both


def test_what_leaves_for_other_people_is_a_draft_until_the_person_says_send(tmp_path):
    line = preamble.OUTGOING_LINE
    for rule in ("A message or mail to another person, a post, or an upload to an outside service",
                 "is shown to the person as a draft first",
                 # a routine set up to send still sends
                 "goes only after they say to send it, unless they already asked for that very sending "
                 "(a routine they set up to mail a weekly report mails it)",
                 "once sent, check it the way the recipient sees it",
                 # nobody there to say send: the draft is the report
                 "With nobody in the chat (a routine, a queue chat) and no such request, prepare the draft "
                 "and report it instead of sending",
                 # what is the person's own already is not a draft
                 "Not drafts: notes to the person's own chats or agents (`divan chat send`)",
                 "a link you give the person", "pushing their work where they already asked for it to go",
                 "that is no leave to push to a company repository's main branch or to production"):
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
    residents = (ROOT / "docs/RESIDENTS.md").read_text(encoding="utf-8")
    assert "content-free" not in residents.lower()
    assert "a push only when the run marks its report `[PUSH]`" in residents


@pytest.mark.parametrize("tool", TOOLS)
def test_a_wish_is_not_an_order_and_one_yes_covers_the_list(tmp_path, tool):
    # Both halves, on every tool: nothing changed before the person has seen the
    # list, and no second question once they said yes (30 Dec 2026).
    text = _built(tmp_path, tool)
    for rule in ("a question about why, how or whether, a complaint, an opinion or a wish", "is not an order", "change nothing",
                 'An order whose result is clear, "can you fix X" too, is done at once, however large, without asking back',
                 "starts with one short numbered list of what you would do, in one message, and waits for one yes",
                 "A yes covers the whole list: carry it to the end without asking again",
                 # a run nobody watches must never sit waiting for a yes
                 "What a scheduled run, a ticket or another agent's note asks for has its yes already"):
        assert rule in text, rule
