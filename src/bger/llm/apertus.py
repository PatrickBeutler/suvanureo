"""
Minimal client for Apertus behind an OpenAI-compatible endpoint
(CSCS / Keera gateway, a self-hosted vLLM, or HF Inference Providers).

Env:
  APERTUS_BASE_URL   e.g. https://<gateway>/v1      (from the sprintd "Perks" tab)
  APERTUS_API_KEY    API key / token
  APERTUS_MODEL      e.g. swiss-ai/Apertus-v1.5-70B (exact name as listed by the gateway)
"""

import os

import requests

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


class ApertusError(RuntimeError):
    pass


def settings() -> dict:
    return {
        "base_url": os.environ.get("APERTUS_BASE_URL", "").rstrip("/"),
        "api_key": os.environ.get("APERTUS_API_KEY", ""),
        "model": os.environ.get("APERTUS_MODEL", ""),
        "timeout": int(os.environ.get("APERTUS_TIMEOUT", "180")),
    }


def configured() -> bool:
    s = settings()
    return bool(s["base_url"] and s["model"])


def model_name() -> str:
    return settings()["model"] or "Apertus"


def chat(messages: list[dict], tools: list[dict] | None = None, temperature: float = 0.2,
         max_tokens: int = 1500, model: str | None = None) -> dict:
    """Send a chat completion request; returns the assistant message dict
    ({'role': 'assistant', 'content': ..., 'tool_calls': [...]})."""
    s = settings()
    if not configured():
        raise ApertusError("Apertus is not configured (set APERTUS_BASE_URL and APERTUS_MODEL in .env).")
    body = {"model": model or s["model"], "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    headers = {"Content-Type": "application/json"}
    if s["api_key"]:
        headers["Authorization"] = f"Bearer {s['api_key']}"
    try:
        r = requests.post(f"{s['base_url']}/chat/completions", json=body, headers=headers, timeout=s["timeout"])
    except requests.RequestException as e:
        raise ApertusError(f"Apertus not reachable: {e}") from e
    if r.status_code >= 400:
        raise ApertusError(f"Apertus error {r.status_code}: {r.text[:500]}")
    try:
        return r.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError) as e:
        raise ApertusError(f"Unexpected Apertus response: {r.text[:300]}") from e
