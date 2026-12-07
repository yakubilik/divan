"""The computer's own account can install an agent that carries skills.

It was refused (`needs_own_account`), because the tool looks for skills in its
settings folder and for this account that folder is the person's own. A
computer with no added account, which is every computer on its first day, then
had no way to get Hermes at all. The skills go into a plugin folder of this
app's instead, and only a chat that runs an agent is handed it.
"""
import json

import pytest

from divan import agents
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider

SRC = agents._BY_ID["hermes"]


def _own_account(monkeypatch, tmp_path):
    monkeypatch.setattr(agents, "DEFAULT_AGENTS", tmp_path / "default" / "agents")
    monkeypatch.setattr(agents, "DEFAULT_PLUGIN", tmp_path / "default" / "plugin")
    monkeypatch.setattr(agents, "machine_home", lambda provider: tmp_path / "machine")
    monkeypatch.setattr(agents, "_tree", lambda repo, branch="main": [
        "hermes-CCC-master/skills/arxiv/SKILL.md", "hermes-CCC-master/skills/docker/SKILL.md"])
    monkeypatch.setattr(agents, "_get", lambda url, **k: b"---\nname: x\ndescription: y\n---\nbody\n")


def _options(tmp_path, **kw):
    async def emit(*a, **k):
        pass
    cfg = ProviderConfig(model="sonnet", effort=None, perm_mode="bypass", cwd=str(tmp_path),
                         session_id=None, **kw)
    return ClaudeProvider(cfg, emit, None)._options()


def test_it_installs_without_touching_the_persons_own_settings(monkeypatch, tmp_path):
    _own_account(monkeypatch, tmp_path)
    r = agents.install_bundle(SRC, None)
    plugin = tmp_path / "default" / "plugin"
    assert r["skills"] == 2 and not r["missing"]
    assert (plugin / "skills" / "arxiv" / "SKILL.md").is_file()
    assert json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())["name"] == agents.PLUGIN_NAME
    assert not (tmp_path / "machine").exists()
    found = agents.find("hermes", None)
    assert found and found["name"] == "hermes"
    # the list names each skill the way the tool will, plugin first
    assert "divan:arxiv, divan:docker" in agents.body(found["path"])


def test_an_account_of_its_own_still_lists_plain_names(monkeypatch, tmp_path):
    _own_account(monkeypatch, tmp_path)
    home = tmp_path / "acc"
    home.mkdir()
    agents.install_bundle(SRC, str(home))
    assert "arxiv, docker" in agents.body(str(home / "agents" / "hermes.md"))
    assert agents.default_plugin() is None


def test_only_an_agents_chat_on_that_account_is_handed_the_plugin(monkeypatch, tmp_path):
    _own_account(monkeypatch, tmp_path)
    assert agents.default_plugin() is None
    assert not _options(tmp_path, agent_prompt="You are Hermes").plugins
    agents.install_bundle(SRC, None)
    plugin = str(tmp_path / "default" / "plugin")
    assert _options(tmp_path, agent_prompt="You are Hermes").plugins == [{"type": "local", "path": plugin}]
    assert not _options(tmp_path).plugins
    assert not _options(tmp_path, agent_prompt="You are Hermes", account_home=str(tmp_path / "acc")).plugins


def test_a_new_computer_gets_hermes_once(monkeypatch, tmp_path):
    _own_account(monkeypatch, tmp_path)
    assert agents.install_starters() == ["hermes"]
    assert agents.find("hermes", None)
    # removed by the person: not handed back at the next start
    assert agents.uninstall("hermes", None)
    assert agents.install_starters() == []
    assert agents.find("hermes", None) is None


def test_a_failed_download_is_tried_again(monkeypatch, tmp_path):
    _own_account(monkeypatch, tmp_path)

    def down(url, **k):
        raise OSError("no network")
    monkeypatch.setattr(agents, "_get", down)
    assert agents.install_starters() == []
    monkeypatch.setattr(agents, "_get", lambda url, **k: b"---\nname: x\ndescription: y\n---\nbody\n")
    assert agents.install_starters() == ["hermes"]


