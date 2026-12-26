#!/usr/bin/env bash
# Replies to the career-intel emails (cron, every 3 minutes). One pass at a time.
set -uo pipefail
cd "$(dirname "$0")/.."
exec 9>logs/thread.lock
flock -n 9 || exit 0
exec .venv/bin/python -W ignore -m career_intel.thread
