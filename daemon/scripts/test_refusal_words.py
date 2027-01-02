#!/usr/bin/env python3
"""The tunnel's refusal and lock push words in English and installed packs.

    python scripts/test_refusal_words.py

Every refusal `_admit` can send has English words, and installed language packs
have matching keys. A clean checkout needs no private language pack to pass.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

DAEMON = Path(__file__).resolve().parents[1]
ROOT = DAEMON.parent
sys.path.insert(0, str(DAEMON))

from testkit import make_checks

failures, check = make_checks()


def panel_kinds(lang: str) -> set[str]:
    """The refusal kinds the panel has words for in one language."""
    if lang != "en":
        from divan.lang import load
        return set(load(lang, "web/refusal").get("text", {}))
    src = (ROOT / "web" / "src" / "lib" / "refusal.ts").read_text()
    block = re.search(rf"^  {lang}: \{{\n(.*?)^  \}},", src, re.S | re.M)
    return set(re.findall(r"^    (\w+): \{", block.group(1), re.M)) if block else set()


def main() -> None:
    print("1. the panel's refusals")
    server = (DAEMON / "divan" / "server.py").read_text()
    sent = set(re.findall(r'"(\w+)"', server)) & {
        "not_tunnel_device", "tunnel_only", "revoked", "no_token", "unknown_token"}
    sent |= {"locked"} if 'f"locked:' in server else set()
    en, tr = panel_kinds("en"), panel_kinds("tr")
    check(len(sent) == 6, "the daemon sends six reasons", repr(sorted(sent)))
    check(sent <= en, "each has English words", repr(sent - en))
    if tr:
        check(en == tr, "the installed pack names the same kinds", repr(en ^ tr))
    else:
        print("  SKIP  optional panel language pack is not installed; English is the fallback")

    print("\n2. the lock's push")
    from divan.server import TUNNEL_PUSH_TEXT
    langs = sorted(TUNNEL_PUSH_TEXT)
    check("en" in langs, "English is always available", repr(langs))
    check(all(TUNNEL_PUSH_TEXT[lang].keys() == TUNNEL_PUSH_TEXT["en"].keys() for lang in langs),
          "every language has every message")
    holes = {lang: {k: set(re.findall(r"\{(\w+)\}", v)) for k, v in TUNNEL_PUSH_TEXT[lang].items()}
             for lang in langs}
    check(all(holes[lang] == holes["en"] for lang in langs), "with the same placeholders", repr(holes))
    check(all("divan unlock {addr}" in TUNNEL_PUSH_TEXT[lang]["locked"] for lang in langs),
          "the lock says how to lift it, in each")

    print(f"\n{'all good' if not failures else str(len(failures)) + ' failed'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
