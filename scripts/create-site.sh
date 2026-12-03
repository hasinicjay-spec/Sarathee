#!/bin/bash
# Create the local Sarathee site once, then migrate on later boots.
set -euo pipefail

cd /home/frappe/frappe-bench

SITE="${SITE_NAME:-sarathee.localhost}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-admin}"
DB_ROOT_PASSWORD="${MYSQL_ROOT_PASSWORD:-admin}"

apply_runtime_flags() {
	if [[ "${SARATHEE_PRODUCTION:-}" == "1" ]]; then
		bench --site "${SITE}" set-config developer_mode 0
		bench --site "${SITE}" set-config allow_tests 0
		bench --site "${SITE}" set-config host_name "https://${SITE}"
	else
		bench --site "${SITE}" set-config developer_mode 1
		bench --site "${SITE}" set-config allow_tests true
		bench --site "${SITE}" set-config host_name "http://localhost:8080"
	fi
	bench --site "${SITE}" set-config mute_emails 1
}

wait-for-it -t 180 db:3306
wait-for-it -t 120 redis-cache:6379
wait-for-it -t 120 redis-queue:6379

echo "Waiting for common_site_config.json"
for _ in $(seq 1 60); do
	if grep -q '"db_host"' sites/common_site_config.json 2>/dev/null; then
		break
	fi
	sleep 2
done
grep -q '"db_host"' sites/common_site_config.json

if [[ -f "sites/${SITE}/site_config.json" ]]; then
	if bench --site "${SITE}" mariadb -N -e "SHOW TABLES LIKE 'tabDocType'" | grep -q tabDocType; then
		echo "Site ${SITE} already exists. Migrating."
		bench --site "${SITE}" migrate
		installed="$(bench --site "${SITE}" list-apps)"
		for app in hrms sarathee_erp; do
			if ! grep -qx "${app}" <<<"${installed}"; then
				echo "Installing ${app}"
				bench --site "${SITE}" install-app "${app}"
			fi
		done
		apply_runtime_flags
		bench --site "${SITE}" enable-scheduler || true
		bench --site "${SITE}" execute sarathee_erp.setup.ensure_site
		exit 0
	fi
	echo "Removing incomplete site ${SITE}"
	bench drop-site "${SITE}" --force --db-root-password="${DB_ROOT_PASSWORD}" \
		|| rm -rf "sites/${SITE}"
fi

echo "Creating site ${SITE}"
bench new-site "${SITE}" \
	--mariadb-user-host-login-scope='%' \
	--admin-password="${ADMIN_PASSWORD}" \
	--db-root-username=root \
	--db-root-password="${DB_ROOT_PASSWORD}" \
	--install-app erpnext \
	--set-default

bench --site "${SITE}" install-app hrms
bench --site "${SITE}" install-app sarathee_erp
apply_runtime_flags
bench --site "${SITE}" enable-scheduler
bench --site "${SITE}" execute sarathee_erp.setup.ensure_site

echo "Site ${SITE} is ready"
