"""The review after a turn leaves notes for the shared project memory.

On a shared Mac every agent reads the brain's memory of each company product,
which the admin's keeper writes every night from the notes in the memory inbox
(docs/MULTIUSER.md, "Shared project memory"). The memory review of a chat filed
under one of the company's products is given one tool more, `shared_note`,
which writes one plain-text note for that product, and nowhere else.

The Hermes install is the stand-in of `test_agent_memory.py`, behind a launcher
that answers as Hermes's does, and the review's server is the real
`hermes_host.py`. The model is a stand-in too: the copy of the chat a review
runs lists the tools that server gives and calls them over MCP, as Claude Code
or Codex would.
"""
import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from divan import config, hermes, hermes_host
from divan.config import Config
from divan.db import DB
from divan.providers.base import Provider, ProviderConfig, TurnResult
from divan.session import ChatSession
from test_agent_memory import FILES, LAUNCHER, _call

TEXT = ("Card payments are retried by the nightly job, not by the checkout: a failed charge "
        "stays 'pending' until 02:00, so never retry it from the page.")


@pytest.fixture
def install(tmp_path, monkeypatch):
    """The stand-in install and Hermes's home, in the test's own folder."""
    tree = tmp_path / "hermes-agent"
    for rel, text in FILES.items():
        f = tree / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    exe = tmp_path / "bin" / "hermes"
    exe.parent.mkdir()
    exe.write_text(LAUNCHER % (sys.executable, str(tree)), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(hermes, "launcher", lambda: str(exe))
    monkeypatch.setattr(hermes, "_runtime", (0.0, None))
    monkeypatch.setattr(hermes, "_broken", (0.0, None))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    return tmp_path


@pytest.fixture(autouse=True)
def people(monkeypatch):
    """Whether this daemon's user is one of the people of the shared Mac
    (`hermes.among_people`): as each test says, never this computer's own
    groups. Not, unless a test says so."""
    member = {"yes": False}
    monkeypatch.setattr(hermes, "among_people", lambda group: member["yes"])
    return member


async def _nothing(*a, **k):
    pass


class Model(Provider):
    """The chat's tool, as far as a review needs it: its review is the copy of
    the chat, which lists the tools the review's server gives and makes the
    calls it is scripted to, over MCP."""

    script: list = []

    async def run(self, prompt, attachments=None):
        return TurnResult("sess", None, None, 1, 1)

    async def interrupt(self):
        pass

    async def close(self):
        pass

    async def catalog(self):
        return {}

    async def review(self, prompt, server):
        self.asked = (prompt, server)
        tools, out = await asyncio.to_thread(_call, server, self.script)
        self.tools, self.results = tools, out
        return [m for i, ((name, args), res) in enumerate(zip(self.script, out))
                for m in hermes.message_pair(f"call-{i}", f"mcp__{hermes.SERVER}__{name}", args, json.dumps(res))]


class World:
    """One daemon's database and settings, and a chat in it."""

    def __init__(self, tmp: Path, inbox: bool = True, relayed: bool = False):
        self.tmp = tmp
        self.inbox = tmp / "inbox" / "memory"
        self.inbox.mkdir(parents=True)
        self.db = DB(tmp / "db.sqlite")
        self.cfg = Config()
        self.cfg.memory_inbox = str(self.inbox) if inbox else ""
        # A person's daemon forwards the board to the admin's (`board_home`).
        self.cfg.board_home = str(tmp / "board" / "me.sock") if relayed else ""

    def chat(self, script, product: str | None = None) -> ChatSession:
        chat = self.db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                                   cwd=str(self.tmp))
        if product:
            self.db.set_project(chat["id"], product)
        s = ChatSession(chat, self.db, self.cfg, _nothing, _nothing)
        s.provider = Model(ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=str(self.tmp),
                                          session_id=None), _nothing, None)
        s.provider.script = script
        s.provider.brain = hermes.attach(chat["id"], str(self.tmp))
        assert s.provider.brain is not None and s.provider.brain.review["memory_every"] == 2
        return s

    def review(self, s: ChatSession) -> None:
        """Two messages from the person: the memory review is due (the stand-in
        Hermes's `nudge_interval`), and runs, under a umask that would keep
        anything it made from anybody else."""
        for text in ("one", "two"):
            self.db.append_event(s.chat_id, "message.user", {"text": text})

        async def turn_ends():
            s._review_if_due()
            assert s._reviewing is not None
            await s._reviewing
        old = os.umask(0o077)
        try:
            asyncio.run(turn_ends())
        finally:
            os.umask(old)

    def notes(self) -> list[Path]:
        return sorted(p.relative_to(self.inbox) for p in self.inbox.rglob("*") if not p.is_dir())

    def shown(self, s: ChatSession) -> dict:
        return self.db.tail_events(s.chat_id, (hermes.REVIEW_EVENT,), 1)[0]["data"]


