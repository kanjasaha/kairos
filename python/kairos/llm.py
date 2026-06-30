#!/usr/bin/env python3
"""Kairos LLM glue module (C9) — the single outbound-LLM boundary.

Per doc/14 and NFR-3, three LLM call categories share one consent gate (provider + key + consent),
with per-call-type whitelists:

  - resume_parse (FR-1): sends extracted resume full_text only
  - preference_parse (FR-2): sends user raw_prose only
  - cover_letter (FR-7): sends parsed resume structure + JD text + style prompt

Nothing else is ever sent. No other component constructs an LLM HTTP request.
All calls require provider configured + key valid + consent granted. Offline → all three disabled.

Provider support: Fireworks AI, Together AI, Anthropic (user BYOK per TOOLSTACK).
"""

import json
import os
import sys
from typing import Optional

import requests

# --- Provider endpoints (chat completions API) ---
PROVIDER_BASE_URLS = {
    "fireworks": "https://api.fireworks.ai/inference/v1/chat/completions",
    "together": "https://api.together.xyz/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
}

PROVIDER_DEFAULT_MODELS = {
    "fireworks": "accounts/fireworks/models/llama-v3-70b-instruct",
    "together": "meta-llama/Llama-3-70b-chat-hf",
    "anthropic": "claude-3-5-sonnet-20241022",
}

# OS keychain key
KEYCHAIN_SERVICE = "kairos"


# --- Whitelists (enforced at call time — see Software Architecture guardrail table) ---

CALL_WHITELISTS = {
    "resume_parse": ["resume_full_text"],
    "preference_parse": ["preference_raw_prose"],
    "cover_letter": ["parsed_resume_structure", "jd_text", "style_prompt"],
}


# --- Consent / key state (read from config in the DB via audit_events) ---

def _read_llm_config() -> dict:
    """Read the current LLM config (provider, consent_granted, key_valid) from the local audit_events log.

    The frontend writes config changes to audit_events with event_type='llm_config'.
    We read the most recent one — this is the source of truth for consent state.
    """
    from kairos import db
    with db.get_conn() as conn:
        with conn.cursor(cursor_factory=__import__("psycopg2").extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT event_data FROM audit_events WHERE event_type = 'llm_config' "
                "ORDER BY occurred_at DESC LIMIT 1"
            )
            row = cur.fetchone()
            if row:
                return row["event_data"] or {}
    return {}


def _read_api_key(provider: str) -> Optional[str]:
    """Read the user's API key. v1: from a local config file (kairos_key.txt) with 0600 perms.

    Future: move to OS keychain (macOS Keychain / Windows Credential Manager / libsecret).
    Per doc/14 key management: never logged, never in source, masked in audit.
    """
    # Try OS keychain first (macOS)
    try:
        import subprocess
        result = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", provider, "-w"],
            capture_output=True, text=True, timeout=2,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except Exception:
        pass

    # Fallback: local encrypted config file (just plaintext for v1, with 0600 perms)
    key_file = os.path.join(os.path.expanduser("~/.kairos"), f"{provider}_key")
    if os.path.exists(key_file):
        try:
            with open(key_file, "r") as f:
                return f.read().strip()
        except Exception:
            return None
    return None


def check_gates(call_type: str) -> tuple[bool, str]:
    """Check all three gates for an LLM call. Returns (allowed, reason_if_blocked).

    Gates are re-checked at call time per doc/14 (defense in depth — revocation is immediate).
    """
    config = _read_llm_config()
    provider = config.get("provider")
    consent_granted = bool(config.get("consent_granted", False))
    key_valid = bool(config.get("key_valid", False))

    if not provider:
        return False, "no_provider"
    if not key_valid:
        return False, "key_invalid"
    if not consent_granted:
        return False, "no_consent"
    if call_type not in CALL_WHITELISTS:
        return False, "unknown_call_type"
    return True, "ok"


# --- LLM call implementation ---

