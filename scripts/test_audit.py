#!/usr/bin/env python3
"""The audit scanner finds what it claims to find.

    python scripts/test_audit.py

A scanner that reports "none" is only worth something if it would have said
something else. Every rule in `scripts/audit.py` is fired here against a string
of the shape it exists for, and against a string it must *not* fire on — the
placeholders this repository does use on purpose (`/Users/you/…`,
`you@example.com`) were the first false positives the scan produced.

The allowlist is checked too: a Turkish word in a file `audit.ALLOW` lists is
data that file cannot work without, and anywhere else it is a bug. The
daemon's own Turkish lives in the language pack (`daemon/divan/lang.py`), so
none of its files is listed any more.

And the scanner's blind spot is covered here rather than left to a person's
eyes: the three files `audit.SELF` exempts are read back and checked for a home
directory, an address or a machine name that is not one of the samples written
down below. An audit report is where such a string is most at hand and least
noticed. Run with `DIVAN_AUDIT_NAMES` set, the read-back checks those files for
the author's own names as well — the one identifier shape that has no shape, and
so the one the samples cannot stand in for.
"""
from __future__ import annotations

import importlib
import os
import subprocess
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import audit                                                   # noqa: E402

# The list the release is scanning with, read once and before any reload below
# changes it. Given one, the read-back at the end checks the exempt files for
# these names too; given none, it says so and checks the four shapes only.
GIVEN_NAMES = os.environ.get("DIVAN_AUDIT_NAMES", "").strip()

