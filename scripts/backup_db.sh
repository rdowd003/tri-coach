#!/usr/bin/env bash
# scripts/backup_db.sh
# Dump the tri_coach postgres DB to data/backups/ with a timestamped filename.
# Usage:
#   ./scripts/backup_db.sh          # dumps to data/backups/tri_coach-YYYY-MM-DD.sql.gz
#   ./scripts/backup_db.sh weekly   # tags filename with -weekly suffix
#
# Restore example:
#   gunzip -c data/backups/tri_coach-2026-05-22.sql.gz \
#     | docker compose exec -T postgres psql -U tri -d tri_coach

set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKUP_DIR="$PROJECT_ROOT/data/backups"
TAG="${1:-}"
TIMESTAMP="$(date +%Y-%m-%d)"

mkdir -p "$BACKUP_DIR"

if [ -n "$TAG" ]; then
  OUTFILE="$BACKUP_DIR/tri_coach-${TIMESTAMP}-${TAG}.sql.gz"
else
  OUTFILE="$BACKUP_DIR/tri_coach-${TIMESTAMP}.sql.gz"
fi

echo "Dumping tri_coach to $OUTFILE..."

# pg_dump runs inside the container; gzipped on the way out
docker compose exec -T postgres pg_dump \
  -U tri \
  -d tri_coach \
  --no-owner \
  --clean \
  --if-exists \
  | gzip > "$OUTFILE"

SIZE=$(du -h "$OUTFILE" | cut -f1)
echo "Done. $OUTFILE ($SIZE)"

# Optional: prune backups older than 90 days (uncomment to enable)
# find "$BACKUP_DIR" -name "tri_coach-*.sql.gz" -mtime +90 -delete
