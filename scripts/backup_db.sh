#!/usr/bin/env bash
# Automated daily compressed PostgreSQL backup for ApaKataPublik (14-day local retention).
# Usage:
#   chmod +x /opt/apakatapublik/scripts/backup_db.sh
#   Crontab (daily 02:30 WIB):
#   30 2 * * * /opt/apakatapublik/scripts/backup_db.sh >> /var/log/apakata_backup.log 2>&1

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/apakatapublik}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/apakatapublik}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

cd "${APP_DIR}"

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

DB_USER="${POSTGRES_USER:-apakata}"
DB_NAME="${POSTGRES_DB:-apakata_publik}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/apakata_${TIMESTAMP}.sql.gz"

echo "[$(date -u +%FT%TZ)] Starting PostgreSQL backup for ${DB_NAME}..."
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  pg_dump -U "${DB_USER}" "${DB_NAME}" | gzip -9 > "${OUT_FILE}"

if [ ! -s "${OUT_FILE}" ]; then
  echo "[$(date -u +%FT%TZ)] ERROR: Backup file ${OUT_FILE} is empty!" >&2
  rm -f "${OUT_FILE}"
  exit 1
fi

chmod 600 "${OUT_FILE}"
find "${BACKUP_DIR}" -maxdepth 1 -type f -name 'apakata_*.sql.gz' -mtime "+${RETENTION_DAYS}" -delete

echo "[$(date -u +%FT%TZ)] Backup complete: ${OUT_FILE} ($(du -h "${OUT_FILE}" | cut -f1))"
