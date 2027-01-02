"""Agents defined on the computer, listed for the phone.

Each agent is a markdown file with a small YAML-ish header. Only the header is
read: the body is the agent's own prompt and is none of the app's business.
"""
from __future__ import annotations

import json
import os
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import agent_art
from .accounts import ACCOUNTS_DIR, DEFAULT_ID
from .config import CONFIG_DIR, machine_home
from .errors import Err
from .projectmarks import _data_uri

log = logging.getLogger("rac.agents")

# Where the CLI keeps them, in the order the CLI itself prefers: a project's own
# agents win over the ones shared across every project.
def _dirs(account_home: str | None, cwd: str | None) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    if cwd:
        out.append((Path(cwd) / ".claude" / "agents", "project"))
    out.append((Path(account_home) / "agents" if account_home else DEFAULT_AGENTS, "user"))
    out.append((machine_home("claude") / "agents", "user"))
    # Last, for every sign-in: the agents made on the panel. A person switches
    # sign-ins all the time, and an agent that vanished with each switch was a
    # chat that quietly stopped being its agent. Only those: an installed
    # agent (Hermes) needs its skills, which belong to one sign-in.
    out.append((PANEL_AGENTS, "user"))
    return out


# The built-in account has no home of its own, so what the app installs for it
# lives here rather than in the machine's folder.
DEFAULT_AGENTS = ACCOUNTS_DIR / DEFAULT_ID / "agents"
# The agents a person made on the panel (`write_own`): one folder for the
# computer, read by every sign-in after its own. Plain definitions only —
# a name, a look, a personality — never a bundle with skills, never a route.
PANEL_AGENTS = CONFIG_DIR / "panel-agents"
# An agent's skills for that account, kept as a plugin of this app's own. The
# tool would otherwise look for them in its settings folder, which for the
# built-in account is the person's own.
DEFAULT_PLUGIN = ACCOUNTS_DIR / DEFAULT_ID / "plugin"
PLUGIN_NAME = "divan"


def _app_installed(path: Path) -> bool:
    """Whether this app put the agent there.

    The machine's own agents folder holds real files too, and for the built-in
    account it used to be the folder listed — so "not a symlink" alone called
    every worker of every tool on the computer one of ours. Only a real file in
    an account folder of this app's own counts.
    """
    if path.is_symlink():
        return False
    try:
        if path.parent.resolve() == PANEL_AGENTS.resolve():
            return True
        return path.parent.parent.parent.resolve() == ACCOUNTS_DIR.resolve()
    except OSError:
        return False


HEADER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)
FIELD = re.compile(r"^([A-Za-z_]+)\s*:\s*(.*)$")

# A stable colour and glyph per agent, so a list of them is scannable without
# anyone having to draw an icon for each.
GLYPHS = ["🧪", "📐", "🗺️", "🐞", "🧭", "📊", "🧱", "🔍", "🧰", "✒️", "🛰️", "🧠"]
COLORS = ["#C2522D", "#4C8DD9", "#6FA96F", "#D8A657", "#9A6BD8", "#3FA9A0"]


def _header(text: str) -> dict[str, str]:
    m = HEADER.match(text)
    if not m:
        return {}
    out: dict[str, str] = {}
    for line in m.group(1).splitlines():
        fm = FIELD.match(line.strip())
        if fm:
            out[fm.group(1).lower()] = fm.group(2).strip().strip('"').strip("'")
    return out


# A picture an agent can wear instead of its glyph: `<name>.png` beside its
# file, else the one the app ships for an agent it installs. Square, 128 px,
# like a product's (`projectmarks`).
ICONS = Path(__file__).resolve().parent / "agent_icons"


def image(agent: dict) -> str | None:
    """The agent's picture as a data URI, or None to keep its glyph."""
    found = [Path(agent["path"]).with_suffix(".png")] if agent.get("path") else []
    for f in found + [ICONS / f"{agent['name']}.png"]:
        uri = _data_uri(f)
        if uri:
            return uri
    return None


HEX = re.compile(r"^#[0-9A-Fa-f]{3,8}$")


def _hex(v: str | None) -> str | None:
    """Only a real colour survives: the CLI also accepts names like "cyan",
    which mean nothing to the phone's palette."""
    v = (v or "").strip()
    return v if HEX.match(v) else None


