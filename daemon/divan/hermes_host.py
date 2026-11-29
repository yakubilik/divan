"""Hermes Agent's own skills and memory, served to a chat this daemon runs.

This file does not run in the daemon. It runs inside the Hermes Agent install
on this computer, under Hermes's interpreter, started through Hermes's own
launcher (`hermes.py` builds the command). It imports nothing from this
package, and it implements nothing of Hermes: every tool it offers is Hermes's
function, called with Hermes's schema, reading and writing Hermes's home
(`~/.hermes`). What it adds is the one thing Hermes does not ship: a way for a
loop that is not Hermes's — Claude Code, Codex — to reach those functions.

Hermes has a server like this for its Codex runtime
(`agent/transports/hermes_tools_mcp_server.py`). It leaves out `memory` and
`skill_manage`, because there the Hermes agent process is alive next to Codex
and does the writing. Here there is no Hermes agent process, so this one holds
what the agent would have held: a memory store read from disk for each call,
which is what Hermes itself does where no agent is running
(`tools.memory_tool.load_on_disk_store`).

    <hermes launcher> hermes_host.py serve     # MCP over stdio
    <hermes launcher> hermes_host.py prompt    # the system-prompt section, as JSON

`prompt` prints what Hermes would have put in its own system prompt for these
tools: its guidance, the memory and user-profile blocks, the skill index. It is
taken once when a session starts, as Hermes takes it: a write made during the
session shows in the next one.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

SERVER_NAME = "hermes"

#: The Hermes tools a chat is given. Each is the name of a Hermes tool; none is
#: defined here. Not here: everything the host loop already has (a shell, files,
#: the web), and what needs Hermes's session store (`session_search`).
TOOLS = ("skills_list", "skill_view", "skill_manage", "memory")

#: What the host loop can do, in Hermes's vocabulary, so the skill index lists
#: the skills that need a shell or the web and not the ones that need a tool
#: nobody here has.
HOST_TOOLSETS = {"skills", "memory", "terminal", "file", "web"}

#: `memory_tool`'s own parameters (`agent/inline_tool_executors.py`, `_memory`).
MEMORY_ARGS = ("action", "target", "content", "old_text", "new_text", "operations")

INSTRUCTIONS = (
    "Hermes Agent's skills and persistent memory on this computer. skills_list and "
    "skill_view read the skill library; skill_manage records or fixes a skill; memory "
    "keeps the few facts that hold for every session.")


def definitions() -> dict[str, dict[str, Any]]:
    """Hermes's own definition of each tool, as its model would be shown it."""
    from model_tools import get_tool_definitions

    found = {d["function"]["name"]: d["function"]
             for d in (get_tool_definitions(quiet_mode=True) or [])
             if isinstance(d, dict) and d.get("type") == "function"}
    return {name: found[name] for name in TOOLS if name in found}


def call(name: str, args: dict[str, Any]) -> str:
    """One tool call, answered by Hermes. Returns Hermes's JSON string."""
    if name not in TOOLS:
        return json.dumps({"success": False, "error": f"unknown tool {name!r}"})
    args = {k: v for k, v in (args or {}).items() if v is not None}
    if name == "memory":
        from tools.memory_tool import load_on_disk_store, memory_tool

        # A store per call: several chats write the same two files, and a store
        # kept for the life of this process would write back what it read an
        # hour ago over what another chat saved since.
        return memory_tool(**{k: args[k] for k in MEMORY_ARGS if k in args},
                           store=load_on_disk_store())
    from model_tools import handle_function_call

    return handle_function_call(name, args, session_id=os.environ.get("DIVAN_CHAT_ID") or None)


def failed(result: str) -> bool:
    """Whether Hermes's answer is a refusal: it says so in the JSON it returns."""
    try:
        data = json.loads(result)
    except ValueError:
        return False
    return isinstance(data, dict) and (data.get("success") is False or "error" in data
                                       and "success" not in data)


def prompt_section() -> dict[str, Any]:
    """What Hermes's system prompt says about these tools, in Hermes's order
    (`agent/system_prompt.py`): the guidance, the two memory blocks, the skill
    index. Each piece is built by the Hermes function that builds it there."""
    from agent import prompt_builder as pb
    from tools.memory_tool import load_on_disk_store

    names = set(definitions())
    guidance = []
    if "memory" in names:
        guidance.append(pb.build_memory_guidance(True, True,
                                                 skill_manage_available="skill_manage" in names))
    if "skill_manage" in names:
        guidance.append(pb.SKILLS_GUIDANCE)
    store = load_on_disk_store() if "memory" in names else None
    blocks = [store.format_for_system_prompt(kind) for kind in ("memory", "user")] if store else []
    skills = ""
    if names & {"skills_list", "skill_view", "skill_manage"}:
        skills = pb.build_skills_system_prompt(available_tools=names,
                                               available_toolsets=HOST_TOOLSETS)
    return {"tools": sorted(names), "guidance": " ".join(g for g in guidance if g),
            "memory": [b for b in blocks if b], "skills": skills or ""}


async def serve() -> None:
    import mcp.types as types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    defs = definitions()

    async def list_tools(ctx, params) -> types.ListToolsResult:
        # The schema is handed over as Hermes wrote it. Deriving it from a
        # Python signature, as a decorator would, keeps the top-level names and
        # drops what is inside them: `memory`'s list of operations arrives as
        # "an array" and the model has to guess the rest.
        return types.ListToolsResult(tools=[
            types.Tool(name=name, description=spec.get("description") or name,
                       input_schema=spec.get("parameters") or {"type": "object", "properties": {}})
            for name, spec in defs.items()])

    async def call_tool(ctx, params) -> types.CallToolResult:
        import anyio

        try:
            result = await anyio.to_thread.run_sync(call, params.name, dict(params.arguments or {}))
        except Exception as exc:  # Hermes raised: said to the model, the server stays up
            result = json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}"})
        return types.CallToolResult(content=[types.TextContent(type="text", text=result)],
                                    is_error=failed(result))

    server = Server(SERVER_NAME, instructions=INSTRUCTIONS,
                    on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main(argv: list[str]) -> int:
    # Hermes's own stdio server sets these two before it imports anything:
    # stdout is the protocol, so banners stay off it, and what leaves is redacted.
    os.environ.setdefault("HERMES_QUIET", "1")
    os.environ.setdefault("HERMES_REDACT_SECRETS", "true")
    command = argv[0] if argv else ""
    if command == "prompt":
        # Anything Hermes prints while it imports must not be read as the answer.
        out, sys.stdout = sys.stdout, sys.stderr
        try:
            section = prompt_section()
        finally:
            sys.stdout = out
        print(json.dumps(section))
        return 0
    if command == "serve":
        import anyio

        anyio.run(serve)
        return 0
    sys.stderr.write("usage: hermes_host.py serve | prompt\n")
    return 2


if __name__ == "__main__":
    # Started as `python -c <Hermes's bootstrap> <this file> <command>`.
    sys.exit(main(sys.argv[2:] if sys.argv[1:2] == [__file__] else sys.argv[1:]))
