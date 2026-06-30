# Kairos

A local, single-user agent that pulls openings from official job feeds, scores every role against your resume and stated preferences, emails a ranked daily top-10, and — on a single click — drafts a tailored cover letter for any role you want to pursue.

Named for the Greek god of the opportune moment.

---

## Quick start (macOS)

```bash
git clone <this-repo>
cd kairos
./setup.sh      # installs Node, Python, Postgres, deps, builds everything
npm start        # starts the server
```

Then open **http://localhost:7246** in your browser.

`setup.sh` is safe to re-run. It uses Homebrew (installs it if missing), sets up a Python venv, creates the `kairos` database with pgvector, runs migrations, and builds the React frontend.

---

## First-time setup (in the app)

1. **LLM Provider** (Settings → LLM Provider) — choose a provider (Fireworks AI, Together AI, or Anthropic), paste your API key, consent. This enables resume parsing, preference parsing, and cover letter generation. Your key is stored in your OS keychain — never in the cloud, never in the repo.
2. **Resume** (Resume) — upload your resume (PDF, DOCX, or Markdown). Kairos extracts skills, titles, seniority, and history via your configured LLM.
3. **Preferences** (Preferences) — write what you're looking for in plain prose ("Staff Analytics Engineer, fully remote, $200k+, strong data culture"). Kairos parses it into structured search criteria.
4. **Sources** (Sources) — add target companies by their ATS slug (e.g., `stripe` on Greenhouse). Open feeds (RemoteOK, etc.) are pre-configured.
5. **Email** (Email) — set your delivery address and send time. See "Email setup" below.
6. **Tomorrow morning** — check your inbox for your first ranked top-10.

---

## Email setup

The daily digest is sent via SMTP. Set these environment variables before `npm start`:

```bash
export KAIROS_EMAIL_TO="you@example.com"
export KAIROS_SMTP_HOST="smtp.gmail.com"
export KAIROS_SMTP_PORT="587"
export KAIROS_SMTP_USER="you@gmail.com"
export KAIROS_SMTP_PASSWORD="your-app-password"
```

For Gmail, you need an [App Password](https://support.google.com/accounts/answer/185833) (not your regular password).

---

## How it works

```
Your resume + preferences
        │
        ▼
   Daily ingest ──► ATS feeds (Greenhouse, Lever, Ashby, RemoteOK, ...)
        │
        ▼
   Local scoring ──► 0–100 fit score (semantic, seniority, tech-stack, salary, remote, freshness)
        │              ◄── embeddings computed locally (never sent to a cloud API)
        ▼
   Daily email ──► top 10 ranked roles, with a link back to the app
        │
        ▼
   Click a role ──► generate cover letter (via your LLM key) ──► review, edit, download
```

**Privacy:** Your data stays on your machine. The only outbound data flows are:
- ATS feeds (read-only, public, no user data sent)
- Email digest (role summaries + a link, no resume/preferences/cover letters)
- LLM calls (resume parsing, preference parsing, cover letter generation) — to your configured provider, under your key, with your consent

Everything else — scoring, embeddings, configuration, history — is local.

---

## Tech stack

- **Node** (ESM, Node ≥ 20) — API server, serves the built React UI
- **React + Vite** — frontend
- **Python** — ingest, scoring, LLM glue, scheduler
- **PostgreSQL + pgvector** — local database (embedded, not Docker)
- **sentence-transformers (all-MiniLM-L6-v2)** — local embeddings for resume-JD semantic matching

No Tauri, no Electron, no installer. Clone, `./setup.sh`, `npm start`, open your browser.

---

## Configuration

| Setting | Where | Default |
|---|---|---|
| LLM provider + key | Settings → LLM Provider | (none — required) |
| Resume | Resume screen | (none — required) |
| Preferences | Preferences screen | (none — required) |
| Target companies | Sources screen | (none — add at least one) |
| Email delivery | `KAIROS_EMAIL_TO` env var | (none — required for digest) |
| SMTP relay | `KAIROS_SMTP_*` env vars | localhost:587 |
| Score threshold | Email Settings | 0 (all scored roles) |
| Daily fire time | Scheduler (hardcoded for v1) | 8:00 AM local |
| App port | `PORT` env var | 7246 |
| Database URL | `DATABASE_URL` env var | postgresql://localhost:5432/kairos |

---

## Project structure

```
kairos/
├── setup.sh              # one-command bootstrap (macOS)
├── package.json          # Node app + deps
├── src/
│   └── server.js         # Node API server (Express) + Python CLI spawner
├── db/
│   ├── migrate.js        # tiny migration runner
│   └── migrations/
│       └── 001_init.sql   # schema (11 tables, pgvector, seed sources)
├── python/
│   └── kairos/
│       ├── db.py          # psycopg2 access layer
│       ├── dedup.py       # hybrid dedup (source-ID + hash)
│       ├── embedding.py   # local sentence-transformers (384-dim, ONNX-ready)
│       ├── scoring.py     # 6-signal scoring engine
│       ├── llm.py         # LLM glue (3 call types: resume parse, pref parse, cover letter)
│       ├── email_sender.py# SMTP digest sender
│       ├── scheduler.py   # daily pipeline (ingest → score → email → prune)
│       └── ingest/
│           ├── adapters.py# Greenhouse, Lever, Ashby, RemoteOK (workable/etc stubbed)
│           └── service.py  # ingest orchestrator
├── frontend/
│   ├── src/
│   │   ├── App.jsx        # all screens (LLM, resume, prefs, sources, email, roles, detail, letter, dashboard)
│   │   ├── main.jsx
│   │   └── styles.css
│   └── dist/              # built static UI (served by Node)
└── doc/                   # product documents (PR/FAQ, PRD, TRD, architecture, UID, etc.)
```

---

## Free

Kairos is free to download and use. No subscription, no paid tier, no hosted version. It runs on your own machine using your own resources. Your LLM API key is your only cost.

---

## License

MIT