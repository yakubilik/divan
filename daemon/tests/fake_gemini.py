#!/usr/bin/env python3
"""A scripted `agy acp` (the Agent Client Protocol over stdio), for the tests.

Answers initialize, session/new, session/resume, session/set_model and
session/set_mode (logged; set_mode is refused when $FAKE_SET_MODE_FAILS is set),
and plays a prompt as updates: an answer in a few chunks, a shell command it
asks about when the prompt says ASK, in agy 1.5.25's own shape (`run_command`
with `CommandLine`, and a `Cwd` of `sub` when the prompt says ASKIN; options
`allow` and `deny`), saying which option it got; or, when the prompt says
QUOTA, the error a spent plan is answered with. CALLS asks about one call of
each other shape in turn (`OTHER_CALLS`), saying "<label> <option>" for each.
Every line it reads goes to $FAKE_LOG; its arguments are the first line.
"""
import json
import os
import sys
import threading

LOG = os.environ.get("FAKE_LOG")
lock = threading.Lock()
answers: dict = {}
cv = threading.Condition()


def log(obj) -> None:
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(obj) + "\n")


def say(obj: dict) -> None:
    with lock:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **obj}) + "\n")
        sys.stdout.flush()


def update(sid: str, u: dict) -> None:
    say({"method": "session/update", "params": {"sessionId": sid, "update": u}})


def chunk(sid: str, text: str) -> None:
    update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})


# label -> a permission request's tool call, as agy 1.5.25 sends them.
OTHER_CALLS = {
    "write": {"name": "write_file", "kind": "edit", "title": "File notes/x.txt",
              "args": {"Path": "notes/x.txt", "Content": "hi", "Overwrite": True}},
    "edit": {"name": "edit_file", "kind": "edit", "title": "Edit notes/y.txt", "args": {"Path": "notes/y.txt"}},
    "nopath": {"name": "replace_file_content", "kind": "edit", "title": "Editing the config", "args": {}},
    "browser": {"name": "browser_input", "kind": "other", "title": "Type into the page",
                "args": {"Text": "hello"}},
    "read": {"name": "view_file", "kind": "read", "title": "View x.txt", "args": {"AbsolutePath": "x.txt"}},
    "agyhook": {"name": "write_file", "kind": "edit", "title": "File .agents/hooks.json",
                "args": {"Path": ".agents/hooks.json", "Content": "{}"}},
    "agycmd": {"name": "run_command", "kind": "execute", "title": "cat ~/.gemini/config/hooks.json",
               "args": {"CommandLine": "cat ~/.gemini/config/hooks.json"}},
}


def ask_about(sid: str, n: int, call: dict) -> str:
    tid = f"call-{n}"
    update(sid, {"sessionUpdate": "tool_call", "toolCallId": tid, "status": "pending", "title": call["title"],
                 "kind": call["kind"], "rawInput": call["args"]})
    ask = f"ask-{n}"
    say({"id": ask, "method": "session/request_permission", "params": {
        "sessionId": sid, "toolCall": {"toolCallId": tid, **call, "rawInput": call["args"]},
        "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]}})
    with cv:
        while ask not in answers:
            cv.wait(1)
    outcome = (answers[ask].get("result") or {}).get("outcome") or {}
    update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": tid, "status": "completed"})
    return outcome.get("optionId") or outcome.get("outcome")


def prompt(rid, sid: str, text: str) -> None:
    if text.startswith("BATCH "):
        for n, item in enumerate(json.loads(text[len("BATCH "):])):
            chunk(sid, f" {item['label']} {ask_about(sid, n, item['call'])}")
        say({"id": rid, "result": {"stopReason": "end_turn"}})
        return
    if "CALLS" in text:
        for n, (label, call) in enumerate(OTHER_CALLS.items()):
            chunk(sid, f" {label} {ask_about(sid, n, call)}")
        say({"id": rid, "result": {"stopReason": "end_turn"}})
        return
    if "QUOTA" in text:
        say({"id": rid, "error": {"code": 429, "message": "Rate limit exceeded. Try again later."}})
        return
    for w in ("g1 ", "g2 ", "g3"):
        chunk(sid, w)
    if "ASK" in text:
        args = {"CommandLine": "touch /tmp/fake-gemini", "toolSummary": "make a file"}
        if "ASKIN" in text:
            args["Cwd"] = "sub"
        call = {"toolCallId": "run-1", "status": "pending", "title": args["CommandLine"], "kind": "execute",
                "rawInput": args, "locations": None}
        update(sid, {"sessionUpdate": "tool_call", **call})
        ask = "1"
        say({"id": ask, "method": "session/request_permission", "params": {
            "sessionId": sid, "toolCall": {"sessionUpdate": "tool_call", "name": "run_command", "args": args, **call},
            "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]}})
        with cv:
            while ask not in answers:
                cv.wait(1)
        outcome = (answers[ask].get("result") or {}).get("outcome") or {}
        update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "run-1", "status": "completed",
                     "content": [{"type": "content", "content": {"type": "text", "text": "done"}}]})
        chunk(sid, f" decision {outcome.get('optionId') or outcome.get('outcome')}")
    say({"id": rid, "result": {"stopReason": "end_turn",
                               "usage": {"inputTokens": 7, "outputTokens": 3, "totalTokens": 10}}})


log({"argv": sys.argv[1:], "home": os.environ.get("HOME"),
     "ustabasi": sorted(k for k in os.environ if k.startswith("USTABASI_"))})
for raw in sys.stdin:
    try:
        m = json.loads(raw)
    except ValueError:
        continue
    log(m)
    if "method" in m and "id" in m:
        meth, rid, p = m["method"], m["id"], m.get("params") or {}
        if meth == "initialize":
            say({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
        elif meth == "session/new":
            say({"id": rid, "result": {"sessionId": "gs1"}})
        elif meth == "session/set_mode" and os.environ.get("FAKE_SET_MODE_FAILS"):
            say({"id": rid, "error": {"code": -32602, "message": "unknown mode"}})
        elif meth in ("session/resume", "session/set_model", "session/set_mode"):
            say({"id": rid, "result": None})
        elif meth == "session/prompt":
            text = " ".join(b.get("text", "") for b in p.get("prompt") or [])
            threading.Thread(target=prompt, args=(rid, p["sessionId"], text), daemon=True).start()
        else:
            say({"id": rid, "error": {"code": -32601, "message": "unknown " + meth}})
    elif "id" in m:
        with cv:
            answers[m["id"]] = m
            cv.notify_all()
