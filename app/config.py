"""Configuration du tuteur, lue depuis les variables d'environnement (fichier .env)."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _str(name: str, default: str) -> str:
    """Une variable vide (par exemple « DATA_DIR= » dans .env) vaut la valeur par défaut."""
    value = os.getenv(name)
    return default if value is None or value.strip() == "" else value.strip()


def _int(name: str, default: int) -> int:
    return int(_str(name, str(default)))


def _float(name: str, default: float) -> float:
    return float(_str(name, str(default)))


def _bool(name: str, default: bool) -> bool:
    return _str(name, str(default)).lower() in ("1", "true", "yes", "oui", "on")


@dataclass
class Settings:
    # Serveur web
    host: str = field(default_factory=lambda: _str("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _int("PORT", 8001))
    data_dir: Path = field(default_factory=lambda: Path(_str("DATA_DIR", str(BASE_DIR / "data"))))

    # Ollama : un seul serveur pour les vecteurs et les réponses
    ollama_url: str = field(default_factory=lambda: _str("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"))
    chat_model: str = field(default_factory=lambda: _str("CHAT_MODEL", "qwen3:4b"))
    embed_model: str = field(default_factory=lambda: _str("EMBED_MODEL", "bge-m3"))
    disable_thinking: bool = field(default_factory=lambda: _bool("DISABLE_THINKING", True))
    num_ctx: int = field(default_factory=lambda: _int("NUM_CTX", 4096))
    temperature: float = field(default_factory=lambda: _float("TEMPERATURE", 0.2))
    llm_timeout: float = field(default_factory=lambda: _float("LLM_TIMEOUT", 600))

    # Recherche et découpage
    top_k: int = field(default_factory=lambda: _int("TOP_K", 5))
    chunk_chars: int = field(default_factory=lambda: _int("CHUNK_CHARS", 1000))
    chunk_overlap: int = field(default_factory=lambda: _int("CHUNK_OVERLAP", 150))
    embed_batch: int = field(default_factory=lambda: _int("EMBED_BATCH", 16))

    # Base vectorielle : vide = Qdrant embarqué (fichiers dans DATA_DIR/qdrant)
    qdrant_url: str = field(default_factory=lambda: _str("QDRANT_URL", ""))
    collection: str = field(default_factory=lambda: _str("QDRANT_COLLECTION", "tuteur_chunks"))

    # Conversation : nombre d'échanges précédents donnés au modèle pour comprendre une question de suivi.
    history_turns: int = field(default_factory=lambda: _int("HISTORY_TURNS", 2))

    # Réponses rédigées en même temps ; les autres questions attendent leur tour.
    max_parallel_answers: int = field(default_factory=lambda: _int("MAX_PARALLEL_ANSWERS", 1))

    # Limites
    max_upload_mb: int = field(default_factory=lambda: _int("MAX_UPLOAD_MB", 40))
    max_courses_per_user: int = field(default_factory=lambda: _int("MAX_COURSES_PER_USER", 10))
    max_questions_per_hour: int = field(default_factory=lambda: _int("MAX_QUESTIONS_PER_HOUR", 40))
    allow_registration: bool = field(default_factory=lambda: _bool("ALLOW_REGISTRATION", True))
    session_days: int = field(default_factory=lambda: _int("SESSION_DAYS", 30))

    # Sauvegardes : vide = dossier sauvegardes/ à côté du code.
    backup_dir: Path = field(default_factory=lambda: Path(_str("BACKUP_DIR", str(BASE_DIR / "sauvegardes"))))
    backups_to_keep: int = field(default_factory=lambda: _int("BACKUPS_TO_KEEP", 7))

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "tuteur.sqlite3"

    def prepare_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