def _company(db: DB, clone: Path) -> str:
    """A company product as a person's daemon keeps it (`Board.adopt_company`),
    its folder a clone of the mirror, and the id it has."""
    db.divan.adopt_company([{"id": "p-shop", "name": "Shop", "slug": "shop", "key": "", "summary": "",
                             "kind": "", "sort": 0, "repos": ["shop"]}], {"shop": [str(clone)]})
    return "p-shop"


def _days() -> set[str]:
    return {time.strftime("%Y-%m-%d"), time.strftime("%Y-%m-%d", time.localtime(time.time() - 120))}


# ── 1. a note for everybody on the product ──────────────────────────────────

@pytest.mark.parametrize("daemon", ["admin", "person"])
def test_a_memory_review_of_a_company_chat_leaves_one_note_for_the_product(install, daemon):
    """On the admin's daemon every product is the company's; on a person's,
    the company's are the copies its board door keeps, and a chat is filed
    under one by working in its clone."""
    tmp = install
    w = World(tmp, relayed=daemon == "person")
    if daemon == "admin":
        pid = w.db.divan.create_project("Shop")["id"]
        s = w.chat([("memory", {"target": "memory", "operations": [{"action": "add", "content": "Likes tea."}]}),
                    ("shared_note", {"topic": "Payment retries", "text": TEXT})], product=pid)
    else:
        clone = tmp / "projects" / "shop"
        clone.mkdir(parents=True)
        pid = _company(w.db, clone)
        s = w.chat([("memory", {"target": "memory", "operations": [{"action": "add", "content": "Likes tea."}]}),
                    ("shared_note", {"topic": "Payment retries", "text": TEXT})])
        w.db.append_event(s.chat_id, "tool.use", {"tool": "Edit", "input": {"file_path": str(clone / "pay.py")}})
        w.db.file_chat(s.chat_id)
        assert w.db.get_chat(s.chat_id)["project_id"] == pid
    w.review(s)

    prompt, server = s.provider.asked
    # the tool, told what it is for, and served where the review's others are
    assert "shared_note" in s.provider.tools and "memory" in s.provider.tools
    assert s.provider.tools["shared_note"].input_schema["required"] == ["topic", "text"]
    assert "Shop" in s.provider.tools["shared_note"].description
    assert hermes.NOTES_PROMPT.replace("{PRODUCT}", "Shop").replace("{TOOL}", "shared_note") in prompt
    assert prompt.index("shared_note") > prompt.index("HERMES MEMORY REVIEW PROMPT")
    assert json.loads(server["env"][hermes.NOTES_ENV]) == {"inbox": str(w.inbox), "product": "shop",
                                                          "name": "Shop"}
    # exactly one note, for the chat's own product, named as the keeper reads them
    notes = w.notes()
    assert len(notes) == 1 and notes[0].parent == Path("shop")
    assert notes[0].name in {f"{hermes_host.note_author()}-{d}-payment-retries.md" for d in _days()}
    note = w.inbox / notes[0]
    assert note.read_text(encoding="utf-8") == TEXT + "\n"
    # readable by the admin's keeper, though the umask would have closed it
    assert stat.S_IMODE(note.stat().st_mode) == 0o644 and note.is_file() and not note.is_symlink()
    assert stat.S_IMODE(note.parent.stat().st_mode) == 0o755
    assert s.provider.results[1]["success"] is True and s.provider.results[1]["note"] == notes[0].name
    # said on the timeline beside what Hermes says of its own writes
    assert w.shown(s) == {"scopes": ["memory"],
                          "actions": ["Memory updated", "Shared note left for everyone on Shop"]}


