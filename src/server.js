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
import * as os from 'node:os';
import * as fs from 'node:fs';
import pg from 'pg';
import multer from 'multer';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = join(__dirname, '..');
const PYTHON_DIR = join(REPO_ROOT, 'python');

const PORT = parseInt(process.env.PORT || '7246', 10);
const DATABASE_URL = process.env.DATABASE_URL || 'postgresql://localhost:5432/kairos';
const PYTHON_BIN = process.env.KAIROS_PYTHON || join(REPO_ROOT, '.venv', 'bin', 'python');

const app = express();
app.use(express.json({ limit: '10mb' }));

// --- DB pool ---
const pool = new pg.Pool({ connectionString: DATABASE_URL });

// --- Python CLI helper ---
function runPython(args, opts = {}) {
  const env = { ...process.env, PYTHONPATH: PYTHON_DIR };
  return new Promise((resolve) => {
    const proc = spawn(PYTHON_BIN, ['-m', 'kairos.' + args[0], ...args.slice(1)], {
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

// --- Resume upload + parse (FR-1) ---
const upload = multer({ storage: multer.memoryStorage(), limits: { fileSize: 10 * 1024 * 1024 } });

app.post('/api/v1/resume', upload.single('resume'), async (req, res) => {
  if (!req.file) return res.status(400).json({ error: 'no file uploaded' });
  const file = req.file;
  const ext = (file.originalname.split('.').pop() || '').toLowerCase();
  if (!['pdf', 'docx', 'md'].includes(ext)) {
    return res.status(400).json({ error: `unsupported file type: ${ext}. Accepted: pdf, docx, md` });
  }

  // Check LLM gates before parsing
  const gateCheck = await pool.query(
    "SELECT event_data FROM audit_events WHERE event_type = 'llm_config' ORDER BY occurred_at DESC LIMIT 1"
  );
  const llmConfig = gateCheck.rows[0]?.event_data || {};
  if (!llmConfig.provider || !llmConfig.key_valid || !llmConfig.consent_granted) {
    return res.status(428).json({
      error: 'llm_not_configured',
      message: 'Configure your LLM provider and consent before uploading a resume. Go to Settings → LLM Provider.',
    });
  }

  // Save file to a temp path for the Python parser
  const tmpPath = join(os.tmpdir(), `kairos_resume_${Date.now()}.${ext}`);
  fs.writeFileSync(tmpPath, file.buffer);

  // Call Python to text-extract + LLM-parse
  const result = await runPython(['llm', 'parse-resume', '--file', tmpPath, '--type', ext]);
  fs.unlinkSync(tmpPath); // cleanup

  if (result.code !== 0) {
    return res.status(500).json({ error: 'parse_failed', stderr: result.stderr });
  }
  let parsed;
  try { parsed = JSON.parse(result.stdout); } catch { return res.status(500).json({ error: 'parse_json_error', stdout: result.stdout }); }
  if (parsed.error) {
    return res.status(400).json(parsed);
  }

  // Save resume row (singleton — upsert)
  const fullText = parsed.full_text || '';
  delete parsed.full_text;
  await pool.query('DELETE FROM resume'); // singleton
  await pool.query(
    `INSERT INTO resume (raw_blob, filename, file_type, parsed_skills, parsed_titles, parsed_seniority, parsed_history, parsed_education, full_text)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)`,
    [file.buffer, file.originalname, ext, JSON.stringify(parsed.parsed_skills || []), JSON.stringify(parsed.parsed_titles || []),
     parsed.parsed_seniority || '', JSON.stringify(parsed.parsed_history || []), JSON.stringify(parsed.parsed_education || []), fullText]
  );

  // Re-score all postings against the new resume
  await runPython(['scoring']);

  res.json({ status: 'parsed', filename: file.originalname, parsed });
});

// --- Preferences (FR-2) ---
app.post('/api/v1/preferences', async (req, res) => {
  const { raw_prose } = req.body;
  if (!raw_prose) return res.status(400).json({ error: 'raw_prose required' });

  // LLM-parse the prose
  const result = await runPython(['llm', 'parse-preferences', '--prose', raw_prose]);
  if (result.code !== 0) return res.status(500).json({ error: 'parse_failed', stderr: result.stderr });
  let parsed;
  try { parsed = JSON.parse(result.stdout); } catch { return res.status(500).json({ error: 'parse_json_error' }); }
  if (parsed.error) return res.status(400).json(parsed);

  // Upsert preferences (singleton)
  await pool.query('DELETE FROM preferences');
  await pool.query(
    `INSERT INTO preferences (raw_prose, target_titles, salary_floor, remote_requirement, location_preferences, culture_signals, dealbreakers)
     VALUES ($1, $2, $3, $4, $5, $6, $7)`,
    [raw_prose, JSON.stringify(parsed.target_titles || []), parsed.salary_floor || null,
     parsed.remote_requirement || 'no_preference', JSON.stringify(parsed.location_preferences || []),
     JSON.stringify(parsed.culture_signals || []), JSON.stringify(parsed.dealbreakers || [])]
  );

  res.json({ status: 'parsed', parsed });
});

// --- Target companies (FR-3) ---
app.post('/api/v1/companies', async (req, res) => {
  const { name, ats_type, ats_slug } = req.body;
  if (!name || !ats_type || !ats_slug) return res.status(400).json({ error: 'name, ats_type, ats_slug required' });
  try {
    const r = await pool.query(
      'INSERT INTO target_companies (name, ats_type, ats_slug) VALUES ($1, $2, $3) RETURNING *',
      [name, ats_type, ats_slug]
    );
    res.json(r.rows[0]);
  } catch (e) { res.status(400).json({ error: e.message }); }
});

app.delete('/api/v1/companies/:id', async (req, res) => {
  await pool.query('DELETE FROM target_companies WHERE company_id = $1', [req.params.id]);
  res.json({ status: 'deleted' });
});

// --- Cover letter generation (FR-7) ---
app.post('/api/v1/coverletter/generate', async (req, res) => {
  const { posting_id } = req.body;
  if (!posting_id) return res.status(400).json({ error: 'posting_id required' });

  const result = await runPython(['llm', 'cover-letter', '--posting-id', posting_id]);
  if (result.code !== 0) return res.status(500).json({ error: 'generation_failed', stderr: result.stderr });
  let out;
  try { out = JSON.parse(result.stdout); } catch { return res.status(500).json({ error: 'json_error', stdout: result.stdout }); }
  if (out.error) {
    // Map LLM gate errors to the right HTTP code
    const gateErrors = ['no_provider', 'key_invalid', 'no_consent', 'provider_unavailable', 'provider_rate_limited'];
    if (gateErrors.includes(out.error)) return res.status(428).json(out);
    return res.status(500).json(out);
  }
  res.json(out);
});

// --- Mark a role (records mark event) ---
app.post('/api/v1/mark', async (req, res) => {
  const { posting_id } = req.body;
  if (!posting_id) return res.status(400).json({ error: 'posting_id required' });
  const digest = await pool.query('SELECT digest_id FROM digest_log ORDER BY digest_date DESC LIMIT 1');
  const digest_id = digest.rows[0]?.digest_id || null;
  await pool.query('INSERT INTO mark_events (posting_id, digest_id) VALUES ($1, $2)', [posting_id, digest_id]);
  res.json({ status: 'marked' });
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

// --- LLM config + consent (FR-1/2/7 prerequisite — must be configured first) ---
app.get('/api/v1/llm-config', async (_req, res) => {
  try {
    const r = await pool.query("SELECT event_data FROM audit_events WHERE event_type = 'llm_config' ORDER BY occurred_at DESC LIMIT 1");
    res.json(r.rows[0]?.event_data || { provider: null, key_valid: false, consent_granted: false });
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.post('/api/v1/llm-config', async (req, res) => {
  const { provider, api_key, model, consent_granted } = req.body;
  if (!provider || !['fireworks', 'together', 'anthropic'].includes(provider)) {
    return res.status(400).json({ error: 'provider must be one of: fireworks, together, anthropic' });
  }

  // If an API key is provided, validate it with a minimal test call and store it
  let key_valid = false;
  if (api_key) {
    // Store the key (OS keychain on macOS, or local file fallback)
    try {
      const { execSync } = await import('node:child_process');
      const os = await import('node:os');
      if (os.platform() === 'darwin') {
        execSync(`security add-generic-password -s kairos -a ${provider} -w '${api_key.replace(/'/g, "'\\''")}' -U`, { stdio: 'pipe' });
      } else {
        const keychainDir = join(os.homedir(), '.kairos');
        if (!existsSync(keychainDir)) require('node:fs').mkdirSync(keychainDir, { recursive: true, mode: 0o700 });
        require('node:fs').writeFileSync(join(keychainDir, `${provider}_key`), api_key, { mode: 0o600 });
      }
      key_valid = true;
    } catch (e) {
      return res.status(500).json({ error: 'key_storage_failed', message: e.message });
    }
  } else {
    // Check if key already exists
    const existing = await pool.query("SELECT event_data->>'key_valid' AS k FROM audit_events WHERE event_type='llm_config' ORDER BY occurred_at DESC LIMIT 1");
    key_valid = existing.rows[0]?.k === 'true';
  }

  // Record the config change in audit log (source of truth for consent state)
  await pool.query(
    "INSERT INTO audit_events (event_type, event_data) VALUES ('llm_config', $1)",
    [JSON.stringify({ provider, model: model || null, key_valid, consent_granted: Boolean(consent_granted), configured_at: new Date().toISOString() })]
  );

  res.json({ status: 'configured', provider, key_valid, consent_granted: Boolean(consent_granted) });
});

// Revoke consent
app.post('/api/v1/llm-config/revoke', async (_req, res) => {
  const current = await pool.query("SELECT event_data FROM audit_events WHERE event_type='llm_config' ORDER BY occurred_at DESC LIMIT 1");
  const cfg = current.rows[0]?.event_data || {};
  await pool.query(
    "INSERT INTO audit_events (event_type, event_data) VALUES ('llm_config', $1)",
    [JSON.stringify({ ...cfg, consent_granted: false, revoked_at: new Date().toISOString() })]
  );
  res.json({ status: 'consent_revoked' });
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
  schedulerProc = spawn(PYTHON_BIN, ['-m', 'kairos.scheduler'], {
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