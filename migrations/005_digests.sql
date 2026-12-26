-- Phase 4: daily digest email. One row per digest; digest_items says which postings it showed,
-- so a posting appears as a top fit only once.
CREATE TABLE IF NOT EXISTS digests (
    id          serial PRIMARY KEY,
    sent_at     timestamptz NOT NULL DEFAULT now(),
    kind        text NOT NULL DEFAULT 'daily' CHECK (kind IN ('daily', 'test')),
    subject     text NOT NULL,
    run_id      int REFERENCES runs(id),
    status      text NOT NULL CHECK (status IN ('sent', 'failed', 'dry_run')),
    error       text
);
CREATE TABLE IF NOT EXISTS digest_items (
    digest_id   int NOT NULL REFERENCES digests(id) ON DELETE CASCADE,
    posting_id  int NOT NULL REFERENCES postings(id),
    section     text NOT NULL,
    PRIMARY KEY (digest_id, posting_id, section)
);
GRANT SELECT ON digests, digest_items TO jobintel_ro;
