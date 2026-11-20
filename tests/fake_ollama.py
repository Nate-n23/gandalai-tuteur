"""Faux serveur Ollama pour tester le tuteur sans modèle (python tests/fake_ollama.py 11999).

Imite /api/tags, /api/embed et /api/chat (réponse en flux NDJSON). La réponse cite le premier extrait reçu.
"""
import hashlib
import json
import math
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = 256
# Pause entre deux mots de la réponse (secondes) : FAKE_OLLAMA_DELAY=0.3 simule une machine lente.
DELAY = float(os.getenv("FAKE_OLLAMA_DELAY", "0.01"))
# FAKE_OLLAMA_BAD_CITE=1 ajoute un renvoi vers une page inventée, pour voir le contrôle des citations.
BAD_CITE = os.getenv("FAKE_OLLAMA_BAD_CITE", "") == "1"


def vec(text: str) -> list[float]:
    v = [0.0] * DIM
    for word in re.findall(r"\w+", text.lower()):
        if len(word) >= 3:
            v[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code: int, data: dict) -> None:
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tags":
            return self._json(200, {"models": [{"name": "qwen3:4b"}, {"name": "bge-m3:latest"}]})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/api/embed":
            inputs = data["input"] if isinstance(data["input"], list) else [data["input"]]
            return self._json(200, {"embeddings": [vec(t) for t in inputs]})
        if self.path == "/api/chat":
            prompt = data["messages"][-1]["content"]
            labels = re.findall(r"\[Extrait \d+ — ([^\]]+)\]", prompt)
            question = prompt.rsplit("Question de l'étudiant :", 1)[-1].strip()
            first = labels[0] if labels else "p. 1"
            second = labels[1] if len(labels) > 1 else first
            answer = (
                f"Voici ce que dit le cours sur « {question} ».\n\n"
                f"**OSPF** est un protocole de routage à état de liens [{first}]. Chaque routeur :\n\n"
                f"1. échange des annonces d'état de liens avec ses voisins ;\n"
                f"2. construit une carte complète du réseau [{first}] ;\n"
                f"3. calcule les plus courts chemins avec l'algorithme de **Dijkstra** [{second}].\n\n"
                f"Pour aller plus loin, relisez la partie sur les aires OSPF [{second}]."
            )
            if BAD_CITE:
                answer += " Voir aussi l'annexe [p. 999]."
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            try:
                for word in re.findall(r"\S+\s*", answer):
                    line = json.dumps({"message": {"role": "assistant", "content": word}, "done": False}) + "\n"
                    self.wfile.write(line.encode())
                    self.wfile.flush()
                    time.sleep(DELAY)
                self.wfile.write((json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}) + "\n").encode())
            except (BrokenPipeError, ConnectionResetError):
                print("réponse interrompue par le client", file=sys.stderr, flush=True)
            return
        self._json(404, {"error": "not found"})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 11999
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
