#!/usr/bin/env python3
"""Kairos ingest service — fetches active sources, normalizes, dedups, stores postings.

Per doc/14 Flow A and NFR-4: per-source isolation. One bad source cannot starve others.
Per doc/13 OQ-7: hybrid dedup (source-ID first, fallback to company+title+location hash).
"""

import json
import sys
from datetime import datetime, timezone

from kairos import db
from kairos.ingest.adapters import fetch_source, ADAPTERS
from kairos.dedup import dedup_posting


def run_ingest() -> dict:
    """Run a full ingest cycle. Returns a summary of what happened per source."""
    summary = {"sources": {}, "postings_new": 0, "postings_merged": 0, "errors": []}

    with db.get_conn() as conn:
        db.advisory_lock(conn)
        try:
            sources = db.get_active_sources(conn)
            target_companies = db.get_active_target_companies(conn)

            # Build a list of (source, slug, company_name) work items
            # ATS sources are per-company (need slug from target_companies); open feeds don't
            work = []
            for source in sources:
                source_type = source["source_type"]
                parser_config = source.get("parser_config") or {}
                adapter_name = parser_config.get("adapter", source_type) if isinstance(parser_config, dict) else source_type
                _, _, needs_slug = ADAPTERS.get(adapter_name, (None, None, False))
                if needs_slug:
                    # Emit one fetch per target company matching this ATS type
                    for company in target_companies:
                        if company["ats_type"] == source_type:
                            work.append((source, company["ats_slug"], company["name"], company.get("company_id")))
                else:
                    # Open feed — fetch once
                    work.append((source, None, "", None))

            for source, slug, company_name, company_id in work:
                started = datetime.now(timezone.utc)
                source_type = source["source_type"]
                raw_postings, err = fetch_source(source, slug)
                if err is not None:
                    db.write_ingest_log(conn, {
                        "source_type": source_type,
                        "started_at": started,
                        "completed_at": datetime.now(timezone.utc),
                        "postings_fetched": 0,
                        "duplicates_collapsed": 0,
                        "status": "failed",
                        "errors": [{"slug": slug, "error": str(err)}],
                    })
                    summary["sources"][source_type] = {"fetched": 0, "new": 0, "merged": 0, "error": str(err)}
                    summary["errors"].append(f"{source_type}/{slug}: {err}")
                    continue

                # Normalize + dedup each raw posting
                parser_config = source.get("parser_config") or {}
                adapter_name = parser_config.get("adapter", source_type) if isinstance(parser_config, dict) else source_type
                _, normalize_fn, _ = ADAPTERS.get(adapter_name, (None, None, None))
                if not normalize_fn:
                    db.write_ingest_log(conn, {
                        "source_type": source_type, "started_at": started,
                        "completed_at": datetime.now(timezone.utc),
                        "postings_fetched": len(raw_postings), "status": "skipped",
                        "errors": [{"error": "no normalize_fn"}],
                    })
                    continue

                new_count = 0
                merge_count = 0
                norm_errors = []
                for raw in raw_postings:
                    try:
                        normalized = normalize_fn(raw, company_name=company_name)
                        if normalized is None:
                            continue
                        key_or_id, is_merge = dedup_posting(conn, normalized, company_name or normalized.company_name)
                        if is_merge:
                            merge_count += 1
                        else:
                            posting_dict = {
                                "dedup_key": key_or_id,
                                "external_ids": [{"source_type": normalized.source_type, "external_id": normalized.external_id}],
                                "title": normalized.title,
                                "company_name": normalized.company_name or company_name,
                                "company_id": company_id,
                                "location": normalized.location,
                                "compensation": normalized.compensation,
                                "description_text": normalized.description_text,
                                "apply_url": normalized.apply_url,
                                "source_type": normalized.source_type,
                                "published_at": normalized.published_at,
                            }
                            db.insert_posting(conn, posting_dict)
                            new_count += 1
                    except Exception as e:
                        norm_errors.append({"external_id": raw.external_id, "error": str(e)})

                db.write_ingest_log(conn, {
                    "source_type": source_type, "started_at": started,
                    "completed_at": datetime.now(timezone.utc),
                    "postings_fetched": len(raw_postings),
                    "duplicates_collapsed": merge_count,
                    "status": "success" if not norm_errors else "partial",
                    "errors": norm_errors,
                })
                summary["sources"][source_type] = {"fetched": len(raw_postings), "new": new_count, "merged": merge_count}
                summary["postings_new"] += new_count
                summary["postings_merged"] += merge_count

        finally:
            db.advisory_unlock(conn)

    return summary


if __name__ == "__main__":
    result = run_ingest()
    print(json.dumps(result, default=str))
    sys.exit(0)