import assert from "node:assert/strict";
import test from "node:test";

import { createMemoryPos, posCheckout } from "./pos.js";

const cashier = { email: "cashier@sarathee.local", canSell: true, warehouses: ["Retail Shop"] };

test("a barcode sale gives change once, then only one till can take the last jean", async () => {
	const books = createMemoryPos();
	const sold = await posCheckout(books, cashier, {
		idempotency_key: "retail-1",
		barcode: "BCRETAIL1",
		qty: 1,
		tender: 3000,
		till: "1",
	});
	assert.equal(sold.duplicate, false);
	assert.equal(sold.due, 2700);
	assert.equal(sold.change, 300);
	assert.equal(sold.stock_issues, 1);
	assert.equal(sold.cash_postings, 1);
	assert.equal(sold.retail_on_hand, 1);
	assert.equal(sold.wholesale_on_hand, 7);
	const again = await posCheckout(books, cashier, {
		idempotency_key: "retail-1",
		barcode: "BCRETAIL1",
		qty: 1,
		tender: 3000,
		till: "1",
	});
	assert.equal(again.duplicate, true);
	assert.equal(again.retail_on_hand, 1);
	assert.equal(again.stock_issues, 1);
	assert.equal(again.cash_postings, 1);

	const raced = await Promise.allSettled([
		posCheckout(books, cashier, { idempotency_key: "till-a", barcode: "BCRETAIL1", qty: 1, tender: 2700, till: "1" }),
		posCheckout(books, cashier, { idempotency_key: "till-b", barcode: "BCRETAIL1", qty: 1, tender: 2700, till: "2" }),
	]);
	const posted = raced.filter((row) => row.status === "fulfilled");
	const refused = raced.filter((row) => row.status === "rejected");
	assert.equal(posted.length, 1);
	assert.equal(refused.length, 1);
	assert.match(refused[0].reason.message, /Not enough stock/);
	assert.equal(posted[0].value.retail_on_hand, 0);
	assert.equal(posted[0].value.wholesale_on_hand, 7);
	const winnerKey = posted[0].value.till === "1" ? "till-a" : "till-b";
	const replay = await posCheckout(books, cashier, {
		idempotency_key: winnerKey,
		barcode: "BCRETAIL1",
		qty: 1,
		tender: 2700,
		till: posted[0].value.till,
	});
	assert.equal(replay.duplicate, true);
	assert.equal(replay.retail_on_hand, 0);
	assert.equal(replay.wholesale_on_hand, 7);
	assert.equal(replay.stock_issues, 1);
	assert.equal(replay.cash_postings, 1);
});
