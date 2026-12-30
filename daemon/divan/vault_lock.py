"""The code the web panel asks for before it opens the person's passwords.

A browser left open, or a panel's token in the wrong hands, would otherwise show
every password in the vault (vault.py). So a client without a lock of its own
asks for a six-digit code, mailed to the one address written here, and has the
vault for ten minutes. Two kinds of device are not asked: the phone app, which
asks the phone's own lock before it shows the screen, and this computer's
command line, which is how agents read a password with nobody there. The phone
is taken at its word (`hello`), except on a device a browser has ever used.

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
#: No second mail goes out this soon after the first, and no more than this many
#: in an hour. Together with TRIES: 50 guesses an hour, out of a million.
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
    def __init__(self, conf: Callable[[], dict], run: Callable[..., Any] = subprocess.run,
                 clock: Callable[[], float] = time.time) -> None:
        self._conf, self._run, self._clock = conf, run, clock
        self._code: str | None = None      # the mailed code still waiting to be typed
        self._sent: float | None = None    # when it was mailed; None again once it was used
        self._tries = 0
        self._mails: list[float] = []      # when each of the last hour's mails was asked for
        self._open: dict[str, float] = {}  # what `unlock` handed out -> when
        self._sending = asyncio.Lock()

    def _within(self, at: float | None, span: float) -> bool:
        """Less than `span` seconds since `at`. A clock set back ends it."""
        return at is not None and 0 <= self._clock() - at < span

    def check(self, dev: Any, key: Any) -> None:
        """Refuse a request for the vault that has neither a lock of its own nor an unlock."""
        if not self._conf().get("code_to"):
            return
        if dev.cli or (dev.app and not dev.web and not dev.tunnel):
            return
        if not self._within(self._open.get(str(key or "")), OPEN_S):
            raise VaultError("the passwords are locked: ask for a code (vault.code)", "vault_locked")

    async def send(self, words: dict = MAIL_TEXT["en"]) -> dict:
        """Mail a code, unless the last one was only just mailed."""
        conf = self._conf()
        to, command = str(conf.get("code_to") or ""), conf.get("code_mail")
        if not to or not isinstance(command, list) or not command:
            raise VaultError("[vault] needs code_to and code_mail to mail a code", "vault_code_mail")
        async with self._sending:
            if not self._within(self._sent, RESEND_S):
                self._mails = [at for at in self._mails if self._within(at, 3600)]
                if len(self._mails) >= MAILS_PER_HOUR:
                    raise VaultError("too many codes were asked for; try again in an hour", "vault_code_wait")
                # Counted before it is sent: a mailer that fails is not asked without end either.
                self._mails.append(self._clock())
                code = f"{secrets.randbelow(1_000_000):06d}"
                await asyncio.to_thread(self._mail, command, to, str(conf.get("code_from") or to), code, words)
                # Only now: until this one is out, the one before it still works.
                self._code, self._sent, self._tries = code, self._clock(), 0
            elif self._code is None:    # five wrong tries, and the minute is not over
                raise VaultError("too many wrong codes; ask for a new one in a minute", "vault_code_wait")
            return {"to": masked(to), "resend_in": int(RESEND_S - (self._clock() - self._sent))}

    def _mail(self, command: list, to: str, sender: str, code: str, words: dict) -> None:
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
        if self._code is None or not self._within(self._sent, CODE_S):
            raise VaultError("that code no longer works; ask for a new one", "vault_code_expired")
        if not hmac.compare_digest(re.sub(r"\D", "", str(typed or "")).encode(), self._code.encode()):
            self._tries += 1
            if self._tries >= TRIES:
                self._code = None
                raise VaultError("too many wrong codes; ask for a new one", "vault_code_expired")
            raise VaultError("that is not the code that was mailed", "vault_code_wrong")
        self._code = self._sent = None
        key = secrets.token_urlsafe(32)
        self._open = {k: at for k, at in self._open.items() if self._within(at, OPEN_S)} | {key: self._clock()}
        return {"unlock": key, "seconds": OPEN_S}
