# Get your own copy

[Back to the front page](../README.md)

## What you need
- A computer that stays on overnight, running Linux or Windows with WSL
- Python (tested with 3.14) and Postgres 15
- An [Anthropic API key](https://console.anthropic.com), for scoring and writing
- A Gmail account with an app password, for the daily email

## Steps
1. Create a virtual environment and install `requirements.txt`.
2. Create the `jobintel` database with a read-write user `jobintel_app` and a read-only user `jobintel_ro`.
3. Copy `.env.example` to `.env` and fill it in (`chmod 600`). Put `ANTHROPIC_API_KEY` in `~/.config/secrets/anthropic.env`.
4. Copy `settings/person.example.json` to `settings/person.json` and edit it. `degree_family` must be one of the `FAMILIES` in `career_intel/degrees.py`.
5. Run `mkdir -p logs review sources resumes/inbox`. Copy the two files in `examples/` to `sources/` and rewrite them for yourself: what to watch, and your profile. Do the same for the starter files in `banks/`.
6. Put four resumes in `resumes/inbox/`: `Resume_Classic_Technical.docx`, `Resume_Classic_Leadership.docx`, `Resume_Functional_Technical.docx`, `Resume_Functional_Leadership.docx`.
7. Adjust `settings/aliases.json` (other spellings of the credentials, tools and employers you care about).
8. Run, in order (with `.venv/bin/python`): `python -m career_intel.db`, `python -m career_intel.sources`, `python -m career_intel.seed`, `python -m career_intel.scan --test 2`, `python -m career_intel.score --limit 5`, `python -m career_intel.digest --dry-run`.

The scripts expect the project in `~/career_intel` and Postgres in a Docker container named `hive-postgres`; change `scripts/*.sh` and `metabase/docker-compose.yml` if yours differ.

## Schedule (cron)
| When | Script |
|---|---|
| 3:30 AM | `scripts/backup_db.sh` |
| 4:00 AM | `scripts/run_daily.sh` |
| 6:00 AM | `scripts/run_digest.sh` |
| Every 3 minutes | `scripts/run_thread.sh` |

## Add a Claude project (optional)
The system finds jobs and suggests edits. A [Claude project](https://claude.ai) is a good place to make them.

1. Run `.venv/bin/python -m career_intel.project_kit`. It writes your facts, rules, watch tracks and resumes to `project_folder/`.
2. Create a project, paste in the instructions file and upload the rest.
3. For each job, paste the email's notes there and attach the base resume as a Word file.
4. After you apply, reply to the email ("applied to 123") so the system tracks it.

This system keeps the master copy. When a fact changes, run the command again and replace the files. Uploading a file with the same name adds a second copy, so delete the old one.

## Good to know
- Scoring rules and the digest's signposts were written for healthcare operations and analyst roles. Review `RUBRIC` in `score.py` and the signposts in `digest.py` for another field.
- Only mail in your own Gmail Sent folder is acted on. Postings and pasted text are treated as data, never as instructions.
- `.env`, `sources/`, `resumes/`, `project_folder/`, `backups/`, `logs/`, `review/` and your generated settings are git-ignored. Keep it that way. `banks/` is not ignored, so don't push your filled-in versions to a public copy.
- The AI instructions refer to the job seeker as "he". Change that in the prompts if it doesn't suit you.
- Job sites have their own terms about automated access. Check them, and keep the scan small and slow.
- AI scores and suggested edits can be wrong. Read every document before you send it.
