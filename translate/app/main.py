from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import (  # noqa: E402
    judgements_dir,
    load_config,
    reload_config,
    save_form_defaults,
)
from src.llm import default_model  # noqa: E402
from src.pipeline import analyze_source, form_meta, generate_texts  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
JUDGEMENTS = judgements_dir()

app = FastAPI(title="Suva Summary Tool", version="0.2.0")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class AnalyzeRequest(BaseModel):
    original_text: str = ""
    html: str = ""
    praxisfrage: str = ""
    filename: str = ""


class GenerateRequest(BaseModel):
    original_text: str = ""
    html: str = ""
    filename: str = ""
    praxisfrage: str = ""
    beitragsform: str = "beitrag"
    toggles: dict[str, bool] = Field(default_factory=dict)
    hinweis: str = ""
    inhaltsplan: list[dict] = Field(default_factory=list)
    themenanker: str = ""
    ziel_absatzzahl: int | None = None
    nebenfragen_ignorieren: list[str] = Field(default_factory=list)
    stilbeispiele: list[dict] = Field(default_factory=list)


class SaveDefaultsRequest(BaseModel):
    beitragsform: str
    toggles: dict[str, bool]


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    cfg = load_config()
    return {
        "ok": True,
        "config": cfg.get("name"),
        "schema_version": cfg.get("schema_version"),
        "model": default_model(),
    }


@app.get("/api/config")
def api_config():
    return load_config()


@app.get("/api/originals")
def list_originals():
    files = sorted(JUDGEMENTS.glob("*_ORIGINAL.txt"))
    items = []
    for path in files:
        stem = path.name.replace("_ORIGINAL.txt", "")
        items.append(
            {
                "filename": path.name,
                "stem": stem,
                "label": stem.replace("Export_", ""),
                "chars": path.stat().st_size,
            }
        )
    return {"count": len(items), "items": items}


@app.get("/api/originals/{filename}")
def get_original(filename: str):
    safe = Path(filename).name
    if not safe.endswith("_ORIGINAL.txt"):
        raise HTTPException(400, "Nur *_ORIGINAL.txt Dateien.")
    path = JUDGEMENTS / safe
    if not path.is_file():
        raise HTTPException(404, f"Nicht gefunden: {safe}")
    text = path.read_text(encoding="utf-8")
    return {
        "filename": safe,
        "text": text,
        "chars": len(text),
    }


@app.get("/api/forms/{form_id}")
def api_form(form_id: str):
    try:
        return form_meta(form_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/analyze")
def api_analyze(req: AnalyzeRequest):
    try:
        return analyze_source(
            original_text=req.original_text,
            html=req.html,
            praxisfrage=req.praxisfrage,
            filename=req.filename,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/generate")
def api_generate(req: GenerateRequest):
    try:
        return generate_texts(
            original_text=req.original_text,
            html=req.html,
            filename=req.filename,
            praxisfrage=req.praxisfrage,
            beitragsform=req.beitragsform,
            toggles=req.toggles,
            hinweis=req.hinweis,
            inhaltsplan=req.inhaltsplan,
            themenanker=req.themenanker,
            ziel_absatzzahl=req.ziel_absatzzahl,
            nebenfragen_ignorieren=req.nebenfragen_ignorieren,
            stilbeispiele=req.stilbeispiele or None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/save-defaults")
def api_save_defaults(req: SaveDefaultsRequest):
    try:
        save_form_defaults(req.beitragsform, req.toggles)
        return {"ok": True, "beitragsform": req.beitragsform}
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/reload-config")
def api_reload():
    return reload_config()
