"""Client Ollama : vecteurs (embeddings) et réponses en flux continu."""
import json
import logging
from typing import AsyncIterator

import httpx

from .config import Settings

log = logging.getLogger("tuteur.llm")


class LLMUnavailable(Exception):
    """Le serveur de modèles ne répond pas ou renvoie une erreur."""


def _full_name(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


class ThinkFilter:
    """Retire les blocs <think>...</think> que certains modèles (Qwen3) écrivent avant la réponse."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.buffer = ""
        self.inside = False

    def feed(self, text: str) -> str:
        self.buffer += text
        out = []
        while self.buffer:
            if self.inside:
                idx = self.buffer.find(self.CLOSE)
                if idx < 0:
                    # garde la fin au cas où la balise fermante serait coupée en deux
                    self.buffer = self.buffer[-(len(self.CLOSE) - 1):]
                    break
                self.buffer = self.buffer[idx + len(self.CLOSE):]
                self.inside = False
            else:
                idx = self.buffer.find(self.OPEN)
                if idx < 0:
                    keep = 0
                    for k in range(len(self.OPEN) - 1, 0, -1):
                        if self.buffer.endswith(self.OPEN[:k]):
                            keep = k
                            break
                    out.append(self.buffer[: len(self.buffer) - keep])
                    self.buffer = self.buffer[len(self.buffer) - keep:]
                    break
                out.append(self.buffer[:idx])
                self.buffer = self.buffer[idx + len(self.OPEN):]
                self.inside = True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self.inside else self.buffer
        self.buffer = ""
        return rest


class OllamaClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self.url = settings.ollama_url

    # --- état -------------------------------------------------------------
    async def status(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(f"{self.url}/api/tags")
                r.raise_for_status()
                names = {m.get("name", "") for m in r.json().get("models", [])}
        except Exception as exc:
            return {"reachable": False, "error": str(exc)}
        return {
            "reachable": True,
            "chat_model_ready": _full_name(self.s.chat_model) in names,
            "embed_model_ready": _full_name(self.s.embed_model) in names,
            "models": sorted(names),
        }

    # --- vecteurs ---------------------------------------------------------
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Version synchrone, utilisée par le traitement des cours en arrière-plan."""
        vectors: list[list[float]] = []
        with httpx.Client(timeout=self.s.llm_timeout) as client:
            for i in range(0, len(texts), self.s.embed_batch):
                batch = texts[i: i + self.s.embed_batch]
                vectors.extend(self._post_embed(client, batch))
        return vectors

    def _post_embed(self, client: httpx.Client, batch: list[str]) -> list[list[float]]:
        try:
            r = client.post(f"{self.url}/api/embed", json={"model": self.s.embed_model, "input": batch})
        except httpx.HTTPError as exc:
            raise LLMUnavailable("Le serveur de modèles (Ollama) ne répond pas.") from exc
        if r.status_code != 200:
            raise LLMUnavailable(f"Ollama a refusé le calcul des vecteurs : {r.text[:200]}")
        return r.json()["embeddings"]

    async def aembed(self, texts: list[str]) -> list[list[float]]:
        try:
            async with httpx.AsyncClient(timeout=self.s.llm_timeout) as client:
                r = await client.post(f"{self.url}/api/embed", json={"model": self.s.embed_model, "input": texts})
        except httpx.HTTPError as exc:
            raise LLMUnavailable("Le serveur de modèles (Ollama) ne répond pas.") from exc
        if r.status_code != 200:
            raise LLMUnavailable(f"Ollama a refusé le calcul des vecteurs : {r.text[:200]}")
        return r.json()["embeddings"]

    # --- réponses ---------------------------------------------------------
    async def chat_stream(self, messages: list[dict]) -> AsyncIterator[str]:
        payload = {
            "model": self.s.chat_model,
            "messages": messages,
            "stream": True,
            "options": {"temperature": self.s.temperature, "num_ctx": self.s.num_ctx},
        }
        if self.s.disable_thinking:
            payload["think"] = False
        think_filter = ThinkFilter()
        timeout = httpx.Timeout(self.s.llm_timeout, connect=10)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                for attempt in range(2):
                    async with client.stream("POST", f"{self.url}/api/chat", json=payload) as r:
                        if r.status_code != 200:
                            body = (await r.aread()).decode(errors="replace")
                            # Anciennes versions d'Ollama ou modèle sans mode « réflexion » : on réessaie sans.
                            if attempt == 0 and "think" in payload and "think" in body.lower():
                                payload.pop("think")
                                continue
                            raise LLMUnavailable(f"Ollama a renvoyé une erreur : {body[:200]}")
                        async for line in r.aiter_lines():
                            if not line.strip():
                                continue
                            data = json.loads(line)
                            if data.get("error"):
                                raise LLMUnavailable(f"Ollama : {data['error']}")
                            piece = data.get("message", {}).get("content", "")
                            if piece:
                                visible = think_filter.feed(piece)
                                if visible:
                                    yield visible
                            if data.get("done"):
                                break
                        rest = think_filter.flush()
                        if rest:
                            yield rest
                        return
        except httpx.HTTPError as exc:
            raise LLMUnavailable("Le serveur de modèles (Ollama) ne répond pas.") from exc
