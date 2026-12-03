import assert from "node:assert/strict";
import test from "node:test";

import {
	collectPayment,
	createMemorySales,
	downloadInvoice,
	inspectReturn,
	readInvoice,
	requestReturn,
	sellCredit,
} from "./sales.js";

const seller = { email: "seller@sarathee.local", canSell: true, warehouses: ["Wholesale Shop 1"] };
const clerk = { email: "clerk@sarathee.local", canSell: false, canReceive: true, warehouses: ["Retail Shop"] };

async function shop() {
	const books = createMemorySales();
	await books.addBatch("FG-WO-1", "Wholesale Shop 1", 12, 19440);
	await books.addBatch("FG-WO-1", "Garment Factory", 8, 12960);
	return books;
}

const saleInput = {
	idempotency_key: "sell-6",
	warehouse: "Wholesale Shop 1",
	customer: "Wholesale Buyer",
	lines: [{ item_code: "JEANS", qty: 6, rate: 2700, batch_no: "FG-WO-1" }],
};

test("a credit sale, a payment, and one inspected return end at the stated balances", async () => {
	const books = await shop();
	const sold = await sellCredit(books, seller, saleInput);
	assert.equal(sold.duplicate, false);
	assert.equal(sold.shop, 6);
	assert.equal(sold.factory, 8);
	assert.equal(sold.outstanding, 16200);
	assert.equal(sold.net_sales, 16200);
	assert.equal(sold.net_cogs, 9720);

	const paid = await collectPayment(books, seller, { idempotency_key: "pay-10000", sales_ticket: sold.name, amount: 10000 });
	assert.equal(paid.duplicate, false);
	assert.equal(paid.outstanding, 6200);
	const paidAgain = await collectPayment(books, seller, { idempotency_key: "pay-10000", sales_ticket: sold.name, amount: 10000 });
	assert.equal(paidAgain.duplicate, true);
	assert.equal(paidAgain.outstanding, 6200);

	const pending = await requestReturn(books, seller, { idempotency_key: "ret-1", sales_ticket: sold.name, qty: 1 });
	assert.equal(pending.status, "Pending Inspection");
	assert.equal(pending.shop, 6);
	assert.equal(pending.quarantine, 1);
	assert.equal(pending.outstanding, 6200);

	const restocked = await inspectReturn(books, seller, { idempotency_key: "ins-1", sales_return: pending.name, decision: "resellable" });
	assert.equal(restocked.duplicate, false);
	assert.equal(restocked.status, "Resellable");
	assert.equal(restocked.shop, 7);
	assert.equal(restocked.factory, 8);
	assert.equal(restocked.transit, 0);
	assert.equal(restocked.quarantine, 0);
	assert.equal(restocked.outstanding, 3500);
	assert.equal(restocked.net_sales, 13500);
	assert.equal(restocked.net_cogs, 8100);
	assert.equal(restocked.debtors, 3500);
	assert.equal(restocked.cash, 10000);

	const again = await inspectReturn(books, seller, { idempotency_key: "ins-1", sales_return: pending.name, decision: "resellable" });
	assert.equal(again.duplicate, true);
	assert.equal(again.shop, 7);
	assert.equal(again.outstanding, 3500);
	assert.equal(again.net_cogs, 8100);

	await assert.rejects(readInvoice(books, clerk, sold.sales_invoice), /cannot open/);
	await assert.rejects(downloadInvoice(books, clerk, sold.sales_invoice), /cannot export/);
	const opened = await readInvoice(books, seller, sold.sales_invoice);
	assert.equal(opened.sales_invoice, sold.sales_invoice);
});
