"""sudo for a chat's agent, without the agent ever holding the password.

An agent that needed root used to read the password out of the keychain and
pipe it into `sudo -S`. On the incident that started this, sudo had its
credentials cached, did not read the first line, and the password was stored
as part of a value that a later check printed into the chat.

With `sudo_secret` set in config.toml (`password-eda746de`, meaning the item
`rac-secret-password-eda746de`), the daemon writes a small script into its own
home, `askpass`, that prints that item's value and nothing else, and gives
every chat's agent `SUDO_ASKPASS` pointing at it. The agent runs `sudo -A …`:
sudo starts the script, reads the password from its output, and the agent
never sees it. The session context tells it so, and never to read the item
itself; the command guard refuses a command that does
(`security.prints_secret`), and the item's value is blanked in whatever the
daemon stores or sends (secret_values.py), in case it gets out some other way.

Unset, nothing changes: no script, no variable, no guidance.
"""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

from . import keychain, secret_values

ENV = "SUDO_ASKPASS"
SECURITY = "/usr/bin/security"
SCRIPT_NAME = "askpass"
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")

# The item named in the configuration this process last saw: what the command
# guard refuses to let an agent read. None is off.
_service: str | None = None
_path: str | None = None


def service_for(name: str | None) -> str | None:
    """The keychain service `sudo_secret` names, or None when it is unset or not a name."""
    name = (name or "").strip()
    if name.startswith("rac-secret-"):
        name = name[len("rac-secret-"):]
    if not _NAME.match(name):
        return None
    return f"rac-secret-{name}"


def current_service() -> str | None:
    return _service


def script_text(service: str, security: str = SECURITY, named: list[str] | None = None) -> str:
    named = keychain.args() if named is None else named
    words = " ".join(shlex.quote(w) for w in
                     [security, "find-generic-password", "-s", service, "-w", *named])
    return ("#!/bin/sh\n"
            "# Written by the Divan daemon (askpass.py): sudo -A reads its password from here.\n"
            "# Do not run it yourself; its output is the password.\n"
            f"exec {words}\n")


def install(service: str, path: Path, security: str = SECURITY,
            named: list[str] | None = None) -> Path:
    """Write the script for `service` at `path` (0700), unless it is already there as is."""
    text = script_text(service, security, named)
    try:
        if path.read_text() == text and os.access(path, os.X_OK):
            return path
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o700)
    os.replace(tmp, path)
    return path


def configure(cfg, home: Path | None = None, security: str = SECURITY) -> dict[str, str]:
    """Follow `cfg.sudo_secret`: install the script and return the environment a
    chat's agent gets ({SUDO_ASKPASS: path}), or {} when it is unset.

    It also tells the command guard which item to protect and has the item's
    value watched, so it is blanked wherever it shows up.
    """
    global _service, _path
    service = service_for(getattr(cfg, "sudo_secret", ""))
    _service = service
    if service is None:
        _path = None
        return {}
    if home is None:
        from . import config
        home = config.CONFIG_DIR
    path = install(service, Path(home) / SCRIPT_NAME, security)
    _path = str(path)
    secret_values.watch(service)
    return {ENV: str(path)}


def guidance(cfg) -> str | None:
    """The line an agent is told when sudo goes through the askpass script, else None."""
    service = service_for(getattr(cfg, "sudo_secret", ""))
    if service is None:
        return None
    return ("For root, run `sudo -A …` (`sudo -A -v` to check): SUDO_ASKPASS hands sudo its "
            "password, and you never see it. Never use `sudo -S`, never pipe a password into "
            f"anything, and never read the keychain item `{service}` or run $SUDO_ASKPASS "
            "yourself; a command that does is refused.")


REFUSED = ("Not run: this reads the keychain item that holds sudo's password. Use `sudo -A …`: "
           "SUDO_ASKPASS gives sudo the password without it passing through you or the chat.")


#: Where a command starts: the line's start, a new line, a list or pipe
#: operator, a subshell, a group or a command substitution.
_STARTS = r"(?:^|[\n;&|(`{]|\$\()"
#: Words that run what follows them as a command, or read it as a script:
#: assignments, the wrappers, the shells with their flags (`bash -lc …`, the
#: form Codex sends every command in), `source`, `.` and `eval`.
_RUNNERS = (r"(?:(?:\w+=\S*|exec|env|command|builtin|nohup|nice|time|sudo|source|\.|eval|if|then|do|else|"
            r"elif|while|until|!|(?:\S*/)?(?:sh|bash|zsh|dash|ksh|fish)|-[\w-]+)\s+)*")


def _askpass_refs() -> str:
    """Every spelling of the script as a word: `$SUDO_ASKPASS`, `${SUDO_ASKPASS}`,
    its path, and that path from `~` or `$HOME`, or relative (`./askpass`)."""
    refs = [r"\$\{?" + ENV + r"\}?"]
    if _path:
        refs.append(re.escape(_path))
        home = os.path.expanduser("~").rstrip("/")
        if home and _path.startswith(home + "/"):
            refs.append(r"(?:~|\$\{?HOME\}?)" + re.escape(_path[len(home):]))
        refs.append(r"(?:\.\.?/)(?:[^\s;&|()`]*/)?" + re.escape(os.path.basename(_path)))
    return "(?:" + "|".join(refs) + r")(?![\w/.-])"


def reads_sudo_item(cmd: str) -> bool:
    """Whether `cmd` reads the sudo item: names it beside a keychain read, or runs
    the askpass script itself (`$SUDO_ASKPASS`, or its path, as a command, in
    any quoting, through a shell's `-c`, `source` or `eval` too)."""
    service = _service
    if not cmd or not service:
        return False
    if re.search(re.escape(service) + r"(?![a-z0-9-])", cmd) and re.search(
            r"\b(?:find-generic-password|find-internet-password|dump-keychain)\b", cmd):
        return True
    # Quotes only group words: `bash -lc '$SUDO_ASKPASS'` runs it all the same.
    bare = re.sub(r"[\"'\\]", "", cmd)
    return bool(re.search(_STARTS + r"\s*" + _RUNNERS + _askpass_refs(), bare))
