#!/usr/bin/env python3
"""Kairos scoring engine — the local-only pipeline that scores every active posting against
the user's resume and preferences.

Per doc/13:
  - Six signals (company-rating dropped, OQ-D4): semantic fit, seniority, tech-stack, salary, remote, freshness
  - Default weights: 0.30 / 0.20 / 0.20 / 0.12 / 0.10 / 0.08
  - Normalization: total_score = (sum(weight * signal) / sum(weight_present)) * 100
  - Zero usable signals (OQ-D5): exclude the posting from the digest, never score as zero
  - Embeddings are LOCAL (no cloud call) — enforced by the embedding module

This module reads existing postings and resume/preferences from the DB, embeds new postings locally,
computes the six signals, normalizes, writes scores rows (is_current=True; old rows → is_current=False).
"""

from datetime import datetime, timezone
from typing import Optional

from kairos import db
from kairos.embedding import embed_text, embed_batch


# Default signal weights (doc/13). Company-rating dropped; redistributed as documented.
WEIGHTS = {
    "semantic": 0.30,
    "seniority": 0.20,
    "tech_stack": 0.20,
    "salary": 0.12,
    "remote": 0.10,
    "freshness": 0.08,
}

# Seniority ladder for the seniority signal normalization
SENORITY_LADDER = ["entry", "junior", "mid", "senior", "lead", "staff", "principal", "manager", "director"]


# ---------------------------------------------------------------------------
# Per-signal normalization (each to 0-100 before weighting)
# ---------------------------------------------------------------------------


def _semantic_signal(resume_embedding: list[float], posting_embedding: list[float]) -> Optional[float]:
    """Cosine similarity * 100. Both embeddings are L2-normalized at embed time, so dot product = cosine."""
    if not resume_embedding or not posting_embedding:
        return None
    # local dot product (no network, no cloud)
    dot = sum(a * b for a, b in zip(resume_embedding, posting_embedding))
    dot = max(-1.0, min(1.0, dot))  # clamp for float drift
    return (dot + 1.0) / 2.0 * 100.0  # map [-1,1] to [0,100] for robustness


def _seniority_signal(resume_seniority: str, posting_title: str) -> Optional[float]:
    """Exact match = 100. One level off = 70. Two levels = 40. No match = 0.

    We infer the posting's seniority from its title (keyword detection); this is intentionally
    coarse-grained — it's a ranking signal, not a classifier.
    """
    if not resume_seniority or not posting_title:
        return None
    s = resume_seniority.lower().strip()
    posting_sen = _infer_seniority_from_title(posting_title)
    if posting_sen is None:
        return None
    if s == posting_sen:
        return 100.0
    try:
        i_resume = SENORITY_LADDER.index(s)
        i_post = SENORITY_LADDER.index(posting_sen)
    except ValueError:
        return None
    delta = abs(i_resume - i_post)
    if delta == 1:
        return 70.0
    if delta == 2:
        return 40.0
    return 0.0


def _infer_seniority_from_title(title: str) -> Optional[str]:
    """Best-effort seniority inference from a job title. Returns a value from SENORITY_LADDER."""
    t = title.lower()
    if "principal" in t or "distinguished" in t:
        return "principal"
    if "staff" in t:
        return "staff"
    if "director" in t:
        return "director"
    if "manager" in t:
        return "manager"
    if "lead" in t:
        return "lead"
    if "senior" in t or "sr." in t or "sr " in t:
        return "senior"
    if "junior" in t or "jr." in t or "jr " in t:
        return "junior"
    if "entry" in t or "intern" in t:
        return "entry"
    if any(k in t for k in ("engineer", "analyst", "associate", "developer")):
        return "mid"
    return None


def _tech_stack_signal(resume_skills: list[str], posting_text: str) -> Optional[float]:
    """(overlapping_skills / max(skills_in_resume, skills_in_JD)) * 100."""
    if not resume_skills or not posting_text:
        return None
    jd_lower = posting_text.lower()
    # count resume skills that appear in the JD
    overlap = sum(1 for s in resume_skills if s.lower() in jd_lower)
    # approximate "skills in JD" by the number of resume skills appearing (we don't extract JD keywords separately in v1)
    denom = max(len(resume_skills), overlap, 1)
    if denom == 0:
        return None
    return min(100.0, (overlap / denom) * 100.0)


