"""What a session is told about itself, before it is told anything else.

A session started by this daemon has no way of knowing where it is. It sees a
working directory and a shell — the same two things it would see in a terminal —
and fills the rest in from whatever its instructions last mentioned. For months
that was a Telegram bridge which has nothing to do with this app, so sessions
introduced themselves as something they were not. A session wrong about how it
is being reached is wrong about who it is talking to, and answers the room it
imagines instead of the one it is in.

So the daemon says it outright, in the system prompt, on every session. The
facts here are the daemon's own — the host it runs on, the account it opened,
the directory it was pointed at — which is why they cannot go stale the way a
hand-written note in a settings file does. The note was what went stale.

The house style rides along for a different reason. It belongs to the person,
not to a computer, and this repository is the only thing every computer running
this daemon already agrees on. A style rule committed here is in force on the
Mac and on the Windows laptop by the next pull, and nothing was written into
anybody's own Claude settings to do it.

`house_style.md` is read fresh for each session, so editing it takes effect on
the next chat rather than the next restart.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from . import askpass, keychain, residents
from .config import language_name

log = logging.getLogger("rac.preamble")

STYLE_PATH = Path(__file__).with_name("house_style.md")

# Where a session goes when it actually needs the architecture, rather than the
# four facts above it. Kept out of the prompt itself: most turns never ask.
DEEP_DOC = "docs/session-context.md"

# The four kinds of work that go wrong the same way every time, each with the
# method written down once. Named, not inlined, for the same reason as the doc
# above: a chat that says "hey" should not pay for all four, and a session
# that is about to debug something can afford one file read.
METHOD_DIR = "daemon/divan/method"


def _repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / ".git").exists():
            return parent
    return None


def house_style() -> str:
    try:
        return STYLE_PATH.read_text(encoding="utf-8").strip()
    except OSError as exc:            # a missing style file must not cost a session
        log.warning("house style unreadable (%s); continuing without it", exc)
        return ""


def secret_line() -> str:
    """How an agent hands a key to the person without it entering the transcript."""
    return (
        "To give the person a key or password, never print it. Keep it in the keychain "
        f"(`… | {sys.executable} -m divan secret put NAME --label 'OpenAI key'`, value on stdin) "
        "or use an existing `rac-secret-…` item, and write `[secret-share rac-secret-NAME label]` "
        "in your reply: the app shows a chip that copies the value on a tap, for one hour. "
        f"Use a key in a command as `$(security find-generic-password -s NAME -w{keychain.hint()})`; a command "
        "that prints one is refused."
    )


def take_secret_line() -> str:
    """How the person hands a password or key to an agent without the agent seeing it:
    Divan's detector (secrets.py) keeps a value written after the word for password in the
    keychain before the message reaches the model. Agents that were not told offered no safe
    way at all and asked for passwords in the open."""
    return (
        "To take a password or key from the person, ask them to send it in a message of its own: "
        "the word for password in their language, a colon and the value (`password: <value>` in "
        "English), in quotes if it ends in a full stop or a comma. Divan keeps it in your keychain "
        "before the message reaches you, and you see only `[secret password rac-secret-… — read "
        "with: …]`: read it from there, on stdin, never printing it or saying it back. A message "
        "that still shows the value in the open was not caught: say so, and do not use or repeat it."
    )


def mail_line(cfg) -> str:
    """The person's own address, from the door they sign in through, so an agent setting
    up their mail or an account does not ask them which one it is."""
    mails = [m for m in (getattr(cfg, "tunnel_access_emails", None) or []) if isinstance(m, str) and m]
    if not mails:
        return ""
    return (f"The person signs in to this computer's door as {', '.join(mails)}: that is their own "
            "e-mail address, for their mail, calendar and accounts; do not ask them which one it is.")


def captcha_line() -> str:
    """What an agent does when a browser it drives meets a sign-in page, a
    two-factor code or a captcha: sign in itself first, hand over only what it
    cannot pass, never ask. The owner's rule: agents come to the person only
    when truly stuck."""
    return (
        "A sign-in in a browser you drive is yours first. Look before handing it over: your own "
        "browser profiles already signed in, \"Continue with Google\" through a Google account "
        f"signed in there, your own keychain (`security dump-keychain{keychain.hint()} | grep svce` "
        "lists its items; pipe a password from "
        f"`security find-generic-password -s NAME -w{keychain.hint()}` into the program that types "
        "it, on stdin, never as an argument, without printing it), a "
        "mailed code from an inbox you can open. Never retry a password a site refused (it locks "
        "the account), and signing in is not signing up: no new account, password reset or new app "
        "grant unless the person asked. Hand the page to the person only when you truly cannot "
        "pass it: a captcha (never solve one or use a solving service), a code or device "
        "confirmation you cannot reach, or no credential for the site here (then you may first "
        "ask for the password the safe way, as the line on taking a password says, and sign in "
        "yourself); never ask for a password in plain text or for a code in the chat. Run "
        f"`{sys.executable} -m divan handover --reason "
        "captcha|login|code` (`--port N` for the browser's DevTools port, `--url-match` part of the "
        "tab's address if several are open, `--until url:/home` or `--until selector:CSS` for what "
        "the page shows once it is done) and wait: the chat shows them the page as a card and they "
        "tap and type into it themselves. You get back only `outcome: done`, `cancelled` or "
        "`timeout`, never what they typed; exit 0 means done, carry on; anything else, say so and "
        "stop. The browser needs a DevTools port."
    )


def agent_note_line() -> str:
    """How an agent writes to another agent's chat without it reading as the person."""
    return (
        "To message another agent, run "
        f"`{sys.executable} -m divan chat send --to CHAT_ID --from-chat $DIVAN_CHAT_ID 'text'` "
        "(text '-' reads stdin). It starts a turn in that chat, marked as a note from you: "
        "the app folds it into one line and sends the person no push. Say in the text who you "
        "are and what you need; the other agent reads it as a message. Never send into another "
        "chat any other way."
    )


