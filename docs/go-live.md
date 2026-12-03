# Go-live checklist

Cutover waits for Hasini’s approval. This checklist does not change DNS, buy hosting, or replace https://saratheedenim.com or its email records.

## What was not done

- DNS was not changed.
- No hosting plan was purchased. No plan price or server size is recorded, because none was chosen.
- https://saratheedenim.com was not replaced, and its email records were not changed.
- The app was not published to a new public URL.
- Hostinger MCP is not in this project's tool list, and this environment has no Hostinger tools. Nothing was sent to Hostinger.
- Staging is not verified.
- Production is not verified.

## Local, done on this machine

- [x] Production compose file: `docker-compose.production.yml` (web, MariaDB, Redis, queue workers, scheduler, persistent volumes, health checks).
- [x] HTTPS termination reads mounted certificates and refuses to start when they are missing.
- [x] Secrets are environment variables. The compose file and the git history do not hold a production password or a TextIt key.
- [x] Local backup and restore, documented below. The checked invoice was still LKR 3,500 after restore.
- [x] Encrypted off-host backup config fails closed when the destination is unset. No backup was sent to a third party.
- [x] Barcode timing recorded in `docs/performance.md`.
- [x] Permission matrix, staff guide, and this checklist.
- [x] Owner navigation is hidden unless the server would allow that login.
- [x] `bench --site sarathee.localhost run-tests --app sarathee_erp` is green.

## Before any cutover

- [ ] Hasini approves the cutover in writing.
- [ ] A hosting provider and a server size are chosen by Hasini. Do not invent them here.
- [ ] TLS certificates for the chosen name are mounted at `TLS_CERT_DIR` as `fullchain.pem` and `privkey.pem`.
- [ ] `SITE_NAME`, `ADMIN_PASSWORD`, `MYSQL_ROOT_PASSWORD`, and `TEXTIT_API_KEY` are set in the server environment, not in git.
- [ ] `SITE_NAME` is not switched to saratheedenim.com until DNS is a separate, approved change.
- [ ] `SARATHEE_PRODUCTION=1` is set by `docker-compose.production.yml`. Confirm `developer_mode` is off.
- [ ] Restore a backup onto the new machine and read the invoice outstanding before serving staff.
- [ ] Repeat the barcode measurement on that machine. The numbers in `docs/performance.md` are from the build VM.
- [ ] Decide the off-host destination and passphrase. Until `BACKUP_DESTINATION` is a real approved target, leave it empty. The script will refuse to copy.
- [ ] Staging is exercised by the people who will use it. It is not verified in this slice.
- [ ] Only then is production verified. It is not verified in this slice.

## Backup and restore command

From the repository, against the local stack:

```bash
./scripts/restore-check.sh
```

That dumps `sarathee.localhost`, restores the dump into a new MariaDB volume, and prints `ACC-SINV-2026-00041`. The outstanding amount has to be `3500`. The temporary volume is removed when the script exits.

Encrypt a backup only after a destination is set. With the shipped config, this stops before any copy:

```bash
./scripts/offhost-backup.sh
```
