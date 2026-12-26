-- Phase 4: cross-site duplicates whose company is spelled differently ("Example Health" vs
-- "Example Healthcare USA, LLC") are kept but marked, pointing at the posting that stays.
ALTER TABLE postings DROP CONSTRAINT IF EXISTS postings_filter_status_check;
ALTER TABLE postings ADD CONSTRAINT postings_filter_status_check
    CHECK (filter_status IN ('kept', 'excluded', 'duplicate'));
ALTER TABLE postings ADD COLUMN IF NOT EXISTS duplicate_of bigint REFERENCES postings(id);

CREATE OR REPLACE VIEW posting_scores AS
SELECT DISTINCT ON (s.posting_id) s.*
FROM scores s JOIN postings p ON p.id = s.posting_id
WHERE s.status = 'ok' AND p.filter_status <> 'duplicate'
ORDER BY s.posting_id, s.scored_at DESC;
GRANT SELECT ON posting_scores TO jobintel_ro;
