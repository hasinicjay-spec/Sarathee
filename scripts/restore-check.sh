#!/bin/bash
# Dump the local site and restore that dump into a fresh MariaDB volume.
# Prints the outstanding amount of ACC-SINV-2026-00041. Does not contact a third party.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
SITE_NAME="${SITE_NAME:-sarathee.localhost}"
INVOICE="${INVOICE:-ACC-SINV-2026-00041}"
VOLUME="sarathee-restore-$(date +%s)"
CONTAINER="sarathee-restore-db"
ROOT_PASSWORD="$(openssl rand -hex 16)"
IMAGE="mariadb:11.8@sha256:f9c8e1499321d4fef75cd16828bfa6e64a108710ab50c27a27e27812f22afc24"

cleanup() {
	sudo docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
	sudo docker volume rm "$VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "Dumping ${SITE_NAME}"
sudo docker compose exec -T backend bench --site "$SITE_NAME" backup
DUMP="$(sudo docker compose exec -T backend bash -lc "ls -1t /home/frappe/frappe-bench/sites/${SITE_NAME}/private/backups/*-database.sql.gz | head -1")"
echo "Dump: ${DUMP}"

sudo docker volume create "$VOLUME" >/dev/null
sudo docker run -d --name "$CONTAINER" \
	-e MYSQL_ROOT_PASSWORD="$ROOT_PASSWORD" \
	-v "${VOLUME}:/var/lib/mysql" \
	"$IMAGE" \
	--character-set-server=utf8mb4 \
	--collation-server=utf8mb4_unicode_ci \
	--skip-character-set-client-handshake >/dev/null

for _ in $(seq 1 60); do
	if sudo docker exec "$CONTAINER" healthcheck.sh --connect --innodb_initialized >/dev/null 2>&1; then
		break
	fi
	sleep 2
done

sudo docker exec "$CONTAINER" mariadb -uroot -p"$ROOT_PASSWORD" -e "CREATE DATABASE restore_check CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
echo "Restoring into a fresh volume"
sudo docker compose exec -T backend gzip -dc "$DUMP" | sudo docker exec -i "$CONTAINER" mariadb -uroot -p"$ROOT_PASSWORD" restore_check

sudo docker exec "$CONTAINER" mariadb -uroot -p"$ROOT_PASSWORD" restore_check -e \
	"SELECT name, outstanding_amount FROM \`tabSales Invoice\` WHERE name='${INVOICE}';"
