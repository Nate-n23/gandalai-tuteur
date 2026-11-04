"""Tests de bout en bout avec un faux modèle (aucun Ollama nécessaire)."""
import hashlib
import json
import math
import re

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.chunking import split_text
from app.config import Settings
from app.llm import ThinkFilter
from app.main import create_app

PAGES = [
    "Chapitre 1. Le protocole TCP. TCP est un protocole de transport fiable orienté connexion. "
    "Il établit une connexion par une poignée de main en trois temps : SYN, SYN-ACK, ACK. " * 4,
    "Chapitre 2. Le routage OSPF. OSPF est un protocole de routage à état de liens. "
    "Chaque routeur construit la carte du réseau et calcule les plus courts chemins avec l'algorithme de Dijkstra. " * 4,
    "Chapitre 3. Le service DNS. Le DNS traduit un nom de domaine en adresse IP. "
    "La résolution passe par les serveurs racine, puis les serveurs de premier niveau. " * 4,
]


class FakeLLM:
    """Vecteurs par sac de mots haché ; réponse qui cite le premier extrait."""

    DIM = 256

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.DIM
        for word in re.findall(r"\w+", text.lower()):
            if len(word) < 3:
                continue
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            v[h % self.DIM] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed(self, texts):
        return [self._vec(t) for t in texts]

    async def aembed(self, texts):
        return self.embed(texts)

    async def status(self):
        return {"reachable": True, "chat_model_ready": True, "embed_model_ready": True, "models": []}

    async def chat_stream(self, messages):
        content = messages[-1]["content"]
        label = re.search(r"\[Extrait 1 — ([^\]]+)\]", content)
        for piece in ["Selon ", "le cours ", f"[{label.group(1) if label else '?'}]."]:
            yield piece


def make_pdf(path, pages):
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(50, 50, 550, 800), text, fontsize=10)
    doc.save(str(path))
    doc.close()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("QDRANT_URL", "")
    monkeypatch.setenv("CHUNK_CHARS", "400")
    monkeypatch.setenv("TOP_K", "3")
    app = create_app(Settings(), llm=FakeLLM())
    with TestClient(app) as c:
        c.app_state = app.state
        yield c


def register(client, name):
    r = client.post("/api/auth/register", json={"username": name, "password": "secret123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def upload(client, headers, path, name=None):
    with open(path, "rb") as f:
        return client.post("/api/courses", headers=headers, files={"file": (name or path.name, f)})


def parse_sse(body: str):
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_parcours_complet(client, tmp_path):
    pdf = tmp_path / "Reseaux_avances.pdf"
    make_pdf(pdf, PAGES)
    alice = register(client, "alice")

    r = upload(client, alice, pdf)
    assert r.status_code == 201, r.text
    course = r.json()
    assert course["title"] == "Reseaux avances"
    client.app_state.worker.wait_idle()

    course = client.get(f"/api/courses/{course['id']}", headers=alice).json()
    assert course["status"] == "ready", course
    assert course["pages"] == 3 and course["chunks"] >= 3 and course["progress"] == 100

    r = client.post(f"/api/courses/{course['id']}/ask", headers=alice,
                    json={"question": "Comment fonctionne le routage OSPF et Dijkstra ?"})
    assert r.status_code == 200
    events = parse_sse(r.text)
    assert events[0][0] == "sources"
    sources = events[0][1]
    best = max(sources, key=lambda s: s["score"])
    assert best["label"] == "p. 2"
    answer = "".join(d for e, d in events if e == "token")
    assert answer.startswith("Selon le cours [p.")
    assert events[-1][0] == "done"

    history = client.get(f"/api/courses/{course['id']}/messages", headers=alice).json()
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[1]["sources"]


def test_isolation_entre_etudiants(client, tmp_path):
    pdf = tmp_path / "cours.pdf"
    make_pdf(pdf, PAGES)
    alice, bob = register(client, "alice"), register(client, "bob")
    course = upload(client, alice, pdf).json()
    client.app_state.worker.wait_idle()

    assert client.get(f"/api/courses/{course['id']}", headers=bob).status_code == 404
    assert client.post(f"/api/courses/{course['id']}/ask", headers=bob,
                       json={"question": "OSPF ?"}).status_code == 404
    assert client.get("/api/courses", headers=bob).json() == []
    assert client.get("/api/courses").status_code == 401


def test_meme_fichier_depose_deux_fois(client, tmp_path):
    pdf = tmp_path / "cours.pdf"
    make_pdf(pdf, PAGES)
    alice = register(client, "alice")
    first = upload(client, alice, pdf).json()
    client.app_state.worker.wait_idle()
    second = upload(client, alice, pdf)
    assert second.status_code == 200 and second.json()["id"] == first["id"]


def test_scan_sans_texte(client, tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_pdf(pdf, ["", ""])
    alice = register(client, "alice")
    course = upload(client, alice, pdf).json()
    client.app_state.worker.wait_idle()
    course = client.get(f"/api/courses/{course['id']}", headers=alice).json()
    assert course["status"] == "error" and "scan" in course["error"]


def test_format_refuse_et_suppression(client, tmp_path):
    alice = register(client, "alice")
    bad = tmp_path / "image.png"
    bad.write_bytes(b"\x89PNG")
    assert upload(client, alice, bad).status_code == 415

    txt = tmp_path / "notes.txt"
    txt.write_text("\n\n".join(PAGES), encoding="utf-8")
    course = upload(client, alice, txt).json()
    client.app_state.worker.wait_idle()
    assert client.get(f"/api/courses/{course['id']}", headers=alice).json()["status"] == "ready"
    assert client.delete(f"/api/courses/{course['id']}", headers=alice).status_code == 200
    assert client.get("/api/courses", headers=alice).json() == []


def test_comptes(client):
    register(client, "alice")
    assert client.post("/api/auth/register", json={"username": "alice", "password": "secret123"}).status_code == 409
    assert client.post("/api/auth/register", json={"username": "a", "password": "secret123"}).status_code == 422
    assert client.post("/api/auth/login", json={"username": "alice", "password": "faux"}).status_code == 401
    ok = client.post("/api/auth/login", json={"username": "ALICE", "password": "secret123"})
    assert ok.status_code == 200


def test_filtre_think():
    f = ThinkFilter()
    out = "".join(f.feed(p) for p in ["<thi", "nk>je réfléchis</th", "ink>Bonjour", " <", "b>"]) + f.flush()
    assert out == "Bonjour <b>"


def test_decoupage():
    text = "Phrase numéro un. " * 200
    chunks = split_text(text, size=300, overlap=50)
    assert len(chunks) > 5
    assert all(len(c) <= 300 for c in chunks)
    assert split_text("   ") == []
