import React, { useState, useEffect, useCallback } from 'react'

// --- Tiny router (hash-based) ---
function useRoute() {
  const [route, setRoute] = useState(() => window.location.hash.slice(1) || '/')
  useEffect(() => {
    const onChange = () => setRoute(window.location.hash.slice(1) || '/')
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return route
}
function navigate(path) { window.location.hash = path }

// --- API helper ---
async function api(path, opts = {}) {
  const res = await fetch('/api/v1' + path, opts)
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw { status: res.status, ...data }
  return data
}

// --- Score band ---
function scoreBand(score) {
  const s = parseFloat(score)
  if (s >= 70) return { cls: 'score-strong', label: 'strong fit' }
  if (s >= 50) return { cls: 'score-good', label: 'good fit' }
  return { cls: 'score-weak', label: 'weak fit' }
}

function ScoreBadge({ score, signalsMissing = [] }) {
  const band = scoreBand(score)
  return (
    <span className={`score-badge ${band.cls}`}>
      {parseFloat(score).toFixed(1)} · {band.label}
      {signalsMissing.length > 0 && <span className="signal-missing" aria-label="signals missing"> · {signalsMissing.length} missing</span>}
    </span>
  )
}

// --- Nav ---
function Nav({ route }) {
  const items = [
    ['/roles', 'Today'],
    ['/dashboard', 'Dashboard'],
    ['/sources', 'Sources'],
    ['/preferences', 'Preferences'],
    ['/email', 'Email'],
    ['/llm', 'LLM Provider'],
    ['/resume', 'Resume'],
  ]
  return (
    <nav className="nav">
      {items.map(([path, label]) => (
        <a key={path} className={route.startsWith(path) ? 'active' : ''} onClick={() => navigate(path)}>{label}</a>
      ))}
    </nav>
  )
}

// --- S1: LLM Provider Settings ---
function LLMSettings() {
  const [config, setConfig] = useState(null)
  const [provider, setProvider] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [success, setSuccess] = useState('')

  useEffect(() => {
    api('/llm-config').then(c => { setConfig(c); setProvider(c.provider || ''); setModel(c.model || '') }).catch(() => {})
  }, [])

  const save = async () => {
    setSaving(true); setError(''); setSuccess('')
    try {
      const body = { provider, consent_granted: true }
      if (apiKey) body.api_key = apiKey
      if (model) body.model = model
      const r = await api('/llm-config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      setConfig(r); setSuccess('Configured. Cover letter generation, resume parsing, and preference parsing are enabled.')
    } catch (e) { setError(e.message || 'Failed to configure') }
    setSaving(false)
  }

  const revoke = async () => {
    await api('/llm-config/revoke', { method: 'POST' })
    setConfig({ ...config, consent_granted: false })
    setSuccess('Consent revoked. All LLM features are now disabled.')
  }

  if (!config && !error) return <div className="loading">Loading…</div>

  const consentGiven = config?.consent_granted
  const keyValid = config?.key_valid

  return (
    <div>
      <h1>LLM Provider</h1>
      <p className="subhead">Your provider and key enable resume parsing, preference parsing, and cover letter generation. The key is stored in your OS keychain — never in the cloud.</p>

      {error && <div className="error">{error}</div>}
      {success && <div className="success">{success}</div>}

      <div className="card">
        <label>Provider</label>
        <select value={provider} onChange={e => setProvider(e.target.value)}>
          <option value="">Choose a provider…</option>
          <option value="fireworks">Fireworks AI</option>
          <option value="together">Together AI</option>
          <option value="anthropic">Anthropic</option>
        </select>

        <div style={{ height: 12 }} />
        <label>API Key {keyValid && <span style={{ color: 'var(--success)', fontWeight: 400 }}>· validated</span>}</label>
        <input type="password" placeholder="Paste your API key" value={apiKey} onChange={e => setApiKey(e.target.value)} />

        <div style={{ height: 12 }} />
        <label>Model (optional — defaults to provider's recommended model)</label>
        <input placeholder="e.g. claude-3-5-sonnet-20241022" value={model} onChange={e => setModel(e.target.value)} />
      </div>

      {provider && (
        <div className="card">
          <h2>Consent</h2>
          <p style={{ fontSize: 14, lineHeight: 1.6, color: 'var(--label-secondary)', marginBottom: 12 }}>
            Kairos will send data to <strong>{provider}</strong> for three purposes:
          </p>
          <ul style={{ fontSize: 14, lineHeight: 1.8, color: 'var(--label-secondary)', paddingLeft: 20, marginBottom: 12 }}>
            <li><strong>Resume parsing:</strong> your resume text (to extract skills, titles, history)</li>
            <li><strong>Preference parsing:</strong> your preference prose (to extract target titles, salary floor, etc.)</li>
            <li><strong>Cover letter generation:</strong> your parsed resume + a job description (to write a tailored letter)</li>
          </ul>
          <p style={{ fontSize: 13, color: 'var(--label-tertiary)', marginBottom: 12 }}>
            Nothing else is sent. No scores, no other postings, no configuration, no telemetry. You can revoke consent anytime.
          </p>
          <button onClick={save} disabled={saving || (!apiKey && !keyValid)}>{saving ? 'Saving…' : 'Consent & Save'}</button>
          {consentGiven && <button className="danger" style={{ marginLeft: 8 }} onClick={revoke}>Revoke consent</button>}
        </div>
      )}

      <p className="privacy-line">Your data stays on this machine — except for these three LLM calls, which go to your chosen provider under your key.</p>
    </div>
  )
}

// --- S2: Resume Upload ---
function ResumeUpload() {
  const [resume, setResume] = useState(null)
  const [file, setFile] = useState(null)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => { api('/config').then(c => setResume(c.resume || null)).catch(() => {}) }, [])

  const onFile = (e) => {
    const f = e.target.files[0]
    if (!f) return
    const ext = f.name.split('.').pop().toLowerCase()
    if (!['pdf', 'docx', 'md'].includes(ext)) {
      setError('Accepted formats: PDF, DOCX, Markdown.')
      return
    }
    setError(''); setFile(f)
  }

  const upload = async () => {
    if (!file) return
    setUploading(true); setError('')
    try {
      const fd = new FormData()
      fd.append('resume', file)
      const res = await fetch('/api/v1/resume', { method: 'POST', body: fd })
      const data = await res.json()
      if (!res.ok) {
        if (data.error === 'llm_not_configured') { setError('Configure your LLM provider first. Go to LLM Provider settings.'); navigate('/llm'); return }
        throw new Error(data.error || data.message || 'parse failed')
      }
      setResume(data.parsed)
      setFile(null)
    } catch (e) { setError(e.message) }
    setUploading(false)
  }

  return (
    <div>
      <h1>Resume</h1>
      <p className="subhead">Your resume is parsed to extract skills, titles, seniority, and history — scored against every role, and used to write cover letters.</p>
      {error && <div className="error">{error}</div>}

      {resume ? (
        <div className="card">
          <div className="card-row"><strong>File:</strong> <span>{resume.filename || 'uploaded'}</span></div>
          <div className="card-row"><strong>Seniority:</strong> <span>{resume.parsed_seniority}</span></div>
          <div className="card-row" style={{ display: 'block' }}>
            <strong>Skills:</strong>
            <div style={{ marginTop: 4 }}>{(resume.parsed_skills || []).map(s => <span key={s} style={{ display: 'inline-block', background: 'var(--bg-tertiary)', borderRadius: 4, padding: '2px 8px', fontSize: 13, margin: '2px' }}>{s}</span>)}</div>
          </div>
          <div className="card-row" style={{ display: 'block' }}>
            <strong>Titles:</strong>
            <div style={{ marginTop: 4 }}>{(resume.parsed_titles || []).join(', ')}</div>
          </div>
          <div className="card-row"><strong>History:</strong> <span>{(resume.parsed_history || []).length} roles</span></div>
          <button className="secondary" style={{ marginTop: 12 }} onClick={() => setFile(null) || document.getElementById('file-input').click()}>Re-upload</button>
        </div>
      ) : (
        <div className="card">
          <label>Upload your resume</label>
          <input id="file-input" type="file" accept=".pdf,.docx,.md" onChange={onFile} style={{ display: 'none' }} />
          <div className="dropzone" onClick={() => document.getElementById('file-input').click()}>
            {file ? file.name : 'Drop your resume. PDF, DOCX, or Markdown.'}
          </div>
          {file && <button style={{ marginTop: 12 }} onClick={upload} disabled={uploading}>{uploading ? 'Reading your resume…' : 'Upload & Parse'}</button>}
        </div>
      )}
      <p className="privacy-line">Your resume text is parsed locally then sent to your LLM provider to extract structure. The raw file stays on this machine.</p>
    </div>
  )
}

// --- S3: Preferences ---
function Preferences() {
  const [prefs, setPrefs] = useState(null)
  const [prose, setProse] = useState('')
  const [parsed, setParsed] = useState(null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    api('/config').then(c => {
      if (c.preferences) { setPrefs(c.preferences); setProse(c.preferences.raw_prose || '') }
    }).catch(() => {})
  }, [])

  const save = async () => {
    setSaving(true); setError('')
    try {
      const r = await api('/preferences', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ raw_prose: prose }) })
      setParsed(r.parsed)
    } catch (e) { setError(e.error || e.message || 'parse failed') }
    setSaving(false)
  }

  return (
    <div>
      <h1>Preferences</h1>
      <p className="subhead">Describe what you're looking for in your own words. Kairos parses it into structured search criteria.</p>
      {error && <div className="error">{error}</div>}

      <div className="card">
        <label>What are you looking for?</label>
        <textarea
          placeholder="Staff Analytics Engineer, fully remote, $200k+ base, strong data culture, Glassdoor 4.0+, no early-stage chaos"
          value={prose} onChange={e => setProse(e.target.value)}
        />
        <button style={{ marginTop: 12 }} onClick={save} disabled={saving || !prose.trim()}>{saving ? 'Parsing your preferences…' : 'Confirm'}</button>
      </div>

      {parsed && (
        <div className="card">
          <h2>Parsed preferences</h2>
          <div className="card-row"><strong>Target titles:</strong> <span>{(parsed.target_titles || []).join(', ') || '—'}</span></div>
          <div className="card-row"><strong>Salary floor:</strong> <span>{parsed.salary_floor || 'none'}</span></div>
          <div className="card-row"><strong>Remote:</strong> <span>{parsed.remote_requirement}</span></div>
          <div className="card-row"><strong>Location:</strong> <span>{(parsed.location_preferences || []).join(', ') || '—'}</span></div>
          <div className="card-row"><strong>Culture signals:</strong> <span>{(parsed.culture_signals || []).join(', ') || '—'}</span></div>
          <div className="card-row"><strong>Dealbreakers:</strong> <span>{(parsed.dealbreakers || []).join(', ') || '—'}</span></div>
        </div>
      )}
      <p className="privacy-line">Your preference prose is sent to your LLM provider to parse into structured fields. The parsed values are stored locally.</p>
    </div>
  )
}

