#!/bin/zsh
# Entry point for every unattended tri sync: the launchd job and the menu-bar Shortcut.
#
#   scripts/sync.sh                     sync only  (what the Shortcut runs)
#   scripts/sync.sh --plan-next-week    sync, plan next week, back up the DB  (the Sunday job)
#
# Why a wrapper: launchd and Shortcuts start with no project directory, no virtualenv and no
# terminal. This pins all three, appends to one log, and marks the run non-interactive so a
# Garmin MFA prompt or a Google browser flow fails fast with a notification instead of hanging.
#
# Override TRI_PROJECT_DIR if the repo lives somewhere else.

set -u

PROJECT_DIR="${TRI_PROJECT_DIR:-$HOME/Repositories/tri-coach}"
TRI="$PROJECT_DIR/.venv/bin/tri"

cd "$PROJECT_DIR" || { echo "tri sync: no project dir at $PROJECT_DIR" >&2; exit 1 }
[[ -x "$TRI" ]] || { echo "tri sync: no tri executable at $TRI" >&2; exit 1 }

mkdir -p data/logs
source "$PROJECT_DIR/scripts/trim-log.sh"
trim_log data/logs/sync.log
exec >> data/logs/sync.log 2>&1

export TRI_NON_INTERACTIVE=1

echo "=== $(date '+%Y-%m-%d %H:%M:%S') sync.sh ${*:-(no args)} ==="

"$TRI" sync
sync_status=$?

plan_status=0
if [[ "${1:-}" == "--plan-next-week" ]]; then
    # Always after sync, so the plan is built on data that was just pulled. Runs even if sync
    # failed — a plan from slightly stale data beats no plan on Monday morning, and sync has
    # already posted a notification saying it needs attention.
    "$TRI" plan-next-week
    plan_status=$?

    # Weekly backup, last so it captures the new plan. A failure is logged and notified but
    # never changes the exit code: the sync and the plan are what the job reports on.
    if ! "$PROJECT_DIR/scripts/backup_db.sh" weekly; then
        echo "--- backup FAILED, see the lines above"
        osascript -e 'display notification "Weekly database backup failed, see data/logs/sync.log" with title "tri backup"' \
            >/dev/null 2>&1 || true
    fi
fi

echo "--- exit: sync=$sync_status plan=$plan_status"

[[ $sync_status -ne 0 ]] && exit $sync_status
exit $plan_status