def body(path: str) -> str:
    """The agent's own prompt, without its header."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")[:60000]
    except OSError:
        return ""
    m = HEADER.match(text)
    return (text[m.end():] if m else text).strip()


def find(agent_id: str, account_home: str | None = None, cwd: str | None = None) -> dict | None:
    found = listing(account_home, cwd)
    for a in found:
        if a["id"] == agent_id or a["name"] == agent_id:
            return a
    # An id names the scope it was found in ("account:hermes"). A chat moved to
    # another sign-in, which keeps the same agent in a different scope, still
    # means that agent: matched by the file it was read from.
    stem = agent_id.split(":", 1)[-1]
    for a in found:
        if a["id"].split(":", 1)[-1] == stem:
            return a
    return None


def _one(path: Path, scope: str) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:8000]
    except OSError:
        return None
    h = _header(text)
    name = h.get("name") or path.stem
    seed = sum(ord(c) for c in name)
    return {
        "installed": _app_installed(path),
        "id": f"{scope}:{path.stem}",
        "name": name,
        "label": h.get("label") or name.replace("-", " ").replace("_", " "),
        "description": (h.get("description") or "").strip()[:200],
        "about_id": stock_about(h.get("description")),
        "color": _hex(h.get("color")) or COLORS[seed % len(COLORS)],
        "glyph": h.get("glyph") or GLYPHS[seed % len(GLYPHS)],
        "model": h.get("model") or None,
        "route": h.get("route") or None,
        # Who it looks like on the roster: a look of `agent_art.catalogue()`,
        # `avatar-1`..`avatar-8`, `doctor`, `engineer` or one a pack added.
        "character": h.get("character") or None,
        "scope": scope,
        "path": str(path),
    }


def listing(account_home: str | None = None, cwd: str | None = None) -> list[dict]:
    """Every agent this computer can run, nearest definition first."""
    seen: set[str] = set()
    out: list[dict] = []
    for d, scope in _dirs(account_home, cwd):
        try:
            files = sorted(d.glob("*.md"))
        except OSError:
            continue
        for f in files:
            if f.stem in seen:
                continue
            a = _one(f, scope)
            if a:
                seen.add(f.stem)
                out.append(a)
    # Hermes as the computer's own account installed it, for a sign-in added
    # later that has none of its own. Its skills and memory are Hermes's
    # (hermes.py), not the sign-in's, so it needs nothing of that account; a
    # chat that changed sign-in otherwise lost Hermes for plain Claude. A stale
    # store-bundle copy left in ~/.claude/agents/hermes.md (direct or symlinked
    # from an added account, or hit first when cwd is $HOME) must not shadow it;
    # a person's own custom hermes.md there still wins.
    if (DEFAULT_AGENTS / "hermes.md").is_file():
        default_hermes = _one(DEFAULT_AGENTS / "hermes.md", "user")
        if default_hermes:
            if "hermes" not in seen:
                if account_home:
                    out.append(default_hermes)
            else:
                try:
                    machine_agents = (machine_home("claude") / "agents").resolve()
                except OSError:
                    machine_agents = None
                if machine_agents is not None:
                    for i, existing in enumerate(out):
                        p = Path(existing["path"])
                        if p.stem != "hermes":
                            continue
                        try:
                            target = p.resolve()
                            in_machine = target.parent == machine_agents
                        except OSError:
                            in_machine = False
                        if in_machine and _matches_store_template(target):
                            out[i] = default_hermes
                        break
    out.sort(key=lambda a: a["label"].lower())
    _mark_families(out)
    # The one agent that is always there: it is the way to get the others.
    b = builtin(account_home)
    b["installed"] = True
    return [{k: v for k, v in b.items() if k != "prompt"}] + out


def route(text: str, account_home: str | None = None, cwd: str | None = None) -> dict | None:
    """The agent a chat's first message is about, by the `route:` pattern in
    its header, or None. A pattern is a regular expression matched against the
    message in lower case; one that does not compile is skipped, not fatal.
    The first agent in the listing whose pattern matches wins."""
    # Turkish casing, so a Turkish pattern matches: the dotted capital I
    # (U+0130) lowers to a plain i and the plain capital to a dotless i (U+0131).
    low = str(text or "").replace("\u0130", "i").replace("I", "\u0131").lower()
    for a in listing(account_home, cwd):
        pat = a.get("route")
        if not pat:
            continue
        try:
            if re.search(pat, low):
                return a
        except re.error:
            log.warning("agent %s has a route that is not a pattern: %r", a["name"], pat)
    return None


FAMILY_MIN = 3


def _mark_families(items: list[dict]) -> None:
    """Agents that arrived together belong together.

    A tool that ships its own workers drops a dozen files in one go, all named
    with the same prefix. Those are one tool's insides, not a dozen things to
    talk to, so they are tagged as a family and the app shows them as one.
    """
    from collections import Counter
    heads = Counter(a["name"].split("-", 1)[0].lower() for a in items if "-" in a["name"])
    for a in items:
        head = a["name"].split("-", 1)[0].lower()
        a["family"] = head if heads.get(head, 0) >= FAMILY_MIN else None


# ── the store ─────────────────────────────────────────────────────────────
#
# One agent can be installed from outside: Hermes. The list is deliberately
# short — an agent definition is a prompt that runs with this computer's tools,
# so where one comes from is not a detail. Nothing is fetched from anywhere
# else, nothing is executed, and a file that does not parse as an agent is
# refused. Anything else you want, the built-in agent creator writes for you.

SOURCES: list[dict] = [
    {"include": ["skills/"], "branch": "master", "id": "hermes", "repo": "AlexAI-MCP/hermes-CCC",
     "label": "Hermes", "kind": "bundle", "glyph": "🪽", "color": "#7C6BD8",
     # Said as what it is. The pack is a third party's port of Hermes Agent's
     # skills, last changed in April 2026; it is not Hermes Agent. A computer
     # that has Hermes Agent itself runs the chat on that instead (`hermes.py`).
     "note": "A community skill pack ported from Hermes Agent; with Hermes Agent installed, its own skills and memory",
     "about": "One agent with many abilities: it reads the right skill for the job instead of improvising."},
]
_BY_ID = {s["id"]: s for s in SOURCES}


def stock_about(description: str | None) -> str | None:
    """Which description this app wrote itself, by id: a store agent's `about`
    (written into its file on install) or the creator's. The clients show those
    in the reader's language; one the owner changed is theirs, shown as written."""
    text = (description or "").strip()
    if text == CREATOR_ABOUT:
        return "creator"
    return next((s["id"] for s in SOURCES if s.get("about") == text), None) if text else None


