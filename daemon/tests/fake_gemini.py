#!/usr/bin/env python3
"""A scripted `agy acp` (the Agent Client Protocol over stdio), for the tests.

Answers initialize, session/new, session/resume, session/set_model and
session/set_mode (logged), and plays a prompt as updates: an answer in a few
chunks, a shell command it asks about when the prompt says ASK, in agy 1.5.25's
own shape (`run_command` with `CommandLine`, and a `Cwd` of `sub` when the
prompt says ASKIN; options `allow` and `deny`), saying which option it got; or,
when the prompt says QUOTA, the error a spent plan is answered with. Every line it reads goes
to $FAKE_LOG; its arguments are the first line.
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


def prompt(rid, sid: str, text: str) -> None:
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


log({"argv": sys.argv[1:], "home": os.environ.get("HOME")})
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
