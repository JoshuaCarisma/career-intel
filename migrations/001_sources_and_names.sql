-- Phase 1: source file versions, standard names, employers.

CREATE TABLE source_versions (
    id             bigserial PRIMARY KEY,
    source         text        NOT NULL CHECK (source IN ('watch', 'candidate')),
    file_name      text        NOT NULL,
    sha256         text        NOT NULL,
    loaded_at      timestamptz NOT NULL DEFAULT now(),
    ok             boolean     NOT NULL,
    model          text,
    settings       jsonb,
    change_summary text[]      NOT NULL DEFAULT '{}',
    error          text
);
CREATE INDEX source_versions_latest ON source_versions (source, loaded_at DESC);

-- One row per certification, degree bucket, tool or skill, with every spelling it goes by.
CREATE TABLE standard_terms (
    id             text PRIMARY KEY,               -- e.g. 'cert:green_belt', 'tool:sql'
    kind           text NOT NULL CHECK (kind IN ('certification', 'degree', 'tool', 'skill')),
    name           text NOT NULL,
    aliases        text[] NOT NULL DEFAULT '{}',   -- lowercase match strings
    on_watch_list  boolean NOT NULL DEFAULT false, -- named in WatchTracks.md
    held           text NOT NULL DEFAULT 'no' CHECK (held IN ('yes', 'partial', 'no')),
    source         text NOT NULL DEFAULT 'seed' CHECK (source IN ('seed', 'discovered')),
    first_seen     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE employers (
    id             bigserial PRIMARY KEY,
    name           text NOT NULL UNIQUE,
    aliases        text[] NOT NULL DEFAULT '{}',   -- lowercase match strings
    category       text,
    status         text NOT NULL CHECK (status IN ('Priority', 'Watching', 'Candidate', 'Dismissed')),
    why_it_fits    text,
    source         text NOT NULL CHECK (source IN ('watch_list', 'aliases_file', 'discovered')),
    date_added     text,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
