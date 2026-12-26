-- Working by email: threads, applications and their history, tailored documents, learned bank entries.
ALTER TABLE digests ADD COLUMN IF NOT EXISTS message_id text;

CREATE TABLE mail_state (
    id           int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    uidvalidity  bigint NOT NULL,
    last_uid     bigint NOT NULL,
    checked_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE email_threads (
    thrid        numeric PRIMARY KEY,                 -- Gmail thread id
    digest_id    int REFERENCES digests(id),          -- null: a thread the candidate started himself
    subject      text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE thread_messages (
    id           serial PRIMARY KEY,
    thrid        numeric NOT NULL REFERENCES email_threads(thrid),
    direction    text NOT NULL CHECK (direction IN ('in', 'out')),   -- in: from the candidate
    gm_msgid     numeric UNIQUE,
    message_id   text,
    subject      text,
    body         text NOT NULL,                       -- in: his words, quotes removed; out: html
    attachments  jsonb NOT NULL DEFAULT '[]',         -- file paths under the project
    answers      int REFERENCES thread_messages(id),
    status       text NOT NULL CHECK (status IN ('new', 'done', 'failed', 'queued', 'sent')),
    attempts     int NOT NULL DEFAULT 0,
    error        text,
    actions      jsonb,                               -- what the reader understood
    cost_usd     numeric(10, 5) NOT NULL DEFAULT 0,
    at           timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE applications (
    id           serial PRIMARY KEY,
    posting_id   int UNIQUE REFERENCES postings(id),  -- null: a job from outside the scan
    company      text NOT NULL,
    title        text NOT NULL,
    job_url      text,
    description  text,                                -- kept here: postings get taken down
    stage        text NOT NULL,
    applied_on   date,
    resume_sent  text,                                -- what he actually sent
    thrid        numeric REFERENCES email_threads(thrid),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE application_events (
    id             serial PRIMARY KEY,
    application_id int NOT NULL REFERENCES applications(id),
    stage          text NOT NULL,
    event_on       date NOT NULL,
    note           text,
    message_id     int REFERENCES thread_messages(id),
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE documents (
    id             serial PRIMARY KEY,
    application_id int NOT NULL REFERENCES applications(id),
    kind           text NOT NULL CHECK (kind IN ('resume', 'cover_letter')),
    version        int NOT NULL,
    source         text NOT NULL CHECK (source IN ('system', 'candidate')),
    base_resume    text,                              -- which of the resumes it started from
    base_path      text,
    file_path      text NOT NULL,
    content        jsonb,                             -- edits (resume) or sections (letter)
    instructions   text,
    changes        jsonb NOT NULL DEFAULT '[]',
    flags          jsonb NOT NULL DEFAULT '[]',
    bank_sha       text,                              -- state of the information banks it drew on
    model          text,
    message_id     int REFERENCES thread_messages(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (application_id, kind, version)
);
ALTER TABLE applications ADD COLUMN resume_doc_id int REFERENCES documents(id),
                         ADD COLUMN cover_doc_id  int REFERENCES documents(id);
CREATE TABLE bank_entries (
    id           serial PRIMARY KEY,
    kind         text NOT NULL CHECK (kind IN ('fact', 'story', 'preference', 'rule', 'question')),
    text         text NOT NULL,
    status       text NOT NULL CHECK (status IN ('pending', 'active', 'dropped', 'open', 'answered')),
    answers      int REFERENCES bank_entries(id),
    message_id   int REFERENCES thread_messages(id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    decided_at   timestamptz
);

CREATE VIEW dash_applications AS
SELECT a.id, a.posting_id, a.company, a.title, a.stage, a.applied_on, a.created_at, a.updated_at,
       s.fit, s.best_track, j.reach, coalesce(d.base_resume, a.resume_sent) AS resume,
       d.version AS resume_version, (d.id IS NOT NULL) AS tailored,
       EXISTS (SELECT 1 FROM application_events e WHERE e.application_id = a.id
               AND e.stage IN ('screening', 'interview', 'offer', 'accepted')) AS got_response
FROM applications a
LEFT JOIN posting_scores s ON s.posting_id = a.posting_id
LEFT JOIN job_reads j ON j.posting_id = a.posting_id
LEFT JOIN documents d ON d.id = a.resume_doc_id;
GRANT SELECT ON email_threads, applications, application_events, documents, bank_entries, dash_applications TO jobintel_ro;
