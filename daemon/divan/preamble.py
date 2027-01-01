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
import shutil
import sys
from pathlib import Path

from . import askpass, keychain, lang, residents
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


def language_style(code: str | None) -> dict:
    """The optional `<lang>/daemon/style.json` pack for local tone examples and
    per-turn reminders, kept out of this English-only repository."""
    code = str(code or "").strip().lower()
    if not code or code == "en":
        return {}
    return lang.load(code, "daemon/style")


def style_block(cfg=None) -> str:
    """The `<house-style>` block placed at the very end of every provider's
    system prompt so recency works for style rather than burying it under
    rules and memory. Empty when `house_style.md` cannot be read."""
    style = house_style()
    if not style:
        return ""
    extra = language_style(getattr(cfg, "language", "")).get("prompt")
    parts = [style]
    if isinstance(extra, str) and extra.strip():
        parts.append(extra.strip())
    return "\n".join(["<house-style>", "\n\n".join(parts), "</house-style>"])


def style_reminder(language_code: str | None = "", detected_language: str | None = None) -> str:
    """One short line reminding a model of plain-prose style right before a
    turn (Gemini has no UserPromptSubmit hook, and long contexts dilute system
    instructions). Uses the language pack's `reminder` when present."""
    pack_line = language_style(language_code).get("reminder")
    if isinstance(pack_line, str) and pack_line.strip():
        return " ".join(pack_line.split())
    name = language_name(str(language_code or "")) or detected_language
    lead = f"Reply in plain spoken {name} like texting a teammate." if name else "Reply in plain spoken prose like texting a teammate."
    return (f"{lead} Replace em-dashes and semicolons with commas or periods, "
            "use no bold text or bold bullet labels, and skip filler or ticket-ID dumps.")


def divan_cli(python: str | None = None) -> str:
    """The command an agent runs this computer's `divan` with. `-P` keeps the
    folder the command is run in off the module path: a chat's folder may hold
    a `divan` package of its own, and that is not the one to run."""
    return f"{python or sys.executable} -P -m divan"