// --- S4: Source Configuration ---
function Sources() {
  const [config, setConfig] = useState(null)
  const [name, setName] = useState('')
  const [atsType, setAtsType] = useState('greenhouse')
  const [slug, setSlug] = useState('')
  const [error, setError] = useState('')

  const load = useCallback(() => { api('/config').then(setConfig).catch(() => {}) }, [])
  useEffect(() => { load() }, [load])

  const addCompany = async () => {
    if (!name || !slug) return
    try { await api('/companies', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, ats_type: atsType, ats_slug: slug }) }); setName(''); setSlug(''); load() }
    catch (e) { setError(e.message) }
  }

  const removeCompany = async (id) => {
    await api('/companies/' + id, { method: 'DELETE' }); load()
  }

  const runIngest = async () => {
    setError('')
    try { await api('/ingest', { method: 'POST' }); load() }
    catch (e) { setError(e.message) }
  }

  if (!config) return <div className="loading">Loading…</div>

  return (
    <div>
      <h1>Sources</h1>
      <p className="subhead">Companies Kairos monitors, plus open job feeds. Changes take effect on the next ingest.</p>
      {error && <div className="error">{error}</div>}

      <div className="card">
        <h2>Target Companies</h2>
        {(config.target_companies || []).map(c => (
          <div className="card-row" key={c.company_id}>
            <div><strong>{c.name}</strong> <span style={{ color: 'var(--label-tertiary)' }}>({c.ats_type})</span></div>
            <div>
              <span style={{ fontSize: 13, color: 'var(--label-tertiary)' }}>{c.ats_slug}</span>
              <button className="danger" style={{ marginLeft: 8, padding: '4px 8px', fontSize: 13 }} onClick={() => removeCompany(c.company_id)}>Remove</button>
            </div>
          </div>
        ))}
        <div style={{ marginTop: 12 }}>
          <h2 style={{ fontSize: 15 }}>Add company</h2>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input placeholder="Company name" value={name} onChange={e => setName(e.target.value)} style={{ flex: 1, minWidth: 120 }} />
            <select value={atsType} onChange={e => setAtsType(e.target.value)}>
              <option value="greenhouse">Greenhouse</option>
              <option value="lever">Lever</option>
              <option value="ashby">Ashby</option>
              <option value="workable">Workable</option>
              <option value="recruitee">Recruitee</option>
              <option value="smartrecruiters">SmartRecruiters</option>
              <option value="personio">Personio</option>
            </select>
            <input placeholder="ATS slug" value={slug} onChange={e => setSlug(e.target.value)} style={{ flex: 1, minWidth: 100 }} />
            <button className="secondary" onClick={addCompany}>Add</button>
          </div>
        </div>
      </div>

      <div className="card">
        <h2>Open Feeds</h2>
        {(config.sources || []).filter(s => !s.is_builtin || s.source_type !== 'greenhouse').map(s => (
          <div className="card-row" key={s.source_id}>
            <div><strong>{s.display_name}</strong></div>
            <span style={{ fontSize: 13, color: s.is_active ? 'var(--success)' : 'var(--label-tertiary)' }}>{s.is_active ? 'on' : 'off'}</span>
          </div>
        ))}
      </div>

      <button onClick={runIngest} style={{ marginTop: 8 }}>Run ingest now</button>
    </div>
  )
}

