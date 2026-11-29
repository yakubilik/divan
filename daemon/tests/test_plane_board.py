"""A product's board is a Plane page: where it opens is worked out from config."""
import asyncio

from divan.config import Config
from divan.server import Server


def cfg(plane):
    c = Config()
    c.plane = plane
    return c


def test_a_mapped_product_opens_its_plane_project():
    c = cfg({"url": "http://thinkpad:8090/", "workspace": "skola", "projects": {"divan": "p1"}})
    assert c.plane_url("divan") == "http://thinkpad:8090/skola/projects/p1/issues/"


def test_an_unmapped_product_opens_the_workspace_project_list():
    c = cfg({"url": "http://thinkpad:8090", "workspace": "skola"})
    assert c.plane_url("babysee") == "http://thinkpad:8090/skola/projects/"


def test_no_plane_is_no_board():
    assert cfg({}).plane_url("divan") == ""
    assert cfg({"url": "http://thinkpad:8090"}).plane_url("divan") == ""


def test_only_http_goes_into_a_web_view():
    assert cfg({"url": "javascript:alert(1)", "workspace": "x"}).plane_url("divan") == ""
    assert cfg({"url": "file:///etc/passwd", "workspace": "x"}).plane_url("divan") == ""


def test_a_computer_says_where_its_own_board_is_whatever_products_it_has(monkeypatch):
    # 29 Nov 2026: a computer given a workspace of its own and no product yet
    # showed "No board", because the only board links were the products'.
    # [plane] is read off the file on every snapshot, so it is written there.
    import tomllib

    import tomli_w
    from divan.config import CONFIG_PATH

    async def no_queue(self, git=True):
        return {}
    monkeypatch.setattr(Server, "_mirrored_queue", no_queue)
    c = Config.load()
    before = CONFIG_PATH.read_text()
    try:
        raw = tomllib.loads(before)
        raw["plane"] = {"url": "http://thinkpad:8090", "workspace": "navi"}
        CONFIG_PATH.write_text(tomli_w.dumps(raw))
        snap = asyncio.run(Server(c).h_divan_snapshot(None, {}))
    finally:
        CONFIG_PATH.write_text(before)
    assert snap["plane"] == "http://thinkpad:8090/navi/projects/"


def test_a_projects_setting_that_is_not_a_table_is_no_project():
    c = cfg({"url": "http://thinkpad:8090", "workspace": "skola", "projects": "x"})
    assert c.plane_url("divan") == "http://thinkpad:8090/skola/projects/"
