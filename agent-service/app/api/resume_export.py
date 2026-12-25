import io
import re
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


def markdown_lines(title: str, markdown: str) -> list[str]:
    text = markdown.strip() or title
    lines = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped:
            lines.append("")
            continue
        stripped = re.sub(r"^#{1,6}\s*", "", stripped)
        stripped = re.sub(r"^\s*[-*+]\s+", "- ", stripped)
        stripped = stripped.replace("**", "").replace("__", "").replace("`", "")
        lines.append(stripped)
    return lines or [title]


def render_docx(title: str, markdown: str) -> bytes:
    document = Document()
    for line in markdown_lines(title, markdown):
        if not line:
            document.add_paragraph("")
        elif line.startswith("- "):
            document.add_paragraph(line[2:], style="List Bullet")
        else:
            document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


class UnsupportedGlyph(ValueError):
    """Fail visibly instead of silently emitting missing-glyph rectangles."""


@lru_cache(maxsize=1)
def _fonts() -> tuple[TTFont, ...]:
    # Droid Sans Fallback has no Latin alphabet. Vera ships with ReportLab.
    cjk = Path(__file__).with_name("fonts") / "DroidSansFallbackFull.ttf"
    fonts = (TTFont("ResumeLatin", "Vera.ttf"), TTFont("ResumeCJK", str(cjk)))
    for font in fonts:
        pdfmetrics.registerFont(font)
    return fonts


@lru_cache(maxsize=1)
def _wenkai() -> TTFont:
    font = TTFont("ResumeWenKai", str(Path(__file__).with_name("fonts") / "LXGWWenKai-Regular.ttf"))
    pdfmetrics.registerFont(font)
    return font


def _font_for(char: str, fonts: tuple[TTFont, ...]) -> str:
    for font in fonts:
        if font.face.charToGlyph.get(ord(char)):
            return font.fontName
    raise UnsupportedGlyph(f"PDF 字体缺少字符「{char}」(U+{ord(char):04X})，请替换该字符或导出 DOCX。")


_SYMBOLS = str.maketrans({"→": "->", "←": "<-", "●": "•", "✓": "[x]", "✔": "[x]", "\ufe0f": ""})


def pdf_markup(text: str, fonts: tuple[TTFont, ...]) -> str:
    plain = text.replace("**", "").replace("__", "").replace("`", "").expandtabs(4)
    # Common Markdown decorations which are absent from these font subsets.
    plain = plain.translate(_SYMBOLS)
    return "".join(
        f'<font name="{name}">{escape("".join(chars))}</font>'
        for name, chars in groupby(plain, key=lambda char: _font_for(char, fonts))
    )


def render_pdf(title: str, markdown: str, *, font: str = "sans", size: float = 10.5, margin: int = 18) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    fonts = (_wenkai(), *_fonts()) if font == "wenkai" else _fonts()
    font_name = fonts[0].fontName
    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=margin * mm,
        leftMargin=margin * mm,
        topMargin=margin * mm,
        bottomMargin=margin * mm,
        title=title,
    )
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "JobAgentBody",
        parent=styles["BodyText"],
        fontName=font_name,
        fontSize=size,
        leading=size + 4.5,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=3,
        wordWrap="CJK",
    )
    bullet_style = ParagraphStyle(
        "JobAgentBullet",
        parent=body_style,
        leftIndent=14,
        firstLineIndent=-8,
    )
    heading_style = ParagraphStyle(
        "JobAgentHeading",
        parent=body_style,
        keepWithNext=True,
        textColor=colors.HexColor("#163958"),
        fontSize=size + 2.5,
        leading=size + 7.5,
        spaceBefore=8,
        spaceAfter=5,
    )
    subheading_style = ParagraphStyle(
        "JobAgentSubheading", parent=heading_style, fontSize=size + 1, leading=size + 5.5, spaceBefore=5,
    )
    title_style = ParagraphStyle(
        "JobAgentTitle",
        parent=heading_style,
        fontSize=18,
        leading=24,
        alignment=1,
        spaceBefore=0,
        spaceAfter=12,
    )

    flowables = []

    raw_markdown = markdown.strip() or f"# {title}"
    for raw in raw_markdown.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if re.match(r"^#{1,6}\s+", stripped):
            level = len(stripped) - len(stripped.lstrip("#"))
            text = re.sub(r"^#{1,6}\s*", "", stripped)
            style = title_style if level == 1 else heading_style if level == 2 else subheading_style
            flowables.append(Paragraph(pdf_markup(text, fonts), style))
            continue
        if re.match(r"^\s*[-*+]\s+", stripped):
            text = re.sub(r"^\s*[-*+]\s+", "", stripped)
            flowables.append(Paragraph(f"- {pdf_markup(text, fonts)}", bullet_style))
            continue
        flowables.append(Paragraph(pdf_markup(stripped, fonts), body_style))

    document.build(flowables)
    return output.getvalue()
