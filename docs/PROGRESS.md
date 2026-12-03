# Sarathee Denim ERP — progress

## What was in the repository

`main` had one commit, `e814bc4`, and a README that said only "Sarathee". No application code, no Docker setup, no tests, no other branches, and no uncommitted work. It was not an ERPNext bench, so this slice scaffolds one.

Nothing here touches Hostinger, DNS, or https://saratheedenim.com.

## What works

An assigned staff user can sign in on the same Frappe session and receive fabric rolls. The receipt is an ERPNext Purchase Receipt in USD plus a Landed Cost Voucher in LKR. Stock ledger and general ledger entries come from those documents. There is no parallel ledger.

Phase 1 also sets up:

- One legal company, Sarathee Denim. Currency LKR, country Sri Lanka, timezone Asia/Colombo. ERPNext can hold a second Company later. `Sarathee Settings.intercompany_enabled` stays off, and this slice does not post intercompany journals.
- Five normal, editable warehouses: Retail Shop, Wholesale Shop 1, Wholesale Shop 2, Garment Factory, Head Office.
- Separate Employee records (Frappe HR) and User logins. Saving an employee does not create a login. New users get no receipt role, so they cannot receive.
- Roles that matter now: Director, User Administrator, Purchasing Officer, Stock Clerk. Receipt is limited to warehouses assigned on User Warehouse Assignment. The check is in `sarathee_erp.api.receive_rolls`, not only in the page.
- Yards as the receipt UOM. Each roll stores supplier, roll ID, original length, remaining length, location, and landed cost, and is a batch on the stock item Denim Fabric.
- A sign-in and roll-receiving page at `/sarathee` (Vue 3, TypeScript, Vite, Frappe UI, Tailwind). Denim indigo on off-white. The current location stays in the header.

## Pinned versions

| Piece | Pin |
| --- | --- |
| Image | `frappe/erpnext:v16.61.0` |
| Frappe | 16.62.0, the version baked into that image |
| ERPNext | 16.61.0 |
| Frappe HR | 16.60.1 (`frappe/hrms` tag `v16.60.1`) |
| MariaDB | 11.8.10, digest pinned in `docker-compose.yml` |
| Redis | 6.2.24, digest pinned in `docker-compose.yml` |
| Staff UI | Vue 3.5, Vite 6, Frappe UI 1.2.0, Tailwind 3.4 |

The image also runs Python 3.14 and Bench 5.31. Gunicorn, a websocket, a short worker, a long worker, and the scheduler are all services in `docker-compose.yml`.

## Commands

```bash
docker compose build
docker compose up -d
docker compose logs -f create-site
```

When `create-site` exits 0:

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

The same test command is `./scripts/run-phase1-test.sh`. The staff page is http://localhost:8080/sarathee. Local desk login is Administrator / `admin`. Seeded staff passwords are in the README and are for this development stack only.

## Test results

Command: `bench --site sarathee.localhost run-tests --app sarathee_erp`

```
Ran 5 tests in 3.733s

OK
```

`TestPhase1FabricReceipt` covers:

- `test_authorized_receipt_posts_ledgers_once` — the clerk signs in, receives 60 yards and 40 yards at USD 2 with exchange rate 300 and freight LKR 6,000. Material value is LKR 60,000. Landed cost is LKR 660 per yard (LKR 39,600 and LKR 26,400). Non-cancelled stock ledger quantity for the purchase receipt is 100 and stock value is LKR 66,000. General ledger: stock debit LKR 66,000, stock-received-but-not-billed credit LKR 60,000, freight credit LKR 6,000, and the entry balances. Submitting the same idempotency key again returns the same purchase receipt and landed cost voucher and does not add ledger rows. The audit log stores the clerk and the time, and neither the clerk nor Administrator can edit or delete it.
- `test_unauthorized_user_and_guest_are_denied` — a user with no receipt role, and Guest, are denied. No receipt is created.
- `test_unassigned_warehouse_is_denied` — the clerk, assigned only to Retail Shop, cannot receive into Wholesale Shop 1.
- `test_employee_record_is_separate_from_login` — Frappe HR is installed. An employee has no user. Turning on automatic user creation is rejected and does not create a login.
- `test_single_company_locations_currency_and_timezone` — one company, LKR, Sri Lanka, Asia/Colombo, stock UOM Yard, five locations, and the user administrator can edit warehouses but cannot submit a receipt.

The staff page was also opened in a browser. Sign-in as `clerk@sarathee.local` shows Current location: Retail Shop, and the receipt form defaults to USD 2, LKR 300 per USD, freight LKR 6,000, and rolls of 60 and 40 yards (material value LKR 60,000 before freight).

## Blockers

None for this slice. The stack is local only.

## Next task — phase 2

Variants, barcodes, purchases, imports, and transfers. Build on the documents already in use:

- Item variants and barcodes on the Denim Fabric item and on Batch / Fabric Roll. Do not invent a second stock identity.
- Purchase Orders and supplier invoices before receipt, still in USD with the LKR exchange rate on the receipt.
- A supported import path for rolls (the idempotency key is the hook for a file import that must not double-post).
- Stock Entry transfers between the five warehouses, updating Fabric Roll location and remaining length from the same stock ledger.
- Still no intercompany posting. A second Company remains a normal ERPNext company when that work starts.

Manufacturing, POS, wholesale billing, SMS, payroll, reports, CSV product import beyond the roll-receipt hook, performance benchmarks, and any live deploy stay out of scope until a later phase asks for them.
