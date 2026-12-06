"""A peer that does not answer is dialled less and less often, up to a cap, and
from the start again once it answers (fleet.Backoff); what the gateway reads
off the messages it relays to decide whether a socket may be kept for the
browser's next one (fleet.Spares)."""
import json

from divan.fleet import Backoff, answer_id, binds, request_id


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_misses_double_the_wait_up_to_the_cap_and_an_answer_resets_it():
    clock = Clock()
    b = Backoff(clock)
    assert b.wait("pc") == 0
    delays = []
    news = []
    for _ in range(10):
        news.append(b.failed("pc", "peer_unreachable"))
        delays.append(b.wait("pc"))
        clock.now += b.wait("pc")
    assert delays == [2, 4, 8, 16, 32, 64, 120, 120, 120, 120]
    # Going away is news once; every further miss is not.
    assert news == [True] + [False] * 9
    # Due now, and not a moment before.
    assert b.wait("pc") == 0
    clock.now -= 60
    assert b.wait("pc") == 60

    assert b.answered("pc") == 10
    assert b.wait("pc") == 0 and b.misses("pc") == 0
    assert b.answered("pc") == 0          # answering already: nothing to say
    assert b.failed("pc", "peer_unreachable") is True
    assert b.wait("pc") == 2              # from the start again


def test_another_way_of_failing_is_news_and_peers_are_apart():
    clock = Clock()
    b = Backoff(clock)
    assert b.failed("a", "peer_unreachable") is True
    assert b.failed("a", "peer_unreachable") is False
    assert b.failed("a", "peer_refused") is True
    assert b.wait("b") == 0 and b.misses("b") == 0
    assert b.misses("a") == 3


def test_ids_are_read_the_way_a_daemon_writes_them():
    assert request_id(json.dumps({"id": 7, "type": "hello"})) == "7"
    assert request_id(json.dumps({"id": "r1", "type": "hello"})) == '"r1"'
    assert request_id(json.dumps({"type": "hello"})) is None
    assert request_id("[1]") is None and request_id("not json") is None
    assert request_id(json.dumps({"id": True})) is None
    for rid in (7, "r1"):
        answer = json.dumps({"id": rid, "type": "ok", "data": {"x": "y" * 100000}}, ensure_ascii=False)
        assert answer_id(answer) == request_id(json.dumps({"id": rid}))
    event = json.dumps({"seq": 3, "chat_id": None, "event": "host.status", "data": {"id": 7}})
    assert answer_id(event) is None


def test_requests_that_tie_something_to_the_socket():
    assert binds(json.dumps({"id": 1, "type": "term.open"}))
    assert binds(json.dumps({"id": 1, "type": "account.login"}))
    assert binds(json.dumps({"id": 1, "type": "screen.input", "data": {"kind": "down"}}))
    assert not binds(json.dumps({"id": 1, "type": "chat.list"}))
    assert not binds("nonsense")
