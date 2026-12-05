#!/usr/bin/env bash
# scripts/restore_db.sh
# Restore a tri_coach backup from data/backups/.
#
# Usage:
#   ./scripts/restore_db.sh data/backups/tri_coach-2026-05-22.sql.gz
#
# WARNING: this DROPS and re-creates everything in the dump. Real data loss possible.

set -euo pipefail

if [ $# -ne 1 ]; then
  echo "Usage: $0 <backup-file.sql.gz>"
  exit 1
fi

BACKUP_FILE="$1"
if [ ! -f "$BACKUP_FILE" ]; then
  echo "ERROR: backup file not found: $BACKUP_FILE"
  exit 1
fi

echo "About to restore from: $BACKUP_FILE"
echo "This will OVERWRITE existing data in tri_coach. Type 'yes' to continue:"
read -r CONFIRM
if [ "$CONFIRM" != "yes" ]; then
  echo "Cancelled."
  exit 0
fi

echo "Restoring..."
gunzip -c "$BACKUP_FILE" \
  | docker compose exec -T postgres psql -U tri -d tri_coach

echo "Restore complete."
