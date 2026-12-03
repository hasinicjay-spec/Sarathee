#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose exec -T backend bench --site "${SITE_NAME:-sarathee.localhost}" run-tests --app sarathee_erp
