"""A sign-in held as signed out after a refused turn comes back.

13 Nov 2026: both signed-in Claude accounts were refused once at 11:19 and
held for six hours; every new chat failed. On a Mac the claude CLI keeps its
credentials in the keychain, so the hold never saw a sign-in again either.
"""
import subprocess
import time

from divan import accounts as acct


def _account(tmp_path):
    return acct.Account(id="claude-x", label="x", provider="claude", home=str(tmp_path))


def test_a_passing_refusal_is_held_for_half_an_hour_at_most(tmp_path, monkeypatch):
    monkeypatch.setattr(acct.sys, "platform", "linux")
    a = _account(tmp_path)
    a.auth_failed_at = time.time() - 31 * 60
    assert not acct.auth_broken(a)


def test_signing_in_again_into_the_keychain_lifts_the_hold(tmp_path, monkeypatch):
    failed = time.time() - 60
    written = time.strftime("%Y%m%d%H%M%S", time.gmtime(failed + 30))
    out = f'    "mdat"<timedate>=0x00  "{written}Z\\000"\n'
    monkeypatch.setattr(acct.sys, "platform", "darwin")
    monkeypatch.setattr(acct.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    a = _account(tmp_path)
    a.auth_failed_at = failed
    assert not acct.auth_broken(a)


def test_a_subscription_past_due_moves_the_turn_like_a_lost_sign_in():
    """14 Nov 2026 14:28-18:44: 14 turns in nine chats failed with this line on one
    account and none moved to the next one; a chat retried it seven times in ten minutes."""
    from divan.providers.base import is_auth_failure
    said = ("Claude Code can't use your Claude subscription, usually because a payment is past due · "
            "Pay or renew at https://claude.ai/settings/billing (if you just paid, try again shortly)")
    assert is_auth_failure(said)
    assert not is_auth_failure("You've hit your 5-hour limit · resets 12am")


# 26 Dec 2026: a revoked token still read as "logged in"; the half-hour hold
# forgot each refusal and nearly every new chat started on it.
H = 3600


def _refused(a, at):
    """What `Server._live_account` does to a sign-in a turn was refused on."""
    a.auth_failed_at = at


def _held_account(tmp_path, monkeypatch, written=None):
    monkeypatch.setattr(acct, "_cred_written_at", lambda _: written[0] if written else None)
    return _account(tmp_path)


def test_a_first_refusal_is_held_for_half_an_hour(tmp_path, monkeypatch):
    a = _held_account(tmp_path, monkeypatch)
    _refused(a, 0)
    assert acct.auth_broken(a, 29 * 60)
    assert not acct.auth_broken(a, 31 * 60)


def test_a_second_refusal_in_a_row_is_held_for_six_hours_then_tried_again(tmp_path, monkeypatch):
    a = _held_account(tmp_path, monkeypatch, written=[-10])
    _refused(a, 0)
    assert not acct.auth_broken(a, 31 * 60)
    _refused(a, H)
    assert acct.auth_broken(a, H + 31 * 60)
    assert acct.auth_broken(a, H + 5.9 * H)
    assert not acct.auth_broken(a, H + 6.1 * H)
    assert a.auth_failed_at is None


def test_credentials_written_after_the_failure_make_the_next_refusal_a_first_one(tmp_path, monkeypatch):
    written = [-10]
    a = _held_account(tmp_path, monkeypatch, written)
    _refused(a, 0)
    assert not acct.auth_broken(a, 31 * 60)
    written[0] = 40 * 60            # signed in again, or a refresh got through
    _refused(a, H)
    assert acct.auth_broken(a, H + 29 * 60)
    assert not acct.auth_broken(a, H + 31 * 60)


def test_credentials_written_during_a_hold_clear_it_at_once_and_start_over(tmp_path, monkeypatch):
    written = [-10]
    a = _held_account(tmp_path, monkeypatch, written)
    _refused(a, 0)
    assert not acct.auth_broken(a, 31 * 60)
    _refused(a, H)
    assert acct.auth_broken(a, H + 60)
    written[0] = H + 120
    assert not acct.auth_broken(a, H + 180)
    _refused(a, 2 * H)
    assert not acct.auth_broken(a, 2 * H + 31 * 60)


def test_a_new_sign_in_through_divan_makes_the_next_refusal_a_first_one(tmp_path, monkeypatch):
    a = _held_account(tmp_path, monkeypatch)
    _refused(a, 0)
    assert not acct.auth_broken(a, 31 * 60)
    _refused(a, H)
    monkeypatch.setattr(acct, "check_api_key", lambda *_: (True, ""))
    monkeypatch.setattr(acct, "refresh", lambda acc: acc)
    signed, ok, _ = acct.login_with_key(a, "sk-ant-api03-" + "x" * 20)
    assert ok and signed.auth_failed_at is None and not acct.auth_broken(signed, H + 60)
    _refused(signed, 2 * H)
    assert not acct.auth_broken(signed, 2 * H + 31 * 60)


def test_a_turn_that_worked_makes_the_next_refusal_a_first_one(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from divan.server import Server
    a = _held_account(tmp_path, monkeypatch)
    _refused(a, 0)
    assert not acct.auth_broken(a, 31 * 60)
    srv = SimpleNamespace(accounts={a.id: a}, outbox={}, cfg=SimpleNamespace(office=False),
                          talk=SimpleNamespace(observe=lambda e: None), _presence=False,
                          db=SimpleNamespace(get_chat=lambda cid: {"account_id": a.id}))
    import asyncio
    asyncio.run(Server.broadcast(srv, {"event": "turn.done", "chat_id": "c1", "data": {"stopped": True}}))
    assert a.auth_lapsed_at == 0    # a stopped turn says nothing about the sign-in
    asyncio.run(Server.broadcast(srv, {"event": "turn.done", "chat_id": "c1", "data": {"num_turns": 1}}))
    _refused(a, H)
    assert acct.auth_broken(a, H + 29 * 60)
    assert not acct.auth_broken(a, H + 31 * 60)
