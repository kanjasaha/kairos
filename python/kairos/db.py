#!/usr/bin/env python3
"""Kairos DB access layer — thin psycopg2 wrapper. Parameterized SQL only, no ORM.

Per TOOLSTACK: plain parameterized SQL. The frozen schema lives in db/migrations/001_init.sql.
"""

import json
import os
import re
from contextlib import contextmanager
from typing import Any, Optional

import psycopg2
import psycopg2.extras

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://localhost:5432/kairos"
)


def _connect():
    return psycopg2.connect(DATABASE_URL, application_name="kairos-python")


@contextmanager
def get_conn():
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def get_cursor(conn):
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        yield cur
    finally:
        cur.close()


def advisory_lock(conn, key: int = 72461):
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(%s)", (key,))


def advisory_unlock(conn, key: int = 72461):
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_unlock(%s)", (key,))


# --- sources ---


def get_active_sources(conn) -> list[dict]:
    with get_cursor(conn) as cur:
        cur.execute(
            "SELECT * FROM sources WHERE is_active = TRUE ORDER BY source_type"
        )
        return cur.fetchall()


def get_active_target_companies(conn) -> list[dict]:
    with get_cursor(conn) as cur:
        cur.execute(
            "SELECT * FROM target_companies WHERE is_active = TRUE ORDER BY name"
        )
        return cur.fetchall()


# --- postings ---


