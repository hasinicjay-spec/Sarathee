# Go-live on Hostinger Business

Hasini chose not to buy a VPS. Production is the Business Web Hosting plan already on the account (order `1009843955`, `hostinger_business_v3`). Nothing new was purchased.

The temporary site is https://efficient-plum-gazelle-93.hostingersite.com. Datacenter `boston`, the first datacenter the plan offered. Account username `u718580638`.

https://saratheedenim.com was not pointed here. Its DNS still serves Shopify, including `www` CNAME `shops.myshopify.com`. The zone has no MX and no TXT records. None were added or removed.

## What this plan runs

`hosting/` is an Express process.

| Piece | Pin |
| --- | --- |
| Node.js | 22 (plan build setting; `engines` is `22.x`) |
| Express | 4.22.3 |
| mysql2 | 3.26.1 |
| Database | the plan MySQL, host `127.0.0.1`, port 3306 |
| Queue | table `sarathee_job`, drained by cron, not a resident worker |
| HTTPS | the platform certificate on the `*.hostingersite.com` name |

`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, and `DATABASE_URL` are written by the plan. The password is not in git. `CRON_TOKEN` and `TEXTIT_API_KEY` are environment variables on the website. An empty `TEXTIT_API_KEY` leaves the cron drain unsent. Order-confirmation previews use an in-process fake provider and do not call `api.textit.biz`.

Cron calls `POST /internal/cron/drain` with `X-Cron-Token`. The same idea in the Frappe app is `sarathee_erp.sms.drain`, for the local test site. The plan cannot run `bench`.

The same process now signs in and posts a fabric receipt. A clerk assigned to Retail Shop can receive. An outsider and a guest cannot, and an unassigned warehouse is refused. One receipt of 100 yards (rolls of 60 and 40), at USD 2 per yard, LKR 300 per USD, and freight LKR 6,000, posts stock of 100 yards and LKR 66,000. Landed cost is LKR 660 per yard (LKR 39,600 and LKR 26,400). The general ledger debits Stock In Hand LKR 66,000 and credits Stock Received But Not Billed LKR 60,000 and Freight and Forwarding Charges LKR 6,000. The same idempotency key returns that receipt and does not post again.

A variant needs a unique SKU and a unique barcode. Lookup by that barcode returns the variant. A factory clerk can dispatch yards into Goods In Transit, and only the destination clerk can receive them. Receiving 15 and then 5 of a 20-yard transfer ends transit at 0. Repeating the last receipt does not post again. The Retail Shop receipt of 100 yards is a different roll and is left in place.

`factory@sarathee.local` is assigned to Garment Factory. `wholesale@sarathee.local` is assigned to Wholesale Shop 1. They use the same development password as the retail clerk.

A supervisor can turn a new 60-yard roll and a new 40-yard roll into 20 jeans. Consuming 30 and 10 yards plus LKR 6,000 conversion leaves 30 yards on each roll, finished stock of LKR 32,400 (LKR 1,620 each), and no WIP. Twelve of those jeans can move to Wholesale Shop 1 in receipts of 10 and 2. The factory then holds 8 and the shop holds 12. `FR-1` is not one of those rolls.

A wholesale seller can sell 6 of the shop's jeans on credit at LKR 2,700, collect LKR 10,000, and restock one return only after inspection. The credit is applied to the invoice. A retail clerk cannot open or export that invoice. The factory's 8 jeans and the two production rolls stay where they are.

Checked on the temporary site. `FR-1` stayed 100 yards and LKR 66,000, with 2 stock rows and 4 ledger rows, before and after. New receipt `FR-3` is `ROLL-60-MAKE` and `ROLL-40-MAKE` at LKR 660 per yard. Work order `WO-1`, finished batch `FG-WO-1`, holds the trace for both roll ids. Factory on hand of that batch is 8, Wholesale Shop 1 is 12, and transit is 0. Repeating the 2-jean receipt did not post again.

A retail cashier can sell one jean by barcode at the Retail Shop. Cash tender above the price returns change, with one stock issue and one cash posting. Two tills cannot both take the last retail unit. That stock is a separate retail batch, so the wholesale shop's 7 jeans stay put. Live, barcode `BCRETAIL1` sold one jean for LKR 2,700 against a LKR 3,000 tender, change LKR 300, and one stock issue. Till 1 then took the last unit. Till 2 was refused. Retail quantity left is 0. Replaying the winning sale did not post again. Wholesale stayed at 7, and the owner screen still shows net sales LKR 13,500 and cash LKR 10,000.

A signed-in user can preview an order confirmation. The text is stored on its own notice, and the fake provider accepts it only after that row commits. A timeout is resolved from the provider before any retry, so the provider shows one send. An opt-out is stored and is not sent. Live, `cashier@sarathee.local` previewed `LIVE-ORDER-1`. The stored row is `SMS-1` on `NOTICE-1`, status accepted, and the stored send count is 1. The same preview again stayed at that one send. The wholesale sale, owner screen, and retail till figures were read again and were unchanged.

A director can open the owner screen. It reads posted sales, the cash ledger, debtors, reorder levels, and unfinished work orders. A retail clerk cannot open it. On the live site the shop sold 5 jeans for LKR 13,500, the LKR 10,000 cash matches, Wholesale Buyer owes LKR 3,500, no style is under a reorder level, and no work order is unfinished.

Payroll uses the rates checked on 3 December 2026. Employee EPF is 8% of gross. Employer EPF 12% and ETF 3% are not deducted from net pay. APIT stays in preview and a post that asks to use it is refused. A 22:00 to 06:00 punch in Asia/Colombo is one shift, and a repeated punch is ignored. The preparer cannot approve their own run. Labour of LKR 2,000 already inside the jeans is paid without changing that stock.

The wholesale sale of those 12 was also checked. `SINV-1` sold 6 at LKR 2,700. After LKR 10,000 collected and one resellable return, the shop holds 7, the factory still holds 8, transit is 0, the customer owes LKR 3,500, net sales are LKR 13,500, and net cost of goods sold is LKR 8,100. The production rolls are still 30 and 30. A retail clerk cannot open or export `SINV-1`. Repeating the payment and the inspection did not post again.

Payroll was checked without moving that stock. A punch at 22:00 on 10 December 2026 and the same punch again is one check-in. The shift to 06:00 the next morning is one attendance of 8 hours on 10 December. Gross LKR 100,000 posts employee EPF LKR 8,000 and net pay LKR 92,000. Employer EPF is LKR 12,000 and ETF is LKR 3,000, so employer cost is LKR 15,000 and is not taken from net pay. The preparer cannot approve the run. APIT preview on LKR 200,000 is LKR 3,000 and a post that asks to use APIT is refused. Nadee can download slip `SLIP-1`. The retail clerk cannot. Paying the LKR 2,000 labour already in the jeans left the factory at 8 jeans, value LKR 12,960, and the shop at 7.

Checked after this deploy. `FR-1` is still 100 yards and LKR 66,000, with 2 stock rows and 4 ledger rows. A separate factory receipt put 20 yards on `ROLL-20-FACTORY`. Barcode `BCLIVE1` looks up `SKU-LIVE-1`. Dispatch `ST-1` left the factory at 0 and transit at 20. The retail clerk was refused. Receiving 15 then 5 left transit at 0 and Wholesale Shop 1 at 20. Repeating the 5-yard receipt stayed on those quantities.

The development sign-in on this temporary hostname is the same pair already printed in the README for local staff: `clerk@sarathee.local` and `outsider@sarathee.local`.

Checked on https://efficient-plum-gazelle-93.hostingersite.com after the receipt deploy. A guest call returned 401. `outsider@sarathee.local` signed in and was refused with 403, and no receipt was stored. `clerk@sarathee.local` signed in, posted idempotency key `hostinger-phase1-100yd`, and received `FR-1` / `PR-1` / `LCV-1`. Stock is 100 yards and LKR 66,000 (2 stock rows). Stock In Hand debit LKR 66,000, Stock Received But Not Billed credit LKR 60,000, Freight and Forwarding Charges credit LKR 6,000 (4 ledger rows). Rolls `ROLL-60-LIVE` LKR 39,600 and `ROLL-40-LIVE` LKR 26,400, both LKR 660 per yard. The same call again returned `duplicate: true` with those same row counts. A post into Wholesale Shop 1 returned 403.

Health check: `GET /api/method/ping`. Checked at 23:15 Asia/Colombo on 3 Dec 2026: HTTPS 200, `{"message":"pong","database":"ok","queue":"cron","redis":false}`. HTTP redirects to HTTPS. The plan certificate is active and the HTTPS redirect is on. Cron runs every 5 minutes and the drain call returned `{"ok":true,"results":[]}`.

The database is `u718580638_sarathee` (user `u718580638_sarathee`, limit 3072 MB). The Node process reads `DB_HOST` from the environment. That value is not the external `srv2183.hstgr.io` hostname, and no remote access rule was added.

## What this plan cannot run

- Frappe, ERPNext, and Frappe HR. The staff flows (receipts, stock, manufacturing, sales, payroll, books) still execute only in the local test stack.
- Redis, socket.io, gunicorn, and always-on queue workers or the Frappe scheduler.
- Docker, named volumes, and certificates mounted from `TLS_CERT_DIR`.
- The local MariaDB 11.8 pin. The plan chooses the MySQL version.
- A cutover of saratheedenim.com. That waits until Hasini asks, and until these business flows actually run on the temporary site.

## Local tests

`docker-compose.yml` is unchanged in role: it boots Frappe so `bench --site sarathee.localhost run-tests --app sarathee_erp` can run. That stack still has Redis because Frappe requires it. It is not what gets deployed.

`docker-compose.production.yml` is removed. `deploy/nginx-https.sh` is not the production front door.

```bash
cd hosting && npm test
```

That checks the cron queue and the ping response without Hostinger.
