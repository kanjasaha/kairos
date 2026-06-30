-- Kairos — Initial schema (migration 001)
-- Implements the frozen data model from doc/13.DATA_ARCHITECTURE.md
-- Requires: pgvector extension

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Singleton: exactly one row
CREATE TABLE resume (
    resume_id      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    raw_blob       BYTEA NOT NULL,
    filename       VARCHAR(255) NOT NULL,
    file_type      VARCHAR(10) NOT NULL,
    parsed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    parsed_skills  JSONB NOT NULL DEFAULT '[]',
    parsed_titles  JSONB NOT NULL DEFAULT '[]',
    parsed_seniority VARCHAR(50) NOT NULL DEFAULT '',
    parsed_history JSONB NOT NULL DEFAULT '[]',
    parsed_education JSONB NOT NULL DEFAULT '[]',
    full_text      TEXT NOT NULL DEFAULT '',
    embedding      vector(384),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Singleton: exactly one row
CREATE TABLE preferences (
    pref_id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    raw_prose          TEXT NOT NULL DEFAULT '',
    parsed_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    target_titles      JSONB NOT NULL DEFAULT '[]',
    salary_floor       NUMERIC(12,2),
    remote_requirement VARCHAR(20) NOT NULL DEFAULT 'no_preference',
    min_company_rating NUMERIC(3,1),
    location_preferences JSONB NOT NULL DEFAULT '[]',
    culture_signals    JSONB NOT NULL DEFAULT '[]',
    dealbreakers       JSONB NOT NULL DEFAULT '[]',
    score_threshold    NUMERIC(5,2) NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE target_companies (
    company_id  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name        VARCHAR(255) NOT NULL,
    ats_type    VARCHAR(30) NOT NULL,
    ats_slug    VARCHAR(255) NOT NULL,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    added_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (ats_type, ats_slug)
);

CREATE TABLE sources (
    source_id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_type        VARCHAR(30) UNIQUE NOT NULL,
    display_name       VARCHAR(100) NOT NULL,
    base_url_template  VARCHAR(500) NOT NULL,
    parser_config      JSONB NOT NULL DEFAULT '{}',
    is_active          BOOLEAN NOT NULL DEFAULT TRUE,
    is_builtin         BOOLEAN NOT NULL DEFAULT FALSE,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE postings (
    posting_id      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    dedup_key        VARCHAR(64) UNIQUE NOT NULL,
    external_ids    JSONB NOT NULL DEFAULT '[]',
    title           VARCHAR(500) NOT NULL,
    company_name     VARCHAR(255) NOT NULL,
    company_id      UUID REFERENCES target_companies(company_id),
    location        VARCHAR(500),
    compensation    JSONB,
    description_text TEXT NOT NULL DEFAULT '',
    embedding        vector(384),
    apply_url       TEXT NOT NULL DEFAULT '',
    source_type     VARCHAR(30) NOT NULL,
    published_at    TIMESTAMPTZ,
    first_seen_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_postings_dedup_key ON postings(dedup_key);
CREATE INDEX idx_postings_first_seen ON postings(first_seen_at);
CREATE INDEX idx_postings_is_active ON postings(is_active);
CREATE INDEX idx_postings_embedding ON postings USING hnsw (embedding vector_cosine_ops);

CREATE TABLE scores (
    score_id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    posting_id          UUID NOT NULL REFERENCES postings(posting_id),
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    total_score         NUMERIC(5,2) NOT NULL,
    semantic_fit_score  NUMERIC(5,2),
    seniority_score     NUMERIC(5,2),
    tech_stack_score    NUMERIC(5,2),
    salary_score        NUMERIC(5,2),
    remote_score        NUMERIC(5,2),
    freshness_score     NUMERIC(5,2),
    signals_present     TEXT[] NOT NULL DEFAULT '{}',
    signals_missing     TEXT[] NOT NULL DEFAULT '{}',
    is_current          BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_scores_posting ON scores(posting_id);
CREATE INDEX idx_scores_current ON scores(is_current) WHERE is_current = TRUE;
CREATE INDEX idx_scores_total ON scores(total_score DESC);

CREATE TABLE cover_letters (
    letter_id      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    posting_id     UUID NOT NULL REFERENCES postings(posting_id),
    body           TEXT NOT NULL DEFAULT '',
    version        INTEGER NOT NULL DEFAULT 1,
    provider       VARCHAR(50) NOT NULL DEFAULT '',
    char_count     INTEGER NOT NULL DEFAULT 0,
    success        BOOLEAN NOT NULL DEFAULT FALSE,
    error_message  TEXT,
    generated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_cover_letters_posting ON cover_letters(posting_id);

CREATE TABLE digest_log (
    digest_id       UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    digest_date     DATE UNIQUE NOT NULL,
    sent_at         TIMESTAMPTZ,
    delivery_status VARCHAR(20) NOT NULL DEFAULT 'pending',
    delivery_error  TEXT,
    role_count      INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE digest_log_items (
    item_id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    digest_id       UUID NOT NULL REFERENCES digest_log(digest_id) ON DELETE CASCADE,
    posting_id      UUID NOT NULL REFERENCES postings(posting_id),
    rank            INTEGER NOT NULL,
    score_at_time   NUMERIC(5,2) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_digest_items_digest ON digest_log_items(digest_id);

CREATE TABLE mark_events (
    mark_id      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    posting_id   UUID NOT NULL REFERENCES postings(posting_id),
    digest_id    UUID REFERENCES digest_log(digest_id),
    marked_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_mark_events_posting ON mark_events(posting_id);
CREATE INDEX idx_mark_events_marked_at ON mark_events(marked_at);

CREATE TABLE audit_events (
    event_id    UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    event_type  VARCHAR(50) NOT NULL,
    event_data  JSONB NOT NULL DEFAULT '{}',
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_audit_events_type ON audit_events(event_type);
CREATE INDEX idx_audit_events_occurred ON audit_events(occurred_at);

CREATE TABLE ingest_log (
    ingest_id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_type       VARCHAR(30) NOT NULL,
    started_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at      TIMESTAMPTZ,
    postings_fetched  INTEGER NOT NULL DEFAULT 0,
    duplicates_collapsed INTEGER NOT NULL DEFAULT 0,
    status            VARCHAR(20) NOT NULL DEFAULT 'running',
    errors            JSONB NOT NULL DEFAULT '[]',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_ingest_log_source ON ingest_log(source_type);
CREATE INDEX idx_ingest_log_created ON ingest_log(created_at);

CREATE TABLE cover_letter_log (
    log_id           UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    posting_id       UUID REFERENCES postings(posting_id),
    provider         VARCHAR(50) NOT NULL,
    data_categories_sent TEXT[] NOT NULL DEFAULT '{}',
    char_count       INTEGER NOT NULL DEFAULT 0,
    success          BOOLEAN NOT NULL DEFAULT FALSE,
    error_message    TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_cover_letter_log_created ON cover_letter_log(created_at);

-- Seed built-in sources (Tier-1 ATS endpoints + open feeds)
INSERT INTO sources (source_type, display_name, base_url_template, parser_config, is_builtin, is_active) VALUES
    ('greenhouse', 'Greenhouse', 'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true', '{"adapter": "greenhouse"}', TRUE, TRUE),
    ('lever', 'Lever', 'https://api.lever.co/v0/postings/{slug}?mode=json', '{"adapter": "lever"}', TRUE, TRUE),
    ('ashby', 'Ashby', 'https://api.ashbyhq.com/posting-api/job-board/{slug}', '{"adapter": "ashby"}', TRUE, TRUE),
    ('remoteok', 'RemoteOK', 'https://remoteok.com/api', '{"adapter": "remoteok"}', TRUE, TRUE),
    ('hn', 'HN Who Is Hiring', 'https://hn.algolia.com/api/v1/search?tags=story&tags=front_page', '{"adapter": "hn"}', TRUE, FALSE),
    ('workable', 'Workable', 'https://{slug}.workable.com/api/v1/jobs', '{"adapter": "workable"}', TRUE, TRUE),
    ('recruitee', 'Recruitee', 'https://{slug}.recruitee.com/api/offers', '{"adapter": "recruitee"}', TRUE, TRUE),
    ('smartrecruiters', 'SmartRecruiters', 'https://api.smartrecruiters.com/v1/companies/{slug}/postings', '{"adapter": "smartrecruiters"}', TRUE, TRUE),
    ('personio', 'Personio', 'https://{slug}.jobs.personio.de', '{"adapter": "personio"}', TRUE, TRUE),
    ('yc', 'Y Combinator', 'https://www.workatastartup.com/api/jobs', '{"adapter": "yc"}', TRUE, FALSE)
ON CONFLICT (source_type) DO NOTHING;