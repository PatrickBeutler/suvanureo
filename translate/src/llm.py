from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _resolve_api_key() -> str:
    key = (os.environ.get("LLM_API_KEY") or "").strip()
    if key:
        return key
    # Local convenience: Hack folder key (not copied into Config2)
    hack = Path(r"C:\Users\ManuelBiedermann\Desktop\Hack\keera_key.txt")
    if hack.is_file():
        return hack.read_text(encoding="utf-8").strip()
    raise RuntimeError(
        "Kein API-Key. Setze LLM_API_KEY oder lege Desktop\\Hack\\keera_key.txt an."
    )


def default_model() -> str:
    # 8B is much faster for interactive UI; override with LLM_NAME=apertus-v1-5-70b if needed
    return (os.environ.get("LLM_NAME") or "apertus-v1-5-8b").strip()


def chat_completion(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float = 0.2,
    max_tokens: int = 2048,
) -> str:
    base = (os.environ.get("LLM_BASE_URL") or "https://gateway.keera.ch/api/v1").rstrip("/")
    model = model or default_model()
    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {_resolve_api_key()}",
            "X-Keera-Client": "suva-summary-harness",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Keera HTTP {exc.code}: {detail[:500]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Keera nicht erreichbar: {exc}") from exc

    message = (body.get("choices") or [{}])[0].get("message") or {}
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    return str(content).strip()


def extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            raise
        return json.loads(m.group(0))
