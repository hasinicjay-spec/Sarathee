#!/bin/bash
# Local TLS check for a container. Hostinger Business terminates HTTPS itself.
# This script is not the production deploy.
set -euo pipefail

if [[ ! -s /certs/fullchain.pem || ! -s /certs/privkey.pem ]]; then
	echo "TLS certificates are not mounted at /certs/fullchain.pem and /certs/privkey.pem. Refusing to start." >&2
	exit 1
fi

export BACKEND="${BACKEND:-backend:8000}"
export SOCKETIO="${SOCKETIO:-websocket:9000}"
export SITE_NAME="${SITE_NAME:?Set SITE_NAME}"
export PROXY_READ_TIMEOUT="${PROXY_READ_TIMEOUT:-120}"
export CLIENT_MAX_BODY_SIZE="${CLIENT_MAX_BODY_SIZE:-50m}"

envsubst '${BACKEND} ${SOCKETIO} ${SITE_NAME} ${PROXY_READ_TIMEOUT} ${CLIENT_MAX_BODY_SIZE}' \
	</deploy/frappe-https.conf.template >/etc/nginx/conf.d/frappe.conf

if [[ "${1:-}" == "test" ]]; then
	nginx -t
	exit 0
fi

exec nginx -g "daemon off;"
