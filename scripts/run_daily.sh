#!/usr/bin/env bash
# Daily career-intel run (cron, 4:00 AM). One run at a time.
# 1. sources: reconverts WatchTracks/CandidateProfile only if a file changed (one Claude call then)
# 2. seed:    refreshes standard names and employers from the settings
# 3. scan:    searches, stores, filters, tags (no AI)
# 4. score:   Claude Haiku scores kept postings not yet scored (about $0.002 each)
# 5. degrees:   reads new degree wordings (level, fields, whether his degree qualifies)
# 6. job_reads: plain-language read, reach and next steps for postings scoring 6+; resume to send, and edits to it (7+)
# 7. discovery: recounts the WatchTracks discovery thresholds
# (the digest email goes out separately at 6:00 AM: scripts/run_digest.sh)
set -uo pipefail
cd "$(dirname "$0")/.."
exec 9>logs/daily.lock
flock -n 9 || { echo "$(date -Is) another run is still going; skipping"; exit 0; }
echo "=== $(date -Is) daily run ==="
PY=.venv/bin/python
$PY -W ignore -m career_intel.sources || echo "sources: failed, keeping last good settings"
$PY -W ignore -m career_intel.seed    || echo "seed: failed, keeping current tables"
$PY -W ignore -m career_intel.scan ${SCAN_ARGS:-}   # SCAN_ARGS only for testing
status=$?
$PY -W ignore -m career_intel.score --batch || { echo "score: failed"; status=1; }
$PY -W ignore -m career_intel.degrees   || echo "degrees: failed"
$PY -W ignore -m career_intel.job_reads || echo "job_reads: failed"
$PY -W ignore -m career_intel.discovery || echo "discovery: failed"
echo "=== $(date -Is) done (exit $status) ==="
exit $status
