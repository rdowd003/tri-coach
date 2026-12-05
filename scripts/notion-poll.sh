#!/bin/zsh
# Entry point for the 15-minute Notion poll (launchd job com.tricoach.notion-poll).
#
# Runs `tri notion poll`: one Notion read; when `Sync requested` is ticked on this week's or next
# week's row it runs scripts/sync.sh, which logs to data/logs/sync.log as usual. The poll's own
# one-line-per-tick log is data/logs/notion-poll.log. Both logs are trimmed to their last 2000
# lines once they pass 1 MB.
#
# Override TRI_PROJECT_DIR if the repo lives somewhere else.

set -u

PROJECT_DIR="${TRI_PROJECT_DIR:-$HOME/Documents/Development/Sandbox/tri-coach}"
TRI="$PROJECT_DIR/.venv/bin/tri"

cd "$PROJECT_DIR" || { echo "tri notion poll: no project dir at $PROJECT_DIR" >&2; exit 1 }
[[ -x "$TRI" ]] || { echo "tri notion poll: no tri executable at $TRI" >&2; exit 1 }

mkdir -p data/logs
source "$PROJECT_DIR/scripts/trim-log.sh"
trim_log data/logs/notion-poll.log
exec >> data/logs/notion-poll.log 2>&1

export TRI_NON_INTERACTIVE=1

"$TRI" notion poll
