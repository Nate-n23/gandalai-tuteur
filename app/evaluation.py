"""Évaluation du tuteur sur un jeu de questions dont on connaît la page de réponse.

Usage :
    .venv/bin/python -m app.evaluation evaluation/exemple.csv
    .venv/bin/python -m app.evaluation mes_questions.csv --modele qwen3:1.7b

Le fichier CSV (séparateur « ; » ou « , ») a trois colonnes :
    cours     chemin du fichier du cours, relatif au fichier CSV
    question  la question, posée seule (sans les échanges précédents)
    pages     page(s) où se trouve la réponse : « 12 », « 12, 13 », « diapo 4 »…
              « hors » (ou vide) pour une question dont la réponse n'est PAS dans le cours

L'évaluation tourne dans un dossier temporaire, à part du service : elle ne touche ni aux comptes
ni aux cours des étudiants, et peut tourner pendant que le tuteur est en ligne (elle utilise le
même Ollama). Elle produit un rapport lisible (.md) et le détail question par question (.csv).
"""
import argparse
import csv
import json
import re
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import Settings
from .extract import location_label
from .rag import CITE_RE, _KIND_OF, _REF_RE, is_refusal

KIND_BY_EXT = {"pdf": "page", "pptx": "slide", "docx": "section", "txt": "section", "md": "section"}


@dataclass
class Case:
    course: Path
    question: str
    expected: list[int]                      # vide = question hors cours
    sources: list[dict] = field(default_factory=list)
    answer: str = ""
    error: str = ""
    removed_citations: int = 0
    duration_s: float = 0.0
    first_token_s: float | None = None

    @property
    def in_course(self) -> bool:
        return bool(self.expected)

    @property
    def kind(self) -> str:
        return KIND_BY_EXT.get(self.course.suffix.lower().lstrip("."), "page")

    @property
    def source_pages(self) -> list[int]:
        """Pages des passages retrouvés, du plus proche au moins proche."""
        return [s["number"] for s in sorted(self.sources, key=lambda s: s["score"], reverse=True)
                if s["kind"] == self.kind]

    @property
    def rank(self) -> int | None:
        for i, page in enumerate(self.source_pages, start=1):
            if page in self.expected:
                return i
        return None

    @property
    def cited_pages(self) -> set[int]:
        pages = set()
        for match in CITE_RE.finditer(self.answer):
            kind = None
            for word, number in _REF_RE.findall(match.group(2)):
                if word:
                    kind = _KIND_OF[word.lower()]
                if (kind or self.kind) == self.kind:
                    pages.add(int(number))
        return pages

    @property
    def refusal(self) -> bool:
        return is_refusal(self.answer)

    @property
    def verdict(self) -> str:
        if self.error:
            return "erreur"
        if not self.in_course:
            return "ok" if self.refusal else "a répondu hors cours"
        if self.refusal:
            return "refus à tort" if self.rank else "page non retrouvée"
        if not self.rank:
            return "page non retrouvée"
        if not (self.cited_pages & set(self.expected)):
            return "bonne page non citée"
        return "ok"


def parse_pages(text: str) -> list[int]:
    text = (text or "").strip().lower()
    if not text or text.startswith("hors"):
        return []
    return [int(n) for n in re.findall(r"\d+", text)]


def read_cases(csv_path: Path) -> list[Case]:
    raw = csv_path.read_text(encoding="utf-8-sig")
    try:
        dialect = csv.Sniffer().sniff(raw.splitlines()[0], delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.DictReader(raw.splitlines(), dialect=dialect))
    cases = []
    for n, row in enumerate(rows, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        if not row.get("question"):
            continue
        if not row.get("cours"):
            raise SystemExit(f"Ligne {n} : la colonne « cours » est vide.")
        course = (csv_path.parent / row["cours"]).resolve()
        if not course.exists():
            raise SystemExit(f"Ligne {n} : fichier introuvable : {course}")
        cases.append(Case(course=course, question=row["question"], expected=parse_pages(row.get("pages", ""))))
    if not cases:
        raise SystemExit("Aucune question trouvée. Colonnes attendues : cours ; question ; pages.")
    return cases


def parse_sse(body: str) -> list[tuple[str, object]]:
    events = []
    for block in body.strip().split("\n\n"):
        if not block or block.startswith(":"):
            continue
        fields = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields.get("data", "null"))))
    return events


