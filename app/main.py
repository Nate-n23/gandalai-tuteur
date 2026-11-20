"""API du tuteur GANDAL et service de l'interface web."""
import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .answering import AnswerQueue
from .auth import check_password, check_username, hash_password, new_token, session_expired, verify_password
from .config import BASE_DIR, Settings
from .db import Database
from .extract import ALLOWED_EXTENSIONS
from .ingest import IngestWorker
from .llm import LLMUnavailable, OllamaClient
from .rag import (
    build_messages, check_citations, is_refusal, order_by_location, recent_turns, select_top, source_from_hit,
)
from .store import VectorStore

log = logging.getLogger("tuteur")
WEB_DIR = BASE_DIR / "web"


class Credentials(BaseModel):
    username: str
    password: str


class Question(BaseModel):
    question: str
    # False : la question est traitée seule, sans les échanges précédents (utilisé par l'évaluation).
    with_history: bool = True


# Pendant l'attente, un commentaire SSE est envoyé à cet intervalle (secondes) : il garde la connexion
# ouverte et permet de remarquer qu'un étudiant a fermé la page.
HEARTBEAT_SECONDS = 3.0


def course_view(c: dict) -> dict:
    return {
        "id": c["id"], "title": c["title"], "filename": c["filename"], "ext": c["ext"],
        "size_bytes": c["size_bytes"], "status": c["status"], "progress": c["progress"],
        "error": c["error"], "pages": c["pages"], "chunks": c["chunks"],
        "created_at": c["created_at"], "updated_at": c["updated_at"],
    }


