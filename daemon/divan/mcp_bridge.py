"""A read-only MCP server over this daemon's chats and the ustabasi queue.

It lets an outside assistant — ChatGPT's dot, reached over OpenAI's Secure MCP
Tunnel — ask what is going on here: which chats exist, what a chat said, what a
chat or a ticket finished with. Nothing in it starts, stops or answers anything;
giving work is a later, separate tool behind the daemon's own approval.

It is its own process, not part of the daemon. It speaks MCP over stdio, so the
tunnel client starts it as a child and no port is opened: the only way in is
the tunnel, and the tunnel is gated by OpenAI's runtime key on this machine.

    python -m divan.mcp_bridge            # stdio, what tunnel-client runs
    python -m divan.mcp_bridge --http --public-url https://mcp.example.dev
                                          # loopback HTTP behind cloudflared, with
                                          # OAuth (mcp_auth.py): one password

It reads the daemon's SQLite database read-only and the queue through
`ustabasi.snapshot`, the same read the wall uses. Every text that leaves goes
through `secrets.mask` first, so a key pasted into a chat leaves as its
placeholder. Long texts are cut; the cut is said, not hidden.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import secrets, ustabasi, widgets
from .config import resolve_home

#: One message is cut at this many characters, a chat preview much shorter.
MAX_MESSAGE = 4000
MAX_PREVIEW = 300
MAX_LIST = 50
MAX_MESSAGES = 30

INSTRUCTIONS = """\
Divan is the user's own computer running coding agents (Claude Code, Codex), one
per chat, plus a ticket queue called ustabasi for longer autonomous work.
These tools only read. Use list_chats to find a chat (search by words in its
title or task), chat_result for what a chat finished with, read_chat for the
conversation itself, and list_tickets / ticket for the queue. Chat ids may be
given by their first few characters. Chats are mostly in Turkish."""


class Refused(ToolError):
    """A wrong id or a missing database: told to the caller in words, not a crash."""


def db_path() -> Path:
    return resolve_home() / "db.sqlite"


def _connect() -> sqlite3.Connection:
    path = db_path()
    if not path.exists():
        raise Refused(f"no Divan database at {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _when(ts) -> str | None:
    if not ts:
        return None
    return dt.datetime.fromtimestamp(float(ts)).astimezone().isoformat(timespec="seconds")


def _cut(text: str | None, n: int) -> str:
    text = secrets.mask(text or "")
    if len(text) <= n:
        return text
    return text[:n] + f" … [cut, {len(text) - n} more characters]"


def _cut_head(text: str | None, n: int) -> str:
    text = secrets.mask(text or "")
    if len(text) <= n:
        return text
    return f"[cut, {len(text) - n} earlier characters] … " + text[-n:]


def _sanitize(value, limit: int | None = None):
    """Keep queue objects structured while masking every string at the boundary."""
    if isinstance(value, str):
        return _cut(value, limit) if limit is not None else secrets.mask(value)
    if isinstance(value, dict):
        return {secrets.mask(k): _sanitize(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize(v, limit) for v in value]
    return value


def _masked_read(fn):
    @wraps(fn)
    def read(*args, **kwargs):
        try:
            return _sanitize(fn(*args, **kwargs))
        except Refused as exc:
            raise Refused(secrets.mask(str(exc))) from None
    return read


def _chat_row(conn: sqlite3.Connection, chat_id: str) -> sqlite3.Row:
    chat_id = (chat_id or "").strip()
    if len(chat_id) < 4:
        raise Refused("give at least the first 4 characters of the chat id")
    rows = conn.execute(
        "SELECT c.*, p.name AS project_name FROM chats c "
        "LEFT JOIN projects p ON p.id = c.project_id WHERE c.id LIKE ? || '%' LIMIT 2",
        (chat_id,)).fetchall()
    if not rows:
        raise Refused(f"no chat with id {chat_id}")
    if len(rows) > 1:
        raise Refused(f"more than one chat starts with {chat_id}; give more characters")
    return rows[0]


def _summary(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "title": secrets.mask(r["title"] or ""),
        "project": r["project_name"],
        "agent": r["provider"],
        "running": r["status"] in ("running", "awaiting_approval"),
        "awaiting_approval": r["status"] == "awaiting_approval",
        "archived": bool(r["archived"]),
        "folder": r["cwd"],
        "task": _cut(r["task"], MAX_PREVIEW) or None,
        "done": _cut(r["done"], MAX_PREVIEW) or None,
        "last_preview": _cut(r["last_preview"], MAX_PREVIEW) or None,
        "created": _when(r["created_at"]),
        "updated": _when(r["updated_at"]),
    }


#: A widget call the server drew (`widgets.py`): one it refused was never a
#: card, and the agent was told to try again. One `?`: the call's name prefix.
_CARD = ("type = 'tool.use' AND payload LIKE ? AND NOT EXISTS (SELECT 1 FROM events r "
         "WHERE r.chat_id = events.chat_id AND r.type = 'tool.result' "
         "AND json_extract(r.payload, '$.id') = json_extract(events.payload, '$.id') "
         "AND json_extract(r.payload, '$.is_error'))")


def _text(payload: str) -> str:
    """A message's text; a widget call's card, as text (`widgets.as_text`)."""
    try:
        data = json.loads(payload)
        tool = data.get("tool")
        if isinstance(tool, str) and tool.startswith(f"mcp__{widgets.SERVER}__"):
            return widgets.as_text(tool.rsplit("__", 1)[-1], data.get("input"))
        return data.get("text") or ""
    except (ValueError, AttributeError):
        return ""


# --- the tools, as plain functions so a test can call them without MCP -------

@_masked_read
def list_chats(query: str = "", limit: int = 15, running_only: bool = False,
               include_archived: bool = True) -> dict:
    limit = max(1, min(int(limit), MAX_LIST))
    where, args = [], []
    for word in (query or "").split():
        where.append("(c.title LIKE ? OR c.task LIKE ? OR c.done LIKE ? OR p.name LIKE ?)")
        args += [f"%{word}%"] * 4
    if running_only:
        where.append("c.status IN ('running', 'awaiting_approval')")
    if not include_archived:
        where.append("c.archived = 0")
    sql = ("SELECT c.*, p.name AS project_name FROM chats c "
           "LEFT JOIN projects p ON p.id = c.project_id "
           + ("WHERE " + " AND ".join(where) + " " if where else "")
           + "ORDER BY c.updated_at DESC LIMIT ?")
    with _connect() as conn:
        rows = conn.execute(sql, (*args, limit)).fetchall()
    return {"chats": [_summary(r) for r in rows], "count": len(rows)}


@_masked_read
def read_chat(chat_id: str, last: int = 10) -> dict:
    last = max(1, min(int(last), MAX_MESSAGES))
    with _connect() as conn:
        r = _chat_row(conn, chat_id)
        events = conn.execute(
            "SELECT type, payload, ts FROM events WHERE chat_id = ? "
            "AND (type IN ('message.user', 'message.assistant') OR " + _CARD + ") "
            "ORDER BY seq DESC LIMIT ?",
            (r["id"], f'%"mcp__{widgets.SERVER}__%', last)).fetchall()
    messages = [{
        "from": "user" if e["type"] == "message.user" else "agent",
        "at": _when(e["ts"]),
        "text": _cut(_text(e["payload"]), MAX_MESSAGE),
    } for e in reversed(events)]
    return {"chat": _summary(r), "messages": messages}


@_masked_read
def chat_result(chat_id: str) -> dict:
    """What the newest turn ended with: every agent message after the last user one."""
    with _connect() as conn:
        r = _chat_row(conn, chat_id)
        asked = conn.execute(
            "SELECT seq, payload, ts FROM events WHERE chat_id = ? AND type = 'message.user' "
            "ORDER BY seq DESC LIMIT 1", (r["id"],)).fetchone()
        since = asked["seq"] if asked else 0
        answers = conn.execute(
            "SELECT payload, ts FROM events WHERE chat_id = ? AND (type = 'message.assistant' "
            "OR " + _CARD + ") AND seq > ? ORDER BY seq",
            (r["id"], f'%"mcp__{widgets.SERVER}__%', since)).fetchall()
        ended = conn.execute(
            "SELECT type, payload, ts FROM events WHERE chat_id = ? AND type IN ('turn.done', 'turn.error') "
            "AND seq > ? ORDER BY seq DESC LIMIT 1", (r["id"], since)).fetchone()
    answer = "\n\n".join(t for t in (_text(a["payload"]) for a in answers) if t)
    stop_reason = ""
    if ended is not None and ended["type"] == "turn.done":
        try:
            stop_reason = str((json.loads(ended["payload"]) or {}).get("stop_reason") or "")
        except (ValueError, AttributeError):
            stop_reason = ""
    if r["status"] == "awaiting_approval":
        state = "waiting for the user's approval"
    elif r["status"] == "running":
        state = "still working"
    elif ended is None:
        state = "no finished answer since the last message"
    elif ended["type"] == "turn.error":
        state = "failed"
    elif stop_reason == "interrupted":
        state = "stopped"
    else:
        state = "finished"
    return {
        "chat": _summary(r),
        "state": state,
        "asked": _cut(_text(asked["payload"]), MAX_PREVIEW) if asked else None,
        "asked_at": _when(asked["ts"]) if asked else None,
        "answer": _cut_head(answer, MAX_MESSAGE * 2) or None,
        "answered_at": _when(ended["ts"]) if ended else None,
    }


def _ticket_brief(t: dict) -> dict:
    last = t.get("last_event") or {}
    return {
        "id": t["id"],
        "title": secrets.mask(t.get("title") or ""),
        "status": t.get("status"),
        "stage": t.get("stage"),
        "round": t.get("round"),
        "project": t.get("project"),
        "updated": _when(t.get("updated_at")),
        "finished": _when(t.get("finished_at")),
        "waiting_for_answer": _cut(t.get("ask") or t.get("escalation"), MAX_PREVIEW) or None,
        "last_event": _cut(last.get("msg"), MAX_PREVIEW) or None,
    }


@_masked_read
def list_tickets(status: str = "", limit: int = 20) -> dict:
    limit = max(1, min(int(limit), MAX_LIST))
    snap = ustabasi.snapshot(git=False)
    if not snap.get("available"):
        return {"available": False, "tickets": []}
    tickets = snap["tickets"]
    if status:
        tickets = [t for t in tickets if (t.get("status") or "") == status.strip().lower()]
    tickets = sorted(tickets, key=lambda t: t.get("updated_at") or 0, reverse=True)[:limit]
    return {"available": True, "tickets": [_ticket_brief(t) for t in tickets]}


@_masked_read
def ticket(ticket_id: int) -> dict:
    snap = ustabasi.snapshot(git=False)
    for t in snap.get("tickets", []):
        if t["id"] == int(ticket_id):
            out = _ticket_brief(t)
            out.update({
                "goal": _cut(t.get("goal"), MAX_MESSAGE),
                "summary": _cut(t.get("summary"), MAX_MESSAGE) or None,
                "verdict": _sanitize(t.get("verdict"), MAX_MESSAGE) or None,
                "branch": t.get("branch"),
                "steps": t.get("steps") or [],
            })
            return out
    raise Refused(f"no ticket #{ticket_id}")


def build(public_url: str | None = None, provider=None) -> MCPServer:
    kw = {}
    if public_url:
        from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
        from . import mcp_auth
        provider = provider or mcp_auth.Provider(public_url)
        kw = {"auth_server_provider": provider, "auth": AuthSettings(
            issuer_url=public_url, resource_server_url=f"{public_url.rstrip('/')}/mcp",
            validate_token_resource=False, required_scopes=[mcp_auth.SCOPE],
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[mcp_auth.SCOPE], default_scopes=[mcp_auth.SCOPE]),
            revocation_options=RevocationOptions(enabled=True))}
    server = MCPServer(name="divan", title="Divan", instructions=INSTRUCTIONS, version="0.1", **kw)
    if public_url:
        server.custom_route("/login", methods=["GET", "POST"], include_in_schema=False)(provider.login_page)
        base_http_app = server.streamable_http_app

        def streamable_http_app(*args, **kwargs):
            app = base_http_app(*args, **kwargs)
            for route in app.routes:
                if getattr(route, "path", None) == "/authorize":
                    route.app = provider.wrap_authorize(route.app)
            return app

        server.streamable_http_app = streamable_http_app
    ro = {"annotations": {"readOnlyHint": True}} if _accepts_annotations(server) else {}

    @server.tool(description="List the chats on this computer, newest first. "
                 "`query` matches words in the title, task, result or project.", **ro)
    def divan_list_chats(query: str = "", limit: int = 15, running_only: bool = False,
                         include_archived: bool = True) -> dict:
        return list_chats(query, limit, running_only, include_archived)

    @server.tool(description="The last messages of one chat, oldest first.", **ro)
    def divan_read_chat(chat_id: str, last: int = 10) -> dict:
        return read_chat(chat_id, last)

    @server.tool(description="What a chat's newest turn ended with: still working, "
                 "waiting for the user's approval, stopped, finished or failed, and the agent's answer.", **ro)
    def divan_chat_result(chat_id: str) -> dict:
        return chat_result(chat_id)

    @server.tool(description="Tickets in the ustabasi queue, newest first. `status` "
                 "filters, e.g. queued, running, blocked, done, failed.", **ro)
    def divan_list_tickets(status: str = "", limit: int = 20) -> dict:
        return list_tickets(status, limit)

    @server.tool(description="One ustabasi ticket in detail: goal, steps, summary, verdict.", **ro)
    def divan_ticket(ticket_id: int) -> dict:
        return ticket(ticket_id)

    return server


def _accepts_annotations(server: MCPServer) -> bool:
    import inspect
    return "annotations" in inspect.signature(server.tool).parameters


def main() -> None:
    import argparse
    import asyncio
    ap = argparse.ArgumentParser(prog="python -m divan.mcp_bridge")
    ap.add_argument("--http", action="store_true", help="serve HTTP on loopback instead of stdio")
    ap.add_argument("--port", type=int, default=8798)
    ap.add_argument("--public-url", help="the https address cloudflared serves this on; turns OAuth on")
    a = ap.parse_args()
    if not a.http:
        build().run()
        return
    if not a.public_url:
        ap.error("--http needs --public-url: this is never served without OAuth")
    from mcp.server.transport_security import TransportSecuritySettings
    host = urlparse(a.public_url).hostname
    server = build(a.public_url)
    asyncio.run(server.run_streamable_http_async(
        host="127.0.0.1", port=a.port, stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[host, f"127.0.0.1:{a.port}"],
            allowed_origins=[f"https://{host}", "https://chatgpt.com", "https://chat.openai.com"])))


if __name__ == "__main__":
    main()
