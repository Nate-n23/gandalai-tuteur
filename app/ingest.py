"""Traitement des cours en arrière-plan : un cours à la fois, pour ne pas saturer la machine."""
import logging
import queue
import threading

from .chunking import split_text
from .config import Settings
from .db import Database
from .extract import ExtractionError, extract_segments
from .llm import LLMUnavailable
from .store import VectorStore

log = logging.getLogger("tuteur.ingest")

# Sous ce nombre de caractères lisibles, on considère que le fichier est un scan.
MIN_TEXT_CHARS = 200


class IngestWorker:
    def __init__(self, db: Database, store: VectorStore, llm, settings: Settings):
        self.db = db
        self.store = store
        self.llm = llm
        self.s = settings
        self.queue: "queue.Queue[str | None]" = queue.Queue()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        # Reprend les cours interrompus par un redémarrage.
        for course in self.db.list_courses_with_status(("queued", "processing")):
            self.db.update_course(course["id"], status="queued", progress=0)
            self.queue.put(course["id"])
        self.thread = threading.Thread(target=self._run, name="ingest", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.queue.put(None)

    def submit(self, course_id: str) -> None:
        self.queue.put(course_id)

    def wait_idle(self) -> None:
        """Utilisé par les tests : attend que la file soit vide."""
        self.queue.join()

    def _run(self) -> None:
        while True:
            course_id = self.queue.get()
            try:
                if course_id is None:
                    return
                self.process(course_id)
            except (ExtractionError, LLMUnavailable) as exc:
                log.warning("Cours %s en erreur : %s", course_id, exc)
                self.db.update_course(course_id, status="error", error=str(exc))
            except Exception as exc:  # noqa: BLE001
                log.exception("Erreur inattendue sur le cours %s", course_id)
                self.db.update_course(course_id, status="error",
                                      error=f"Erreur inattendue pendant le traitement : {exc}")
            finally:
                self.queue.task_done()

    def process(self, course_id: str) -> None:
        course = self.db.get_course(course_id)
        if not course:
            return
        self.db.update_course(course_id, status="processing", progress=5, error=None)
        path = self.s.uploads_dir / f"{course_id}.{course['ext']}"
        segments = extract_segments(path, course["ext"])

        readable = sum(len(seg.text.strip()) for seg in segments)
        if readable < MIN_TEXT_CHARS:
            raise ExtractionError(
                "Aucun texte lisible dans ce fichier. S'il s'agit d'un scan ou de photos, "
                "la lecture par OCR n'est pas encore disponible : déposez une version PDF avec du texte."
            )

        texts: list[str] = []
        payloads: list[dict] = []
        for seg in segments:
            for i, piece in enumerate(split_text(seg.text, self.s.chunk_chars, self.s.chunk_overlap)):
                texts.append(piece)
                payloads.append({
                    "user_id": str(course["user_id"]),
                    "course_id": course_id,
                    "kind": seg.kind,
                    "number": seg.number,
                    "chunk": i,
                    "text": piece,
                })
        self.db.update_course(course_id, progress=15, pages=len(segments))

        vectors: list[list[float]] = []
        batch = max(1, self.s.embed_batch)
        for start in range(0, len(texts), batch):
            # Le titre du cours est ajouté au texte encodé pour situer chaque morceau.
            to_embed = [f"{course['title']}\n{t}" for t in texts[start: start + batch]]
            vectors.extend(self.llm.embed(to_embed))
            done = min(len(texts), start + batch)
            self.db.update_course(course_id, progress=15 + int(80 * done / max(1, len(texts))))

        if vectors:
            self.store.ensure_collection(len(vectors[0]))
            self.store.add(vectors, payloads)
        self.db.update_course(course_id, status="ready", progress=100, chunks=len(texts))
        log.info("Cours %s prêt : %d segments, %d morceaux", course_id, len(segments), len(texts))