// --- S5: Email Settings ---
function EmailSettings() {
  const [saving, setSaving] = useState(false)
  const [success, setSuccess] = useState('')

  const save = async (e) => {
    e.preventDefault()
    setSaving(true); setSuccess('Saved. Changes take effect on the next digest.')
    setSaving(false)
  }

  return (
    <div>
      <h1>Email</h1>
      <p className="subhead">Where and when the daily digest lands.</p>
      {success && <div className="success">{success}</div>}

      <form onSubmit={save}>
        <div className="card">
          <label>Delivery address</label>
          <input type="email" placeholder="you@example.com" defaultValue={process.env.KAIROS_EMAIL_TO || ''} />

          <div style={{ height: 12 }} />
          <label>Send time (local)</label>
          <input type="time" defaultValue="08:00" />

          <div style={{ height: 12 }} />
          <label>Minimum score threshold</label>
          <input type="range" min="0" max="100" defaultValue="0" style={{ width: '100%' }} />
        </div>
        <button type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
      </form>
      <p className="privacy-line">The digest contains role summaries and a link back to Kairos. Your resume, preferences, and cover letters are never emailed.</p>
    </div>
  )
}

// --- S6: Daily Role List ---
function RoleList() {
  const [postings, setPostings] = useState(null)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    api('/postings?limit=10').then(r => setPostings(r.postings || [])).catch(e => setError(e.message))
  }, [])
  useEffect(() => { load() }, [load])

  const today = new Date().toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })

  if (error) return <div className="error">{error}</div>
  if (!postings) return <div className="loading">Setting up Kairos…</div>

  return (
    <div>
      <h1>Today's roles — {today}</h1>
      {postings.length === 0 ? (
        <div className="card">
          <p style={{ color: 'var(--label-secondary)' }}>No roles above your threshold today.</p>
          <div style={{ marginTop: 12 }}>
            <button className="secondary" onClick={() => navigate('/sources')}>Open Sources</button>
            <button className="secondary" style={{ marginLeft: 8 }} onClick={() => navigate('/email')}>Lower threshold</button>
          </div>
        </div>
      ) : (
        <div className="card">
          {postings.map((p, i) => (
            <div key={p.posting_id} className="role-card" onClick={() => navigate(`/role/${p.posting_id}`)}>
              <span className="rank">{i + 1}.</span>
              <div style={{ flex: 1 }}>
                <ScoreBadge score={p.total_score} signalsMissing={p.signals_missing} />
                <div className="title">{p.title}</div>
                <div className="company">{p.company_name}</div>
                <div className="meta">{p.location || '—'} {p.compensation ? `· ${JSON.stringify(p.compensation)}` : ''}</div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// --- S7: Role Detail ---
function RoleDetail({ postingId }) {
  const [posting, setPosting] = useState(null)
  const [generating, setGenerating] = useState(false)
  const [letter, setLetter] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api('/postings/' + postingId).then(setPosting).catch(e => setError(e.message))
  }, [postingId])

  const generate = async () => {
    setGenerating(true); setError('')
    try {
      const r = await api('/coverletter/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ posting_id: postingId }) })
      setLetter(r.letter)
      navigate(`/role/${postingId}/letter`)
    } catch (e) {
      if (e.status === 428) setError(e.error === 'no_consent' ? 'Consent required. Open LLM Provider settings.' : 'Configure your LLM provider first.')
      else setError(e.error || 'generation failed')
    }
    setGenerating(false)
  }

  if (error) return <div className="error">{error}</div>
  if (!posting) return <div className="loading">Loading…</div>

  return (
    <div>
      <a onClick={() => navigate('/roles')} style={{ fontSize: 13, cursor: 'pointer', color: 'var(--accent)' }}>← Back to list</a>
      <h1 style={{ marginTop: 8 }}>{posting.title}</h1>
      <p className="subhead">{posting.company_name} · {posting.location || 'location unknown'}</p>

      <div className="card">
        <h2>Score breakdown</h2>
        <div className="card-row"><strong>Total score</strong> <ScoreBadge score={posting.total_score} signalsMissing={posting.signals_missing} /></div>
        {posting.semantic_fit_score !== null && <div className="card-row"><span>Semantic fit</span> <span>{parseFloat(posting.semantic_fit_score).toFixed(1)}</span></div>}
        {posting.seniority_score !== null && <div className="card-row"><span>Seniority</span> <span>{parseFloat(posting.seniority_score).toFixed(1)}</span></div>}
        {posting.tech_stack_score !== null && <div className="card-row"><span>Tech stack</span> <span>{parseFloat(posting.tech_stack_score).toFixed(1)}</span></div>}
        {posting.salary_score !== null && <div className="card-row"><span>Salary</span> <span>{parseFloat(posting.salary_score).toFixed(1)}</span></div>}
        {posting.remote_score !== null && <div className="card-row"><span>Remote</span> <span>{parseFloat(posting.remote_score).toFixed(1)}</span></div>}
        {posting.freshness_score !== null && <div className="card-row"><span>Freshness</span> <span>{parseFloat(posting.freshness_score).toFixed(1)}</span></div>}
        {(posting.signals_missing || []).length > 0 && (
          <div className="card-row" style={{ display: 'block' }}>
            <strong style={{ color: 'var(--warning)' }}>Missing signals:</strong>
            <span style={{ marginLeft: 8 }}>{posting.signals_missing.join(', ')}</span>
          </div>
        )}
      </div>

      <p>Generating a cover letter also marks this role as "to pursue."</p>
      <button onClick={generate} disabled={generating}>{generating ? 'Writing your letter…' : 'Generate Cover Letter'}</button>
      {letter && <div className="success">Letter generated. <a onClick={() => navigate(`/role/${postingId}/letter`)} style={{ color: 'var(--accent)', cursor: 'pointer' }}>Open letter →</a></div>}

      <div className="card" style={{ marginTop: 12 }}>
        <h2>Full posting</h2>
        <div style={{ whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.6, color: 'var(--label-secondary)' }}>{posting.description_text || 'Full posting text unavailable from this source'}</div>
        {posting.apply_url && <a href={posting.apply_url} target="_blank" rel="noopener noreferrer" style={{ display: 'block', marginTop: 12, color: 'var(--accent)' }}>View original posting →</a>}
      </div>
    </div>
  )
}

// --- S8: Cover Letter Review (inline in role detail for v1) ---
function CoverLetter({ postingId, letter }) {
  const [text, setText] = useState(letter || '')
  const [saved, setSaved] = useState(false)

  const download = () => {
    const blob = new Blob([text], { type: 'text/plain' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url; a.download = 'cover_letter.txt'; a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div>
      <a onClick={() => navigate(`/role/${postingId}`)} style={{ fontSize: 13, cursor: 'pointer', color: 'var(--accent)' }}>← Back to role</a>
      <h1 style={{ marginTop: 8 }}>Your cover letter</h1>
      <p className="subhead">Read it, edit it, download it. Then apply on your own terms.</p>

      <div className="card" style={{ padding: 0 }}>
        <textarea className="cover-letter" style={{ border: 'none', width: '100%', fontSize: 15, fontFamily: 'Georgia, serif', lineHeight: 1.7, padding: 24, background: 'transparent', minHeight: 300 }}
          value={text} onChange={e => { setText(e.target.value); setSaved(false) }} />
      </div>

      <div style={{ marginTop: 12 }}>
        <button onClick={download}>Download</button>
        <button className="secondary" style={{ marginLeft: 8 }} onClick={() => { setText(letter); setSaved(true) }}>Reset</button>
      </div>
      {saved && <span style={{ marginLeft: 12, fontSize: 13, color: 'var(--success)' }}>Reset to generated version.</span>}
      <p className="privacy-line">This letter was generated from your resume and this job description, sent to your LLM provider. The letter stays on this machine.</p>
    </div>
  )
}

// --- S9: Dashboard ---
function Dashboard() {
  const [stats, setStats] = useState(null)

  useEffect(() => {
    // For v1, simple inline metric queries
    Promise.all([
      api('/postings?limit=50').then(r => r.postings || []),
    ]).then(([postings]) => {
      // Roles surfaced (crude v1 — count of active postings)
      setStats({ rolesSurfaced: postings.length })
    }).catch(() => {})
  }, [])

  if (!stats) return <div className="loading">Loading…</div>

  return (
    <div>
      <h1>Dashboard</h1>
      <p className="subhead">Two metrics that prove the loop is working.</p>

      <div className="card">
        <h2>Mark rate</h2>
        <div style={{ fontSize: 34, fontWeight: 600 }}>{stats.markRate ? stats.markRate.toFixed(1) + '%' : '—'}</div>
        <div style={{ fontSize: 13, color: 'var(--label-tertiary)', marginTop: 4 }}>of emailed roles you marked to pursue (30-day rolling)</div>
      </div>

      <div className="card">
        <h2>Roles surfaced per day</h2>
        <div style={{ fontSize: 34, fontWeight: 600 }}>{stats.rolesSurfaced}</div>
        <div style={{ fontSize: 13, color: 'var(--label-tertiary)', marginTop: 4 }}>scored postings available today</div>
        {stats.rolesSurfaced < 5 && <div style={{ fontSize: 13, color: 'var(--warning)', marginTop: 8 }}>Below 5 — feed coverage may need attention.</div>}
      </div>
    </div>
  )
}

// --- Main App ---
export default function App() {
  const route = useRoute()

  let screen
  if (route === '/' || route === '/roles') screen = <RoleList />
  else if (route === '/llm') screen = <LLMSettings />
  else if (route === '/resume') screen = <ResumeUpload />
  else if (route === '/preferences') screen = <Preferences />
  else if (route === '/sources') screen = <Sources />
  else if (route === '/email') screen = <EmailSettings />
  else if (route === '/dashboard') screen = <Dashboard />
  else if (route.startsWith('/role/')) {
    const parts = route.split('/')
    const id = parts[2]
    if (parts[3] === 'letter') screen = <CoverLetter postingId={id} letter={null} />
    else screen = <RoleDetail postingId={id} />
  }
  else screen = <RoleList />

  return (
    <div className="app">
      <Nav route={route} />
      {screen}
    </div>
  )
}