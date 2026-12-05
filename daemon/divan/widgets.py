"""Cards an agent can draw in the chat instead of a wall of text.

A recipe, a quiz, a draft e-mail, a chart, the weather, a few choices to tap:
the agent calls one of the tools below with the content, and the phone and the
panel draw it as a card. The drawing is done there, from the tool call's own
input, which already reaches them as a `tool.use` event and is kept in the
transcript like any other: a card survives a reload because the call does.

So this server does almost nothing. It lists the tools, checks a call's input
against the tool's schema (a card drawn from half an input is worse than the
plain text the model would otherwise have written, and an error tells the
model what to fix), and answers "shown".

The names are claude.ai's own (`recipe_display_v0`, `message_compose_v1`, ...):
a model has seen them there, and that prior is free.

It is attached to every chat, on Claude Code and on Codex
(`Provider.attach_agent`), and nobody is asked before one is called: drawing
a card touches nothing.

    python -m divan.widgets      # MCP over stdio

The protocol is spoken here with the standard library rather than through the
`mcp` package: that package comes in only with the Claude SDK, at whichever
major version it pins, and the two majors start a server differently. Four
methods of newline-delimited JSON-RPC are the whole of what this needs.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

#: The server's name in both tools, so the tools are `mcp__widgets__<name>`.
SERVER = "widgets"
VERSION = "1"

INSTRUCTIONS = ("Cards drawn in the person's chat app. Prefer one over a long text answer "
                "when the content has its shape; write the card's text in the person's language.")

S = {"type": "string"}
N = {"type": "number"}
I = {"type": "integer"}
#: The icon is drawn from this, not from the condition's words, which are in
#: the person's language.
WMO = {"type": "integer", "description": "WMO weather code (open-meteo `weather_code`)"}


def _arr(items: dict, **kw) -> dict:
    return {"type": "array", "items": items, **kw}


def _obj(props: dict, required: tuple = (), **kw) -> dict:
    return {"type": "object", "properties": props, "required": list(required), **kw}


def _d(schema: dict, text: str) -> dict:
    return {**schema, "description": text}


#: name -> (description, input schema). The descriptions are read by the
#: model in every chat, so each says when to use the card and stops there.
TOOLS: dict[str, tuple[str, dict]] = {
    "chart_display_v0": (
        "Draw a line, bar, pie or donut chart. Use for numbers compared across categories or "
        "over time; one or two numbers are better as text.",
        _obj({"type": {"enum": ["line", "bar", "pie", "donut"]}, "title": S,
              "labels": _d(_arr(S, minItems=1), "x-axis categories, or slice names for pie/donut"),
              "series": _d(_arr(_obj({"name": S, "values": _arr(N)}, ("values",)), minItems=1),
                           "one value per label; pie/donut use the first series"),
              "unit": _d(S, "suffix for values, e.g. '%', ' kg'")},
             ("type", "labels", "series"))),
    "quiz_display_v0": (
        "An interactive quiz the person answers on their phone, with a flashcard view of the "
        "same questions; answers are checked there. Do not also write the questions or answers "
        "as text.",
        _obj({"title": S,
              "questions": _arr(_obj({"question": S, "options": _arr(S, minItems=2, maxItems=6),
                                      "answer": _d(I, "0-based index of the correct option"),
                                      "explanation": S},
                                     ("question", "options", "answer")), minItems=1),
              "cards": _d(_arr(_obj({"front": S, "back": S}, ("front", "back")), minItems=1),
                          "flashcards only, when there is nothing to choose between")},
             (), anyOf=[{"required": ["questions"]}, {"required": ["cards"]}])),
    "recipe_display_v0": (
        "A recipe card: servings the person can scale, ingredients, numbered steps with timers. "
        "Use whenever you give a recipe.",
        _obj({"title": S, "description": S, "images": _d(_arr(S), "https urls"),
              "servings": I, "time": _d(S, "total, e.g. '25 min'"),
              "ingredients": _arr(_obj({"name": S, "amount": _d(N, "for `servings`; scaled"),
                                        "unit": S}, ("name",)), minItems=1),
              "steps": _arr(_obj({"text": S, "timer_seconds": I}, ("text",)), minItems=1)},
             ("title", "ingredients", "steps"))),
    "message_compose_v1": (
        "A draft e-mail or text message the person can copy or open in Mail/Messages. Use when "
        "they ask you to write a message for them to send; `variants` for alternative tones.",
        _obj({"kind": {"enum": ["email", "text"]}, "to": _arr(S), "cc": _arr(S), "subject": S,
              "body": S,
              "variants": _arr(_obj({"label": S, "subject": S, "body": S}, ("label", "body")))},
             ("body",))),
    "weather_display_v0": (
        "A weather card. Fetch the data yourself first (e.g. api.open-meteo.com), then pass it "
        "here instead of describing it.",
        _obj({"location": S, "units": {"enum": ["C", "F"]},
              "current": _obj({"temp": N, "condition": S, "code": WMO, "high": N, "low": N,
                               "feels_like": N}, ("temp",)),
              "hourly": _arr(_obj({"time": S, "temp": N, "code": WMO}, ("time", "temp"))),
              "daily": _arr(_obj({"day": S, "high": N, "low": N, "code": WMO}, ("day",)))},
             ("location", "current"))),
    "link_preview_display_v0": (
        "Cards for the links you recommend or cite, instead of a list of bare urls.",
        _obj({"links": _arr(_obj({"url": S, "title": S, "description": S, "image": S, "site": S},
                                 ("url",)), minItems=1)}, ("links",))),
    "step_card_display_v0": (
        "Instructions the person follows step by step (setup, how-to). Not for code changes "
        "you make yourself.",
        _obj({"title": S, "steps": _arr(_obj({"title": S, "detail": S}, ("title",)), minItems=1)},
             ("steps",))),
    "options_card_display_v0": (
        "Choices the person taps; the tapped label arrives as their next message, so end your "
        "turn after calling it. Use when you need them to pick one of a few options.",
        _obj({"question": S,
              "options": _arr(_obj({"label": S, "description": S}, ("label",)), minItems=2,
                              maxItems=8)},
             ("options",))),
    "comparison_card_display_v0": (
        "A side-by-side comparison of a few items (products, plans, options) on the same "
        "criteria.",
        _obj({"title": S, "criteria": _d(_arr(S, minItems=1), "row names"),
              "items": _arr(_obj({"name": S, "values": _d(_arr(S), "one per criterion")},
                                 ("name", "values")), minItems=2),
              "pick": _d(I, "0-based index of the item you recommend")},
             ("criteria", "items"))),
    "itinerary_display_v0": (
        "A day-by-day plan for a trip or an event.",
        _obj({"title": S,
              "days": _arr(_obj({"label": _d(S, "e.g. 'Day 1 - Fri 12 Dec'"),
                                 "items": _arr(_obj({"time": S, "title": S, "place": S, "note": S},
                                                    ("title",)), minItems=1)},
                                ("label", "items")), minItems=1)},
             ("days",))),
    "places_list_display_v0": (
        "A list of places (restaurants, shops, sights) with address, rating and a maps link.",
        _obj({"title": S,
              "places": _arr(_obj({"name": S, "address": S, "rating": _d(N, "0-5"), "note": S,
                                   "url": _d(S, "maps link; built from name and address if omitted")},
                                  ("name",)), minItems=1)},
             ("places",))),
    "image_display_v0": (
        "Show images inline: https urls, or absolute paths of files on this computer under "
        "the reachable roots.",
        _obj({"images": _arr(_obj({"src": S, "caption": S}, ("src",)), minItems=1)}, ("images",))),
    "translation_display_v0": (
        "A translation card: the source text and its translation, with an optional "
        "pronunciation and notes.",
        _obj({"source_text": S, "translated_text": S, "source_lang": S, "target_lang": S,
              "pronunciation": S, "notes": S},
             ("source_text", "translated_text"))),
}


def server() -> dict:
    """How a tool starts this server: the daemon's own interpreter and this
    package, wherever it is installed, so a chat gets the same widgets as the
    daemon that runs it."""
    return {"command": sys.executable, "args": ["-m", "divan.widgets"],
            "env": {"PYTHONPATH": str(Path(__file__).resolve().parents[1])}}


def check(name: str, args: Any) -> str | None:
    """Why `args` cannot be drawn as `name`, or None when it can."""
    if name not in TOOLS:
        return f"unknown widget {name!r}"
    from jsonschema import Draft202012Validator

    errors = sorted(Draft202012Validator(TOOLS[name][1]).iter_errors(args), key=lambda e: list(e.path))
    if errors:
        e = errors[0]
        where = "/".join(str(p) for p in e.path) or "input"
        return f"{where}: {e.message}"
    # What a schema cannot say: values that line up with their labels.
    if name == "chart_display_v0":
        n = len(args["labels"])
        if any(len(s["values"]) != n for s in args["series"]):
            return f"series: every series needs exactly {n} values, one per label"
    if name == "quiz_display_v0":
        for i, q in enumerate(args.get("questions") or []):
            if not 0 <= q["answer"] < len(q["options"]):
                return f"questions/{i}/answer: not an index into its options"
    if name == "comparison_card_display_v0":
        n = len(args["criteria"])
        if any(len(it["values"]) != n for it in args["items"]):
            return f"items: every item needs exactly {n} values, one per criterion"
    return None


def call(name: str, args: Any) -> tuple[str, bool]:
    """A tool call's answer and whether it is an error."""
    why = check(name, args)
    if why:
        return f"Not shown: {why}. Fix the input and call again.", True
    if name == "options_card_display_v0":
        return "Shown. The person's choice arrives as their next message; end your turn.", False
    if name == "quiz_display_v0":
        return "Shown. The person answers on their phone; do not repeat the answers.", False
    return "Shown to the person as a card; do not repeat its content as text.", False


def answer(msg: dict) -> dict | None:
    """The reply to one JSON-RPC message, or None for a notification."""
    if "id" not in msg:
        return None
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        result: dict = {"protocolVersion": params.get("protocolVersion") or "2025-06-18",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": SERVER, "version": VERSION},
                        "instructions": INSTRUCTIONS}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": s}
                            for n, (d, s) in TOOLS.items()]}
    elif method == "tools/call":
        text, failed = call(str(params.get("name")), params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": text}], "isError": failed}
    else:
        return {"jsonrpc": "2.0", "id": msg["id"],
                "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def serve(stdin=None, stdout=None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply: dict | None = {"jsonrpc": "2.0", "id": None,
                                  "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = answer(msg) if isinstance(msg, dict) else None
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
