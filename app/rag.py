"""Recherche des passages et construction de la consigne envoyée au modèle."""
from .extract import location_label

SYSTEM_PROMPT = """Tu es le tuteur de GANDAL, la plateforme de l'École Nationale Supérieure Polytechnique de Yaoundé.
Tu aides un étudiant à comprendre SON cours, à partir des extraits qu'on te fournit.

Règles :
1. Réponds uniquement à partir des extraits fournis. N'ajoute aucune information extérieure.
2. Après chaque idée, cite l'endroit d'où elle vient, entre crochets, exactement comme indiqué dans l'extrait : par exemple [p. 12] ou [diapo 4].
3. Si les extraits ne contiennent pas la réponse, réponds seulement : « Je ne trouve pas cette information dans ce cours. » puis propose une reformulation de la question.
4. Explique simplement, comme un bon enseignant : définitions claires, étapes numérotées si c'est un raisonnement.
5. Réponds en français, sauf si l'étudiant écrit dans une autre langue."""


def source_from_hit(hit: dict) -> dict:
    return {
        "label": location_label(hit.get("kind", "page"), int(hit.get("number", 0))),
        "kind": hit.get("kind", "page"),
        "number": int(hit.get("number", 0)),
        "score": round(float(hit.get("score", 0.0)), 3),
        "text": hit.get("text", ""),
    }


def build_messages(course_title: str, question: str, sources: list[dict]) -> list[dict]:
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
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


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
