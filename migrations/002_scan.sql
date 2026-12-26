-- Phase 2: scan runs, searches, postings and what rules found in them.

-- Spellings matched with case (e.g. "Excel", "Epic": lowercase forms are everyday words).
ALTER TABLE standard_terms ADD COLUMN case_sensitive_aliases text[] NOT NULL DEFAULT '{}';

CREATE TABLE runs (
    id              bigserial PRIMARY KEY,
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    status          text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'partial', 'failed')),
    kind            text NOT NULL DEFAULT 'daily' CHECK (kind IN ('daily', 'test')),
    searches_planned int NOT NULL DEFAULT 0,
    searches_done    int NOT NULL DEFAULT 0,
    rows_returned    int NOT NULL DEFAULT 0,  -- before dedupe
    postings_new     int NOT NULL DEFAULT 0,
    postings_seen_again int NOT NULL DEFAULT 0,
    postings_kept_new   int NOT NULL DEFAULT 0, -- new and passed the rule filters
    watch_sha256    text,
    error           text
);

CREATE TABLE searches (
    id            bigserial PRIMARY KEY,
    run_id        bigint NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    track_id      text,              -- null for exploration searches
    term          text NOT NULL,
    location_mode text NOT NULL CHECK (location_mode IN ('remote', 'local')),
    exploratory   boolean NOT NULL DEFAULT false,
    site          text NOT NULL,
    rows_returned int NOT NULL DEFAULT 0,
    seconds       numeric(7,1),
    error         text
);
CREATE INDEX searches_run ON searches (run_id);

CREATE TABLE postings (
    id            bigserial PRIMARY KEY,
    dedupe_key    text NOT NULL UNIQUE,   -- company + title + place, normalized
    title         text NOT NULL,
    company       text,
    employer_id   bigint REFERENCES employers(id) ON DELETE SET NULL,
    location      text,
    is_remote     boolean,
    local_area boolean NOT NULL DEFAULT false,
    date_posted   date,
    salary_min    numeric,
    salary_max    numeric,
    salary_interval text,
    job_url       text,                   -- first URL seen
    description   text,
    tracks        text[] NOT NULL DEFAULT '{}',  -- tracks whose searches found it
    exploratory_only boolean NOT NULL DEFAULT false,
    filter_status text NOT NULL CHECK (filter_status IN ('kept', 'excluded')),
    filter_reason text,
    first_seen    timestamptz NOT NULL DEFAULT now(),
    last_seen     timestamptz NOT NULL DEFAULT now(),
    times_seen    int NOT NULL DEFAULT 1,
    first_run_id  bigint REFERENCES runs(id) ON DELETE SET NULL
);
CREATE INDEX postings_first_seen ON postings (first_seen);
CREATE INDEX postings_employer ON postings (employer_id);

-- Every time a posting turns up: which run, site and search.
CREATE TABLE sightings (
    posting_id bigint NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    search_id  bigint NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
    job_url    text,
    PRIMARY KEY (posting_id, search_id)
);

-- Standard names a rule found in the title or description (no AI; required/preferred comes in Phase 3).
CREATE TABLE posting_terms (
    posting_id bigint NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    term_id    text   NOT NULL REFERENCES standard_terms(id) ON DELETE CASCADE,
    matched    text   NOT NULL,   -- the spelling that matched
    PRIMARY KEY (posting_id, term_id)
);
CREATE INDEX posting_terms_term ON posting_terms (term_id);
