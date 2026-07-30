# Backup / restore scripts

Two bash scripts to dump and restore the postgres DB.

## Install

```bash
cd ~/Documents/Development/Sandbox/tri-coach
tar xzf ~/Downloads/tri-coach-backup-scripts.tar.gz
cp tri-coach-backup-scripts/scripts/*.sh scripts/
chmod +x scripts/backup_db.sh scripts/restore_db.sh
rm -rf tri-coach-backup-scripts

# Make sure data/backups exists (script creates it but doesn't hurt)
mkdir -p data/backups

# Test it
./scripts/backup_db.sh test
ls -lh data/backups/
```

## Use

```bash
# Manual backup (recommended cadence: weekly, after Sunday ingest)
./scripts/backup_db.sh             # tri_coach-YYYY-MM-DD.sql.gz
./scripts/backup_db.sh weekly      # tri_coach-YYYY-MM-DD-weekly.sql.gz

# Restore (confirms before overwriting)
./scripts/restore_db.sh data/backups/tri_coach-2026-05-22.sql.gz
```

## Recommended workflow

Add to your Sunday-evening planning routine:
```bash
tri ingest all --days 7 && tri metrics rebuild && ./scripts/backup_db.sh weekly && tri plan-next-week
```

One line. Runs ingest → recomputes → backs up → generates next week's plan.

## Notes

- Backups are gzipped SQL. Each is probably 20-50MB.
- The 90-day prune is commented out in `backup_db.sh` — uncomment if you want auto-cleanup.
- No new dependencies. Uses `pg_dump` inside the existing postgres container.
- Backups go to `data/backups/`. Add that to `.gitignore` if you don't already.
