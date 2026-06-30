#!/usr/bin/env python3
"""Kairos dedup module — hybrid dedup: source-ID mapping first, fallback to company+title+location hash.

Per doc/13 OQ-7 resolution and NFR-5: same role appears once; distinct roles never merged.
Conservative hash (exact normalization) makes false-merge effectively impossible;
missed dedup is acceptable (the user sees two copies, ignores one).
"""

import hashlib
import re
import unicodedata


def _normalize_text(s: str) -> str:
    """Aggressive but conservative normalization for the dedup hash key.

    Conservative means: we collapse whitespace and case, strip punctuation, but we do NOT
    expand abbreviations (SF vs San Francisco stays distinct). False-merge is the worse error
    per NFR-5, so we err on the side of treating slightly different strings as different roles.
    """
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = s.lower().strip()
    # collapse punctuation to spaces, then collapse whitespace
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def compute_dedup_key(company_name: str, title: str, location: str) -> str:
    """SHA256 of normalized company || title || location. 64-char hex string."""
    parts = [ _normalize_text(company_name), _normalize_text(title), _normalize_text(location or "") ]
    raw = "||".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def dedup_posting(conn, normalized, company_name: str) -> tuple[str, bool]:
    """Resolve a normalized posting to a dedup outcome.

    Returns (posting_id_or_dedup_key, is_merge) where:
      - if is_merge True, the first element is an existing posting_id (source-ID match)
      - if is_merge False, the first element is a dedup_key for a new insert or existing hash match

    Never false-merges (per NFR-5)."""
    from kairos import db

    source_type = normalized.source_type
    external_id = normalized.external_id

    # 1) Source-ID mapping first: does any existing posting's external_ids contain this source+id?
    if external_id:
        existing = db.find_posting_by_external_id(conn, source_type, external_id)
        if existing:
            # merge: secondary source for an existing posting
            db.merge_posting(conn, existing["posting_id"], {"external_id": external_id, **normalized.__dict__}, source_type)
            return existing["posting_id"], True

    # 2) Hash fallback: company + title + location
    dedup_key = compute_dedup_key(company_name, normalized.title, normalized.location or "")

    existing_by_hash = db.find_posting_by_dedup_key(conn, dedup_key)
    if existing_by_hash:
        # hash match — same role likely seen from another source
        db.touch_posting(conn, dedup_key, source_type)
        return dedup_key, True

    return dedup_key, False