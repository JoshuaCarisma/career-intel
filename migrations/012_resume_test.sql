-- Emailed facts count in scoring; random resume format per job with suggested edits; what was actually sent.
ALTER TABLE bank_entries ADD COLUMN holds jsonb NOT NULL DEFAULT '[]';   -- [{kind: tool|license, name, level}] stated in the entry

CREATE TABLE resume_picks (
    posting_id   int PRIMARY KEY REFERENCES postings(id),
    format       text NOT NULL,                       -- Classic | Functional; never changes once set
    emphasis     text NOT NULL,                       -- Technical | Leadership, from the job
    method       text NOT NULL CHECK (method IN ('random', 'ai')),   -- ai: emailed before the format test began
    picked_at    timestamptz NOT NULL DEFAULT now(),
    adjust       text,                                -- 1-3 short sentences for that resume and this job
    adjust_sha   text,                                -- the resumes and facts it was written against
    adjust_cost  numeric(10, 5) NOT NULL DEFAULT 0
);
-- Jobs whose "Send:" line was already emailed keep it
INSERT INTO resume_picks (posting_id, format, emphasis, method)
SELECT j.posting_id, split_part(j.resume, ' ', 1), split_part(j.resume, ' ', 2), 'ai' FROM job_reads j
WHERE EXISTS (SELECT 1 FROM digest_items i JOIN digests g ON g.id = i.digest_id
              WHERE i.posting_id = j.posting_id AND i.section IN ('top', 'stretch') AND g.kind = 'daily' AND g.status = 'sent');

ALTER TABLE applications ADD COLUMN resume_suggested text,   -- the pick at the time he applied
                         ADD COLUMN resume_variant   text,   -- which of the four he actually used (tailored or not)
                         ADD COLUMN sent_file        text,   -- his own copy of what he submitted, if he attached it
                         ADD COLUMN sent_cover_file  text;

-- One row per submitted application. counts: format was assigned at random and he used that format
CREATE VIEW dash_resume_test AS
SELECT a.id, a.posting_id, a.company, a.title, a.applied_on, a.stage, a.resume_suggested, a.resume_variant,
       split_part(a.resume_variant, ' ', 1) AS format, split_part(a.resume_variant, ' ', 2) AS emphasis,
       coalesce(k.method = 'random' AND k.format = split_part(a.resume_variant, ' ', 1), false) AS counts,
       EXISTS (SELECT 1 FROM application_events e WHERE e.application_id = a.id
               AND e.stage IN ('screening', 'interview', 'offer', 'accepted')) AS got_response
FROM applications a LEFT JOIN resume_picks k ON k.posting_id = a.posting_id
WHERE a.applied_on IS NOT NULL;
GRANT SELECT ON resume_picks, dash_resume_test TO jobintel_ro;

-- His information changed after this score: score the posting again on the next run
ALTER TABLE scores ADD COLUMN rescore boolean NOT NULL DEFAULT false;