def run(cases: list[Case], settings: Settings, llm=None, log=print) -> dict:
    """Dépose les cours dans une instance à part, pose chaque question et mesure."""
    from fastapi.testclient import TestClient

    from .main import create_app

    app = create_app(settings, llm=llm)
    courses: dict[Path, dict] = {}
    with TestClient(app) as client:
        r = client.post("/api/auth/register", json={"username": "evaluation", "password": "evaluation-gandal"})
        headers = {"Authorization": f"Bearer {r.json()['token']}"}

        for path in dict.fromkeys(c.course for c in cases):
            log(f"Lecture du cours {path.name}…")
            started = time.monotonic()
            with path.open("rb") as f:
                course = client.post("/api/courses", headers=headers, files={"file": (path.name, f)}).json()
            app.state.worker.wait_idle()
            course = client.get(f"/api/courses/{course['id']}", headers=headers).json()
            course["ingest_s"] = time.monotonic() - started
            courses[path] = course
            if course["status"] != "ready":
                log(f"  impossible de lire ce cours : {course.get('error')}")
            else:
                log(f"  prêt en {course['ingest_s']:.0f} s ({course['pages']} pages, {course['chunks']} passages)")

        for i, case in enumerate(cases, start=1):
            course = courses[case.course]
            if course["status"] != "ready":
                case.error = "cours illisible"
                continue
            started = time.monotonic()
            r = client.post(f"/api/courses/{course['id']}/ask", headers=headers,
                            json={"question": case.question, "with_history": False})
            case.duration_s = time.monotonic() - started
            if r.status_code != 200:
                case.error = r.json().get("detail", f"erreur {r.status_code}")
            else:
                tokens = []
                for event, data in parse_sse(r.text):
                    if event == "sources":
                        case.sources = data
                    elif event == "token":
                        tokens.append(data)
                    elif event == "replace":
                        tokens = [data["answer"]]
                    elif event == "done":
                        case.removed_citations = data.get("removed_citations", 0)
                        if data.get("first_token_ms") is not None:
                            case.first_token_s = data["first_token_ms"] / 1000
                    elif event == "error":
                        case.error = data.get("detail", "erreur")
                case.answer = "".join(tokens).strip()
            log(f"[{i}/{len(cases)}] {case.verdict:<22} {case.duration_s:5.1f} s  {case.question[:60]}")
    return courses


def pct(n: int, total: int) -> str:
    return f"{100 * n / total:.0f} % ({n}/{total})" if total else "—"


def summary(cases: list[Case]) -> dict:
    inside = [c for c in cases if c.in_course and not c.error]
    outside = [c for c in cases if not c.in_course and not c.error]
    durations = [c.duration_s for c in cases if not c.error]
    firsts = [c.first_token_s for c in cases if c.first_token_s is not None]
    return {
        "inside": len(inside), "outside": len(outside), "errors": sum(1 for c in cases if c.error),
        "found": sum(1 for c in inside if c.rank),
        "top1": sum(1 for c in inside if c.rank == 1),
        "cited": sum(1 for c in inside if c.cited_pages & set(c.expected) and not c.refusal),
        "wrong_refusal": sum(1 for c in inside if c.refusal),
        "good_refusal": sum(1 for c in outside if c.refusal),
        "removed": sum(c.removed_citations for c in cases),
        "median_s": statistics.median(durations) if durations else None,
        "max_s": max(durations) if durations else None,
        "first_s": statistics.median(firsts) if firsts else None,
    }


