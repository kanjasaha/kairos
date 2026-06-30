// Kairos — local web app server. Node ESM, Node >= 20.
// Per the Software Architecture (doc 14):
//   - Serves the built React static UI at http://localhost:{PORT}
//   - REST API on /api/v1/*
//   - Spawns Python CLI workers for ingest, scoring, LLM tasks
//   - Starts the Python scheduler as a child process
//
// Run with: npm start (after `npm install` and `npm run migrate`)

import express from 'express';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { existsSync } from 'node:fs';
import pg from 'pg';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = join(__dirname, '..');
const PYTHON_DIR = join(REPO_ROOT, 'python');

const PORT = parseInt(process.env.PORT || '7246', 10);
const DATABASE_URL = process.env.DATABASE_URL || 'postgresql://localhost:5432/kairos';

const app = express();
app.use(express.json({ limit: '10mb' }));

// --- DB pool ---
const pool = new pg.Pool({ connectionString: DATABASE_URL });

// --- Python CLI helper ---
function runPython(args, opts = {}) {
  const env = { ...process.env, PYTHONPATH: PYTHON_DIR };
  return new Promise((resolve) => {
    const proc = spawn('python3', ['-m', 'kairos.' + args[0], ...args.slice(1)], {
      cwd: join(PYTHON_DIR),
      env,
    });
    let stdout = '';
    let stderr = '';
    proc.stdout.on('data', (d) => (stdout += d.toString()));
    proc.stderr.on('data', (d) => (stderr += d.toString()));
    proc.on('close', (code) => resolve({ code, stdout, stderr }));
  });
}

// --- Static UI (served after `npm run build:frontend`) ---
const FRONTEND_BUILD = join(REPO_ROOT, 'frontend', 'dist');
if (existsSync(FRONTEND_BUILD)) {
  app.use(express.static(FRONTEND_BUILD));
} else {
  app.get('/', (_req, res) => res.send(
    '<html><body><h1>Kairos</h1><p>Frontend not built yet. Run <code>npm run build:frontend</code> after writing the React app.</p><p>API is live at <code>/api/v1/health</code>.</p></body></html>'
  ));
}

// ---------------------------------------------------------------------------
// REST API — /api/v1/*
// ---------------------------------------------------------------------------

app.get('/api/v1/health', async (_req, res) => {
  try {
    const r = await pool.query('SELECT NOW() as now');
    res.json({ status: 'ok', db: 'connected', time: r.rows[0].now });
  } catch (e) {
    res.status(500).json({ status: 'error', error: e.message });
  }
});

app.get('/api/v1/config', async (_req, res) => {
  try {
    const resume = await pool.query('SELECT resume_id, filename, file_type, parsed_skills, parsed_titles, parsed_seniority, parsed_history, parsed_education, created_at FROM resume LIMIT 1');
    const prefs = await pool.query('SELECT * FROM preferences LIMIT 1');
    const companies = await pool.query('SELECT * FROM target_companies ORDER BY name');
    const sources = await pool.query('SELECT * FROM sources ORDER BY source_type');
    res.json({
      resume: resume.rows[0] || null,
      preferences: prefs.rows[0] || null,
      target_companies: companies.rows,
      sources: sources.rows,
    });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Trigger an ingest + scoring run manually (async — returns immediately)
app.post('/api/v1/ingest', async (_req, res) => {
  const ingest = await runPython(['ingest.service']);
  const scoring = await runPython(['scoring']);
  res.json({ ingest: ingest.stdout ? JSON.parse(ingest.stdout) : { stderr: ingest.stderr }, scoring: scoring.stdout ? JSON.parse(scoring.stdout) : { stderr: scoring.stderr } });
});

// Get current top-10 postings (the daily-digest preview)
app.get('/api/v1/postings', async (req, res) => {
  try {
    const limit = Math.min(parseInt(req.query.limit || '10', 10), 50);
    const r = await pool.query(`
      SELECT p.posting_id, p.title, p.company_name, p.location, p.compensation,
             p.apply_url, p.source_type, p.published_at, p.first_seen_at,
             s.total_score, s.semantic_fit_score, s.seniority_score, s.tech_stack_score,
             s.salary_score, s.remote_score, s.freshness_score,
             s.signals_present, s.signals_missing
      FROM postings p JOIN scores s ON p.posting_id = s.posting_id AND s.is_current = TRUE
      WHERE p.is_active = TRUE
      ORDER BY s.total_score DESC LIMIT $1
    `, [limit]);
    res.json({ postings: r.rows });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Get a single posting's full detail (for the role-detail screen)
app.get('/api/v1/postings/:id', async (req, res) => {
  try {
    const r = await pool.query(`
      SELECT p.*, s.total_score, s.semantic_fit_score, s.seniority_score, s.tech_stack_score,
             s.salary_score, s.remote_score, s.freshness_score, s.signals_present, s.signals_missing
      FROM postings p LEFT JOIN scores s ON p.posting_id = s.posting_id AND s.is_current = TRUE
      WHERE p.posting_id = $1
    `, [req.params.id]);
    if (r.rows.length === 0) return res.status(404).json({ error: 'not found' });
    res.json(r.rows[0]);
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Mark a role to pursue (records the mark event)
app.post('/api/v1/postings/:id/mark', async (req, res) => {
  try {
    const digest = await pool.query('SELECT digest_id FROM digest_log ORDER BY digest_date DESC LIMIT 1');
    const digest_id = digest.rows[0]?.digest_id || null;
    await pool.query('INSERT INTO mark_events (posting_id, digest_id) VALUES ($1, $2)', [req.params.id, digest_id]);
    res.json({ status: 'marked' });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// --- LLM config + consent ---
app.get('/api/v1/llm-config', async (_req, res) => {
  try {
    const r = await pool.query('SELECT event_data FROM audit_events WHERE event_type = $$llm_config$$ ORDER BY occurred_at DESC LIMIT 1');
    res.json(r.rows[0]?.event_data || { provider: null, consent_granted: false });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// --- Deep link route: /role/{id} → role detail (browser-accessible) ---
app.get('/role/:id', async (req, res) => {
  // If the frontend build exists, send it and let the React router handle /role/:id
  if (existsSync(join(FRONTEND_BUILD, 'index.html'))) {
    res.sendFile(join(FRONTEND_BUILD, 'index.html'));
  } else {
    res.redirect(`/api/v1/postings/${req.params.id}`);
  }
});

// --- Start the scheduler (long-running Python child process) ---
let schedulerProc = null;
function startScheduler() {
  if (schedulerProc) return;
  const env = { ...process.env, PYTHONPATH: PYTHON_DIR };
  schedulerProc = spawn('python3', ['-m', 'kairos.scheduler'], {
    cwd: PYTHON_DIR,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  schedulerProc.stdout.on('data', (d) => console.log('[scheduler]', d.toString().trim()));
  schedulerProc.stderr.on('data', (d) => console.error('[scheduler]', d.toString().trim()));
  schedulerProc.on('exit', (code) => {
    console.log(`[scheduler] exited with ${code}`);
    schedulerProc = null;
  });
  console.log('Scheduler started.');
}

// --- Start ---
app.server = app.listen(PORT, '127.0.0.1', () => {
  console.log(`Kairos running at http://localhost:${PORT}`);
  console.log(`Open http://localhost:${PORT} in your browser.`);
  startScheduler();
});

export default app;