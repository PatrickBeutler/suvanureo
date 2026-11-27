"""
Loads the colleagues' functions from a setting in .env:

    TRIAGE_ENGINE=package.module:function     relevance analysis
    SUMMARY_ENGINE=package.module:function    summaries

The module must be importable (inside this folder, or installed with pip).
Empty setting = function not connected yet; the app runs without it.
"""

import importlib
import logging
import os

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

log = logging.getLogger("plugins")
_cache: dict[str, object] = {}


def spec(env_name: str) -> str:
    return os.environ.get(env_name, "").strip()


def load(env_name: str):
    """Return the configured function, or None if the setting is empty."""
    s = spec(env_name)
    if not s:
        return None
    if s not in _cache:
        module_name, _, func_name = s.partition(":")
        if not func_name:
            raise ValueError(f"{env_name} must look like 'package.module:function', got {s!r}")
        _cache[s] = getattr(importlib.import_module(module_name), func_name)
        log.info("%s connected: %s", env_name, s)
    return _cache[s]
