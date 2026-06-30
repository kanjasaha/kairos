# Kairos — Project Memory

**Last updated:** 2026-06-30
**Status:** v1 built and verified locally. Ready for the user to run and test.

---

## What Kairos is

A local, single-user job-search agent. Pulls openings from official ATS feeds (Greenhouse, Lever, Ashby, RemoteOK), scores every role against the user's resume and preferences using local embeddings, emails a daily top-10, and generates a tailored cover letter on demand via the user's own LLM key (BYOK — Fireworks / Together / Anthropic).

Named for the Greek god of the opportune moment. Part of the aiNarada family. Free, no subscription, no hosted version.

---

## Design phase (complete — all docs approved and committed)

All design documents live in `doc/` and follow the aiNarada numbered-doc-chain pattern, stripped from the Metis doc set by the template-curator skill.

| Doc | Title | Owner role (skill) | Status |
|---|---|---|---|
| 1.CONTEXT.md | Product context — hand-off for PM | Human | Approved |
| 2.TOOLSTACK.md | aiNarada family toolstack guardrail (verbatim copy) | Family-wide | Approved |
| 3.METRIC_DICTIONARY.md | Mark rate + roles surfaced per day (cut from 7 to 2) | data-architect-databricks | Approved |
| 5.PR_FAQ.md | Press release + external/internal FAQ | pm-agent-amazon | Approved (8.5/10) |
| 6.PRD_CONCISE.md | One-page product spec | pm-agent-amazon | Approved |
| 8.PRD_DETAILED.md | Full PRD — 8 FRs, 8 NFRs, user stories, metrics | pm-agent-amazon | Approved (8/10) |
| 9.UID.md | UI details — 10 screens, design goals, user flows | design-agent-apple | Approved |
| 10.TRD_CONCISE.md | One-page technical requirements | solutions-architect-amazon | Approved |
| 11.TRD_DETAILED.md | Full TRD — FRs, NFRs, integrations, security, failure modes | solutions-architect-amazon | Approved (8.5/10) |
| 12.PROGRAM_PLAN.md | TPM program plan — commitment, milestones, critical path, RAID | tpm-agent-amazon | Approved |
| 13.DATA_ARCHITECTURE.md | Data model, embedding strategy, scoring formula, retention | data-architect-databricks | Approved |
| 14.SOFTWARE_ARCHITECTURE.md | Component decomposition, API contracts, flows, error handling | software-architect-amazon | Approved |
| README.md | Doc fill-in order routed to role-agent skills | template-curator | Approved |

### Key design decisions (one-way doors — frozen)

- **Free, no subscription** — portfolio piece, builds credibility for the platform
- **Local single-user only** — no multi-tenant, no hosted SaaS in v1
- **Tier-1 official feeds only** — Greenhouse, Lever, Ashby, Workable, Recruitee, SmartRecruiters, Personio + open feeds (YC, Wellfound, RemoteOK, HN). No scraping (Tier-3 opt-in only, deferred). No Tier-2 aggregator in v1.
- **Graceful degradation** — missing signals dropped per-posting, score normalized over present signals. Zero usable signals → excluded from digest.
- **Headline metric: mark rate** — >=20% within 30 days. Roles surfaced per day is the only other metric.
- **LLM: user-BYOK cloud** (Fireworks / Together / Anthropic). No local LLM, no bundled key. Cloud BYOK is TOOLSTACK-mandated.
- **Embeddings: local** — sentence-transformers all-MiniLM-L6-v2 (384-dim) via ONNX. No text leaves the machine during scoring.
- **Company-rating signal dropped** — no viable free API (Glassdoor has no open API).
- **Dedup: hybrid** — source-ID mapping first, fallback to SHA256(company + title + location).
- **Cold-start: forward-only** with optional 14-day backfill toggle.
- **Distribution: local web app** — no Tauri, no Electron, no installer. Clone + `./setup.sh` + `npm start` + open localhost. GitHub-hosted.
- **Privacy boundary** — three LLM call categories share one consent gate: resume parsing (FR-1), preference parsing (FR-2), cover letter generation (FR-7). Everything else stays local.

### Governed changes applied during design

