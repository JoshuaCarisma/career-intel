# Build

[Plan](plan.md) · [Requirements](requirements.md) · [Design](design.md) · [Build](build.md) · [Quality](quality.md) · [Roadmap](roadmap.md) · [Case study](case-study.md) · [Front page](../README.md)

## Phases
Each phase delivered something usable before the next one began.

| Phase | What it delivered |
|---|---|
| 0. Foundations | Database, backups and project structure |
| 1. Your information | Profile and search preferences, read from simple documents |
| 2. Scan | Nightly search of three job sites, with filters and duplicate removal |
| 3. Scoring | A fit score, reasons and requirements for every relevant job |
| 4. Daily email and dashboards | The morning email, plus charts of demand, fit and gaps |
| 5. Working by email | Tailored documents, application tracking and a resume to-do list |

## Main design choices
| Choice | Why |
|---|---|
| Email instead of a new app | It's already part of the day and works on any phone |
| A filter before the AI | Clear mismatches are removed for free, so AI time goes to real candidates |
| A small model for scoring, a larger one for writing | Low cost for volume, better quality where wording matters |
| Batch scoring overnight | Half the price, and still ready by morning |
| Facts kept in one place | Every resume and score draws from the same approved information |
| Word files for resumes | Easy to adjust before sending |
| Two resume formats, assigned evenly | Shows over time which format gets more responses |

## Built with
Python, PostgreSQL, Docker, the Claude API, Gmail, JobSpy and Metabase.