def _call_anthropic(api_key: str, system_prompt: str, user_content: str, model: str) -> tuple[Optional[str], Optional[dict]]:
    """Anthropic messages API. Returns (text, error_dict)."""
    try:
        resp = requests.post(
            PROVIDER_BASE_URLS["anthropic"],
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 4096,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_content}],
            },
            timeout=120,
        )
        if resp.status_code == 401:
            return None, {"error": "key_invalid", "code": 401}
        if resp.status_code == 429:
            return None, {"error": "provider_rate_limited", "code": 429}
        if resp.status_code >= 500:
            return None, {"error": "provider_error", "code": resp.status_code}
        if resp.status_code != 200:
            return None, {"error": "provider_error", "code": resp.status_code, "body": resp.text[:500]}
        data = resp.json()
        # Anthropic: content[0].text
        content = data.get("content", [])
        text = content[0].get("text", "") if content else ""
        return text, None
    except requests.exceptions.Timeout:
        return None, {"error": "provider_unavailable", "code": "timeout"}
    except requests.exceptions.ConnectionError:
        return None, {"error": "provider_unavailable", "code": "conn_error"}
    except Exception as e:
        return None, {"error": "provider_error", "code": "exception", "message": str(e)}


def _call_openai_compat(provider: str, api_key: str, system_prompt: str, user_content: str, model: str) -> tuple[Optional[str], Optional[dict]]:
    """OpenAI-compatible chat completions API (Fireworks, Together). Returns (text, error_dict)."""
    try:
        resp = requests.post(
            PROVIDER_BASE_URLS[provider],
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "max_tokens": 4096,
            },
            timeout=120,
        )
        if resp.status_code == 401:
            return None, {"error": "key_invalid", "code": 401}
        if resp.status_code == 429:
            return None, {"error": "provider_rate_limited", "code": 429}
        if resp.status_code >= 500:
            return None, {"error": "provider_error", "code": resp.status_code}
        if resp.status_code != 200:
            return None, {"error": "provider_error", "code": resp.status_code, "body": resp.text[:500]}
        data = resp.json()
        # OpenAI format: choices[0].message.content
        choices = data.get("choices", [])
        text = choices[0].get("message", {}).get("content", "") if choices else ""
        return text, None
    except requests.exceptions.Timeout:
        return None, {"error": "provider_unavailable", "code": "timeout"}
    except requests.exceptions.ConnectionError:
        return None, {"error": "provider_unavailable", "code": "conn_error"}
    except Exception as e:
        return None, {"error": "provider_error", "code": "exception", "message": str(e)}


def _make_call(provider: str, api_key: str, system_prompt: str, user_content: str, model: str) -> tuple[Optional[str], Optional[dict]]:
    """Dispatch to the right provider. Returns (text, error_dict)."""
    if provider == "anthropic":
        return _call_anthropic(api_key, system_prompt, user_content, model)
    elif provider in ("fireworks", "together"):
        return _call_openai_compat(provider, api_key, system_prompt, user_content, model)
    return None, {"error": "unknown_provider"}


def _log_llm_call(call_type: str, provider: str, data_categories_sent: list[str], char_count: int, success: bool, error_message: str = None, posting_id: str = None):
    """Log every outbound LLM call to the audit log. Local-only, user-inspectable."""
    from kairos import db
    with db.get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO cover_letter_log (posting_id, provider, data_categories_sent, char_count, success, error_message) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (posting_id, provider, data_categories_sent, char_count, success, error_message),
            )
            cur.execute(
                "INSERT INTO audit_events (event_type, event_data) VALUES (%s, %s)",
                ("llm_call", json.dumps({
                    "call_type": call_type, "provider": provider,
                    "data_categories_sent": data_categories_sent,
                    "char_count": char_count, "success": success,
                    "error": error_message,
                }, default=str)),
            )
            conn.commit()


# --- Public call-type functions ---

