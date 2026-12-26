# Requirements

[Plan](plan.md) · [Requirements](requirements.md) · [Design](design.md) · [Build](build.md) · [Quality](quality.md) · [Roadmap](roadmap.md) · [Case study](case-study.md) · [Front page](../README.md)

## User stories
### 1. See the best jobs first
*As a job seeker, I want one short email each morning, so that I can skip the daily search.*
- The email arrives at 6:00 AM with the best matches at the top
- Each job shows its fit score, pay when listed, and a link to open it
- A job appears in the job lists only once

### 2. Know why a job fits
*As a job seeker, I want the reasons behind each score, so that I can decide quickly.*
- Each top match explains why it fits and what the main gap is
- Realistic roles are kept apart from stretch roles
- Certifications I hold are matched from my own profile

### 3. Get a tailored resume
*As an applicant, I want to reply with a job's number and get a resume for it, so that applying takes less effort.*
- The reply comes back in the same email thread with a Word file
- It lists what changed and what was left out
- Claims that my saved facts don't support are removed or flagged

### 4. Track my applications
*As an applicant, I want to say "applied to 101" and have it recorded, so that nothing slips.*
- The date, stage and resume used are saved
- The daily email suggests a follow-up after 10 quiet days

### 5. Know what to learn next
*As a career planner, I want to see which missing skills come up most, so that I can choose what to study.*
- Skills are counted across well-fitting jobs
- Required and preferred skills are counted separately
- Skills I already have are listed too

## Quality requirements
| Area | Requirement |
|---|---|
| Privacy | Personal files and job history are stored on my own computer |
| Security | Only messages from my own Sent folder are acted on |
| Reliability | A failed step doesn't stop the rest of the night's work |
| Cost | Routine scoring uses a low-cost AI model at batch prices |
