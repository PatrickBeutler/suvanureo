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

from src.config_loader import judgements_dir, load_config, reload_config, save_form_defaults  # noqa: E402
from src.llm import chat_completion, default_model  # noqa: E402
from src.pipeline import analyze_source, form_meta, generate_texts  # noqa: E402
from src.pipeline_v9 import (  # noqa: E402
    generate as generate_v9,
    load_v9_config,
    prepare as prepare_v9,
    regenerate_language,
    update_manifest_selection,
)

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
    cfg = load_v9_config()
    return {
        "ok": True,
        "config": cfg.get("name"),
        "schema_version": cfg.get("schema_version"),
        "model": default_model(),
        "pipeline_version": cfg.get("pipeline_version", "v9"),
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


class V9PrepareRequest(BaseModel):
    original_text: str = ""
    filename: str = ""
    praxisfrage: str = ""


class V9GenerateRequest(BaseModel):
    original_text: str = ""
    filename: str = ""
    praxisfrage: str = ""
    manifest: dict = Field(default_factory=dict)
    languages: list[str] = Field(default_factory=lambda: ["de", "fr"])
    retrieval: list[dict] = Field(default_factory=list)


class V9SelectionRequest(BaseModel):
    manifest: dict
    units: list[dict]
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)


class V9FeedbackRequest(BaseModel):
    case_id: str = ""
    filename: str = ""
    source_hash: str = ""
    reference_case_ids: list[str] = Field(default_factory=list)
    original_selection: list[str] = Field(default_factory=list)
    corrected_selection: list[str] = Field(default_factory=list)
    original_de: str = ""
    corrected_de: str = ""
    original_fr: str = ""
    corrected_fr: str = ""
    category: str = "stilistische_korrektur"
    note: str = ""


@app.post("/api/v9/prepare")
def api_v9_prepare(req: V9PrepareRequest):
    try:
        return prepare_v9(
            original_text=req.original_text,
            filename=req.filename,
            praxisfrage=req.praxisfrage,
            chat=chat_completion,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/v9/generate")
def api_v9_generate(req: V9GenerateRequest):
    try:
        return generate_v9(
            original_text=req.original_text,
            filename=req.filename,
            praxisfrage=req.praxisfrage,
            manifest=req.manifest or None,
            languages=req.languages,
            retrieval=req.retrieval or None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/v9/regenerate")
def api_v9_regenerate(req: V9GenerateRequest):
    lang = (req.languages or ["de"])[0]
    try:
        return regenerate_language(
            original_text=req.original_text,
            manifest=req.manifest,
            language=lang,
            hits=req.retrieval,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/v9/selection")
def api_v9_selection(req: V9SelectionRequest):
    try:
        return update_manifest_selection(
            req.manifest,
            req.units,
            include=req.include,
            exclude=req.exclude,
        )
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/v9/feedback")
def api_v9_feedback(req: V9FeedbackRequest):
    import json
    from datetime import datetime, timezone

    allowed = {
        "falsche_themenauswahl",
        "fehlende_rechtsaussage",
        "unnoetige_rechtsaussage",
        "juristischer_fehler",
        "falsche_tatsachen",
        "stilistische_korrektur",
        "terminologische_korrektur",
        "de_fr_inkonsistenz",
    }
    if req.category not in allowed:
        raise HTTPException(400, "Unbekannte Korrekturkategorie.")
    folder = ROOT / "data" / "feedback"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "corrections.jsonl"
    row = req.model_dump()
    row.update(
        {
            "pipeline_version": "v9",
            "model": default_model(),
            "prompt_version": "v9",
            "approved_for_reference_index": False,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True, "stored": True, "approved_for_reference_index": False}
