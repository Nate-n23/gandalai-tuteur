"""Tests de l'évaluation et des commandes d'administration."""
import time
from pathlib import Path

from app.config import Settings
from app.evaluation import parse_pages, read_cases, run, summary, write_report
from tests.test_pipeline import FakeLLM

EXEMPLE = Path(__file__).resolve().parent.parent / "evaluation" / "exemple.csv"


def test_lecture_des_pages_attendues():
    assert parse_pages("12") == [12]
    assert parse_pages("p. 12 et 13") == [12, 13]
    assert parse_pages("diapo 4") == [4]
    assert parse_pages("hors cours") == [] and parse_pages("") == []


def test_evaluation_de_bout_en_bout(tmp_path, monkeypatch):
    monkeypatch.setenv("QDRANT_URL", "")
    cases = read_cases(EXEMPLE)
    assert len(cases) == 9 and sum(1 for c in cases if not c.in_course) == 2
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    settings.max_questions_per_hour = 0
    courses = run(cases, settings, llm=FakeLLM(), log=lambda *_: None)
    s = summary(cases)
    assert s["inside"] == 7 and s["outside"] == 2 and s["errors"] == 0
    assert s["found"] == 7          # chaque bonne page est retrouvée sur ce petit cours
    assert all(c.duration_s > 0 for c in cases)
    md, detail = write_report(cases, courses, settings, EXEMPLE, tmp_path / "rapports")
    text = md.read_text(encoding="utf-8")
    assert "Bonne page parmi les passages retrouvés (rappel) | 100 % (7/7)" in text
    assert detail.read_text(encoding="utf-8-sig").startswith("cours;question;pages_attendues")


def test_administration(tmp_path, monkeypatch, capsys):
    from app import admin
    from app.auth import hash_password, verify_password
    from app.db import Database

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "sauvegardes"))
    monkeypatch.setenv("BACKUPS_TO_KEEP", "2")
    monkeypatch.setenv("QDRANT_URL", "")
    settings = Settings()
    settings.prepare_dirs()
    db = Database(settings.db_path)
    uid = db.create_user("alice", *hash_password("secret123"))
    db.create_course({"id": "c1", "user_id": uid, "title": "Cours", "filename": "c.pdf", "ext": "pdf",
                      "file_sha256": "x", "size_bytes": 1, "status": "ready"})
    (settings.uploads_dir / "c1.pdf").write_bytes(b"%PDF")

    assert admin.main(["mot-de-passe", "alice", "--mot-de-passe", "nouveau123"]) == 0
    user = Database(settings.db_path).get_user_by_name("alice")
    assert verify_password("nouveau123", user["pw_hash"], user["salt"])

    for _ in range(3):
        assert admin.main(["sauvegarder"]) == 0
        time.sleep(1.1)
    archives = sorted((tmp_path / "sauvegardes").glob("tuteur-*.tar.gz"))
    assert len(archives) == 2

    assert admin.main(["restaurer", str(archives[-1]), "--oui"]) == 0
    restored = Database(settings.db_path)
    assert restored.get_course("c1")["status"] == "queued"     # sera relu au démarrage
    assert (settings.uploads_dir / "c1.pdf").exists()

    assert admin.main(["supprimer-utilisateur", "alice", "--oui"]) == 0
    assert Database(settings.db_path).list_users() == []
    assert not (settings.uploads_dir / "c1.pdf").exists()
    assert "Aucun compte" in (admin.main(["utilisateurs"]) == 0 and capsys.readouterr().out)


def test_mise_a_jour_d_une_base_v1(tmp_path):
    """Une base créée par la version 1.0 reçoit les nouvelles colonnes sans perdre l'historique."""
    import sqlite3

    from app.db import Database

    path = tmp_path / "tuteur.sqlite3"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, course_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, sources TEXT, created_at REAL NOT NULL);
        INSERT INTO messages (course_id, user_id, role, content, created_at) VALUES ('c1', 1, 'user', 'Q', 1.0);
    """)
    old.commit()
    old.close()
    db = Database(path)
    db.add_message("c1", 1, "assistant", "R", status="done", duration_ms=1200)
    rows = db.list_messages("c1")
    assert [(r["content"], r["status"]) for r in rows] == [("Q", None), ("R", "done")]
