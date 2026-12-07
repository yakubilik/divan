#!/usr/bin/env python3
"""Which models a picker shows first, and in what order.

    python scripts/test_model_strength.py

Both clients draw a tool's models as its strongest families' newest models and
a More row, from the `ranked` and `top` the daemon sends. What would go wrong
quietly is an order the pickers then repeat faithfully: an older version above
a newer one, two rows of one family up top, an id nobody can place shown as if
it were ranked, or the catalog's own first row moved, which is the model a new
chat opens on. The lists here are the ones codex-cli 0.172 and agy 1.5.25
reported on 8 Dec 2026.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.providers import claude_models as cm, strength      # noqa: E402
from divan.providers.codex import CodexProvider                # noqa: E402
from divan.providers.gemini import GeminiProvider              # noqa: E402
from divan.server import Server                                # noqa: E402

failures = 0


def check(ok: bool, what: str, detail: str = "") -> None:
    global failures
    print(f"  {'ok  ' if ok else 'FAIL'} {what}" + (f" — {detail}" if not ok and detail else ""))
    if not ok:
        failures += 1


CODEX = [{"id": i} for i in (
    "gpt-6.2-sol gpt-6.2-astra gpt-6.1-terra gpt-6.1-sol gpt-6-astra gpt-6-sol "
    "gpt-6-luna gpt-5.6-sol gpt-5.6-terra gpt-5.6-luna gpt-5.5").split()]
GEMINI = [{"id": i} for i in (
    "gemini-4-neon-high gemini-4-neon-xhigh gemini-4-carbon-medium gemini-4-carbon-high "
    "gemini-4-hydrogen-low gemini-4-hydrogen-xhigh gemini-pro-orchestrator").split()]


def ranking() -> None:
    print("\nfamilies strongest first, each newest first")
    got = strength.rank(CODEX, CodexProvider.strength)
    check(got["top"] == ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"],
          "Codex shows the newest of each family, strongest family first", repr(got["top"]))
    check(got["ranked"][:6] == ["gpt-6.2-astra", "gpt-6-astra", "gpt-6.2-sol", "gpt-6.1-sol",
                                "gpt-6-sol", "gpt-5.6-sol"],
          "the whole list keeps a family together, newest version first", repr(got["ranked"]))
    check("gpt-5.5" not in got["ranked"] and len(got["ranked"]) == len(CODEX) - 1,
          "an id with no family is left unranked, for the clients to put last", repr(got["ranked"]))

    got = strength.rank(GEMINI, GeminiProvider.strength)
    check(got["ranked"] == ["gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-4-carbon-high",
                            "gemini-4-carbon-medium", "gemini-4-hydrogen-xhigh", "gemini-4-hydrogen-low"],
          "Gemini's deeper thinking level is the stronger, and an Orchestrator is unranked",
          repr(got["ranked"]))

    print("\nthe catalog the clients receive")
    cm._cache = None
    server = SimpleNamespace(cfg=SimpleNamespace(demo=False), _models={"codex": CODEX})
    cat = Server.catalog(server)
    check([m["id"] for m in cat["codex"]["models"]] == [m["id"] for m in CODEX],
          "the model list keeps its own order: its first row is a new chat's model")
    check(cat["codex"]["top"][0] == "gpt-6.2-astra"
          and cat["claude"]["top"] == ["fable", "opus", "sonnet", "haiku"],
          "and every tool carries its ranking beside it, the written Claude list included",
          repr({k: v.get("top") for k, v in cat.items()}))


def main() -> None:
    ranking()
    print("\nall checks passed" if not failures else f"\n{failures} FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
