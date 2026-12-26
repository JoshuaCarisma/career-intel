#!/usr/bin/env bash
# Daily digest email (cron, 6:00 AM). Waits up to 45 minutes for the 4 AM run to finish
# (it holds logs/daily.lock); after that it sends anyway and says the run was still going.
set -uo pipefail
cd "$(dirname "$0")/.."
echo "=== $(date -Is) digest ==="
exec 9>logs/daily.lock
flock -w 2700 9 || echo "4 AM run still going after 45 min; sending anyway"
flock -u 9
.venv/bin/python -W ignore -m career_intel.digest "$@"
status=$?
echo "=== $(date -Is) digest done (exit $status) ==="
exit $status
