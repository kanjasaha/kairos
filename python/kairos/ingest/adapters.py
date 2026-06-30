#!/usr/bin/env python3
"""Kairos source adapters — one per ATS / open-feed type.

Per the Software Architecture (doc/14): each adapter implements:
    fetch(base_url, slug=None) -> list[RawPosting]
    normalize(raw) -> NormalizedPosting

All adapters are stateless and isolated: one bad source cannot starve others.
Failures raise AdapterError; the ingest service catches and logs per-source.
"""

import html
import json
import re
from dataclasses import dataclass, field
from typing import Optional

import requests


def _strip_html(text: str) -> str:
    """Unescape HTML entities, strip tags, collapse whitespace."""
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&[a-zA-Z]+;", " ", text)  # any remaining named entities
    text = re.sub(r"\s+", " ", text).strip()
    return text

TIMEOUT_SECONDS = 10
USER_AGENT = "Kairos/0.1 (local job-search agent)"


class AdapterError(Exception):
    pass


@dataclass
class RawPosting:
    raw: dict
    adapter: str
    external_id: str
    source_type: str


@dataclass
class NormalizedPosting:
    external_id: str
    source_type: str
    title: str
    company_name: str
    location: Optional[str]
    compensation: Optional[dict] = None
    description_text: str = ""
    apply_url: str = ""
    published_at: Optional[str] = None


# ---------------------------------------------------------------------------
# Greenhouse — boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
# ---------------------------------------------------------------------------


def greenhouse_fetch(base_url: str, slug: Optional[str] = None) -> list[RawPosting]:
    if not slug:
        return []
    url = base_url.replace("{slug}", slug)
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise AdapterError(f"greenhouse fetch failed: {e}")
    # Greenhouse returns {"jobs": [...]}
    jobs = data.get("jobs", []) if isinstance(data, dict) else []
    out = []
    for job in jobs:
        out.append(RawPosting(raw=job, adapter="greenhouse", external_id=str(job.get("id", "")), source_type="greenhouse"))
    return out


def greenhouse_normalize(raw: RawPosting, company_name: str = "") -> NormalizedPosting:
    job = raw.raw
    desc = _strip_html(job.get("content", "") or "")
    # metadata may carry comp
    comp = None
    metadata = job.get("metadata", []) or []
    for m in metadata:
        if m.get("name", "").lower() in ("compensation", "salary"):
            comp = {"raw": str(m.get("value", ""))}
            break
    return NormalizedPosting(
        external_id=str(job.get("id", "")),
        source_type="greenhouse",
        title=job.get("title", ""),
        company_name=company_name,
        location=(job.get("location", {}) or {}).get("name") if isinstance(job.get("location"), dict) else job.get("location"),
        compensation=comp,
        description_text=desc,
        apply_url=job.get("absolute_url", ""),
        published_at=None,
    )


# ---------------------------------------------------------------------------
# Lever — api.lever.co/v0/postings/{slug}?mode=json
# ---------------------------------------------------------------------------


def lever_fetch(base_url: str, slug: Optional[str] = None) -> list[RawPosting]:
    if not slug:
        return []
    url = base_url.replace("{slug}", slug)
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise AdapterError(f"lever fetch failed: {e}")
    # Lever returns a flat array
    items = data if isinstance(data, list) else data.get("data", [])
    out = []
    for post in items:
        out.append(RawPosting(raw=post, adapter="lever", external_id=str(post.get("id", "")), source_type="lever"))
    return out


def lever_normalize(raw: RawPosting, company_name: str = "") -> NormalizedPosting:
    post = raw.raw
    desc = _strip_html(post.get("description", "") or "")
    # categories may have location, commitment, team
    cats = post.get("categories", {}) or {}
    # lists may carry comp ranges
    comp = None
    for lst in post.get("lists", []) or []:
        if "comp" in (lst.get("text", "") or "").lower() or "salary" in (lst.get("text", "") or "").lower():
            comp = {"raw": str(lst.get("content", ""))}
            break
    return NormalizedPosting(
        external_id=str(post.get("id", "")),
        source_type="lever",
        title=post.get("text", ""),
        company_name=company_name,
        location=cats.get("location") or cats.get("team"),
        compensation=comp,
        description_text=desc + " " + _strip_html(" ".join(lst.get("content", "") for lst in post.get("lists", []) or [])),
        apply_url=post.get("hostedUrl", ""),
        published_at=None,
    )


# ---------------------------------------------------------------------------
# Ashby — api.ashbyhq.com/posting-api/job-board/{slug}
# ---------------------------------------------------------------------------


