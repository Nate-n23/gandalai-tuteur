"""Base vectorielle Qdrant : un seul espace de stockage, filtré par étudiant et par cours."""
import logging
import threading
import uuid

from qdrant_client import QdrantClient, models

from .config import Settings

log = logging.getLogger("tuteur.store")


class VectorStore:
    def __init__(self, settings: Settings):
        if settings.qdrant_url:
            self.client = QdrantClient(url=settings.qdrant_url)
            self.local = False
        else:
            # Mode embarqué : aucun serveur à installer, les données vont dans DATA_DIR/qdrant.
            self.client = QdrantClient(path=str(settings.data_dir / "qdrant"))
            self.local = True
        self.collection = settings.collection
        # Le mode embarqué n'accepte pas les accès simultanés : on les met en file.
        self.lock = threading.Lock()

    def _exists(self) -> bool:
        return self.client.collection_exists(self.collection)

    def ensure_collection(self, dim: int) -> None:
        with self.lock:
            if self._exists():
                return
            self.client.create_collection(
                self.collection,
                vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE),
            )
            if not self.local:
                for key in ("user_id", "course_id"):
                    self.client.create_payload_index(self.collection, key, models.PayloadSchemaType.KEYWORD)

    def add(self, vectors: list[list[float]], payloads: list[dict]) -> None:
        points = [
            models.PointStruct(id=str(uuid.uuid4()), vector=v, payload=p) for v, p in zip(vectors, payloads)
        ]
        with self.lock:
            for i in range(0, len(points), 256):
                self.client.upsert(self.collection, points=points[i: i + 256])

    @staticmethod
    def _filter(user_id: int, course_id: str) -> models.Filter:
        return models.Filter(must=[
            models.FieldCondition(key="user_id", match=models.MatchValue(value=str(user_id))),
            models.FieldCondition(key="course_id", match=models.MatchValue(value=course_id)),
        ])

    def search(self, vector: list[float], user_id: int, course_id: str, limit: int) -> list[dict]:
        with self.lock:
            if not self._exists():
                return []
            res = self.client.query_points(
                self.collection, query=vector, query_filter=self._filter(user_id, course_id),
                limit=limit, with_payload=True,
            )
        return [{"score": float(p.score), **(p.payload or {})} for p in res.points]

    def delete_course(self, user_id: int, course_id: str) -> None:
        with self.lock:
            if not self._exists():
                return
            self.client.delete(
                self.collection,
                points_selector=models.FilterSelector(filter=self._filter(user_id, course_id)),
            )

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass
