"""Render synthetic textbooks to real DOCX and PDF files at test time.

Generated files are small and deterministic, so no binary fixtures are committed.
reportlab is a development-only dependency used exclusively here.
"""

import io
from dataclasses import dataclass

import docx
from docx.enum.text import WD_BREAK
from docx.shared import Pt
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
)

from engine.evaluation.fixtures import SyntheticBook, SyntheticSection, strip_emphasis

BODY = ParagraphStyle("Body", fontName="Helvetica", fontSize=10, leading=13, spaceAfter=8)
HEADINGS = {
    1: ParagraphStyle("H1", fontName="Helvetica-Bold", fontSize=20, leading=24, spaceAfter=12),
    2: ParagraphStyle("H2", fontName="Helvetica-Bold", fontSize=14, leading=18, spaceAfter=8),
    3: ParagraphStyle("H3", fontName="Helvetica-Bold", fontSize=12, leading=15, spaceAfter=6),
}


@dataclass(frozen=True, slots=True)
class PdfOptions:
    running_header: str | None = None
    page_numbers: bool = False
    two_columns: bool = False
    chapter_page_breaks: bool = True
    outline: bool = False


def book(*sections: tuple[str, int, list[str]], title: str = "Synthetic Textbook") -> SyntheticBook:
    return SyntheticBook(
        name="inline",
        title=title,
        sections=tuple(
            SyntheticSection(heading=heading, level=level, paragraphs=tuple(paragraphs))
            for heading, level, paragraphs in sections
        ),
    )


def build_docx(source: SyntheticBook, *, page_break_between_chapters: bool = True) -> bytes:
    document = docx.Document()
    document.core_properties.title = source.title
    first = True
    for section in source.sections:
        if section.level == 1 and not first and page_break_between_chapters:
            document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        document.add_heading(section.heading, level=min(section.level, 9))
        for text in section.paragraphs:
            plain, spans = strip_emphasis(text)
            paragraph = document.add_paragraph()
            cursor = 0
            for span in spans:
                start, end = int(span["start"]), int(span["end"])
                if start > cursor:
                    run = paragraph.add_run(plain[cursor:start])
                    run.font.size = Pt(11)
                run = paragraph.add_run(plain[start:end])
                run.bold = bool(span["bold"])
                run.italic = bool(span["italic"])
                run.font.size = Pt(11)
                cursor = end
            if cursor < len(plain):
                run = paragraph.add_run(plain[cursor:])
                run.font.size = Pt(11)
            if not paragraph.runs:
                run = paragraph.add_run(plain)
                run.font.size = Pt(11)
        first = False
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def build_pdf(source: SyntheticBook, options: PdfOptions | None = None) -> bytes:
    options = options or PdfOptions()
    buffer = io.BytesIO()
    width, height = LETTER
    margin = inch

    def decorate(canvas: Canvas, template: BaseDocTemplate) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        if options.running_header:
            canvas.drawString(margin, height - 0.5 * inch, options.running_header)
        if options.page_numbers:
            canvas.drawCentredString(width / 2, 0.45 * inch, str(template.page))
        canvas.restoreState()

    if options.two_columns:
        gap = 0.3 * inch
        column = (width - 2 * margin - gap) / 2
        frames = [
            Frame(margin, margin, column, height - 2 * margin, id="left"),
            Frame(margin + column + gap, margin, column, height - 2 * margin, id="right"),
        ]
    else:
        frames = [Frame(margin, margin, width - 2 * margin, height - 2 * margin, id="body")]

    template = BaseDocTemplate(buffer, pagesize=LETTER, title=source.title, author="tests")
    template.addPageTemplates([PageTemplate(id="page", frames=frames, onPage=decorate)])

    story: list[object] = []
    for index, section in enumerate(source.sections):
        if section.level == 1 and index > 0 and options.chapter_page_breaks:
            story.append(PageBreak())
        heading = Paragraph(section.heading, HEADINGS[min(section.level, 3)])
        if options.outline:
            key = f"s{index}"
            heading = _OutlinedParagraph(
                section.heading, HEADINGS[min(section.level, 3)], key, section.level
            )
        story.append(heading)
        story.extend(Paragraph(_pdf_markup(text), BODY) for text in section.paragraphs)
        story.append(Spacer(1, 6))
    template.build(story)
    return buffer.getvalue()


class _OutlinedParagraph(Paragraph):
    def __init__(self, text: str, style: ParagraphStyle, key: str, level: int) -> None:
        super().__init__(text, style)
        self._key = key
        self._level = level
        self._title = text

    def draw(self) -> None:
        canvas = self.canv
        canvas.bookmarkPage(self._key)
        canvas.addOutlineEntry(self._title, self._key, level=self._level - 1)
        super().draw()


def _pdf_markup(text: str) -> str:
    escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    escaped = escaped.replace("**", "\x00")
    pieces = escaped.split("\x00")
    rebuilt: list[str] = []
    for index, piece in enumerate(pieces):
        rebuilt.append(f"<b>{piece}</b>" if index % 2 else piece)
    marked = "".join(rebuilt)
    italic_parts = marked.split("*")
    rendered: list[str] = []
    for index, piece in enumerate(italic_parts):
        rendered.append(f"<i>{piece}</i>" if index % 2 else piece)
    return "".join(rendered)


def build_flat_pdf(paragraphs: list[str]) -> bytes:
    """A PDF of body text only, with no typographic or declared structure."""
    buffer = io.BytesIO()
    width, height = LETTER
    frame = Frame(inch, inch, width - 2 * inch, height - 2 * inch, id="body")
    template = BaseDocTemplate(buffer, pagesize=LETTER)
    template.addPageTemplates([PageTemplate(id="page", frames=[frame])])
    template.build([Paragraph(text, BODY) for text in paragraphs])
    return buffer.getvalue()


def build_image_only_pdf(pages: int = 3) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=LETTER)
    image = Image.new("RGB", (400, 500), color=(200, 200, 200))
    for _ in range(pages):
        canvas.drawImage(ImageReader(image), inch, inch, width=6 * inch, height=8 * inch)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def build_blank_pdf(pages: int = 2) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=LETTER)
    for _ in range(pages):
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def build_encrypted_pdf(source_pdf: bytes, password: str = "secret") -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(source_pdf)))
    writer.encrypt(user_password=password, owner_password="owner", algorithm="AES-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def build_owner_only_encrypted_pdf(source_pdf: bytes) -> bytes:
    return build_encrypted_pdf(source_pdf, password="")


MALFORMED_PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\ntrailer garbage\n"


def build_empty_docx() -> bytes:
    buffer = io.BytesIO()
    docx.Document().save(buffer)
    return buffer.getvalue()


def long_paragraph(topic: str, sentences: int = 6) -> str:
    """Deterministic filler prose so documents pass minimum-content thresholds."""
    templates = [
        f"Careful readers notice how {topic} connects ideas from earlier chapters.",
        f"Students often find that {topic} connects to earlier material in useful ways.",
        f"Working through examples of {topic} builds lasting intuition.",
        f"Historically, {topic} developed alongside practical applications.",
        f"Precise language helps when reasoning about {topic}.",
        f"Many textbooks introduce {topic} with a short motivating story.",
    ]
    return " ".join(templates[index % len(templates)] for index in range(sentences))
