-- Phase 3: AI scoring, the requirements each posting names, and discovery candidates.

-- One row per scoring of a posting. A new prompt version scores again without losing the old row.
CREATE TABLE scores (
    id              bigserial PRIMARY KEY,
    posting_id      bigint NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    run_id          bigint REFERENCES runs(id) ON DELETE SET NULL,
    prompt_version  text NOT NULL,
    model           text NOT NULL,
    scored_at       timestamptz NOT NULL DEFAULT now(),
    status          text NOT NULL CHECK (status IN ('ok', 'failed')),
    title_only      boolean NOT NULL DEFAULT false,   -- no description was available
    fit             smallint CHECK (fit BETWEEN 1 AND 10),
    fit_reason      text,
    seniority       text,
    gap_summary     text,
    automation_risk text CHECK (automation_risk IN ('low', 'medium', 'high')),
    automation_reason text,
    best_track      text,          -- a track id, or 'none'
    input_tokens    int,
    cache_read_tokens int,
    cache_write_tokens int,
    output_tokens   int,
    cost_usd        numeric(10,6),
    error           text,
    UNIQUE (posting_id, prompt_version)
);
CREATE INDEX scores_posting ON scores (posting_id, scored_at DESC);

-- The latest successful score per posting: what the digest and dashboards read.
CREATE VIEW posting_scores AS
SELECT DISTINCT ON (posting_id) *
FROM scores WHERE status = 'ok'
ORDER BY posting_id, scored_at DESC;

CREATE TABLE posting_requirements (
    id          bigserial PRIMARY KEY,
    score_id    bigint NOT NULL REFERENCES scores(id) ON DELETE CASCADE,
    posting_id  bigint NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('certification', 'degree', 'license', 'tool', 'skill', 'years_experience', 'other')),
    name        text NOT NULL,          -- standard short name as the AI gave it
    term_id     text REFERENCES standard_terms(id) ON DELETE SET NULL,
    as_written  text,
    importance  text NOT NULL CHECK (importance IN ('required', 'preferred')),
    meets       text NOT NULL CHECK (meets IN ('yes', 'partial', 'no')),
    meets_from  text NOT NULL CHECK (meets_from IN ('profile', 'ai')),  -- profile = held level from standard_terms
    issuer      text,
    years       smallint
);
CREATE INDEX posting_requirements_posting ON posting_requirements (posting_id);
CREATE INDEX posting_requirements_term ON posting_requirements (term_id);

-- Terms the AI finds that aren't known yet are added as 'discovered'; allow the extra kinds.
ALTER TABLE standard_terms DROP CONSTRAINT standard_terms_kind_check;
ALTER TABLE standard_terms ADD CONSTRAINT standard_terms_kind_check
    CHECK (kind IN ('certification', 'degree', 'license', 'tool', 'skill'));

-- WatchTracks discovery thresholds, recounted after each scoring pass.
CREATE TABLE discovery_candidates (
    id            bigserial PRIMARY KEY,
    kind          text NOT NULL CHECK (kind IN ('new_title', 'new_certification_or_tool', 'new_company')),
    key           text NOT NULL,            -- normalized name
    name          text NOT NULL,            -- display name
    count         int NOT NULL,
    window_days   int NOT NULL,
    threshold     int NOT NULL,
    meets_threshold boolean NOT NULL,
    example_posting_id bigint REFERENCES postings(id) ON DELETE SET NULL,
    closest_track text,
    first_counted timestamptz NOT NULL DEFAULT now(),
    last_counted  timestamptz NOT NULL DEFAULT now(),
    review        text NOT NULL DEFAULT 'open' CHECK (review IN ('open', 'promoted', 'kept', 'dismissed')),
    UNIQUE (kind, key)
);

ALTER TABLE runs ADD COLUMN ai_calls     int NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN ai_failed    int NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN ai_cost_usd  numeric(10,4) NOT NULL DEFAULT 0;

GRANT SELECT ON scores, posting_scores, posting_requirements, discovery_candidates TO jobintel_ro;
