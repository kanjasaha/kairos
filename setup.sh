#!/usr/bin/env bash
# Kairos — one-command setup for macOS (requires Homebrew, or installs it)
# Usage:  ./setup.sh
# Then:   npm start
# Open:   http://localhost:7246
#
# What this script does:
#   1. Ensures Homebrew is installed (installs it if missing, with one sudo prompt)
#   2. Installs Node, Python, PostgreSQL@16, pgvector via Homebrew
#   3. Starts PostgreSQL, creates the kairos database
#   4. Creates a Python venv, installs Python dependencies
#   5. npm install, runs DB migrations, builds the React frontend
#   6. Prints the URL to open
#
# What this script does NOT do:
#   - Set your SMTP env vars (for email digest) — see README
#   - Set your LLM API key — that's done in the app (Settings → LLM Provider)
#   - Run on Linux/Windows — macOS only for now (Homebrew-specific)
#
# Re-runnable: safe to run multiple times. Skips anything already installed.

set -euo pipefail

GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
RED='\033[0;31m'
NC='\033[0m'

echo_step() { echo -e "\n${BLUE}==>${NC} $1"; }
echo_ok()   { echo -e "${GREEN}  ✓${NC} $1"; }
echo_warn() { echo -e "${YELLOW}  !${NC} $1"; }
echo_err()  { echo -e "${RED}  ✗${NC} $1"; }

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$REPO_ROOT"

# ---------------------------------------------------------------------------
# 1. Homebrew
# ---------------------------------------------------------------------------
echo_step "Checking Homebrew..."

if ! command -v brew &>/dev/null; then
    echo_warn "Homebrew not found. Installing (this may prompt for your password)..."
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
    # Add brew to PATH for this session (Apple Silicon)
    if [ -x /opt/homebrew/bin/brew ]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
    elif [ -x /usr/local/bin/brew ]; then
        eval "$(/usr/local/bin/brew shellenv)"
    fi
    if ! command -v brew &>/dev/null; then
        echo_err "Homebrew install failed. Install manually from https://brew.sh and re-run."
        exit 1
    fi
    echo_ok "Homebrew installed"
else
    echo_ok "Homebrew present"
fi

# ---------------------------------------------------------------------------
# 2. Node, Python, PostgreSQL, pgvector
# ---------------------------------------------------------------------------
echo_step "Checking Node..."

if ! command -v node &>/dev/null; then
    echo "  Installing Node via Homebrew..."
    brew install node
    echo_ok "Node installed ($(node --version))"
else
    echo_ok "Node present ($(node --version))"
fi

echo_step "Checking Python 3..."

if ! command -v python3 &>/dev/null; then
    echo "  Installing Python via Homebrew..."
    brew install python
    echo_ok "Python installed ($(python3 --version))"
else
    echo_ok "Python present ($(python3 --version))"
fi

echo_step "Checking PostgreSQL..."

if ! command -v psql &>/dev/null; then
    echo "  Installing PostgreSQL 16 via Homebrew..."
    brew install postgresql@16
    echo_ok "PostgreSQL installed"
else
    echo_ok "PostgreSQL present ($(psql --version))"
fi

# Start PostgreSQL if not running
if ! psql -lqt &>/dev/null 2>&1; then
    echo_step "Starting PostgreSQL..."
    brew services start postgresql@16 2>/dev/null || brew services start postgresql 2>/dev/null
    sleep 2
    if ! psql -lqt &>/dev/null 2>&1; then
        echo_err "Could not start PostgreSQL. Try: brew services start postgresql@16"
        exit 1
    fi
    echo_ok "PostgreSQL started"
else
    echo_ok "PostgreSQL already running"
fi

# Create the kairos database if it doesn't exist
echo_step "Creating kairos database (if needed)..."
if ! psql -lqt | cut -d'|' -f1 | grep -qw kairos 2>/dev/null; then
    createdb kairos
    echo_ok "Database 'kairos' created"
else
    echo_ok "Database 'kairos' already exists"
fi

# Install pgvector extension
echo_step "Installing pgvector extension..."
if ! psql -d kairos -c "SELECT 1 FROM pg_extension WHERE extname='vector'" -t | grep -q 1 2>/dev/null; then
    brew install pgvector 2>/dev/null || true
    psql -d kairos -c "CREATE EXTENSION IF NOT EXISTS vector;" 2>/dev/null || echo_warn "pgvector install skipped (may need manual install: brew install pgvector)"
    if psql -d kairos -c "SELECT 1 FROM pg_extension WHERE extname='vector'" -t | grep -q 1 2>/dev/null; then
        echo_ok "pgvector extension enabled"
    else
        echo_warn "pgvector not enabled — scoring may fail. Install with: brew install pgvector"
    fi
else
    echo_ok "pgvector already enabled"
fi

# ---------------------------------------------------------------------------
# 3. Python venv + dependencies
# ---------------------------------------------------------------------------
echo_step "Setting up Python environment..."

if [ ! -d ".venv" ]; then
    python3 -m venv .venv
    echo_ok "Virtual environment created"
else
    echo_ok "Virtual environment already exists"
fi

echo "  Installing Python dependencies..."
.venv/bin/pip install --quiet --upgrade pip 2>/dev/null || true
.venv/bin/pip install --quiet psycopg2-binary requests sentence-transformers 2>&1 | tail -3
echo_ok "Python dependencies installed"

# ---------------------------------------------------------------------------
# 4. Node dependencies + migrations + frontend build
# ---------------------------------------------------------------------------
echo_step "Installing Node dependencies..."

if [ ! -d "node_modules" ]; then
    npm install --silent
    echo_ok "Node dependencies installed"
else
    echo_ok "Node dependencies already present"
fi

echo_step "Running database migrations..."
npm run migrate 2>&1 | tail -3
echo_ok "Migrations applied"

echo_step "Building React frontend..."
if [ -d "frontend/node_modules" ]; then
    (cd frontend && npm install --silent 2>/dev/null)
else
    (cd frontend && npm install --silent)
fi
(cd frontend && npm run build 2>&1 | tail -3)
echo_ok "Frontend built"

# ---------------------------------------------------------------------------
# 5. Done
# ---------------------------------------------------------------------------
echo_step "Setup complete."
echo ""
echo -e "${GREEN}Kairos is ready.${NC}"
echo ""
echo "  Next step:  ${BLUE}npm start${NC}"
echo "  Then open:   ${BLUE}http://localhost:7246${NC}"
echo ""
echo "  First time in the app:"
echo "    1. Go to Settings → LLM Provider"
echo "    2. Choose a provider (Fireworks / Together / Anthropic)"
echo "    3. Paste your API key and consent"
echo "    4. Go to Resume → upload your resume"
echo "    5. Go to Preferences → write what you're looking for"
echo "    6. Go to Sources → add target companies"
echo "    7. Tomorrow morning: check your email"
echo ""
echo "  For email digest, set these env vars before npm start:"
echo "    export KAIROS_EMAIL_TO='you@example.com'"
echo "    export KAIROS_SMTP_HOST='smtp.gmail.com'"
echo "    export KAIROS_SMTP_PORT='587'"
echo "    export KAIROS_SMTP_USER='you@gmail.com'"
echo "    export KAIROS_SMTP_PASSWORD='your-app-password'"
echo ""