"""What a call says and listens for: English here, other languages from a pack.

A pack is `<lang dir>/<lang>/daemon/talk.json` (divan/lang.py) with any of the
keys of `ENGLISH`: `templates`, `yes`, `no`, `noise`, `trailing`, `examples`
and `pronunciations`. A language without a pack is spoken to in English.
"""
from __future__ import annotations

import re

from .. import lang as langpacks

RULES = """You are the voice of Divan, on a phone call with the owner of this computer. Divan runs coding-agent chats on the computer.

Each turn you get the current STATE, the caller's language as LANG, and what the caller SAID. SAID is speech recognition output: it may contain errors, noise or half sentences.

Reply with exactly one line, in one of these forms:
SAY <one or two short spoken sentences, in the language LANG>
DO send <chat> | <the instruction for that chat, in the caller's own words and language, complete>
DO start <project> | <the instruction for the new chat, in the caller's own words and language>
DO approve <chat>
DO deny <chat>
DO stop <chat>
DO bye

Rules:
- SAY answers questions from STATE: what is running, what a chat is doing, what waits for approval. Plain speech: no lists, no markdown, no ids like c1, use the chat's title. Never invent chats, projects or facts that are not in STATE.
- DO only when the caller clearly asks for that action. The computer reads it back and asks the caller to confirm, so do not ask for confirmation yourself and never claim something was done.
- <chat> is an id from STATE (c1, c2, ...). If it is unclear which chat or project is meant, SAY a short question instead.
- An approval marked app-only cannot be answered by voice: SAY that it must be answered in the app.
- If SAID is noise, a fragment, or not addressed to you, reply: SAY ?
- DO bye when the caller says goodbye or wants to hang up."""

EXAMPLE_STATE = """STATE
projects: shop, blog
c1 "Checkout bug" project=shop status=running doing="fixing the tax rounding, running tests"
c2 "New post layout" project=blog status=awaiting_approval approval="pip install markdown"
c3 "Wipe build cache" project=shop status=awaiting_approval approval="rm -rf ~/cache" (app-only)"""

ENGLISH = {
    "examples": [
        ["what's going on right now", "SAY Checkout bug is running, it is fixing the tax rounding. New post layout and Wipe build cache are waiting for your approval."],
        ["tell the checkout chat to also update the changelog when it's done", "DO send c1 | Also update the changelog when you are done."],
        ["start something new in blog, add an RSS feed", "DO start blog | Add an RSS feed."],
        ["allow the pip install", "DO approve c2"],
        ["deny the request in new post layout", "DO deny c2"],
        ["approve wiping the cache", "SAY That one can only be answered in the app, it deletes files."],
        ["stop the checkout chat", "DO stop c1"],
        ["tell the chat to fix it", "SAY Which chat do you mean, and what should it fix?"],
        ["thanks for watching", "SAY ?"],
        ["okay that's all, bye", "DO bye"],
    ],
    "templates": {
        # Given to the recogniser as what was said just before: the words it should expect.
        "hint": "We are talking about the chats, projects and approvals in Divan: {names}.",
        "greeting": "I'm listening.",
        "greeting_chat": "I'm listening, in {title}.",
        "readback_send": "To {title}: {text}",
        "readback_start": "A new chat in {project}: {text}",
        "readback_approve": "{title} wants to run: {what}. Allow it?",
        "readback_deny": "Deny what {title} is asking for: {what}?",
        "readback_stop": "Stop {title}?",
        "ask_send": "Shall I send it?",
        "ask_start": "Shall I start it?",
        "done_send": "Sent.",
        "done_start": "Started.",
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
        "unclear": "Sorry, I did not catch that.",
        "lost_words": "Sorry, I lost what you just said. Please say it again.",
        "bye": "Goodbye.",
        "not_running": "{title} is not running.",
        "note_done": "{title} has finished.",
        "note_reply": "{title} says: {text}",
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
    # A sentence that ends on one of these is not over.
    "trailing": ["and", "but", "or", "so", "because", "to", "the", "a", "then", "with", "that", "also", "um", "uh"],
    "pronunciations": {},
}


def faithful(text: str, said: str) -> str:
    """The instruction to hand on: the model's wording if it is made of what
    the caller said, the caller's own words if it is not.

    The answering model turns "tell it to run the tests too" into "Run the
    tests too", which is what a chat should be sent. It is a small model and
    sometimes writes an instruction nobody spoke. So its words are checked
    against the caller's, by their first letters (a suffix may change, a stem
    may not): when fewer than two in three were said, what was actually said
    goes instead, and that is what is read back.
    """
    def stems(t: str) -> list[str]:
        return [w[:4] for w in _norm(t).split() if len(w) > 2]
    want, have = stems(text), set(stems(said))
    if not want:
        return said.strip()
    hit = sum(1 for w in want if w in have)
    return text.strip() if hit / len(want) >= 0.66 else said.strip()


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

    def shots(self) -> list[list[str]]:
        """The examples as chat turns, languages interleaved so neither is last."""
        rows = [ENGLISH["examples"]] + [(self.packs.get(c) or {}).get("examples") or [] for c in self.langs if c != "en"]
        codes = ["en"] + [c for c in self.langs if c != "en"]
        out, first = [], True
        for i in range(max(len(r) for r in rows)):
            for code, r in zip(codes, rows):
                if i < len(r):
                    said, reply = r[i]
                    head = EXAMPLE_STATE + "\n" if first else ""
                    out.append([f"{head}LANG: {code}\nSAID: {said}", reply])
                    first = False
        return out
