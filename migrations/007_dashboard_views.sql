-- Phase 4: views behind the Metabase dashboards (read-only user). Logic lives here, in git;
-- the Metabase cards are short queries over these views.
CREATE TABLE IF NOT EXISTS track_labels (id text PRIMARY KEY, name text NOT NULL);  -- from watch.json

CREATE OR REPLACE VIEW dash_postings AS
SELECT p.id, p.first_seen, p.last_seen, p.last_seen > now() - interval '7 days' AS still_open,
       p.title, p.company, e.name AS employer, e.status AS employer_status,
       CASE WHEN p.is_remote THEN 'Remote' WHEN p.local_area THEN 'Local area' ELSE p.location END AS place,
       array_to_string(p.tracks, ', ') AS found_by, coalesce(tl.name, s.best_track) AS best_track,
       s.fit, s.seniority, s.automation_risk, s.fit_reason, s.gap_summary, s.title_only,
       p.salary_min, p.salary_max, p.salary_interval, p.times_seen, p.job_url, p.description
FROM postings p
LEFT JOIN posting_scores s ON s.posting_id = p.id
LEFT JOIN employers e ON e.id = p.employer_id
LEFT JOIN track_labels tl ON tl.id = s.best_track
WHERE p.filter_status = 'kept';

CREATE OR REPLACE VIEW dash_demand AS
SELECT p.id AS posting_id, p.first_seen, p.last_seen, coalesce(tl.name, t) AS track,
       p.last_seen > now() - interval '7 days' AS still_open, e.status AS employer_status
FROM postings p CROSS JOIN LATERAL unnest(p.tracks) AS t
LEFT JOIN track_labels tl ON tl.id = t
LEFT JOIN employers e ON e.id = p.employer_id
WHERE p.filter_status = 'kept';

CREATE OR REPLACE VIEW dash_requirements AS
SELECT r.posting_id, p.first_seen, s.fit, coalesce(tl.name, s.best_track) AS best_track,
       coalesce(t.name, r.name) AS requirement, r.kind, r.importance,
       coalesce(CASE WHEN r.meets_from = 'profile' THEN r.meets END, t.held, r.meets) AS you,
       r.issuer, r.term_id, coalesce(t.on_watch_list, false) AS on_watch_list, r.years
FROM posting_requirements r
JOIN posting_scores s ON s.id = r.score_id
JOIN postings p ON p.id = r.posting_id AND p.filter_status = 'kept'
LEFT JOIN standard_terms t ON t.id = r.term_id
LEFT JOIN track_labels tl ON tl.id = s.best_track;

CREATE OR REPLACE VIEW dash_step_away AS
SELECT d.id, d.first_seen, d.title, d.company, d.place, d.best_track, d.fit, d.job_url,
       m.requirement AS missing, m.kind AS missing_kind
FROM dash_postings d
JOIN LATERAL (SELECT requirement, kind FROM dash_requirements r
              WHERE r.posting_id = d.id AND r.importance = 'required' AND r.you = 'no') m ON true
WHERE d.fit >= 5
  AND (SELECT count(*) FROM dash_requirements r
       WHERE r.posting_id = d.id AND r.importance = 'required' AND r.you = 'no') = 1;

CREATE OR REPLACE VIEW dash_site_yield AS
SELECT r.id AS run_id, r.kind, r.started_at, s.site, count(*) AS searches, sum(s.rows_returned) AS rows_returned,
       count(*) FILTER (WHERE s.error IS NOT NULL OR s.rows_returned = 0) AS empty_or_failed
FROM searches s JOIN runs r ON r.id = s.run_id
GROUP BY r.id, r.kind, r.started_at, s.site;

GRANT SELECT ON track_labels, dash_postings, dash_demand, dash_requirements, dash_step_away, dash_site_yield
    TO jobintel_ro;
