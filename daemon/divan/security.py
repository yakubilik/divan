"""Dangerous-command detection, path allowlist, secret redaction."""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import os
import re
import shlex
import stat
import sys
import tempfile
import time
from collections.abc import Iterator, Set
from contextvars import ContextVar
from pathlib import Path
from typing import NamedTuple

import httpx
import jwt

from . import askpass, keychain, lang, legacy, secret_values
from .secrets import FAMILIES, find as find_secrets

# The daemon's data home by name, now and before the rename: the migration
# leaves the old path as a symlink, so it reaches the same files.
_HOME_NAMES = r"(?:\.divan|" + re.escape(legacy.HOME_NAME) + ")"

log = logging.getLogger("rac.security")

# Why a command is put to the phone. These three and nothing else (Yakup, 15
# Oct 2026): a question about a harmless command is one he cannot answer in
# time, and a question nobody answers is a denial the agent then works around.
# Everything that is not one of these runs without asking.
MONEY = "spends money"
EXPOSURE = "exposes the machine or a secret"
DESTRUCTION = "can destroy the machine or your data"
CATEGORIES = (MONEY, EXPOSURE, DESTRUCTION)
# How config.toml names them in `ask_for`.
CATEGORY_KEYS = {"money": MONEY, "exposure": EXPOSURE, "destruction": DESTRUCTION}


def asked(reason: str | None, ask_for: list[str] | None) -> str | None:
    """The reason, if its category is one this machine still asks about.

    `ask_for` is Config.ask_for: on 28 Oct 2026 Yakup kept only "money", so
    exposure and destruction run without a word there.
    """
    if not reason or ask_for is None:
        return reason
    wanted = tuple(CATEGORY_KEYS[k] for k in ask_for if k in CATEGORY_KEYS)
    return reason if reason.startswith(wanted) else None


class Rule(NamedTuple):
    category: str
    pattern: re.Pattern
    why: str

    def reason(self) -> str:
        return f"{self.category}: {self.why}"


def _rule(category: str, pattern: str, why: str, flags: int = 0) -> Rule:
    return Rule(category, re.compile(pattern, flags), why)


# `git` and up to eight of its own options (`-C DIR`, `-c KEY=VALUE`,
# `--git-dir DIR`, `--bare`), read without going back over them: a line made
# of nothing else is read in the same time from each `git` in it.
_GIT = r"\bgit(?>(?:\s+(?:(?:-[Cc]|--(?:git-dir|work-tree|namespace|exec-path))\s+\S+|-\S+)){0,8})\s+"

# What a regex can still say: these have one spelling, and no path to resolve.
# They are matched against the command's *code* — quoted strings and heredoc
# bodies blanked out (`_code`) — so a commit message or a JSON file that
# mentions one is not one, while a command another one runs is
# (`git submodule foreach git reset --hard`, `find … -execdir git reset --hard`,
# `ssh host git reset --hard`). `rm`, `git push`, `find`, `chmod`, `kill*`, the
# shutdown family, a download piped into a shell and the money and exposure
# commands are parsed instead, further down.
RULES = [
    _rule(DESTRUCTION, _GIT + r"reset\b[^|;&\n]{0,256}?\s--hard\b", "git reset --hard throws away uncommitted work"),
    _rule(DESTRUCTION, _GIT + r"(?:filter-branch|filter-repo)\b", "rewrites git history"),
    _rule(DESTRUCTION, r"\bdd\s+[^|;&\n]*\bof=/dev/", "dd onto a disk"),
    _rule(DESTRUCTION, r"\bmkfs\.", "formats a disk"),
    _rule(DESTRUCTION, r"\bdiskutil\s+(?:\S+\s+)?(?:erase\w*|zeroDisk|randomDisk|secureErase|"
                       r"partitionDisk|reformat|deleteContainer|deleteVolume)\b", "erases a disk"),
    _rule(DESTRUCTION, r">\s*/dev/r?(?:sd[a-z]|disk\d)", "writes straight onto a disk"),
    _rule(DESTRUCTION, r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "a fork bomb"),
    _rule(DESTRUCTION, r"security\s+delete-(?:keychain|generic-password|internet-password)",
          "deletes from the keychain"),
    _rule(DESTRUCTION, r"\blaunchctl\s+(?:unload|bootout|disable|remove)\b",
          "stops a background service (the daemon is one)"),
    _rule(DESTRUCTION, r"\bdropdb\b", "drops a database"),
    _rule(DESTRUCTION, r"\bfirebase\s+(?:firestore:delete\b[^|;&\n]*(?:--all-collections|-r\b|--recursive)"
                       r"|database:remove\b)", "deletes a Firebase database"),
    _rule(EXPOSURE, r"\b(?:sh|bash|zsh|dash|ksh|eval|source)\b[^|;&\n]*[$<]\(\s*(?:curl|wget)\b",
          "runs a script straight from the internet"),
    _rule(EXPOSURE, r"socketfilterfw\b[^|;&\n]*--setglobalstate\s+off|\bpfctl\s+-d\b"
                    r"|\bspctl\s+--(?:master|global)-disable\b|\bcsrutil\s+disable\b"
                    r"|\bsystemsetup\s+-setremotelogin\s+on\b|\bufw\s+disable\b",
          "turns off the firewall or a system protection"),
    _rule(EXPOSURE, r"\bngrok\s+(?:http|tcp|tls|start)\b|\bcloudflared\s+(?:tunnel\b[^|;&\n]*"
                    r"(?:\brun\b|--url)|access\s+tcp)|\btailscale\s+funnel\s+(?!(?:status|reset|off)\b)\S"
                    r"|\b(?:lt|localtunnel)\s+[^|;&\n]*--port\b|\bssh\s+[^|;&\n]*-R\s*\S"
                    r"|\bserveo\.net\b|\blocalhost\.run\b",
          "opens this machine to the internet"),
]

# Inside a python/node/perl script, which a regex over the shell cannot see.
SCRIPT_RULES = [
    # Python deleting a tree is `rm -r` with the path hidden inside a string.
    _rule(DESTRUCTION, r"\brmtree\s*\(", "deletes a folder tree from a script"),
]

# The sign-ins and the push key: even reading these puts a token in a chat.
_CREDENTIALS = _rule(EXPOSURE, r"\.credentials\.json|" + _HOME_NAMES + r"/apns/",
                     "reads a sign-in token or the push key")

