-- Structured reading of each distinct degree requirement as written: level, fields, and whether
-- The candidate's degree qualifies.
CREATE TABLE IF NOT EXISTS degree_reads (
    as_written      text PRIMARY KEY,
    level           text NOT NULL CHECK (level IN ('high_school', 'associate', 'bachelor', 'master', 'doctorate', 'other')),
    fields          text[] NOT NULL DEFAULT '{}',   -- field families; empty = no field named
    related_ok      boolean NOT NULL,               -- "or related field" / "or similar"
    equivalent_ok   boolean NOT NULL,               -- equivalent experience accepted instead of the degree
    candidate          text NOT NULL CHECK (candidate IN ('yes', 'likely', 'no')),
    candidate_reason   text NOT NULL,
    model           text NOT NULL,
    read_at         timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE VIEW dash_degrees AS
SELECT r.posting_id, p.first_seen, s.fit, coalesce(tl.name, s.best_track) AS best_track, r.importance,
       r.as_written, d.level, d.fields, d.related_ok, d.equivalent_ok, d.candidate
FROM posting_requirements r
JOIN posting_scores s ON s.id = r.score_id
JOIN postings p ON p.id = r.posting_id AND p.filter_status = 'kept'
JOIN degree_reads d ON d.as_written = r.as_written
LEFT JOIN track_labels tl ON tl.id = s.best_track
WHERE r.kind = 'degree';

GRANT SELECT ON degree_reads, dash_degrees TO jobintel_ro;