1. **LLM key config before resume upload** — the LLM provider/key/consent is the first setup screen. Resume and preference parsing use the BYOK LLM, not a local rule-based parser.
2. **Local web app only** — removed Tauri/Electron/Rust from the stack. Users clone and run via localhost.
3. **Metric dictionary cut** — from 7 metrics to 2 (mark rate + roles surfaced).
4. **Embeddings privacy fix** — mandated local embedding model after catching that cloud embeddings would break the "exactly three outbound flows" privacy claim.
5. **Deep link fallback** — `http://127.0.0.1:{PORT}/role/{id}` is the primary deep link (custom `kairos://` scheme is secondary, blocked by Gmail/Outlook web).
6. **Cover letter style conventions** — 9 rules: sharp opening thesis, no "please find attached," no name block, 150–220 words, no hallucinated experience.

---

## Implementation (Batches A–C complete, D skipped)

Batch D (automated tests) was skipped per the user — for a local single-user tool shipped ASAP, acceptance conditions are verified by running the app. Tests catch regressions later, not ship v1.

### Batch A — scaffold, schema, ingest, dedup, scoring (verified end-to-end)

| File | What |
|---|---|
| `package.json` | Node app deps (express, multer, pg) |
| `db/migrate.js` | Tiny migration runner (per OQ-SA5) |
| `db/migrations/001_init.sql` | 11 tables, pgvector HNSW index, seed 10 built-in sources |
| `python/kairos/__init__.py` | Python package |
| `python/kairos/db.py` | psycopg2 access layer, advisory locks, posting/score/resume queries |
| `python/kairos/dedup.py` | Hybrid dedup (source-ID first, hash fallback) |
| `python/kairos/embedding.py` | Local sentence-transformers all-MiniLM-L6-v2 (384-dim) |
| `python/kairos/ingest/adapters.py` | Greenhouse, Lever, Ashby, RemoteOK live; workable/recruitee/etc stubbed |
| `python/kairos/ingest/service.py` | Per-source isolated ingest orchestrator |
| `python/kairos/scoring.py` | 6-signal scoring engine, graceful degradation, zero-signals exclusion |
| `python/requirements.txt` | psycopg2-binary, sentence-transformers, requests |

**Verified on the user's macOS machine (2026-06-30):**
- Migration applied cleanly against PostgreSQL 16 + pgvector
- Real Greenhouse Stripe API: 477 postings ingested (484 fetched, 7 deduped)
- Real RemoteOK API: 100 postings ingested
- Local embedding model downloaded and ran (all-MiniLM-L6-v2, 384-dim)
- Scoring: 577 postings scored, 0 errors, 0 excluded
- Top-10 ranking makes sense — Stripe Staff roles surface at the top matching the test resume
- Bug found and fixed: scoring formula had a `* 100` doubling (each signal was already 0-100)

### Batch B — LLM glue, email, scheduler, Node API (verified)