def _salary_signal(posting_comp: Optional[dict], salary_floor: Optional[float]) -> Optional[float]:
    """If posting salary_max >= salary_floor: 100. If salary_max < floor: (max/floor)*100. No floor set: 100."""
    if not posting_comp:
        return None
    salary_max = posting_comp.get("salary_max") or posting_comp.get("salary_min")
    if salary_max is None:
        return None
    try:
        salary_max = float(salary_max)
    except (TypeError, ValueError):
        return None
    if salary_floor is None or salary_floor <= 0:
        return 100.0  # no floor set → no penalty
    if salary_max >= salary_floor:
        return 100.0
    if salary_floor <= 0:
        return 100.0
    return (salary_max / salary_floor) * 100.0


def _remote_signal(posting_location: Optional[str], remote_requirement: str) -> Optional[float]:
    """Match = 100. Partial = 50. Mismatch = 0. No preference set: 100."""
    if not remote_requirement or remote_requirement == "no_preference":
        return None if not posting_location else 100.0
    if not posting_location:
        return None
    loc_lower = (posting_location or "").lower()
    is_remote = "remote" in loc_lower
    is_onsite = not is_remote and bool(loc_lower)
    want_remote = remote_requirement == "fully_remote"
    want_onsite = remote_requirement == "on_site"
    want_hybrid = remote_requirement == "hybrid"
    if want_remote:
        if is_remote:
            return 100.0
        return 0.0
    if want_onsite:
        if is_onsite and not is_remote:
            return 100.0
        return 0.0
    if want_hybrid:
        if is_remote or is_onsite:
            return 50.0
        return 0.0
    return None


def _freshness_signal(published_at) -> Optional[float]:
    """max(0, 100 - (days_since_published / 30) * 100). Decays linearly to 0 over 30 days.
    Null published_at → default 50 (we don't know, so neutral)."""
    if published_at is None:
        return 50.0
    try:
        if isinstance(published_at, str):
            published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        else:
            published = published_at
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return 50.0
    now = datetime.now(timezone.utc)
    days = (now - published).total_seconds() / 86400.0
    if days < 0:
        return 100.0
    return max(0.0, 100.0 - (days / 30.0) * 100.0)


# ---------------------------------------------------------------------------
# Main scoring entry
# ---------------------------------------------------------------------------