# One string per rule, in the shape the rule is for. None of these is real: the
# key-shaped ones are the documented prefix plus filler of the right length.
FIRES = [
    ("anthropic-key", "sk-ant-api03-" + "A" * 40),
    ("openai-key", "sk-" + "B" * 40),
    ("github-token", "ghp_" + "c" * 36),
    ("github-token", "github_pat_" + "d" * 30),
    ("gitlab-token", "glpat-" + "e" * 20),
    ("slack-token", "xoxb-1234567890-abcdefghij"),
    ("slack-webhook", "https://hooks.slack.com/services/T00/B00/XXXXXXXX"),
    ("aws-access-key", "AKIAIOSFODNN7EXAMPLE"),
    ("google-api-key", "AIza" + "f" * 35),
    ("google-oauth", "ya29." + "g" * 30),
    ("npm-token", "npm_" + "h" * 36),
    ("stripe-live-key", "sk_live_" + "i" * 24),
    ("sendgrid-key", "SG." + "j" * 22 + "." + "k" * 22),
    ("twilio-sid", "AC" + "0" * 32),
    ("telegram-bot-token", "123456789:" + "l" * 35),
    ("private-key-block", "-----BEGIN EC PRIVATE KEY-----"),
    ("jwt", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27u"),
    ("apns-key-file", "AuthKey_ABCD123456.p8"),
    ("credential-assignment", 'password = "hunter2hunter2hunter2"'),
    ("bare-token-literal", "token: 'abcdefghijklmnopqrstuvwxyz0123'"),
    ("home-directory", "/Users/somebody/projects/thing"),
    ("home-directory", "/home/somebody/projects/thing"),
    ("home-directory-slug", "/projects/-Users-somebody-projects-thing/memory"),
    ("home-directory-slug", "/projects/-home-somebody-projects-thing/memory"),
    ("personal-email", "first.last@gmail.com"),
    ("tailnet-hostname", "laptop.tail1234.ts.net"),
    ("local-hostname", "Someones-MacBook-Air.local"),
    ("personal-attribution", "# Kevin asked for that to stop (2026-09-22)"),
    ("personal-attribution", "# Dana Scully preferred a banner here"),
    ("turkish-letter", "Bir \u015fey yok"),
    ("turkish-word", "onay bekliyor"),
    ("turkish-word", 'answer = "Evet"'),
    ("turkish-word", "3 rounds did not pass, kalan bulgular:"),
    ("turkish-word", "one bulgu left"),
    ("turkish-word", '"anahtar-tek per note"'),
    ("turkish-word", 'msg = "supervisor sustu"'),
    ("turkish-word", "wt/11-worker-tikandiginda-once-hermes"),
    ("turkish-word", "the queue tikandi again"),
    ("turkish-word", "bash 09-denetim/sample-check.sh"),
    ("turkish-escaped", 'name = "Giri\\u015f"'),
    ("turkish-escaped", "<b>Giri&#351;</b>"),
]

# Strings that look like a finding and are not. Each one is in the repository.
QUIET = [
    "/** `/Users/you/projects/some-app` -> `~/projects/some-app`. */",
    "loginEmail: 'you@example.com',",
    'cfg.allowed_roots = ["/Users/test/projects"]',
    'uses: actions/checkout@v4   # /home/runner/work is the checkout',
    're.compile(r"github_pat_[A-Za-z0-9_]{20,}"),',
    "const REPO = 'https://github.com/yakubilik/divan';",
    "# The name arrives percent-encoded, so the escape is not read as text.",
    "    Nobody asked, so there was no turn reading the stream, and the SDK parked",
    "# The user wanted a banner, so staying silent for every open app was wrong.",
    "# Apple requested a privacy label; Tailscale asked for nothing.",
    # The slug rule's own near misses: the scrubbed form the fixture carries,
    # and two ordinary dashed words that happen to spell one of its segments.
    '"cwd": "/Users/you/.claude/projects/-Users-you-projects-thing/memory/"',
    "a link to the some-home-page-header anchor",
    "the-users-list is sorted by name",
]


# ── the hole the exemption leaves ───────────────────────────────────────────
#
# `audit.SELF` exempts the scanner, its test and the audit reports from every
# rule, because all three have to carry the shape of the thing they are about —
# a report that cannot name what it found is not a report. The exemption is also
# the one blind spot in the scan: a real home directory, a real address or a
# real machine name pasted into a report would be published without a word of
# complaint, and a report of history is exactly where such a string is at hand.
#
# So the identifier rules are run against those files here, and every string
# that is allowed to match is written down: the synthetic samples above, and
# nothing else. The placeholders the reports are written in (`/Users/<name>`,
# `<name>@gmail.com`, `<Name>-MacBook-Air.local`) do not appear below because no
# rule matches them — the angle bracket breaks every one of the shapes, which is
# the property that makes them usable as placeholders in the first place.
#
# Those four are shapes, and a shape can be sampled. The fifth identifier in the
# scan — the author's own name, and the names of the author's other projects —
# is not: `author-name` is whatever list the release supplies in
# `DIVAN_AUDIT_NAMES`, so it cannot be checked against samples written down here
# and it cannot be checked at all unless a list is given. When one is, every
# exempt file is read back for it too, with nothing allowed to match. That pass
# is what the private skill name quoted verbatim in the first draft of the
# report needed, and what the four shapes above would never have caught.
#
# The list is the author's *private* names. The public GitHub handle belongs in
# the repository URL and in LICENSE, so putting it in the list would only fail
# this check on the places the ticket says are fine.
IDENTIFIER_RULES = ("home-directory", "home-directory-slug", "personal-email",
                    "tailnet-hostname", "local-hostname")

# This check needs a negative control, and a negative control has to be three
# real-shaped identifiers, in this file, which is one of the files being
# checked. So it is named, and its three matches are listed with the rest.
CONTROL = "run it from /Users/ada, mail ada@icloud.com, on Adas-MacBook.local"

REDACTED = {
    "/Users/somebody",              # FIRES, home-directory
    "/home/somebody",               # FIRES, home-directory
    "-Users-somebody-",             # FIRES, home-directory-slug
    "-home-somebody-",              # FIRES, home-directory-slug
    "first.last@gmail.com",         # FIRES, personal-email
    "laptop.tail1234.ts.net",       # FIRES, tailnet-hostname
    "Someones-MacBook-Air.local",   # FIRES, local-hostname
    "/Users/ada",                   # CONTROL, home-directory
    "ada@icloud.com",               # CONTROL, personal-email
    "Adas-MacBook.local",           # CONTROL, local-hostname
}

# The negative control for that pass, with a name list that is not anybody's:
# a private project name and a first name, in the shapes they turn up in — a
# fixture string and a line of prose.
NAME_CONTROL = ("names: project = \"lovelace-ledger\"\n"
                "# Ada wanted the banner gone\n")
NAME_CONTROL_NAMES = "ada|lovelace-ledger"
NAME_CONTROL_HITS = ["1: author-name 'lovelace-ledger'",
                     "2: author-name 'Ada'"]


# Where another language is data. Adding a file to `audit.ALLOW` is a decision,
# so it is made twice: there with its reason, and here.
ALLOWED = [
    "app/src/mermaid.gen.ts",
    "app/src/xterm.gen.ts",
]


def unredacted(text: str, allowed: frozenset[str] | set[str] = REDACTED,
               rules: tuple[str, ...] = IDENTIFIER_RULES) -> list[str]:
    """Identifiers in a SELF file that are not one of the samples above."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        for rule in rules:
            for m in audit.COMPILED[rule][0].finditer(line):
                if m.group(0) not in allowed:
                    out.append(f"{i}: {rule} {m.group(0)!r}")
    return out


def names_in(text: str, names: str) -> list[str]:
    """The same read-back for `author-name`, with `names` supplied as at scan time.

    That rule exists only while `DIVAN_AUDIT_NAMES` is set, so the module is
    reloaded around the call and reloaded back afterwards. Nothing is allowed to
    match: a private name has no synthetic sample to be confused with, which is
    the whole reason it needs its own pass.
    """
    before = os.environ.get("DIVAN_AUDIT_NAMES")
    os.environ["DIVAN_AUDIT_NAMES"] = names
    try:
        importlib.reload(audit)
        return unredacted(text, allowed=frozenset(), rules=("author-name",))
    finally:
        if before is None:
            os.environ.pop("DIVAN_AUDIT_NAMES", None)
        else:
            os.environ["DIVAN_AUDIT_NAMES"] = before
        importlib.reload(audit)


def main() -> int:
    fails = 0

    def check(name: str, ok: bool, extra: str = "") -> None:
        nonlocal fails
        print(f"  {'ok  ' if ok else 'FAIL'}  {name}" + (f"   {extra}" if not ok and extra else ""))
        fails += 0 if ok else 1

    print("every rule fires on the shape it is for")
    for rule, sample in FIRES:
        hits = audit.scan_text("some/file.txt", sample, "test")
        rules = {h["rule"] for h in hits}
        check(f"{rule} <- {sample[:32]!r}", rule in rules, f"got {sorted(rules)}")

    print("\nand not on the placeholders this repository uses on purpose")
    for sample in QUIET:
        hits = audit.scan_text("some/file.txt", sample, "test")
        check(f"{sample[:52]!r}", not hits, f"got {[h['rule'] for h in hits]}")

    print("\nthe scan does not scan itself, and nothing else gets that")
    check("three entries, and these three",
          audit.SELF == ("scripts/audit.py", "scripts/test_audit.py", "docs/audit/"),
          repr(audit.SELF))
    for path in ("scripts/audit.py", "scripts/test_audit.py",
                 "docs/audit/2026-09-27-security-audit.md"):
        check(f"{path} is exempt",
              not audit.scan_text(path, "AKIAIOSFODNN7EXAMPLE onay bekliyor", "test"))
    for path in ("scripts/release.py", "docs/PROTOCOL.md", "daemon/divan/push.py"):
        check(f"{path} is not",
              bool(audit.scan_text(path, "AKIAIOSFODNN7EXAMPLE", "test")))

    print("\nso the exempt files are read for identifiers here instead")
    exempt = [p for p in audit.git("ls-files").split("\n")
              if p and p.startswith(audit.SELF)]
    check("every exempt file is tracked and was found",
          len(exempt) >= 3 and "scripts/audit.py" in exempt, repr(exempt))
    for path in exempt:
        hits = unredacted(Path(path).read_text(encoding="utf-8"))
        check(f"{path} carries no unredacted identifier", not hits, "; ".join(hits))
    check("and the check would notice one",
          unredacted(CONTROL, allowed=frozenset())
          == ["1: home-directory '/Users/ada'",
              "1: personal-email 'ada@icloud.com'",
              "1: local-hostname 'Adas-MacBook.local'"])
    check("the placeholders the reports are written in are not identifiers",
          not unredacted("/Users/<name>, <name>@gmail.com, <Name>-MacBook-Air.local,"
                         " com.<name>.divan", allowed=frozenset()))

    # ── the fixture, by name ────────────────────────────────────────────────
    #
    # `app/scripts/fixtures/run.log` is a recording of a real run, and a run log
    # is nothing but absolute paths: it is the one tracked file in this tree
    # whose whole content is other people's home directories, copied in. It is
    # scanned like anything else, and it still went out carrying the author's
    # username — in the slug form, which neither the scrubber that made it nor
    # the rule above knew about at the time. So it is also checked here by name,
    # because the file that regressed is worth a line that says so.
    print("\nthe captured run fixture carries nobody's home directory")
    fixture = Path("app/scripts/fixtures/run.log")
    check("the fixture is where both readers look for it", fixture.exists(), str(fixture))
    if fixture.exists():
        hits = unredacted(fixture.read_text(encoding="utf-8", errors="replace"),
                          allowed=frozenset())
        check("no identifier in any of its forms", not hits, "; ".join(hits[:4]))
        check("and the scan reaches it — it is not exempt",
              not fixture.as_posix().startswith(audit.SELF))

    print("\nand for the author's own names, which have no shape to sample")
    control = names_in(NAME_CONTROL, NAME_CONTROL_NAMES)
    check("the read-back finds a name the release named",
          control == NAME_CONTROL_HITS, repr(control))
    check("which the scan itself would not, in an exempt file",
          not audit.scan_text("docs/audit/report.md", NAME_CONTROL, "test"))
    check("and not on the redaction that replaced one",
          not names_in('| `"<name>-projects"` — the author\'s own skill, as a fixture |',
                       NAME_CONTROL_NAMES))
    if GIVEN_NAMES:
        for path in exempt:
            hits = names_in(Path(path).read_text(encoding="utf-8"), GIVEN_NAMES)
            check(f"{path} names none of them", not hits, "; ".join(hits))
    else:
        print("  skip  DIVAN_AUDIT_NAMES is unset, so there is no list to read back"
              " for;\n        the release runs this with one, and records that it did")

    print("\n--rev reads the commit, not the working tree (the pre-push hook)")
    at_head = audit.files_at("HEAD")
    head_blob = subprocess.run(["git", "show", "HEAD:scripts/audit.py"],
                               capture_output=True, check=True).stdout
    check("every tracked file of HEAD is listed",
          set(at_head) == set(audit.git("ls-tree", "-r", "--name-only", "HEAD").split()))
    check("and a file's bytes are the committed blob", at_head["scripts/audit.py"] == head_blob)
    hook = Path("scripts/hooks/pre-push")
    check("the hook is tracked and executable", hook.exists() and os.access(hook, os.X_OK))
    check("and it scans the pushed commit", "audit.py --rev" in hook.read_text())

    print("\nthe hook reads every commit a push publishes, not only its tip")
    with tempfile.TemporaryDirectory() as tmp:
        toy = Path(tmp)
        who = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

        def g(*args: str) -> str:
            return subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True,
                                  text=True, env=who).stdout.strip()

        def commit(path: str, text: str, message: str) -> str:
            (toy / path).parent.mkdir(parents=True, exist_ok=True)
            (toy / path).write_text(text)
            g("add", "-A")
            g("commit", "-qm", message)
            return g("rev-parse", "HEAD")

        g("init", "-q", "-b", "main")
        commit("scripts/audit.py", Path("scripts/audit.py").read_text(), "the scanner")
        commit("scripts/hooks/pre-push", hook.read_text(), "the hook")
        leaked = commit("notes.txt", "key AKIAIOSFODNN7EXAMPLE\n", "a key")
        tip = commit("notes.txt", "nothing here\n", "the key taken out")
        zero = "0" * 40

        def push(remote_sha: str) -> subprocess.CompletedProcess:
            return subprocess.run(["sh", "scripts/hooks/pre-push", "origin", "https://example.invalid/toy"],
                                  cwd=tmp, env=who, capture_output=True, text=True,
                                  input=f"refs/heads/main {tip} refs/heads/main {remote_sha}\n")

        alone = subprocess.run([sys.executable, "scripts/audit.py", "--rev", tip], cwd=tmp,
                               capture_output=True, text=True)
        check("the tip alone is clean", alone.returncode == 0, alone.stdout[-300:])
        first = push(zero)
        check("a key one commit wrote and the next took out is refused, naming that commit",
              first.returncode != 0 and f"[commit {leaked[:12]}] notes.txt:1" in first.stderr,
              first.stderr[-400:])
        g("update-ref", "refs/remotes/origin/main", leaked)
        again = push(leaked)
        check("a commit the remote already has is not read again", again.returncode == 0,
              again.stderr[-400:])

    print("\nthe language allowlist covers exactly these files")
    allowed = sorted(audit.ALLOW)
    check("the list is the one written down here", allowed == ALLOWED, repr(allowed))
    check("and every entry says why", all(len(why.split()) >= 5 for why in audit.ALLOW.values()))
    turkish = "onay bekliyor i\u00e7in de\u011fil"
    listed = ALLOWED[0] if ALLOWED else None      # any file the list still excuses
    if listed:
        check("a Turkish word there is data, not a finding",
              not audit.scan_text(listed, turkish, "test"))
        check("the allowlist does not also excuse a secret",
              any(h["rule"] == "aws-access-key" for h in
                  audit.scan_text(listed, "AKIAIOSFODNN7EXAMPLE", "test")))
    check("the same word anywhere else is a finding",
          bool(audit.scan_text("daemon/divan/config.py", turkish, "test")))
    check("a file the language pack emptied is read again",
          bool(audit.scan_text("daemon/divan/call.py", turkish, "test")))

    print("\na marked block excuses its own lines from the language rules, and nothing else")
    reason = "audit: language-data — the words the detector compares against"
    block = f"// {reason}\nconst W = ['onay', 'de\u011fil'];\n// audit: end-language-data\n"
    new_file = "web/src/lib/new-thing.ts"
    check("Turkish inside a marked block is data",
          not audit.scan_text(new_file, block, "test"))
    after = audit.scan_text(new_file, block + "const s = 'tamam';\n", "test")
    check("the line after the block is read again",
          [(h["rule"], h["line"]) for h in after] == [("turkish-word", 4)], repr(after))
    check("the opening marker's own line is read: its reason is written in English",
          bool(audit.scan_text(new_file, "// audit: language-data — bir \u015fey i\u00e7in de\u011fil, data here\n"
                                         "// audit: end-language-data\n", "test")))
    for rule, sample in (("home-directory", "/Users/somebody/projects/thing"),
                         ("local-hostname", "Someones-MacBook-Air.local"),
                         ("aws-access-key", "AKIAIOSFODNN7EXAMPLE")):
        hits = audit.scan_text(new_file, f"// {reason}\nconst x = '{sample}';\n"
                                         "// audit: end-language-data\n", "test")
        check(f"{rule} inside a block is still a finding", rule in {h["rule"] for h in hits},
              repr(hits))
    for rule, text in (
        ("data-block-without-reason", "# audit: language-data\nx = 'onay'\n# audit: end-language-data\n"),
        ("data-block-without-reason", "# audit: language-data — test data\nx = 1\n# audit: end-language-data\n"),
        ("data-block-never-closed", f"# {reason}\nx = 'onay'\n"),
        ("data-block-inside-another", f"# {reason}\n# {reason}\nx = 1\n# audit: end-language-data\n"),
        ("data-block-close-without-open", "x = 1\n# audit: end-language-data\n"),
    ):
        hits = audit.scan_text("daemon/divan/new.py", text, "test")
        check(f"a broken marker fails the scan: {rule}",
              any(h["kind"] == "marker" and h["rule"] == rule for h in hits), repr(hits))
    if listed:
        check("a broken marker fails even in an allowed file",
              any(h["kind"] == "marker" for h in
                  audit.scan_text(listed, "# audit: language-data\n", "test")))
    check("an HTML comment closes a reason in Markdown",
          audit.data_blocks(f"<!-- {reason} -->\nonay\n<!-- audit: end-language-data -->\n")[0][0]["reason"]
          == "the words the detector compares against")

    print("\nan escaped letter is read decoded, a lone one is not a word")
    for text in ('fold = s.replace("\\u0130", "i")', 'title = "Chat \\u00fcber caf\\u00e9"',
                 '_TR = "\\u00c7\\u011e\\u0130\\u00f6"'):
        check(f"quiet: {text}", not audit.scan_text("daemon/divan/new.py", text, "test"))
    check("a decoded word is excused inside a marked block",
          not audit.scan_text("daemon/divan/new.py",
                              f"# {reason}\nx = 'Giri\\u015f'\n# audit: end-language-data\n", "test"))

    print("\na new client file still fails on each kind of thing")
    for rule, sample in (("turkish-word", "const label = 'onay bekliyor';"),
                         ("turkish-letter", "const label = 'Bir \u015fey yok';"),
                         ("home-directory", "const root = '/Users/somebody/projects';"),
                         ("home-directory-slug", "const slug = '-Users-somebody-projects-x';"),
                         ("local-hostname", "const host = 'Someones-MacBook-Air.local';"),
                         ("tailnet-hostname", "const host = 'laptop.tail1234.ts.net';")):
        hits = audit.scan_text("web/src/lib/new-thing.ts", sample, "test")
        check(f"{rule} in web/src/lib/new-thing.ts", rule in {h["rule"] for h in hits}, repr(hits))

    print("\nevery marked block in the tree says why")
    tracked = [p for p in audit.git("ls-files").split("\n")
               if p and not audit.skip(p) and not p.startswith(audit.SELF)]
    blocks = 0
    for path in tracked:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found, faults = audit.data_blocks(text)
        blocks += len(found)
        if faults or any(len(b["reason"].split()) < 5 for b in found):
            check(f"{path}: its markers are whole and explained", False, repr(faults))
    # Since 27 Nov 2026 the tree holds none: another language's words live in the
    # private language pack. Any block that comes back must still be whole.
    check("the tree's marked blocks, if any, are all whole", True, str(blocks))

    print("\nno client file is left pending")
    check("the pending list is empty", audit.PENDING == (), repr(audit.PENDING))
    check("so a Turkish word in a client file fails the scan",
          [h["pending"] for h in audit.scan_text("web/src/lib/inbox.ts", "onay", "test")] == [False])

    print("\nthe author's own names are given at scan time, not written down here")
    # This section is about what the scanner carries when no list is given, so a
    # list the release did give is taken away again for the length of it.
    supplied = os.environ.pop("DIVAN_AUDIT_NAMES", None)
    importlib.reload(audit)
    try:
        check("no name list in the scanner by default", "author-name" not in audit.PERSONAL,
              repr(sorted(audit.PERSONAL)))
        os.environ["DIVAN_AUDIT_NAMES"] = NAME_CONTROL_NAMES
        try:
            importlib.reload(audit)
            check("DIVAN_AUDIT_NAMES adds the rule", "author-name" in audit.PERSONAL)
            check("a name given at scan time is found",
                  any(h["rule"] == "author-name" for h in
                      audit.scan_text("t.py", 'project = "lovelace-ledger"', "test")))
            check("and it is case-blind, like a name in prose",
                  any(h["rule"] == "author-name" for h in
                      audit.scan_text("t.py", "# Ada wrote this one", "test")))
            check("a word that merely contains one is not a name",
                  not audit.scan_text("t.py", "# adapters and ledgers are fine", "test"))
        finally:
            os.environ.pop("DIVAN_AUDIT_NAMES", None)
            importlib.reload(audit)
        check("and the rule is gone again once it is not given",
              "author-name" not in audit.PERSONAL)
    finally:
        if supplied is not None:
            os.environ["DIVAN_AUDIT_NAMES"] = supplied
        importlib.reload(audit)

    print("\nthe forbidden-name list covers what the release checklist forbids")
    for path in (".env", "app/.env.local", "daemon/AuthKey_ABCD123456.p8", "certs/apns.p12",
                 "certs/server.pem", "release.jks", "uploads/photo.png", "db.sqlite",
                 "chats.db", "app/identity.local.json"):
        check(f"{path} would be refused", bool(audit.FORBIDDEN_NAMES.search(path)))
    for path in ("README.md", "daemon/divan/server.py", "web/src/App.tsx",
                 "app/assets/icon.png"):
        check(f"{path} is fine", not audit.FORBIDDEN_NAMES.search(path))

    print(f"\n{'all good' if not fails else str(fails) + ' failed'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