| File | What |
|---|---|
| `python/kairos/llm.py` | LLM glue module (C9) — 3 call types: resume_parse, preference_parse, cover_letter. Whitelist per call type. 3-gate consent check at call time. Anthropic + OpenAI-compat (Fireworks/Together). |
| `python/kairos/email_sender.py` | SMTP digest sender, 3x retry with backoff, digest_log + items recording |
| `python/kairos/scheduler.py` | Long-running Python scheduler — daily pipeline (ingest → score → email → prune), missed-fire catch-up (6h grace), advisory lock |
| `src/server.js` | Node API server — REST API (/api/v1/*), serves built React UI, spawns Python CLI workers, starts scheduler |

**REST API endpoints:**
- `GET /api/v1/health` — DB health check
- `GET /api/v1/config` — resume, preferences, companies, sources
- `POST /api/v1/ingest` — manual ingest + score trigger
- `GET /api/v1/postings` — top-10 (or N) scored roles
- `GET /api/v1/postings/:id` — single posting detail
- `POST /api/v1/resume` — upload + parse (FR-1, gate-checked)
- `POST /api/v1/preferences` — parse preference prose (FR-2)
- `POST/DELETE /api/v1/companies` — target company CRUD (FR-3)
- `POST /api/v1/coverletter/generate` — cover letter generation (FR-7, gate-checked)
- `POST /api/v1/mark` — mark a role to pursue
- `GET/POST /api/v1/llm-config` — LLM provider/key/consent config
- `POST /api/v1/llm-config/revoke` — revoke consent
- `GET /role/:id` — deep link route (browser-accessible)

**Verified:**
- Server starts, DB connected, API responds
- LLM config endpoint records consent state in audit_events
- Resume upload gate-checks LLM config, returns 428 if not configured
- Postings endpoint returns real Stripe data with scores
- With test/fake Anthropic key: LLM calls return `key_invalid` (expected behavior — gates work)

### Batch C — React frontend (verified build + serve)

| File | What |
|---|---|
| `frontend/package.json` | React + Vite deps |
| `frontend/vite.config.js` | Vite config, dev proxy to localhost:7246 |
| `frontend/src/main.jsx` | React entry |
| `frontend/src/App.jsx` | All 10 screens, hash routing, score badges, privacy lines |
| `frontend/src/styles.css` | Apple HIG-inspired design system (SF Pro, 4pt grid, semantic color) |

**Screens implemented:**
- S1 LLM Provider Settings (first-run — provider + key + consent)
- S2 Resume Upload (drag-drop + parse)
- S3 Preferences (prose → parsed)
- S4 Source Configuration (companies + feeds)
- S5 Email Settings
- S6 Daily Role List (top-10 ranked, score badges with signal-missing)
- S7 Role Detail (full posting + score breakdown + generate button)
- S8 Cover Letter Review (edit + download)
- S9 Dashboard (mark rate + roles surfaced)

**Verified:**
- `npm run build` produces static assets (164 KB JS gzipped)
- Node serves the built UI at `http://localhost:7246/`
- API endpoints respond alongside the static UI

### Setup + README

| File | What |
|---|---|
| `setup.sh` | One-command macOS bootstrap — installs Homebrew (if needed), Node, Python, PostgreSQL@16, pgvector, creates venv, runs migrations, builds frontend |
| `README.md` | GitHub-facing readme — quick start, first-time setup, how it works, tech stack, configuration, project structure |
| `.gitignore` | node_modules, .venv, __pycache__, .DS_Store, .env |

---

## How to run (end user)

```bash
git clone <repo>
cd kairos
./setup.sh
npm start
```

Open `http://localhost:7246`.

For email digest, set env vars before `npm start`:
```bash
export KAIROS_EMAIL_TO="you@example.com"
export KAIROS_SMTP_HOST="smtp.gmail.com"
export KAIROS_SMTP_PORT="587"
export KAIROS_SMTP_USER="you@gmail.com"
export KAIROS_SMTP_PASSWORD="your-app-password"
```

---

## Open items (not blocking ship, tracked for v1.1+)

- **Batch D skipped** — automated tests (acceptance conditions from the TRD). For v1, the user verifies by running the app.
- **Email settings screen** — saves to local config, but SMTP env vars are still required. v1.1 should move SMTP config into the DB.
- **Cold-start choice screen (S10)** — not implemented in frontend (forward-only is the default; backfill toggle deferred).
- **ATS adapters** — Greenhouse, Lever, Ashby, RemoteOK are live. Workable, Recruitee, SmartRecruiters, Personio, YC, HN are stubbed (return empty).
- **Email open rate** — not instrumented (tracking pixels require a remote server, violates local-privacy tenet).
- **Code-signing** — N/A (no installer; local web app).
- **Cover-letter export format** — .txt only in v1 (DOCX/PDF export deferred).
- **Mark action** — clicking "Generate Cover Letter" is the mark (per UID OQ-DS3). recorded on click (intent), not on successful generation.

---

## Governance — how this was built

This project was built using role-agent skills from the kanja-agents skill library, orchestrated by the TPM (tpm-agent-amazon). Each role produced its artifact, the TPM verified (gate 1), the human approved (gate 2), and the TPM committed. Changes to approved work re-entered the gate via the governing document.

Roles invoked:
- **template-curator** — stripped Metis doc set to a template skeleton for Kairos
- **tpm-agent-amazon** — orchestrated the program, routed work, verified artifacts, committed milestones
- **pm-agent-amazon** — wrote PR/FAQ (doc 5), PRD concise (doc 6), PRD detailed (doc 8)
- **solutions-architect-amazon** — wrote TRD concise (doc 10), TRD detailed (doc 11)
- **data-architect-databricks** — wrote data architecture (doc 13), metric dictionary (doc 3)
- **software-architect-amazon** — wrote software architecture (doc 14)
- **design-agent-apple** — wrote UID (doc 9)
- **senior-software-engineer-amazon** (via sub-agents + TPM verification on real machine) — implemented the code (Batches A, B, C)

---

## Git history

```
de19473 Batch A: scaffold, schema, pgvector migrations, source adapters, dedup, local embeddings, scoring engine
b1411b9 Batch B: LLM glue module (3 call types), email sender, scheduler, Node REST API
941c991 Batch C: React frontend — all 10 screens per UID
67897aa Batch C + setup: setup.sh, README, gitignore
+ design-doc commits (PR/FAQ, PRD, TRD, data arch, software arch, UID, program plan, governed changes)
```