"""Recherche des passages, consigne envoyée au modèle et contrôle des citations."""
import re

from .extract import location_label

SYSTEM_PROMPT = """Tu es le tuteur de GANDAL, la plateforme de l'École Nationale Supérieure Polytechnique de Yaoundé.
Tu aides un étudiant à comprendre SON cours, à partir des extraits qu'on te fournit.

Règles :
1. Réponds uniquement à partir des extraits fournis. N'ajoute aucune information extérieure.
2. Après chaque idée, cite l'endroit d'où elle vient, entre crochets, exactement comme indiqué dans l'extrait : par exemple [p. 12] ou [diapo 4].
3. Si les extraits ne contiennent pas la réponse, réponds seulement : « Je ne trouve pas cette information dans ce cours. » puis propose une reformulation de la question.
4. Explique simplement, comme un bon enseignant : définitions claires, étapes numérotées si c'est un raisonnement.
5. Réponds en français, sauf si l'étudiant écrit dans une autre langue.
6. Les échanges précédents servent seulement à comprendre la question (par exemple « et l'étape suivante ? »). Ta réponse s'appuie toujours sur les extraits fournis avec la dernière question."""

REFUSAL = "je ne trouve pas cette information"

# Même motif que l'interface (web/app.js) : [p. 12], [p. 4, p. 10], [p. 4 et 5], [diapo 3-5]…
CITE_RE = re.compile(
    r"(\s*)\[((?:p\.|diapo|partie)\s*\d+(?:\s*(?:[,;]|et|à|-|–)\s*(?:(?:p\.|diapo|partie)\s*)?\d+)*)\]",
    re.IGNORECASE,
)
_REF_RE = re.compile(r"(p\.|diapo|partie)?\s*(\d+)", re.IGNORECASE)
_KIND_OF = {"p.": "page", "diapo": "slide", "partie": "section"}

# Longueur maximale d'une ancienne réponse rappelée au modèle (en caractères).
HISTORY_ANSWER_CHARS = 800


def source_from_hit(hit: dict) -> dict:
    return {
        "label": location_label(hit.get("kind", "page"), int(hit.get("number", 0))),
        "kind": hit.get("kind", "page"),
        "number": int(hit.get("number", 0)),
        "score": round(float(hit.get("score", 0.0)), 3),
        "text": hit.get("text", ""),
    }


def select_top(hits: list[dict], limit: int) -> list[dict]:
    """Fusionne les résultats de plusieurs recherches : chaque passage une seule fois, avec son meilleur score."""
    best: dict[tuple, dict] = {}
    for h in hits:
        key = (h.get("kind"), h.get("number"), h.get("chunk"))
        if key not in best or h["score"] > best[key]["score"]:
            best[key] = h
    return sorted(best.values(), key=lambda h: h["score"], reverse=True)[:limit]


def strip_citations(text: str) -> str:
    return CITE_RE.sub("", text).strip()


def recent_turns(messages: list[dict], turns: int) -> list[dict]:
    """Derniers échanges complets (question puis réponse terminée), du plus ancien au plus récent."""
    if turns <= 0:
        return []
    pairs: list[dict] = []
    for prev, cur in zip(messages, messages[1:]):
        if prev["role"] == "user" and cur["role"] == "assistant" and cur.get("status") in (None, "done"):
            answer = strip_citations(cur["content"])
            if len(answer) > HISTORY_ANSWER_CHARS:
                answer = answer[:HISTORY_ANSWER_CHARS].rsplit(" ", 1)[0] + " […]"
            pairs.append({"question": prev["content"], "answer": answer})
    return pairs[-turns:]


def build_messages(course_title: str, question: str, sources: list[dict],
                   history: list[dict] | None = None) -> list[dict]:
    if sources:
        blocks = [f"[Extrait {i} — {s['label']}]\n{s['text']}" for i, s in enumerate(sources, start=1)]
        context = "\n\n".join(blocks)
    else:
        context = "(aucun extrait trouvé)"
    user = (
        f"Cours : « {course_title} »\n\n"
        f"Extraits du cours :\n\n{context}\n\n"
        f"Question de l'étudiant : {question}"
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for turn in history or []:
        messages.append({"role": "user", "content": turn["question"]})
        messages.append({"role": "assistant", "content": turn["answer"]})
    messages.append({"role": "user", "content": user})
    return messages


def order_by_location(sources: list[dict]) -> list[dict]:
    """Regroupe les passages d'une même page, puis les présente dans l'ordre du cours."""
    merged: dict[tuple[str, int], dict] = {}
    for s in sources:
        key = (s["kind"], s["number"])
        if key in merged:
            merged[key]["text"] += "\n[…]\n" + s["text"]
            merged[key]["score"] = max(merged[key]["score"], s["score"])
        else:
            merged[key] = dict(s)
    return sorted(merged.values(), key=lambda s: (s["kind"], s["number"]))


def is_refusal(answer: str) -> bool:
    return REFUSAL in answer.lower()


def check_citations(answer: str, sources: list[dict]) -> tuple[str, int, int]:
    """Retire les renvois vers des pages absentes des extraits transmis au modèle.

    Renvoie le texte nettoyé, le nombre de renvois retirés et le nombre de renvois valides.
    """
    valid = {(s["kind"], s["number"]) for s in sources}
    default_kind = sources[0]["kind"] if sources else "page"
    counts = {"removed": 0, "kept": 0}

    def replace(match: re.Match) -> str:
        space, inner = match.group(1), match.group(2)
        refs: list[tuple[str, int]] = []
        kind = None
        for word, number in _REF_RE.findall(inner):
            if word:
                kind = _KIND_OF[word.lower()]
            ref = (kind or default_kind, int(number))
            if ref not in refs:
                refs.append(ref)
        good = [r for r in refs if r in valid]
        if not good:
            counts["removed"] += 1
            return ""
        counts["kept"] += 1
        if len(good) == len(refs):
            return match.group(0)
        counts["removed"] += 1
        return f"{space}[{', '.join(location_label(k, n) for k, n in good)}]"

    cleaned = CITE_RE.sub(replace, answer)
    return cleaned, counts["removed"], counts["kept"]
