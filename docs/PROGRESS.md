# Sarathee Denim ERP — progress

## Hostinger Business

Status: the temporary site is the deploy target. https://saratheedenim.com is unchanged.

Hasini did not buy a VPS. Order `1009843955` (`hostinger_business_v3`) already includes Node.js, MySQL, cron, files, Git, and SSL. It does not include Docker, Redis, or a Python application runtime. Production is `hosting/` on https://efficient-plum-gazelle-93.hostingersite.com. At 23:15 Asia/Colombo on 3 Dec 2026, `GET /api/method/ping` returned HTTPS 200 with `database` `ok`. The database name is `u718580638_sarathee`.

Pins: Node.js 22, Express 4.22.3, mysql2 3.26.1. The database is the plan MySQL at `127.0.0.1`. Background work is the `sarathee_job` table plus cron, and `sarathee_erp.sms.drain` on the local Frappe site. `docker-compose.production.yml` is removed.

`cd hosting && npm test` covers ping, the queue, sign-in, the 100-yard fabric receipt, unique barcodes, the 20-yard transfer, 20 jeans at LKR 1,620, the wholesale credit sale, payroll, the owner screen, retail POS, and a fake TextIt order confirmation. The Frappe suite is still `docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp`. That local stack keeps Redis because Frappe requires it. The staff flows do not run on the temporary site. See `docs/go-live.md`.

## Phase 6 — operations and go-live prep

Status: local Frappe checks. The production target has moved to the Hostinger Business section above.

Phase 6 is on branch `cursor/phase6-ops-golive-3df1`. It starts from the phase 5 head. It does not add commits to the earlier phase branches. The local test image stays ERPNext 16.61.0, Frappe 16.62.0 inside that image, Frappe HR 16.60.1, MariaDB 11.8.10, and Redis 6.2.24.

DNS for saratheedenim.com was not changed. No hosting was bought.

### What works

Backup and restore, on the local Frappe stack:

```bash
./scripts/restore-check.sh
```

The dump `20261203_115652-sarathee_localhost-database.sql.gz` (2.1 MiB) was restored into a fresh MariaDB volume. `ACC-SINV-2026-00041` outstanding was `3500.000000000` after the restore. The temporary volume was then removed.

`deploy/offhost-backup.env` leaves `BACKUP_DESTINATION` empty. `./scripts/offhost-backup.sh` exits 2 and does not copy. A local `file://` seal uses AES-256-CBC and does not open a network connection. Nothing was sent to a third party.

Barcode lookup with 10,000 variants and 100,000 stock rows: one-reader p95 4.59 ms, 20-reader p95 48.88 ms, on this 4-CPU 15 GiB VM. Details and the change still required are in `docs/performance.md`.

The Owner item in `/sarathee` is shown only when the session has `can_owner`, which is the same Director check the server uses. A cashier does not see it.

`docs/permission-matrix.md`, `docs/staff-guide.md`, and `docs/go-live.md` describe the enforced roles, the four staff jobs, and the unchecked cutover steps.

### Commands

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

```
Ran 27 tests in 82.055s

OK
```

Phase 6 adds 2 tests.

### Not in this slice

Staging, production, DNS, and the live domain. Cutover waits for Hasini’s approval.

## Phase 5 — payroll, books, and opening imports

Status: local. Staging is not verified. Production is not verified.

Phase 5 is on branch `cursor/phase5-payroll-finance-3df1`. It starts from the phase 4 head, after the LKR 2,700 return credit is allocated to the sales invoice. It does not add commits to the phase 1, phase 2, phase 3, or phase 4 branches. Versions stay ERPNext 16.61.0, Frappe 16.62.0 inside that image, Frappe HR 16.60.1, MariaDB 11.8.10, and Redis 6.2.24. No Hostinger, DNS, or live deploy. The acceptance stock and the LKR 3,500 / 13,500 / 8,100 figures are unchanged. After that allocation, the invoice outstanding is LKR 3,500 and the credit note outstanding is LKR 0.

### What works

Native documents: Employee, Attendance, Leave Application, Salary Slip, Payroll Entry, Journal Entry, Payment Entry, and Asset. A second approval of the same payroll run returns the posted result and does not add ledger rows.

Attendance in Asia/Colombo:

