"""
BGer Radar - web application for Suva's legal experts.

    python server.py            -> http://127.0.0.1:8000

Serves the single-page UI from ./static and a JSON API under /api.
The current user is sent by the UI in the X-User header (simulated users, see Settings).
"""

import asyncio
import json
import logging
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import actions
import apertus
import chat
import jobs
import summary_engine
import summary_service
import triage_engine
import triage_service

log = logging.getLogger("server")
BASE = Path(__file__).parent


def _default(o):
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    if isinstance(o, Decimal):
        return float(o)
    return str(o)


class JSON(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(content, default=_default, ensure_ascii=False).encode("utf-8")


def _user(request: Request) -> str:
    return unquote(request.headers.get("x-user", "")).strip()[:80] or "Anonymous"


def _filters(request: Request) -> dict:
    q = request.query_params
    return {k: q.get(k) for k in ("from", "to", "status", "q", "dlang", "sort", "dir", "limit", "offset")} | {
        "fulltext": q.get("fulltext") in ("1", "true")}


def _error(msg: str, status: int = 400):
    return JSON({"error": msg}, status_code=status)


# ---------- endpoints ----------
async def meta(request):
    return JSON({**actions.meta(), **actions.backlog(), "job": jobs.current(),
                 "engines": {"triage": triage_engine.connected(), "summary": summary_engine.connected()},
                 "apertus": {"configured": apertus.configured(), "model": apertus.model_name()}})


async def stats(request):
    return JSON(actions.stats(_filters(request)))


async def decisions(request):
    return JSON(actions.list_decisions(_filters(request)))


async def decision(request):
    d = actions.decision_detail(request.path_params["decision_id"])
    return JSON(d) if d else _error("Decision not found", 404)


async def set_relevance(request):
    body = await request.json()
    if not isinstance(body.get("relevant"), bool):
        return _error("Field 'relevant' (true/false) is required.")
    decision_id = request.path_params["decision_id"]
    if not actions.resolve(decision_id):
        return _error("Decision not found", 404)
    result = await asyncio.to_thread(
        actions.change_relevance, decision_id, body["relevant"], _user(request), body.get("comment"))
    return JSON(result)


async def save_summary(request):
    body = await request.json()
    de, fr = (body.get("de") or "").strip(), (body.get("fr") or "").strip()
    if not de or not fr:
        return _error("Both the German and the French text are required.")
    decision_id = request.path_params["decision_id"]
    if not actions.resolve(decision_id):
        return _error("Decision not found", 404)
    return JSON(actions.edit_summary(decision_id, de, fr, _user(request)))


async def generate_summary(request):
    decision_id = request.path_params["decision_id"]
    if not actions.resolve(decision_id):
        return _error("Decision not found", 404)
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    form = body.get("form") if isinstance(body, dict) else None
    result = await asyncio.to_thread(actions.generate_summary, decision_id, True, form)
    return JSON(result)


async def delete_summary(request):
    decision_id = request.path_params["decision_id"]
    if not actions.resolve(decision_id):
        return _error("Decision not found", 404)
    return JSON(actions.delete_generated_summary(decision_id))


async def start_job(request):
    kind = request.path_params["kind"]
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    try:
        if kind == "sync":
            job = actions.start_sync(int(body.get("n", 5)))
        elif kind == "triage":
            job = actions.start_triage()
        elif kind == "summaries":
            job = actions.start_summaries()
        else:
            return _error("Unknown job", 404)
    except jobs.JobBusy as e:
        return _error(str(e), 409)
    return JSON(job)


async def current_job(request):
    return JSON({"job": jobs.current()})


async def chat_endpoint(request):
    body = await request.json()
    result = await asyncio.to_thread(
        chat.reply, body.get("messages") or [], lang=body.get("lang", "de"),
        user=_user(request), decision_id=body.get("decision_id"))
    return JSON(result)


async def settings(request):
    return JSON({
        "triage": {"file": str(triage_service.CONFIG_FILE.relative_to(BASE)), "env": triage_engine.ENV,
                   "engine": triage_engine.engine_name(), "connected": triage_engine.connected()},
        "summary": {"file": str(summary_service.CONFIG_FILE.relative_to(BASE)), "env": summary_engine.ENV,
                    "engine": summary_engine.engine_name(), "connected": summary_engine.connected()},
        "apertus": {"configured": apertus.configured(), "model": apertus.model_name(),
                    "models": apertus.available_models(),
                    "base_url": apertus.settings()["base_url"]},
    })


async def set_apertus_model(request):
    body = await request.json()
    try:
        name = apertus.set_model(body.get("model") or "")
    except apertus.ApertusError as exc:
        return _error(str(exc))
    return JSON({"model": name, "models": apertus.available_models()})


async def health(request):
    return Response("ok")


routes = [
    Route("/api/health", health),
    Route("/api/meta", meta),
    Route("/api/stats", stats),
    Route("/api/decisions", decisions),
    Route("/api/decisions/{decision_id}", decision),
    Route("/api/decisions/{decision_id}/relevance", set_relevance, methods=["POST"]),
    Route("/api/decisions/{decision_id}/summary", save_summary, methods=["PUT"]),
    Route("/api/decisions/{decision_id}/summary", delete_summary, methods=["DELETE"]),
    Route("/api/decisions/{decision_id}/summary/generate", generate_summary, methods=["POST"]),
    Route("/api/jobs/current", current_job),
    Route("/api/jobs/{kind}", start_job, methods=["POST"]),
    Route("/api/chat", chat_endpoint, methods=["POST"]),
    Route("/api/settings", settings),
    Route("/api/settings/model", set_apertus_model, methods=["POST"]),
    Mount("/", StaticFiles(directory=BASE / "static", html=True), name="static"),
]


async def on_error(request, exc):
    log.exception("Request failed: %s", exc)
    return _error(f"{type(exc).__name__}: {exc}", 500)


app = Starlette(routes=routes, exception_handlers={Exception: on_error})

if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
