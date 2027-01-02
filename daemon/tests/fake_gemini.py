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
import time

LOG = os.environ.get("FAKE_LOG")
lock = threading.Lock()
answers: dict = {}
cancels: dict = {}
session_state: dict = {"mode": ""}
ask_seq = 0
cv = threading.Condition()


def next_ask_id() -> str:
    global ask_seq
    with lock:
        ask_seq += 1
        return f"perm-{ask_seq}"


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


def chunk(sid: str, text: str, meta: dict | None = None) -> None:
    payload: dict = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
    if meta:
        payload["_meta"] = meta
    update(sid, payload)


def thought(sid: str, text: str) -> None:
    update(sid, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": text}})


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


def request_permission(sid: str, tid: str, call: dict) -> str:
    update(sid, {"sessionUpdate": "tool_call", "toolCallId": tid, "status": "pending", "title": call["title"],
                 "kind": call["kind"], "rawInput": call["args"]})
    ask = next_ask_id()
    say({"id": ask, "method": "session/request_permission", "params": {
        "sessionId": sid, "toolCall": {"toolCallId": tid, **call, "rawInput": call["args"]},
        "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]}})
    with cv:
        while ask not in answers:
            cv.wait(1)
    outcome = (answers[ask].get("result") or {}).get("outcome") or {}
    return outcome.get("optionId") or outcome.get("outcome")


def wait_until_cancelled(cancel_ev: threading.Event, ignore_cancel: bool) -> None:
    if ignore_cancel:
        threading.Event().wait()
    else:
        cancel_ev.wait()


def scripted_abort_or_stall(rid, sid: str, text: str, cancel_ev: threading.Event) -> bool:
    ignore_cancel = "IGNORE_CANCEL" in text
    is_recovery = text.lstrip().startswith("[Divan]")
    if not is_recovery:
        for tag in (
            "REAL_ABORT_ONCE",
            "REAL_ABORT_AGY_GUARD",
            "REAL_ABORT_LOOP",
            "REAL_ABORT_EMPTY_RECOVERY",
            "CASE_B_BG_STALL_LOOP",
            "CASE_B_BG_STALL",
            "SILENCE_OPEN_TOOL",
            "SILENCE_IDLE_TURN",
        ):
            if tag in text:
                session_state["mode"] = tag
                break
        else:
            session_state["mode"] = ""
            return False

    mode = session_state.get("mode") or ""
    if not mode:
        return False

    if mode == "SILENCE_IDLE_TURN":
        wait_until_cancelled(cancel_ev, ignore_cancel)
        say({"id": rid, "result": {"stopReason": "cancelled"}})
        return True

    if mode == "SILENCE_OPEN_TOOL":
        update(sid, {
            "sessionUpdate": "tool_call",
            "toolCallId": f"hang-{rid}",
            "status": "in_progress",
            "title": "sleep 9999",
            "kind": "execute",
            "rawInput": {"CommandLine": "sleep 9999"},
        })
        wait_until_cancelled(cancel_ev, ignore_cancel)
        say({"id": rid, "result": {"stopReason": "cancelled"}})
        return True

    if mode in ("CASE_B_BG_STALL", "CASE_B_BG_STALL_LOOP"):
        if is_recovery and mode == "CASE_B_BG_STALL":
            chunk(sid, "Recovered after background cancel.")
            say({"id": rid, "result": {"stopReason": "end_turn",
                                       "usage": {"inputTokens": 4, "outputTokens": 5, "totalTokens": 9}}})
            return True
        chunk(sid, "Running suite... ")
        update(sid, {
            "sessionUpdate": "tool_call",
            "toolCallId": f"bg-{rid}",
            "status": "in_progress",
            "title": "pytest -q",
            "kind": "execute",
            "rawInput": {"CommandLine": "pytest -q"},
        })
        call = {
            "name": "run_command",
            "kind": "execute",
            "title": "touch /tmp/fake-gemini",
            "args": {"CommandLine": "touch /tmp/fake-gemini"},
        }
        tid = f"refused-{rid}"
        decision = request_permission(sid, tid, call)
        if decision == "allow":
            update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": tid, "status": "completed"})
            update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": f"bg-{rid}", "status": "completed"})
            chunk(sid, "finished")
            say({"id": rid, "result": {"stopReason": "end_turn"}})
            return True
        update(sid, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": tid,
            "status": "failed",
            "content": [{"type": "content", "content": {"type": "text", "text": "User denied permission."}}],
        })
        # Simulate agy aborting its planner loop while keeping session/prompt
        # open waiting on the orphaned background tool.
        wait_until_cancelled(cancel_ev, ignore_cancel)
        say({"id": rid, "result": {"stopReason": "cancelled"}})
        return True

    if mode in ("REAL_ABORT_ONCE", "REAL_ABORT_AGY_GUARD", "REAL_ABORT_LOOP", "REAL_ABORT_EMPTY_RECOVERY"):
        if is_recovery and mode in ("REAL_ABORT_ONCE", "REAL_ABORT_AGY_GUARD"):
            chunk(sid, "Recovered with another approach.")
            say({"id": rid, "result": {"stopReason": "end_turn",
                                       "usage": {"inputTokens": 6, "outputTokens": 4, "totalTokens": 10}}})
            return True
        if is_recovery and mode == "REAL_ABORT_EMPTY_RECOVERY":
            say({"id": rid, "result": {"stopReason": "end_turn"}})
            return True
        if not is_recovery:
            chunk(sid, "OK, checking...")
        call = (
            OTHER_CALLS["agycmd"]
            if mode == "REAL_ABORT_AGY_GUARD"
            else {
                "name": "run_command",
                "kind": "execute",
                "title": "touch /tmp/fake-gemini",
                "args": {"CommandLine": "touch /tmp/fake-gemini"},
            }
        )
        tid = f"abort-{rid}"
        decision = request_permission(sid, tid, call)
        if decision == "allow":
            update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": tid, "status": "completed"})
            chunk(sid, " allowed")
        else:
            update(sid, {
                "sessionUpdate": "tool_call_update",
                "toolCallId": tid,
                "status": "failed",
                "content": [{"type": "content", "content": {"type": "text", "text": "User denied permission."}}],
            })
        # Like real agy acp on reject_once with no open background tool: abort
        # immediately with end_turn and zero assistant text after the refusal.
        say({"id": rid, "result": {"stopReason": "end_turn",
                                   "usage": {"inputTokens": 5, "outputTokens": 2, "totalTokens": 7}}})
        return True

    return False


def _run_steps(rid, sid: str, steps: list[dict], cancel_ev: threading.Event) -> None:
    usage = {"inputTokens": 4, "outputTokens": 4, "totalTokens": 8}
    stop_reason = "end_turn"
    for step in steps:
        if cancel_ev.is_set():
            say({"id": rid, "result": {"stopReason": "cancelled"}})
            return
        if "chunk" in step:
            chunk(sid, step["chunk"], step.get("meta"))
        if "reset_chunk" in step:
            chunk(sid, step["reset_chunk"], {"reset": True})
        if "thought" in step:
            thought(sid, step["thought"])
        if "tool_start" in step:
            info = step["tool_start"]
            kind = info.get("kind", "execute")
            raw_input = info.get("raw_input")
            if raw_input is None and kind == "execute":
                raw_input = {"CommandLine": info.get("command") or info["title"]}
            call_payload: dict = {
                "sessionUpdate": "tool_call",
                "toolCallId": info["id"],
                "status": info.get("status", "in_progress"),
                "title": info["title"],
                "kind": kind,
            }
            if info.get("name"):
                call_payload["name"] = info["name"]
            if raw_input is not None:
                call_payload["rawInput"] = raw_input
            update(sid, call_payload)
        if "tool_done" in step:
            info = step["tool_done"]
            out = info.get("output", "")
            content = [{"type": "content", "content": {"type": "text", "text": out}}] if out else []
            update(sid, {
                "sessionUpdate": "tool_call_update",
                "toolCallId": info["id"],
                "status": info.get("status", "completed"),
                "content": content,
            })
        if "sleep" in step:
            if cancel_ev.wait(float(step["sleep"])):
                say({"id": rid, "result": {"stopReason": "cancelled"}})
                return
        if "wait_file" in step:
            deadline = time.monotonic() + float(step.get("timeout", 5.0))
            target = step["wait_file"]
            while not os.path.exists(target) and time.monotonic() < deadline:
                if cancel_ev.wait(0.01):
                    say({"id": rid, "result": {"stopReason": "cancelled"}})
                    return
        if "ask_open" in step:
            info = step["ask_open"]
            tid = info.get("id", "open-ask-1")
            if info.get("emit_tool", True):
                update(sid, {
                    "sessionUpdate": "tool_call",
                    "toolCallId": tid,
                    "status": "pending",
                    "title": info["title"],
                    "kind": info.get("kind", "execute"),
                    "rawInput": info.get("args") or {},
                })
            say({
                "id": next_ask_id(),
                "method": "session/request_permission",
                "params": {
                    "sessionId": sid,
                    "toolCall": {
                        "toolCallId": tid,
                        "name": info.get("name", "run_command"),
                        "kind": info.get("kind", "execute"),
                        "title": info["title"],
                        "args": info.get("args") or {},
                        "rawInput": info.get("args") or {},
                    },
                    "options": [
                        {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
                    ],
                },
            })
        if "exit" in step:
            os._exit(int(step["exit"]))
        if "usage" in step:
            usage = step["usage"]
        if "stop_reason" in step:
            stop_reason = step["stop_reason"]
    say({"id": rid, "result": {"stopReason": stop_reason, "usage": usage}})


def scripted_sequence(rid, sid: str, blocks: list[dict], text: str, cancel_ev: threading.Event) -> bool:
    first = str((blocks[0] if blocks else {}).get("text") or "")
    is_recovery = first.lstrip().startswith("[Divan]")
    with lock:
        if first.startswith("SEQUENCE "):
            raw_seq = first[len("SEQUENCE "):]
            if not session_state.get("sequence") or session_state.get("sequence_key") != raw_seq:
                session_state["sequence"] = list(json.loads(raw_seq))
                session_state["sequence_key"] = raw_seq
            steps = session_state["sequence"].pop(0)
            if not session_state["sequence"]:
                session_state["sequence_key"] = None
        elif is_recovery and session_state.get("sequence"):
            steps = session_state["sequence"].pop(0)
            if not session_state["sequence"]:
                session_state["sequence_key"] = None
        else:
            session_state["sequence"] = []
            session_state["sequence_key"] = None
            return False
    _run_steps(rid, sid, steps, cancel_ev)
    return True


def scripted_steps(rid, sid: str, text: str, cancel_ev: threading.Event) -> bool:
    if not text.startswith("SCRIPT "):
        return False
    steps = json.loads(text[len("SCRIPT "):])
    _run_steps(rid, sid, steps, cancel_ev)
    return True


def prompt(rid, sid: str, blocks: list[dict], text: str, cancel_ev: threading.Event) -> None:
    try:
        if scripted_sequence(rid, sid, blocks, text, cancel_ev):
            return
        if scripted_steps(rid, sid, text, cancel_ev):
            return
        if scripted_abort_or_stall(rid, sid, text, cancel_ev):
            return
        _legacy_prompt(rid, sid, text)
    finally:
        with cv:
            cancels.pop(rid, None)


def _legacy_prompt(rid, sid: str, text: str) -> None:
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
            blocks = p.get("prompt") or []
            text = " ".join(
                b.get("text", "") for b in blocks
                if not str(b.get("text", "")).startswith("<style-reminder>")
            )
            cancel_ev = threading.Event()
            with cv:
                cancels[rid] = cancel_ev
            threading.Thread(target=prompt, args=(rid, p["sessionId"], blocks, text, cancel_ev), daemon=True).start()
        else:
            say({"id": rid, "error": {"code": -32601, "message": "unknown " + meth}})
    elif m.get("method") == "session/cancel":
        with cv:
            for ev in cancels.values():
                ev.set()
            cv.notify_all()
    elif "id" in m:
        with cv:
            answers[m["id"]] = m
            cv.notify_all()
