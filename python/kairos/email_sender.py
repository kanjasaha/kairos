#!/usr/bin/env python3
"""Kairos email sender — composes and sends the daily top-10 digest via SMTP.

Per TRD FR-6: one plain-text email per day, deep link per role, honest "no roles" message.
Per TRD failure modes: 3 retries with exponential backoff; failure logged; in-app notification.
"""

import json
import os
import smtplib
import sys
from datetime import date, datetime, timezone
from email.message import EmailMessage

from kairos import db


SMTP_HOST = os.environ.get("KAIROS_SMTP_HOST", "localhost")
SMTP_PORT = int(os.environ.get("KAIROS_SMTP_PORT", "587"))
SMTP_USER = os.environ.get("KAIROS_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("KAIROS_SMTP_PASSWORD", "")
EMAIL_FROM = os.environ.get("KAIROS_EMAIL_FROM", "kairos@localhost")
EMAIL_TO = os.environ.get("KAIROS_EMAIL_TO", "")
APP_PORT = int(os.environ.get("PORT", "7246"))


def compose_digest(conn) -> tuple[list[dict], date]:
    """Build the top-10 list for today. Returns (roles, today_date)."""
    today = date.today()
    prefs = db.get_preferences(conn)
    threshold = 0.0
    if prefs and prefs.get("score_threshold"):
        try:
            threshold = float(prefs["score_threshold"])
        except (TypeError, ValueError):
            threshold = 0.0

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT p.posting_id, p.title, p.company_name, p.location, p.compensation,
                   p.apply_url, s.total_score, s.signals_present, s.signals_missing
            FROM postings p JOIN scores s ON p.posting_id = s.posting_id AND s.is_current = TRUE
            WHERE p.is_active = TRUE AND s.total_score >= %s
            ORDER BY s.total_score DESC LIMIT 10
            """,
            (threshold,),
        )
        rows = cur.fetchall()
    return [dict(r) for r in rows], today


def render_email(roles: list[dict], today: date) -> str:
    """Plain-text body per FR-6."""
    if not roles:
        return (
            f"Kairos — {today.isoformat()}\n\n"
            "No matching roles today.\n\n"
            "Check your target-company list or lower the score threshold in Settings.\n"
        )
    lines = [f"Kairos — your top {len(roles)} roles for {today.isoformat()}", ""]
    for i, r in enumerate(roles, 1):
        comp = ""
        if r.get("compensation"):
            c = r["compensation"]
            if isinstance(c, dict):
                comp = f" | {c.get('salary_min', '')}-{c.get('salary_max', '')} {c.get('currency', '')}"
        missing = r.get("signals_missing") or []
        missing_note = f" (missing: {', '.join(missing)})" if missing else ""
        lines.append(f"{i}. [{r['total_score']}] {r['title']} — {r['company_name']}{comp}")
        if r.get("location"):
            lines.append(f"   {r['location']}")
        lines.append(f"   http://127.0.0.1:{APP_PORT}/role/{r['posting_id']}{missing_note}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def send_digest() -> dict:
    """Compose and send the daily digest. Returns a status dict."""
    from kairos.scoring import score_all

    with db.get_conn() as conn:
        roles, today = compose_digest(conn)
        body = render_email(roles, today)

        # Record the digest log
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO digest_log (digest_date, delivery_status, role_count) VALUES (%s, 'pending', %s) "
                "ON CONFLICT (digest_date) DO UPDATE SET role_count = EXCLUDED.role_count "
                "RETURNING digest_id",
                (today, len(roles)),
            )
            digest_id = cur.fetchone()[0]
            # Clear old items for this date (idempotent re-send)
            cur.execute("DELETE FROM digest_log_items WHERE digest_id = %s", (digest_id,))
            for rank, r in enumerate(roles, 1):
                cur.execute(
                    "INSERT INTO digest_log_items (digest_id, posting_id, rank, score_at_time) "
                    "VALUES (%s, %s, %s, %s)",
                    (digest_id, r["posting_id"], rank, r["total_score"]),
                )
            conn.commit()

        if not EMAIL_TO:
            return {"status": "no_recipient", "digest_id": str(digest_id), "role_count": len(roles),
                    "message": "KAIROS_EMAIL_TO env var not set — digest composed but not sent."}

        msg = EmailMessage()
        msg["From"] = EMAIL_FROM
        msg["To"] = EMAIL_TO
        msg["Subject"] = f"Kairos — your top {len(roles)} roles for {today.isoformat()}"
        msg.set_content(body)

        last_error = None
        for attempt in range(3):
            try:
                with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
                    if server.has_extn("STARTTLS"):
                        server.starttls()
                    if SMTP_USER:
                        server.login(SMTP_USER, SMTP_PASSWORD)
                    server.send_message(msg)
                # Update digest log
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE digest_log SET sent_at = NOW(), delivery_status = 'success' WHERE digest_id = %s",
                        (digest_id,),
                    )
                    conn.commit()
                return {"status": "sent", "digest_id": str(digest_id), "role_count": len(roles)}
            except Exception as e:
                last_error = str(e)
                if attempt < 2:
                    import time
                    time.sleep(5 * (attempt + 1))  # 5s, 10s backoff

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE digest_log SET delivery_status = 'failed', delivery_error = %s WHERE digest_id = %s",
                (last_error, digest_id),
            )
            conn.commit()
        return {"status": "failed", "digest_id": str(digest_id), "role_count": len(roles), "error": last_error}


if __name__ == "__main__":
    result = send_digest()
    print(json.dumps(result, default=str))