def test_hermes_already_there_is_left_alone(monkeypatch, tmp_path):
    _own_account(monkeypatch, tmp_path)
    mine = tmp_path / "default" / "agents" / "hermes.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("---\nname: hermes\ndescription: mine\n---\nmine\n", encoding="utf-8")
    assert agents.install_starters() == []
    assert agents.body(str(mine)) == "mine"


@pytest.mark.parametrize("links", ["root", "children", "file"])
def test_install_takes_ownership_only_of_replaced_shared_files(monkeypatch, tmp_path, links):
    _own_account(monkeypatch, tmp_path)
    shared, home, other = (tmp_path / name for name in ("shared", "account", "other"))
    for name in ("arxiv", "untouched"):
        skill = shared / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("Shared skill")
        (skill / "helper.py").write_text("# Shared helper\n")
    (shared / "agents").mkdir()
    for name in ("hermes", "untouched"):
        (shared / "agents" / f"{name}.md").write_text("Shared agent")
    for root in (home, other):
        root.mkdir()
        for folder in ("skills", "agents"):
            if links == "root" or root == other:
                (root / folder).symlink_to(shared / folder, target_is_directory=True)
            else:
                (root / folder).mkdir()
                for child in (shared / folder).iterdir():
                    dest = root / folder / child.name
                    if child.is_dir() and links == "file":
                        dest.mkdir()
                        for item in child.iterdir():
                            (dest / item.name).symlink_to(item)
                    else:
                        dest.symlink_to(child, target_is_directory=child.is_dir())
    agents.install_bundle(SRC, str(home))
    assert (home / "skills/arxiv/SKILL.md").read_text().endswith("body\n")
    assert not (home / "skills/arxiv").is_symlink()
    assert not (home / "skills/arxiv/SKILL.md").is_symlink()
    assert (home / "skills/arxiv/helper.py").read_text() == "# Shared helper\n"
    assert not (home / "agents/hermes.md").is_symlink()
    for root in (shared, other):
        assert (root / "skills/arxiv/SKILL.md").read_text() == "Shared skill"
        assert (root / "agents/hermes.md").read_text() == "Shared agent"
    assert (home / "skills/untouched/SKILL.md").read_text() == "Shared skill"


def test_single_agent_install_replaces_the_link_not_the_shared_file(monkeypatch, tmp_path):
    _own_account(monkeypatch, tmp_path)
    monkeypatch.setitem(agents._BY_ID, "fixture", {"repo": "fixture/agents"})
    shared = tmp_path / "shared.md"
    shared.write_text("Shared agent")
    home = tmp_path / "account"
    (home / "agents").mkdir(parents=True)
    (home / "agents/x.md").symlink_to(shared)
    agents.install("fixture:main/x.md", str(home))
    assert shared.read_text() == "Shared agent"
    assert not (home / "agents/x.md").is_symlink()
    assert (home / "agents/x.md").read_text().endswith("body\n")


def test_a_sign_in_added_later_finds_the_computers_hermes(monkeypatch, tmp_path):
    """An account added after Hermes was installed for the computer's own has
    no Hermes of its own; its chats must still be Hermes chats, which the
    daemon recognises as the store's definition."""
    _own_account(monkeypatch, tmp_path)
    monkeypatch.setattr(agents, "ACCOUNTS_DIR", tmp_path)
    agents.install_bundle(SRC, None)
    later = tmp_path / "claude-aa11bb"
    later.mkdir()
    found = agents.find("hermes", str(later))
    assert found and found["path"] == str(tmp_path / "default" / "agents" / "hermes.md")
    assert agents.is_store_bundle(found)
    # its own Hermes, when it has one, comes first
    agents.install_bundle(SRC, str(later))
    assert agents.find("hermes", str(later))["path"] == str(later / "agents" / "hermes.md")