def write_report(cases: list[Case], courses: dict[Path, dict], settings: Settings, csv_path: Path,
                 out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    md_path = out_dir / f"evaluation-{stamp}.md"
    detail_path = out_dir / f"evaluation-{stamp}.csv"
    s = summary(cases)
    fmt = lambda v: "—" if v is None else f"{v:.1f} s".replace(".", ",")  # noqa: E731

    lines = [
        f"# Évaluation du tuteur · {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        "",
        f"Jeu de questions : `{csv_path.name}` · modèle de réponse : `{settings.chat_model}` · "
        f"modèle de vecteurs : `{settings.embed_model}` · passages par question : {settings.top_k} · "
        f"taille des passages : {settings.chunk_chars} caractères.",
        "",
        "## Résultats",
        "",
        "| Mesure | Résultat |",
        "| --- | --- |",
        f"| Bonne page parmi les passages retrouvés (rappel) | {pct(s['found'], s['inside'])} |",
        f"| Bonne page en tête des passages | {pct(s['top1'], s['inside'])} |",
        f"| Réponse qui cite une bonne page (fidélité) | {pct(s['cited'], s['inside'])} |",
        f"| Refus à tort (« je ne trouve pas » alors que la réponse est dans le cours) | "
        f"{pct(s['wrong_refusal'], s['inside'])} |",
        f"| Questions hors cours correctement refusées | {pct(s['good_refusal'], s['outside'])} |",
        f"| Renvois vers des pages non consultées, retirés | {s['removed']} |",
        f"| Temps de réponse (médiane / maximum) | {fmt(s['median_s'])} / {fmt(s['max_s'])} |",
        f"| Temps avant le premier mot (médiane) | {fmt(s['first_s'])} |",
    ]
    if s["errors"]:
        lines.append(f"| Questions en erreur | {s['errors']} |")
    lines += ["", "## Cours", "", "| Cours | Pages | Passages | Temps de lecture |", "| --- | --- | --- | --- |"]
    for path, c in courses.items():
        if c["status"] == "ready":
            lines.append(f"| {path.name} | {c['pages']} | {c['chunks']} | {fmt(c['ingest_s'])} |")
        else:
            lines.append(f"| {path.name} | — | — | illisible : {c.get('error') or c['status']} |")

    lines += ["", "## Détail", "", "| # | Question | Attendu | Passages retrouvés | Pages citées | Verdict | Temps |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for i, c in enumerate(cases, start=1):
        expected = ", ".join(location_label(c.kind, n) for n in c.expected) or "hors cours"
        found = ", ".join(str(n) for n in c.source_pages) or "—"
        cited = ", ".join(str(n) for n in sorted(c.cited_pages)) or "—"
        question = c.question.replace("|", "/")
        lines.append(f"| {i} | {question} | {expected} | {found} | {cited} | {c.verdict} | {fmt(c.duration_s)} |")

    failures = [c for c in cases if c.verdict != "ok"]
    if failures:
        lines += ["", "## Réponses à examiner", ""]
        for c in failures:
            excerpt = (c.error or c.answer or "(pas de réponse)").replace("\n", " ")
            lines += [f"**{c.question}** · {c.verdict}", "", f"> {excerpt[:600]}", ""]
    lines += [
        "",
        "## Lecture des mesures",
        "",
        "- Le rappel dit si la recherche trouve le bon passage. S'il est bas, le modèle ne peut pas bien répondre :"
        " il faut améliorer la recherche (découpage, recherche par mots-clés, reclassement).",
        "- La fidélité dit si la réponse s'appuie sur la bonne page. Un rappel haut et une fidélité basse"
        " désignent le modèle de réponse ou la consigne.",
        "- Les questions hors cours doivent toutes être refusées : une réponse à l'une d'elles est une invention.",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with detail_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["cours", "question", "pages_attendues", "passages_retrouves", "rang", "pages_citees",
                    "verdict", "temps_s", "premier_mot_s", "reponse"])
        for c in cases:
            w.writerow([c.course.name, c.question, " ".join(map(str, c.expected)) or "hors",
                        " ".join(map(str, c.source_pages)), c.rank or "", " ".join(map(str, sorted(c.cited_pages))),
                        c.verdict, f"{c.duration_s:.1f}", "" if c.first_token_s is None else f"{c.first_token_s:.1f}",
                        c.error or c.answer])
    return md_path, detail_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation", description="Évalue le tuteur sur un jeu de questions.")
    parser.add_argument("questions", type=Path, help="fichier CSV : cours ; question ; pages")
    parser.add_argument("--modele", help="modèle de réponse à évaluer (par défaut : CHAT_MODEL du .env)")
    parser.add_argument("--top-k", type=int, help="nombre de passages envoyés au modèle")
    parser.add_argument("--sortie", type=Path, default=Path("evaluation/resultats"), help="dossier des rapports")
    args = parser.parse_args(argv)

    cases = read_cases(args.questions)
    settings = Settings()
    settings.data_dir = Path(tempfile.mkdtemp(prefix="tuteur-evaluation-"))
    settings.qdrant_url = ""
    settings.max_questions_per_hour = 0
    if args.modele:
        settings.chat_model = args.modele
    if args.top_k:
        settings.top_k = args.top_k

    print(f"{len(cases)} questions · modèle {settings.chat_model} · Ollama {settings.ollama_url}")
    courses = run(cases, settings)
    md_path, detail_path = write_report(cases, courses, settings, args.questions, args.sortie)
    s = summary(cases)
    print()
    print(f"Rappel : {pct(s['found'], s['inside'])} · fidélité : {pct(s['cited'], s['inside'])} · "
          f"hors cours refusées : {pct(s['good_refusal'], s['outside'])}")
    print(f"Rapport : {md_path}")
    print(f"Détail  : {detail_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