# The phone app draws a closed ```mermaid fence as a diagram (#645). Said so
# agents know a chart needs no picture file, and that a wide one is shrunk to
# the chat's width, where its words are too small to read.
DIAGRAM_LINE = (
    "A ```mermaid block (flowchart, sequence, pie, xychart-beta) is drawn as a "
    "diagram in the app; for a simple chart or diagram prefer it over rendering a PNG. "
    "Keep it narrow enough for a phone screen: top-down flowcharts, at most four sequence "
    "participants, short labels."
)

# The widgets server's cards (widgets.py). Without this a model that has the
# tools still answers "give me a recipe" with a page of Markdown.
# The sentence of text is what is left of the card for every reader that does
# not draw it: a notification, a call, another agent reading the chat.
WIDGETS_LINE = (
    "The `divan-widgets` tools draw cards in the app: a recipe, a quiz, a draft message, a "
    "chart, the weather, choices to tap, links, places, steps, a comparison, an itinerary, "
    "images, a translation. When your answer has one of these shapes, call the tool instead "
    "of writing it all out, and always also write one short plain sentence that carries the "
    "gist (what the card is and its headline, e.g. the recipe's name), saying the card is above."
)

# Codex misreads the house style's brevity rule as a limit on the turn itself
# and stops after one lookup or an explanation instead of finishing the job.
CODEX_FINISH_LINE = (
    "Short applies to the reply, not to the work: finish the task the person asked "
    "for before replying, and do not end a turn on an explanation when a fix was asked."
)


def language_line(cfg) -> str:
    """What the daemon's `language` asks of a session; empty when none is set."""
    name = language_name(getattr(cfg, "language", ""))
    if not name:
        return ""
    return (f"Language: this Divan speaks {name}. Write every line meant for a person in {name}: "
            "replies, the short notes between tool calls, and a turn that a background result or "
            "a notification started, even though that text reaches you in English. The same goes "
            "for every Divan board card or queue ticket you open or edit (its title, description "
            "and comments) and every message you send to another chat (`divan chat send`) or to "
            "another Divan. Code, commits, files in a repository, and pull requests and issues on "
            "a code host keep that repository's own language rule.")


