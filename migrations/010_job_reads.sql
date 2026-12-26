-- Plain-language read of each posting that scores 6+: what the job is, why he fits, the gap that
-- matters, reach from his actual job history, steps to get there, and which resume to send.
CREATE TABLE IF NOT EXISTS job_reads (
    posting_id     int PRIMARY KEY REFERENCES postings(id),
    score_id       int NOT NULL REFERENCES scores(id),   -- the score it was read against
    summary        text NOT NULL,
    why_you        text NOT NULL,
    gap            text NOT NULL,
    reach          text NOT NULL CHECK (reach IN ('realistic', 'stretch', 'long shot')),
    reach_reason   text NOT NULL,
    actions        text NOT NULL,
    top_move       text NOT NULL,
    resume         text NOT NULL,
    resumes_sha    text NOT NULL,          -- which resume files it was read against
    cost_usd       numeric(10, 5) NOT NULL DEFAULT 0,
    model          text NOT NULL,
    read_at        timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT ON job_reads TO jobintel_ro;