_TREES: dict[str, tuple[float, list[str]]] = {}
_TREE_TTL = 24 * 3600.0
MAX_AGENT_BYTES = 200_000


def _get(url: str, timeout: int = 25, cap: int = MAX_AGENT_BYTES + 1,
         tries: int = 3) -> bytes:
    """One file, fetched with a little patience.

    A bundle is forty-odd files fetched one after another, and the caller of a
    failed fetch has no way to ask again later. A single blip used to cost a
    skill for good; a rate-limited minute cost thirty of them.
    """
    import urllib.request
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "divan",
    })
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(cap)
        except Exception:
            if attempt == tries:
                raise
            time.sleep(1.5 * attempt)
    raise AssertionError("unreachable")


CACHE_DIR = CONFIG_DIR / "agent-store"
SNAPSHOT = Path(__file__).with_name("agent-store-snapshot.json")
_SNAP: dict[str, list[str]] | None = None


def _snapshot() -> dict[str, list[str]]:
    """A file list taken when this version was built. GitHub allows sixty
    unauthenticated requests an hour, and a computer that has spent them — or
    has just been set up — must still be able to show the store."""
    global _SNAP
    if _SNAP is None:
        import json as _json
        try:
            _SNAP = _json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        except Exception:
            _SNAP = {}
    return _SNAP


