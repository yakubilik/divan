"""A meeting's summary and its decisions, each as a PDF of its own (meeting.py).

Drawn with ReportLab in Geist, the panel's own type (`fonts/`, SIL Open Font
License 1.1), which has every letter Turkish needs. The text is the Markdown
the summary model writes: paragraphs, bold, bulleted and numbered lists, and a
heading as `#` or as a line in bold.

The fixed words (the document's name, "Date", "Participants") are English here
and come from the language pack `daemon/meeting` for another language.
"""
from __future__ import annotations

import re
import threading
import time
from io import BytesIO
from pathlib import Path

from . import lang

FONTS = Path(__file__).parent / "fonts"
KINDS = ("summary", "decisions")

WORDS = {
    "summary": "Meeting summary",
    "decisions": "Decisions",
    "date": "Date",
    "length": "Length",
    "participants": "Participants",
    "shared_by": "Shared by",
    "no_decisions": "No decisions were taken in this meeting.",
    "minutes": "{n} min",
    "date_format": "%Y-%m-%d %H:%M",
    "shared_note": "{name} shared this meeting with you.",
}

_lock = threading.Lock()
_ready = False


def words(code: str) -> dict:
    """The fixed words in language `code`, English for any the pack lacks."""
    pack = lang.load(code, "daemon/meeting") if code and code.lower() != "en" else {}
    return {k: v if isinstance(v := pack.get(k), str) and v.strip() else d for k, d in WORDS.items()}


def file_name(title: str, kind: str, said: dict) -> str:
    """`<document> - <title>.pdf`, safe as a file name anywhere: the
    document first, so the two still differ where a long name is cut short."""
    base = " ".join(re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", " ", f"{said[kind]} - {title}").split())
    # At most 200 bytes: what every file system takes, whatever the script.
    return base.encode()[:200].decode(errors="ignore").strip(" .") + ".pdf"


def _fonts() -> None:
    global _ready
    with _lock:
        if _ready:
            return
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        pdfmetrics.registerFont(TTFont("Geist", str(FONTS / "Geist-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("Geist-SemiBold", str(FONTS / "Geist-SemiBold.ttf")))
        pdfmetrics.registerFontFamily("Geist", normal="Geist", bold="Geist-SemiBold",
                                      italic="Geist", boldItalic="Geist-SemiBold")
        _ready = True


def _inline(text: str) -> str:
    """One line of Markdown as ReportLab's markup: escaped, with bold kept."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    return re.sub(r"`([^`]*)`", r"\1", text)


def blocks(markdown: str) -> list[tuple[str, int, str]]:
    """The Markdown as `(kind, depth, text)`: `head`, `para`, `bullet` or a
    numbered item (`kind` is its number then, as text)."""
    out: list[tuple[str, int, str]] = []
    para: list[str] = []

    def close() -> None:
        if para:
            out.append(("para", 0, " ".join(para)))
            para.clear()

    for raw in (markdown or "").splitlines():
        line = raw.strip()
        depth = min(3, (len(raw) - len(raw.lstrip(" \t"))) // 2)
        if not line:
            close()
        elif m := re.fullmatch(r"#{1,6}\s+(.+?)\s*#*", line):
            close()
            out.append(("head", 0, m.group(1)))
        elif m := re.fullmatch(r"\*\*([^*]+)\*\*:?", line):
            close()
            out.append(("head", 0, m.group(1).rstrip(":")))
        elif m := re.match(r"[-*•]\s+(.*)", line):
            close()
            out.append(("bullet", depth, m.group(1)))
        elif m := re.match(r"(\d{1,3})[.)]\s+(.*)", line):
            close()
            out.append((m.group(1), depth, m.group(2)))
        else:
            para.append(line)
    close()
    return out


def render(kind: str, meeting: dict, said: dict) -> bytes:
    """The PDF of `kind` (`summary` or `decisions`) for `meeting`: its
    `title`, `started_at`, `seconds`, `participants` (names), `shared_by`
    (a name or ""), and the `summary` or `decisions` Markdown."""
    if kind not in KINDS:
        raise ValueError("a meeting's PDF is its summary or its decisions")
    _fonts()
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

    ink, ink3 = colors.HexColor("#18181B"), colors.HexColor("#71717A")
    body = ParagraphStyle("body", fontName="Geist", fontSize=10.5, leading=15.5, textColor=ink, spaceAfter=6)
    style = {
        "label": ParagraphStyle("label", parent=body, fontSize=9, textColor=ink3, spaceAfter=2),
        "title": ParagraphStyle("title", parent=body, fontName="Geist-SemiBold", fontSize=18, leading=23,
                                spaceAfter=8),
        "meta": ParagraphStyle("meta", parent=body, fontSize=9.5, leading=13.5, textColor=ink3, spaceAfter=1),
        "head": ParagraphStyle("head", parent=body, fontName="Geist-SemiBold", fontSize=12, leading=16,
                               spaceBefore=10, spaceAfter=4),
    }
    title = meeting.get("title") or time.strftime(said["date_format"],
                                                  time.localtime(meeting.get("started_at") or time.time()))
    story = [Paragraph(_inline(said[kind]), style["label"]), Paragraph(_inline(title), style["title"])]
    meta = []
    if meeting.get("started_at"):
        meta.append((said["date"], time.strftime(said["date_format"], time.localtime(meeting["started_at"]))))
    if meeting.get("seconds"):
        meta.append((said["length"], said["minutes"].format(n=max(1, round(meeting["seconds"] / 60)))))
    if meeting.get("participants"):
        meta.append((said["participants"], ", ".join(meeting["participants"])))
    if meeting.get("shared_by"):
        meta.append((said["shared_by"], meeting["shared_by"]))
    story += [Paragraph(f"<b>{_inline(k)}:</b> {_inline(v)}", style["meta"]) for k, v in meta]
    story += [Spacer(1, 4 * mm), HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#E4E4E7")),
              Spacer(1, 4 * mm)]
    text = (meeting.get(kind) or "").strip()
    if not text and kind == "decisions":
        text = said["no_decisions"]
    for what, depth, line in blocks(text):
        if what in ("head", "para"):
            story.append(Paragraph(_inline(line), style[what] if what == "head" else body))
            continue
        indent = 14 + depth * 14
        mark = "•" if what == "bullet" else f"{what}."
        story.append(Paragraph(_inline(line), ParagraphStyle(
            "item", parent=body, leftIndent=indent, bulletIndent=indent - 12, spaceAfter=3),
            bulletText=mark))

    def page(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("Geist", 8.5)
        canvas.setFillColor(ink3)
        canvas.drawRightString(A4[0] - 20 * mm, 12 * mm, str(doc.page))
        canvas.restoreState()

    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=20 * mm, bottomMargin=20 * mm, title=f"{title} - {said[kind]}",
                            author=meeting.get("shared_by") or "", creator="Divan")
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return out.getvalue()