def secret_line() -> str:
    """How an agent uses a key without it becoming a program's argument, and hands
    one to the person. Another user of the computer reads every running program's
    arguments with `ps -axww`: a key passed as `-H "Bearer $(security …)"` was in
    the clear there the moment the command ran (23 Dec 2026)."""
    find = f"security find-generic-password -s NAME -w{keychain.hint()}"
    return (
        "Never pass a key or password as an argument to a program (also not through `$(…)`): anyone "
        "on this computer reads a program's arguments with `ps`. Hand it to the program on stdin: "
        f"`{find} | program --password-stdin`; for a header, "
        f"`{find} | sed 's/^/Authorization: Bearer /' | curl -H @- URL`; or through a mode-600 file "
        f"the same command writes and deletes: `f=$(mktemp) && {find} >\"$f\" && program "
        "--password-file \"$f\"; rm -f \"$f\"`. Never print it; a command that prints one is refused. "
        "Where this computer is set to ask, a call that sends a key waits for the person's approval: "
        "an unattended run should not depend on one. "
        "To give the person a key or password, keep it in the keychain "
        f"(`… | {divan_cli()} secret put NAME --label 'OpenAI key'`, value on stdin) "
        "or use an existing `rac-secret-…` item, and write `[secret-share rac-secret-NAME label]` "
        "in your reply: the app shows a chip that copies the value on a tap, for one hour."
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
    two-factor code or a captcha: sign in itself first; with no credential, ask
    the person once which of two safe ways they want; hand the page over only
    to somebody who is there. The owner's rule: agents come to the person only
    when truly stuck. A card opened for nobody timed out unseen, and one on a
    headed window of a sleeping screen showed nothing at all. How a password is
    taken and kept off a command line is the two secret lines' to say."""
    return (
        "A sign-in in a browser you drive is yours first: try your own signed-in browser profiles, "
        "\"Continue with Google\" through an account signed in there, your keychain "
        f"(`security dump-keychain{keychain.hint()} | grep svce`), a mailed code from "
        "an inbox you can open. Never retry a password a site refused (it locks the account), and "
        "signing in is not signing up: no new account, password reset or new app grant unless the "
        "person asked. With no credential, ask the person in one message: the password the safe way, "
        "or shall you open the page in a window for them to sign in; open that card only on a yes. "
        "A captcha (never solve one or use a solving service) or a code or device confirmation you "
        "cannot reach goes to them unasked: say you are opening the window. Open a card only when "
        "the person's own message started this turn, or the work whose result woke you (a card waits "
        "10 minutes), say \"the window is just below\", and offer it again after a timeout; otherwise "
        "open none: say what is needed, and offer the window when they next write. First check with "
        "a DevTools screenshot that the page shows the sign-in form, and drive the browser headless "
        "at phone size (`--headless=new --window-size=430,900`): a headed one on a sleeping screen "
        "streams nothing. Run "
        f"`{divan_cli()} handover --reason captcha|login|code` (`--port N` the DevTools "
        "port, `--url-match` part of the tab's address, `--until url:/home` or `selector:CSS` once "
        "done) and wait: they tap and type into the card themselves. You get back only "
        "`outcome: done`, `cancelled` or `timeout`, never what they typed; exit 0 means done, carry "
        "on; else say so and stop."
    )


def server_line() -> str:
    """A link the person was given closes by itself (`divan-share`: 60 minutes)
    and nobody wakes the idle chat then, so the server behind it must outlive the
    turn and stop by itself. A background task of the agent's tool dies with the
    idle chat, and `nohup` fails on a person's daemon (a LaunchDaemon, no console:
    "can't detach from console"). Checked on the shared Mac, 23 Dec 2026: the perl
    leader has parent 1 and a session of its own, SIGHUP is ignored down the group,
    the alarm ends the whole group (a wrapper's child too, which an alarm before
    `exec` missed), and `kill -- -PID` ends it sooner. Not said on Windows: no setsid."""
    if sys.platform == "win32":
        return ""
    link = "a `divan-share` link" if shutil.which("divan-share") else "a public link"
    return (
        f"A server behind a link you gave the person ({link}, a preview) must outlive your turn and "
        "stop by itself: bind it to 127.0.0.1 and start it detached from the chat with a deadline, "
        "`perl -e '$SIG{HUP}=\"IGNORE\"; use POSIX; setsid(); $SIG{ALRM}=sub{kill \"TERM\", -$$}; "
        "alarm 3900; system(@ARGV)==-1 and die \"cannot start $ARGV[0]: $!\\n\"' CMD </dev/null >LOG "
        "2>&1 & echo $! >\"$TMPDIR/NAME.pid\"` (3900 s is a 60-minute link and a margin: match a "
        "longer link; `nohup` can fail here with \"can't detach from console\"). CMD is a program and "
        "its arguments, so variables go through `env` (`env PORT=3000 npm start`); LOG says when it "
        "could not start. To stop it sooner, `kill -- -$(cat \"$TMPDIR/NAME.pid\")`. Never as "
        "a background task of your tool: that dies with the idle chat."
    )


# Spending money has its own rule above (claude only, its approval card). What the
# person already asked to have sent is not asked about again: a routine that mails
# their weekly report still mails it. That a push is not a draft is no leave to push.
OUTGOING_LINE = (
    "A message or mail to another person, a post, or an upload to an outside service is shown to "
    "the person as a draft first and goes only after they say to send it, unless they already asked "
    "for that very sending (a routine they set up to mail a weekly report mails it); once sent, "
    "check it the way the recipient sees it. With nobody in the chat (a routine, a queue chat) and "
    "no such request, prepare the draft and report it instead of sending. Not drafts: notes to the "
    "person's own chats or agents (`divan chat send`), a link you give the person, and pushing their "
    "work where they already asked for it to go; that is no leave to push to a company repository's "
    "main branch or to production."
)


def phone_line(cfg) -> str:
    """How the person puts this computer on their phone; only where the link door
    is on (`link`), which is what pairing a phone needs (`pair.phone`)."""
    if not getattr(cfg, "link", False):
        return ""
    return ("The person connects the Divan iPhone app (\"Divan AI\" on the App Store) by scanning "
            "the QR code from the \"Connect your phone\" chat or Settings > Connect phone in the "
            "web panel.")


def agent_note_line() -> str:
    """How an agent writes to another agent's chat without it reading as the person."""
    return (
        "To message another agent, run "
        f"`{divan_cli()} chat send --to CHAT_ID --from-chat $DIVAN_CHAT_ID 'text'` "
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


# Agents took "we should tidy all of this" for a go and began changing things
# before the person had seen a list (owner, 30 Dec 2026). The other half is as
# old a complaint: one yes is enough, they are not asked again at every step.
START_LINE = (
    "When work starts: a question about why, how or whether, a complaint, an opinion or a wish "
    "(\"we should tidy these up\") is not an order. Answer it: look what is behind it, say what you "
    "would do, and change nothing. An order whose result is clear, \"can you fix X\" too, is done at "
    "once, however large, without asking back. "
    "An order over several things they have not named one by one (\"fix all of that\", \"clean this "
    "up\") starts with one short numbered list of what you would do, in one message, and waits for "
    "one yes, unless they already said to go ahead. A yes covers the whole list: carry it to the "
    "end without asking again, and stop only for spending money, for what cannot be undone, for "
    "what goes out to other people, and when what you find changes what they agreed to. What a "
    "scheduled run, a ticket or another agent's note asks for has its yes already."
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


def build(cfg, pc, tool: str = "claude", *, include_style: bool = True) -> str:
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
        START_LINE,
        "",
        "What follows from all this (the phone-only points hold while they are on the phone):",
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
        *([f"- {phone_line(cfg)}"] if phone_line(cfg) else []),
        *([f"- {askpass.guidance(cfg)}"] if askpass.guidance(cfg) else []),
        f"- {captcha_line()}",
        f"- {OUTGOING_LINE}",
        *([f"- {server_line()}"] if server_line() else []),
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
    if include_style:
        style = style_block(cfg)
        if style:
            lines += ["", style]
    return "\n".join(lines)
