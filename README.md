# Sarathee Denim ERP

Phase 1 runs ERPNext, Frappe, and Frappe HR in Docker and adds the `sarathee_erp` app. An assigned staff user signs in and receives fabric rolls. The receipt posts a real Purchase Receipt and a Landed Cost Voucher, so stock and the general ledger move together. A second submit with the same idempotency key returns the original document.

This repository does not deploy to Hostinger or change https://saratheedenim.com.

## Pinned versions

| Piece | Version |
| --- | --- |
| Image | `frappe/erpnext:v16.61.0` |
| Frappe | 16.62.0, baked into that image |
| ERPNext | 16.61.0 |
| Frappe HR | 16.60.1 |
| MariaDB | 11.8.10 (`mariadb:11.8` digest in `docker-compose.yml`) |
| Redis | 6.2.24 |
| Staff UI | Vue 3, TypeScript, Vite, Frappe UI 1.2, Tailwind 3 |

Python inside the image is 3.14.

## Boot locally

Docker is required. From this directory:

```bash
docker compose build
docker compose up -d
```

The first boot creates the site `sarathee.localhost`, installs ERPNext, Frappe HR, and `sarathee_erp`, then builds the company. That step is the long one. Watch it with:

```bash
docker compose logs -f create-site
```

When `create-site` exits 0, open http://localhost:8080/sarathee

Local passwords, for this development stack only:

| Login | Password | What they can do |
| --- | --- | --- |
| Administrator | `admin` | Frappe desk at http://localhost:8080/app |
| `director@sarathee.local` | `SaratheeDev#2026` | Read receipts. Assigned to every location. |
| `users@sarathee.local` | `SaratheeDev#2026` | Users, employees, and locations. Cannot receive. |
| `purchasing@sarathee.local` | `SaratheeDev#2026` | Receive into any of the five locations. |
| `clerk@sarathee.local` | `SaratheeDev#2026` | Receive into Retail Shop only. |

The company is Sarathee Denim, currency LKR, country Sri Lanka, timezone Asia/Colombo. Locations: Retail Shop, Wholesale Shop 1, Wholesale Shop 2, Garment Factory, Head Office.

## Run the phase 1 test

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

or:

```bash
./scripts/run-phase1-test.sh
```

The test receives 100 yards as a 60-yard roll and a 40-yard roll at USD 2 per yard, exchange rate LKR 300, plus freight of LKR 6,000. Landed cost is LKR 660 per yard (LKR 39,600 and LKR 26,400). It checks one stock posting and one general-ledger posting, a duplicate submit, a user with no receipt role, a guest, and a warehouse the clerk is not assigned to.

## Staff UI during development

The page served by Frappe is the built bundle in `sarathee_erp/sarathee_erp/public/frontend`. Rebuild it with:

```bash
cd sarathee_erp/frontend
npm install
npm run build
```

`npm run dev` serves the Vue app on port 8081 and proxies `/api` to port 8080.

## What is left for later

See `docs/PROGRESS.md`. Manufacturing, POS, wholesale, SMS, payroll, reports, and CSV import are not in this slice. A second Company can be added in ERPNext later. Intercompany postings are not implemented.
