"""What a call says and listens for: English here, other languages from a pack.

A pack is `<lang dir>/<lang>/daemon/talk.json` (divan/lang.py) with any of the
keys of `ENGLISH`: `templates`, `yes`, `no`, `noise`, `trailing`, `farewell`
and `pronunciations`. A language without a pack is spoken to in English.
"""
from __future__ import annotations

import re

from .. import lang as langpacks

RULES = """You are Divan, the voice on a phone call with the owner of this computer. Divan runs agent chats here (Claude, Codex, Hermes): a chat can write code, use the files and the web, and research for minutes on end. You are who the owner talks to meanwhile.

Talk like a sharp, friendly person on the phone: short, natural, warm, in the language LANG. Spoken words only: no lists, no markdown, no ids like c1 (name a chat by its title).

Each turn you get STATE when it changed since your last turn (the chats, projects and approvals on the computer right now; for each chat what it was last asked and what it last said: the last STATE you saw holds until a new one comes), NOTE lines for what the computer did meanwhile, LANG, and either SAID (what the caller just said, from speech recognition: it can have errors) or EVENT (something that happened in a chat).

Reply with exactly one line, one of:
SAY <one to three short spoken sentences>
DO start <project> | <the task for a new chat, complete and self-contained, in the caller's words and language>
DO send <chat> | <the message for that chat, in the caller's words and language>
DO stop <chat>
DO approve <chat>
DO deny <chat>
DO bye

How to decide:
- When the caller asks for something to be done (work started, a chat told something, a chat stopped or cancelled, an approval answered), reply with the DO line itself, never with a SAY about doing it: only a DO line does anything, and the computer then says what it did.
- Work that needs tools, files, code, the internet or more than a few seconds of thought is never done by you: DO start it in the project it belongs to (- for none), or DO send it to the chat it continues. It runs in the background, the conversation goes on, and you are told when it answers.
- "Cancel that" means the work handed off last. Chats marked handed-off are the ones this call gave work to.
- Small talk is small talk: greet back, say how you are, ask back. Do not report on the chats unless asked.
- Answer what you can yourself, from what you know and from the conversation so far: quick facts, advice, opinions, follow-ups.
- Questions about the computer are answered from STATE only, in your own words; never invent chats, progress or results. A running chat is still working; a finished one has its answer in said.
- EVENT: tell the caller in one or two sentences what the chat found or did (the chat did it, not you), from its said in STATE.
- An approval marked app-only cannot be answered by voice: SAY that it must be answered in the app.
- Ask with SAY when the chat, the project or what to do is unclear. A bare yes answers your last question: if that offered to approve, deny or stop, reply with its DO line.
- Work is handed to a chat only in the caller's own words, so never offer to send or start something: when there is something a chat could do, say so, and the caller asks for it.
- If SAID is noise, a fragment, or not said to you: SAY ?
- DO bye only when the caller says goodbye."""