def find_posting_by_external_id(conn, source_type: str, external_id: str) -> Optional[dict]:
    """Source-ID mapping first: look for a posting whose external_ids contains this source+id."""
    with get_cursor(conn) as cur:
        cur.execute(
            "SELECT posting_id, dedup_key, external_ids FROM postings "
            "WHERE external_ids @> %s::jsonb",
            (json.dumps([{"source_type": source_type, "external_id": external_id}]),),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def find_posting_by_dedup_key(conn, dedup_key: str) -> Optional[dict]:
    with get_cursor(conn) as cur:
        cur.execute("SELECT posting_id, dedup_key FROM postings WHERE dedup_key = %s", (dedup_key,))
        row = cur.fetchone()
        return dict(row) if row else None


def insert_posting(conn, posting: dict) -> dict:
    with get_cursor(conn) as cur:
        cur.execute(
            """
            INSERT INTO postings
                (dedup_key, external_ids, title, company_name, company_id, location,
                 compensation, description_text, apply_url, source_type, published_at,
                 first_seen_at, last_seen_at, is_active)
            VALUES (%(dedup_key)s, %(external_ids)s, %(title)s, %(company_name)s,
                    %(company_id)s, %(location)s, %(compensation)s, %(description_text)s,
                    %(apply_url)s, %(source_type)s, %(published_at)s, NOW(), NOW(), TRUE)
            RETURNING *
            """,
            {
                "dedup_key": posting.get("dedup_key", ""),
                "external_ids": json.dumps(posting.get("external_ids", []), default=str),
                "title": posting.get("title", ""),
                "company_name": posting.get("company_name", ""),
                "company_id": posting.get("company_id"),
                "location": posting.get("location"),
                "compensation": json.dumps(posting.get("compensation")) if posting.get("compensation") else None,
                "description_text": posting.get("description_text", ""),
                "apply_url": posting.get("apply_url", ""),
                "source_type": posting.get("source_type", ""),
                "published_at": posting.get("published_at"),
            },
        )
        row = cur.fetchone()
        conn.commit()
        return dict(row)


def merge_posting(conn, posting_id: str, posting: dict, source_type: str):
    """Record secondary source on existing posting (source-ID dedup match)."""
    with get_cursor(conn) as cur:
        cur.execute(
            "SELECT external_ids, last_seen_at FROM postings WHERE posting_id = %s",
            (posting_id,),
        )
        row = cur.fetchone()
        if not row:
            return
        external_ids = row["external_ids"] or []
        new_entry = {"source_type": source_type, "external_id": posting.get("external_id", "")}
        if new_entry not in external_ids:
            external_ids.append(new_entry)
        cur.execute(
            "UPDATE postings SET external_ids = %s, last_seen_at = NOW(), is_active = TRUE WHERE posting_id = %s",
            (json.dumps(external_ids, default=str), posting_id),
        )
        conn.commit()


def touch_posting(conn, dedup_key: str, source_type: str):
    """Bump last_seen for a dedup-matched posting (hash match)."""
    with get_cursor(conn) as cur:
        cur.execute(
            "UPDATE postings SET last_seen_at = NOW(), is_active = TRUE WHERE dedup_key = %s",
            (dedup_key,),
        )
        conn.commit()


def get_resume(conn) -> Optional[dict]:
    with get_cursor(conn) as cur:
        cur.execute("SELECT * FROM resume LIMIT 1")
        row = cur.fetchone()
        return dict(row) if row else None


def get_preferences(conn) -> Optional[dict]:
    with get_cursor(conn) as cur:
        cur.execute("SELECT * FROM preferences LIMIT 1")
        row = cur.fetchone()
        return dict(row) if row else None


def get_unscored_postings(conn) -> list[dict]:
    with get_cursor(conn) as cur:
        cur.execute(
            "SELECT p.* FROM postings p "
            "LEFT JOIN scores s ON p.posting_id = s.posting_id AND s.is_current = TRUE "
            "WHERE p.is_active = TRUE AND s.score_id IS NULL"
        )
        return cur.fetchall()


def get_all_active_postings(conn) -> list[dict]:
    with get_cursor(conn) as cur:
        cur.execute("SELECT * FROM postings WHERE is_active = TRUE ORDER BY posting_id")
        return cur.fetchall()


def write_score(conn, score: dict):
    with get_cursor(conn) as cur:
        # mark old current scores as not current
        cur.execute(
            "UPDATE scores SET is_current = FALSE WHERE posting_id = %s AND is_current = TRUE",
            (score["posting_id"],),
        )
        cur.execute(
            """
            INSERT INTO scores
                (posting_id, total_score, semantic_fit_score, seniority_score,
                 tech_stack_score, salary_score, remote_score, freshness_score,
                 signals_present, signals_missing, is_current)
            VALUES (%(posting_id)s, %(total_score)s, %(semantic_fit_score)s, %(seniority_score)s,
                    %(tech_stack_score)s, %(salary_score)s, %(remote_score)s, %(freshness_score)s,
                    %(signals_present)s, %(signals_missing)s, TRUE)
            RETURNING score_id
            """,
            score,
        )
        sid = cur.fetchone()["score_id"]
        conn.commit()
        return sid


def write_ingest_log(conn, entry: dict):
    with get_cursor(conn) as cur:
        cur.execute(
            """
            INSERT INTO ingest_log
                (source_type, started_at, completed_at, postings_fetched,
                 duplicates_collapsed, status, errors)
            VALUES (%(source_type)s, %(started_at)s, %(completed_at)s,
                    %(postings_fetched)s, %(duplicates_collapsed)s, %(status)s, %(errors)s)
            """,
            {
                "source_type": entry.get("source_type", ""),
                "started_at": entry.get("started_at"),
                "completed_at": entry.get("completed_at"),
                "postings_fetched": entry.get("postings_fetched", 0),
                "duplicates_collapsed": entry.get("duplicates_collapsed", 0),
                "status": entry.get("status", "success"),
                "errors": json.dumps(entry.get("errors", []), default=str),
            },
        )
        conn.commit()


def get_resume_embedding(conn) -> Optional[list[float]]:
    """Return the resume embedding as a list, or None if not present."""
    with get_cursor(conn) as cur:
        cur.execute("SELECT embedding FROM resume LIMIT 1")
        row = cur.fetchone()
        if row and row["embedding"] is not None:
            # pgvector returns a string like "[0.1,0.2,...]"
            return _parse_pgvector(row["embedding"])
        return None


def _parse_pgvector(v):
    if isinstance(v, list):
        return v
    return list(map(float, re.findall(r"-?[\d.eE+-]+", v or "")))