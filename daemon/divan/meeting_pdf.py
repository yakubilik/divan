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
CID_FONTS = {"ja": "HeiseiKakuGo-W5", "zh": "STSong-Light", "ko": "HYGothic-Medium"}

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
_geist_chars: set[int] = set()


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
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfbase.ttfonts import TTFont
        regular = TTFont("Geist", str(FONTS / "Geist-Regular.ttf"))
        pdfmetrics.registerFont(regular)
        pdfmetrics.registerFont(TTFont("Geist-SemiBold", str(FONTS / "Geist-SemiBold.ttf")))
        pdfmetrics.registerFontFamily("Geist", normal="Geist", bold="Geist-SemiBold",
                                      italic="Geist", boldItalic="Geist-SemiBold")
        _geist_chars.update(regular.face.charToGlyph)
        for cid in CID_FONTS.values():
            pdfmetrics.registerFont(UnicodeCIDFont(cid))
            pdfmetrics.registerFontFamily(cid, normal=cid, bold=cid, italic=cid, boldItalic=cid)
        _ready = True


def _is_hangul(cp: int) -> bool:
    return (0xAC00 <= cp <= 0xD7AF) or (0x1100 <= cp <= 0x11FF) or (0x3130 <= cp <= 0x318F)


def _is_kana(cp: int) -> bool:
    return (0x3040 <= cp <= 0x30FF) or (0x31F0 <= cp <= 0x31FF) or (0xFF65 <= cp <= 0xFF9F)


def _is_cjk_ideograph_or_punct(cp: int) -> bool:
    return ((0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF) or (0xF900 <= cp <= 0xFAFF)
            or (0x3000 <= cp <= 0x303F) or (0x3100 <= cp <= 0x312F)
            or (0xFF01 <= cp <= 0xFF60) or (0xFFE0 <= cp <= 0xFFE6))


def _in_cid(cp: int, cid: str) -> bool:
    if 0x20 <= cp <= 0x7E or _is_cjk_ideograph_or_punct(cp):
        return True
    if cid == "HeiseiKakuGo-W5":
        return _is_kana(cp)
    if cid == "HYGothic-Medium":
        return _is_hangul(cp)
    return False


def _char_font(cp: int, primary_cjk: str | None) -> str | None:
    if primary_cjk and _in_cid(cp, primary_cjk):
        return primary_cjk
    if _is_hangul(cp):
        return "HYGothic-Medium"
    if _is_kana(cp):
        return "HeiseiKakuGo-W5"
    if _is_cjk_ideograph_or_punct(cp):
        return "STSong-Light"
    if cp in _geist_chars:
        return "Geist"
    return None


def _pick_font(texts: list[str], lang_code: str) -> str:
    """The primary font for `texts`: Geist when it covers every letter, else a
    built-in CJK CID font; ValueError when any letter has no glyph here."""
    chars = [ord(ch) for s in texts for ch in s if not ch.isspace()]
    if all(cp in _geist_chars for cp in chars):
        return "Geist"
    primary = CID_FONTS.get((lang_code or "").lower()[:2])
    if primary is None:
        if any(_is_hangul(cp) for cp in chars):
            primary = "HYGothic-Medium"
        elif any(_is_kana(cp) for cp in chars):
            primary = "HeiseiKakuGo-W5"
        elif any(_is_cjk_ideograph_or_punct(cp) for cp in chars):
            primary = "STSong-Light"
    for cp in chars:
        if _char_font(cp, primary) is None:
            raise ValueError(f"the PDF fonts have no glyph for U+{cp:04X}")
    return primary or "Geist"


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _font_runs(text: str, base_font: str) -> str:
    if not text:
        return ""
    out: list[str] = []
    cur_font = base_font
    buf: list[str] = []
    for ch in text:
        f = cur_font if ch.isspace() else (_char_font(ord(ch), base_font) or base_font)
        if buf and f != cur_font:
            escaped = _escape("".join(buf))
            out.append(escaped if cur_font == base_font else f'<font name="{cur_font}">{escaped}</font>')
            buf = [ch]
        else:
            buf.append(ch)
        cur_font = f
    if buf:
        escaped = _escape("".join(buf))
        out.append(escaped if cur_font == base_font else f'<font name="{cur_font}">{escaped}</font>')
    return "".join(out)


def _inline(text: str, base_font: str = "Geist") -> str:
    """One line of Markdown as ReportLab's markup: escaped, with bold kept."""
    if base_font == "Geist":
        text = _escape(text)
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
        return re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    parts: list[str] = []
    pos = 0
    for m in re.finditer(r"\*\*(.+?)\*\*|__(.+?)__", text):
        if m.start() > pos:
            parts.append(_font_runs(text[pos:m.start()], base_font))
        parts.append(f"<b>{_font_runs(m.group(1) or m.group(2), base_font)}</b>")
        pos = m.end()
    if pos < len(text):
        parts.append(_font_runs(text[pos:], base_font))
    return "".join(parts)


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
    title = meeting.get("title") or time.strftime(said["date_format"],
                                                  time.localtime(meeting.get("started_at") or time.time()))
    meta = []
    if meeting.get("started_at"):
        meta.append((said["date"], time.strftime(said["date_format"], time.localtime(meeting["started_at"]))))
    if meeting.get("seconds"):
        meta.append((said["length"], said["minutes"].format(n=max(1, round(meeting["seconds"] / 60)))))
    if meeting.get("participants"):
        meta.append((said["participants"], ", ".join(meeting["participants"])))
    if meeting.get("shared_by"):
        meta.append((said["shared_by"], meeting["shared_by"]))
    text = (meeting.get(kind) or "").strip()
    if not text and kind == "decisions":
        text = said["no_decisions"]
    parsed = blocks(text)
    base_font = _pick_font([said[kind], title, *(x for pair in meta for x in pair),
                            *(line for _, _, line in parsed)], str(meeting.get("language") or ""))
    bold_font = "Geist-SemiBold" if base_font == "Geist" else base_font
    wrap = None if base_font == "Geist" else "CJK"
    body = ParagraphStyle("body", fontName=base_font, fontSize=10.5, leading=15.5, textColor=ink, spaceAfter=6,
                          wordWrap=wrap)
    style = {
        "label": ParagraphStyle("label", parent=body, fontSize=9, textColor=ink3, spaceAfter=2),
        "title": ParagraphStyle("title", parent=body, fontName=bold_font, fontSize=18, leading=23,
                                spaceAfter=8),
        "meta": ParagraphStyle("meta", parent=body, fontSize=9.5, leading=13.5, textColor=ink3, spaceAfter=1),
        "head": ParagraphStyle("head", parent=body, fontName=bold_font, fontSize=12, leading=16,
                               spaceBefore=10, spaceAfter=4),
    }
    story = [Paragraph(_inline(said[kind], base_font), style["label"]),
             Paragraph(_inline(title, base_font), style["title"])]
    story += [Paragraph(f"<b>{_inline(k, base_font)}:</b> {_inline(v, base_font)}", style["meta"]) for k, v in meta]
    story += [Spacer(1, 4 * mm), HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#E4E4E7")),
              Spacer(1, 4 * mm)]
    for what, depth, line in parsed:
        if what in ("head", "para"):
            story.append(Paragraph(_inline(line, base_font), style[what] if what == "head" else body))
            continue
        indent = 14 + depth * 14
        mark = "•" if what == "bullet" else f"{what}."
        story.append(Paragraph(_inline(line, base_font), ParagraphStyle(
            "item", parent=body, leftIndent=indent, bulletIndent=indent - 12, bulletFontName="Geist",
            spaceAfter=3), bulletText=mark))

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