def parse_resume(resume_full_text: str) -> tuple[Optional[dict], Optional[dict]]:
    """FR-1: parse resume text into structured fields via the LLM.

    Whitelist: only `resume_full_text` is sent. No preferences, postings, scores, config.
    Returns (parsed_structure, error_dict).
    """
    allowed, reason = check_gates("resume_parse")
    if not allowed:
        return None, {"error": reason}

    config = _read_llm_config()
    provider = config["provider"]
    api_key = _read_api_key(provider)
    if not api_key:
        return None, {"error": "key_invalid"}
    model = config.get("model") or PROVIDER_DEFAULT_MODELS[provider]

    system_prompt = (
        "You are a resume parser. Extract structured fields from the resume text. "
        "Return ONLY a JSON object with these exact keys:\n"
        '{"parsed_skills": [string], "parsed_titles": [string], '
        '"parsed_seniority": string (one of: entry, junior, mid, senior, lead, staff, principal, manager, director), '
        '"parsed_history": [{"title": string, "company": string, "start_date": string, "end_date": string|null, "description": string}], '
        '"parsed_education": [{"degree": string, "institution": string, "year": string}]}\n'
        "Do not include any text outside the JSON."
    )
    text, err = _make_call(provider, api_key, system_prompt, resume_full_text, model)
    char_count = len(resume_full_text)
    if err:
        _log_llm_call("resume_parse", provider, ["resume_full_text"], char_count, False, err.get("error"))
        return None, err
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        _log_llm_call("resume_parse", provider, ["resume_full_text"], char_count, False, "json_parse_error")
        return None, {"error": "json_parse_error"}
    _log_llm_call("resume_parse", provider, ["resume_full_text"], char_count, True)
    return parsed, None


def parse_preferences(raw_prose: str) -> tuple[Optional[dict], Optional[dict]]:
    """FR-2: parse freeform preference prose into structured preferences via the LLM.

    Whitelist: only `preference_raw_prose` is sent. No resume, postings, scores, config.
    Returns (parsed_preferences, error_dict).
    """
    allowed, reason = check_gates("preference_parse")
    if not allowed:
        return None, {"error": reason}

    config = _read_llm_config()
    provider = config["provider"]
    api_key = _read_api_key(provider)
    if not api_key:
        return None, {"error": "key_invalid"}
    model = config.get("model") or PROVIDER_DEFAULT_MODELS[provider]

    system_prompt = (
        "You are a preference parser. Extract structured job-search preferences from the user's freeform text. "
        "Return ONLY a JSON object with these exact keys:\n"
        '{"target_titles": [string], "salary_floor": number|null, '
        '"remote_requirement": string (one of: fully_remote, hybrid, on_site, no_preference), '
        '"location_preferences": [string], "culture_signals": [string], "dealbreakers": [string]}\n'
        "If the user is silent on a field, use null (for salary_floor) or an empty array. "
        "Do not include any text outside the JSON."
    )
    text, err = _make_call(provider, api_key, system_prompt, raw_prose, model)
    char_count = len(raw_prose)
    if err:
        _log_llm_call("preference_parse", provider, ["preference_raw_prose"], char_count, False, err.get("error"))
        return None, err
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        _log_llm_call("preference_parse", provider, ["preference_raw_prose"], char_count, False, "json_parse_error")
        return None, {"error": "json_parse_error"}
    _log_llm_call("preference_parse", provider, ["preference_raw_prose"], char_count, True)
    return parsed, None


def generate_cover_letter(parsed_resume: dict, jd_text: str, style_prompt: str = "") -> tuple[Optional[str], Optional[dict]]:
    """FR-7: generate a tailored cover letter from parsed resume + JD via the LLM.

    Whitelist: parsed_resume_structure + jd_text + style_prompt. No preferences, scores, other postings.
    Returns (letter_text, error_dict).
    """
    allowed, reason = check_gates("cover_letter")
    if not allowed:
        return None, {"error": reason}

    config = _read_llm_config()
    provider = config["provider"]
    api_key = _read_api_key(provider)
    if not api_key:
        return None, {"error": "key_invalid"}
    model = config.get("model") or PROVIDER_DEFAULT_MODELS[provider]

    # Style conventions from UID (doc/9): sharp opening thesis, no "please find attached",
    # no name block, plain prose, 150-220 words, no hallucinated experience.
    if not style_prompt:
        style_prompt = (
            "Write a cover letter following these rules:\n"
            "1. Open with a sharp thesis sentence about why this role fits you.\n"
            "2. No 'please find attached' or boilerplate.\n"
            "3. No name or address block at the top.\n"
            "4. 150-220 words. Plain prose, no headers.\n"
            "5. Only reference experience from the resume provided — never invent.\n"
            "6. Address the hiring manager generically if at all.\n"
            "7. Close with one sentence about what you'd bring to the team."
        )

    system_prompt = f"You write cover letters for a job seeker in their own voice.\n{style_prompt}"
    user_content = f"Resume (structured):\n{json.dumps(parsed_resume, indent=2)}\n\nJob description:\n{jd_text}\n\nWrite the cover letter."

    text, err = _make_call(provider, api_key, system_prompt, user_content, model)
    char_count = len(parsed_resume.get("parsed_skills", [])) + len(jd_text)  # rough
    if err:
        _log_llm_call("cover_letter", provider, ["parsed_resume_structure", "jd_text", "style_prompt"], char_count, False, err.get("error"))
        return None, err
    _log_llm_call("cover_letter", provider, ["parsed_resume_structure", "jd_text", "style_prompt"], char_count, True)
    return text, None


