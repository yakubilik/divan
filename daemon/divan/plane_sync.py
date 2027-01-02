"""Plane's board, and the queue behind it.

Every Plane work item says who does it with one of two labels: the queue's
label (the queue's agents) or the person label. The labels are named in the
board's language, so the names are the board's data: `[plane] bot_label` and
`human_label` in config.toml, `bot` and `human` when they are not set
(`labels`). The panel will not save a new item without either
(`plane_gateway.LOCK_JS`); this is what the labels mean.

  - A queue item moved to In Progress is filed with the queue, exactly as
    dragging a coding card into In Progress on Divan's own board was: its title,
    its description as the goal, the product's first repository. The ticket's
    number goes on the item (`external_source = ustabasi`, `external_id = N`)
    and a comment says so. An item that already carries a number is not filed
    twice.
  - A person's item moved anywhere is left alone.
  - An item with neither label moved to In Progress goes back to Todo, with a
    comment saying why: nobody has said who does it.
  - A ticket the queue finishes moves its item to Done; one it cancels, to
    Cancelled; one that blocks or fails gets a comment, once per status.

Plane is polled rather than told: its webhooks will not call a private
address, and a daemon on a laptop has no other kind. Each pass asks each
mapped project for what changed since the last one, newest first, and stops
at the first item it has already seen.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
from pathlib import Path
from typing import Callable

import httpx

from . import lang

log = logging.getLogger("divan.plane.sync")

#: The queue's lines on a Plane item, in English. A pack
#: `<language>/daemon/plane.json` with the same keys words them in the daemon's
#: `language` (Config.language), as the rest of the board is.
SAID = {
    "unassigned": "Nobody has said who does this: pick the \u201c{bot}\u201d or the \u201c{human}\u201d label, "
                  "then move it to In Progress.",
    "no_repo": "This product has no repository to work in, so the queue could not start it.",
    "refused": "The queue did not take it: {why}",
    "queued": "Queued as ticket #{n}.",
    "done": "Ticket #{n} is done.",
    "cancelled": "Ticket #{n} was cancelled.",
    "blocked": "Ticket #{n} is blocked; see its page in Divan.",
    "failed": "Ticket #{n} failed; see its page in Divan.",
}

# The label names when config.toml's [plane] does not name them.
BOT = "bot"
HUMAN = "human"
SOURCE = "ustabasi"
EVERY_S = 20.0
KEY_SERVICE = "rac-secret-plane-api"


def _text(desc_html: str | None) -> str:
    """A work item's description, as the plain paragraphs a goal is."""
    s = re.sub(r"</(p|li|h\d|blockquote)>|<br\s*/?>", "\n", desc_html or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return "\n".join(line.strip() for line in s.splitlines() if line.strip())


def labels(plane: dict | None) -> tuple[str, str]:
    """The queue's label and the person label, as config.toml's [plane] names them."""
    plane = plane if isinstance(plane, dict) else {}
    bot = str(plane.get("bot_label") or "").strip() or BOT
    human = str(plane.get("human_label") or "").strip() or HUMAN
    return bot, human


def _folds(name: str) -> set[str]:
    """A label name as it may be compared: plain lower case, and lower case the
    Turkish way, where the dotted capital I (U+0130) lowers to `i` rather than
    `i` plus a combining dot, and the plain capital to a dotless i (U+0131)."""
    n = str(name).strip()
    return {n.lower(), n.replace("\u0130", "i").replace("I", "\u0131").lower()}


def who(names: list[str], bot: str = BOT, human: str = HUMAN) -> str | None:
    """Who does an item with these label names: "bot", "human" or None."""
    seen = set().union(*(_folds(n) for n in names)) if names else set()
    if seen & _folds(bot):
        return "bot"
    if seen & _folds(human):
        return "human"
    return None


def spec_for(item: dict, repo: str) -> dict:
    """The queue's `add` input for a work item (divan.ticket_spec's shape)."""
    from .divan import METHOD_CONSTRAINTS
    title = str(item.get("name") or "").strip()
    goal = _text(item.get("description_html")) or title
    return {"title": title, "repo": repo,
            "card": {"goal": goal, "done_criteria": [title], "verify_cmd": None,
                     "constraints": list(METHOD_CONSTRAINTS), "allowed": []}}


class PlaneSync:
    def __init__(self, cfg, repos_for: Callable[[str], list[str]],
                 is_allowed: Callable[[str], bool], state_path: Path,
                 key: Callable[[], str | None] | None = None,
                 add: Callable | None = None, status_of: Callable | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self.cfg = cfg
        self.repos_for = repos_for
        self.is_allowed = is_allowed
        self.state_path = state_path
        self._key = key or self._keychain
        from . import ustabasi as u
        self._add = add or u.add
        self._status_of = status_of or _queue_status
        self.state: dict = {}
        self._states: dict[str, dict[str, str]] = {}   # project id -> state name -> id
        self._state_ids: dict[str, set[str]] = {}      # project id -> state ids
        self._labels: dict[str, dict[str, str]] = {}   # project id -> label id -> name
        self._groups: dict[str, str] = {}               # state id -> group

    @property
    def labels(self) -> tuple[str, str]:
        return labels(self.cfg.plane)

    # ── what is kept between passes ───────────────────────────────────────
    def _load(self) -> dict:
        try:
            d = json.loads(self.state_path.read_text())
        except FileNotFoundError:
            d = {}
        # An unreadable checkpoint must not silently become a new baseline.
        if not isinstance(d, dict):
            raise ValueError("Invalid Plane checkpoint")
        for name in ("seen", "filed", "pending"):
            d.setdefault(name, {})
            if not isinstance(d[name], dict):
                raise ValueError(f"Invalid Plane checkpoint: {name}")
        return d

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        try:
            with tmp.open("w") as f:
                json.dump(self.state, f)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(self.state_path)
            if os.name != "nt":
                fd = os.open(self.state_path.parent, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except OSError:
            # Keep memory at the last durable step as well, so the next pass
            # cannot skip work after a failed checkpoint write.
            self.state = self._load()
            raise

    @staticmethod
    def _keychain() -> str | None:
        from . import secret_share
        return secret_share.read(KEY_SERVICE)

    # ── Plane ─────────────────────────────────────────────────────────────
    def _client(self, key: str | None) -> httpx.AsyncClient | None:
        base = str(self.cfg.plane.get("url") or "").rstrip("/")
        ws = str(self.cfg.plane.get("workspace") or "").strip("/")
        if not base or not ws or not key:
            return None
        from .plane_gateway import Via, via_of
        via = via_of(self.cfg.plane)
        return httpx.AsyncClient(base_url=f"{base}/api/v1/workspaces/{ws}/",
                                 headers={"X-API-Key": key}, timeout=20.0,
                                 transport=self._transport or (Via(via) if via else None))

    async def _states_of(self, c, pid: str) -> None:
        r = await c.get(f"projects/{pid}/states/"); r.raise_for_status()
        rows = r.json()["results"]
        for old_id in self._state_ids.get(pid, ()):
            self._groups.pop(old_id, None)
        self._state_ids[pid] = {s["id"] for s in rows}
        self._states[pid] = {s["name"]: s["id"] for s in rows}
        self._groups.update({s["id"]: s["group"] for s in rows})

    async def _meta(self, c, pid: str) -> None:
        await self._states_of(c, pid)
        r = await c.get(f"projects/{pid}/labels/"); r.raise_for_status()
        self._labels[pid] = {x["id"]: x["name"] for x in r.json()["results"]}

    async def _changed(self, c, pid: str, since: str | None = None) -> tuple[list[dict], str]:
        """Download a batch without advancing its processed watermark."""
        if since is None:
            since = self.state["seen"].get(pid)
        if since is None:  # the first pass only learns where "now" is
            r = await c.get(f"projects/{pid}/issues/", params={"per_page": 1, "order_by": "-updated_at"})
            r.raise_for_status()
            res = r.json()["results"]
            return [], res[0]["updated_at"] if res else ""
        out, cursor, cursors = [], None, set()
        while True:
            params = {"per_page": 50, "order_by": "-updated_at"}
            if cursor:
                params["cursor"] = cursor
            r = await c.get(f"projects/{pid}/issues/", params=params); r.raise_for_status()
            j = r.json()
            fresh = [i for i in j["results"] if i["updated_at"] > since]
            out += fresh
            if len(fresh) < len(j["results"]) or not j.get("next_page_results"):
                break
            cursor = j.get("next_cursor")
            if not cursor or cursor in cursors:
                raise ValueError("Plane repeated an issue page cursor")
            cursors.add(cursor)
        return out, out[0]["updated_at"] if out else since

    def _said(self, key: str, **values) -> str:
        """`SAID[key]` in the daemon's language, English where no pack has it."""
        code = str(getattr(self.cfg, "language", "") or "")
        pack = lang.load(code, "daemon/plane") if code and code.lower() != "en" else {}
        text = pack.get(key)
        try:
            return (text if isinstance(text, str) else SAID[key]).format(**values)
        except (KeyError, IndexError, ValueError):
            return SAID[key].format(**values)

    async def _comment(self, c, pid: str, iid: str, text: str) -> None:
        path = f"projects/{pid}/issues/{iid}/comments/"
        body = f"<p>{html.escape(text)}</p>"
        # A POST may have landed even when its response was lost. Read back
        # before retrying; the ticket number makes queue comments specific.
        cursor, cursors = None, set()
        while True:
            r = await c.get(path, params={"cursor": cursor} if cursor else {})
            r.raise_for_status()
            j = r.json()
            comments = j if isinstance(j, list) else j["results"]
            if any(comment.get("comment_html") == body for comment in comments):
                return
            if isinstance(j, list) or not j.get("next_page_results"):
                break
            cursor = j.get("next_cursor")
            if not cursor or cursor in cursors:
                raise ValueError("Plane repeated a comment page cursor")
            cursors.add(cursor)
        r = await c.post(path, json={"comment_html": body})
        r.raise_for_status()

    async def _patch(self, c, pid: str, iid: str, data: dict) -> None:
        r = await c.patch(f"projects/{pid}/issues/{iid}/", json=data)
        r.raise_for_status()

    # ── one pass ──────────────────────────────────────────────────────────
    async def run_once(self) -> dict:
        # Loading belongs to the sync loop: a damaged checkpoint pauses Plane
        # without preventing the rest of the daemon from starting.
        self.state = self._load()
        # The key is in the keychain, and reading it is a `security` run: in a
        # thread, so the event loop answers the phone's pings meanwhile.
        c = self._client(await asyncio.to_thread(self._key))
        if c is None:
            return {"skipped": "no plane or no key"}
        done = {"filed": 0, "returned": 0, "closed": 0}
        async with c:
            for slug, pid in (self.cfg.plane.get("projects") or {}).items():
                try:
                    await self._project(c, slug, str(pid), done)
                except (httpx.HTTPError, OSError, ValueError) as e:
                    log.warning("plane sync %s: %s", slug, e)
            await self._back(c, done)
        return done

    async def _project(self, c, slug: str, pid: str, done: dict) -> None:
        batch = self.state["pending"].get(pid)
        if batch is None:
            items, watermark = await self._changed(c, pid)
            if not items:
                if self.state["seen"].get(pid) != watermark:
                    self.state["seen"][pid] = watermark
                    self._save()
                return
            batch = {"items": items, "watermark": watermark}
            self.state["pending"][pid] = batch
            self._save()
        elif any(item.get("queue_retry") or item.get("http_retry") or item.get("item_retry")
                 for item in batch["items"]):
            # Retry one card without stopping intake for its project. Keep HTTP
            # progress (such as a completed return PATCH) when newer edits arrive.
            fresh, watermark = await self._changed(c, pid, batch["watermark"])
            if fresh:
                fresh_ids = {item["id"] for item in fresh}
                # Only a completed return PATCH still owes a comment for the
                # earlier version. Other retries must use the current owner/state.
                batch["items"] = [item for item in batch["items"]
                                  if item["id"] not in fresh_ids or item.get("returned")] + fresh
                batch["watermark"] = watermark
                self._save()
        if batch["items"]:
            await self._meta(c, pid)
        for _ in range(len(batch["items"])):
            item = batch["items"][0]
            try:
                complete = await self._item(c, slug, pid, item, done)
                if not complete:
                    item["queue_retry"] = True
            except httpx.HTTPError as error:
                # Missing items cannot be delivered; access, transport and server
                # failures remain durable retries, never successful operations.
                complete = (isinstance(error, httpx.HTTPStatusError)
                            and error.response.status_code in (404, 410))
                log.warning("plane item %s %s: %s", item["id"],
                            "removed" if complete else "retry", error)
                if not complete:
                    item["http_retry"] = True
            except Exception as error:
                # Local validation and malformed remote data are card failures,
                # too. Keep any completed side effects and admit newer edits.
                complete = False
                item["item_retry"] = True
                log.warning("plane item %s retry: %s", item["id"], error)
            batch["items"].pop(0)
            if not complete:
                batch["items"].append(item)
            self._save()
        if batch["items"]:
            return
        self.state["seen"][pid] = batch["watermark"]
        del self.state["pending"][pid]
        self._save()

    async def _item(self, c, slug: str, pid: str, it: dict, done: dict) -> bool:
        if it.get("filed") or self._groups.get(it.get("state")) != "started":
            return True
        names = [self._labels[pid].get(x, "") for x in it.get("labels") or []]
        kind = who(names, *self.labels)
        if kind == "human":
            return True
        if kind is None:
            if not it.get("returned"):
                target = self._states[pid].get("Todo")
                if not target:
                    raise ValueError("Plane project has no Todo state")
                await self._patch(c, pid, it["id"], {"state": target})
                it["returned"] = True
                self._save()
            bot, human = self.labels
            await self._comment(c, pid, it["id"], self._said("unassigned", bot=bot, human=human))
            done["returned"] += 1
            return True
        if it.get("external_source") == SOURCE and it.get("external_id") or it["id"] in self.state["filed"]:
            return True
        repos = self.repos_for(slug)
        if not repos or not self.is_allowed(repos[0]):
            await self._comment(c, pid, it["id"], self._said("no_repo"))
            return True
        try:
            spec = spec_for(it, repos[0])
            spec["idempotency_key"] = f"plane:{pid}:{it['id']}"
            n = await self._add(spec)
        except (ValueError, OSError) as e:
            try:
                await self._comment(c, pid, it["id"], self._said("refused", why=e))
            except httpx.HTTPError as error:
                if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (404, 410):
                    raise
                log.warning("Could not report queue rejection for %s: %s", it["id"], error)
            return False
        # The queue's idempotency key covers a crash before this write. After
        # it, this record is the outbox for linking and completion delivery.
        it["filed"] = True
        self.state["filed"][it["id"]] = {"project": pid, "ticket": n,
                                          "linked": False, "said": None}
        self._save()
        done["filed"] += 1
        return True

    async def _back(self, c, done: dict) -> None:
        """Deliver each ticket independently; a rejected write stays pending."""
        for iid in list(self.state["filed"]):
            try:
                await self._deliver(c, iid, done)
            except (httpx.HTTPError, OSError, ValueError) as e:
                log.warning("plane delivery %s: %s", iid, e)

    async def _deliver(self, c, iid: str, done: dict) -> None:
        f = self.state["filed"][iid]
        pid = f["project"]
        # Old checkpoints have no linked flag. Reasserting the same link is
        # safe and also repairs links rejected by older daemon versions.
        if not f.get("linked"):
            await self._patch(c, pid, iid,
                              {"external_source": SOURCE, "external_id": str(f["ticket"])})
            f["linked"] = True
            self._save()
        if not f.get("queued_comment"):
            await self._comment(c, pid, iid, self._said("queued", n=f["ticket"]))
            f["queued_comment"] = True
            if f.get("said") is None:
                f["said"] = "queued"
            self._save()
        status = self._status_of(int(f["ticket"]))
        if not status or status == f.get("said"):
            return
        target = {"done": "Done", "cancelled": "Cancelled"}.get(status)
        if target:
            if pid not in self._states:
                await self._meta(c, pid)
            if f.get("state_sent") != target:
                target_id = self._states[pid].get(target)
                if not target_id:
                    await self._states_of(c, pid)
                    target_id = self._states[pid].get(target)
                if not target_id:
                    raise ValueError(f"Plane project has no {target} state")
                try:
                    await self._patch(c, pid, iid, {"state": target_id})
                except httpx.HTTPStatusError as error:
                    if error.response.status_code != 400:
                        raise
                    await self._states_of(c, pid)
                    refreshed = self._states[pid].get(target)
                    if not refreshed or refreshed == target_id:
                        raise
                    await self._patch(c, pid, iid, {"state": refreshed})
                f["state_sent"] = target
                self._save()
            await self._comment(c, pid, iid, self._said(status, n=f["ticket"]))
            del self.state["filed"][iid]
            self._save()
            done["closed"] += 1
            return
        if status in ("blocked", "failed"):
            await self._comment(c, pid, iid, self._said(status, n=f["ticket"]))
        f["said"] = status
        self._save()

    async def loop(self) -> None:
        while True:
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 - one bad pass must not end the loop
                log.exception("plane sync pass failed")
            await asyncio.sleep(EVERY_S)


def _queue_status(ticket_id: int) -> str | None:
    from . import ustabasi as u
    if not u.available():
        return None
    with u._connect() as conn:
        row = conn.execute("SELECT status FROM tickets WHERE id=?", (int(ticket_id),)).fetchone()
    return row["status"] if row else None
