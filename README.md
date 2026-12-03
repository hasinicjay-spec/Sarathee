# Sarathee Denim ERP

Phase 1 runs ERPNext, Frappe, and Frappe HR in Docker and adds the `sarathee_erp` app. An assigned staff user signs in and receives fabric rolls. The receipt posts a real Purchase Receipt and a Landed Cost Voucher, so stock and the general ledger move together. A second submit with the same idempotency key returns the original document.

This repository does not deploy to Hostinger or change https://saratheedenim.com. `docker-compose.production.yml` is the production shape, with secrets in the environment and HTTPS from mounted certificates. It has not been pointed at the live domain. Staging and production are not verified. See `docs/go-live.md`.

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
| `clerk@sarathee.local` | `SaratheeDev#2026` | Receive into Retail Shop only. Cannot manufacture. |
| `supervisor@sarathee.local` | `SaratheeDev#2026` | Release production at the Garment Factory. |
| `operator@sarathee.local` | `SaratheeDev#2026` | See assigned job cards. Cannot release. |
| `cashier@sarathee.local` | `SaratheeDev#2026` | Retail till at Retail Shop. Cannot open a wholesale invoice. |
| `wholesale@sarathee.local` | `SaratheeDev#2026` | Wholesale orders at Wholesale Shop 1. |

The company is Sarathee Denim, currency LKR, country Sri Lanka, timezone Asia/Colombo. Locations: Retail Shop, Wholesale Shop 1, Wholesale Shop 2, Garment Factory, Head Office.

## Run the tests

The same command runs the phase 1 receipt tests, the phase 2 stock and purchasing tests, the phase 3 manufacturing tests, the phase 4 sales tests, and the phase 5 payroll and books tests.

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

or:

```bash
./scripts/run-phase1-test.sh
```

Phase 1 receives 100 yards as a 60-yard roll and a 40-yard roll at USD 2 per yard, exchange rate LKR 300, plus freight of LKR 6,000. Landed cost is LKR 660 per yard. Phase 2 checks variant barcodes, a 20-yard transfer that stays in transit until both receipts, kg-to-yard refusal, an import landed cost, late freight, and a blind count that waits for a second approver.

On http://localhost:8080/sarathee the signed-in page has barcode lookup, transfer, a local purchase receipt, production, a retail till, a wholesale wizard, and an owner screen. The current location stays in the header. Lookup, transfer, and purchase drafts are stored under separate keys for the signed-in user. Production releases a work order only for a supervisor assigned to that factory. The owner screen loads posted sales, collections, debtors, reorder, and open work orders for a director. Other logins are refused by the server.

## Staff UI during development

The page served by Frappe is the built bundle in `sarathee_erp/sarathee_erp/public/frontend`. Rebuild it with:

```bash
cd sarathee_erp/frontend
npm install
npm run build
```

`npm run dev` serves the Vue app on port 8081 and proxies `/api` to port 8080.

## What is left for later

See `docs/PROGRESS.md`. APIT stays in preview until Inland Revenue (Amendment) Act No. 11 of 2026 is checked against the December 2026 pay period. A live deploy is not in this slice. `TEXTIT_API_KEY` belongs in the server environment, not in git. A second Company can be added in ERPNext later. Intercompany postings are not implemented.
