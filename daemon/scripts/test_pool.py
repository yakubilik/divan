#!/usr/bin/env python3
"""Several sign-ins of one tool, driven as one. No model turns, no network.

    python scripts/test_pool.py

Two halves, and they fail differently:

  1. Reading a plan. A window at 99% blocks the account; the same reading
     after the window has reset does not, and an account with pay-as-you-go
     on is not blocked at all unless the user said never to use it. Get this
     wrong in the safe direction and the pool never moves; get it wrong the
     other way and it moves every chat off a perfectly good account.
  2. Moving a chat. Between turns it is free. Mid-turn it means interrupting,
     rebinding, and handing the next sign-in the chat's own transcript —
     without losing what was queued behind the turn and without telling the
     phone the turn is done when it is still going.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import accounts as acct                     # noqa: E402
from divan.accounts import Account                    # noqa: E402
from divan.config import Config                       # noqa: E402
from divan import pool as poolmod                      # noqa: E402
from divan.db import DB                               # noqa: E402
from divan.pool import Pool, Settings                 # noqa: E402
from divan.providers.base import TurnResult           # noqa: E402
from divan.server import Server                       # noqa: E402
from divan import usage as usagemod                    # noqa: E402

# Nothing here ever asks the real service, or reads a real sign-in's token: a
# scenario that wants an answer from it puts its own stub in place.
usagemod.read = lambda a: []
from divan.session import (                           # noqa: E402
    HANDOVER_NOTE, REVIVE_MAX, REVIVE_PROMPT, ChatSession)

from testkit import make_checks

failures, check = make_checks()
HOUR = 3600


# ── reading a plan ─────────────────────────────────────────────────────────
def window(name: str, util: float, *, resets_in: float = HOUR, status: str = "allowed",
           overage: str | None = None, at: float | None = None) -> dict:
    now = time.time()
    row = {"window": name, "status": status, "utilization": util,
           "resets_at": now + resets_in, "at": at if at is not None else now}
    if overage is not None:
        row["overage_status"] = overage
    return row


def paying(row: dict) -> dict:
    """A row of a turn's report that paid usage is covering sends, stamped
    the way the server stamps one as it arrives."""
    return dict(row, is_using_overage=True,
                using_overage_until=poolmod.spending_ends([row], time.time()))


def make_pool(limits: dict[str, list[dict]], accounts: dict | None = None, **settings) -> Pool:
    accounts = accounts or {
        "default-claude": Account(id="default-claude", provider="claude", label="this computer",
                                  logged_in=True),
        "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2",
                          created_at=2, logged_in=True),
        "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3",
                          created_at=3, logged_in=True),
    }
    return Pool(Settings.from_dict(settings), lambda: accounts, lambda k: limits.get(k, []))


def scenario_reading() -> None:
    print("\nreading a plan")

    p = make_pool({"acct-2": [window("five_hour", 0.5)]})
    check(not p.state("acct-2", "claude").blocked, "half a window is not a limit")

    p = make_pool({"acct-2": [window("five_hour", 0.99)]})
    st = p.state("acct-2", "claude")
    check(st.blocked and st.window == "five_hour", "99% of the five-hour window blocks",
          f"blocked={st.blocked} window={st.window}")

    p = make_pool({"acct-2": [window("seven_day", 0.4), window("five_hour", 1.0,
                                                               status="rejected")]})
    check(p.state("acct-2", "claude").blocked, "one full window is enough")

    # The same reading, taken before the window it describes rolled over.
    p = make_pool({"acct-2": [window("five_hour", 1.0, resets_in=-60, status="rejected")]})
    check(not p.state("acct-2", "claude").blocked,
          "a window that has since reset stops counting")

    # Percentages instead of fractions — the CLI has reported both.
    p = make_pool({"acct-2": [window("five_hour", 99.0)]})
    check(p.state("acct-2", "claude").blocked, "99 reads as 99%, not as 9900%")

    # The windows are not alike, so they do not share a line. The five-hour one
    # refills several times a day — stopping early there costs a couple of
    # hours; 5% of a weekly window is most of a working day.
    both = {"acct-2": [window("five_hour", 0.96), window("seven_day", 0.96)]}
    st = make_pool(both).state("acct-2", "claude")
    check(st.blocked and st.window == "five_hour",
          "96% is over the five-hour line", f"blocked={st.blocked} window={st.window}")
    check(not make_pool({"acct-2": [window("seven_day", 0.96)]}).state("acct-2", "claude").blocked,
          "…and the same number on a weekly window is nowhere near its own")
    check(make_pool({"acct-2": [window("seven_day", 0.995)]}).state("acct-2", "claude").blocked,
          "the weekly line is 99%")
    check(make_pool({"acct-2": [window("seven_day_opus", 0.995)]}).state("acct-2", "claude").blocked,
          "a window nobody named falls back to the general line")
    check(not make_pool({"acct-2": [window("five_hour", 0.96)]},
                        thresholds={"five_hour": 0.99}).state("acct-2", "claude").blocked,
          "and the lines are the user's to move")

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from claude_limit_cases import limit_cases
    now_t = time.time()
    for case in limit_cases(now_t):
        st_case = make_pool({"acct-2": case["windows"]}, **case["pool"]).state("acct-2", "claude", now_t)
        check(st_case.blocked is case["pool_blocked"], f"shared case {case['name']} in pool",
              f"blocked={st_case.blocked} want={case['pool_blocked']}")

    # Two windows spent: free when the last of them rolls over, not the first.
    now = time.time()
    two = make_pool({"acct-2": [window("five_hour", 1.0, status="rejected", resets_in=600),
                                window("seven_day", 1.0, status="rejected", resets_in=3 * 24 * HOUR)]})
    st = two.state("acct-2", "claude", now)
    check(st.blocked and st.until is not None and abs(st.until - (now + 3 * 24 * HOUR)) < 5,
          "two spent windows block until the later one rolls over", f"until={st.until}")
    check(two.state("acct-2", "claude", now + 1200).blocked,
          "…so the five-hour one rolling over does not free it")
    check(not two.state("acct-2", "claude", now + 3 * 24 * HOUR + 60).blocked,
          "…and it is free once both have")
    st = make_pool({"acct-2": [window("five_hour", 1.0, status="rejected", resets_in=600),
                               dict(window("seven_day", 1.0, status="rejected"), resets_at=None)]}
                   ).state("acct-2", "claude", now)
    check(st.blocked and st.until is None, "a spent window with no known reset means no known end",
          f"until={st.until}")

    p = make_pool({"acct-2": []})
    st = p.state("acct-2", "claude")
    check(st.unknown and not st.blocked, "an account nobody has run is not assumed full")

    # Pay-as-you-go carries the account past the plan.
    rows = [window("five_hour", 1.0, status="rejected", overage="allowed")]
    st = make_pool({"acct-2": rows}).state("acct-2", "claude")
    check(not st.blocked and st.on_overage, "overage keeps a spent plan in play",
          f"blocked={st.blocked} on_overage={st.on_overage}")

    st = make_pool({"acct-2": rows}, use_overage="never").state("acct-2", "claude")
    check(st.blocked, "…unless the user said never to spend it")

    # Overage that is switched off on the account's own billing page.
    rows = [dict(window("five_hour", 1.0, status="rejected", overage="rejected"),
                 overage_disabled_reason="not_enabled")]
    check(make_pool({"acct-2": rows}).state("acct-2", "claude").blocked,
          "overage that is not available rescues nothing")

    # The allowance itself running out.
    rows = [window("five_hour", 1.0, status="rejected", overage="allowed"),
            window("overage", 1.0, status="rejected")]
    check(make_pool({"acct-2": rows}).state("acct-2", "claude").blocked,
          "a spent overage allowance is not a rescue either")


def scenario_expiry() -> None:
    """When a sign-in itself runs out, which is not a plan window running out."""
    print("\nwhen the sign-in runs out")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "acct"
        home.mkdir()
        acc = Account(id="a1", provider="claude", label="mira", home=str(home))
        check(acct.sign_in_expiry(acc) is None, "a sign-in with nothing written down has no date")

        ends = time.time() + 12 * 86_400
        (home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
            "accessToken": "short-lived", "refreshToken": "long-lived",
            "expiresAt": int((time.time() + 3600) * 1000),
            "refreshTokenExpiresAt": int(ends * 1000),
        }}))
        read = acct.sign_in_expiry(acc)
        check(read is not None and abs(read - ends) < 1,
              "the sign-in's own end is read, not the token it renews by itself",
              f"{read} vs {ends}")

        (home / ".credentials.json").write_text("{ this is not json")
        check(acct.sign_in_expiry(acc) is None, "a file that cannot be read says nothing")
        (home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
            "refreshTokenExpiresAt": 0}}))
        check(acct.sign_in_expiry(acc) is None, "…and neither does a zero")

        keyed = Account(id="a2", provider="claude", label="key", home=str(home),
                        api_key="sk-x")
        check(acct.sign_in_expiry(keyed) is None, "a key has no end")
        check(acct.sign_in_expiry(Account(id="a3", provider="codex", label="c",
                                          home=str(home))) is None,
              "and codex keeps its own inside the token, which is not opened")
        check("expires_at" in acc.public(), "the date goes on the wire for the panel to warn with")


def scenario_quota() -> None:
    """What the machine has left, as one figure — the question every screen that
    counts agents is actually asking. Three sign-ins, so that "the best of them"
    is not the same as "the only one"."""
    print("\nthe machine's quota")

    p = make_pool({"acct-2": [window("five_hour", 0.36, resets_in=4 * HOUR)],
                   "acct-3": [window("five_hour", 0.80, resets_in=HOUR)]})
    q = p.quota()
    check(abs((q["left"] or 0) - 0.64) < 1e-6, "what is left is the roomiest sign-in's",
          repr(q))
    check(q["accounts"] == 3 and q["blocked"] == 0 and not q["spent"],
          "with nothing blocked and nothing spent", repr(q))
    check(q["resets_at"] is not None and abs(q["resets_at"] - (time.time() + 4 * HOUR)) < 5,
          "and the clock beside it is that same sign-in's window, not another's",
          repr(q))

    p = make_pool({"acct-2": [window("five_hour", 1.0, status="rejected",
                                     resets_in=4 * HOUR)],
                   "acct-3": [window("five_hour", 1.0, status="rejected",
                                     resets_in=2 * HOUR)],
                   "default-claude": [window("five_hour", 1.0, status="rejected",
                                             resets_in=3 * HOUR)]})
    q = p.quota()
    check(q["spent"] and q["left"] == 0.0 and q["blocked"] == 3,
          "every sign-in full is a machine that cannot start an agent", repr(q))
    check(q["resets_at"] is not None and abs(q["resets_at"] - (time.time() + 2 * HOUR)) < 5,
          "…and the first one back is when it can again", repr(q))

    # The share left and its clock are one window's: the weekly at 80% is the
    # fullest, so its reset is the time beside the 20%, not the five-hour one's.
    p = make_pool({"acct-2": [window("five_hour", 0.05, resets_in=HOUR),
                              window("seven_day", 0.80, resets_in=4 * 24 * HOUR)]},
                  accounts={"acct-2": Account(id="acct-2", provider="claude", label="second",
                                              home="/tmp/a2", logged_in=True)})
    q = p.quota()
    check(abs((q["left"] or 0) - 0.2) < 1e-6 and q["resets_at"] is not None
          and abs(q["resets_at"] - (time.time() + 4 * 24 * HOUR)) < 5,
          "what is left and when it goes back up belong to the same window", repr(q))

    # A spent machine comes back when its first sign-in is free of every
    # window, not when one of two spent windows rolls over.
    p = make_pool({"acct-2": [window("five_hour", 1.0, status="rejected", resets_in=600),
                              window("seven_day", 1.0, status="rejected", resets_in=3 * 24 * HOUR)]},
                  accounts={"acct-2": Account(id="acct-2", provider="claude", label="second",
                                              home="/tmp/a2", logged_in=True)})
    q = p.quota()
    check(q["spent"] and q["resets_at"] is not None
          and abs(q["resets_at"] - (time.time() + 3 * 24 * HOUR)) < 5,
          "a machine spent on two windows is back when the later one rolls over", repr(q))

    # The built-in sign-ins of tools nobody signed into, and a key that bills
    # per call, are no room: with every signed-in subscription full the
    # machine is spent.
    full = {"acct-2": [window("five_hour", 1.0, status="rejected", resets_in=2 * HOUR)]}
    accounts = {
        "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2",
                          logged_in=True),
        "default-codex": Account(id="default-codex", provider="codex", label="this computer"),
        "default-gemini": Account(id="default-gemini", provider="gemini", label="this computer"),
        "key": Account(id="key", provider="claude", label="key", home="/tmp/k", api_key="sk-dummy",
                       plan="api", logged_in=True),
    }
    q = make_pool(full, accounts=accounts).quota()
    check(q["spent"] and q["left"] == 0.0 and q["accounts"] == 1
          and abs((q["resets_at"] or 0) - (time.time() + 2 * HOUR)) < 5,
          "signed-out built-in sign-ins and metered keys do not keep a spent machine from being spent",
          repr(q))
    accounts["default-codex"].logged_in = True
    q = make_pool(full, accounts=accounts).quota()
    check(not q["spent"] and q["accounts"] == 2,
          "…while a signed-in Codex sign-in is room the machine has", repr(q))

    # A machine nobody has run anything on. The tool only measures while a turn
    # is running, so there is nothing to report — which is not a full plan and
    # not an empty one.
    q = make_pool({}).quota()
    check(q["left"] is None and q["unknown"] and not q["spent"],
          "nothing measured is not the same as nothing left", repr(q))

    # One sign-in spent, one with room: the machine has room. That is the pool's
    # own arithmetic — `candidates` would hand the next turn to exactly that
    # account — read out as a figure instead of as a decision.
    p = make_pool({"acct-2": [window("five_hour", 1.0, status="rejected")],
                   "acct-3": [window("five_hour", 0.10)]})
    q = p.quota()
    check(not q["spent"] and q["blocked"] == 1 and abs((q["left"] or 0) - 0.9) < 1e-6,
          "one sign-in with room is a machine with room", repr(q))


def scenario_never_spend() -> None:
    """`use_overage = "never"` is the setting with money behind it.

    The account is allowed to bill past its plan, and the user has said not to.
    There is no flag that makes the CLI refuse — extra usage is an account-level
    setting — so everything strict has to happen here, and late is the same as
    not at all.
    """
    print("\nnever spending past the plan")

    # Nothing about the windows is over the line, but the tool says paid usage
    # is covering sends *right now*. That is the trip wire.
    rows = [paying(window("five_hour", 0.4, overage="allowed"))]
    st = make_pool({"acct-2": rows}, use_overage="never").state("acct-2", "claude")
    check(st.blocked and st.window == "overage",
          "money going out right now blocks, whatever the windows say",
          f"blocked={st.blocked} window={st.window}")
    check(st.spending, "and it is reported as spending, not merely full")

    st = make_pool({"acct-2": rows}).state("acct-2", "claude")
    check(not st.blocked and st.spending,
          "with overage allowed the same reading is shown but not acted on")

    # The flag stays set after the allowance itself is gone; the CLI's own note
    # says to read it with the status rather than alone.
    spent = [paying(window("five_hour", 0.4, overage="rejected"))]
    check(not make_pool({"acct-2": spent}, use_overage="never").state("acct-2", "claude").spending,
          "a flag left set after the allowance ran out is not spending")

    # A margin the size of the coarsest reading this account has produced.
    # Nothing measured yet, so `reserve` stands in for a step.
    near = {"acct-2": [window("seven_day", 0.92)]}
    st = make_pool(near, use_overage="never", threshold=0.99, reserve=0.10).state("acct-2", "claude")
    check(st.blocked and st.margin == 0.10,
          "within one assumed step of the line counts as over it",
          f"blocked={st.blocked} margin={st.margin}")

    st = make_pool(near, threshold=0.99, reserve=0.10).state("acct-2", "claude")
    check(not st.blocked and st.margin == 0,
          "with overage allowed there is nothing to hold plan back against")

    # Once a real step has been seen, that is the margin — bigger or smaller.
    coarse = {"acct-2": [dict(window("seven_day", 0.88), step=0.12)]}
    st = make_pool(coarse, use_overage="never", threshold=0.99, reserve=0.10).state("acct-2", "claude")
    check(st.blocked and st.step == 0.12 and st.margin == 0.12,
          "a measured step wider than the guess widens the margin",
          f"blocked={st.blocked} step={st.step} margin={st.margin}")

    # A "step" far beyond one report is readings far apart, not a turn: it is
    # capped, and one window's step does not hold back another (3 Nov 2026:
    # 0.37 on five_hour locked a 58% account and a 66% week).
    huge = {"acct-2": [dict(window("five_hour", 0.58), step=0.37),
                       dict(window("seven_day_overage_included", 0.66), step=0.01)]}
    st = make_pool(huge, use_overage="never", threshold=0.99, reserve=0.10,
                   thresholds={"five_hour": 0.95}).state("acct-2", "claude")
    check(not st.blocked and abs(st.margin - poolmod.MAX_STEP) < 1e-9,
          "an outsized step is capped and stays in its own window",
          f"blocked={st.blocked} window={st.window} margin={st.margin}")

    fine = {"acct-2": [dict(window("seven_day", 0.94), step=0.02)]}
    st = make_pool(fine, use_overage="never", threshold=0.99, reserve=0.10).state("acct-2", "claude")
    check(st.blocked, "…but a narrow one does not shrink it below the guess")
    check(st.margin == 0.10, "the guess is a floor, not a starting point", str(st.margin))

    # And the margin steers the choice, not just the refusal.
    p = make_pool({"default-claude": [window("seven_day", 0.95)],
                   "acct-2": [window("seven_day", 0.2)]},
                  use_overage="never", threshold=0.99, reserve=0.10)
    check(p.candidates("claude")[0] == "acct-2",
          "a sign-in inside the margin is not offered as somewhere to move to",
          str(p.candidates("claude")))

    # Per account: one sign-in spending past its plan, another never.
    both = {"default-claude": [paying(window("five_hour", 0.4, overage="allowed"))],
            "acct-2": [paying(window("five_hour", 0.4, overage="allowed"))]}
    p = make_pool(both, use_overage="account", overage_by_account={"acct-2": "never"})
    check(not p.state("default-claude", "claude").blocked,
          "the sign-in that is allowed to spend keeps going")
    check(p.state("acct-2", "claude").blocked,
          "the one that is not is stopped, on the same machine at the same moment")
    check(p.state("acct-2", "claude").strict and not p.state("default-claude", "claude").strict,
          "and each says which rule it is under")

    # The report said paid usage was covering sends; its five-hour window has
    # rolled over since, and a reading asked for between turns renewed the
    # row's `at` and `resets_at` and kept the flag. The plan has room again.
    now = time.time()
    rows = [dict(window("five_hour", 0.4, overage="allowed", resets_in=4 * HOUR),
                 is_using_overage=True, using_overage_until=now - HOUR)]
    st = make_pool({"acct-2": rows}, use_overage="never").state("acct-2", "claude")
    check(not st.blocked and not st.spending,
          "paid usage reported once does not block past the window it came with",
          f"blocked={st.blocked} spending={st.spending}")
    rows = [paying(window("five_hour", 0.4, overage="allowed", resets_in=HOUR))]
    st = make_pool({"acct-2": rows}, use_overage="never").state("acct-2", "claude", now)
    check(st.blocked and st.until is not None and abs(st.until - (now + HOUR)) < 5,
          "…and until then it says when it is free", f"until={st.until}")


def scenario_choosing() -> None:
    print("\nchoosing the next sign-in")

    p = make_pool({})
    check(p.order("claude")[0] == "default-claude",
          "with no order set, this computer's own sign-in goes first",
          str(p.order("claude")))

    p = make_pool({}, order={"claude": ["acct-3"]})
    check(p.order("claude") == ["acct-3", "default-claude", "acct-2"],
          "a configured order comes first, the rest keep their usual order",
          str(p.order("claude")))

    p = make_pool({"default-claude": [window("five_hour", 1.0, status="rejected")],
                   "acct-2": [window("five_hour", 0.2)],
                   "acct-3": [window("five_hour", 0.1)]})
    check(p.candidates("claude") == ["acct-2", "acct-3"],
          "the full account is skipped and the order of the rest is kept",
          str(p.candidates("claude")))
    check(p.candidates("claude", {"acct-2"}) == ["acct-3"], "an excluded account is skipped")

    # Measured beats unmeasured: a guess is worth less than a reading.
    p = make_pool({"default-claude": [window("five_hour", 1.0, status="rejected")],
                   "acct-3": [window("five_hour", 0.1)]})
    check(p.candidates("claude") == ["acct-3", "acct-2"],
          "an account with room ranks above one nothing is known about",
          str(p.candidates("claude")))

    p = make_pool({k: [window("five_hour", 1.0, status="rejected")]
                   for k in ("default-claude", "acct-2", "acct-3")})
    check(p.candidates("claude") == [], "when every plan is spent there is nowhere to go")


# ── moving a chat ──────────────────────────────────────────────────────────
class FakeProvider:
    """Stands in for a connected CLI. Records what it was built for and what
    it was asked, and can be held open so a turn is still running."""

    def __init__(self, account_id):
        self.account_id = account_id
        self.prompts: list[str] = []
        self.closed = False
        self.gate: asyncio.Event | None = None
        self.interrupted = False

    async def steer(self, prompt, attachments=None):
        # This fake answers one message at a time; nothing is ever in flight to
        # steer into, so a message always waits for the next turn.
        return False

    async def run(self, prompt, attachments=None):
        self.prompts.append(prompt)
        if self.gate is not None:
            await self.gate.wait()
        if self.interrupted:
            return TurnResult(session_id=None, cost_usd=None, usage=None, duration_ms=1,
                              num_turns=1, stop_reason="interrupted")
        return TurnResult(session_id="sess-" + (self.account_id or "default"), cost_usd=None,
                          usage=None, duration_ms=1, num_turns=1)

    def has_pending(self):
        return False

    async def interrupt(self):
        self.interrupted = True
        if self.gate is not None:
            self.gate.set()

    async def close(self):
        self.closed = True


def make_session(db, chat, pick=None, nxt=None):
    built: list[FakeProvider] = []
    events: list[tuple[str, dict]] = []
    notes: list[str] = []

    async def broadcast(ev):
        events.append((ev["event"], ev.get("data") or {}))

    async def notify(kind, _chat):
        notes.append(kind)

    s = ChatSession(chat, db, Config(), broadcast, notify)
    s.pool_pick = pick
    s.pool_next = nxt

    def fake_make_provider(c):
        p = FakeProvider(c.get("account_id"))
        built.append(p)
        return p

    s._make_provider = fake_make_provider
    return s, built, events, notes


async def scenario_between_turns(db) -> None:
    print("\nmoving a chat between turns")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp", account_id="acct-2")

    picked: list[dict] = []

    async def pick(c):
        picked.append(c)
        return "acct-3"

    s, built, events, _ = make_session(db, chat, pick)
    await s.send("hello", None)
    await s.running

    check(bool(picked), "the pool is asked before the turn opens")
    check(built[0].account_id == "acct-3", "the turn runs on the sign-in it chose",
          str(built[0].account_id))
    check(db.get_chat(chat["id"])["account_id"] == "acct-3", "the chat is rebound on disk")
    switched = [d for e, d in events if e == "account.switched"]
    check(len(switched) == 1 and switched[0]["from"] == "acct-2" and switched[0]["to"] == "acct-3",
          "the phone is told which sign-in it moved to", str(switched))

    # A second turn on an account that still has room changes nothing.
    async def stay(_c):
        return None

    s.pool_pick = stay
    await s.send("again", None)
    await s.running
    check(len([e for e, _ in events if e == "account.switched"]) == 1,
          "a chat with room left is not moved")


async def scenario_mid_turn(db) -> None:
    print("\nmoving a chat while the model is answering")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp", account_id="acct-2")

    async def stay(_c):
        return None

    s, built, events, notes = make_session(db, chat, stay)
    gate = asyncio.Event()
    orig = s._make_provider

    def gated(c):
        p = orig(c)
        if len(built) == 1:          # only the first sign-in is held open
            p.gate = gate
        return p

    s._make_provider = gated
    await s.send("do the long thing", None)
    await asyncio.sleep(0)
    check(s.is_busy(), "the turn is in flight")

    # Something typed while the turn ran; it belongs to the chat, not to the
    # sign-in, and has to survive the move.
    await s.send("and this too", None, phone=True)
    check(len(s.queued) == 1, "the second message is queued behind the turn")

    s._asked_at -= 120  # long enough that the end of the work is pushed
    moved = await s.handover("acct-3")
    check(moved, "the pool can take a running turn off the account")
    await s.running

    check(len(built) >= 2 and built[1].account_id == "acct-3",
          "the turn reopens on the next sign-in", f"built={[b.account_id for b in built]}")
    check(built[0].closed, "the old sign-in's session is closed")
    check(HANDOVER_NOTE in (built[1].prompts[0] or ""),
          "the new session is told it walked into a turn already under way")
    check("do the long thing" in (built[1].prompts[0] or ""),
          "…and is handed the chat's own transcript to do it from")
    check(db.get_chat(chat["id"])["account_id"] == "acct-3", "the chat is rebound on disk")
    check(len(s.queued) == 0 and any("and this too" in (p or "") for p in built[-1].prompts),
          "what was queued behind the turn follows it across",
          f"queued={s.queued} prompts={[p[:40] for p in built[-1].prompts]}")

    switched = [d for e, d in events if e == "account.switched"]
    check(len(switched) == 1 and switched[0]["to"] == "acct-3", "the phone is told once",
          str(switched))
    check(not [e for e, _ in events if e == "turn.error"],
          "an interrupt asked for by the pool is not reported as a failure")
    check(notes.count("done") == 1,
          "only the real end of the work notifies; the handover does not",
          f"notifications={notes}")


# ── the daemon's own wiring ────────────────────────────────────────────────
def stub_host(db, accounts, sessions, **settings):
    """The half of the server the pool touches, and nothing else.

    Driven through the unbound handlers rather than a running daemon: what is
    worth checking here is the path from "a limit report arrived" to "that chat
    is now on another sign-in", and every hop of it belongs to Server.
    """
    class Host:
        pass

    host = Host()
    host.db = db
    host.limits = {}
    host.accounts = accounts
    host.sessions = type("S", (), {"sessions": sessions})()
    host._usage_asked = {}
    host.USAGE_EVERY_S = Server.USAGE_EVERY_S
    host.swept = []
    host._sweep_later = host.swept.append
    for name in ("_limit_rows", "_sessions_on", "_pool_next", "_pool_next_for", "_pool_plan",
                 "_pool_on", "_pool_pick", "_pool_sweep", "_remember_limits", "_fresh_usage",
                 "_recheck_blocked", "_pool_other_tool", "_handoff_note", "_log_transcript"):
        setattr(host, name, getattr(Server, name).__get__(host))
    host._learn_steps = Server._learn_steps          # a staticmethod, not bound
    host.CODEX_PERM, host.SPOKEN = Server.CODEX_PERM, Server.SPOKEN
    host.pool = Pool(Settings.from_dict({"enabled": True, **settings}),
                     lambda: accounts, host._limit_rows)
    return host


async def scenario_wiring(db) -> None:
    print("\nfrom a limit report to a chat on another sign-in")

    # The CLI is the only thing that knows whether a sign-in is still valid,
    # and asking it is a subprocess. Here it always says yes.
    import divan.server as server_mod
    real_refresh = server_mod.acct.refresh

    def signed_in(a):
        a.logged_in = True
        return a

    server_mod.acct.refresh = signed_in
    try:
        chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp", account_id="acct-2")
        pinned = db.create_chat(title="pinned", provider="claude", model="sonnet", effort=None,
                                perm_mode="ask", cwd="/tmp", account_id="acct-2", pool_pinned=1)

        async def stay(_c):
            return None

        accounts = {
            "default-claude": Account(id="default-claude", provider="claude", label="this computer"),
            "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2",
                              created_at=2),
            "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3",
                              created_at=3),
        }
        sessions: dict = {}
        # An explicit order, because "the next account" is only a sentence
        # worth testing when there is a list saying which one that is.
        host = stub_host(db, accounts, sessions,
                         order={"claude": ["acct-2", "acct-3", "default-claude"]})

        s, built, events, _ = make_session(db, chat, stay, host._pool_next_for)
        s2, built2, _e2, _ = make_session(db, pinned, stay, host._pool_next_for)
        sessions.update({chat["id"]: s, pinned["id"]: s2})
        gate = asyncio.Event()
        for sess, holder in ((s, built), (s2, built2)):
            orig = sess._make_provider

            def gated(c, _orig=orig):
                p = _orig(c)
                p.gate = gate
                return p

            sess._make_provider = gated

        await s.send("long one", None)
        await s2.send("long one too", None)
        await asyncio.sleep(0)

        # The report the CLI sends on every turn, this time with the five-hour
        # window spent. It arrives on one chat; it is about the account.
        key = host._remember_limits({
            "event": "limits", "chat_id": chat["id"],
            "data": {"window": "five_hour", "status": "rejected", "utilization": 1.0,
                     "resets_at": time.time() + 2 * HOUR,
                     "windows": [{"window": "five_hour", "status": "rejected",
                                  "utilization": 1.0, "resets_at": time.time() + 2 * HOUR}]},
        })
        check(key == "acct-2", "the report is filed under the account that made it", str(key))
        check(host.pool.state("acct-2", "claude").blocked, "and it reads as a spent plan")

        await host._pool_sweep("acct-2")
        check(s._handover is not None, "the running chat is taken off the account")
        check(s2._handover is None, "a chat pinned to its account is left where it is")

        gate.set()
        await s.running
        await s2.running
        check(db.get_chat(chat["id"])["account_id"] == "acct-3", "it lands on the next sign-in",
              str(db.get_chat(chat["id"])["account_id"]))
        check(db.get_chat(pinned["id"])["account_id"] == "acct-2", "the pinned chat did not move")

        # And the same decision, made before a turn rather than during one.
        idle = db.create_chat(title="idle", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp", account_id="acct-2")
        check(await host._pool_pick(db.get_chat(idle["id"])) == "acct-3",
              "a chat about to start on the spent account is moved first")
        idle_pinned = db.get_chat(pinned["id"])
        check(await host._pool_pick(idle_pinned) is None,
              "…and one pinned to its account is not")

        host.pool.settings.enabled = False
        check(await host._pool_pick(db.get_chat(idle["id"])) is None,
              "with the pool off nothing is moved at all")
    finally:
        server_mod.acct.refresh = real_refresh


async def scenario_fresh_reading(db) -> None:
    """A spent sign-in is asked again before a chat is moved off it.

    26 Nov 2026: the personal sign-in was stored at 99% of its week, the week
    was reset early, and the service said 2% — but nothing runs on a sign-in
    the pool keeps moving chats off, so nothing reported it, and every switch
    back by hand was undone on the next turn.
    """
    print("\nasking again before moving")
    import threading

    import divan.server as server_mod
    real_refresh, real_read = server_mod.acct.refresh, usagemod.read

    def signed_in(a):
        a.logged_in = True
        return a

    def accounts():
        return {
            "default-claude": Account(id="default-claude", provider="claude", label="this computer"),
            "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2",
                              created_at=2),
            "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3",
                              created_at=3),
        }

    def spent(host, key):
        host.limits[key] = {"seven_day": window("seven_day", 0.99, resets_in=20 * HOUR,
                                                at=time.time() - 5 * HOUR)}

    order = {"claude": ["acct-2", "acct-3", "default-claude"]}
    server_mod.acct.refresh = signed_in
    try:
        chat = db.create_chat(title="fresh", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp", account_id="acct-2")
        chat = db.get_chat(chat["id"])

        # The week was reset: the service has room the stored reading does not.
        host = stub_host(db, accounts(), {}, order=order)
        spent(host, "acct-2")
        asked: list[str] = []

        def reset_early(a):
            asked.append(a.id)
            return [{"window": "seven_day", "utilization": 0.02,
                     "resets_at": time.time() + 7 * 24 * HOUR}]

        usagemod.read = reset_early
        check(host.pool.state("acct-2", "claude").blocked, "the stored 99% reads as spent")
        got = await host._pool_pick(chat)
        check(got is None, "a week the service says has room keeps the chat where it is", str(got))
        check(asked == ["acct-2"], "the service was asked about that sign-in once", str(asked))
        check(host.limits["acct-2"]["seven_day"]["utilization"] == 0.02,
              "the stored reading is now the fresh one",
              str(host.limits["acct-2"]["seven_day"]["utilization"]))
        saved = db.load_limits().get("acct-2", {}).get("seven_day", {})
        check(saved.get("utilization") == 0.02, "and so is the row written down", str(saved))

        # Paid usage was reported once on a sign-in that must never spend.
        # Later readings from the service do not carry the flag and keep it on
        # the row, yet once the window that report came with has rolled over
        # the sign-in is free again.
        host = stub_host(db, accounts(), {}, order=order, use_overage="never")
        t0 = time.time()
        host._remember_limits({"event": "limits", "data": {
            "window": "five_hour", "status": "allowed", "utilization": 0.9,
            "resets_at": t0 + HOUR, "overage_status": "allowed", "is_using_overage": True,
            "windows": [{"window": "five_hour", "status": "allowed", "utilization": 0.9,
                         "resets_at": t0 + HOUR}]}}, key="acct-2")
        check(host.pool.state("acct-2", "claude").spending
              and host.pool.state("acct-2", "claude").blocked,
              "paid usage reported on a never-spend sign-in blocks it")
        usagemod.read = lambda a: [{"window": "five_hour", "utilization": 0.0,
                                    "resets_at": time.time() + 5 * HOUR}]
        await host._fresh_usage("acct-2")
        row = host.limits["acct-2"]["five_hour"]
        check(row.get("is_using_overage") and row["utilization"] == 0.0,
              "a later reading keeps the flag on the row", str(row))
        later = host.pool.state("acct-2", "claude", t0 + 2 * HOUR)
        check(not later.blocked and not later.spending,
              "…and the sign-in is free once the window the report came with rolled over",
              f"blocked={later.blocked} spending={later.spending}")
        saved = db.load_limits().get("acct-2", {}).get("five_hour", {})
        check(saved.get("using_overage_until") == row.get("using_overage_until"),
              "the end of that report is written down with the row", str(saved))

        # Nothing to say: a token that ran out, a key, a timeout.
        host = stub_host(db, accounts(), {}, order=order)
        spent(host, "acct-2")
        usagemod.read = lambda a: []
        got = await host._pool_pick(chat)
        check(got == "acct-3", "with no fresh answer the chat is moved as before", str(got))

        # The service is asked and hangs; the turn does not wait on it for long.
        host = stub_host(db, accounts(), {}, order=order)
        spent(host, "acct-2")
        release = threading.Event()

        def hangs(a):
            release.wait(30)
            return [{"window": "seven_day", "utilization": 0.02, "resets_at": time.time() + HOUR}]

        usagemod.read = hangs
        t0 = time.monotonic()
        try:
            got = await host._pool_pick(chat)
        finally:
            release.set()
        took = time.monotonic() - t0
        check(got == "acct-3", "a service that does not answer is the same as no answer", str(got))
        check(took <= usagemod.TIMEOUT_S + 1 + 0.5,
              f"…and holds the turn no longer than {usagemod.TIMEOUT_S + 1:.0f} s", f"{took:.2f}s")

        # Still spent by the service's own count.
        host = stub_host(db, accounts(), {}, order=order)
        spent(host, "acct-2")
        usagemod.read = lambda a: ([{"window": "seven_day", "utilization": 0.995,
                                     "resets_at": time.time() + 20 * HOUR}]
                                   if a.id == "acct-2" else [])
        got = await host._pool_pick(chat)
        check(got == "acct-3", "a fresh reading still over the line moves the chat as before", str(got))

        # A sign-in with room is never asked about at turn start.
        host = stub_host(db, accounts(), {}, order=order)
        host.limits["acct-2"] = {"seven_day": window("seven_day", 0.4)}
        calls: list[str] = []

        def must_not_ask(a):
            calls.append(a.id)
            raise AssertionError(f"asked the service about {a.id}")

        usagemod.read = must_not_ask
        got = await host._pool_pick(chat)
        check(got is None and calls == [], "a sign-in with room costs no request", f"{got} {calls}")

        # A spent one is asked at most once per USAGE_EVERY_S.
        host = stub_host(db, accounts(), {}, order=order)
        spent(host, "acct-2")
        for k in ("acct-3", "default-claude"):
            host.limits[k] = {"seven_day": window("seven_day", 0.1)}
        calls.clear()

        def still_spent(a):
            calls.append(a.id)
            return [{"window": "seven_day", "utilization": 0.995, "resets_at": time.time() + HOUR}]

        usagemod.read = still_spent
        for _ in range(3):
            await host._pool_pick(chat)
        check(calls == ["acct-2"], "three turns inside the throttle ask once", str(calls))
        host._usage_asked = {k: t - Server.USAGE_EVERY_S - 1 for k, t in host._usage_asked.items()}
        await host._pool_pick(chat)
        check(calls == ["acct-2", "acct-2"], "…and once more after it", str(calls))

        # Choosing where to: a candidate stored as spent that now has room.
        host = stub_host(db, accounts(), {}, order=order)
        for k in ("acct-2", "acct-3", "default-claude"):
            spent(host, k)
        calls.clear()

        def only_third_has_room(a):
            calls.append(a.id)
            util = 0.02 if a.id == "acct-3" else 0.995
            return [{"window": "seven_day", "utilization": util, "resets_at": time.time() + HOUR}]

        usagemod.read = only_third_has_room
        got = await host._pool_pick(chat)
        check(got == "acct-3", "a destination stored as spent that has room again is taken",
              str(got))
        check(sorted(calls) == ["acct-2", "acct-3", "default-claude"],
              "each spent sign-in was asked once", str(calls))
        host = stub_host(db, accounts(), {}, order=order)
        for k in ("acct-2", "acct-3", "default-claude"):
            spent(host, k)
        usagemod.read = only_third_has_room
        got = await host._pool_next("claude", {"acct-2"})
        check(got == "acct-3", "_pool_next ranks on the fresh reading too", str(got))
        host = stub_host(db, accounts(), {}, order=order)
        for k in ("acct-2", "acct-3", "default-claude"):
            spent(host, k)
        usagemod.read = lambda a: []
        got = await host._pool_next("claude", {"acct-2"})
        check(got is None, "…and with no fresh answer the stored readings still rule", str(got))
    finally:
        server_mod.acct.refresh = real_refresh
        usagemod.read = real_read


def scenario_learning() -> None:
    """The daemon measures its own blind spot.

    It cannot see what happens between two reports, so it watches how far a
    window moves across one and keeps the worst. That number is the margin, and
    it is the only honest one available: no token accounting, no guess at what
    a turn costs — just a bound on the jump that has actually been observed.
    """
    print("\nlearning how coarse the readings are")

    slot: dict = {}

    clock = [1000.0]

    def report(util, after=60.0):
        clock[0] += after
        kept = [{"window": "five_hour", "utilization": util, "at": clock[0]}]
        Server._learn_steps(slot, kept)
        for r in kept:
            slot["five_hour"] = r
        return slot["five_hour"].get("step")

    check(report(0.10) is None, "one reading teaches nothing")
    check(abs(report(0.14) - 0.04) < 1e-9, "two readings give a step",
          str(slot["five_hour"].get("step")))
    check(abs(report(0.25) - 0.11) < 1e-9, "a wider jump replaces it",
          str(slot["five_hour"].get("step")))
    check(abs(report(0.26) - 0.11) < 1e-9, "a narrower one does not",
          str(slot["five_hour"].get("step")))
    # A window rolling over is a drop, not a jump.
    check(abs(report(0.01) - 0.11) < 1e-9, "a window reset is not mistaken for a step",
          str(slot["five_hour"].get("step")))
    # Hours between two readings: the jump is everything used meanwhile.
    check(abs(report(0.60, after=3 * 3600) - 0.11) < 1e-9,
          "readings hours apart do not measure a step", str(slot["five_hour"].get("step")))
    # One huge jump in quick succession is still capped.
    check(abs(report(0.95) - poolmod.MAX_STEP) < 1e-9, "a measured step is capped",
          str(slot["five_hour"].get("step")))


async def scenario_stop_first(db) -> None:
    """The order of the two things the sweep does, which is the whole point.

    Choosing where a chat goes next costs a subprocess — `claude auth status`
    on the candidate. Doing that before the interrupt leaves the model
    generating for as long as it takes, on a plan that has already run out. On
    an account that bills past its plan, that is the money the user said not to
    spend, so the stop has to come first and the choosing after.
    """
    print("\nstopping comes before choosing")

    import divan.server as server_mod
    real_refresh = server_mod.acct.refresh
    order: list[str] = []

    def slow_refresh(a):
        order.append("choose")
        a.logged_in = True
        return a

    server_mod.acct.refresh = slow_refresh
    try:
        chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp", account_id="acct-2")

        async def stay(_c):
            return None

        accounts = {
            "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2",
                              created_at=2),
            "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3",
                              created_at=3),
        }
        sessions: dict = {}
        host = stub_host(db, accounts, sessions, use_overage="never",
                         order={"claude": ["acct-2", "acct-3"]})
        s, built, events, _ = make_session(db, chat, stay, host._pool_next_for)
        sessions[chat["id"]] = s

        gate = asyncio.Event()
        orig_make = s._make_provider

        def gated(c):
            p = orig_make(c)
            p.gate = gate
            real_interrupt = p.interrupt

            async def watched():
                order.append("stop")
                await real_interrupt()

            p.interrupt = watched
            return p

        s._make_provider = gated
        await s.send("long one", None)
        await asyncio.sleep(0)

        # Paid usage is covering sends this second — the hardest signal there is.
        host._remember_limits({
            "event": "limits", "chat_id": chat["id"],
            "data": {"window": "five_hour", "status": "allowed_warning", "utilization": 0.4,
                     "resets_at": time.time() + HOUR, "overage_status": "allowed",
                     "is_using_overage": True,
                     "windows": [{"window": "five_hour", "status": "allowed_warning",
                                  "utilization": 0.4, "resets_at": time.time() + HOUR}]},
        })
        check(host.pool.state("acct-2", "claude").blocked,
              "spending past the plan blocks the account at once")

        await host._pool_sweep("acct-2")
        gate.set()
        await s.running
        check(order[:1] == ["stop"],
              "the model is stopped before anything asks where it should go next",
              f"order={order}")
        check(db.get_chat(chat["id"])["account_id"] == "acct-3", "and it still moves")
    finally:
        server_mod.acct.refresh = real_refresh


async def scenario_nowhere_to_go(db) -> None:
    """Every sign-in spent, and none says when it comes back. The turn stops
    rather than carrying on. (With a known reset it waits for it instead —
    `scenario_wait_it_out`.)

    Carrying on where it was would either be refused — costing a dead turn and
    a confusing chat — or, on a sign-in that can bill past its plan, be exactly
    the spending the pool was turned on to prevent.
    """
    print("\nwhen there is nowhere left to go")

    import divan.server as server_mod
    real_refresh = server_mod.acct.refresh
    server_mod.acct.refresh = lambda a: (setattr(a, "logged_in", True), a)[1]
    try:
        chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp", account_id="acct-2")

        async def stay(_c):
            return None

        accounts = {
            "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2",
                              created_at=2),
            "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3",
                              created_at=3),
        }
        sessions: dict = {}
        host = stub_host(db, accounts, sessions, use_overage="never",
                         order={"claude": ["acct-2", "acct-3"]})
        s, built, events, notes = make_session(db, chat, stay, host._pool_next_for)
        sessions[chat["id"]] = s

        gate = asyncio.Event()
        orig_make = s._make_provider

        def gated(c):
            p = orig_make(c)
            p.gate = gate
            return p

        s._make_provider = gated
        await s.send("long one", None)
        await asyncio.sleep(0)
        await s.send("and this", None)

        for aid in ("acct-2", "acct-3"):
            host.limits[aid] = {"five_hour": {
                "window": "five_hour", "status": "rejected", "utilization": 1.0,
                "resets_at": None, "at": time.time()}}

        await host._pool_sweep("acct-2")
        gate.set()
        await s.running

        check(len(built) == 1, "no second session is opened", f"built={len(built)}")
        check(db.get_chat(chat["id"])["account_id"] == "acct-2", "the chat stays where it was")
        check(any(e == "pool.exhausted" for e, _ in events),
              "the reader is told every plan is spent", str([e for e, _ in events]))
        check(not s.queued, "nothing is left queued for a chat that cannot run it")
        check(db.get_chat(chat["id"])["status"] == "idle", "and the chat goes idle",
              db.get_chat(chat["id"])["status"])
    finally:
        server_mod.acct.refresh = real_refresh


async def scenario_wait_it_out(db) -> None:
    """A limit that comes back soon is waited out on the same sign-in; with
    every sign-in spent, the chat waits for the first one back and carries on
    there, queue and all, instead of stopping for good."""
    print("\nwaiting a limit out")
    import divan.server as server_mod
    import divan.session as session_mod
    real_refresh, real_slack = server_mod.acct.refresh, session_mod.RESET_SLACK_S
    server_mod.acct.refresh = lambda a: (setattr(a, "logged_in", True), a)[1]
    session_mod.RESET_SLACK_S = 0.0
    try:
        accounts = {
            "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2", created_at=2),
            "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3", created_at=3),
        }
        spent = lambda secs: {"five_hour": {"window": "five_hour", "status": "rejected",  # noqa: E731
                                            "utilization": 1.0, "resets_at": time.time() + secs,
                                            "at": time.time()}}

        async def run_until_limited(resets: dict) -> tuple:
            chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                                  perm_mode="ask", cwd="/tmp", account_id="acct-2")
            sessions: dict = {}
            host = stub_host(db, accounts, sessions, order={"claude": ["acct-2", "acct-3"]})
            s, built, events, _ = make_session(db, chat, host._pool_pick, host._pool_next_for)
            sessions[chat["id"]] = s
            gate = asyncio.Event()
            orig = s._make_provider

            def gated(c):
                p = orig(c)
                if len(built) == 1:
                    p.gate = gate
                return p
            s._make_provider = gated
            await s.send("long one", None)
            await asyncio.sleep(0)
            await s.send("and this", None)
            for aid, secs in resets.items():
                host.limits[aid] = spent(secs)
            await host._pool_sweep("acct-2")
            gate.set()
            await asyncio.wait_for(s.running, 10)
            return chat, built, events

        # Three seconds, not one: the sweep's stop and the plan after it must
        # both land before the reset, also on a loaded machine.
        chat, built, events = await run_until_limited({"acct-2": 3.0})
        waits = [d for e, d in events if e == "pool.waiting"]
        check(bool(waits) and waits[0]["same_account"] is True,
              "a limit back within the wait is waited out, not moved from", str(waits))
        check(db.get_chat(chat["id"])["account_id"] == "acct-2" and not any(e == "account.switched" for e, _ in events),
              "the chat stays on its sign-in")
        check(len(built) >= 2 and all(p.account_id == "acct-2" for p in built) and built[-1].prompts,
              "and carries on there once it resets", str([(p.account_id, len(p.prompts)) for p in built]))

        # The reset can land between `_pool_pick`'s reading and the plan's
        # own: a sign-in with room again is stayed on, not moved from. Only
        # that reading earns the stay; without one (a provider refusal) a
        # sign-in whose windows show room is still moved from.
        racer = stub_host(db, accounts, {}, order={"claude": ["acct-2", "acct-3"]})
        racer.limits["acct-2"] = spent(-1.0)
        check(await racer._pool_plan("claude", "acct-2", blocked_at=time.time() - 2.0) == "acct-2",
              "a limit that reset just before the plan is stayed on, not moved from")
        check(await racer._pool_plan("claude", "acct-2") == "acct-3",
              "a sign-in that refused with room on record is still moved from")
        racer.limits["acct-2"] = {}
        check(await racer._pool_plan("claude", "acct-2", blocked_at=time.time() - 2.0) == "acct-3",
              "no known window that reset, no stay")

        chat, built, events = await run_until_limited({"acct-2": 4 * HOUR, "acct-3": 1.0})
        waits = [d for e, d in events if e == "pool.waiting"]
        check(bool(waits) and waits[0]["same_account"] is False,
              "with every sign-in spent it waits for the first one back", str(waits))
        check(db.get_chat(chat["id"])["account_id"] == "acct-3",
              "and moves to that one when it does", db.get_chat(chat["id"])["account_id"])
        check(not any(e == "pool.exhausted" for e, _ in events), "it never gives up while a reset is known")

        # Stop pressed during the wait: it ends now, not at the reset.
        chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp", account_id="acct-2")
        sessions2: dict = {}
        host2 = stub_host(db, accounts, sessions2, order={"claude": ["acct-2", "acct-3"]})
        s2, _b, ev2, _ = make_session(db, chat, host2._pool_pick, host2._pool_next_for)
        host2.limits["acct-2"] = spent(600)
        await s2.send("hello", None)
        for _ in range(50):
            if any(e == "pool.waiting" for e, _ in ev2):
                break
            await asyncio.sleep(0.02)
        await s2.interrupt()
        await asyncio.wait_for(s2.running, 2)
        check(db.get_chat(chat["id"])["status"] == "idle", "stop during the wait ends it there",
              db.get_chat(chat["id"])["status"])
        check(any("and this" in (p.prompts[-1] if p.prompts else "") for p in built) or
              any("and this" in q for p in built for q in p.prompts),
              "the message queued behind it runs too")
    finally:
        server_mod.acct.refresh = real_refresh
        session_mod.RESET_SLACK_S = real_slack


async def scenario_killed(db) -> None:
    print("\na CLI killed from outside mid-turn")
    chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                          perm_mode="ask", cwd="/tmp", account_id="acct-2")
    s, built, events, _ = make_session(db, chat)
    real = FakeProvider.run
    deaths = [1]

    async def run(self, prompt, attachments=None):
        if deaths[0]:
            deaths[0] -= 1
            self.prompts.append(prompt)
            return TurnResult("sess-k", None, None, None, None, True, "stream failed: 143", killed=True)
        return await real(self, prompt, attachments)

    FakeProvider.run = run
    try:
        await s.send("hello", None)
        await s.running
        check(built[0].prompts == ["hello", REVIVE_PROMPT], "the turn is picked up again, not asked again",
              str(built[0].prompts))
        check(not [e for e, _ in events if e == "turn.error"] and
              [e for e, _ in events if e == "turn.done"], "and the chat never sees an error")

        deaths[0] = REVIVE_MAX + 1
        await s.send("again", None)
        await s.running
        check(len([e for e, _ in events if e == "turn.error"]) == 1,
              "a CLI that keeps dying is reported once, in the end")
    finally:
        FakeProvider.run = real


async def scenario_auth(db) -> None:
    print("\na sign-in that cannot authenticate")
    import divan.server as server_mod
    import divan.session as session_mod
    real_refresh = server_mod.acct.refresh
    real_delay = session_mod.AUTH_RETRY_DELAY_S
    session_mod.AUTH_RETRY_DELAY_S = 0
    # What `claude auth status` says: "logged in" whenever a token is on disk —
    # which a dead refresh token still is. Only the default is truly signed out.
    cli_says = {"default-claude": False, "acct-2": True, "acct-3": True}

    def fake_refresh(a):
        a.logged_in = cli_says.get(a.id, False) and not acct.auth_broken(a)
        return a

    server_mod.acct.refresh = fake_refresh
    real = FakeProvider.run
    refuse: dict[str, int] = {}

    async def run(self, prompt, attachments=None):
        if refuse.get(self.account_id, 0):
            refuse[self.account_id] -= 1
            self.prompts.append(prompt)
            return TurnResult("sess-x", None, None, None, None, True,
                              "Failed to authenticate: OAuth session expired and could not be refreshed",
                              auth_failed=True)
        return await real(self, prompt, attachments)

    FakeProvider.run = run
    try:
        accounts = {
            "default-claude": Account(id="default-claude", provider="claude", label="this computer"),
            "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/divan-test-a2",
                              created_at=2),
            "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/divan-test-a3",
                              created_at=3),
        }
        host = stub_host(db, accounts, {}, order={"claude": ["acct-2", "acct-3", "default-claude"]})
        host.cfg = Config()
        host._live_checked = {}
        host.LIVE_TRUST_S = Server.LIVE_TRUST_S
        host._alerts = set()
        for name in ("_signed_in", "_first_signed_in", "_live_account", "_claude_out", "_signin_alert",
                     "_signin_push", "_phones"):
            setattr(host, name, getattr(Server, name).__get__(host))

        # 1 · a lost race: the next process reads the renewed token and works
        chat = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp", account_id="acct-2")
        s, built, events, _ = make_session(db, chat)
        s.live_account = host._live_account
        refuse["acct-2"] = 1
        await s.send("hello", None)
        await s.running
        check([p.prompts for p in built] == [["hello"], ["hello"]],
              "a refused turn is asked again on a fresh process", str([p.prompts for p in built]))
        check(not [e for e, _ in events if e in ("turn.error", "account.switched")]
              and [e for e, _ in events if e == "turn.done"],
              "…on the same sign-in, and the chat never sees an error")
        check(accounts["acct-2"].auth_failed_at is None, "…and the sign-in is not held against it")

        # 2 · a dead sign-in: retried, then held as signed out, then moved
        chat2 = db.create_chat(title="t", provider="claude", model="sonnet", effort=None,
                               perm_mode="ask", cwd="/tmp", account_id="acct-2")
        s2, built2, events2, _ = make_session(db, chat2)
        s2.live_account = host._live_account
        refuse["acct-2"] = 99
        await s2.send("hi", None)
        await s2.running
        refuse["acct-2"] = 0
        sw = [d for e, d in events2 if e == "account.switched"]
        check(len(built2) == session_mod.AUTH_RETRY_MAX + 2 and built2[-1].account_id == "acct-3",
              "after the retries the turn runs on the next sign-in that works",
              str([(p.account_id, p.prompts) for p in built2]))
        check(sw == [{"from": "acct-2", "to": "acct-3", "reason": "auth", "provider": "claude"}],
              "…said on the timeline as a sign-in failure, not a limit", str(sw))
        check(built2[-1].prompts and built2[-1].prompts[-1].endswith("hi")
              and db.get_chat(chat2["id"])["account_id"] == "acct-3"
              and not [e for e, _ in events2 if e == "turn.error"],
              "…with the message, and no error", str(built2[-1].prompts))
        fake_refresh(accounts["acct-2"])
        check(accounts["acct-2"].auth_failed_at is not None and not accounts["acct-2"].logged_in,
              "the dead sign-in reads as signed out though the CLI says logged in")

        # 3 · a chat opened on it, or on the unsigned computer's own, opens elsewhere
        check(await host._live_account({"provider": "claude", "account_id": "acct-2"}) == "acct-3"
              and await host._live_account({"provider": "claude", "account_id": None}) == "acct-3"
              and await host._live_account({"provider": "claude", "account_id": "acct-3"}) is None,
              "a new chat never opens on a sign-in that cannot authenticate")

        # 4 · signing in again clears it
        Path("/tmp/divan-test-a2").mkdir(exist_ok=True)
        cred = Path("/tmp/divan-test-a2/.credentials.json")
        cred.write_text("{}")
        import os
        later = accounts["acct-2"].auth_failed_at + 5
        os.utime(cred, (later, later))
        fake_refresh(accounts["acct-2"])
        check(accounts["acct-2"].logged_in and accounts["acct-2"].auth_failed_at is None,
              "a sign-in written after the failure counts again")
        cred.unlink()
    finally:
        FakeProvider.run = real
        server_mod.acct.refresh = real_refresh
        session_mod.AUTH_RETRY_DELAY_S = real_delay


async def scenario_codex_when_spent(db) -> None:
    """Every Claude sign-in spent for hours: a chat that has never run opens on
    Codex instead of waiting; one with a conversation still waits (4 Dec 2026)."""
    print("\na new chat goes to Codex when Claude is spent")
    import divan.server as server_mod
    real_refresh = server_mod.acct.refresh
    server_mod.acct.refresh = lambda a: (setattr(a, "logged_in", True), a)[1]
    try:
        accounts = {
            "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2", created_at=2),
            "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3", created_at=3),
            "cx": Account(id="cx", provider="codex", label="codex", home="/tmp/cx", created_at=4),
        }
        spent = {"five_hour": {"window": "five_hour", "status": "rejected", "utilization": 1.0,
                               "resets_at": time.time() + 4 * HOUR, "at": time.time()}}

        async def first_message(ran_before: bool):
            chat = db.create_chat(title="t", provider="claude", model="opus", effort="high",
                                  perm_mode="ask", cwd="/tmp", account_id="acct-2")
            if ran_before:
                db.append_event(chat["id"], "turn.done", {})
            sessions: dict = {}
            host = stub_host(db, accounts, sessions, order={"claude": ["acct-2", "acct-3"]})
            host.limits.update({"acct-2": spent, "acct-3": spent})
            s, built, events, _ = make_session(db, chat, host._pool_pick, host._pool_next_for)
            sessions[chat["id"]] = s
            await s.send("hello", None)
            for _ in range(50):
                if (built and built[-1].prompts) or any(e == "pool.waiting" for e, _ in events):
                    break
                await asyncio.sleep(0.02)
            return s, db.get_chat(chat["id"]), built, events

        s, chat, built, events = await first_message(False)
        await asyncio.wait_for(s.running, 2)
        check(chat["provider"] == "codex" and chat["account_id"] == "cx",
              "a chat that never ran moves to Codex", f"{chat['provider']} {chat['account_id']}")
        check(chat["model"] != "opus" and chat["effort"] == "high", "with a Codex model, same effort",
              f"{chat['model']} {chat['effort']}")
        check(not any(e == "pool.waiting" for e, _ in events) and built and built[-1].prompts,
              "and runs now instead of waiting")

        check(chat["perm_mode"] == "suggest", "a chat that asks first still asks first on Codex",
              str(chat["perm_mode"]))

        s, chat, built, events = await first_message(True)
        check(chat["provider"] == "claude" and any(e == "pool.waiting" for e, _ in events),
              "a chat with a conversation still waits for Claude")
        await s.interrupt()
        await asyncio.wait_for(s.running, 2)
    finally:
        server_mod.acct.refresh = real_refresh


async def scenario_gemini_when_spent(db) -> None:
    """Every Claude sign-in spent for hours: a chat with a conversation carries
    on on a Gemini subscription, pointed at its Claude transcript (7 Dec 2026)."""
    print("\na chat with a conversation goes to Gemini when Claude is spent")
    import divan.server as server_mod
    from divan import claude_memory
    real_refresh, real_scratch = server_mod.acct.refresh, server_mod.chat_scratch
    server_mod.acct.refresh = lambda a: (setattr(a, "logged_in", True), a)[1]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp) / "scratch"
            scratch.mkdir()
            server_mod.chat_scratch = lambda _cid: scratch
            accounts = {
                "acct-2": Account(id="acct-2", provider="claude", label="second", home=f"{tmp}/a2", created_at=2),
                "acct-3": Account(id="acct-3", provider="claude", label="third", home=f"{tmp}/a3", created_at=3),
                "gm": Account(id="gm", provider="gemini", label="Gemini", home=f"{tmp}/gm", created_at=4),
            }
            transcript = Path(tmp) / "a2" / "projects" / claude_memory.sanitize("/tmp") / "sess-1.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text('{"said": "before"}\n')
            spent = {"five_hour": {"window": "five_hour", "status": "rejected", "utilization": 1.0,
                                   "resets_at": time.time() + 4 * HOUR, "at": time.time()}}
            chat = db.create_chat(title="t", provider="claude", model="opus", effort="high",
                                  perm_mode="ask", cwd="/tmp", account_id="acct-2")
            db.update_chat(chat["id"], provider_session_id="sess-1")
            db.append_event(chat["id"], "turn.done", {})
            sessions: dict = {}
            host = stub_host(db, accounts, sessions, order={"claude": ["acct-2", "acct-3"]})
            plan = await host._pool_other_tool(db.get_chat(chat["id"]), poolmod.Stop())
            check(isinstance(plan, poolmod.Stop),
                  "a refusal no spent window backs does not move the chat to another tool", str(plan))
            host.limits.update({"acct-2": spent, "acct-3": spent})
            s, built, events, _ = make_session(db, db.get_chat(chat["id"]), host._pool_pick, host._pool_next_for)
            sessions[chat["id"]] = s
            await s.send("hello", None)
            await asyncio.wait_for(s.running, 2)
            chat = db.get_chat(chat["id"])
            check(chat["provider"] == "gemini" and chat["account_id"] == "gm" and chat["perm_mode"] == "ask",
                  "it moves to the Gemini sign-in, asking first as before", f"{chat['provider']} {chat['account_id']}")
            check(any(e == "account.switched" and d.get("provider") == "gemini" for e, d in events),
                  "and says so on the timeline")
            prompt = built[-1].prompts[0] if built and built[-1].prompts else ""
            copy = scratch / "handoff-claude-sess-1.jsonl"
            check(str(copy) in prompt and prompt.endswith("hello") and copy.read_text() == transcript.read_text(),
                  "its first prompt points at a copy of the Claude transcript in the chat's own folder, "
                  "then the message", prompt[:200])

            # An agent's chat (Hermes) goes on Gemini too, where Gemini finds the agent (22 Dec 2026).
            real_find = server_mod.agents.find
            try:
                hermes = db.create_chat(title="h", provider="claude", model="opus", effort="high",
                                        perm_mode="ask", cwd="/tmp", account_id="acct-2", agent_id="user:hermes")
                db.append_event(hermes["id"], "turn.done", {})
                server_mod.agents.find = lambda aid, home=None, cwd=None: {"id": aid} if home == f"{tmp}/gm" else None
                plan = await host._pool_other_tool(db.get_chat(hermes["id"]), poolmod.Stop())
                check(isinstance(plan, dict) and (plan["provider"], plan["account_id"]) == ("gemini", "gm"),
                      "an agent's chat moves to Gemini when the Gemini sign-in finds its agent", str(plan))
                server_mod.agents.find = lambda *a, **k: None
                plan = await host._pool_other_tool(db.get_chat(hermes["id"]), poolmod.Stop())
                check(isinstance(plan, poolmod.Stop),
                      "an agent the Gemini sign-in cannot find keeps its chat where it is", str(plan))
            finally:
                server_mod.agents.find = real_find
    finally:
        server_mod.acct.refresh, server_mod.chat_scratch = real_refresh, real_scratch


async def scenario_codex_edges(db) -> None:
    """Where a never-run chat must not go to Codex, or must arrive right."""
    print("\nthe edges of a new chat going to Codex")
    import divan.server as server_mod
    real_refresh, real_find = server_mod.acct.refresh, server_mod.agents.find
    signed_out: set[str] = set()

    def refresh(a):
        a.logged_in = a.id not in signed_out
        return a

    server_mod.acct.refresh = refresh
    try:
        def world(**cx):
            return {
                "acct-2": Account(id="acct-2", provider="claude", label="second", home="/tmp/a2", created_at=2),
                "acct-3": Account(id="acct-3", provider="claude", label="third", home="/tmp/a3", created_at=3),
                "cx": Account(id="cx", provider="codex", label="codex", home="/tmp/cx", created_at=4, **cx),
            }

        def spent(hours: float) -> dict:
            return {"five_hour": {"window": "five_hour", "status": "rejected", "utilization": 1.0,
                                  "resets_at": time.time() + hours * HOUR, "at": time.time()}}

        async def pick(events=(), accounts=None, limits=None, perm="ask", agent_id=None, **settings):
            chat = db.create_chat(title="t", provider="claude", model="opus", effort="max",
                                  perm_mode=perm, cwd="/tmp", account_id="acct-2", agent_id=agent_id)
            for e in events:
                db.append_event(chat["id"], e, {})
            host = stub_host(db, accounts or world(), {}, **settings)
            host.limits.update(limits or {"acct-2": spent(4), "acct-3": spent(4)})
            return await host._pool_pick(chat)

        def stays(plan) -> bool:
            return isinstance(plan, poolmod.Wait)

        # A first turn that ended in an error, or was taken off its sign-in
        # mid-way, wrote no turn.done; it has a conversation all the same.
        check(stays(await pick(("message.assistant", "turn.error"))),
              "a chat whose first turn answered, then failed, still waits")
        check(stays(await pick(("tool.use",))),
              "a chat stopped mid-way through its first turn still waits")
        plan = await pick(("turn.error",))
        check(isinstance(plan, dict) and plan["provider"] == "codex",
              "a first turn refused before a word was said still moves", str(plan))
        check(plan["effort"] is None, "an effort Codex does not have is dropped", str(plan))

        # Codex has to be able to take it.
        signed_out.add("cx")
        check(stays(await pick()), "a signed-out Codex sign-in is not moved to")
        signed_out.clear()
        check(stays(await pick(limits={"acct-2": spent(4), "acct-3": spent(4), "cx": spent(2)})),
              "a Codex sign-in that is spent too is not moved to")

        # The person's own settings.
        check(stays(await pick(accounts=world(api_key="sk-test"))),
              "a Codex key that bills per call is never moved to, whatever the spending setting")
        check(stays(await pick(limits={"acct-2": spent(4), "acct-3": spent(0.1)}, wait_under_s=900)),
              "a limit back within the wait the person accepts is waited out, not left")
        plan = await pick(perm="plan")
        check(isinstance(plan, dict) and plan["perm_mode"] == "suggest",
              "a planning chat does not get write access on Codex", str(plan))
        plan = await pick(perm="bypass")
        check(isinstance(plan, dict) and plan["perm_mode"] == "bypass",
              "a chat run without asking stays that way", str(plan))

        # An agent's chat goes only where its agent is.
        server_mod.agents.find = lambda *a, **k: None
        check(stays(await pick(agent_id="account:hermes")),
              "an agent the Codex sign-in does not have keeps the chat waiting")
        server_mod.agents.find = lambda *a, **k: {"id": "user:coach"}
        plan = await pick(agent_id="user:coach")
        check(isinstance(plan, dict), "an agent Codex has too moves with it", str(plan))
        with_gemini = {**world(), "gm": Account(id="gm", provider="gemini", label="Gemini", home="/tmp/gm",
                                                created_at=5)}
        server_mod.agents.find = lambda aid, home=None, cwd=None: {"id": aid} if home == "/tmp/gm" else None
        plan = await pick(accounts=with_gemini, agent_id="user:hermes")
        check(isinstance(plan, dict) and plan["provider"] == "gemini",
              "an agent Codex lacks goes on to Gemini when Gemini has it", str(plan))
        check(stays(await pick(accounts=with_gemini, agent_id=server_mod.agents.CREATOR_ID)),
              "the agent creator never leaves Claude")

        # The nightly memory digest attaches on every tool and has no agent file on disk.
        server_mod.agents.find = lambda *a, **k: None
        plan = await pick(accounts=with_gemini, agent_id=server_mod.agent_memory.DIGEST_ID, perm="bypass")
        check(isinstance(plan, dict) and plan["provider"] == "codex" and plan["perm_mode"] == "bypass",
              "the memory digest moves to Codex even with no agent file on disk", str(plan))
        signed_out.add("cx")
        plan = await pick(accounts=with_gemini, agent_id=server_mod.agent_memory.DIGEST_ID, perm="bypass")
        check(isinstance(plan, dict) and plan["provider"] == "gemini" and plan["perm_mode"] == "bypass",
              "the memory digest moves on to Gemini when Codex is unavailable", str(plan))
        signed_out.clear()

        # A spent Gemini chat moves to Claude when Claude has room.
        gem_chat = db.create_chat(title="g", provider="gemini", model="gemini-4-neon-high", effort=None,
                                  perm_mode="bypass", cwd="/tmp", account_id="gm")
        db.append_event(gem_chat["id"], "turn.done", {})
        host = stub_host(db, with_gemini, {})
        host.limits.update({"gm": spent(4)})
        plan = await host._pool_pick(gem_chat)
        check(isinstance(plan, dict) and plan["provider"] == "claude" and plan["perm_mode"] == "bypass",
              "a spent Gemini chat moves to Claude when Claude has room", str(plan))
    finally:
        server_mod.acct.refresh, server_mod.agents.find = real_refresh, real_find


async def main() -> None:
    scenario_reading()
    scenario_never_spend()
    scenario_expiry()
    scenario_quota()
    scenario_learning()
    scenario_choosing()
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(Path(tmp) / "db.sqlite")
        await scenario_between_turns(db)
        await scenario_mid_turn(db)
        await scenario_wiring(db)
        await scenario_fresh_reading(db)
        await scenario_stop_first(db)
        await scenario_nowhere_to_go(db)
        await scenario_wait_it_out(db)
        await scenario_codex_when_spent(db)
        await scenario_codex_edges(db)
        await scenario_gemini_when_spent(db)
        await scenario_killed(db)
        await scenario_auth(db)
    print()
    if failures:
        print(f"{len(failures)} failed: " + ", ".join(failures))
        sys.exit(1)
    print("all good")


if __name__ == "__main__":
    asyncio.run(main())
