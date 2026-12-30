"""The code the web panel asks for before it opens the person's passwords.

A browser left open, or a panel's token in the wrong hands, would otherwise show
every password in the vault (vault.py). So a client without a lock of its own
asks for a six-digit code, mailed to the one address written here, and has the
vault for ten minutes. Two kinds of device are not asked: the phone app, which
asks the phone's own lock before it shows the screen, and this computer's
command line, which is how agents read a password with nobody there.

In `[vault]` of config.toml, written by hand; without `code_to` nothing is asked:

    code_to = "me@example.com"
    code_from = "Divan <noreply@example.com>"
    code_mail = ["/opt/homebrew/bin/msmtp", "-t"]

`code_mail` is a program that takes a whole message on stdin and sends it to the
address in its `To`, as `sendmail -t` does. The code goes nowhere else: not into
an argument, not into the log.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import re
import secrets
import subprocess
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, Callable

from .vault import VaultError

log = logging.getLogger("rac.vault")

#: How long an unlock lasts, and how long a mailed code can still be used.
OPEN_S = 600
CODE_S = 600
#: Wrong codes before the mailed one is dropped.
TRIES = 5
#: A second request this soon after a mail is answered with the first one, and
#: this many mails go out in an hour. Together with TRIES: 50 guesses an hour,
#: out of a million.
RESEND_S = 60
MAILS_PER_HOUR = 10
MAIL_TIMEOUT_S = 30

MAIL_TEXT = {
    "en": {
        "subject": "{code} is your Divan password code",
        "body": "Your code to open the passwords in Divan: {code}\n\n"
                "It works for 10 minutes. If you did not ask for it, somebody else has your Divan "
                "panel open: do not give them this code, and revoke that device in Settings.\n",
    },
}


def masked(address: str) -> str:
    """An address as a screen may show it to whoever is in front of it."""
    name, _, domain = address.partition("@")
    return f"{name[:1]}•••{name[-1:] if len(name) > 2 else ''}@{domain}"


class VaultLock:
    def __init__(self, conf: Callable[[], dict], words: Callable[[], dict] = lambda: MAIL_TEXT["en"],
                 run: Callable[..., Any] = subprocess.run, clock: Callable[[], float] = time.time) -> None:
        self._conf, self._words, self._run, self._clock = conf, words, run, clock
        self._code: str | None = None      # the mailed code still waiting to be typed
        self._tries = 0
        self._mails: list[float] = []      # when each of the last hour's codes was mailed
        self._open: dict[str, float] = {}  # what `unlock` handed out -> when it ends
        self._sending = asyncio.Lock()

    def check(self, dev: Any, key: Any) -> None:
        """Refuse a request for the vault that has neither a lock of its own nor an unlock."""
        if not self._conf().get("code_to"):
            return
        # `tunnel` is a browser whatever it says of itself in `hello`.
        if getattr(dev, "cli", False) or (getattr(dev, "app", False) and not getattr(dev, "tunnel", False)):
            return
        if self._open.get(str(key or ""), 0) <= self._clock():
            raise VaultError("the passwords are locked: ask for a code (vault.code)", "vault_locked")

    async def send(self) -> dict:
        """Mail a code, unless the last one was only just mailed and still works."""
        conf = self._conf()
        to, command = str(conf.get("code_to") or ""), conf.get("code_mail")
        if not to or not isinstance(command, list) or not command:
            raise VaultError("[vault] needs code_to and code_mail to mail a code", "vault_code_mail")
        async with self._sending:
            now = self._clock()
            self._mails = [at for at in self._mails if now - at < 3600]
            since = now - self._mails[-1] if self._mails else RESEND_S
            if self._code is None or since >= RESEND_S:
                if len(self._mails) >= MAILS_PER_HOUR:
                    raise VaultError("too many codes were asked for; try again in an hour", "vault_code_wait")
                # Counted before it is sent: a mailer that fails is not asked without end either.
                self._mails.append(now)
                since = 0
                self._code = None
                code = f"{secrets.randbelow(1_000_000):06d}"
                await asyncio.to_thread(self._mail, command, to, str(conf.get("code_from") or to), code)
                self._code, self._tries = code, 0
        return {"to": masked(to), "resend_in": int(RESEND_S - since)}

    def _mail(self, command: list, to: str, sender: str, code: str) -> None:
        words = self._words()
        mail = EmailMessage()
        # The code is in the subject, so two codes are never folded into one thread.
        mail["Subject"] = words["subject"].format(code=code)
        mail["From"], mail["To"] = sender, to
        mail["Date"], mail["Message-ID"] = formatdate(), make_msgid(domain=to.rpartition("@")[2])
        mail.set_content(words["body"].format(code=code))
        try:
            done = self._run([str(c) for c in command], input=mail.as_bytes(), capture_output=True,
                             timeout=MAIL_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("the vault code was not mailed: %s", type(exc).__name__)
            raise VaultError("the code could not be mailed", "vault_code_mail") from None
        if done.returncode:
            said = (done.stderr or b"").decode(errors="replace").replace(code, "******").strip()
            log.warning("the vault code was not mailed: exit %s: %s", done.returncode, said[-300:])
            raise VaultError("the code could not be mailed", "vault_code_mail")

    def unlock(self, typed: Any) -> dict:
        """The mailed code for ten minutes of the vault. A code opens it once."""
        now = self._clock()
        if self._code is None or now - self._mails[-1] >= CODE_S:
            raise VaultError("that code no longer works; ask for a new one", "vault_code_expired")
        if not hmac.compare_digest(re.sub(r"\D", "", str(typed or "")).encode(), self._code.encode()):
            self._tries += 1
            if self._tries >= TRIES:
                self._code = None
                raise VaultError("too many wrong codes; ask for a new one", "vault_code_expired")
            raise VaultError("that is not the code that was mailed", "vault_code_wrong")
        self._code = None
        key = secrets.token_urlsafe(32)
        self._open = {k: until for k, until in self._open.items() if until > now} | {key: now + OPEN_S}
        return {"unlock": key, "seconds": OPEN_S}