def title_from_filename(name: str) -> str:
    stem = Path(name).stem
    stem = re.sub(r"[_]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem[:120] or "Cours sans titre"


def sse(event: str, data) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def create_app(settings: Settings | None = None, llm=None) -> FastAPI:
    settings = settings or Settings()
    settings.prepare_dirs()
    db = Database(settings.db_path)
    store = VectorStore(settings)
    llm = llm or OllamaClient(settings)
    worker = IngestWorker(db, store, llm, settings)
    answers = AnswerQueue(settings.max_parallel_answers)
    # Question en cours pour chaque étudiant : (identifiant du cours, tâche qui rédige la réponse).
    running: dict[int, tuple[str, asyncio.Task]] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker.start()
        log.info("Tuteur prêt sur le port %s (modèle %s, vecteurs %s)",
                 settings.port, settings.chat_model, settings.embed_model)
        yield
        worker.stop()
        store.close()

    app = FastAPI(title="GANDAL · Tuteur", version=__version__, lifespan=lifespan)
    app.state.settings, app.state.db, app.state.store, app.state.worker = settings, db, store, worker
    app.state.answers, app.state.running = answers, running

    # --- authentification -------------------------------------------------
    def current_user(authorization: str | None = Header(default=None)) -> dict:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(401, "Connectez-vous pour continuer.")
        token = authorization.split(" ", 1)[1].strip()
        session = db.get_session(token)
        if not session or session_expired(session["created_at"], settings.session_days):
            raise HTTPException(401, "Votre session a expiré : reconnectez-vous.")
        user = db.get_user(session["user_id"])
        if not user:
            raise HTTPException(401, "Compte introuvable : reconnectez-vous.")
        user["token"] = token
        return user

    def own_course(course_id: str, user: dict) -> dict:
        course = db.get_course(course_id)
        if not course or course["user_id"] != user["id"]:
            raise HTTPException(404, "Ce cours n'existe pas ou ne vous appartient pas.")
        return course

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    # --- état ---------------------------------------------------------------
    @app.get("/api/health")
    async def health():
        ollama = await llm.status()
        ok = ollama.get("reachable") and ollama.get("chat_model_ready") and ollama.get("embed_model_ready")
        return {
            "status": "ok" if ok else "degraded",
            "version": __version__,
            "chat_model": settings.chat_model,
            "embed_model": settings.embed_model,
            "ollama": ollama,
            "vector_store": "qdrant-serveur" if settings.qdrant_url else "qdrant-embarque",
            "answers": answers.snapshot(),
        }

    @app.get("/api/config")
    async def public_config():
        return {
            "allow_registration": settings.allow_registration,
            "max_upload_mb": settings.max_upload_mb,
            "max_courses_per_user": settings.max_courses_per_user,
            "extensions": sorted(ALLOWED_EXTENSIONS),
            "chat_model": settings.chat_model,
            "version": __version__,
        }

    # --- comptes ----------------------------------------------------------
    @app.post("/api/auth/register")
    async def register(body: Credentials):
        if not settings.allow_registration:
            raise HTTPException(403, "La création de compte est fermée. Demandez un compte à l'équipe IA.")
        username = body.username.strip()
        for problem in (check_username(username), check_password(body.password)):
            if problem:
                raise HTTPException(422, problem)
        if db.get_user_by_name(username):
            raise HTTPException(409, "Ce nom d'utilisateur est déjà pris. Choisissez-en un autre.")
        pw_hash, salt = hash_password(body.password)
        user_id = db.create_user(username, pw_hash, salt)
        token = new_token()
        db.create_session(token, user_id)
        return {"token": token, "username": username}

    @app.post("/api/auth/login")
    async def login(body: Credentials):
        user = db.get_user_by_name(body.username.strip())
        if not user or not verify_password(body.password, user["pw_hash"], user["salt"]):
            raise HTTPException(401, "Nom d'utilisateur ou mot de passe incorrect.")
        token = new_token()
        db.create_session(token, user["id"])
        return {"token": token, "username": user["username"]}

    @app.post("/api/auth/logout")
    async def logout(user: dict = Depends(current_user)):
        db.delete_session(user["token"])
        return {"ok": True}

    @app.get("/api/me")
    async def me(user: dict = Depends(current_user)):
        return {"id": user["id"], "username": user["username"]}

    # --- cours ------------------------------------------------------------
    @app.get("/api/courses")
    async def list_courses(user: dict = Depends(current_user)):
        return [course_view(c) for c in db.list_courses(user["id"])]

    @app.post("/api/courses", status_code=201)
    async def upload_course(file: UploadFile = File(...), user: dict = Depends(current_user)):
        filename = Path(file.filename or "cours").name
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                415, "Format non pris en charge. Formats acceptés : PDF, PowerPoint (.pptx), Word (.docx), texte."
            )
        if db.count_courses(user["id"]) >= settings.max_courses_per_user:
            raise HTTPException(
                409, f"Vous avez atteint la limite de {settings.max_courses_per_user} cours. "
                     "Supprimez un cours pour en déposer un nouveau."
            )
        course_id = uuid.uuid4().hex
        dest = settings.uploads_dir / f"{course_id}.{ext}"
        limit = settings.max_upload_mb * 1024 * 1024
        sha = hashlib.sha256()
        size = 0
        with dest.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    out.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(413, f"Fichier trop lourd : {settings.max_upload_mb} Mo au maximum.")
                sha.update(chunk)
                out.write(chunk)
        if size == 0:
            dest.unlink(missing_ok=True)
            raise HTTPException(422, "Le fichier est vide.")
        digest = sha.hexdigest()
        existing = db.find_course_by_hash(user["id"], digest)
        if existing:
            dest.unlink(missing_ok=True)
            return JSONResponse(course_view(existing), status_code=200)
        db.create_course({
            "id": course_id, "user_id": user["id"], "title": title_from_filename(filename),
            "filename": filename, "ext": ext, "file_sha256": digest, "size_bytes": size, "status": "queued",
        })
        worker.submit(course_id)
        return course_view(db.get_course(course_id))

    @app.get("/api/courses/{course_id}")
    async def get_course(course_id: str, user: dict = Depends(current_user)):
        return course_view(own_course(course_id, user))

    @app.delete("/api/courses/{course_id}")
    async def delete_course(course_id: str, user: dict = Depends(current_user)):
        course = own_course(course_id, user)
        if course["status"] == "processing":
            raise HTTPException(409, "Ce cours est en cours de traitement. Réessayez dans quelques instants.")
        await run_in_threadpool(store.delete_course, user["id"], course_id)
        (settings.uploads_dir / f"{course_id}.{course['ext']}").unlink(missing_ok=True)
        db.delete_course(course_id)
        return {"ok": True}

    @app.get("/api/courses/{course_id}/messages")
    async def list_messages(course_id: str, user: dict = Depends(current_user)):
        own_course(course_id, user)
        return db.list_messages(course_id)

    # --- questions ----------------------------------------------------------
    def check_quota(user_id: int) -> None:
        limit = settings.max_questions_per_hour
        if limit <= 0:
            return
        recent = db.questions_since(user_id, time.time() - 3600)
        if len(recent) < limit:
            return
        wait_min = max(1, int((recent[0] + 3600 - time.time()) // 60) + 1)
        raise HTTPException(
            429, f"Vous avez posé {limit} questions en une heure, le maximum. "
                 f"Réessayez dans {wait_min} min."
        )

    async def search(question: str, history: list[dict], user_id: int, course_id: str) -> list[dict]:
        # Pour une question de suivi (« et la suivante ? »), on cherche aussi avec la question précédente.
        queries = [question]
        if history:
            queries.append(f"{history[-1]['question']}\n{question}")
        vectors = await llm.aembed(queries)
        hits: list[dict] = []
        for vector in vectors:
            hits += await run_in_threadpool(store.search, vector, user_id, course_id, settings.top_k)
        return order_by_location([source_from_hit(h) for h in select_top(hits, settings.top_k)])

    async def answer_job(course: dict, user_id: int, question: str, history: list[dict],
                         out: asyncio.Queue) -> None:
        course_id = course["id"]
        started = time.monotonic()
        parts: list[str] = []
        sources: list[dict] = []
        outcome = "error"
        ticket = None
        first_token_ms = None
        db.add_message(course_id, user_id, "user", question)
        try:
            sources = await search(question, history, user_id, course_id)
            out.put_nowait(("sources", sources))
            ticket = answers.join()
            async for ahead in answers.wait_turn(ticket):
                out.put_nowait(("queue", {"ahead": ahead}))
            out.put_nowait(("writing", {}))
            messages = build_messages(course["title"], question, sources, history)
            async for piece in llm.chat_stream(messages):
                if first_token_ms is None:
                    first_token_ms = int((time.monotonic() - started) * 1000)
                parts.append(piece)
                out.put_nowait(("token", piece))
            answer = "".join(parts).strip()
            cleaned, removed, kept = check_citations(answer, sources)
            if cleaned != answer:
                out.put_nowait(("replace", {"answer": cleaned}))
            parts = [cleaned]
            outcome = "done"
            out.put_nowait(("done", {
                "cited": kept > 0, "refusal": is_refusal(cleaned), "removed_citations": removed,
                "duration_ms": int((time.monotonic() - started) * 1000), "first_token_ms": first_token_ms,
            }))
        except asyncio.CancelledError:
            outcome = "stopped"
            out.put_nowait(("stopped", {}))
            raise
        except LLMUnavailable as exc:
            out.put_nowait(("error", {"detail": f"{exc} Prévenez l'équipe IA si le problème continue."}))
        except Exception as exc:  # noqa: BLE001
            log.exception("Erreur pendant une question")
            out.put_nowait(("error", {"detail": f"Erreur inattendue : {exc}"}))
        finally:
            if ticket is not None:
                answers.leave(ticket)
            answer = "".join(parts).strip()
            if outcome == "stopped":
                answer = check_citations(answer, sources)[0].strip()
                answer = f"{answer}\n\n*Réponse arrêtée.*" if answer else "*Réponse arrêtée avant la rédaction.*"
            if answer:
                db.add_message(course_id, user_id, "assistant", answer, sources, status=outcome,
                               duration_ms=int((time.monotonic() - started) * 1000))
            out.put_nowait(None)

    @app.post("/api/courses/{course_id}/ask")
    async def ask(course_id: str, body: Question, user: dict = Depends(current_user)):
        course = own_course(course_id, user)
        question = body.question.strip()
        if not question:
            raise HTTPException(422, "Écrivez une question.")
        if len(question) > 2000:
            raise HTTPException(422, "Question trop longue : 2 000 caractères au maximum.")
        if course["status"] != "ready":
            raise HTTPException(409, "Ce cours n'est pas encore prêt. Attendez la fin du traitement.")
        user_id = user["id"]
        current = running.get(user_id)
        if current and not current[1].done():
            raise HTTPException(
                409, "Une de vos questions est déjà en cours. Attendez la réponse ou arrêtez-la avant d'en poser une autre."
            )
        check_quota(user_id)

        history = recent_turns(db.list_messages(course_id), settings.history_turns) if body.with_history else []
        out: asyncio.Queue = asyncio.Queue()
        task = asyncio.create_task(answer_job(course, user_id, question, history, out))
        running[user_id] = (course_id, task)

        def forget(t: asyncio.Task) -> None:
            if running.get(user_id, (None, None))[1] is t:
                running.pop(user_id, None)

        task.add_done_callback(forget)

        async def events():
            try:
                while True:
                    try:
                        item = await asyncio.wait_for(out.get(), timeout=HEARTBEAT_SECONDS)
                    except asyncio.TimeoutError:
                        yield b": en attente\n\n"
                        continue
                    if item is None:
                        break
                    yield sse(*item)
            finally:
                # Page fermée ou connexion coupée : on arrête la rédaction pour libérer le modèle.
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            events(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/courses/{course_id}/stop")
    async def stop(course_id: str, user: dict = Depends(current_user)):
        own_course(course_id, user)
        current = running.get(user["id"])
        if current and current[0] == course_id and not current[1].done():
            current[1].cancel()
            return {"stopped": True}
        return {"stopped": False}

    # --- interface web ----------------------------------------------------
    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

    return app
