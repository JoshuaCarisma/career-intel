-- The employer's own application page, when the job board gives it. Null: apply on the board's page (job_url).
ALTER TABLE postings ADD COLUMN apply_url text;
