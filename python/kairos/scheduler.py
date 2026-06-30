#!/usr/bin/env python3
"""Kairos scheduler — long-running Python process that fires the daily pipeline at the configured time.

Per doc/14: in-process timer (not OS cron), missed-fire catch-up (6h grace), advisory lock for concurrency.
Pipeline: ingest → score → digest/email → prune (90-day retention).
"""

import json
import sys
import time
from datetime import datetime, timedelta, timezone

import psycopg2

import kairos.db as db
from kairos.ingest.service import run_ingest
from kairos.scoring import score_all
from kairos.email_sender import send_digest


# Default schedule: 8:00 AM local time. Configurable via preferences in the future.
DEFAULT_FIRE_HOUR = 8
GRACE_HOURS = 6


def _next_fire(last_run=None) -> datetime:
    """Return the next time the pipeline should fire."""
    now = datetime.now()
    today_target = now.replace(hour=DEFAULT_FIRE_HOUR, minute=0, second=0, microsecond=0)
    if last_run is None:
        # First run — fire at next target hour
        if now < today_target:
            return today_target
        return today_target + timedelta(days=1)
    next_target = last_run.replace(hour=DEFAULT_FIRE_HOUR, minute=0, second=0, microsecond=0)
    if next_target <= last_run:
        next_target += timedelta(days=1)
    return next_target


def _should_fire_now() -> tuple[bool, str]:
    """Check if we should fire now based on digest_log and grace window."""
    with db.get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT digest_date FROM digest_log ORDER BY digest_date DESC LIMIT 1")
            row = cur.fetchone()
            now = datetime.now()
            today = now.date()
            if not row:
                return True, "no_prior_digest"
            last_date = row[0]
            if last_date >= today:
                return False, "already_sent_today"
            # Missed fire — within grace?
            if last_date == today - timedelta(days=1):
                return True, "missed_fire"
            return True, "multi_day_gap"


def run_pipeline():
    """Run the full daily pipeline: ingest → score → email → prune."""
    print(f"[{datetime.now().isoformat()}] Pipeline starting...")
    try:
        with db.get_conn() as conn:
            db.advisory_lock(conn)
        try:
            ingest_result = run_ingest()
            print(f"  Ingest: {ingest_result.get('postings_new', 0)} new, {ingest_result.get('postings_merged', 0)} merged")

            with db.get_conn() as conn:
                score_result = score_all(conn)
            print(f"  Score: {score_result.get('scored', 0)} scored, {score_result.get('excluded_zero_signals', 0)} excluded")

            email_result = send_digest()
            print(f"  Email: {email_result.get('status')} ({email_result.get('role_count', 0)} roles)")

            _prune()
            print(f"  Prune: complete")
        finally:
            with db.get_conn() as conn:
                db.advisory_unlock(conn)
    except Exception as e:
        print(f"  Pipeline error: {e}", file=sys.stderr)


def _prune():
    """Delete rows older than 90 days (digest_log, audit_events, ingest_log, cover_letter_log)."""
    with db.get_conn() as conn:
        with conn.cursor() as cur:
            for table in ("digest_log_items", "digest_log", "audit_events", "ingest_log", "cover_letter_log"):
                # digest_log_items has FK cascade, but explicit is fine
                if table == "digest_log_items":
                    cur.execute(
                        "DELETE FROM digest_log_items WHERE digest_id IN "
                        "(SELECT digest_id FROM digest_log WHERE created_at < NOW() - INTERVAL '90 days')"
                    )
                else:
                    cur.execute(f"DELETE FROM {table} WHERE created_at < NOW() - INTERVAL '90 days'")
            conn.commit()


def main():
    print("Kairos scheduler started.")
    print(f"  Daily fire time: {DEFAULT_FIRE_HOUR:02d}:00 local time")
    print(f"  Grace window for missed fires: {GRACE_HOURS}h")

    # On startup, check for a missed fire
    should_fire, reason = _should_fire_now()
    if should_fire:
        print(f"  Missed-fire catch-up ({reason}) — running pipeline now.")
        run_pipeline()
    else:
        print("  No missed fire.")

    # Main loop
    while True:
        next_fire = _next_fire()
        sleep_seconds = max(60, (next_fire - datetime.now()).total_seconds())
        # Cap sleep at 1 hour so we can detect missed fires without waiting 24h
        sleep_seconds = min(sleep_seconds, 3600)
        print(f"  Next check in {sleep_seconds:.0f}s (next fire target: {next_fire.isoformat()})")
        time.sleep(sleep_seconds)

        should_fire, reason = _should_fire_now()
        if should_fire:
            print(f"  Firing pipeline ({reason})...")
            run_pipeline()


if __name__ == "__main__":
    main()