- A punch from 22:00 to 06:00 is one attendance on the start date, eight hours, not two days. A duplicate punch is ignored.
- A missed punch blocks payroll until a different user approves the correction.
- A day worked at another branch is stored against that branch.
- A shared-device punch can be posted by someone who cannot open payroll.
- A CSV import with a duplicate employee and date posts nothing and reports the duplicate.

Pay:

- The preparer cannot approve their own run. A second person approves. The run posts once.
- The employee sees only their own attendance and can download their own payslip. The download checks permission again on the server.
- A branch manager sees team attendance and cannot download a payslip.
- A user administrator cannot download pay. A separate payroll role is required.
- Suspending a user turns the login off. The next sign-in is refused. Older documents stay.
- Factory labour already in the jeans (source id on the production release, LKR 2,000) is paid by debiting Conversion Labour and crediting Sarathee Bank. There is no second stock ledger row. The release still stores labour cost LKR 2,000. Net of the manufacture credit and this debit, that labour stays LKR 2,000 inside the jeans.
- On a gross of LKR 100,000 the posted slip stores employee EPF LKR 8,000 and net pay LKR 92,000. Employer EPF LKR 12,000 and ETF LKR 3,000 are employer cost, not deductions from net pay.

Statutory rules, checked on 3 December 2026. A rule posts only when its status is Active. Preview rules are refused.

| Rule | Rate | Status | Source |
| --- | --- | --- | --- |
| Employee EPF | 8% of monthly earnings, deducted from pay | Active | https://epf.lk/?page_id=811 |
| Employer EPF | 12% of monthly earnings, employer cost | Active | https://www.cbsl.gov.lk/en/employees-provident-fund |
| ETF | 3% of monthly earnings, employer cost, not deducted | Active | https://etfb.lk/employers-faq/ |
| APIT | 2025/2026 Table 01 was read. Example in preview: LKR 200,000 of monthly profits gives LKR 3,000. | Preview | https://www.ird.gov.lk/en/publications/APIT_Tax_Tables/2025-2026/Table%20-%201/02.%20APIT_2526_Table_01_Text.pdf |

