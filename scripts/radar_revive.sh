#!/usr/bin/env bash
# Starts the radar live loop again when its last push to radar-live is older than
# MAX_AGE_MINUTES (default 30; the loop pushes every 5). A loop normally starts its
# successor itself, but one that GitHub cancels does not (2027-01-01: the radar page stood
# still for 2 hours, the hourly schedule of radar.yml did not fire either).
# Called by external-watch.yml. radar.yml checks for a running loop itself, so a dispatch
# too many does no harm.
#
# Environment: GH_TOKEN (contents: read, actions: write), GITHUB_REPOSITORY.
set -uo pipefail

MAX_AGE_MINUTES=${MAX_AGE_MINUTES:-30}
pushed=$(gh api "repos/$GITHUB_REPOSITORY/commits/radar-live" \
  --jq '.commit.committer.date | fromdateiso8601')
if ! [[ "$pushed" =~ ^[0-9]+$ ]]; then
  echo "::warning::the age of radar-live could not be read; nothing started"
  exit 0
fi
age=$(( ($(date +%s) - pushed) / 60 ))
echo "radar-live: last push $age min ago (limit $MAX_AGE_MINUTES min)"
[ "$age" -le "$MAX_AGE_MINUTES" ] && exit 0
echo "::warning::radar-live is $age min old; starting the live loop"
gh workflow run radar.yml --repo "$GITHUB_REPOSITORY" --ref main -f live=true
