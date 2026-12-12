"""Human review gate: export sources for approval, read decisions back into the DB."""
from __future__ import annotations

from ..db import Database
from .backends import Backend
from .rows import source_row


def export_sources(db: Database, backend: Backend, job_id: int) -> int:
    job = db.get_job(job_id)
    rows = []
    for s in db.list_sources(job_id):
        if s["status"] in ("approved", "done", "rejected", "failed"):
            mark = {"approved": "Y", "done": "Y", "rejected": "N", "failed": "Y"}[s["status"]]
        else:
            mark = ""
        rows.append(source_row(s, job["sector"], job["state"], mark))
    backend.write_sources(rows)
    return len(rows)


def sync_review(db: Database, backend: Backend, job_id: int) -> dict[str, int]:
    """Apply Y/N marks to sources still pending (or previously rejected/approved-but-not-crawled)."""
    decisions = backend.read_approvals()
    counts = {"approved": 0, "rejected": 0, "unchanged": 0}
    for s in db.list_sources(job_id):
        d = decisions.get(s["id"])
        if d is None or s["status"] in ("done", "failed"):
            counts["unchanged"] += 1
        elif d == "approve":
            if s["status"] != "approved":
                db.set_source_status(s["id"], "approved")
            counts["approved"] += 1
        else:
            if s["status"] != "rejected":
                db.set_source_status(s["id"], "rejected")
            counts["rejected"] += 1
    return counts


def approve_by_score(db: Database, job_id: int, min_score: float) -> int:
    """Shortcut for local testing: approve every pending source at or above min_score."""
    n = 0
    for s in db.list_sources(job_id, "pending_review"):
        if s["score"] >= min_score:
            db.set_source_status(s["id"], "approved")
            n += 1
    return n


def export_leads(db: Database, backend: Backend, job_id: int) -> int:
    from .rows import lead_row

    pending = db.list_businesses(job_id, only_unexported=True)
    if not pending:
        return 0
    backend.append_leads([lead_row(b) for b in pending])
    db.mark_exported(b["id"] for b in pending)
    return len(pending)
