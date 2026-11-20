"""Tests de bout en bout avec un faux modèle (aucun Ollama nécessaire)."""
import asyncio
import hashlib
import json
import math
import re
import threading
import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.answering import AnswerQueue
from app.chunking import split_text
from app.config import Settings
from app.llm import ThinkFilter
from app.main import create_app
from app.rag import check_citations, recent_turns, strip_citations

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

    def __init__(self):
        self.delay = 0.0        # pause entre deux morceaux de réponse (tests d'arrêt et de file d'attente)
        self.pieces = 3         # nombre de morceaux quand delay > 0
        self.last_messages = []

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
        self.last_messages = messages
        content = messages[-1]["content"]
        label = re.search(r"\[Extrait 1 — ([^\]]+)\]", content)
        if self.delay:
            for i in range(self.pieces):
                await asyncio.sleep(self.delay)
                yield f"mot{i} "
            return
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
    llm = FakeLLM()
    app = create_app(Settings(), llm=llm)
    with TestClient(app) as c:
        c.app_state = app.state
        c.app_state_llm = llm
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
        if block.startswith(":"):
            continue  # commentaire envoyé pendant l'attente
        lines = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def ready_course(client, headers, tmp_path, name="cours.pdf"):
    pdf = tmp_path / name
    make_pdf(pdf, PAGES)
    course = upload(client, headers, pdf).json()
    client.app_state.worker.wait_idle()
    return course["id"]


def ask(client, headers, course_id, question, **extra):
    r = client.post(f"/api/courses/{course_id}/ask", headers=headers, json={"question": question, **extra})
    return r, (parse_sse(r.text) if r.status_code == 200 else [])


def wait_until(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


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


def test_question_de_suivi(client, tmp_path):
    alice = register(client, "alice")
    course_id = ready_course(client, alice, tmp_path)
    llm = client.app_state_llm
    ask(client, alice, course_id, "Comment fonctionne le routage OSPF ?")

    _, events = ask(client, alice, course_id, "Et ensuite ?")
    # Le modèle reçoit l'échange précédent, sans ses renvois de pages.
    roles = [m["role"] for m in llm.last_messages]
    assert roles == ["system", "user", "assistant", "user"]
    assert llm.last_messages[1]["content"] == "Comment fonctionne le routage OSPF ?"
    assert "[p." not in llm.last_messages[2]["content"]
    # La recherche tient compte de la question précédente : la page sur OSPF ressort.
    sources = events[0][1]
    assert max(sources, key=lambda s: s["score"])["label"] == "p. 2"

    ask(client, alice, course_id, "Et ensuite ?", with_history=False)
    assert [m["role"] for m in llm.last_messages] == ["system", "user"]


def test_controle_des_citations():
    sources = [{"kind": "page", "number": 2}, {"kind": "page", "number": 4}]
    text = "OSPF [p. 2]. Dijkstra [p. 9]. Les deux [p. 2, p. 9]. Plage [p. 4-6]."
    cleaned, removed, kept = check_citations(text, sources)
    assert cleaned == "OSPF [p. 2]. Dijkstra. Les deux [p. 2]. Plage [p. 4]."
    assert (removed, kept) == (3, 3)

    slides = [{"kind": "slide", "number": 3}]
    assert check_citations("Vu [diapo 3] et [diapo 8].", slides) == ("Vu [diapo 3] et.", 1, 1)
    assert strip_citations("Réponse [p. 3] finale [p. 4, p. 5].") == "Réponse finale."

    history = recent_turns([
        {"role": "user", "content": "Q1"}, {"role": "assistant", "content": "R1 [p. 2]", "status": "done"},
        {"role": "user", "content": "Q2"}, {"role": "assistant", "content": "R2", "status": "stopped"},
        {"role": "user", "content": "Q3"}, {"role": "assistant", "content": "R3", "status": None},
    ], turns=2)
    assert history == [{"question": "Q1", "answer": "R1"}, {"question": "Q3", "answer": "R3"}]


def test_file_attente():
    async def scenario():
        q = AnswerQueue(slots=1)
        t1, t2, t3 = q.join(), q.join(), q.join()
        assert [a async for a in q.wait_turn(t1)] == []   # place libre : passe tout de suite
        positions = {t2: [], t3: []}

        async def waiter(t):
            async for ahead in q.wait_turn(t):
                positions[t].append(ahead)

        tasks = [asyncio.create_task(waiter(t2)), asyncio.create_task(waiter(t3))]
        await asyncio.sleep(0.01)
        assert positions == {t2: [1], t3: [2]}
        q.leave(t1)
        await asyncio.wait_for(tasks[0], 1)
        await asyncio.sleep(0.01)
        assert positions[t3] == [2, 1]
        q.leave(t2)
        await asyncio.wait_for(tasks[1], 1)
        q.leave(t3)
        assert q.snapshot() == {"slots": 1, "active": 0, "waiting": 0}

    asyncio.run(scenario())


def test_arreter_une_reponse(client, tmp_path):
    alice = register(client, "alice")
    course_id = ready_course(client, alice, tmp_path)
    llm = client.app_state_llm
    llm.delay, llm.pieces = 0.1, 200
    result = {}
    thread = threading.Thread(target=lambda: result.update(r=ask(client, alice, course_id, "OSPF ?")))
    thread.start()
    assert wait_until(lambda: client.app_state.running)
    time.sleep(0.3)

    # Une seule question à la fois par étudiant.
    second, _ = ask(client, alice, course_id, "DNS ?")
    assert second.status_code == 409

    assert client.post(f"/api/courses/{course_id}/stop", headers=alice).json() == {"stopped": True}
    thread.join(5)
    assert not thread.is_alive()
    events = [e for e, _ in result["r"][1]]
    assert "stopped" in events and "done" not in events
    history = client.get(f"/api/courses/{course_id}/messages", headers=alice).json()
    assert history[-1]["status"] == "stopped"
    assert history[-1]["content"].endswith("*Réponse arrêtée.*")
    assert client.app_state.answers.snapshot()["active"] == 0


def test_file_attente_entre_etudiants(client, tmp_path):
    alice, bob = register(client, "alice"), register(client, "bob")
    course_a = ready_course(client, alice, tmp_path, "a.pdf")
    course_b = ready_course(client, bob, tmp_path, "b.pdf")
    llm = client.app_state_llm
    llm.delay, llm.pieces = 0.05, 10
    results = {}
    t1 = threading.Thread(target=lambda: results.update(a=ask(client, alice, course_a, "OSPF ?")))
    t1.start()
    assert wait_until(lambda: client.app_state.answers.snapshot()["active"] == 1)
    results["b"] = ask(client, bob, course_b, "DNS ?")
    t1.join(5)
    queue_events = [d for e, d in results["b"][1] if e == "queue"]
    assert queue_events and queue_events[0]["ahead"] == 1
    assert [e for e, _ in results["b"][1]][-1] == "done"


def test_quota_de_questions(client, tmp_path):
    alice = register(client, "alice")
    course_id = ready_course(client, alice, tmp_path)
    client.app_state.settings.max_questions_per_hour = 2
    assert ask(client, alice, course_id, "OSPF ?")[0].status_code == 200
    assert ask(client, alice, course_id, "DNS ?")[0].status_code == 200
    third, _ = ask(client, alice, course_id, "TCP ?")
    assert third.status_code == 429 and "Réessayez dans" in third.json()["detail"]
