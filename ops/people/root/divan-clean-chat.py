"""Run as the person whose home is over its limit: their own agent frees
space, out of sight, and comes forward only if it has something to ask.

    divan-clean-chat.py [--detach] GB LIMIT < messages.json

The chat is a job's chat (background, archived) while the agent looks. When
its turn ends, the last thing it said is read: a question for the person puts
the chat back in their list and sends their phone a notification; anything
else leaves it where nobody has to see it. If the turn is still open when the
watch limit runs out, the chat is unarchived and notified so a later question
is never left hidden. With --detach, watching continues in a session of its
own after the chat has been opened.

Installed root-owned and started by divan-person, which hands it the
root-owned copy of the site pack's messages (/etc/divan-people/messages.json,
section "clean") on stdin: the words sent to a person's agent are those and no
others, in the site's language. English when a word is missing.
"""
import asyncio
import json
import os
import sqlite3
import stat
import sys
import time

from divan.config import CONFIG_DIR, Config
from divan.__main__ import _protocol
from divan.push import send_push

WAIT_S = 6 * 3600
POLL_S = 5
DEMO = os.environ.get("DIVAN_CLEAN_DEMO") == "1"

WORDS = {
    "title": "Disk clean-up",
    "question": "Disk clean-up is needed; may I delete these files?",
    "asked_marker": "may i delete",
    "push_body": "Your approval is needed to free space.",
    "prompt": ("Disk clean-up is needed: this user's folder is at {gb} GB, the limit is {limit} GB. "
               "At {stop_gb} GB this Divan will be stopped. Find what takes the most space, delete what "
               "is plainly rubbish, and for anything else begin your message with exactly: \"{question}\" "
               "and list each with its path, size and what it is. Delete nothing else before the answer."),
    "demo_prompt": ("This is an example, not a real clean-up. Run no command. Only write: \"{question}\" "
                    "and below it one line: \"~/example-file.zip, 3 GB, an old download\"."),
}


def words() -> dict:
    """The "clean" section of the messages on stdin, over the English words."""
    out = dict(WORDS)
    try:
        got = json.loads(sys.stdin.read(1 << 20) or "{}").get("clean", {})
    except (ValueError, AttributeError, OSError):
        got = {}
    if isinstance(got, dict):
        out.update({k: v for k, v in got.items() if k in WORDS and isinstance(v, str) and v})
    return out


def fill(text: str, **values) -> str:
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def prompt(w: dict, gb: str, limit: str) -> str:
    if DEMO:
        return fill(w["demo_prompt"], question=w["question"])
    return fill(w["prompt"], gb=gb, limit=limit, stop_gb=int(limit) * 12 // 10, question=w["question"])


def state(chat_id: str) -> tuple:
    """The chat's status and the last thing its agent said, read from the
    person's own database."""
    db = sqlite3.connect(f"file:{CONFIG_DIR / 'db.sqlite'}?mode=ro", uri=True, timeout=5)
    try:
        row = db.execute("select status from chats where id=?", (chat_id,)).fetchone()
        last = db.execute("select payload from events where chat_id=? and type='message.assistant' "
                          "order by seq desc limit 1", (chat_id,)).fetchone()
        done = db.execute("select count(*) from events where chat_id=? and type in ('turn.done','turn.error')",
                          (chat_id,)).fetchone()[0]
    finally:
        db.close()
    text = ""
    if last:
        try:
            data = json.loads(last[0])
            text = data.get("text") or ""
        except (ValueError, AttributeError):
            pass
    return ("ended" if done else (row[0] if row else "gone")), text


async def open_chat(w: dict, gb: str, limit: str) -> str:
    cfg = Config.load()
    spec = {"cwd": cfg.allowed_roots[0], "title": w["title"], "background": True}
    if DEMO:
        spec["model"] = "haiku"
    chat = await _protocol(cfg, "chat.create", spec)
    cid = chat["id"]
    await _protocol(cfg, "chat.send", {"chat_id": cid, "text": prompt(w, gb, limit)})
    await _protocol(cfg, "chat.update", {"chat_id": cid, "archived": 1})
    return cid


async def watch(cid: str, w: dict) -> None:
    deadline = time.monotonic() + WAIT_S
    status, said = "running", ""
    while time.monotonic() < deadline:
        await asyncio.sleep(POLL_S)
        status, said = state(cid)
        if status in ("ended", "gone"):
            break
    else:
        status, said = state(cid)
    if status == "gone":
        print(f"chat {cid}: gone, nothing to ask", flush=True)
        return
    if status == "ended" and w["asked_marker"].casefold() not in said.casefold():
        print(f"chat {cid}: ended, nothing to ask", flush=True)
        return
    # Either it ended with a question, or the watch limit ran out while the
    # turn is still open: put the chat in front of the person and notify their
    # phone so a question is never left hidden.
    cfg = Config.load()
    await _protocol(cfg, "chat.update", {"chat_id": cid, "archived": 0})
    cfg = Config.load()
    for d in cfg.devices.values():
        if d.push_token:
            await send_push([d.push_token], w["title"], w["push_body"], {
                "chat_id": cid, "kind": "done", "device_id": d.id, "host_name": cfg.host_name})
    outcome = "asked the person" if status == "ended" else f"still {status}, shown to the person"
    print(f"chat {cid}: {outcome}", flush=True)


def _detach() -> bool:
    """Continue in a session of our own so launchd ending the caller's job
    group does not cut off a multi-hour turn watch."""
    if os.fork() > 0:
        return False
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDWR)
    try:
        os.dup2(devnull, 0)
        for fd in (1, 2):
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    os.dup2(devnull, fd)
            except OSError:
                pass
    finally:
        if devnull > 2:
            os.close(devnull)
    return True


async def main(argv=None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--detach"]:
        args = args[1:]
    gb, limit = args[0], args[1]
    w = words()
    cid = await open_chat(w, gb, limit)
    await watch(cid, w)


def cli(argv=None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    detach = False
    if args[:1] == ["--detach"]:
        detach = True
        args = args[1:]
    gb, limit = args[0], args[1]
    w = words()
    cid = asyncio.run(open_chat(w, gb, limit))
    if detach and not _detach():
        return
    asyncio.run(watch(cid, w))


if __name__ == "__main__":
    cli()