APIT stays in preview. The IRD index says the 2025/2026 tables apply to later years unless replaced (https://www.ird.gov.lk/en/publications/APIT_Tax_Tables/2025-2026/Index/01.%20APIT_2526_Index.pdf). The IRD APIT page also lists Inland Revenue (Amendment) Act No. 11 of 2026, certified 3 June 2026. That act was not read, so it is not confirmed that Table 01 is unchanged for a December 2026 pay period. Posting refuses a preview rule.

Books, without rewriting the posted sales:

- Petty cash needs a different approver.
- An unbalanced journal is rejected. A posted journal reverses only with a reason, and the original stays submitted.
- Bank reconciliation matches the LKR 10,000 collection.
- A locked January 2026 period rejects a sales invoice dated 15 January 2026.
- The trial balance debit equals the credit.
- Customer ageing includes the LKR 3,500 invoice and names that invoice.
- Sales by branch, stock valuation, and the owner screen are on `/sarathee`. The owner screen reads posted sales by shop, whether a collection was matched, who owes money, styles under the reorder level, and work orders that are not finished. A cashier can open the panel. The server refuses the books.
- A sewing-machine Asset is stored at a gross purchase amount of LKR 50,000.

Opening imports run against a company name other than Sarathee Denim, so the acceptance company is not posted into. CSV templates cover products, barcodes, rolls, opening stock, customers, suppliers, employees, outstanding invoices, and opening balances. Preview reports a duplicate customer code and posts nothing. An import of two new codes creates both customers, and a second import of the first code is rejected.

### Commands

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

### Test results

```
Ran 25 tests in 76.978s

OK
```

Phase 1 has 5 tests, phase 2 has 9, phase 3 has 2, phase 4 has 5, and phase 5 adds 4.

### Not in this slice

A live deploy. APIT is not activated. The owner panel is visible to a cashier; the data is refused on the server. The camera button was not tried on a physical camera.

## Phase 4 — sales, POS, and SMS

Status: local. Staging is not verified. Production is not verified.

Phase 4 is on branch `cursor/phase4-sales-pos-3df1`. It starts from the phase 3 head and does not add commits to the phase 1, phase 2, or phase 3 branches. Versions stay ERPNext 16.61.0, Frappe 16.62.0 inside that image, Frappe HR 16.60.1, MariaDB 11.8.10, and Redis 6.2.24. No Hostinger, DNS, or live deploy. `TEXTIT_API_KEY` is read from the server environment and is not stored in git. Tests use a fake SMS provider.

### What works

Native documents: Sales Order, Delivery Note, Sales Invoice, Payment Entry, and a sales return. The delivery note issues stock. The invoice does not issue it again. A second submit of the same payment or return key does not post again.

The acceptance test builds the phase 3 position first: 30 and 30 yards of fabric, 8 jeans at the factory, 12 at Wholesale Shop 1, cost LKR 1,620, work in progress zero, transit zero. Then, at Wholesale Shop 1:

- Sell 6 jeans on credit at LKR 2,700.
- Collect LKR 10,000.
- Take one jean back into quarantine, inspect it as resellable, then restock it and credit the invoice.
- End state: fabric still 60 yards, factory still 8, shop 7, transit zero, work in progress zero. Debtors net to LKR 3,500. Net sales LKR 13,500. Net cost of goods sold LKR 8,100. Cash LKR 10,000.

Also covered with stock or ledger figures:

- Retail POS: barcode lookup, held basket with no stock movement, split cash and card tender, cash change that does not enter the ledger, 80 mm and A4 receipt reprint, exchange with the difference due, and store credit. Opening float, a counted variance, and a handover that does not post twice.
- Two tills. The first sale takes the last unit. The second is refused. Stock stays at zero.
- Wholesale: price list, size and colour grid, mixed-size minimum, volume discount, credit limit, terms, partial delivery and backorder, partial payment, quotation with a reservation before any invoice, and repeat into a separate draft. Fulfilment, invoice, and payment statuses stay on separate fields.
- A discount above the cashier's authority and a sale over the credit limit wait for a different approver. Nothing is posted before that approval.
- A retail cashier cannot open, print, or download Wholesale Shop 1's invoice.
- A return older than the return window is rejected. Returned goods sit in quarantine until inspection, then move to the shop only if they are resellable.
- Courier shipment with a packing list, waybill, and CSV manifest. COD of LKR 2,700 with a LKR 200 fee banks LKR 2,500, clears the customer, and posts the fee once.
- TextIt request shape: JSON `{"to","text"}`, `Content-Type: application/json`, `X-API-VERSION: v1`, and `Authorization: Basic` from the secret. Sri Lankan numbers are normalized. English and Sinhala templates can be previewed. Opt-out sends nothing. Order confirmation, pickup, and dispatch are queued with the document and are not sent until the worker runs. Provider acceptance is stored separately from delivery. An ambiguous timeout is resolved before another send, and the fake provider records one send.

Staff screens at `/sarathee` add the till and the five-step wholesale wizard. The current location stays in the header. Lookup, transfer, and purchase drafts use separate browser keys, and each key includes the signed-in user. Wholesale drafts are stored per step and per document.

### Commands

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

### Test results

```
Ran 21 tests in 61.611s

OK
```

Phase 1 has 5 tests, phase 2 has 9, phase 3 has 2, and phase 4 adds 5.

### Not in this slice

Payroll and a live deploy. The LKR 2,700 return is allocated to the sales invoice, so that invoice's outstanding is LKR 3,500 and the credit note is fully allocated. Debtors for those documents also net to LKR 3,500. The camera button was not tried on a physical camera.

## Phase 3 — manufacturing

Status: local. Staging is not verified. Production is not verified.

Phase 3 is on branch `cursor/phase3-manufacturing-3df1`. It starts from the phase 2 head, including the approved manual landed-cost split, and does not add commits to `cursor/phase2-stock-purchasing-3df1` or `cursor/phase1-fabric-receipt-3df1`. Versions stay ERPNext 16.61.0, Frappe 16.62.0 inside that image, Frappe HR 16.60.1, MariaDB 11.8.10, and Redis 6.2.24. No Hostinger, DNS, or live deploy.

### What works

Native documents only: BOM, Routing, Work Order, Job Card, and a manufacturing Stock Entry, plus the phase 2 transfer Stock Entry. One stock ledger and one general ledger. A second submit of the same release key returns the original work order and does not add ledger rows.

The acceptance run uses the phase 1 rolls, 60 yards and 40 yards, landed at LKR 660 per yard:

- Consume 30 yards from the first roll and 10 from the second.
- Add LKR 6,000 conversion, kept separate as labour LKR 2,000, piece rate LKR 1,000, subcontract LKR 2,000, and overhead LKR 1,000. Labour is stored with source id `LAB-001` so a later payroll link can see it was already costed. Payroll is not built.
- Produce 20 jeans. Finished stock value is LKR 32,400, which is LKR 1,620 each. Material is LKR 26,400.
- The rolls have 30 yards and 30 yards left. Work-in-progress quantity and value for those rolls are zero. The four conversion accounts are credited once, for LKR 2,000, LKR 1,000, LKR 2,000, and LKR 1,000.
- Transfer 12 jeans to Wholesale Shop 1 with the existing transfer. Receive 10, then 2. The factory batch holds 8, the shop holds 12, transit is zero, and the batch is still worth LKR 32,400. Repeating the last receipt does not add a stock or ledger posting.
- From the finished batch, the trace returns the work order and both roll ids. From the first roll, it returns the work order and the finished batch.

Also covered, each with a stock or ledger figure:

- Versioned BOM, size ratio, cutting plan (10 and 10), the Jean Making route, workstations, and six submitted job cards. A further BOM version does not create a stock entry. The bundle ticket carries the style, size, quantity, and a Code 128 symbol.
- Operation log for sewing with actual usage, remnant, shrinkage, defects, seconds, scrap, rework, and a partial quantity. Seconds and scrap are stock items with `is_sales_item` off, received at zero value. Sellable jean quantity does not change.
- Outsourced washing: 8 pieces sent, 6 returned, 2 outstanding at the subcontractor. The subcontract fee of LKR 1,500 is one Purchase Invoice debit. A second submit does not post it again.
- Machine maintenance stores the machine, the next due date, downtime, and the assigned operator. Jean quantity is unchanged.
- Staff production screen at `/sarathee`: style and quantities by size and colour, material check, roll and shade lot, the operation list, cost preview, and release. The current location stays in the header. Each signed-in user's draft is kept in the browser across a refresh.
- A production supervisor assigned to the factory can release. An operator sees the job cards assigned to them and cannot release or approve. A retail clerk cannot manufacture. Guests are denied.

### Commands

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

### Test results

```
Ran 16 tests in 22.623s

OK
```

Phase 1's five tests and phase 2's nine tests still pass. Phase 3 adds two tests: the jean acceptance (stock, cost, transfer, trace, permissions, seconds, scrap, and maintenance) and the outsource fee.

### Not in this slice

POS, wholesale billing, SMS, payroll, reports, and a live deploy. The camera scanner is present from phase 2 and was not exercised against a physical camera. A recorded partial quantity does not leave the acceptance work order half-open; that order is completed so the 20 jeans and the zero WIP balance can post. Intercompany posting is still not built.

## Phase 2 — stock, barcodes, purchasing, imports

Status: local. Staging is not verified. Production is not verified.

Phase 2 is on branch `cursor/phase2-stock-purchasing-3df1`. It starts from the phase 1 commit and does not add commits to `cursor/phase1-fabric-receipt-3df1`. Versions stay ERPNext 16.61.0, Frappe 16.62.0 inside that image, Frappe HR 16.60.1, MariaDB 11.8.10, and Redis 6.2.24. No Hostinger, DNS, or live deploy.

### What works

Native documents only: Item, Batch, Purchase Order, Purchase Receipt, Purchase Invoice, Stock Entry, Landed Cost Voucher, Material Request, and Quality Inspection. One stock ledger and one general ledger.

- Sellable variants by size, colour, wash, fit, and length. SKU is the item code. Code 128 data is generated for thermal and A4 labels (variants, rolls, batches, bins). Item groups: Fabric, Trims, Buttons, Zips, Packaging, WIP, Finished Garments, Seconds, Scrap.
- Rolls now also store shipment, dye/shade lot, width, specification, and weight. UOMs include yards, metres, kilograms, pieces (`Nos`), and packs. Kg-to-yard uses a measured roll or a material-specific factor and refuses the conversion when neither exists.
- Barcode lookup for a keyboard wedge or typed code. One variant barcode returns every batch as a separate row. A batch barcode returns that batch only. The staff page uses `BarcodeDetector` when the browser has it, otherwise manual entry.
- Stock position by warehouse: on-hand, reserved, available, incoming, in-transit, damaged, quarantined. Stock card and batch history. Low-stock alerts use the item reorder level.
- Transfer: dispatch into Goods In Transit, partial receipt, then the remainder. A second submit of a receipt key returns the original stock entry. Oversell is rejected. A clerk who is not assigned to the destination cannot post the receipt.
- Local purchase in LKR: material request, purchase order, partial receipt, incoming inspection, supplier invoice, and outstanding balance.
- Import shipment stores container, packing list, bill of lading, customs reference, clearing agent, and ETA, plus currency, exchange rate, LKR material value, and freight, insurance, duty, clearance, inland transport, and recoverable tax as separate amounts. Landed cost can be allocated by value, quantity, weight, or an approved manual split.
- Late freight after an issue posts one Landed Cost Voucher. Remaining stock value and the issued value both move, and a repeat submit does not move them again.
- Blind count does not change stock. The requester cannot approve it. A different director approves with a reason, then a stock entry posts. The protected audit log stores requester, approver, decision, reason, and time.

Staff UI at `/sarathee`: barcode lookup, transfer steps, and local purchase receipt. Current location stays in the header. Drafts are stored in the browser and restored after a refresh.

### Commands

```bash
docker compose exec backend bench --site sarathee.localhost run-tests --app sarathee_erp
```

### Test results

```
Ran 13 tests in 8.633s

OK
```

Phase 1's five tests still pass. Phase 2's eight tests pass, including:

- Unique SKU and barcode. Lookup returns the variant. Two batches stay distinct.
- Transfer 20 yards from the factory to Wholesale Shop 1. After dispatch, in-transit is 20 higher and source on-hand is 20 lower. Receive 15, then 5. Transit returns to where it started. Repeating the final receipt does not double-post. A retail-only clerk cannot post the wholesale receipt.
- Kg-to-yard without a measured roll or a material factor is rejected.
- Import at USD 2/yard and LKR 300, plus duty LKR 4,000 and freight LKR 2,000 allocated by value. Material is LKR 60,000. Cost per yard is (60,000 + 6,000) / 100 = LKR 660. The 60-yard roll is LKR 39,600 and the 40-yard roll is LKR 26,400.
- Issue 10 yards from a 100-yard roll at LKR 600, then LKR 1,000 late freight (LKR 10 per yard). Remaining value becomes LKR 54,900 and the issued value becomes LKR 6,100, once.
- A blind-count variance stays unposted until a different user approves it.
- Guest and an unassigned warehouse are still denied.
- A 10 kg / 30 kg weight split of LKR 4,000 is LKR 1,000 and LKR 3,000. An unapproved manual split does not create a shipment.
- An approved manual split of LKR 6,000 as LKR 5,000 and LKR 1,000 posts a Landed Cost Voucher. The rolls land at LKR 41,000 and LKR 25,000. Stock is debited LKR 66,000 and freight is credited LKR 6,000. Repeating the submit does not add ledger rows.

### Not in this slice

Manufacturing, POS, wholesale billing, SMS, payroll, reports, and a live deploy. Intercompany posting is still not built. A second Company remains a normal ERPNext company.

## Phase 1

Status: local. Staging is not verified. Production is not verified.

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
| Hostinger process | Node.js 22, Express 4.22.3, mysql2 3.26.1, plan MySQL, cron |

The table's image row is the local Frappe test stack. The image also runs Python 3.14 and Bench 5.31. Gunicorn, a websocket, a short worker, a long worker, and the scheduler are services in `docker-compose.yml` for those tests. The Hostinger process does not run them.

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

Phase 2 is the section above. The original note was:

Variants, barcodes, purchases, imports, and transfers. Build on the documents already in use:

- Item variants and barcodes on the Denim Fabric item and on Batch / Fabric Roll. Do not invent a second stock identity.
- Purchase Orders and supplier invoices before receipt, still in USD with the LKR exchange rate on the receipt.
- A supported import path for rolls (the idempotency key is the hook for a file import that must not double-post).
- Stock Entry transfers between the five warehouses, updating Fabric Roll location and remaining length from the same stock ledger.
- Still no intercompany posting. A second Company remains a normal ERPNext company when that work starts.

Manufacturing, POS, wholesale billing, SMS, payroll, reports, CSV product import beyond the roll-receipt hook, performance benchmarks, and any live deploy stay out of scope until a later phase asks for them.
