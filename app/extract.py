"""Lecture des cours déposés : PDF (par page), PowerPoint (par diapositive), Word et texte (par partie)."""
from dataclasses import dataclass
from pathlib import Path

ALLOWED_EXTENSIONS = {"pdf", "pptx", "docx", "txt", "md"}

# Pour Word et le texte brut, il n'y a pas de numéro de page : on découpe en parties de cette taille.
SECTION_CHARS = 3000


@dataclass
class Segment:
    kind: str      # "page", "slide" ou "section"
    number: int    # numéro de page, de diapositive ou de partie (à partir de 1)
    text: str


class ExtractionError(Exception):
    """Erreur lisible par l'étudiant."""


def location_label(kind: str, number: int) -> str:
    return {"page": f"p. {number}", "slide": f"diapo {number}", "section": f"partie {number}"}.get(
        kind, f"{kind} {number}"
    )


def extract_segments(path: Path, ext: str) -> list[Segment]:
    ext = ext.lower()
    if ext == "pdf":
        return _pdf(path)
    if ext == "pptx":
        return _pptx(path)
    if ext == "docx":
        return _sections(_docx_text(path))
    if ext in ("txt", "md"):
        return _sections(path.read_text(encoding="utf-8", errors="replace"))
    raise ExtractionError(f"Format .{ext} non pris en charge.")


def _pdf(path: Path) -> list[Segment]:
    import pymupdf

    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:  # fichier corrompu ou protégé
        raise ExtractionError("Impossible d'ouvrir ce PDF : il est peut-être corrompu ou protégé.") from exc
    if doc.needs_pass:
        raise ExtractionError("Ce PDF est protégé par un mot de passe.")
    segments = [Segment("page", i + 1, page.get_text("text")) for i, page in enumerate(doc)]
    doc.close()
    return segments


def _pptx(path: Path) -> list[Segment]:
    from pptx import Presentation

    try:
        prs = Presentation(str(path))
    except Exception as exc:
        raise ExtractionError("Impossible d'ouvrir cette présentation PowerPoint.") from exc
    segments = []
    for i, slide in enumerate(prs.slides):
        parts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                parts.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    parts.append(" | ".join(cell.text for cell in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"Notes : {notes}")
        segments.append(Segment("slide", i + 1, "\n".join(p for p in parts if p.strip())))
    return segments


def _docx_text(path: Path) -> str:
    import docx

    try:
        document = docx.Document(str(path))
    except Exception as exc:
        raise ExtractionError("Impossible d'ouvrir ce document Word.") from exc
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))
    return "\n\n".join(parts)


def _sections(text: str) -> list[Segment]:
    """Regroupe les paragraphes en parties d'environ SECTION_CHARS caractères."""
    paragraphs = [p.strip() for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()]
    segments: list[Segment] = []
    buf: list[str] = []
    size = 0
    for para in paragraphs:
        if buf and size + len(para) > SECTION_CHARS:
            segments.append(Segment("section", len(segments) + 1, "\n\n".join(buf)))
            buf, size = [], 0
        buf.append(para)
        size += len(para)
    if buf:
        segments.append(Segment("section", len(segments) + 1, "\n\n".join(buf)))
    return segments
