"""Which keychain file `security` reads and writes, when it must be named.

A person's daemon runs as a LaunchDaemon (`UserName=<person>`). There is no
login session, so `security list-keychains` holds only the System keychain,
`list-keychains -d user -s` changes nothing, and `find-generic-password -s NAME`
exits 44 though the item is in the person's keychain. Naming the keychain file
as the last argument works. The script that starts such a daemon unlocks that
file and exports its path as `DIVAN_KEYCHAIN`; every `security` call here
appends it. Unset, nothing is appended and `security` uses its search list as
it always has.

The variable is inherited by the chat agents, so the command they are told to
use names the same file (`hint`).
"""
from __future__ import annotations

import os
import shlex

ENV = "DIVAN_KEYCHAIN"


def path() -> str | None:
    """The keychain file to name, or None to use `security`'s search list."""
    value = os.environ.get(ENV, "").strip()
    return value or None


def args() -> list[str]:
    """What goes last on a `security` command line: the file, or nothing.

    It must be last: `security` stops reading options at the first word that
    is not one, so a flag after it would be taken for another keychain.
    """
    p = path()
    return [p] if p else []


def hint() -> str:
    """The same, as text for a shell command an agent is told to type: a leading
    space and the quoted path, or "" when unset."""
    p = path()
    return f" {shlex.quote(p)}" if p else ""