# ── 2. nowhere else ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("case", ["no product", "the person's own product", "the person's own product, no board",
                                  "no inbox in the config"])
def test_no_note_tool_and_nothing_written_outside_the_companys_products(install, people, case):
    """A chat on no product, a person's own product on their daemon (with the
    company board, and with an inbox but no board: a site with no board door,
    or a config the board was taken out of by hand), and a daemon whose config
    names no inbox: the review is the one it was, and a call of the tool
    anyway is refused where it is made."""
    tmp = install
    people["yes"] = case.startswith("the person's")
    w = World(tmp, inbox=case != "no inbox in the config", relayed=case == "the person's own product")
    clone = tmp / "projects" / "shop"
    clone.mkdir(parents=True)
    _company(w.db, clone)                                   # there is a company product, elsewhere
    own = w.db.divan.create_project("Garden")["id"]         # the person's own, or the admin's
    script = [("shared_note", {"topic": "Anything", "text": TEXT})]
    s = w.chat(script, product=None if case == "no product" else own)
    w.review(s)

    prompt, server = s.provider.asked
    assert "shared_note" not in s.provider.tools and "memory" in s.provider.tools
    assert "shared_note" not in prompt and hermes.NOTES_ENV not in server["env"]
    assert s.provider.results[0]["success"] is False
    assert w.notes() == [] and list(w.inbox.iterdir()) == []
    assert w.shown(s)["actions"] == []


def test_the_claude_review_gate_lets_the_note_tool_through(tmp_path):
    """The real gate of a review on Claude Code (`_review_options`), in every
    permission mode: the note tool is one of the review's server's, and
    writing a file any other way is still refused."""
    from divan.providers.claude import ClaudeProvider

    srv = {"command": "hermes-python", "args": ["host.py", "serve"],
           "env": {"DIVAN_HERMES_REVIEW": "memory", hermes.NOTES_ENV: "{}"}}
    for mode in ("bypass", "ask"):
        p = ClaudeProvider(ProviderConfig(model="sonnet", effort=None, perm_mode=mode, cwd=str(tmp_path),
                                          session_id=None, chat_id="chat-1"), _nothing, None)
        p._session_id = "sess-1"
        gate = p._review_options(srv).hooks["PreToolUse"][0].hooks[0]
        said = lambda tool: asyncio.run(gate({"tool_name": tool}, None, None))  # noqa: E731
        assert said(f"mcp__{hermes.SERVER}__shared_note") == {}
        for tool in ("Write", "Edit", "Bash"):
            assert said(tool)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("scopes", [{"memory"}, {"memory", "skills"}, {"skills"}])
def test_a_memory_review_is_told_to_change_and_remove_and_a_skills_review_is_not(scopes):
    """Hermes's own prompt only says "save it once": old decisions then stayed
    beside the new ones that replaced them."""
    asked = []

    class Provider:
        async def review(self, prompt, server):
            asked.append(prompt)

    brain = hermes.Brain(prompt="", server={"command": "x", "args": []}, memory=True, review={
        "prompts": {"memory": "HERMES M", "skills": "HERMES S", "both": "HERMES B"}})
    asyncio.run(hermes.review(Provider(), brain, scopes))
    assert asked[0].startswith("HERMES ")
    assert (hermes.KEEP_TRUE in asked[0]) == ("memory" in scopes)


