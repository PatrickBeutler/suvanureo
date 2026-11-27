"""
Tiny background job runner: one long task at a time (sync, triage backlog, summary backlog),
so the web UI and the chatbot can start it and poll its progress.
"""

import logging
import threading
import time
import traceback
import uuid

log = logging.getLogger("jobs")
_lock = threading.Lock()
_current: dict | None = None


class JobBusy(RuntimeError):
    pass


def current() -> dict | None:
    with _lock:
        return dict(_current) if _current else None


def start(kind: str, fn, **kwargs) -> dict:
    """Start fn(progress, **kwargs) in a background thread. Raises JobBusy if a job is running."""
    global _current
    with _lock:
        if _current and _current["state"] == "running":
            raise JobBusy(f"A job is already running: {_current['kind']}")
        job = {"id": uuid.uuid4().hex[:8], "kind": kind, "state": "running", "step": "",
               "done": 0, "total": 0, "result": None, "error": None,
               "started_at": time.time(), "finished_at": None}
        _current = job

    def progress(done: int, total: int, step: str = ""):
        with _lock:
            job.update(done=done, total=total, step=step)

    def run():
        try:
            result = fn(progress, **kwargs)
            with _lock:
                job.update(state="done", result=result, finished_at=time.time())
        except Exception as e:
            log.error("Job %s failed: %s\n%s", kind, e, traceback.format_exc())
            with _lock:
                job.update(state="error", error=str(e), finished_at=time.time())

    threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
    return dict(job)
