#!/bin/bash
# Encrypt the newest site backup and copy it only to a local file:// path.
# An empty destination or passphrase stops the script before any copy.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="${1:-$ROOT/deploy/offhost-backup.env}"

if [[ ! -f "$ENV_FILE" ]]; then
	echo "Backup config $ENV_FILE is missing. Refusing to copy." >&2
	exit 2
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

if [[ -z "${BACKUP_DESTINATION:-}" ]]; then
	echo "Off-host backup destination is unset. Refusing to copy." >&2
	exit 2
fi
if [[ -z "${BACKUP_PASSPHRASE:-}" ]]; then
	echo "Off-host backup passphrase is unset. Refusing to copy." >&2
	exit 2
fi
if [[ "$BACKUP_DESTINATION" != file:///* ]]; then
	echo "Refusing to send the backup. The destination is not a local file path." >&2
	exit 2
fi

cd "$ROOT"
SITE_NAME="${SITE_NAME:-sarathee.localhost}"
BACKUP="$(sudo docker compose exec -T backend bash -lc "ls -1t /home/frappe/frappe-bench/sites/${SITE_NAME}/private/backups/*-database.sql.gz | head -1")"
if [[ -z "$BACKUP" ]]; then
	echo "No database backup was found. Refusing to copy." >&2
	exit 2
fi

sudo docker compose exec -T \
	-e BACKUP_DESTINATION \
	-e BACKUP_PASSPHRASE \
	backend bench --site "$SITE_NAME" execute sarathee_erp.ops.seal_offhost_backup --kwargs "{'source_path': '${BACKUP}'}"
