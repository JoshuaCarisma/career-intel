-- Degrees written many ways ("Bachelor's degree in Business or related field") grouped into levels.
CREATE OR REPLACE VIEW dash_requirements AS
SELECT r.posting_id, p.first_seen, s.fit, coalesce(tl.name, s.best_track) AS best_track,
       coalesce(t.name, r.name) AS requirement, r.kind, r.importance,
       coalesce(CASE WHEN r.meets_from = 'profile' THEN r.meets END, t.held, r.meets) AS you,
       r.issuer, r.term_id, coalesce(t.on_watch_list, false) AS on_watch_list, r.years,
       CASE WHEN r.kind <> 'degree' THEN NULL
            WHEN r.term_id LIKE 'degree:%' THEN t.name
            WHEN r.name ~* 'doctor|ph\.?d' THEN 'Doctorate'
            WHEN r.name ~* 'master|mba|\mms\M|graduate degree' THEN 'Master''s, other field'
            WHEN r.name ~* 'bachelor|undergraduate|four[- ]year|4[- ]year|\mb\.?[as]\.?\M|college degree' THEN 'Bachelor''s'
            WHEN r.name ~* 'associate' THEN 'Associate''s'
            WHEN r.name ~* 'high school|ged|diploma' THEN 'High school / GED'
            ELSE 'Other' END AS degree_level
FROM posting_requirements r
JOIN posting_scores s ON s.id = r.score_id
JOIN postings p ON p.id = r.posting_id AND p.filter_status = 'kept'
LEFT JOIN standard_terms t ON t.id = r.term_id
LEFT JOIN track_labels tl ON tl.id = s.best_track;
