"""
BGer Radar - web application for Suva's legal experts.

    python -m bger.web.server            -> http://127.0.0.1:8000

Run that from the src directory. python src/server.py from the repo root does the same.
Serves the single-page UI from src/static and a JSON API under /api.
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

from bger import jobs
from bger.llm import apertus, chat
from bger.summary import engine as summary_engine
from bger.summary import service as summary_service
from bger.triage import engine as triage_engine
from bger.triage import service as triage_service
from bger.web import queries, workflows

log = logging.getLogger("server")
BASE = Path(__file__).resolve().parents[2]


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
    return {k: q.get(k) for k in ("from", "to", "status", "q", "dlang", "chamber", "sort", "dir", "limit", "offset")} | {
        "fulltext": q.get("fulltext") in ("1", "true")}


def _error(msg: str, status: int = 400):
    return JSON({"error": msg}, status_code=status)


async def meta(request):
    return JSON({**queries.meta(), **workflows.backlog(), "job": jobs.current(),
                 "engines": {"triage": triage_engine.connected(), "summary": summary_engine.connected()},
                 "apertus": {"configured": apertus.configured(), "model": apertus.model_name()}})


async def stats(request):
    return JSON(queries.stats(_filters(request)))


async def decisions(request):
    return JSON(queries.list_decisions(_filters(request)))


async def decision(request):
    d = queries.decision_detail(request.path_params["decision_id"])
    return JSON(d) if d else _error("Decision not found", 404)


async def set_relevance(request):
    body = await request.json()
    if not isinstance(body.get("relevant"), bool):
        return _error("Field 'relevant' (true/false) is required.")
    decision_id = request.path_params["decision_id"]
    if not queries.resolve(decision_id):
        return _error("Decision not found", 404)
    result = await asyncio.to_thread(
        workflows.change_relevance, decision_id, body["relevant"], _user(request), body.get("comment"))
    return JSON(result)


async def save_summary(request):
    body = await request.json()
    de, fr = (body.get("de") or "").strip(), (body.get("fr") or "").strip()
    if not de or not fr:
        return _error("Both the German and the French text are required.")
    decision_id = request.path_params["decision_id"]
    if not queries.resolve(decision_id):
        return _error("Decision not found", 404)
    return JSON(workflows.edit_summary(decision_id, de, fr, _user(request)))


async def generate_summary(request):
    decision_id = request.path_params["decision_id"]
    if not queries.resolve(decision_id):
        return _error("Decision not found", 404)
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    form = body.get("form") if isinstance(body, dict) else None
    result = await asyncio.to_thread(workflows.generate_summary, decision_id, True, form)
    return JSON(result)


async def delete_summary(request):
    decision_id = request.path_params["decision_id"]
    if not queries.resolve(decision_id):
        return _error("Decision not found", 404)
    return JSON(workflows.delete_generated_summary(decision_id))


async def start_job(request):
    kind = request.path_params["kind"]
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    try:
        if kind == "sync":
            job = workflows.start_sync(int(body.get("n", 5)))
        elif kind == "triage":
            job = workflows.start_triage()
        elif kind == "summaries":
            job = workflows.start_summaries()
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
    models = []
    model_error = None
    try:
        models = apertus.available_models()
    except AttributeError:
        model_error = "model list unavailable"
    return JSON({
        "triage": {"file": str(triage_service.CONFIG_FILE.relative_to(BASE)), "env": triage_engine.ENV,
                   "engine": triage_engine.engine_name(), "connected": triage_engine.connected(),
                   "config": triage_service.load_config()},
        "summary": {"file": str(summary_service.CONFIG_FILE.relative_to(BASE)), "env": summary_engine.ENV,
                    "engine": summary_engine.engine_name(), "connected": summary_engine.connected()},
        "apertus": {"configured": apertus.configured(), "model": apertus.model_name(),
                    "models": models, "model_error": model_error,
                    "base_url": apertus.settings()["base_url"]},
    })


async def save_triage(request):
    body = await request.json()
    return JSON(triage_service.save_version(body))


async def activate_triage(request):
    body = await request.json()
    try:
        config = triage_service.activate_version(body.get("id") or "")
    except ValueError as exc:
        return _error(str(exc))
    return JSON(config)


async def run_triage_one(request):
    decision_id = unquote(request.path_params["decision_id"])
    try:
        result = await asyncio.to_thread(triage_service.analyse_one, decision_id)
    except ValueError as exc:
        return _error(str(exc))
    if result is None:
        return _error("Die Relevanz ist manuell gesperrt und wurde nicht überschrieben.")
    detail = queries.decision_detail(decision_id)
    return JSON({"result": result, "decision": detail})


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
    Route("/api/decisions/{decision_id}/triage", run_triage_one, methods=["POST"]),
    Route("/api/decisions/{decision_id}/summary", save_summary, methods=["PUT"]),
    Route("/api/decisions/{decision_id}/summary", delete_summary, methods=["DELETE"]),
    Route("/api/decisions/{decision_id}/summary/generate", generate_summary, methods=["POST"]),
    Route("/api/jobs/current", current_job),
    Route("/api/jobs/{kind}", start_job, methods=["POST"]),
    Route("/api/chat", chat_endpoint, methods=["POST"]),
    Route("/api/settings", settings),
    Route("/api/settings/triage", save_triage, methods=["POST"]),
    Route("/api/settings/triage/activate", activate_triage, methods=["POST"]),
    Route("/api/settings/model", set_apertus_model, methods=["POST"]),
    Mount("/", StaticFiles(directory=BASE / "static", html=True), name="static"),
]


async def on_error(request, exc):
    log.exception("Request failed: %s", exc)
    return _error(f"{type(exc).__name__}: {exc}", 500)


app = Starlette(routes=routes, exception_handlers={Exception: on_error})


def main():
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
