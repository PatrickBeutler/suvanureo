"""Writes and background jobs. Table writes stay in the service that owns the table."""

from bger import jobs
from bger.datacollection import sync
from bger.summary import service as summary_service
from bger.triage import service as triage_service


def change_relevance(decision_id: str, relevant: bool, user: str, comment: str | None = None) -> dict:
    """Manual relevance change and the summary consequence that follows from it."""
    triage = triage_service.set_manual(decision_id, relevant, user, comment)
    if relevant:
        summary = summary_service.generate_for(decision_id)
    else:
        summary = {"status": "deleted", "count": summary_service.delete_for(decision_id)}
    return {"triage": triage, "summary": summary}


def edit_summary(decision_id: str, de: str, fr: str, user: str) -> dict:
    return summary_service.save_manual(decision_id, de, fr, user)


def generate_summary(decision_id: str, force: bool = False, form: str | None = None) -> dict:
    """Manual trigger from the Viewer. Runs on the open decision even when it is not marked relevant.
    With force, an existing AI summary is overwritten. A locked summary is left untouched.
    form A, B or C overrides the suggested contribution form."""
    return summary_service.generate_for(decision_id, force=force, form=form)


def delete_generated_summary(decision_id: str) -> dict:
    return {"status": "deleted", "count": summary_service.delete_generated(decision_id)}


def _pipeline_sync(progress, n: int = 5) -> dict:
    progress(0, 3, "sync")
    s = sync.sync_newest(n)
    t = triage_service.run_backlog(progress)
    m = summary_service.run_backlog(progress)
    return {"sync": s, "triage": t, "summaries": m}


def _pipeline_triage(progress) -> dict:
    t = triage_service.run_backlog(progress)
    m = summary_service.run_backlog(progress)
    return {"triage": t, "summaries": m}


def _pipeline_summaries(progress) -> dict:
    return {"summaries": summary_service.run_backlog(progress)}


def start_sync(n: int = 5) -> dict:
    return jobs.start("sync", _pipeline_sync, n=max(1, min(int(n), 50)))


def start_triage() -> dict:
    return jobs.start("triage", _pipeline_triage)


def start_summaries() -> dict:
    return jobs.start("summaries", _pipeline_summaries)


def backlog() -> dict:
    return {"triage_pending": len(triage_service.pending_ids()),
            "summaries_pending": len(summary_service.pending_ids())}