def score_all(conn) -> dict:
    """Score every active posting with no current score (or all, when re-scoring after a resume change).

    Returns a summary: {"scored": N, "excluded_zero_signals": M, "errors": [...]}.
    """
    resume = db.get_resume(conn)
    prefs = db.get_preferences(conn)
    if not resume:
        return {"scored": 0, "excluded_zero_signals": 0, "errors": ["no resume loaded"]}

    resume_embedding = db.get_resume_embedding(conn)
    # If the resume has no embedding yet, compute it now (local only)
    if not resume_embedding:
        resume_embedding = embed_text(resume.get("full_text", ""))
        if resume_embedding:
            with conn.cursor() as cur:
                cur.execute("UPDATE resume SET embedding = %s WHERE resume_id = %s",
                            (_pgvector_literal(resume_embedding), resume["resume_id"]))
                conn.commit()

    resume_skills = resume.get("parsed_skills", []) or []
    resume_seniority = (resume.get("parsed_seniority") or "").lower()

    salary_floor = None
    if prefs:
        sf = prefs.get("salary_floor")
        if sf is not None:
            try:
                salary_floor = float(sf)
            except (TypeError, ValueError):
                salary_floor = None
    remote_requirement = (prefs or {}).get("remote_requirement", "no_preference")

    postings = db.get_all_active_postings(conn)
    # Only score postings with description_text; postings with no text and no other signals
    # will hit the zero-signals exclusion below.
    embeddings = embed_batch([p.get("description_text", "") or "" for p in postings])

    scored = 0
    excluded = 0
    errors = []
    for posting, embedding in zip(postings, embeddings):
        try:
            # Write the embedding back to the posting if missing
            if embedding and posting.get("embedding") is None:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE postings SET embedding = %s WHERE posting_id = %s",
                        (_pgvector_literal(embedding), posting["posting_id"]),
                    )
                    conn.commit()

            result = _score_one(
                posting_id=posting["posting_id"],
                posting_title=posting.get("title", ""),
                posting_text=posting.get("description_text", "") or "",
                posting_comp=posting.get("compensation"),
                posting_location=posting.get("location"),
                published_at=posting.get("published_at"),
                posting_embedding=embedding,
                resume_embedding=resume_embedding,
                resume_skills=resume_skills,
                resume_seniority=resume_seniority,
                salary_floor=salary_floor,
                remote_requirement=remote_requirement,
            )

            if result is None:
                # zero usable signals — exclude
                excluded += 1
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO ingest_log (source_type, status, errors) VALUES (%s, %s, %s)",
                        (posting.get("source_type", ""), "excluded",
                         '{"reason": "zero_usable_signals", "posting_id": "%s"}' % posting["posting_id"]),
                    )
                    conn.commit()
                continue

            # Defensive cap: scores are defined as 0-100; anything else is a bug we want
            # to surface in errors, not crash the batch.
            for k in ("total_score", "semantic_fit_score", "seniority_score", "tech_stack_score",
                      "salary_score", "remote_score", "freshness_score"):
                v = result.get(k)
                if v is not None and (v < 0 or v > 100):
                    errors.append(f"{posting['posting_id']}: {k}={v} out of [0,100]; clamped")
                    result[k] = max(0.0, min(100.0, float(v)))

            db.write_score(conn, result)
            scored += 1
        except Exception as e:  # one posting's error never crashes the batch
            conn.rollback()  # reset the transaction so the next posting isn't aborted
            errors.append(f"{posting.get('posting_id')}: {e}")

    return {"scored": scored, "excluded_zero_signals": excluded, "errors": errors}


def _score_one(
    *, posting_id, posting_title, posting_text, posting_comp, posting_location,
    published_at, posting_embedding, resume_embedding, resume_skills, resume_seniority,
    salary_floor, remote_requirement
) -> Optional[dict]:
    """Compute the six signals, normalize, and return a score row dict — or None if zero usable signals."""
    sem = _semantic_signal(resume_embedding, posting_embedding) if resume_embedding and posting_embedding else None
    sen = _seniority_signal(resume_seniority, posting_title)
    tech = _tech_stack_signal(resume_skills, posting_text)
    sal = _salary_signal(posting_comp, salary_floor)
    rem = _remote_signal(posting_location, remote_requirement)
    fresh = _freshness_signal(published_at)

    signals = {
        "semantic": sem, "seniority": sen, "tech_stack": tech,
        "salary": sal, "remote": rem, "freshness": fresh,
    }
    present = {k: v for k, v in signals.items() if v is not None and WEIGHTS.get(k, 0) > 0}
    missing = [k for k in signals if k not in present]

    total_weight = sum(WEIGHTS.get(k, 0) for k in present)
    if total_weight <= 0:
        return None  # zero usable signals — caller excludes

    # Each signal is already normalized to 0-100; dividing by total_weight gives a value in [0, 100].
    raw = sum(WEIGHTS.get(k, 0) * present[k] for k in present)
    total_score = raw / total_weight  # already in [0, 100] because each signal is 0-100

    return {
        "posting_id": posting_id,
        "total_score": round(total_score, 2),
        "semantic_fit_score": round(sem, 2) if sem is not None else None,
        "seniority_score": round(sen, 2) if sen is not None else None,
        "tech_stack_score": round(tech, 2) if tech is not None else None,
        "salary_score": round(sal, 2) if sal is not None else None,
        "remote_score": round(rem, 2) if rem is not None else None,
        "freshness_score": round(fresh, 2) if fresh is not None else None,
        "signals_present": list(present.keys()),
        "signals_missing": missing,
    }


def _pgvector_literal(vec: list[float]) -> str:
    """Format a list as a pgvector literal: '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{x:.8f}" for x in vec) + "]"


if __name__ == "__main__":
    # CLI: run scoring over all active postings
    import json, sys
    with db.get_conn() as conn:
        result = score_all(conn)
    print(json.dumps(result, default=str))
    sys.exit(0)