def test_a_skills_review_and_a_chat_never_get_the_tool(install, monkeypatch):
    """Only a memory review: the env alone gives nothing to a chat or to a
    review of skills."""
    tmp = install
    w = World(tmp)
    monkeypatch.setenv(hermes_host.NOTES_ENV, json.dumps({"inbox": str(w.inbox), "product": "shop"}))
    for scopes in ("", "skills"):
        monkeypatch.setenv(hermes_host.REVIEW_ENV, scopes)
        assert "shared_note" not in hermes_host.offered()
        assert json.loads(hermes_host.call("shared_note", {"topic": "x", "text": "y"}))["success"] is False
    assert w.notes() == []
    monkeypatch.setenv(hermes_host.REVIEW_ENV, "memory,skills")
    assert hermes_host.offered()[-1] == "shared_note"


def test_which_chats_may_leave_a_note():
    shop = {"slug": "shop", "name": "Shop", "company": False, "archived": False, "hidden": False}
    target = {"inbox": "/srv/inbox", "product": "shop", "name": "Shop"}
    # the admin's daemon: any product of its own
    assert hermes.shared_notes("/srv/inbox", False, shop) == target
    # a person's: only the company's
    assert hermes.shared_notes("/srv/inbox", True, shop) is None
    assert hermes.shared_notes("/srv/inbox", True, {**shop, "company": True}) == target
    for label, inbox, product in [("no inbox", "", shop), ("a relative inbox", "inbox", shop),
                                  ("no product", "/srv/inbox", None),
                                  ("an archived product", "/srv/inbox", {**shop, "archived": True}),
                                  ("the holding place", "/srv/inbox", {**shop, "slug": "unfiled", "hidden": True}),
                                  ("a slug that is a path", "/srv/inbox", {**shop, "slug": "../shop"}),
                                  ("a slug with a capital", "/srv/inbox", {**shop, "slug": "Shop"})]:
        assert hermes.shared_notes(inbox, False, product) is None, label


def test_a_person_is_known_by_the_peoples_group_board_or_no_board(monkeypatch):
    """The admin is never in the people's group and every person is
    (`divan-person add`): a daemon whose user is in it counts only the
    company's products, whatever its config says about the board."""
    import grp
    import pwd
    from types import SimpleNamespace

    monkeypatch.undo()                                     # the real `among_people`, on stand-in groups
    me = pwd.getpwuid(os.getuid()).pw_name
    groups = {"divanpeople": [me, "mira"], "studio": ["mira"]}

    def getgrnam(name):
        if name not in groups:
            raise KeyError(name)
        return SimpleNamespace(gr_mem=groups[name])
    monkeypatch.setattr(grp, "getgrnam", getgrnam)
    assert hermes.among_people("divanpeople") is True
    assert hermes.among_people("studio") is False and hermes.among_people("nobody-here") is False