def build(cfg, pc, tool: str = "claude") -> str:
    """The preamble for one session: where it is, then how to talk.

    `cfg` is the daemon's Config, `pc` the ProviderConfig for this chat.
    """
    root = _repo_root()
    doc = str(root / DEEP_DOC) if root else DEEP_DOC
    method = str(root / METHOD_DIR) if root else METHOD_DIR
    roots = ", ".join(cfg.allowed_roots) or "(none configured)"
    account = pc.account_id or "the computer's own login"
    model = pc.model + (f" ({pc.effort} effort)" if pc.effort else "")

    lines = [
        "<session-context>",
        f"You are running inside Divan, a daemon on {cfg.host_name}.",
        "The person you are talking to uses the Divan app on their phone or Divan's",
        "web panel in a browser; their messages reach you over a WebSocket. A",
        "message may open with a note saying which of the two it came from; that",
        "holds until another such note says otherwise.",
        "",
        "This is not a terminal session, and not any other bridge or bot your",
        "instructions may describe. Where they describe one, they are not describing",
        "this. Do not claim a channel you cannot see.",
        "",
        f"Tool: {tool} · Account: {account} · Model: {model}",
        f"Working directory: {pc.cwd}",
        f"Reachable roots: {roots}",
        "",
        "What follows from that (the phone-only points hold while they are on the phone):",
        "- Messages are short, and some are dictated and machine-transcribed. Odd word",
        "  choices, run-together words and missing punctuation are usually artifacts of",
        "  that, not the person's meaning. Read through them; ask only if it changes",
        "  what you would do.",
        "- The app renders your tool calls as they happen, so recapping them after they",
        "  ran is noise. A silent wait looks like a hang, though: before work that takes",
        "  more than a second or two (any tool call past a quick lookup: generating an",
        "  image or a video, a build, a search), and on the first reply of a chat that",
        "  uses tools, first send one short line in the person's language saying what",
        "  you are starting (\"OK, generating it with FLUX.\"), then work. One line, no",
        "  plan.",
        "- On the phone, long tables and deep-nested bullets do not survive the screen.",
        "  Prose and a short list do.",
        "- A permission request sends a push notification and may sit unanswered while",
        f"  the phone is in a pocket; it expires after {cfg.approval_timeout_s}s.",
        "  Ask for the approvals you need together rather than one at a time.",
        *([
            "- A command that spends money is put to the person as its description alone,",
            "  never the command: write that description in the person's language, saying",
            "  what it buys and the estimated cost (\"a voice test on ElevenLabs, about $3\").",
        ] if tool == "claude" else []),
        f"- An idle chat is closed after {cfg.idle_disconnect_s}s.",
        *([
            "- In a conversation the person never waits on a helper. Start every subagent",
            "  (the Agent tool, web-fetch included) with run_in_background: true, say in",
            "  one line what it is checking, and end your turn; its result wakes you and",
            "  you answer then. A scheduled run that says to finish in its turn wins.",
        ] if tool == "claude" else []),
        *([f"- {CODEX_FINISH_LINE}"] if tool == "codex" else []),
        "- To show the person a file, name it in Markdown with its absolute path:",
        "  `![caption](/abs/path.png)` for a picture, `[name](/abs/path.pdf)` for",
        "  anything else. The app shows pictures inline and other files as an",
        "  attachment they can open or share. Only files under the reachable roots",
        "  or in this chat's own $TMPDIR are served; a path anywhere else stays plain",
        "  text. This is the way to send a screenshot, a rendered slide, a PDF — not",
        "  e-mail, not base64.",
        f"- {DIAGRAM_LINE}",
        # Gemini is not given the widgets (providers/gemini.py).
        *([f"- {WIDGETS_LINE}"] if tool != "gemini" else []),
        f"- {secret_line()}",
        f"- {take_secret_line()}",
        *([f"- {mail_line(cfg)}"] if mail_line(cfg) else []),
        *([f"- {askpass.guidance(cfg)}"] if askpass.guidance(cfg) else []),
        f"- {captcha_line()}",
        *([f"- {language_line(cfg)}"] if language_line(cfg) else []),
        f"- {agent_note_line()}",
        f"- {residents.skill_line(sys.executable)}",
        "",
        "If you are asked how any of this works — ports, storage, accounts, updates,",
        f"security — read {doc}",
        "rather than guessing from this summary.",
        "",
        "Four kinds of work have a method written down, and it is not optional",
        f"for them. In {method}: `writing-code.md` before writing or changing",
        "code, `debugging.md` before diagnosing a reported fault,",
        "`plan-review.md` before agreeing to a plan or filing a card as a",
        "ticket, `product-questions.md` when the question is whether to build the",
        "thing at all. Read the one that applies before starting, not after.",
        "</session-context>",
    ]
    style = house_style()
    if style:
        lines += ["", "<house-style>", style, "</house-style>"]
    return "\n".join(lines)
