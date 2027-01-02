#!/usr/bin/env python3
"""Every string the app asks for is in the app's one string table.

    python scripts/test_i18n_keys.py

`app/src/i18n.ts` holds the whole of the app's English text, and `t(key)` — as
`T(...)` at almost every call site, via the `useT()` hook — returns `en[key] ??
key`. That fallback is the problem this script exists for: rename or delete a
key and nothing breaks, nothing is typechecked at runtime, and the screen shows
the key name to a user. `npx tsc --noEmit` would catch it, but it needs
`app/node_modules`, and `npm ci` in `app/` does not currently install (the
lockfile is out of sync with `package.json`; see `docs/audit/`). This check
needs nothing but git and a Python interpreter, which is why it can run in CI.

Three ways a key is referenced, all of them checked:

  * `T('key')` / `t('key')` in a `.ts`/`.tsx` file under `app/`
  * a value in the `ERR_KEYS` table — a daemon error code mapped to a key
  * a key built from a literal prefix and a variable (`limits.tsx` does this),
    which is reported as a reference this script cannot resolve rather than
    passed over in silence

It is not a check that every key is *used*: an unused key is a dead string, not
a broken screen, and the table is written in one place on purpose.

`web/src/lib/i18n.ts` is the panel's equivalent: CI typechecks its `t(key)`
call sites, while this script compares the daemon error-code mappings
(`ERR_KEYS` and `ERR_GENERAL`) across both clients.
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
I18N = ROOT / "app" / "src" / "i18n.ts"
WEB_I18N = ROOT / "web" / "src" / "lib" / "i18n.ts"
DAEMON_DIR = ROOT / "daemon" / "divan"

# Error codes that only the desktop panel receives (phone-link pairing door on
# the desktop, and e-mailed vault unlock codes where the phone uses device lock).
PANEL_ONLY_CODES = {
    "link_off",
    "vault_code_expired",
    "vault_code_mail",
    "vault_code_wait",
    "vault_code_wrong",
}

# Daemon error codes that deliberately do not map through client `errText(...)`:
# either an external CLI's own message is shown verbatim, a component handles
# the code structurally with its own UI state, or the code is raised only on an
# agent-side CLI endpoint that neither client calls.
UNMAPPED_DAEMON_CODES: dict[str, str] = {
    "bad_minutes": "agent/CLI board minutes endpoint only",
    "bad_notice": "resident agent CLI notice endpoint only",
    "bad_reason": "agent CLI captcha/handover open option validation only",
    "bad_until": "agent CLI captcha/handover wait flag validation only",
    "link_unreachable": "handled structurally by PhonePairDialog failed state",
    "no_browser": "agent CLI captcha/handover browser discovery only",
    "previews_off": "agent CLI preview endpoint only",
    "request_refused": "external request tool supplies its own refusal sentence",
    "same_chat": "agent CLI inter-chat note endpoint only",
    "secret_expired": "handled structurally by secret share chip gone state",
    "secret_gone": "handled structurally by secret share chip gone state",
    "secret_not_shareable": "agent CLI secret share endpoint only",
    "secret_not_shared": "handled structurally by secret share chip gone state",
    "ustabasi_refused": "ticket queue CLI supplies its own refusal sentence",
}

CODE_FIRST_ERRORS = {"Err", "CaptchaError", "PeerError", "LinkPeerError", "ResidentError"}
CODE_SECOND_ERRORS = {"VaultError", "ShareError"}

# `T('key'` or `t('key'`, single or double quoted. The word boundary in front
# keeps `format(` and `useT(` out.
CALL = re.compile(r"(?<![A-Za-z0-9_$])[tT]\(\s*(['\"])([A-Za-z0-9_]+)\1")
# `T(cond ? 'a' : 'b')`, which is how the two-step screens pick their text.
TERNARY = re.compile(r"(?<![A-Za-z0-9_$])[tT]\(\s*[^()'\"]+\?\s*"
                     r"(['\"])([A-Za-z0-9_]+)\1\s*:\s*(['\"])([A-Za-z0-9_]+)\3\s*[,)]")
# A lookup table of keys, declared `Record<string, Key>`: the screens that pick
# a key by a daemon-supplied id go through one of these rather than through a
# literal at the call site.
KEY_TABLE = re.compile(r"Record<\s*string\s*,\s*Key\s*>\s*=\s*\{(.*?)\n\}", re.S)
# Every such declaration, whether or not KEY_TABLE can read its body.
DECLARED_TABLE = re.compile(r"Record<\s*string\s*,\s*Key\s*>\s*=")
# A call whose key this script cannot resolve at all: `T(k)`, `T(NAME[x])`.
NON_LITERAL = re.compile(r"(?<![A-Za-z0-9_$])[tT]\(\s*(?![)'\"])")
# `T(NAME[x])` — resolved above from the table's own declaration, so the call
# site itself needs no reading.
KEY_LOOKUP = re.compile(r"(?<![A-Za-z0-9_$])[tT]\(\s*[A-Z][A-Za-z0-9_]*\[")


def tracked(*globs: str) -> list[Path]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", *globs],
                         capture_output=True, text=True, check=True).stdout
    return [ROOT / line for line in out.splitlines() if line]


def table_keys(text: str) -> set[str]:
    """The keys of `const en = { … };`, which ends at the first line that is `};`."""
    start = text.index("const en = {")
    end = text.index("\n};", start)
    body = text[start:end]
    # `key: '…'` at the start of a declaration. Values can contain colons and
    # commas, so the anchor is "after { or , and whitespace".
    return set(re.findall(r"(?:[{,]|^)\s*([A-Za-z_][A-Za-z0-9_]*)\s*:", body, re.M))


def err_map(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for table in ("ERR_KEYS", "ERR_GENERAL"):
        start = text.index(f"const {table}")
        end = text.index("\n};", start)
        for code, key in re.findall(r"([a-z0-9_]+)\s*:\s*'([A-Za-z0-9_]+)'", text[start:end]):
            out[code] = key
    return out


def daemon_error_codes() -> set[str]:
    codes: set[str] = set()
    for path in sorted(DAEMON_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = (node.func.id if isinstance(node.func, ast.Name)
                  else node.func.attr if isinstance(node.func, ast.Attribute)
                  else None)
            code_node: ast.AST | None = None
            if fn in CODE_FIRST_ERRORS and node.args:
                code_node = node.args[0]
            elif fn in CODE_SECOND_ERRORS:
                if len(node.args) >= 2:
                    code_node = node.args[1]
                for kw in node.keywords:
                    if kw.arg == "code":
                        code_node = kw.value
            if isinstance(code_node, ast.Constant) and isinstance(code_node.value, str):
                codes.add(code_node.value)
    return codes


def main() -> int:
    fails: list[str] = []

    def check(ok: bool, label: str, detail: str = "") -> None:
        print(f"  {'ok  ' if ok else 'FAIL'}  {label}" + (f"   {detail}" if not ok else ""))
        if not ok:
            fails.append(label)

    text = I18N.read_text(encoding="utf-8")
    keys = table_keys(text)
    check(len(keys) > 200, f"the table has {len(keys)} keys")
    check("cancel" in keys and "talkEnd" in keys, "and it parsed as a table of keys",
          f"sample missing from {sorted(keys)[:8]}")

    sources = [p for p in tracked("app/*.ts", "app/*.tsx", "app/**/*.ts", "app/**/*.tsx")
               if p != I18N and "node_modules" not in p.parts]
    check(len(sources) > 20, f"{len(sources)} app sources to read")

    missing: list[str] = []
    seen: set[str] = set()
    unresolved: list[str] = []
    tables = 0
    declared = 0
    for path in sources:
        rel = path.relative_to(ROOT)
        body = path.read_text(encoding="utf-8")
        declared += len(DECLARED_TABLE.findall(body))
        for m in KEY_TABLE.finditer(body):
            tables += 1
            n = body[:m.start()].count("\n") + 1
            for key in re.findall(r":\s*'([A-Za-z0-9_]+)'", m.group(1)):
                seen.add(key)
                if key not in keys:
                    missing.append(f"{rel}:{n}  Record<string, Key> -> '{key}'")
        for n, line in enumerate(body.splitlines(), 1):
            found = [k for _, k in CALL.findall(line)]
            found += [k for m in TERNARY.finditer(line) for k in (m.group(2), m.group(4))]
            for key in found:
                seen.add(key)
                if key not in keys:
                    missing.append(f"{rel}:{n}  T('{key}')")
            if NON_LITERAL.search(line) and not found and not KEY_LOOKUP.search(line):
                unresolved.append(f"{rel}:{n}  {line.strip()[:70]}")

    # Lookup tables such as settings.tsx's language labels or terminal.tsx's
    # key bar names: every one declared is read, however many there are. The
    # tables in i18n.ts (ERR_KEYS) are read separately below.
    check(declared > 0 and tables == declared,
          f"{tables} lookup tables of keys, read as well",
          f"{declared} are declared as `Record<string, Key> =`; the ones not read"
          " do not end with a line that is `}`")
    check(len(seen) > 300, f"{len(seen)} distinct keys are asked for by name")
    check(not missing, "every one of them is in the table", "\n        " + "\n        ".join(missing))

    app_errs = err_map(text)
    check(len(app_errs) > 60, f"{len(app_errs)} daemon error codes map to a key in app")
    gone = sorted(k for k in set(app_errs.values()) if k not in keys)
    check(not gone, "and every one of those keys is in the app table too", repr(gone))

    web_text = WEB_I18N.read_text(encoding="utf-8")
    web_keys = table_keys(web_text)
    web_errs = err_map(web_text)
    web_gone = sorted(k for k in set(web_errs.values()) if k not in web_keys)
    check(not web_gone, "every panel error-code key is in the panel table", repr(web_gone))
    missing_on_web = sorted(set(app_errs) - set(web_errs))
    extra_on_web = sorted(set(web_errs) - set(app_errs) - PANEL_ONLY_CODES)
    stale_panel_only = sorted(PANEL_ONLY_CODES - set(web_errs))
    check(not missing_on_web and not extra_on_web and not stale_panel_only,
          "both clients map the same daemon error codes (apart from panel-only codes)",
          f"missing_on_web={missing_on_web} extra_on_web={extra_on_web} stale_panel_only={stale_panel_only}")

    daemon_codes = daemon_error_codes()
    check(len(daemon_codes) > 100, f"{len(daemon_codes)} literal error codes raised in daemon")
    known = set(app_errs) | PANEL_ONLY_CODES | set(UNMAPPED_DAEMON_CODES)
    unmapped = sorted(daemon_codes - known)
    stale_exceptions = sorted((set(UNMAPPED_DAEMON_CODES) - daemon_codes) | (set(UNMAPPED_DAEMON_CODES) & set(web_errs)))
    check(not unmapped and not stale_exceptions,
          "every daemon error code is mapped in both clients or listed with a reason",
          f"unmapped={unmapped} stale_exceptions={stale_exceptions}")

    # Not a failure: a key this script cannot resolve is a key a person has to
    # read. It is printed so that "no missing keys" is not mistaken for "every
    # reference was checked".
    print(f"\n{len(unresolved)} reference(s) built from a variable, not checked here:")
    for u in unresolved:
        print(f"   {u}")

    print(f"\n{'all good' if not fails else str(len(fails)) + ' failed'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
