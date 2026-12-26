-- Phase 3 check: the candidate's own fit scores for a sample, to measure the AI against.
CREATE TABLE score_reviews (
    posting_id     bigint NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    prompt_version text NOT NULL,
    ai_fit         smallint,
    my_fit         smallint CHECK (my_fit BETWEEN 1 AND 10),
    gaps_ok        text CHECK (gaps_ok IN ('Y', 'N')),
    notes          text,
    reviewed_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (posting_id, prompt_version)
);
GRANT SELECT ON score_reviews TO jobintel_ro;
