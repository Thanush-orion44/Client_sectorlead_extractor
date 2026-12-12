"""SQLite state: jobs, sources, businesses. Everything resumable via status columns."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    sector TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(sector, state)
);
CREATE TABLE IF NOT EXISTS queries (
    job_id INTEGER NOT NULL,
    query TEXT NOT NULL,
    ran_at TEXT NOT NULL,
    PRIMARY KEY (job_id, query)
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL,
    url TEXT NOT NULL,
    domain TEXT NOT NULL,
    title TEXT DEFAULT '',
    snippet TEXT DEFAULT '',
    type TEXT DEFAULT 'other',
    score REAL DEFAULT 0,
    reason TEXT DEFAULT '',
    hits INTEGER DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending_review',
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(job_id, url)
);
CREATE TABLE IF NOT EXISTS businesses (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL,
    source_id INTEGER,
    dedupe_key TEXT NOT NULL,
    name TEXT NOT NULL,
    name_original TEXT DEFAULT '',
    name_norm TEXT NOT NULL,
    owner TEXT DEFAULT '',
    owner_title TEXT DEFAULT '',
    owner_evidence TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    other_phones TEXT DEFAULT '',
    email TEXT DEFAULT '',
    other_emails TEXT DEFAULT '',
    website TEXT DEFAULT '',
    domain TEXT DEFAULT '',
    linkedin TEXT DEFAULT '',
    linkedin_source TEXT DEFAULT '',
    city TEXT DEFAULT '',
    state TEXT DEFAULT '',
    sector TEXT DEFAULT '',
    source_url TEXT DEFAULT '',
    source_type TEXT DEFAULT '',
    translated INTEGER DEFAULT 0,
    translated_fields TEXT DEFAULT '',
    confidence REAL DEFAULT 0,
    flags TEXT DEFAULT '',
    exported INTEGER DEFAULT 0,
    scraped_at TEXT NOT NULL,
    UNIQUE(job_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_sources_job_status ON sources(job_id, status);
CREATE INDEX IF NOT EXISTS idx_biz_job ON businesses(job_id, exported);
"""