_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
_INTERPRETERS = re.compile(r"^(?:python[0-9.]*|node|nodejs|deno|bun|perl|ruby|osascript)$")
_SQL_CLIENTS = {"sqlite3", "psql", "mysql", "mariadb", "mongosh", "mongo", "redis-cli"}
_POWER = {"shutdown", "reboot", "halt", "poweroff"}
# Words that run the command after them, so the command comes after their
# options, and the options of each that take the next word as their value.
_NPX_TAKES_VALUE = frozenset({"-p", "--package"})
_TIMEOUT_TAKES_VALUE = frozenset({"-s", "--signal", "-k", "--kill-after"})
_WRAPPERS: dict[str, frozenset[str]] = {
    "command": frozenset(), "builtin": frozenset(), "nohup": frozenset(), "noglob": frozenset(),
    "setsid": frozenset(), "exec": frozenset({"-a"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"}),
    "xargs": frozenset({"-n", "-I", "-J", "-L", "-P", "-R", "-S", "-s", "-d", "-E", "-a", "--max-args",
                        "--max-lines", "--max-procs", "--max-chars", "--delimiter", "--arg-file"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "npx": _NPX_TAKES_VALUE, "bunx": _NPX_TAKES_VALUE, "pnpx": _NPX_TAKES_VALUE,
    "timeout": _TIMEOUT_TAKES_VALUE, "gtimeout": _TIMEOUT_TAKES_VALUE,
}
# How many words after its options are the wrapper's own: `timeout 60 cmd`.
_WRAPPER_WORDS = {"timeout": 1, "gtimeout": 1}
# Shell words in front of a command that are not one: `for …; do X`, `if …; then X`, `! X`.
_KEYWORDS = {"if", "then", "elif", "else", "do", "while", "until", "!"}
_SUDO_TAKES_VALUE = {"-u", "-g", "-h", "-p", "-C", "-D", "-U", "-T", "-R"}
_GIT_TAKES_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
_OPERATORS = frozenset(";<>|&\n")
# What a run of operator characters is made of: redirections, and the words
# that end one command and start the next.
_OPERATOR_PIECE = re.compile(r"&>>|&>|<<<|<<|<>|<&|>>|>&|>\||<|>|&&|\|\||\|&|;;|\||;|&|\n")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SUBSTITUTION = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
_GLOB = re.compile(r"[*?\[]|(?<!\$)\{")
_EVERYTHING = {"*", ".*", "{*,.*}", "{.*,*}", "{,.}*", ".[!.]*"}
_OPEN_MODE = re.compile(r"^(0?777|[ugoa]*a[ugoa]*[+=]rwx|ugo[+=]rwx)$")
# The daemon's own folder: its config, its database. Uploads, the log and the
# accounts' memory and skills are what a chat works in all day, and so is a
# chat's own folder under scratch/ (its TMPDIR since 5 Nov 2026) — but not
# scratch/ itself, which holds every chat's.
_OPEN_PARTS = r"(?:(?:uploads|logs|accounts)(?:/|$)|scratch/(?!\.\.?(?:/|$))[^/]+)"
_DAEMON_HOME = re.compile(r"(?<![\w.-])" + _HOME_NAMES + r"(?:/(?!" + _OPEN_PARTS + r")|$)")
_SQL_WRITES = re.compile(
    # `replace(` is the string function, which reads; only the REPLACE statement
    # writes. A night watch select over chat events asked like a delete (31 Oct 2026).
    r"\b(insert|update|delete|replace(?!\s*\()|drop|alter|create|vacuum|attach|reindex|upsert)\b"
    r"|\bpragma\b[^;]*=|^\s*\.(import|restore|save|output|once|shell|system)\b|;\s*\.",
    re.I | re.M)
_DROP_DATABASE = re.compile(r"\bdrop\s+(?:database|schema)\b|\bdropDatabase\s*\(|\bflush(?:all|db)\b", re.I)
# Commands that change every path they are given, and those that change only
# the last one (the destination).
_WRITES_ALL = {"rm", "unlink", "rmdir", "shred", "srm", "trash", "truncate", "touch", "tee",
               "chmod", "chown", "chgrp", "mv"}
_WRITES_LAST = {"cp", "ln", "rsync", "install", "ditto"}
# Processes whose death takes the daemon, its agents or the machine with them.
_VITAL = re.compile(r"^(?:divan|" + legacy.PROCESS_PATTERN + r"|python[0-9.]*|Python|claude|codex"
                    r"|launchd|WindowServer|loginwindow|kernel_task|sshd|tailscaled|Tailscale"
                    r"|IPNExtension|cloudflared)$")
_PKILL_TAKES_VALUE = {"-u", "-U", "-P", "-g", "-G", "-t", "-s", "-F"}


def _daemon_command_lines() -> list[str]:
    """What `pkill -f` would see for the daemon: its own command line and the forms it is
    started in. A pattern that matches none of these cannot reach it."""
    lines = [" ".join([sys.executable, *sys.argv])]
    for py in (sys.executable, "/usr/bin/python3"):
        lines += [f"{py} {Path.home()}/projects/divan/daemon/.venv312/bin/divan serve",
                  f"{py} -m divan serve",
                  f"{py} {Path.home()}/projects/{legacy.PACKAGE}/daemon/.venv/bin/{legacy.COMMAND} serve",
                  f"{py} -m {legacy.PACKAGE} serve"]
    return lines


def _pkill_hits_daemon(pattern: str) -> bool:
    """Whether `pkill -f <pattern>` would match the daemon. pkill reads the pattern as an
    extended regex; one Python cannot read is asked about, not guessed. On 2 Nov 2026
    `pkill -f "divan_peer.py ask salure ORTAK"` asked because it contained "divan"."""
    try:
        rx = re.compile(pattern)
    except re.error:
        return True
    return any(rx.search(line) for line in _daemon_command_lines())

# Files whose contents are a key, and the commands that send things off the machine.
_SECRET_FILE = re.compile(r"(?:^|[/@=])(?:\.ssh/|\.aws/credentials|\.netrc$|\.env(?!\.(?:example|sample|template)$)(?:\.[\w-]+)?$"
                          r"|id_(?:rsa|dsa|ecdsa|ed25519)\b|\.credentials\.json$|\.npmrc$|\.pypirc$"
                          r"|[^/]*\.(?:pem|p12|pfx)$|\.gnupg/)")
_SENDERS = {"curl", "wget", "http", "https", "xh", "nc", "ncat", "netcat", "scp", "sftp", "ftp",
            "rsync", "telnet", "socat"}
# Paid APIs (models, speech, SMS), called with a body: that call is billed.
_PAID_API = re.compile(
    r"\b(?:api\.openai\.com|api\.anthropic\.com|generativelanguage\.googleapis\.com"
    r"|aiplatform\.googleapis\.com|texttospeech\.googleapis\.com|api\.elevenlabs\.io"
    r"|api\.replicate\.com|api\.stability\.ai|api\.together\.xyz|api\.mistral\.ai"
    r"|api\.deepgram\.com|api\.cohere\.(?:ai|com)|api\.groq\.com|openrouter\.ai"
    r"|fal\.run|api\.perplexity\.ai|api\.twilio\.com|api\.x\.ai)\b")
_BODY_FLAGS = re.compile(r"^(?:-d|--data(?:-\w+)?|-F|--form|--json|-T|--upload-file|-XPOST|-X)$|^-d.")


def _code(cmd: str) -> str:
    """The command with what is inside its quotes blanked out.

    A quoted string is an argument, not a command, so a regex over the
    command's code must not see it. What still runs inside double quotes —
    `$(…)` and backticks — is kept.
    """
    out: list[str] = []
    i, n = 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if ch == "\\":
            out.append(cmd[i:i + 2])
            i += 2
        elif ch == "'":
            j = cmd.find("'", i + 1)
            out.append("''")
            i = n if j < 0 else j + 1
        elif ch == '"':
            j, kept = i + 1, []
            while j < n and cmd[j] != '"':
                if cmd[j] == "\\":
                    j += 2
                elif cmd.startswith("$(", j):
                    depth, k = 0, j + 1
                    while k < n:
                        depth += {"(": 1, ")": -1}.get(cmd[k], 0)
                        if depth == 0:
                            break
                        k += 1
                    kept.append(cmd[j:k + 1])
                    j = k + 1
                elif cmd[j] == "`":
                    k = cmd.find("`", j + 1)
                    k = n - 1 if k < 0 else k
                    kept.append(cmd[j:k + 1])
                    j = k + 1
                else:
                    j += 1
            out.append('"' + " ".join(kept) + '"')
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


_HEREDOC = re.compile(r"(?<![<\w])<<(?!<)(-?)[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\2")


def _unquoted_at(line: str, pos: int) -> bool:
    before = line[:pos]
    return before.count("'") % 2 == 0 and before.count('"') % 2 == 0


def _inline_heredocs(cmd: str) -> str:
    """The command with every heredoc body taken out of the command stream.

    A body is data to the command it is fed to — `cat > a.json <<'EOF'` writes
    a file, and nothing in the file runs (15 Oct 2026: a JSON file mentioning
    the daemon's database was read as commands). Only where the receiver runs
    what it reads does the body come back, as the script it is: `bash <<EOF`
    becomes `bash -c '<body>'`, `python3 - <<EOF` becomes `python3 -c
    '<body>'`, and SQL fed to a database client becomes its query argument.
    """
    if "<<" not in cmd:
        return cmd
    lines = cmd.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        found = [m for m in _HEREDOC.finditer(line) if _unquoted_at(line, m.start())]
        extra: list[str] = []
        for m in found:
            dash, delim = m.group(1), m.group(3)
            body: list[str] = []
            while i < len(lines):
                end = lines[i].lstrip("\t") if dash else lines[i]
                i += 1
                if end.strip() == delim:
                    break
                body.append(lines[i - 1])
            text = "\n".join(body)
            # Who reads it: the command the `<<` belongs to, or a shell or
            # interpreter it is piped into on the same line.
            piece = re.split(r"[;&|]", line[:m.start()])[-1]
            name, _, _ = _command(next((w for w, _ in _segments(_tokens(piece))), []))
            after = re.search(r"\|\s*(?:sudo\s+)?(\S+)", line[m.end():])
            sink = os.path.basename(after.group(1)) if after else ""
            for reader in (sink, name):
                if reader in _SHELLS or _INTERPRETERS.match(reader or "-"):
                    extra.append(f"{reader} -c {shlex.quote(text)}")
                    break
            else:
                if name in _SQL_CLIENTS:
                    line = line.replace(m.group(0), shlex.quote(text), 1)
        out.append(line)
        out.extend(extra)
    return "\n".join(out)


def _tokens(cmd: str) -> list[str]:
    """Shell words, with the operators between commands as words of their own."""
    lex = shlex.shlex(cmd, posix=True, punctuation_chars="".join(_OPERATORS))
    lex.whitespace = " \t\r"        # a newline ends a command, like `;`
    lex.whitespace_split = True
    lex.commenters = ""             # `fix#3` in a commit message is not a comment
    try:
        return list(lex)
    except ValueError:
        # An unclosed quote: read it the blunt way rather than not at all.
        return [t.strip("\"'") for t in re.findall(r"[;<>|&\n]+|[^\s;<>|&]+", cmd)]


def _is_redirect(op: str) -> bool:
    return "<" in op or ">" in op


def _segments(tokens: list[str]) -> list[tuple[list[str], str]]:
    """Each command of a pipeline or chain, and the operator in front of it.

    A redirection takes the one word after it, wherever it stands in the
    command: `2>/dev/null rm -rf x` runs `rm -rf x`. Each arrives after its
    command as a segment of its own, that word alone behind the operator
    (`>`, `>>`, `<`, `<<<`, `&>`, `>&`…), led by the descriptor it names when
    one is written (`2>`): it is a file, not a command.
    """
    out: list[tuple[list[str], str]] = []
    cur: list[str] = []
    redirects: list[tuple[list[str], str]] = []
    op = ""
    pending: str | None = None        # a redirection waiting for its word
    for t in tokens:
        if t and set(t) <= _OPERATORS:
            for piece in _OPERATOR_PIECE.findall(t):
                if _is_redirect(piece):
                    fd = cur.pop() if cur and cur[-1].isdigit() and len(cur[-1]) < 3 else ""
                    pending = fd + piece
                    continue
                pending = None
                if cur:
                    out.append((cur, op))
                out.extend(redirects)
                cur, redirects, op = [], [], piece
        elif pending is not None:
            redirects.append(([t], pending))
            pending = None
        else:
            cur.append(t)
    if cur:
        out.append((cur, op))
    out.extend(redirects)
    return out


def _command(words: list[str]) -> tuple[str, list[str], bool]:
    """The program a segment really runs, its arguments, and whether under sudo.

    What stands in front of it is looked through: assignments, `sudo`, the
    wrappers and their options, the shell's own words (`do`, `then`, `!`, a
    `case` pattern, a function's name) and the brackets of a group.
    """
    words = list(words)
    if words and words[-1] != ")":
        words[-1] = words[-1].rstrip(")") or words[-1]
    sudo = False
    first = True            # whether nothing but shell words came before
    i = 0
    while i < len(words):
        w = words[i].lstrip("({") if first or words[i] in ("(", "{") else words[i]
        name = os.path.basename(w)
        if not w or _ASSIGNMENT.match(w):
            i += 1
        elif first and name in _KEYWORDS:
            i += 1
        elif first and name == "case":
            # `case WORD in PATTERN) X`: the command is after the pattern.
            i = next((n + 1 for n in range(i + 1, len(words)) if words[n].endswith(")")), len(words))
        elif first and name == "function":
            i += 2
        elif first and len(words) > i + 1 and w.endswith(")"):
            i += 1              # a later `case` pattern, or `f()` in front of `{`
        elif name in ("sudo", "doas"):
            sudo = True
            first = False
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in _SUDO_TAKES_VALUE else 1
        elif name in _WRAPPERS:
            first = False
            takes = _WRAPPERS[name]
            i += 1
            while i < len(words) and ((words[i].startswith("-") and words[i] != "-")
                                      or _ASSIGNMENT.match(words[i])):
                if words[i] == "--":
                    i += 1
                    break
                i += 2 if words[i] in takes else 1
            i += _WRAPPER_WORDS.get(name, 0)
        else:
            return name, words[i + 1:], sudo
    return "", [], sudo


def _flags(args: list[str]) -> tuple[set[str], set[str], list[str]]:
    """Short flags, long flags, and what is left, honouring `--`."""
    short: set[str] = set()
    long: set[str] = set()
    rest: list[str] = []
    for n, a in enumerate(args):
        if a == "--":
            rest.extend(args[n + 1:])
            break
        if a.startswith("--"):
            long.add(a.split("=", 1)[0])
        elif a.startswith("-") and len(a) > 1:
            short.update(a[1:])
        else:
            rest.append(a)
    return short, long, rest


def _resolve(target: str, here: Path | None, git_bash: bool = False) -> Path | None:
    """Where a path argument points, or None when that cannot be known.

    `git_bash`: the command runs in Git Bash on Windows, where `/c/x` is
    `C:/x`; read natively it is `\\c\\x` on the current drive.
    """
    home = os.path.expanduser("~")
    t = re.sub(r"\$\{?HOME\}?(?![A-Za-z0-9_])", lambda _: home, target)
    if here is not None:
        t = re.sub(r"\$\{?PWD\}?(?![A-Za-z0-9_])", lambda _: str(here), t)
    if t == "~" or t.startswith("~/"):
        t = home + t[1:]
    if t.startswith(("$", "~")):
        return None
    if git_bash:
        t = _drive(t)
    if not os.path.isabs(t):
        if here is None:
            return None
        t = os.path.join(here, t)
    # normpath first: `..` is taken at face value, then links are followed.
    return Path(os.path.realpath(os.path.normpath(t)))


def _drive(t: str) -> str:
    """A Git Bash drive prefix as the Windows drive it stands for: `/c/x` is `C:/x`."""
    return re.sub(r"^/([A-Za-z])(?:/|$)", lambda m: m[1].upper() + ":/", t)


def _inside(p: Path, root: Path) -> bool:
    return root in p.parents


# Scratch space: a chat clears what it put in /tmp all evening (7 Oct 2026),
# and what it put in its own TMPDIR, <daemon home>/scratch/<chat> (5 Nov 2026).
# Emptying the folder itself still asks.
_SCRATCH = {Path(os.path.realpath(d)) for d in ("/tmp", tempfile.gettempdir())}


def _homes() -> list[Path]:
    """Every daemon home this machine may have: the default one, the
    pre-rename one and DIVAN_HOME's, read now (not at import)."""
    homes = [os.path.join(os.path.expanduser("~"), n) for n in (".divan", legacy.HOME_NAME)]
    return [Path(os.path.realpath(h)) for h in homes + _daemon_homes()]


def _scratch_roots() -> set[Path]:
    """The scratch/ folder of every daemon home this machine may have."""
    return {h / "scratch" for h in _homes()}


def _scratch(p: Path) -> bool:
    # Inside a daemon home only a chat's own scratch folder is scratch, even
    # when that home itself lies in /tmp (a DIVAN_HOME made by mkdtemp on
    # Linux): otherwise `rm -rf <home>/scratch/*`, every chat's scratch at
    # once, passed as clearing /tmp.
    if any(p == h or _inside(p, h) for h in _homes()):
        return any(_inside(p, d) for d in _scratch_roots())
    return any(_inside(p, d) for d in _SCRATCH)


# Regenerable caches (17 Oct 2026: an agent freeing disk space was asked about
# `rm -rf ~/Library/Caches/CocoaPods`). Deleting these loses nothing the tools
# cannot rebuild or re-download. Each entry is (home-relative path, whether the
# folder itself may go too); a cache root that holds other apps' caches is
# exempt only for what is inside it, so emptying the root still asks.
_CACHES = [
    ("Library/Caches", False),  # every app's cache folder; macOS refills them on demand
    (".cache", False),  # XDG cache home: pip, uv, huggingface, ... all re-download
    ("Library/Developer/Xcode/DerivedData", True),  # Xcode build products, rebuilt on the next build
    ("Library/Developer/CoreSimulator/Caches", True),  # simulator dyld/launch caches, regenerated at boot
    (".npm/_cacache", True),  # npm's content-addressed download cache
    ("Library/Caches/Yarn", True),  # Yarn's package cache, re-fetched on install
    (".gradle/caches", True),  # Gradle dependency and build caches, re-fetched on build
    (".cocoapods/repos", True),  # CocoaPods spec repos, re-cloned by `pod repo update`
]


def _cache(p: Path) -> bool:
    home = os.path.realpath(os.path.expanduser("~"))
    for rel, itself in _CACHES:
        d = Path(os.path.realpath(os.path.join(home, rel)))
        if _inside(p, d) or (itself and p == d):
            return True
    return False


def _rm_reasons(args: list[str], root: Path, here: Path | None, git_bash: bool = False) -> Iterator[str]:
    """Destruction: `rm -r` of anything outside the chat's folder and /tmp,
    once for each such target.

    Home, ~/projects, another project, `/`: each is outside, and each is the
    kind of loss that cannot be taken back.
    """
    short, long, targets = _flags(args)
    if not ({"r", "R"} & short or "--recursive" in long):
        return
    for t in targets:
        # `build/*` empties build, so build is what must be inside; `*.pyc`
        # only picks from the folder it is in, so that folder may be the root.
        whole = True
        m = _GLOB.search(t)
        if m:
            head, sep, _ = t[:m.start()].rpartition("/")
            whole = t[len(head + sep):].split("/", 1)[0] in _EVERYTHING
            t = head + sep or "."
        p = _resolve(t, here, git_bash)
        if p is None:
            yield f"{DESTRUCTION}: rm -r of a path that cannot be resolved: {t}"
        elif not (_inside(p, root) or (p == root and not whole) or _scratch(p) or _cache(p)):
            if p == root:
                yield f"{DESTRUCTION}: rm -r of the chat's whole folder"
            else:
                yield f"{DESTRUCTION}: rm -r outside the chat's folder: {p}"


def _git_reason(args: list[str]) -> str | None:
    """Destruction: a force-push, which rewrites history others already have;
    `reset --hard`, which throws away uncommitted work; a history rewrite.

    Read after git's own options (`-C DIR`, `-c KEY=VALUE`, `--git-dir=…`),
    wherever the subcommand's flags stand."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in _GIT_TAKES_VALUE else 1
    if i >= len(args):
        return None
    sub = args[i]
    if sub == "reset" and "--hard" in args[i + 1:]:
        return f"{DESTRUCTION}: git reset --hard throws away uncommitted work"
    if sub in ("filter-branch", "filter-repo"):
        return f"{DESTRUCTION}: rewrites git history"
    if sub != "push":
        return None
    short, long, rest = _flags(args[i + 1:])
    if "f" in short or long & {"--force", "--force-with-lease", "--force-if-includes", "--mirror"}:
        return f"{DESTRUCTION}: git push --force"
    # rest[0] is the remote; a refspec with a leading + is a forced one.
    if any(r.startswith("+") for r in rest[1:]):
        return f"{DESTRUCTION}: git push with a forced (+) refspec"
    return None


def _find_reasons(args: list[str], root: Path, here: Path | None, git_bash: bool = False) -> Iterator[str]:
    """Destruction: `find … -delete` (or `-exec rm`) outside the chat's
    folder, once for each such starting point, named as it resolves."""
    deletes = "-delete" in args or any(
        a in ("-exec", "-execdir", "-ok") and os.path.basename(args[n + 1]) == "rm"
        for n, a in enumerate(args[:-1]))
    if not deletes:
        return
    i = 0
    while i < len(args) and args[i] in ("-H", "-L", "-P"):
        i += 1
    paths = []
    while i < len(args) and not args[i].startswith(("-", "(", "!")):
        paths.append(args[i])
        i += 1
    for t in paths or ["."]:
        p = _resolve(t, here, git_bash)
        if p is None:
            yield f"{DESTRUCTION}: find … -delete of a path that cannot be resolved: {t}"
        elif not (p == root or _inside(p, root) or _scratch(p) or _cache(p)):
            yield f"{DESTRUCTION}: find … -delete outside the chat's folder: {p}"


def _chmod_reason(args: list[str]) -> str | None:
    """Exposure: `chmod -R 777` opens a whole tree to every user and process."""
    short, long, rest = _flags(args)
    if ("R" in short or "--recursive" in long) and any(_OPEN_MODE.match(a) for a in rest):
        return f"{EXPOSURE}: chmod -R 777"
    return None


def _kill_reason(name: str, args: list[str]) -> str | None:
    """Destruction: killing the daemon, its agents or the system.

    `killall -9 node` once asked like `killall -9 launchd` did; only the
    second takes anything down that the chat does not own (15 Oct 2026).
    """
    if name == "kill":
        # `kill -9 -1` is every process this user owns.
        if len(args) > 1 and args[-1] == "-1":
            return f"{DESTRUCTION}: kills every process"
        return None
    if name == "killall":
        targets, i = [], 0
        while i < len(args):
            a = args[i]
            if a == "-u":
                return f"{DESTRUCTION}: kills a user's every process"
            if a in ("-t", "-c"):
                if a == "-c" and i + 1 < len(args):
                    targets.append(args[i + 1])
                i += 2
                continue
            if not a.startswith("-"):
                targets.append(a)
            i += 1
        hit = next((t for t in targets if _VITAL.match(t)), None)
        if hit:
            return f"{DESTRUCTION}: kills {hit}"
        if "-9" in args or "-KILL" in args:
            log.info("killall -9 %s: not one the daemon or the system needs; not asking", targets)
        return None
    # pkill: options after the pattern are not options on macOS, they become
    # more patterns, and `pkill -f x -u me -P 1` kills everything with "me"
    # or "1" in it.
    i, pattern = 0, None
    while i < len(args):
        a = args[i]
        if pattern is None and a in _PKILL_TAKES_VALUE:
            i += 2
            continue
        if pattern is None and not a.startswith("-"):
            pattern = a
        elif pattern is not None and a.startswith("-"):
            return f"{DESTRUCTION}: pkill with options after the pattern matches far more than meant"
        i += 1
    if pattern is None:
        return None
    full = any(a.startswith("-") and not a.startswith("--") and "f" in a for a in args)
    if full and _pkill_hits_daemon(pattern):
        return f"{DESTRUCTION}: kills the daemon"
    if _VITAL.match(pattern):
        return f"{DESTRUCTION}: kills {pattern}"
    return None


def _money_reason(name: str, args: list[str]) -> str | None:
    """Money: creating paid cloud resources, a billed deploy, a purchase, a paid API call."""
    words = [a for a in args if not a.startswith("-")]
    first = words[0] if words else ""
    if name == "gcloud" and first not in ("auth", "config", "iam", "projects", "secrets") and \
            {"create", "deploy", "submit", "register"} & set(words):
        return f"{MONEY}: gcloud {' '.join(words[:3])}"
    if name == "aws" and first not in ("iam", "sts", "configure") and any(
            re.match(r"(?:run-instances|create-|purchase-|register-domain|request-spot|start-instances)", w)
            for w in words[1:]):
        return f"{MONEY}: aws {' '.join(words[:2])}"
    if name == "az" and first not in ("ad", "login", "account", "role") and "create" in words:
        return f"{MONEY}: az {' '.join(words[:3])}"
    if name in ("doctl", "hcloud", "linode-cli", "vultr-cli") and "create" in words:
        return f"{MONEY}: {name} {' '.join(words[:3])}"
    if name in ("fly", "flyctl") and (first in ("deploy", "launch", "scale")
                                      or {"run", "create", "clone"} & set(words[1:2])):
        return f"{MONEY}: fly {' '.join(words[:2])}"
    if name == "heroku" and first in ("create", "addons:create", "ps:scale", "ps:resize", "ps:type"):
        return f"{MONEY}: heroku {first}"
    if name in ("firebase", "firebase-tools") and first == "deploy":
        # Functions are what bill; rules, indexes and hosting alone do not.
        only = next((args[n + 1] for n, a in enumerate(args[:-1]) if a == "--only"),
                    next((a.split("=", 1)[1] for a in args if a.startswith("--only=")), None))
        if only is None or "functions" in only:
            return f"{MONEY}: firebase deploy of Cloud Functions"
    if name == "eas" and first == "build" and "--local" not in args:
        return f"{MONEY}: eas build in the cloud"
    if name == "mas" and first == "purchase":
        return f"{MONEY}: an App Store purchase"
    if "domains" in words[:2] and {"buy", "register", "purchase"} & set(words[:3]):
        return f"{MONEY}: buys a domain"
    if name in ("curl", "wget", "http", "https", "xh") and any(_PAID_API.search(a) for a in args) \
            and (any(_BODY_FLAGS.match(a) for a in args) or name in ("http", "https", "xh")):
        host = next(_PAID_API.search(a).group(0) for a in args if _PAID_API.search(a))
        return f"{MONEY}: a paid API call to {host}"
    return None


def _send_secret_reason(name: str, args: list[str], fed_secret: bool) -> str | None:
    """Exposure: a key, a token or the environment sent off the machine."""
    if name not in _SENDERS and not (name == "gh" and args[:2] == ["gist", "create"]):
        return None
    if fed_secret:
        return f"{EXPOSURE}: sends secrets off the machine"
    hit = next((a for a in args if _SECRET_FILE.search(a.lstrip("@<"))), None)
    if hit:
        return f"{EXPOSURE}: sends {hit} off the machine"
    return None


def _reads_secret(name: str, args: list[str], words: list[str]) -> bool:
    if [os.path.basename(w) for w in words] in (["env"], ["printenv"], ["set"], ["export"]):
        return True
    if name == "security" and args[:1] in (["find-generic-password"], ["find-internet-password"]):
        return "-w" in args or "-g" in args
    return name in ("cat", "base64", "gpg", "openssl", "head", "tail") and \
        any(_SECRET_FILE.search(a) for a in args)


# What a substitution that reads a secret stands for once marked: a key put into
# a command's text (`curl -H "Bearer $(security … -w)"`) becomes the program's
# argument, which any user of the computer reads with `ps`. It goes off the
# machine as surely as a key piped in, and in the open on the way, so a sender
# given one is judged the same as one fed one (23 Dec 2026: the pipe asked and
# the argument, the worse of the two, passed).
_SECRET_WORD = "__divan_secret_value__"


def _live(cmd: str, pos: int) -> bool:
    """Whether a substitution at `pos` runs, or is text inside single quotes."""
    return "\0" in _code(cmd[:pos] + "$(\0)")


def _mark_secrets(cmd: str) -> str:
    """`cmd` with each innermost substitution that reads a secret replaced by _SECRET_WORD."""
    def one(m: re.Match) -> str:
        if not _live(cmd, m.start()):
            return m.group(0)
        name, args, words = "", [], []
        for seg, op in _segments(_tokens(m.group(1) or m.group(2) or "")):
            if _is_redirect(op):
                # `$(cat < ~/.ssh/id_rsa)` reads the file as `$(cat ~/.ssh/id_rsa)` does,
                # and so does the shell's own `$(< ~/.ssh/id_rsa)`.
                if op.lstrip("0123456789") in ("<", "<>") and _reads_secret(name or "cat", args + seg, words):
                    return _SECRET_WORD
                continue
            words = seg
            name, args, _sudo = _command(words)
            if _reads_secret(name, args, words):
                return _SECRET_WORD
        return m.group(0)
    return _SUBSTITUTION.sub(one, cmd)


def _holds_secret(texts: list[str], secret_vars: Set[str]) -> bool:
    """A marked secret in one of `texts`, or a variable one was put in."""
    return any(_SECRET_WORD in t or any((v[0] or v[1]) in secret_vars for v in _VAR.findall(t))
               for t in texts)


def _secret_vars(marked: str, held: Set[str]) -> set[str]:
    """`held`, and the variables `marked` puts a secret in: `A=$(security … -w)`, and
    `B="Bearer $A"` after it."""
    found = set(held)
    for words, _op in _segments(_tokens(marked)):
        if _ASSIGNMENT.match(words[0]) or words[0] in ("export", "local", "readonly", "declare", "typeset"):
            for name, _, value in (w.partition("=") for w in words if _ASSIGNMENT.match(w)):
                if _holds_secret([value], found):
                    found.add(name)
    return found


def _script_reason(script: str) -> str | None:
    """A python/node/perl script given inline: what it deletes or reads.

    Destruction and exposure (the rules say which), on the script's text.
    """
    for rule in SCRIPT_RULES + [_CREDENTIALS]:
        if rule.pattern.search(script):
            return rule.reason()
    return None


def _daemon_homes() -> list[str]:
    extra = os.environ.get("DIVAN_HOME")
    return [os.path.realpath(os.path.expanduser(extra))] if extra else []


def _daemon_write(target: str, here: Path | None, git_bash: bool = False) -> bool:
    p = _resolve(target, here, git_bash)
    s = str(p) if p is not None else target
    if _DAEMON_HOME.search(s):
        return True
    for home in _daemon_homes():
        if s == home or s.startswith(home + os.sep):
            rest = s[len(home):].lstrip(os.sep).replace(os.sep, "/")
            if not re.match(_OPEN_PARTS, rest):
                return True
    return False


def _reads_only_sql(args: list[str]) -> bool:
    """Does this sqlite3 call only read?"""
    if "-readonly" in args or any("mode=ro" in a for a in args):
        return True
    # A query in the arguments that writes nothing. Without one the SQL
    # comes from stdin, which nobody here can read in advance.
    words = [a for a in args if not a.startswith("-")]
    return len(words) > 1 and not any(_SQL_WRITES.search(a) for a in words)


def _daemon_write_reason(name: str, args: list[str], here: Path | None,
                        git_bash: bool = False) -> str | None:
    """Destruction: writing the daemon's own config or database.

    Reading them, or only naming them, is how the daemon gets debugged and how
    notes about it get written: a JSON file in /tmp that mentions
    ~/.divan/db.sqlite once asked like an `rm` of it (15 Oct 2026). So only a
    real write asks — a redirect into it (caught where the redirect is), or a
    command that changes the path it is given.
    """
    targets: list[str] = []
    _, _, rest = _flags(args)
    if name in _WRITES_ALL:
        targets = rest
    elif name in _WRITES_LAST:
        targets = rest[-1:]
    elif name in ("sed", "perl"):
        short, long, _ = _flags(args)
        if "i" in short or "--in-place" in long or any(a.startswith("-i") for a in args):
            targets = rest
    elif name == "dd":
        targets = [a[3:] for a in args if a.startswith("of=")]
    elif name == "sqlite3":
        if not _reads_only_sql(args):
            targets = rest[:1]
    hit = next((t for t in targets if _daemon_write(t, here, git_bash)), None)
    return f"{DESTRUCTION}: changes the daemon's own files: {hit or repr(hit)}" if hit is not None else None


# Variables a command sets itself and then deletes (1 Nov 2026: three phone
# asks in eleven minutes for `T=$(mktemp -d /tmp/esp32.XXXXXX); …; rm -rf $T`).
# Only a literal path, or a `mktemp` whose result is known to land in scratch,
# is remembered; anything else leaves the variable unknown and the rm asks.
_SET = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
_MKTEMP = re.compile(r"^\$\(\s*mktemp\b(?P<args>[^()`$;|&]*)\)$")
_VAR = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def _mktemp_place(args: str, tmpdir: str | None = None) -> str | None:
    """Where `mktemp ARGS` creates its file or folder, as a path inside it.

    `tmpdir` is the TMPDIR the command runs with (the chat's scratch folder),
    else the daemon's own temp folder."""
    words = args.split()
    tmp = tmpdir or tempfile.gettempdir()
    place = None
    for n, w in enumerate(words):
        if w in ("-p", "--tmpdir") and n + 1 < len(words):
            place = words[n + 1]
        elif w.startswith("--tmpdir="):
            place = w.split("=", 1)[1]
        elif w == "-t":
            place = tmp
    templates = [w for w in words if not w.startswith("-") and w not in (place,)]
    if not templates:
        return os.path.join(place or tmp, "tmp.XXXXXXXX")
    t = templates[-1]
    if t.startswith(("/", "~")) or place is None:
        return t        # absolute, or relative to where the shell stands (BSD mktemp)
    return os.path.join(place, t)


def _assignments(words: list[str], known: dict[str, str], tmpdir: str | None = None) -> None:
    """Update `known` with what a segment's leading `NAME=value` words set."""
    i = 1 if words and words[0] in ("export", "local", "readonly", "declare", "typeset") else 0
    text = " ".join(words[i:])
    m = _SET.match(text)
    if not m:
        return
    whole_sub = m.group(2).startswith("$(") and m.group(2).count("(") == m.group(2).count(")")
    if len(words) > i + 1 and not whole_sub:
        return      # `A=1 cmd` sets A for cmd only, `export A B` is more than one
    name, value = m.group(1), m.group(2).strip().strip("'\"")
    mk = _MKTEMP.match(value)
    if mk:
        place = _mktemp_place(mk.group("args"), tmpdir)
        if place is None:
            known.pop(name, None)
        else:
            known[name] = place
        return
    if "`" in value or "$(" in value:
        known.pop(name, None)
        return
    sub = _expand(value, known)
    if sub is None:
        known.pop(name, None)
    else:
        known[name] = sub


def _expand(arg: str, known: dict[str, str]) -> str | None:
    """`arg` with the remembered variables put in; None if it names one that is
    not remembered (HOME and PWD are left for _resolve)."""
    missing = False

    def put(m):
        nonlocal missing
        v = m.group(1) or m.group(2)
        if v in known:
            return known[v]
        if v not in ("HOME", "PWD"):
            missing = True
        return m.group(0)
    out = _VAR.sub(put, arg)
    return None if missing else out


def _cd_destination(name: str, args: list[str]) -> str | None:
    """The folder `cd`/`pushd` ARGS names, past its options; None when the
    command itself does not say (`cd -`, `popd`, `pushd +1`)."""
    if name == "popd":
        return None
    n = 0
    while n < len(args) and args[n].startswith("-") and args[n] != "-":
        n += 1
        if args[n - 1] == "--":
            break
    if n >= len(args):
        return "~" if name == "cd" else None
    dest = args[n]
    return None if dest == "-" or (name == "pushd" and re.match(r"^[+-]\d+$", dest)) else dest


def _one(reason: str | None) -> Iterator[str]:
    if reason:
        yield reason


def _parsed_reasons(cmd: str, root: Path, here: Path | None, depth: int = 0,
                    tmpdir: str | None = None, git_bash: bool = False,
                    held: Set[str] = frozenset()) -> Iterator[str]:
    """Every reason this command must be put to the phone, in the order the
    command gives them: the first is the one a single answer names. Lazy, so
    that a caller that wants the first reads no further.

    `held`: the variables that already hold a secret where this command runs."""
    if depth > 4:
        return
    cmd = _inline_heredocs(cmd)
    code = _code(cmd)
    for rule in RULES:
        if rule.pattern.search(code):
            yield rule.reason()
    marked = _mark_secrets(cmd)
    secret_vars = _secret_vars(marked, held)
    inners = [a or b for a, b in _SUBSTITUTION.findall(code)]
    # A sender whose answer is kept: `R=$(curl -H "Bearer $(security … -w)" URL)`. Read
    # from the marked text: `code` has no quoted arguments, and the secret is in one.
    inners += [inner for m in _SUBSTITUTION.finditer(marked)
               if _holds_secret([inner := m.group(1) or m.group(2) or ""], secret_vars)
               and _live(marked, m.start())]
    for inner in inners:
        yield from _parsed_reasons(inner, root, here, depth + 1, tmpdir, git_bash, secret_vars)
    downloading = fed_secret = False
    name, args = "", []
    # The chat's TMPDIR is known; the shell has it from the daemon.
    known: dict[str, str] = {"TMPDIR": tmpdir} if tmpdir else {}
    for words, op in _segments(_tokens(marked)):
        redirect = op.rstrip("|&")[-1:]
        if redirect in ("<", ">"):
            # The far side of a redirect: a file, not a command.
            target = words[0]
            if "<" in op:
                if _CREDENTIALS.pattern.search(target):
                    yield _CREDENTIALS.reason()
                # A here-string, or a key file given as stdin, feeds the command
                # in front of it, as a pipe would.
                if (op.endswith("<<<") and _holds_secret([target], secret_vars)) or \
                        (op.lstrip("0123456789") in ("<", "<>") and _SECRET_FILE.search(target)):
                    yield from _one(_send_secret_reason(name, args, True))
                    fed_secret = True
            elif not (target.isdigit() or target == "-" or target.startswith("/dev/")) \
                    and _daemon_write(target, here, git_bash):
                yield f"{DESTRUCTION}: writes the daemon's own files: {target}"
            continue
        piped = op in ("|", "|&")
        name, args, sudo = _command(words)
        if words and (_ASSIGNMENT.match(words[0])
                      or words[0] in ("export", "local", "readonly", "declare", "typeset")):
            _assignments(words, known, tmpdir)
        if piped and downloading and name in _SHELLS:
            yield f"{EXPOSURE}: a download piped into a shell"
        if not piped:
            fed_secret = False
        found: Iterator[str] = iter(())
        if name in ("cd", "pushd", "popd"):
            # Where the commands after this one run. A `cd` that cannot be
            # followed leaves every relative path after it unknown: `cd -`
            # goes back to a folder this command does not name, and so do
            # `popd` and `pushd +1`.
            dest = _cd_destination(name, args)
            here = None if dest is None else _resolve(dest, here, git_bash)
        elif name == "rm":
            # Root can delete what the system needs, recursive or not.
            if not sudo and known:
                args = [(_expand(a, known) or a) for a in args]
            found = _one(f"{DESTRUCTION}: sudo rm") if sudo else _rm_reasons(args, root, here, git_bash)
        elif name == "git":
            found = _one(_git_reason(args))
        elif name == "find":
            found = _find_reasons(args, root, here, git_bash)
        elif name == "chmod":
            found = _one(_chmod_reason(args))
        elif name in ("kill", "killall", "pkill"):
            found = _one(_kill_reason(name, args))
        elif name in _POWER:
            found = _one(f"{DESTRUCTION}: {name} takes the machine down")
        elif name in _SQL_CLIENTS and any(_DROP_DATABASE.search(a) for a in args):
            found = _one(f"{DESTRUCTION}: drops a database")
        elif name in _SHELLS or name == "eval":
            # `bash -lc '…'` is how Codex hands over every command.
            script = None
            if name == "eval":
                script = " ".join(args)
            else:
                for n, a in enumerate(args[:-1]):
                    if a.startswith("-") and not a.startswith("--") and a.endswith("c"):
                        script = args[n + 1]
                        break
            # Which shell an explicit `bash -c` starts is not known (on
            # Windows it may be WSL's, where /c is no drive): read natively.
            if script:
                found = _parsed_reasons(script, root, here, depth + 1, tmpdir, held=secret_vars)
        elif _INTERPRETERS.match(name):
            script = next((args[n + 1] for n, a in enumerate(args[:-1])
                           if a in ("-c", "-e", "--eval", "-p", "--print")), None)
            if script:
                found = _one(_script_reason(script))
        yield from found
        yield from _one(_money_reason(name, args))
        yield from _one(_send_secret_reason(name, args, (fed_secret and piped)
                                            or _holds_secret(args, secret_vars)))
        yield from _one(_daemon_write_reason(name, args, here, git_bash))
        if any(" " not in a and _CREDENTIALS.pattern.search(a) for a in args):
            yield _CREDENTIALS.reason()
        downloading = name in ("curl", "wget")
        fed_secret = (fed_secret or _reads_secret(name, args, words)
                      or name in ("echo", "printf") and _holds_secret(args, secret_vars))


# What a keychain value piped into these still ends up as: their own output,
# which goes on down the pipeline, into a file, or into the transcript.
_SHOWS = {"cat", "head", "tail", "tee", "less", "more", "xxd", "od", "hexdump", "echo", "printf",
          "base64", "strings", "rev", "nl", "column", "jq", "sed", "awk", "gawk", "grep", "egrep",
          "fgrep", "rg", "cut", "tr", "sort", "uniq", "fold", "paste", "iconv"}

PRINTS_SECRET = (
    "Not run: this prints a keychain value, and whatever a command prints goes into the "
    "transcript and to the model provider. Hand the value to the program on stdin instead: "
    "`security find-generic-password -s NAME -w | program --password-stdin`, or for a header "
    "`security find-generic-password -s NAME -w | sed 's/^/Authorization: Bearer /' | curl -H @- URL`. "
    "Never pass it as an argument to a program (also not through `$(…)`): anyone on this computer "
    "reads a program's arguments with `ps`. To hand a key to the person, write "
    "`[secret-share NAME label]` in your reply instead — the app turns it into a chip that copies "
    "the value on a tap.")


def _prints_secret_reason() -> str:
    """PRINTS_SECRET, its example naming the keychain file when DIVAN_KEYCHAIN is set:
    in a person's daemon the bare command exits 44 and the agent gets no key."""
    return PRINTS_SECRET.replace("-s NAME -w |", f"-s NAME -w{keychain.hint()} |")


# Divan's own config holds every account's sign-in token (`api_key`): a command that dumps
# the file or walks its accounts prints them (20 and 21 Dec 2026, a repair chat twice).
_DIVAN_CONFIG = re.compile(r"\.divan/config\.toml\b")
_DUMPS_ACCOUNTS = re.compile(r"\bapi_key\b|\baccounts\b(?!/)|(?:^|[|;&(]\s*)(?:cat|less|more|bat|nl|head|tail|awk)\s|\bsed\s+-n\b")

PRINTS_ACCOUNT_TOKENS = (
    "Not run: Divan's config.toml holds every account's sign-in token, and whatever a command "
    "prints goes into the transcript and to the model provider. Read the one setting you need "
    "(`grep '^port' ~/.divan/config.toml`), or list accounts without their tokens "
    "(mac-bekci `accounts.py --all`).")


# Readers that print a file they are given, for Divan's config.
_DUMPERS = {"cat", "less", "more", "bat", "nl", "head", "tail", "awk", "strings", "xxd", "od", "hexdump"}
# Files a descriptor written into is still shown from.
_SHOWN_FILES = {"/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/fd/1", "/dev/fd/2"}
_REDIRECTION = re.compile(r"^(\d*)(&?)([<>]+)(&?)\|?$")


def _outputs(redirects: list[tuple[list[str], str]], piped: str) -> dict[int, str]:
    """Where a command's stdout (1) and stderr (2) end up: "shown" (the
    transcript), "pipe" (the next command of the pipeline) or "file".

    `piped` is the operator to the next command ("|", "|&" or ""). The pipe is
    set up first, then the redirections in their order, as the shell does:
    `>f 2>&1` puts both in f, `2>&1 >f` only stdout."""
    dest = {1: "pipe" if piped else "shown", 2: "pipe" if piped == "|&" else "shown"}
    for words, op in redirects:
        m = _REDIRECTION.match(op)
        if not m or "<" in m.group(3):
            continue
        target = words[0] if words else ""
        fds = (1, 2) if m.group(2) else (int(m.group(1) or 1),)
        if m.group(4):                              # `2>&1`, `>&2`: a copy of another one
            where = dest.get(int(target), "shown") if target.isdigit() else "shown"
        else:
            where = "shown" if target in _SHOWN_FILES else "file"
        for fd in fds:
            if fd in dest:
                dest[fd] = where
    return dest


def _reaches_transcript(segs: list[tuple[list[str], str]], i: int, fds: set[int]) -> bool:
    """Whether what the command at `segs[i]` writes on `fds` is shown: written
    there, or carried along the pipeline by commands that only pass it on,
    until one consumes it or it goes into a file."""
    while True:
        j = i + 1
        redirects = []
        while j < len(segs) and _is_redirect(segs[j][1]):
            redirects.append(segs[j])
            j += 1
        piped = segs[j][1] if j < len(segs) and segs[j][1] in ("|", "|&") else ""
        dest = _outputs(redirects, piped)
        ends = {dest[fd] for fd in fds}
        if "shown" in ends:
            return True
        if "pipe" not in ends:
            return False
        name, args, _sudo = _command(segs[j][0])
        if name not in _SHOWS or (name in ("grep", "egrep", "fgrep", "rg")
                                  and {"-q", "--quiet", "--silent"} & set(args)):
            return False                            # consumed: `| program --password-stdin`
        i, fds = j, {1}


def prints_secret(cmd: str, depth: int = 0) -> str | None:
    """Why this command must not run: it would print a keychain value. Else None.

    `security find-generic-password -w` (or `-g`, which prints it to stderr)
    whose output reaches the transcript: as a command of its own, or piped
    through commands that only pass it on (`| xxd -r -p`, `| sed …`) to the
    end. Inside `$(…)` or backticks its output is a value handed to another
    command, which is the way to use a key; piped into a program that
    consumes it, or into a file, likewise. A script handed to `bash -c` or
    `eval` is read the same way. Asked in every permission mode — no approval
    makes printing a key safe.

    The item `sudo_secret` names is refused however it is read, `$(…)` included,
    and so is running the askpass script by hand: sudo -A is the only reader
    it has (askpass.py).
    """
    if askpass.reads_sudo_item(cmd):
        return askpass.REFUSED
    if _DIVAN_CONFIG.search(cmd or "") and _DUMPS_ACCOUNTS.search(cmd):
        return PRINTS_ACCOUNT_TOKENS
    if not cmd or depth > 4 or ("security" not in cmd and not _DIVAN_CONFIG.search(cmd)):
        return None
    try:
        flat = _inline_heredocs(cmd)
        prev = None
        while prev != flat:     # inner substitutions first, then the ones around them
            prev, flat = flat, _SUBSTITUTION.sub(" X ", flat)
        segs = _segments(_tokens(flat))
    except Exception:
        return None
    for i, (words, op) in enumerate(segs):
        if _is_redirect(op):
            continue
        name, args, _sudo = _command(words)
        if name in _SHELLS or name == "eval":
            script = " ".join(args) if name == "eval" else next(
                (args[n + 1] for n, a in enumerate(args[:-1])
                 if a.startswith("-") and not a.startswith("--") and "c" in a), None)
            reason = prints_secret(script, depth + 1) if script else None
            if reason:
                return reason
            continue
        if name in _DUMPERS and _DIVAN_CONFIG.search(cmd):
            return PRINTS_ACCOUNT_TOKENS
        if name != "security" or args[:1] not in (["find-generic-password"], ["find-internet-password"]):
            continue
        # `-w` prints the value on stdout, `-g` on stderr.
        fds = {fd for flag, fd in (("-w", 1), ("-g", 2)) if flag in args}
        if fds and _reaches_transcript(segs, i, fds):
            return _prints_secret_reason()
    return None


def destructive_reason(cmd: str, cwd: str | None = None, at: str | None = None,
                       tmpdir: str | None = None, shell: str | None = None) -> str | None:
    """Why this shell command must be put to the phone, or None if it need not be.

    It must when it spends money, exposes the machine or a secret, or can
    destroy the machine or his data — the reason starts with which — and in no
    other case.

    `cwd` is the chat's folder: deleting inside it is everyday work, deleting
    outside it is not. `at` is where the shell stands when it differs — a
    session that ran `cd` earlier resolves its relative paths from there.
    `tmpdir` is the TMPDIR the chat's shell has (its scratch folder): what
    `$TMPDIR` and a bare `mktemp` stand for. `shell` is the shell the
    provider's tool is known to run the command in: "bash" for Claude Code's
    Bash tool, which on Windows is Git Bash, so there `/c/x` is read as `C:/x`.
    Unknown (None) reads paths the platform's native way, which on Windows
    puts `/c/x` on the current drive, outside the chat's folder, and asks.

    The command is parsed, one command of a pipeline or chain at a time, so a
    word in a commit message is not a command and `rm -r -f /` is the same
    thing as `rm -rf /`. Quoted strings and heredoc bodies are data, unless
    they are handed to something that runs them.
    """
    found = _judged(cmd, cwd, at, tmpdir, shell, every=False)
    return found[0] if found else None


def destructive_reasons(cmd: str, cwd: str | None = None, at: str | None = None,
                        tmpdir: str | None = None, shell: str | None = None) -> list[str]:
    """Every reason this shell command must be put to the phone, each once, in
    the order the command gives them; the first is `destructive_reason`'s.

    An answer kept for one of them ("allow for this chat") says nothing of the
    others: `rm -r` of two folders outside the chat's is two reasons, and so
    are a delete and a deploy chained behind it."""
    return _judged(cmd, cwd, at, tmpdir, shell, every=True)


def _judged(cmd: str, cwd: str | None, at: str | None, tmpdir: str | None,
            shell: str | None, every: bool) -> list[str]:
    if not cmd:
        return []
    git_bash = shell == "bash" and os.name == "nt"
    root = Path(os.path.realpath(os.path.expanduser(cwd or os.getcwd())))
    if at and git_bash:
        at = _drive(at)
    here = Path(os.path.realpath(os.path.expanduser(at))) if at else root
    found: list[str] = []
    try:
        for reason in _parsed_reasons(cmd, root, here, tmpdir=tmpdir, git_bash=git_bash):
            if reason not in found:
                found.append(reason)
            if not every:
                break
    except Exception:
        # A classifier that falls over must not be the reason nobody was asked.
        log.exception("could not parse a command; asking")
        found.append(f"{DESTRUCTION}: a command that could not be read")
    return found


# The families live in secrets.py, which also keeps what a user pastes; here
# they only blank out what the agent says and what its tools print.
SECRET_PATTERNS = [f.pattern for f in FAMILIES]


# How far past a cut a key may still end and be found whole: further than the
# PEM block of a 4096-bit RSA key reaches.
_CUT_MARGIN = 8192

# A private key block whose END line is not in the text (a tool printed part of
# a key file): from its BEGIN line on, everything a key block is written with.
_OPEN_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]{0,64}PRIVATE KEY-----[A-Za-z0-9+/=\s:,\\\-]*+")


def _blanked(text: str) -> str:
    # The values of the keychain items the daemon knows (secret_values.py): a
    # plain password has no shape for the families to find.
    text = secret_values.scrub(text)
    out, pos = [], 0
    for h in find_secrets(text):
        out.append(text[pos:h.start])
        out.append("••••••")
        pos = h.end
    out.append(text[pos:])
    return _OPEN_PEM.sub("••••••", "".join(out))


def redact(text: str, keep: int | None = None) -> str:
    """`text` with every key blanked. `keep`: the caller keeps only that many
    characters, so only the start of `text` is looked through, as far as gives
    that many blanked characters and a margin more: a key the cut runs through
    then starts past what is kept, however many keys before it shrank to a
    blank. A tool that prints megabytes costs what its first pages do; one
    that prints little but keys, about what reading it all once does."""
    if not text:
        return text
    if keep is None:
        return _blanked(text)
    limit = keep + _CUT_MARGIN
    while True:
        done = _blanked(text[:limit])
        if limit >= len(text) or len(done) >= keep + _CUT_MARGIN:
            return done[:keep]
        # Further by as much as the text read shrank, and four times as far at least.
        limit = max(limit * 4, limit * (keep + _CUT_MARGIN) // max(len(done), 1))


# Files the phone must never be handed even when they sit inside an allowed
# root: keys, credentials, the agent's own environment. The roots are for
# *code*; these are the things that live next to code and are not it.
UNSERVABLE_NAMES = re.compile(
    r"^(\.env(\..*)?|\.npmrc|\.netrc|\.pypirc|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|.*\.(pem|key|p12|pfx|keychain(-db)?|jks))$",
    re.IGNORECASE,
)
UNSERVABLE_DIRS = {".git", ".ssh", ".aws", ".gnupg", ".config", ".divan", legacy.HOME_NAME, ".claude", ".codex"}


def safe_socket(path: str) -> str | None:
    """Why the socket at `path` is not one to talk to, or None.

    Two sockets on a shared computer are somebody else's and named in this
    daemon's config.toml: the talk engine's, which hears every call, and the
    company board's. Each has to be one only its owner could have put there:
    owned by this user, root or an administrator, in a folder the same is true
    of, and neither writable by everybody."""
    try:
        st, parent = os.stat(path), os.stat(os.path.dirname(path) or ".")
    except OSError:
        return "it is not there"
    if not stat.S_ISSOCK(st.st_mode):
        return "it is not a socket"
    for what, x in (("the socket", st), ("its folder", parent)):
        if not lang._trusted(x.st_uid):
            return f"{what} belongs to somebody this computer does not trust"
        if x.st_mode & 0o002:
            return f"{what} can be written by anybody"
    return None


class PathPolicy:
    def __init__(self, allowed_roots: list[str], denied: list[str]):
        self.roots = [Path(p).expanduser().resolve() for p in allowed_roots]
        self.denied = [Path(p).expanduser().resolve() for p in denied]

    def is_servable(self, path: str | Path) -> bool:
        """May this file be handed to the phone over `/files`?

        Inside an allowed root, outside every denied path, a regular file, and
        not one of the names or folders that hold secrets. Symlinks are
        resolved first, so a link out of the root does not get out.
        """
        try:
            p = Path(path).expanduser().resolve(strict=True)
        except Exception:
            return False
        if not p.is_file():
            return False
        if any(p == d or d in p.parents for d in self.denied):
            return False
        if not any(r in p.parents for r in self.roots):
            return False
        if UNSERVABLE_NAMES.match(p.name):
            return False
        return not any(part in UNSERVABLE_DIRS for part in p.parts)

    def is_allowed_cwd(self, cwd: str) -> bool:
        return self.cwd_error(cwd) is None

    def cwd_error(self, cwd: str) -> str | None:
        """None if a chat may open here, else the error code saying why not.

        A folder that is simply not there is its own answer: told it was
        "outside the allowed roots", you go looking at the roots for a folder
        that was only renamed.
        """
        try:
            p = Path(cwd).expanduser().resolve()
        except Exception:
            return "no_such_folder"
        if any(p == d or d in p.parents for d in self.denied):
            return "cwd_outside"
        if not any(p == r or r in p.parents for r in self.roots):
            return "cwd_outside"
        return None if p.is_dir() else "no_such_folder"

    def project_for(self, cwd: str) -> str | None:
        """The project a folder belongs to, by name.

        A project is what `list_projects` says it is: a folder one level under
        an allowed root. Anything deeper belongs to the project above it —
        `~/projects/divan/app` is still divan — and a folder
        that is a root itself, or outside every root, has no project to name.
        """
        try:
            p = Path(cwd).expanduser().resolve()
        except Exception:
            return None
        for r in self.roots:
            if p == r:
                return None
            if r in p.parents:
                # The first component under the root, which is the project.
                return p.relative_to(r).parts[0]
        return None

    def list_projects(self) -> list[dict]:
        """The folders one level under each allowed root. One the daemon may
        not enter (another user's, mode 700) is left out, and a root it may
        not read gives none; the rest are listed all the same."""
        out = []
        for r in self.roots:
            try:
                children = sorted(r.iterdir()) if r.is_dir() else []
            except OSError:
                continue
            for child in children:
                if child.name.startswith("."):
                    continue
                try:
                    if not child.is_dir() or not os.access(child, os.R_OK | os.X_OK):
                        continue
                    is_git = (child / ".git").exists()
                except OSError:
                    continue
                out.append({"path": str(child), "name": child.name, "is_git": is_git})
        return out


class AccessRefused(Exception):
    """A tunnelled request whose Access token did not verify. The message is why."""


async def fetch_jwks(url: str) -> dict:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.json()


# The mail Access signed the current request in as: None off the tunnel and
# where Access is not configured. Set by `TunnelGate` around the request, so
# whatever answers it can say who it was without every route passing it along.
ACCESS_EMAIL: ContextVar[str | None] = ContextVar("tunnel_access_email", default=None)

# The socket peer of the current request, as `TunnelGate` saw it: what a route
# that has only the header in hand checks it against (`tunnel_via`). None
# outside a request, which counts as not loopback.
SOCKET_PEER: ContextVar[str | None] = ContextVar("socket_peer", default=None)


def is_loopback(host: str | None) -> bool:
    """True for 127.0.0.0/8, ::1 and ::ffff:127.0.0.1; False for anything
    else, an unknown or unparsable peer included."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


class ForgedTunnel(Exception):
    """A request that carries `CF-Connecting-IP` from a socket that is not
    this machine's: not cloudflared, so the header is the client's own."""


def tunnel_via(value: str | None, peer: str | None) -> str | None:
    """The tunnelled address of a request, or None if it did not come through
    the tunnel. `value` is its `CF-Connecting-IP`, `peer` the socket's host.

    The header is believed only from loopback, where cloudflared is; with it
    from anywhere else the request is nobody's to serve, and `ForgedTunnel`
    says so. `TunnelGate` refuses those before any route runs; this is what
    every route that reads the header reads it through, so none of them can
    take a forged one at its word.
    """
    if value is None:
        return None
    if not is_loopback(peer):
        raise ForgedTunnel(peer or "?")
    return TunnelGate.address(value)


class Told:
    """Lines said at most once per key every ten minutes."""

    EVERY_S = 600.0

    def __init__(self) -> None:
        self._told: dict[str, float] = {}

    def __call__(self, key: str, msg: str, *args) -> bool:
        now = time.monotonic()
        if now - self._told.get(key, -self.EVERY_S) < self.EVERY_S:
            return False
        if len(self._told) > 500:
            self._told.clear()
        self._told[key] = now
        log.warning(msg, *args)
        return True


def forged_peer(scope) -> str | None:
    """The socket peer of an ASGI request that carries `CF-Connecting-IP`
    from anywhere but loopback ("?" when the peer is unknown), else None."""
    if not any(name.lower() == TunnelGate.HEADER for name, _ in scope.get("headers") or []):
        return None
    client = scope.get("client")
    host = client[0] if client else None
    return None if is_loopback(host) else (host or "?")


class TunnelAccess:
    """Cloudflare Access's word for who is asking, checked rather than taken.

    With Access in front of the hostname, the edge signs somebody in and then
    puts a token on every request it lets through — `Cf-Access-Jwt-Assertion`,
    and the `CF_Authorization` cookie the browser carries back, the WebSocket
    handshake included. It is an RS256 JWT signed by the team's own keys, and
    it is the only thing here that names a person rather than an address or a
    machine.

    The edge refusing the unsigned is not enough to lean on: a hostname that
    is taken out of the Access application, or a second route to the same
    tunnel, forwards requests nobody signed in for and nothing would say so.
    So the token is verified here — signature, `aud`, `iss`, `exp` — and a
    request without a good one is refused before a device token is looked at.

    The keys are fetched once and kept. Access rotates them, so a `kid` that
    is not among them fetches again — at most once a minute, whatever the
    answer was, or anybody could make this daemon fetch on every request by
    inventing one. A fetch that fails keeps the keys already held.

    The fetcher and the clock are passed in so a test can replace both.
    """

    HEADER = b"cf-access-jwt-assertion"
    COOKIE = "CF_Authorization"
    REFETCH_S = 60.0
    # Between the edge's clock and this machine's. Without it somebody who
    # signed in a second ago is refused for a token from the future.
    LEEWAY_S = 60
    TEAM = re.compile(r"[a-z0-9][a-z0-9-]*")

    def __init__(self, fetch=fetch_jwks, clock=time.monotonic) -> None:
        self.fetch = fetch
        self.clock = clock
        # Each team's keys and when they were last fetched: a daemon behind
        # two Access doors keeps both, rather than refetching at every switch.
        self.teams: dict[str, tuple[dict[str, jwt.PyJWK], float | None]] = {}
        self._fetching = asyncio.Lock()

    @classmethod
    def token(cls, scope) -> str:
        """The token on a request: the edge's header, or else the browser's cookie."""
        cookies = ""
        for name, value in scope.get("headers") or []:
            name = name.lower()
            if name == cls.HEADER:
                return value.decode("latin-1").strip()
            if name == b"cookie":
                cookies = value.decode("latin-1")
        for part in cookies.split(";"):
            name, _, value = part.strip().partition("=")
            if name == cls.COOKIE:
                return value
        return ""

    async def email(self, token: str, team: str, aud: str, emails: set[str]) -> str:
        """The mail a token was issued to, or `AccessRefused`.

        Empty for a token that verifies and has no mail in it — a service
        token — which only passes when there is no list to be on.
        """
        if not aud or not self.TEAM.fullmatch(team):
            raise AccessRefused("tunnel_access_team and tunnel_access_aud are not both set")
        if not token:
            raise AccessRefused("no Access token")
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError as exc:
            raise AccessRefused(f"not a token: {exc}") from None
        key = await self._key(team, kid) if isinstance(kid, str) else None
        if key is None:
            raise AccessRefused("signed by a key the team does not publish")
        try:
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"], audience=aud,
                issuer=f"https://{team}.cloudflareaccess.com", leeway=self.LEEWAY_S,
                options={"require": ["exp", "aud", "iss"]})
        except jwt.PyJWTError as exc:
            raise AccessRefused(str(exc)) from None
        email = str(claims.get("email") or "").strip().lower()
        if emails and email not in emails:
            raise AccessRefused(f"{email or 'a token with no mail'} is not in tunnel_access_emails")
        return email

    async def email_from(self, token: str, doors: list[tuple[str, str]], emails: set[str]) -> str:
        """`email` for a token that may come from any of several doors.

        The door is picked by the token's own `iss`, unverified, so only that
        team's keys are fetched; `email` then checks everything, `iss` included.
        """
        if len(doors) == 1 or not token:
            return await self.email(token, *doors[0], emails)
        try:
            iss = jwt.decode(token, options={"verify_signature": False}).get("iss")
        except jwt.PyJWTError as exc:
            raise AccessRefused(f"not a token: {exc}") from None
        refused = AccessRefused(f"issued by {iss!r}, which is none of the tunnel_access doors")
        for team, aud in doors:
            if iss == f"https://{team}.cloudflareaccess.com":
                try:
                    return await self.email(token, team, aud, emails)
                except AccessRefused as exc:
                    refused = exc
        raise refused

    async def _key(self, team: str, kid: str) -> jwt.PyJWK | None:
        keys, _ = self.teams.get(team, ({}, None))
        if kid in keys:
            return keys[kid]
        # One fetch at a time: the requests that arrive while it is out wait
        # for its answer instead of each sending their own.
        async with self._fetching:
            keys, fetched_at = self.teams.get(team, ({}, None))
            now = self.clock()
            due = fetched_at is None or now - fetched_at >= self.REFETCH_S
            if kid not in keys and due:
                self.teams[team] = (keys, now)
                try:
                    keys = self._parse(await self.fetch(
                        f"https://{team}.cloudflareaccess.com/cdn-cgi/access/certs"))
                except Exception as exc:
                    log.warning("could not fetch the Access keys of %s: %s", team, exc)
                else:
                    self.teams[team] = (keys, now)
        return self.teams.get(team, ({}, None))[0].get(kid)

    @staticmethod
    def _parse(jwks: dict) -> dict[str, jwt.PyJWK]:
        keys = {}
        for raw in jwks.get("keys") or []:
            try:
                keys[raw["kid"]] = jwt.PyJWK.from_dict(raw)
            except Exception:
                continue
        return keys


class TunnelGate:
    """The door a Cloudflare tunnel comes in by.

    `bind` decides who can reach the daemon over the network, and for a tailnet
    that is the whole of the question. A tunnel goes around it: `cloudflared`
    runs on this machine, so as far as the socket is concerned every request it
    forwards is local, and the address that actually asked is in a header —
    `CF-Connecting-IP`, written by Cloudflare's own edge and not by whoever
    connected to it.

    So that header is what tells a tunnelled request from a local one, and a
    tunnelled request is served only when its address is in
    `tunnel_allow_ips`. An empty list refuses all of them, which is the point:
    starting a tunnel in front of this daemon opens nothing by itself.

    The header is believed only from loopback (127.0.0.0/8, ::1,
    ::ffff:127.0.0.1), because that is where cloudflared is. A client on the
    tailnet or the LAN can write the header itself, and believing it would
    let it use a tunnel-only token off the tunnel, or send five wrong tokens
    in a household's name and lock that household out. So a request that
    carries the header from any other socket peer — an unknown one included —
    is refused here, 403 or close 1008, before a token is looked at: it is
    not counted by `TunnelLock`, nobody is told, and the line about it is
    written once per peer every ten minutes. A cloudflared on another machine
    is therefore not supported. Without the header nothing changes.

    With `tunnel_access_*` set, an address in the list is not enough: the
    request must also carry a Cloudflare Access token that verifies — see
    `TunnelAccess`. With all three set, the mail list included, the token is
    also enough without the list: an address it does not know is served when
    its token verifies for a mail on the list, because a phone on mobile data
    changes address every day and the mail does not. Access without a mail
    list leaves the address list as the door. All of it is settled here,
    before a device token is looked at, and the device token and its lockout
    still apply to whoever gets through.

    Pure ASGI rather than `BaseHTTPMiddleware` because the socket matters more
    than the routes do: `/ws` is where a client asks for anything, and an HTTP
    middleware never sees it.
    """

    HEADER = b"cf-connecting-ip"
    TOLD_EVERY_S = 600.0

    def __init__(self, app, cfg, access: TunnelAccess | None = None) -> None:
        self.app = app
        self.cfg = cfg
        self.access = access or TunnelAccess()
        self._told: dict[str, float] = {}
        self._forged = Told()

    @staticmethod
    def address(value: str | None) -> str | None:
        """The address in a `CF-Connecting-IP` value, or None if there is none.

        A proxy chain would comma-separate; the edge's own is first.
        """
        if value is None:
            return None
        return value.split(",")[0].strip()

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket"):
            peer = forged_peer(scope)
            if peer is not None:
                self._forged(peer, "request carrying CF-Connecting-IP from %s refused: "
                             "only cloudflared on this machine may send it", peer)
                await self._refuse(scope, send)
                return
        ip = self._claimed(scope) if scope["type"] in ("http", "websocket") else None
        client = scope.get("client")
        peer = SOCKET_PEER.set(client[0] if client else None)
        try:
            await self._gate(ip, scope, receive, send)
        finally:
            SOCKET_PEER.reset(peer)

    async def _gate(self, ip: str | None, scope, receive, send) -> None:
        if ip is None:
            await self.app(scope, receive, send)
            return
        # Only on the tunnel's path: one stat per tunnelled request, none at
        # all for the tailnet, and an edited setting needs no restart — see
        # Config.refresh_tunnel.
        self.cfg.refresh_tunnel()
        listed = self.cfg.tunnel_allows(ip)
        want = self.cfg.tunnel_access()
        # Access with a mail list names the person, which is what the address
        # list was standing in for: so it lets in an address the list does not
        # know. Without a list it is only "somebody the Access policy took",
        # and the address list stays the door.
        signs_in = want is not None and bool(want[1]) and all(t and a for t, a in want[0])
        if not listed and not signs_in:
            # "Divan is down" from somebody at home is, most days, a provider
            # that changed their address, and without this line nothing here
            # shows it.
            self._tell(ip, "not in tunnel_allow_ips")
            await self._refuse(scope, send)
            return
        email = None
        if want is not None:
            try:
                email = await self.access.email_from(self.access.token(scope), *want)
            except AccessRefused as exc:
                if listed:
                    log.warning("tunnel request from %s refused by Access: %s", ip, exc)
                else:
                    self._tell(ip, f"not in tunnel_allow_ips and refused by Access: {exc}")
                await self._refuse(scope, send)
                return
        signed_in = ACCESS_EMAIL.set(email)
        try:
            await self.app(scope, receive, send)
        finally:
            ACCESS_EMAIL.reset(signed_in)

    def _tell(self, ip: str, why: str) -> None:
        """Log a refusal of an unlisted address, once per address and reason every ten minutes.

        The whole internet is unlisted, so the line is held back rather than
        written for every request somebody sends.
        """
        now = time.monotonic()
        key = f"{ip} {why}"
        if now - self._told.get(key, -self.TOLD_EVERY_S) >= self.TOLD_EVERY_S:
            if len(self._told) > 500:
                self._told.clear()
            self._told[key] = now
            log.warning("tunnel request from %s refused: %s", ip, why)

    def _claimed(self, scope) -> str | None:
        """The address Cloudflare says asked, or None if this is not tunnelled."""
        for name, value in scope.get("headers") or []:
            if name.lower() == self.HEADER:
                return self.address(value.decode("latin-1"))
        return None

    async def _refuse(self, scope, send) -> None:
        if scope["type"] == "websocket":
            # Closing before accepting is what turns the handshake into a 403,
            # which is what a browser needs to stop retrying.
            await send({"type": "websocket.close", "code": 1008})
            return
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b'{"detail":"forbidden"}'})


class TunnelLock:
    """Failed sign-ins through the tunnel, counted per address and acted on.

    An address in `tunnel_allow_ips` is a household, and the token is all that
    tells one machine in it from another — so somebody inside the list can sit
    and guess. Five different wrong tokens inside ten minutes and the address
    is refused for the next ten, the right token included.

    What is counted is a guess, and a guess is a token nobody has seen before.
    The same wrong token again is not a second guess: it is a browser that
    stored a stale token and keeps reconnecting, and counting every retry is
    how the panel locked its own household out (2 Oct 2026). So a token is
    counted once per window, by its hash. A token the daemon knows but that
    does not open the tunnel is not counted at all — see `Server._admit`.

    Only the tunnel's addresses are ever in here. `CF-Connecting-IP` is written
    by Cloudflare's edge, so a request from outside cannot choose it; a
    tailnet client has no such header and never meets this, and one that
    writes the header itself is refused by `TunnelGate` before it gets here.
    A program on this machine can write it, as cloudflared does: with Access
    set it gets no further than `TunnelGate`, without it it can lock an
    address out (docs/TUNNEL.md).

    The lock lives in memory, and `unlock` lifts it on the running daemon —
    `divan unlock <ip>`, or the same request from a paired phone.

    The clock is passed in so a test can move it.
    """

    LIMIT = 5
    WINDOW_S = 600.0

    def __init__(self, clock=time.time) -> None:
        self.clock = clock
        # Per address: when each distinct wrong token was first seen, by hash.
        self.failed: dict[str, dict[str, float]] = {}
        self.until: dict[str, float] = {}

    def locked(self, key: str) -> bool:
        return self.locked_until(key) is not None

    def locked_until(self, key: str) -> float | None:
        """When the lock on this address lifts, or None if it is not locked."""
        until = self.until.get(key)
        if until is None:
            return None
        if self.clock() < until:
            return until
        del self.until[key]
        return None

    def fail(self, key: str, token: str = "") -> bool:
        """Count one wrong token. True if it is the one that locked the address.

        A token already counted inside the window is not counted again.
        """
        now = self.clock()
        seen = {h: t for h, t in self.failed.get(key, {}).items() if now - t < self.WINDOW_S}
        digest = hashlib.sha256(token.encode()).hexdigest()
        if digest in seen:
            self.failed[key] = seen
            return False
        seen[digest] = now
        if len(seen) < self.LIMIT:
            self.failed[key] = seen
            return False
        # The count starts again when the lock lifts, so one window is one lock
        # and one notification.
        self.failed.pop(key, None)
        self.until[key] = now + self.WINDOW_S
        return True

    def unlock(self, key: str) -> bool:
        """Lift the lock on an address and forget its count. True if it was locked."""
        was = self.locked(key)
        self.failed.pop(key, None)
        self.until.pop(key, None)
        return was
