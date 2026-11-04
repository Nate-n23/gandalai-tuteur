"""Découpage du texte en morceaux d'environ une demi-page, sans jamais déborder sur la page suivante."""
import re

_SPACES = re.compile(r"[ \t ]+")
_BLANKS = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Recolle les mots coupés en fin de ligne par un tiret (fréquent dans les PDF).
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    text = _BLANKS.sub("\n\n", "\n".join(lines))
    # Les PDF coupent chaque ligne : on recolle les lignes d'un même paragraphe,
    # sauf devant une puce ou une numérotation, pour garder les listes lisibles.
    text = re.sub(r"(?<!\n)\n(?!\n|\s*(?:[-•*▪●]|\d+[.)])\s)", " ", text)
    return text.strip()


def split_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    """Coupe de préférence à une fin de paragraphe, puis de phrase, puis à un espace."""
    text = clean_text(text)
    if not text:
        return []
    if len(text) <= size:
        return [text]
    overlap = max(0, min(overlap, size // 2))
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            window = text[start:end]
            floor = int(size * 0.5)
            cut = -1
            for sep in ("\n\n", ". ", "? ", "! ", "; ", "\n", " "):
                pos = window.rfind(sep)
                if pos >= floor:
                    cut = pos + len(sep)
                    break
            if cut > 0:
                end = start + cut
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        next_start = end - overlap
        # Repart au début d'un mot pour ne pas couper au milieu.
        space = text.find(" ", next_start)
        if 0 <= space < end:
            next_start = space + 1
        start = max(next_start, start + 1)
    return chunks