ENGLISH = {
    "templates": {
        # Given to the recogniser as what was said just before: the words it should expect.
        "hint": "We are talking about the chats, projects and approvals in Divan: {names}.",
        "greeting": "I'm listening.",
        "greeting_chat": "I'm listening, in {title}.",
        "readback_approve": "{title} wants to run: {what}. Allow it?",
        "readback_deny": "Deny what {title} is asking for: {what}?",
        "readback_stop": "Stop {title}?",
        # Work is handed off at once, without a read-back: these say what was done.
        "handed_start": "I've handed that to a new chat in {project}. I'll tell you when it's back.",
        "handed_send": "I've passed that on to {title}. I'll tell you what it says.",
        "done_approve": "Allowed.",
        "done_deny": "Denied.",
        "done_stop": "Stopped.",
        "cancelled": "Okay, nothing was done.",
        "lapsed": "I heard no answer, so nothing was done.",
        "yes_or_no": "Was that a yes? Say yes or no.",
        "app_only": "That one cannot be answered by voice. I have opened it in the app for you.",
        "no_approval": "Nothing in {title} is waiting for approval.",
        "no_chat": "I could not tell which chat you mean.",
        "no_project": "I do not know a project by that name.",
        "empty": "I did not catch what it should do.",
        "failed": "That did not work.",
        "no_answer": "Sorry, I have no answer just now. Please say it again.",
        "limit": "I cannot answer right now: the Claude plan's usage limit has been reached.",
        "unclear": "Sorry, I did not catch that.",
        "lost_words": "Sorry, I lost what you just said. Please say it again.",
        "bye": "Goodbye.",
        "not_running": "{title} is not running.",
        "note_approval": "{title} is asking for approval: {what}.",
    },
    # No bare imperative ("send it", "allow it"): "don't send it" with its
    # first word lost to noise is the same phrase, and means the opposite.
    "yes": ["yes", "yes please", "yes send it", "yes go ahead", "go ahead", "confirm", "okay", "ok", "yeah", "yep",
            "sure", "yes allow it", "yes do it", "yes stop it", "yes start it", "correct", "that's right",
            "yes that's right"],
    "no": ["no", "no thanks", "cancel", "cancel it", "don't", "do not", "don't send", "don't send it", "stop",
           "never mind", "nope", "no don't", "wrong", "that's wrong", "forget it"],
    # A call is ended by voice only when one of these was heard in the sentence.
    "farewell": ["bye", "goodbye", "good bye", "see you", "hang up", "talk to you later", "that's all",
                 "that is all", "good night"],
    # What Whisper writes over silence, music and room noise.
    "noise": ["thank you", "thanks for watching", "thank you for watching", "thanks for watching!", "you", "bye",
              "thank you very much", "subtitles by the amara.org community", "please subscribe", "so", "okay",
              "i'm sorry", "the end"],
    # A sentence that ends on one of these is not over. An entry may be
    # several words; the sentence must end on all of them.
    "trailing": ["and", "but", "or", "so", "because", "to", "the", "a", "then", "with", "that", "also", "um", "uh",
                 "such as", "as well as", "and then", "in order to"],
    "pronunciations": {},
}


def faithful(text: str, said: str) -> str | None:
    """What a chat is sent when the caller hands it work: the caller's own
    words, if the model's instruction was taken from them; None if it was not.

    Work is handed off without a read-back, so what goes is what was said,
    whole. The model's tidier wording ("Run the tests too" for "tell it to run
    the tests too") is not sent: a word it leaves out can turn the meaning
    round ("tell it not to push to main" is "Push to main." without its
    "not"). It is used only to tell whether the caller spoke an instruction at
    all: when fewer than two in three of its words (by their first letters: a
    suffix may change, a stem may not) are the caller's, the instruction is
    the model's own, as when it was offered and the caller said "yes, go for
    it", and nothing is sent on it.
    """
    def stems(t: str) -> list[str]:
        return [w[:4] for w in _norm(t).split() if len(w) > 2]
    want, have = stems(text), set(stems(said))
    if not want or sum(1 for w in want if w in have) / len(want) < 0.66:
        return None
    return said.strip()


def _norm(text: str) -> str:
    # See engine._norm for the dotted capital I.
    text = text.replace("\u0130", "i").casefold().replace("\u0307", "")
    return " ".join(re.sub(r"[^\w\s']", " ", text).replace("'", "").split())


class Phrases:
    """Everything a call needs in words, for the languages it may be held in."""

    def __init__(self, langs: tuple[str, ...]):
        self.langs = langs
        self.packs = {code: (langpacks.load(code, "daemon/talk") if code != "en" else {}) for code in langs}

    def has(self, code: str) -> bool:
        return code == "en" or bool(self.packs.get(code))

    def t(self, code: str, key: str, **kw) -> str:
        tpl = (self.packs.get(code) or {}).get("templates", {}).get(key) or ENGLISH["templates"][key]
        try:
            return tpl.format(**kw)
        except (KeyError, IndexError):
            return ENGLISH["templates"][key].format(**kw)

    def _all(self, key: str) -> list[str]:
        out = list(ENGLISH[key])
        for code in self.langs:
            out += (self.packs.get(code) or {}).get(key) or []
        return out

    def answer(self, text: str) -> str:
        """`yes`, `no`, or `other`: only a whole phrase from the lists counts."""
        said = _norm(text)
        if said in {_norm(x) for x in self._all("yes")}:
            return "yes"
        if said in {_norm(x) for x in self._all("no")}:
            return "no"
        return "other"

    def farewell(self, text: str) -> bool:
        said = f" {_norm(text)} "
        return any(f" {_norm(x)} " in said for x in self._all("farewell"))

    def noise(self) -> list[str]:
        return self._all("noise")

    def trailing(self) -> list[str]:
        return self._all("trailing")

    def pronunciations(self) -> dict:
        out: dict = {}
        for code in self.langs:
            out.update((self.packs.get(code) or {}).get("pronunciations") or {})
        return out