def ashby_fetch(base_url: str, slug: Optional[str] = None) -> list[RawPosting]:
    if not slug:
        return []
    url = base_url.replace("{slug}", slug)
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise AdapterError(f"ashby fetch failed: {e}")
    items = data.get("postings", []) if isinstance(data, dict) else []
    out = []
    for post in items:
        out.append(RawPosting(raw=post, adapter="ashby", external_id=str(post.get("id", "")), source_type="ashby"))
    return out


def ashby_normalize(raw: RawPosting, company_name: str = "") -> NormalizedPosting:
    post = raw.raw
    desc = _strip_html(post.get("jobDescription", "") or "")
    # Ashby carries comp directly
    comp = None
    comp_obj = post.get("compensation", {})
    if comp_obj and isinstance(comp_obj, dict):
        comp = {
            "salary_min": comp_obj.get("min"),
            "salary_max": comp_obj.get("max"),
            "currency": comp_obj.get("currency"),
            "period": comp_obj.get("interval") or comp_obj.get("period"),
        }
    return NormalizedPosting(
        external_id=str(post.get("id", "")),
        source_type="ashby",
        title=post.get("title", ""),
        company_name=company_name,
        location=post.get("locationName") or post.get("location"),
        compensation=comp,
        description_text=desc,
        apply_url=post.get("applyUrl", "") or post.get("externalUrl", ""),
        published_at=None,
    )


# ---------------------------------------------------------------------------
# RemoteOK — remoteok.com/api (open, no per-company slug)
# ---------------------------------------------------------------------------


def remoteok_fetch(base_url: str, slug: Optional[str] = None) -> list[RawPosting]:
    try:
        resp = requests.get(base_url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise AdapterError(f"remoteok fetch failed: {e}")
    # RemoteOK returns an array whose first item is a legend; the rest are jobs
    items = data if isinstance(data, list) else []
    # skip item 0 if it looks like a legend (no "id")
    jobs = [x for x in items if "id" in x]
    out = []
    for post in jobs:
        out.append(RawPosting(raw=post, adapter="remoteok", external_id=str(post.get("id", "")), source_type="remoteok"))
    return out


def remoteok_normalize(raw: RawPosting, company_name: str = "") -> NormalizedPosting:
    post = raw.raw
    comp = None
    if post.get("salary_min") or post.get("salary_max"):
        comp = {
            "salary_min": post.get("salary_min"),
            "salary_max": post.get("salary_max"),
            "currency": post.get("currency", "USD"),
            "period": post.get("period", "annual"),
        }
    return NormalizedPosting(
        external_id=str(post.get("id", "")),
        source_type="remoteok",
        title=post.get("position", "") or post.get("title", ""),
        company_name=post.get("company", company_name),
        location=post.get("location", ""),
        compensation=comp,
        description_text=post.get("description", "") or post.get("tags", ""),
        apply_url=post.get("url", ""),
        published_at=None,
    )


# ---------------------------------------------------------------------------
# Adapter registry — maps source_type -> (fetch_fn, normalize_fn, needs_slug)
# ---------------------------------------------------------------------------

ADAPTERS = {
    "greenhouse": (greenhouse_fetch, greenhouse_normalize, True),
    "lever": (lever_fetch, lever_normalize, True),
    "ashby": (ashby_fetch, ashby_normalize, True),
    "remoteok": (remoteok_fetch, remoteok_normalize, False),
}

# Stubs for adapters not yet implemented (return empty rather than crashing)
for _stub in ("workable", "recruitee", "smartrecruiters", "personio", "yc", "hn"):
    def _stub_fetch(base_url, slug=None):
        return []
    def _stub_normalize(raw, company_name=""):
        return None
    ADAPTERS.setdefault(_stub, (_stub_fetch, _stub_normalize, True))


def fetch_source(source: dict, slug: Optional[str] = None) -> tuple[list[RawPosting], Optional[Exception]]:
    """Fetch one source. Returns (raw_postings, error). Never raises — errors are caught and returned."""
    source_type = source.get("source_type", "")
    adapter_name = source.get("parser_config", {}).get("adapter", source_type) if isinstance(source.get("parser_config"), dict) else source_type
    fetch_fn, _, _ = ADAPTERS.get(adapter_name, (None, None, None))
    if not fetch_fn:
        return [], AdapterError(f"no adapter for {adapter_name}")
    base_url = source.get("base_url_template", "")
    try:
        return fetch_fn(base_url, slug), None
    except AdapterError as e:
        return [], e
    except Exception as e:
        return [], AdapterError(f"unexpected error in {adapter_name}: {e}")