def test_the_inbox_is_read_from_the_config_and_kept_by_a_save(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    Config().save()
    assert "memory_inbox" not in config.CONFIG_PATH.read_text() and Config.load().memory_inbox == ""
    config.CONFIG_PATH.write_text('memory_inbox = "inbox/memory"\n')
    assert Config.load().memory_inbox == "", "a relative path is no inbox"
    config.CONFIG_PATH.write_text('memory_inbox = "/srv/inbox/memory"\n')
    cfg = Config.load()
    assert cfg.memory_inbox == "/srv/inbox/memory"
    cfg.save()
    assert Config.load().memory_inbox == "/srv/inbox/memory"
    # written under a running daemon (`divan-person inbox`): followed, and a save keeps it
    running = Config.load()
    config.CONFIG_PATH.write_text('memory_inbox = "/srv/other"\n')
    os.utime(config.CONFIG_PATH, (1, 1))
    running.save()
    assert running.memory_inbox == "/srv/other" and Config.load().memory_inbox == "/srv/other"


# ── 3. what the tool refuses ────────────────────────────────────────────────

@pytest.fixture
def host(tmp_path, monkeypatch):
    """The review's server, as it runs a memory review of a chat on `shop`."""
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setenv(hermes_host.REVIEW_ENV, "memory")
    monkeypatch.setenv(hermes_host.NOTES_ENV, json.dumps({"inbox": str(inbox), "product": "shop", "name": "Shop"}))
    return inbox


def _note(topic, text=TEXT) -> dict:
    return json.loads(hermes_host.call("shared_note", {"topic": topic, "text": text}))


@pytest.mark.parametrize("topic", ["../escape", "a/b", "/etc/passwd", "a\\b", "..", "notes..md", "x/../../y"])
def test_a_topic_that_is_a_path_is_refused(host, topic):
    got = _note(topic)
    assert got["success"] is False and "Nothing was written" in got["error"]
    assert list(host.rglob("*")) == []
    assert not (host.parent / "escape.md").exists()


def test_a_note_over_the_limit_is_refused_and_one_at_it_is_not(host):
    at = "x" * (hermes_host.NOTE_MAX_BYTES - 1)            # and its newline
    over = "é" * (hermes_host.NOTE_MAX_BYTES // 2)     # two bytes each: over in bytes, not in letters
    got = _note("Long", over)
    assert got["success"] is False and str(hermes_host.NOTE_MAX_BYTES) in got["error"]
    assert list(host.rglob("*.md")) == []
    assert _note("Long", at)["success"] is True
    assert [p.stat().st_size for p in host.rglob("*.md")] == [hermes_host.NOTE_MAX_BYTES]


def test_a_linked_product_folder_is_never_followed(host, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (host / "shop").symlink_to(elsewhere, target_is_directory=True)
    got = _note("Payment retries")
    assert got["success"] is False and "link" in got["error"]
    assert list(elsewhere.iterdir()) == [] and (host / "shop").is_symlink()


def test_a_product_that_is_a_file_and_a_link_at_the_notes_name_are_not_written_through(host, tmp_path):
    (host / "shop").write_text("not a folder")
    assert _note("Deploys")["success"] is False
    (host / "shop").unlink()
    (host / "shop").mkdir()
    victim = tmp_path / "victim"
    victim.write_text("keep")
    name = f"{hermes_host.note_author()}-{time.strftime('%Y-%m-%d')}-deploys.md"
    (host / "shop" / name).symlink_to(victim)
    got = _note("Deploys", "Deploys run at noon.")
    assert got["success"] is True and got["note"] == name[:-3] + "-2.md"
    assert victim.read_text() == "keep"


def test_a_second_note_on_the_same_topic_the_same_day_is_a_new_file(host):
    first, second = _note("Deploys", "Deploys run at noon."), _note("Deploys", "And never on Friday.")
    assert first["success"] and second["success"]
    assert second["note"] == first["note"][:-3] + "-2.md"
    assert (host / "shop" / first["note"]).read_text() == "Deploys run at noon.\n"
    assert (host / "shop" / second["note"]).read_text() == "And never on Friday.\n"


@pytest.mark.parametrize("label,topic,text", [
    ("an empty note", "Deploys", "   \n"),
    ("a topic with no letter here", "!!!", TEXT),
    ("a topic that is a whole paragraph", "word " * 40, TEXT),
    ("a key", "Keys", "The deploy key is sk-ant-api03-" + "a" * 40),
    # in two parts, so that this file does not look like it carries one
    ("a private key", "Keys", "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nabc\n-----END OPENSSH " + "PRIVATE KEY-----"),
    ("not text", "Deploys", ["a list"]),
])
def test_what_else_is_refused(host, label, topic, text):
    got = _note(topic, text)
    assert got["success"] is False, label
    assert list(host.rglob("*")) == []


def test_a_topic_becomes_a_plain_file_name():
    assert hermes_host.topic_slug("Payment retries: why?") == "payment-retries-why"
    assert hermes_host.topic_slug("Café menu") == "cafe-menu"
    assert len(hermes_host.topic_slug("long " * 30)) <= hermes_host.TOPIC_SLUG_MAX


def test_every_shared_secret_sample_is_refused_in_a_note(host):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from secret_samples import SECRET_SAMPLES

    for label, text, _value in SECRET_SAMPLES:
        assert hermes_host.KEY_SHAPES.search(text), label
        got = _note("Keys", text)
        assert got["success"] is False, label
    assert list(host.rglob("*")) == []
