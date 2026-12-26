# Design

[Plan](plan.md) · [Requirements](requirements.md) · [Design](design.md) · [Build](build.md) · [Quality](quality.md) · [Roadmap](roadmap.md) · [Case study](case-study.md) · [Front page](../README.md)

## Wireframes
### The daily email
The summary comes first, then the jobs ready to apply for, then everything that can wait.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/wireframe-email-dark.svg">
  <img src="images/wireframe-email-light.svg" alt="Wireframe of the daily email on a computer and a phone: summary, jobs to apply for, stretch roles, then skills to work on">
</picture>

### Working by reply
There's no app to open. Asking for a resume and logging an application both happen in the same email thread.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/wireframe-reply-dark.svg">
  <img src="images/wireframe-reply-light.svg" alt="Wireframe of an email thread: you ask for a resume, the system returns a Word file with notes, and you log the application">
</picture>

## Process map
The system does the searching and checking, and you make the decisions.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/process-map-dark.svg">
  <img src="images/process-map-light.svg" alt="Process map with three lanes, You, Career Intel and Claude, from searching job sites to tracking the application">
</picture>

## Architecture
Everything runs on one computer. It connects to the job sites, Gmail and the Claude API.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/architecture-dark.svg">
  <img src="images/architecture-light.svg" alt="Architecture diagram: scan, scoring, documents and email run on your computer, connected to job sites, your files, the Claude API and Gmail">
</picture>

## Database
The `postings` table is the center. Scores, requirements, applications and emails all connect to it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/database-dark.svg">
  <img src="images/database-light.svg" alt="Database diagram: postings connected to searches, employers, scores, requirements, applications, documents and digests">
</picture>

These are the main tables. The full set is in [`migrations/`](../migrations).

## Where things live in the code
| Part | Files in [`career_intel/`](../career_intel) |
|---|---|
| Scan | `scan`, `linkedin_details`, `apply_links` |
| Score | `score`, `degrees`, `discovery` |
| Explain | `job_reads`, `resume_picks` |
| Daily email | `digest`, `mailer` |
| Replies and documents | `thread`, `documents`, `docx_edit`, `banks` |
| Claude project files | `project_kit` |
| Dashboards | [`metabase/`](../metabase) and `scripts/metabase_*` |