BUSINESS_FIELDS = [
    "job_id", "source_id", "dedupe_key", "name", "name_original", "name_norm", "owner",
    "owner_title", "owner_evidence", "phone", "other_phones", "email", "other_emails",
    "website", "domain", "linkedin", "linkedin_source", "city", "state", "sector",
    "source_url", "source_type", "translated", "translated_fields", "confidence", "flags",
    "scraped_at",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path = "data/leads.db"):
        path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- jobs -------------------------------------------------------------
    def get_or_create_job(self, sector: str, state: str) -> int:
        sector, state = sector.strip(), state.strip()
        row = self.conn.execute(
            "SELECT id FROM jobs WHERE lower(sector)=lower(?) AND lower(state)=lower(?)",
            (sector, state),
        ).fetchone()
        if row:
            return row["id"]
        cur = self.conn.execute(
            "INSERT INTO jobs(sector, state, created_at) VALUES (?,?,?)", (sector, state, now_iso())
        )
        self.conn.commit()
        return cur.lastrowid

    def get_job(self, job_id: int) -> sqlite3.Row:
        return self.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

    # ---- queries ----------------------------------------------------------
    def query_done(self, job_id: int, query: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM queries WHERE job_id=? AND query=?", (job_id, query)
        ).fetchone() is not None

    def mark_query(self, job_id: int, query: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO queries(job_id, query, ran_at) VALUES (?,?,?)",
            (job_id, query, now_iso()),
        )
        self.conn.commit()

    # ---- sources ----------------------------------------------------------
    def source_exists(self, job_id: int, url: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sources WHERE job_id=? AND url=?", (job_id, url)
        ).fetchone() is not None

    def upsert_source(self, job_id: int, url: str, domain: str, title: str, snippet: str,
                      type_: str, score: float, reason: str, hits: int = 1) -> tuple[int, bool]:
        row = self.conn.execute(
            "SELECT id FROM sources WHERE job_id=? AND url=?", (job_id, url)
        ).fetchone()
        if row:
            self.conn.execute("UPDATE sources SET hits = hits + ? WHERE id=?", (hits, row["id"]))
            self.conn.commit()
            return row["id"], False
        cur = self.conn.execute(
            "INSERT INTO sources(job_id,url,domain,title,snippet,type,score,reason,hits,status,created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'pending_review',?)",
            (job_id, url, domain, title, snippet, type_, score, reason, hits, now_iso()),
        )
        self.conn.commit()
        return cur.lastrowid, True

    def list_sources(self, job_id: int, status: str | None = None) -> list[sqlite3.Row]:
        sql = "SELECT * FROM sources WHERE job_id=?"
        args: list[Any] = [job_id]
        if status:
            sql += " AND status=?"
            args.append(status)
        sql += " ORDER BY score DESC, id"
        return self.conn.execute(sql, args).fetchall()

    def get_source(self, source_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()

    def set_source_status(self, source_id: int, status: str, note: str = "") -> None:
        self.conn.execute("UPDATE sources SET status=?, note=? WHERE id=?", (status, note, source_id))
        self.conn.commit()

    # ---- businesses -------------------------------------------------------
    def business_exists(self, job_id: int, name_norm: str | None = None,
                        domain: str | None = None) -> bool:
        if domain:
            if self.conn.execute(
                "SELECT 1 FROM businesses WHERE job_id=? AND domain=?", (job_id, domain)
            ).fetchone():
                return True
        if name_norm:
            if self.conn.execute(
                "SELECT 1 FROM businesses WHERE job_id=? AND name_norm=?", (job_id, name_norm)
            ).fetchone():
                return True
        return False

    def insert_business(self, data: dict[str, Any]) -> bool:
        """Returns False when it is a duplicate (same job + dedupe_key)."""
        data = {k: data.get(k, "") for k in BUSINESS_FIELDS}
        data["scraped_at"] = data["scraped_at"] or now_iso()
        cols = ",".join(BUSINESS_FIELDS)
        marks = ",".join("?" for _ in BUSINESS_FIELDS)
        cur = self.conn.execute(
            f"INSERT OR IGNORE INTO businesses({cols}) VALUES ({marks})",
            [data[k] for k in BUSINESS_FIELDS],
        )
        self.conn.commit()
        return cur.rowcount == 1

    def list_businesses(self, job_id: int, only_unexported: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM businesses WHERE job_id=?"
        if only_unexported:
            sql += " AND exported=0"
        sql += " ORDER BY confidence DESC, id"
        return self.conn.execute(sql, (job_id,)).fetchall()

    def mark_exported(self, ids: Iterable[int]) -> None:
        ids = list(ids)
        if not ids:
            return
        self.conn.executemany("UPDATE businesses SET exported=1 WHERE id=?", [(i,) for i in ids])
        self.conn.commit()

    def reset_leads(self, job_id: int) -> tuple[int, int]:
        """Delete the job's businesses and re-queue its crawled sources. Sources and review marks are kept.
        Returns (businesses_deleted, sources_requeued)."""
        n = self.conn.execute("DELETE FROM businesses WHERE job_id=?", (job_id,)).rowcount
        m = self.conn.execute(
            "UPDATE sources SET status='approved', note='' WHERE job_id=? AND status IN ('done','failed')",
            (job_id,)).rowcount
        self.conn.commit()
        return n, m

    # ---- stats ------------------------------------------------------------
    def stats(self, job_id: int) -> dict[str, Any]:
        src = {
            r["status"]: r["n"]
            for r in self.conn.execute(
                "SELECT status, COUNT(*) n FROM sources WHERE job_id=? GROUP BY status", (job_id,)
            )
        }
        biz = self.conn.execute(
            "SELECT COUNT(*) n, SUM(exported) ex FROM businesses WHERE job_id=?", (job_id,)
        ).fetchone()
        return {"sources": src, "businesses": biz["n"] or 0, "exported": biz["ex"] or 0}
