import asyncio

from divan import ustabasi
from divan.config import Config
from divan.server import Server


def _ticket(i, status, finished):
    return {"id": i, "status": status, "finished_at": finished, "updated_at": finished,
            "goal": "x" * 1000}


def test_open_tickets_all_go_and_only_the_newest_closed_ones():
    tickets = ([_ticket(i, "done", float(i)) for i in range(100)]
               + [_ticket(200, "blocked", None), _ticket(201, "running", None),
                  _ticket(202, "cancelled", 500.0), _ticket(203, "failed", 1.0)])
    out = ustabasi.trim_closed({"available": True, "tickets": tickets, "queue": {}}, 5)
    ids = [t["id"] for t in out["tickets"]]
    assert {200, 201, 203} <= set(ids)
    assert sorted(i for i in ids if i < 200 or i == 202) == [96, 97, 98, 99, 202]
    assert out["closed_total"] == 101
    assert out["queue"] == {} and out["available"] is True


def test_a_bad_limit_is_the_default():
    tickets = [_ticket(i, "done", float(i)) for i in range(50)]
    out = ustabasi.trim_closed({"tickets": tickets}, "lots")
    assert len(out["tickets"]) == ustabasi.CLOSED_LIMIT


def test_the_wall_request_is_trimmed(monkeypatch):
    # 29 Nov 2026: 714 tickets in full were 6.7 MB, and the phone was dropped
    # as a slow client while it read them.
    tickets = [_ticket(i, "done", float(i)) for i in range(700)] + [_ticket(900, "blocked", None)]

    async def queue(self, git=True):
        return {"available": True, "tickets": tickets, "queue": {}}
    monkeypatch.setattr(Server, "_mirrored_queue", queue)
    out = asyncio.run(Server(Config.load()).h_ustabasi_list(None, {}))
    assert len(out["tickets"]) == ustabasi.CLOSED_LIMIT + 1
    assert out["tickets"][-1]["id"] == 900