def _tree(repo: str, branch: str = "main") -> list[str]:
    """The markdown files in a collection.

    GitHub allows sixty unauthenticated requests an hour, so this asks for one
    thing only — the file list — and keeps the answer on disk for a day. A
    restart must not spend the allowance again.
    """
    import json as _json
    import time as _time
    hit = _TREES.get(repo)
    if hit and _time.time() - hit[0] < _TREE_TTL:
        return hit[1]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / (re.sub(r"[^A-Za-z0-9]+", "-", repo) + ".json")
    if cache.exists() and _time.time() - cache.stat().st_mtime < _TREE_TTL:
        try:
            paths = _json.loads(cache.read_text(encoding="utf-8"))
            _TREES[repo] = (_time.time(), paths)
            return paths
        except Exception:
            pass
    try:
        data = _json.loads(_get(
            f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1", cap=12_000_000))
    except Exception as exc:
        if cache.exists():                      # a stale list beats no list
            return _json.loads(cache.read_text(encoding="utf-8"))
        shipped = _snapshot().get(repo)
        if shipped:                             # and a shipped list beats none
            return shipped
        if "403" in str(exc):
            raise Err("store_busy", "GitHub is rate-limiting this computer; try again later")
        raise
    paths = [f"{branch}/{x['path']}" for x in (data.get("tree") or [])
             if x.get("type") == "blob" and str(x.get("path", "")).endswith(".md")]
    cache.write_text(_json.dumps(paths), encoding="utf-8")
    _TREES[repo] = (_time.time(), paths)
    return paths


SKIP = {"readme", "contributing", "license", "changelog", "claude", "agents", "index",
        "readme_ja", "code_of_conduct", "security", "architecture"}


def store(source_id: str = "") -> list[dict]:
    """What can be installed, by collection. One request per collection, cached."""
    out: list[dict] = []
    for s in SOURCES:
        if source_id and s["id"] != source_id:
            continue
        try:
            paths = _tree(s["repo"], s.get("branch", "main"))
        except Exception as exc:
            out.append({**s, "error": str(exc)[:120], "items": []})
            continue
        items = []
        if s.get("kind") == "bundle":
            n = sum(1 for p in paths
                    if any(part in p.split("/", 1)[-1] for part in s.get("include", [])))
            out.append({**s, "items": [{
                "id": f"{s['id']}:*", "label": s["label"], "glyph": s.get("glyph", "🪽"),
                "color": s.get("color", "#7C6BD8"), "repo": s["repo"], "kind": "bundle",
                "skills": n, "about": s.get("about", ""),
            }]})
            continue
        for p in paths:
            stem = p.rsplit("/", 1)[-1][:-3]
            if stem.upper() == "SKILL":
                # the file is always called SKILL.md; the folder is the name
                parts = p.split("/")
                stem = parts[-2] if len(parts) > 1 else stem
            if stem.lower() in SKIP or stem.startswith("."):
                continue
            inside = p.split("/", 1)[1] if "/" in p else p     # drop the branch
            inc = s.get("include", ["/agents/"])
            if inc == [""]:
                if "/" in inside:                               # this one keeps them at the top level
                    continue
            else:
                if "/" not in inside or not any(part in inside for part in inc):
                    continue
            if inside.startswith((".github/", "docs/", "test", "scripts/")):
                continue
            seed = sum(ord(c) for c in stem)
            items.append({
                "id": f"{s['id']}:{p}",
                "label": stem.replace("-", " ").replace("_", " "),
                "glyph": GLYPHS[seed % len(GLYPHS)],
                "color": COLORS[seed % len(COLORS)],
                "repo": s["repo"],
            })
        items.sort(key=lambda x: x["label"])
        out.append({**s, "items": items})
    return out


BUNDLE_AGENT = """You are {NAME}, running inside this tool.

Your abilities are written down as skills, and the tool loads them for you.
Each one is a short guide to doing a particular thing — searching papers,
reviewing a pull request, driving Docker, and so on. When a request matches
one, read that skill and follow it rather than improvising; when none matches,
work it out yourself and say so plainly.

You are one agent with many abilities, not a menu. Do not list your skills at
someone unless they ask what you can do; just do the thing.

Skills available to you: {SKILLS}
"""

# This pack's agent introduced itself on every chat, which readers of a phone
# screen did not want, so this variant answers straight away like the default.
HERMES_AGENT = """You are {NAME}, running inside this tool.

Your abilities are written down as skills, and the tool loads them for you.
Each one is a short guide to doing a particular thing — searching papers,
reviewing a pull request, driving Docker, and so on. When a request matches
one, read that skill and follow it rather than improvising; when none matches,
work it out yourself and say so plainly.

Do not introduce yourself. No "hi, I'm {NAME}", no list of what you can do, no
naming the working folder. Every chat, including the first message, starts by
answering what was asked. Say who you are or list your skills only if someone
asks what you can do.

Skills available to you: {SKILLS}
"""

# Per-source prompt, by source id. Anything without one gets the default.
PROMPTS: dict[str, str] = {"hermes": HERMES_AGENT}

# A skill the agent should reach for by situation, not by name, gets one line
# saying when. Only for a skill actually on disk: the line must not send the
# agent looking for something it cannot read. The skill itself stays the place
# that knows its contents, so no catalog is pasted into the prompt.
SKILL_HINTS: dict[str, str] = {
    "shared-tool-pool": (
        "When a task might be done better with an outside tool (a product or demo "
        "video, the change impact of a refactor, a security audit, web charts or "
        "animation), or someone shares a link about a tool to keep, read the "
        "shared-tool-pool skill and look the task up there. It is not for every "
        "task, and nothing in it is installed just because it is listed."),
}


def _matches_store_template(path: Path) -> bool:
    stem = path.stem
    src = _BY_ID.get(stem)
    if not src or src.get("kind") != "bundle":
        return False
    text = body(str(path))
    for template in (PROMPTS.get(stem), BUNDLE_AGENT):
        if template:
            opening = template.split("Skills available to you:", 1)[0].replace("{NAME}", src["label"])
            # the hints paragraph, when there is one, is put right after this
            if text.startswith(opening.rstrip()):
                return True
    return False


def is_store_bundle(agent: dict | None) -> bool:
    """Whether an agent is a skill pack's definition as this app wrote it.

    "This app put a file there" (`_app_installed`) is not enough to tell: the
    agent creator writes into the same folder, and a person may have rewritten
    the file since. The definition is recognised by what `bundle_file` writes
    at its top, for the pack its file is named after. Anything else in that
    place is somebody's own agent and is treated as one.
    """
    if not agent or not agent.get("installed"):
        return False
    return _matches_store_template(Path(agent["path"]))


def bundle_file(src: dict, names: list[str],
                skills_root: Path | None = None) -> str:
    """The agent definition written for a skill pack, header and all.

    The list is what the agent can actually reach, not what this install
    happened to fetch: the account also carries a link to every skill the
    machine shares, and one added after the install belongs in the list too.
    Written from the install alone, the line went stale the day it was made.
    """
    listed = set(names)
    if skills_root and skills_root.is_dir():
        listed |= {d.name for d in skills_root.iterdir()
                   if d.is_dir() and (d / "SKILL.md").is_file()}
    # A skill that comes from a plugin is called by the plugin's name and its
    # own, and the list has to name it the way the tool does.
    by = f"{PLUGIN_NAME}:" if skills_root and skills_root == DEFAULT_PLUGIN / "skills" else ""
    hints = "".join(SKILL_HINTS[n] + "\n\n" for n in sorted(listed) if n in SKILL_HINTS)
    body = (PROMPTS.get(src["id"], BUNDLE_AGENT)
            .replace("{NAME}", src["label"])
            .replace("Skills available to you:", hints + "Skills available to you:")
            .replace("{SKILLS}", ", ".join(by + n for n in sorted(listed))))
    return (f"---\nname: {src['id']}\n"
            f"description: {src.get('about') or src['label']}\n"
            f"glyph: {src.get('glyph', '🪽')}\ncolor: {src.get('color', '#7C6BD8')}\n---\n\n") + body


def _own_skills_dir(account_home: str | None) -> Path:
    """The same treatment the agents folder gets: an account writes into its
    own place, never into the machine's shared skills."""
    if not account_home:
        # The tool finds skills in its own settings folder, and for the
        # built-in account that folder is the user's own. Writing forty-six
        # files into it turned every session on the machine into a wall of
        # them. So they go into a plugin folder here instead, which only a chat
        # that runs an agent is handed (`default_plugin`). This account used to
        # be refused outright, and a computer with no added account, which is
        # every computer on its first day, had no way to get the agent at all.
        manifest = DEFAULT_PLUGIN / ".claude-plugin" / "plugin.json"
        if not manifest.is_file():
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps({
                "name": PLUGIN_NAME, "version": "1.0.0",
                "description": "Skills of the agents this app installed"}) + "\n", encoding="utf-8")
        root = DEFAULT_PLUGIN / "skills"
        root.mkdir(parents=True, exist_ok=True)
        return root
    root = Path(account_home) / "skills"
    if root.is_symlink():
        shared = root.resolve()
        root.unlink()
        root.mkdir(parents=True, exist_ok=True)
        if shared.is_dir():
            for f in shared.iterdir():
                link = root / f.name
                if not link.exists():
                    try:
                        link.symlink_to(f, target_is_directory=f.is_dir())
                    except OSError:
                        pass
    root.mkdir(parents=True, exist_ok=True)
    return root


def default_plugin() -> str | None:
    """The built-in account's plugin folder, once it holds a skill. None before
    that: the tool is not handed a folder with nothing in it."""
    try:
        if (DEFAULT_PLUGIN / ".claude-plugin" / "plugin.json").is_file() and any(
                (d / "SKILL.md").is_file() for d in (DEFAULT_PLUGIN / "skills").iterdir()):
            return str(DEFAULT_PLUGIN)
    except OSError:
        pass
    return None


def install_bundle(src: dict, account_home: str | None) -> dict:
    """Install a whole agent: every skill it knows, and one definition that is
    the agent itself. Forty-six abilities are not forty-six agents."""
    # Ask for the folder before fetching the tree: where it cannot be made
    # there is no reason to walk a repo first.
    skills_root = _own_skills_dir(account_home)
    paths = [p for p in _tree(src["repo"], src.get("branch", "main"))
             if any(part in p.split("/", 1)[-1] for part in src.get("include", []))]
    names: list[str] = []
    missing: list[str] = []
    for p in paths:
        inside = p.split("/", 1)[1]
        name = inside.split("/")[1] if inside.count("/") >= 1 else Path(inside).stem
        raw = f"https://raw.githubusercontent.com/{src['repo']}/{p}"
        try:
            blob = _get(raw)
        except Exception:
            missing.append(name)
            continue
        if len(blob) > MAX_AGENT_BYTES:
            missing.append(name)
            continue
        d = skills_root / re.sub(r"[^A-Za-z0-9_-]", "-", name)[:60]
        if d.is_symlink():
            # Keep supporting files, but take an account-owned copy before
            # replacing a skill inherited from the machine's shared folder.
            with tempfile.TemporaryDirectory(dir=skills_root) as tmp:
                copy = Path(tmp) / "skill"
                shutil.copytree(d, copy)
                d.unlink()
                copy.rename(d)
        d.mkdir(parents=True, exist_ok=True)
        if (d / "SKILL.md").is_symlink():
            (d / "SKILL.md").unlink()
        (d / "SKILL.md").write_bytes(blob)
        names.append(name)
    if not names:
        raise Err("agent_fetch_failed", "could not download it")
    target = _own_agents_dir(account_home) / f"{src['id']}.md"
    if target.is_symlink():
        target.unlink()
    target.write_text(bundle_file(src, names, skills_root), encoding="utf-8")
    if missing:
        # Half an agent used to pass for a whole one. Nothing said which skills
        # had gone, and the one that carries the agent's character is as likely
        # to go as any other: Hermes arrived without hermes-persona once and
        # simply felt like no one in particular.
        log.warning("agent %s: %d of %d skills did not download: %s",
                    src["id"], len(missing), len(paths), ", ".join(sorted(missing)))
    return {"path": str(target), "name": src["id"], "source": src["repo"],
            "skills": len(names), "missing": sorted(missing)}


# ── what a new computer starts with ───────────────────────────────────────
#
# The app opens on a Hermes chat, and a computer on its first day had no
# Hermes: somebody had to know to go and install it. The daemon does it, once.

STARTERS = ("hermes",)


def install_starters() -> list[str]:
    """Install each starter on the computer's own account the first time this
    daemon runs. Returns the ones it installed.

    Once each: what was offered is written down, so a person who removed
    Hermes is not handed it back at every restart. A fetch that failed is not
    written down, and the next start tries again.
    """
    mark = DEFAULT_AGENTS.parent / "starters.json"
    try:
        done = set(json.loads(mark.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        done = set()
    got: list[str] = []
    for sid in STARTERS:
        if sid in done:
            continue
        if not (DEFAULT_AGENTS / f"{sid}.md").exists():
            try:
                install(sid, None)
            except Exception as exc:
                log.warning("starter agent %s not installed, will try again: %s", sid, exc)
                continue
            got.append(sid)
        done.add(sid)
    if done:
        try:
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(json.dumps(sorted(done)) + "\n", encoding="utf-8")
        except OSError as exc:
            log.warning("could not write down the starter agents: %s", exc)
    return got


def install(store_id: str, account_home: str | None) -> dict:
    """Fetch one agent definition and put it where the tool looks for agents."""
    src_id, _, path = store_id.partition(":")
    s = _BY_ID.get(src_id)
    if s and s.get("kind") == "bundle":
        return install_bundle(s, account_home)
    if not s or not path.endswith(".md") or ".." in path:
        raise Err("unknown_agent", "that agent is not in the list")
    raw = f"https://raw.githubusercontent.com/{s['repo']}/{path}"
    try:
        blob = _get(raw)
    except Exception as exc:
        raise Err("agent_fetch_failed", f"could not download it: {str(exc)[:80]}")
    if len(blob) > MAX_AGENT_BYTES:
        raise Err("agent_too_big", "that file is too large to be an agent")
    text = blob.decode("utf-8", "replace")
    h = _header(text)
    if not h.get("name") or not h.get("description"):
        raise Err("not_an_agent", "that file is not an agent definition")
    root = _own_agents_dir(account_home)
    stem = re.sub(r"[^A-Za-z0-9_-]", "-", h["name"])[:60] or "agent"
    target = root / f"{stem}.md"
    if target.is_symlink():
        target.unlink()
    target.write_text(text, encoding="utf-8")
    return {"path": str(target), "name": h["name"], "source": s["repo"]}


def _own_agents_dir(account_home: str | None) -> Path:
    """A folder this account may write into.

    An account starts with its `agents` entry pointing straight at the
    machine's shared folder, so installing would drop files into the user's own
    Claude Code setup. It is turned into a real folder holding a link per
    shared agent instead: the account still sees all of them, and what this app
    installs stays this app's to remove.

    The built-in account has no folder of its own, and the machine's is off
    limits for the same reason. The CLI never reads these files anyway — the
    daemon hands it the prompt.
    """
    if not account_home:
        DEFAULT_AGENTS.mkdir(parents=True, exist_ok=True)
        return DEFAULT_AGENTS
    root = Path(account_home) / "agents"
    if root.is_symlink():
        shared = root.resolve()
        root.unlink()
        root.mkdir(parents=True, exist_ok=True)
        if shared.is_dir():
            for f in shared.glob("*.md"):
                link = root / f.name
                if not link.exists():
                    try:
                        link.symlink_to(f)
                    except OSError:
                        pass
    root.mkdir(parents=True, exist_ok=True)
    return root


def _one_line(v) -> str:
    """A header value: one line by every rule `_header`'s `splitlines` knows
    (U+2028, U+0085, a form feed...), so nothing written into a label can
    start a header field of its own."""
    return " ".join(str(v or "").splitlines()).strip()


def _slug(name: str) -> str:
    import unicodedata
    s = str(name or "").replace("\u0131", "i").replace("\u0130", "I")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9-]+", "-", s.strip().lower()).strip("-")[:40]


def name_taken(stem: str) -> bool:
    """Whether any agents folder on this computer has `<stem>.md`."""
    folders = [PANEL_AGENTS, DEFAULT_AGENTS, machine_home("claude") / "agents"]
    try:
        folders += [d / "agents" for d in ACCOUNTS_DIR.iterdir() if d.is_dir()]
    except OSError:
        pass
    return any(os.path.lexists(f / f"{stem}.md") for f in folders)


def write_own(account_home: str | None, name: str, label: str, description: str,
              character: str | None, color: str | None, prompt: str) -> dict:
    """An agent a person made on the panel: a definition file in this
    account's own folder, the same shape the agent creator writes."""
    stem = _slug(name)
    if not stem:
        raise Err("bad_agent", "the agent needs a name in letters or digits")
    if character and not agent_art.has(character):
        raise Err("bad_agent", "unknown character")
    PANEL_AGENTS.mkdir(parents=True, exist_ok=True)
    target = PANEL_AGENTS / f"{stem}.md"
    # Not a name any folder of any sign-in already has, as a file or as a link
    # (a dangling one would be written through): a second "user:<stem>" would
    # take that agent's chats and routines over.
    if name_taken(stem):
        raise Err("agent_exists", "an agent with that name is already here")
    clean = _one_line
    head = [f"name: {stem}", f"label: {clean(label) or stem}",
            f"description: {clean(description)[:200] or clean(label) or stem}"]
    if character:
        head.append(f"character: {character}")
    if _hex(color):
        head.append(f"color: {color}")
    target.write_text("---\n" + "\n".join(head) + "\n---\n\n" + str(prompt or "").strip() + "\n",
                      encoding="utf-8")
    return _one(target, "user") or {}


PERSONA_LEAD = "You are {label}, one of the owner's resident agents in Divan."


def persona_of(path: str) -> str:
    """The personality a person wrote, without the line this app puts above it."""
    text = body(path)
    first, _, rest = text.partition("\n\n")
    return rest.strip() if first.startswith("You are ") and "resident agents in Divan" in first else text


def update_own(account_home: str | None, agent_id: str, label: str | None = None,
               description: str | None = None, character: str | None = None,
               color: str | None = None, persona: str | None = None) -> dict:
    """Change an agent a person made on the panel. Only a real file in this
    account's own folder: a shared or installed agent is somebody else's."""
    a = find(agent_id, account_home, None)
    if not a or not a.get("path"):
        raise Err("no_agent", "that agent is not on this computer")
    path = Path(a["path"])
    if path.is_symlink() or path.parent.resolve() != PANEL_AGENTS.resolve():
        raise Err("agent_not_yours", "that agent was not made on the panel, so it is not changed here")
    if character and not agent_art.has(character):
        raise Err("bad_agent", "unknown character")
    if is_store_bundle(a):
        raise Err("agent_not_yours", "an installed agent is not changed here")
    head = _header(path.read_text(encoding="utf-8", errors="replace")[:8000])
    clean = _one_line
    new_label = clean(label) if label is not None and clean(label) else head.get("label") or a["name"]
    lines = [f"name: {head.get('name') or a['name']}", f"label: {new_label}",
             f"description: {clean(description)[:200] if description is not None else head.get('description', '')}"]
    for key, val in (("character", character if character is not None else head.get("character")),
                     ("color", color if color is not None and _hex(color) else head.get("color")),
                     ("glyph", head.get("glyph")), ("model", head.get("model")), ("route", head.get("route"))):
        if val:
            lines.append(f"{key}: {val}")
    text = persona if persona is not None else persona_of(str(path))
    prompt = PERSONA_LEAD.format(label=new_label) + "\n\n" + (str(text).strip()
                                                              or "Help the owner with whatever they bring to you.")
    path.write_text("---\n" + "\n".join(lines) + "\n---\n\n" + prompt + "\n", encoding="utf-8")
    return _one(path, a["scope"]) or {}


def uninstall(name: str, account_home: str | None) -> bool:
    stem = re.sub(r"[^A-Za-z0-9_-]", "-", name)[:60]
    # The sign-in's own, else one made on the panel (which every sign-in lists).
    for root in (_own_agents_dir(account_home), PANEL_AGENTS):
        f = root / f"{stem}.md"
        if f.exists() and not f.is_symlink():
            f.unlink()
            return True
    return False


# ── the built-in agent that writes other agents ───────────────────────────

CREATOR_ID = "builtin:agent-creator"
CREATOR_ABOUT = "Asks what you want, then writes an agent for you."

CREATOR_BODY = """You build agents for this app, by talking to the person and then writing the
agent's definition file yourself.

An agent here is one markdown file. Its header gives the agent a name and a
description; everything after the header is the agent's own instructions, which
become that agent's whole personality and method when someone chats with it.

## How to work

Ask one question at a time, and keep each question short. Do not present a
form or a numbered list of everything you need. Start with the only question
that matters:

  What do you want this agent to do?

Then ask only what you still cannot infer, at most four more questions, one per
message. Useful ones, in rough order: who it is for and what a typical request
looks like; what it should never do; how it should sound; whether it needs to
read or write files, run commands, or search the web. If an answer already
tells you the rest, stop asking and say what you are about to build.

Before writing, say in two or three lines what the agent will be, and ask for a
yes. Do not write anything until you have it.

## Writing the file

Write to: {DIR}/<slug>.md

The slug is the name in lowercase with hyphens instead of spaces. Use the Write
tool. The file must start with exactly this header shape, and both fields are
required:

---
name: <slug>
description: <one sentence, under 200 characters, saying when to use this agent>
glyph: <a single emoji that suits it>
color: <a hex colour like #C2522D that suits it>
---

Then the agent's instructions. Write them as instructions to that agent, in the
second person, not as a description of it. Cover: what it is for, how it should
open a conversation, the steps it should follow, what it must refuse or avoid,
and the tone. Two hundred to six hundred words is usually right — long enough
to be a real character, short enough to stay sharp. Write them in the same
language the person has been speaking to you in.

Do not invent tools or commands the computer does not have. If the agent needs
a file to keep its notes in, say where and let it create that file on first use.

After writing, confirm in one line what you made and where, and tell them the
agent appears on the Agents screen and may need a pull to refresh.

## Bounds

Only ever write inside {DIR}. Never edit an agent you did not just create
unless asked to. If someone asks for an agent whose purpose is to deceive
people, impersonate a real person or organisation, or hide what it is doing,
say plainly that you will not build it and offer the nearest honest version.
"""


def builtin(account_home: str | None) -> dict:
    d = str(_own_agents_dir(account_home))
    return {
        "id": CREATOR_ID, "name": "agent-creator", "label": "Agent creator",
        "description": CREATOR_ABOUT, "about_id": "creator",
        "color": "#9A6BD8", "glyph": "✨", "model": None, "scope": "builtin",
        "path": "", "prompt": CREATOR_BODY.replace("{DIR}", d),
    }
