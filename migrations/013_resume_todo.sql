-- The candidate's resume to-do list: kind 'todo', open until he says it is done (or drops it)
ALTER TABLE bank_entries DROP CONSTRAINT bank_entries_kind_check, DROP CONSTRAINT bank_entries_status_check;
ALTER TABLE bank_entries
  ADD CONSTRAINT bank_entries_kind_check CHECK (kind IN ('fact', 'story', 'preference', 'rule', 'question', 'todo')),
  ADD CONSTRAINT bank_entries_status_check CHECK (status IN ('pending', 'active', 'dropped', 'open', 'answered', 'done'));
