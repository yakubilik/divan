"""A description this app wrote itself is named, so the clients can show it in
the reader's language; one the owner wrote or changed is shown as written."""
from divan import agents


def _agent(home, name, description):
    d = home / "agents"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\nprompt\n", encoding="utf-8")
    return agents._one(d / f"{name}.md", "user")


def test_the_store_agents_own_description_is_named(tmp_path):
    about = agents._BY_ID["hermes"]["about"]
    assert _agent(tmp_path, "hermes", about)["about_id"] == "hermes"


def test_a_description_the_owner_changed_is_not(tmp_path):
    assert _agent(tmp_path, "hermes", "Answers my mail.")["about_id"] is None
    assert _agent(tmp_path, "blank", "")["about_id"] is None


def test_the_creator_is_named():
    assert agents.builtin(None)["about_id"] == "creator"
    assert agents.stock_about(agents.builtin(None)["description"]) == "creator"
