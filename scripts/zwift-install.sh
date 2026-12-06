#!/bin/zsh
# Entry point for the Tri Zwift Shortcut: `tri zwift install`, with a notification for the result.
#
# Run by hand only (a Shortcut or Terminal). macOS blocks launchd jobs from writing into
# ~/Documents, which is where Zwift's workouts folder lives; the app running this needs
# Documents access, which macOS asks for once.
#
#   scripts/zwift-install.sh              install, then open Zwift
#   scripts/zwift-install.sh --no-open    install only
#
# Output goes to data/logs/zwift-install.log; the summary line also arrives as a notification.
# Override TRI_PROJECT_DIR if the repo lives somewhere else.

set -u

PROJECT_DIR="${TRI_PROJECT_DIR:-$HOME/Repositories/tri-coach}"
TRI="$PROJECT_DIR/.venv/bin/tri"

cd "$PROJECT_DIR" || { echo "zwift install: no project dir at $PROJECT_DIR" >&2; exit 1 }
[[ -x "$TRI" ]] || { echo "zwift install: no tri executable at $TRI" >&2; exit 1 }

mkdir -p data/logs
LOG=data/logs/zwift-install.log
source "$PROJECT_DIR/scripts/trim-log.sh"
trim_log "$LOG"

echo "=== $(date '+%Y-%m-%d %H:%M:%S') zwift-install.sh ${*:-(no args)} ===" >> "$LOG"
output="$("$TRI" zwift install "$@" 2>&1)"
zwift_status=$?
print -r -- "$output" >> "$LOG"
echo "--- exit: $zwift_status" >> "$LOG"

lines=("${(@f)output}")
last_line="${lines[-1]:-no output}"
if [[ $zwift_status -eq 0 ]]; then
    title="Tri Zwift"
else
    title="Tri Zwift: not installed"
fi
# Escape for an AppleScript string literal.
message="${last_line//\\/\\\\}"
message="${message//\"/\\\"}"
osascript -e "display notification \"$message\" with title \"$title\"" >/dev/null 2>&1 || true

exit $zwift_status