# --- CLI entry ---

if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd")
    rp = sub.add_parser("parse-resume", help="Parse a resume file via the LLM")
    rp.add_argument("--file", required=True)
    rp.add_argument("--type", required=True, choices=["pdf", "docx", "md"])
    pp = sub.add_parser("parse-preferences", help="Parse preference prose via the LLM")
    pp.add_argument("--prose", required=True)
    cl = sub.add_parser("cover-letter", help="Generate a cover letter for a posting")
    cl.add_argument("--posting-id", required=True)
    args = p.parse_args()

    if args.cmd == "parse-resume":
        # Text-extract the file locally first (no cloud), then send full_text to LLM
        import subprocess
        if args.type == "md":
            with open(args.file, "r") as f:
                text = f.read()
        elif args.type == "pdf":
            # Requires pdftotext (poppler) or pdfplumber
            try:
                import pdfplumber
                with pdfplumber.open(args.file) as pdf:
                    text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            except ImportError:
                result = subprocess.run(["pdftotext", args.file, "-"], capture_output=True, text=True)
                text = result.stdout
        elif args.type == "docx":
            try:
                from docx import Document
                doc = Document(args.file)
                text = "\n".join(p.text for p in doc.paragraphs)
            except ImportError:
                print(json.dumps({"error": "python-docx not installed; pip install python-docx"}))
                sys.exit(1)
        if not text.strip():
            print(json.dumps({"error": "empty_text_extraction", "message": "Could not extract text. For PDFs, ensure it has a text layer (not a scanned image)."}))
            sys.exit(1)
        parsed, err = parse_resume(text)
        if err:
            print(json.dumps(err))
            sys.exit(1)
        print(json.dumps({"full_text": text, **parsed}))
    elif args.cmd == "parse-preferences":
        parsed, err = parse_preferences(args.prose)
        if err:
            print(json.dumps(err))
            sys.exit(1)
        print(json.dumps(parsed))
    elif args.cmd == "cover-letter":
        from kairos import db
        with db.get_conn() as conn:
            with conn.cursor(cursor_factory=__import__("psycopg2").extras.RealDictCursor) as cur:
                cur.execute("SELECT description_text FROM postings WHERE posting_id = %s", (args.posting_id,))
                posting = cur.fetchone()
                cur.execute("SELECT parsed_skills, parsed_titles, parsed_seniority, parsed_history, parsed_education FROM resume LIMIT 1")
                resume = cur.fetchone()
            if not posting:
                print(json.dumps({"error": "posting_not_found"}))
                sys.exit(1)
            if not resume:
                print(json.dumps({"error": "no_resume"}))
                sys.exit(1)
            letter, err = generate_cover_letter(dict(resume), posting["description_text"])
            if err:
                print(json.dumps(err))
                sys.exit(1)
            # Save the letter
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO cover_letters (posting_id, body, version, provider, char_count, success) "
                    "VALUES (%s, %s, 1, %s, %s, TRUE)",
                    (args.posting_id, letter, _read_llm_config().get("provider", ""), len(letter)),
                )
                conn.commit()
            print(json.dumps({"letter": letter}))