import io
import re

from docx import Document
from PIL import Image, ImageDraw, ImageFont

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


def escape_pdf_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
            continue
        lines.append(current)
        current = char.strip() if char.isspace() else char
    if current:
        lines.append(current)
    return lines or [""]


def reportlab_font_path() -> str:
    candidates = [
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simsun.ttc",
    ]
    for path in candidates:
        try:
            with open(path, "rb"):
                return path
        except OSError:
            continue
    raise FileNotFoundError("No CJK font found for PDF export")


def render_pdf_text(title: str, markdown: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    font_name = "JobAgentCJK"
    bold_font_name = "JobAgentCJKBold"
    font_path = reportlab_font_path()
    if font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font_name, font_path))
    if bold_font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(bold_font_name, font_path))

    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
    )
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "JobAgentBody",
        parent=styles["BodyText"],
        fontName=font_name,
        fontSize=10.5,
        leading=16,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=6,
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
        fontName=bold_font_name,
        fontSize=13,
        leading=18,
        spaceBefore=10,
        spaceAfter=8,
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
            flowables.append(Spacer(1, 4))
            continue
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            text = re.sub(r"^#{1,6}\s*", "", stripped)
            flowables.append(Paragraph(pdf_markup(text), title_style if level == 1 else heading_style))
            continue
        if re.match(r"^\s*[-*+]\s+", stripped):
            text = re.sub(r"^\s*[-*+]\s+", "", stripped)
            flowables.append(Paragraph(f"- {pdf_markup(text)}", bullet_style))
            continue
        flowables.append(Paragraph(pdf_markup(stripped), body_style))

    document.build(flowables)
    return output.getvalue()

def pdf_markup(text: str) -> str:
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("**", "")
        .replace("__", "")
        .replace("`", "")
    )
    return escaped


def render_pdf(title: str, markdown: str) -> bytes:
    try:
        return render_pdf_text(title, markdown)
    except Exception:
        return render_pdf_image(title, markdown)


def render_pdf_image(title: str, markdown: str) -> bytes:
    width, height = 1240, 1754
    margin_x, margin_y = 96, 88
    max_width = width - margin_x * 2
    line_gap = 12
    body_font = pdf_font(28)
    bullet_font = pdf_font(28)
    heading_font = pdf_font(34, bold=True)
    title_font = pdf_font(42, bold=True)

    pages: list[Image.Image] = []
    page = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(page)
    y = margin_y

    def new_page() -> None:
        nonlocal page, draw, y
        pages.append(page)
        page = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(page)
        y = margin_y

    raw_markdown = markdown.strip() or f"# {title}"
    for raw in raw_markdown.splitlines():
        stripped = raw.strip()
        if not stripped:
            y += 18
            continue
        is_heading = stripped.startswith("#")
        is_bullet = bool(re.match(r"^\s*[-*+]\s+", stripped))
        level = len(stripped) - len(stripped.lstrip("#")) if is_heading else 0
        text = re.sub(r"^#{1,6}\s*", "", stripped)
        text = re.sub(r"^\s*[-*+]\s+", "• ", text)
        text = text.replace("**", "").replace("__", "").replace("`", "")
        font = title_font if level == 1 else heading_font if is_heading else bullet_font if is_bullet else body_font
        spacing_after = 20 if is_heading else 10
        for wrapped in wrap_text(draw, text, font, max_width):
            bbox = draw.textbbox((margin_x, y), wrapped, font=font)
            line_height = bbox[3] - bbox[1] + line_gap
            if y + line_height > height - margin_y:
                new_page()
            draw.text((margin_x, y), wrapped, fill=(15, 23, 42), font=font)
            y += line_height
        y += spacing_after

    pages.append(page)
    output = io.BytesIO()
    first, rest = pages[0], pages[1:]
    first.save(output, format="PDF", save_all=True, append_images=rest, resolution=150.0)
    return output.getvalue()
