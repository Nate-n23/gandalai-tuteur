"""Stockage SQLite : comptes, sessions, cours et historique des questions."""
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    ext TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    pages INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_courses_user ON courses(user_id);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    sources TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_course ON messages(course_id);
"""

COURSE_FIELDS = (
    "id, user_id, title, filename, ext, file_sha256, size_bytes, status, progress, "
    "error, pages, chunks, created_at, updated_at"
)


class Database:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def _one(self, sql: str, params: tuple = ()) -> dict | None:
        with self.lock:
            row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # Comptes
    def create_user(self, username: str, pw_hash: str, salt: str) -> int:
        cur = self._exec(
            "INSERT INTO users (username, pw_hash, salt, created_at) VALUES (?, ?, ?, ?)",
            (username, pw_hash, salt, time.time()),
        )
        return int(cur.lastrowid)

    def get_user_by_name(self, username: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE username = ?", (username,))

    def get_user(self, user_id: int) -> dict | None:
        return self._one("SELECT id, username, created_at FROM users WHERE id = ?", (user_id,))

    # Sessions
    def create_session(self, token: str, user_id: int) -> None:
        self._exec(
            "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, time.time()),
        )

    def get_session(self, token: str) -> dict | None:
        return self._one("SELECT * FROM sessions WHERE token = ?", (token,))

    def delete_session(self, token: str) -> None:
        self._exec("DELETE FROM sessions WHERE token = ?", (token,))

    # Cours
    def create_course(self, course: dict[str, Any]) -> None:
        now = time.time()
        self._exec(
            "INSERT INTO courses (id, user_id, title, filename, ext, file_sha256, size_bytes, status, "
            "progress, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (
                course["id"], course["user_id"], course["title"], course["filename"], course["ext"],
                course["file_sha256"], course["size_bytes"], course["status"], now, now,
            ),
        )

    def get_course(self, course_id: str) -> dict | None:
        return self._one(f"SELECT {COURSE_FIELDS} FROM courses WHERE id = ?", (course_id,))

    def find_course_by_hash(self, user_id: int, sha: str) -> dict | None:
        return self._one(
            f"SELECT {COURSE_FIELDS} FROM courses WHERE user_id = ? AND file_sha256 = ? AND status != 'error'",
            (user_id, sha),
        )

    def list_courses(self, user_id: int) -> list[dict]:
        return self._all(
            f"SELECT {COURSE_FIELDS} FROM courses WHERE user_id = ? ORDER BY created_at DESC", (user_id,)
        )

    def count_courses(self, user_id: int) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM courses WHERE user_id = ?", (user_id,))
        return int(row["n"]) if row else 0

    def list_courses_with_status(self, statuses: tuple[str, ...]) -> list[dict]:
        marks = ",".join("?" for _ in statuses)
        return self._all(
            f"SELECT {COURSE_FIELDS} FROM courses WHERE status IN ({marks}) ORDER BY created_at", statuses
        )

    def update_course(self, course_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE courses SET {cols} WHERE id = ?", (*fields.values(), course_id))

    def delete_course(self, course_id: str) -> None:
        self._exec("DELETE FROM courses WHERE id = ?", (course_id,))

    # Historique
    def add_message(self, course_id: str, user_id: int, role: str, content: str,
                    sources: list | None = None) -> int:
        cur = self._exec(
            "INSERT INTO messages (course_id, user_id, role, content, sources, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (course_id, user_id, role, content, json.dumps(sources, ensure_ascii=False) if sources else None,
             time.time()),
        )
        return int(cur.lastrowid)

    def list_messages(self, course_id: str) -> list[dict]:
        rows = self._all(
            "SELECT id, role, content, sources, created_at FROM messages WHERE course_id = ? ORDER BY id",
            (course_id,),
        )
        for r in rows:
            r["sources"] = json.loads(r["sources"]) if r["sources"] else []
        return rows
