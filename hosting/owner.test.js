import assert from "node:assert/strict";
import test from "node:test";

import { createMemoryOwner, ownerScreen } from "./owner.js";

const director = { email: "director@sarathee.local" };
const clerk = { email: "clerk@sarathee.local" };

function books() {
	return createMemoryOwner({
		directors: ["director@sarathee.local"],
		sales: [{ warehouse: "Wholesale Shop 1", qty: 5, amount: 13500, item_code: "JEANS" }],
		cash: 10000,
		cashGl: 10000,
		owing: [{ customer: "Wholesale Buyer", invoice: "SINV-1", outstanding: 3500 }],
		reorder: [
			{ item_code: "SKU-LIVE-1", warehouse: "Wholesale Shop 1", on_hand: 0, reorder_level: 0 },
			{ item_code: "JEANS", warehouse: "Wholesale Shop 1", on_hand: 7, reorder_level: 10 },
		],
		orders: [
			{ work_order: "WO-1", finished_batch: "FG-WO-1" },
			{ work_order: "WO-OPEN", qty: 4, finished_batch: "" },
		],
	});
}

test("a director sees the five posted answers and a retail clerk is refused", async () => {
	const screen = await ownerScreen(books(), director);
	assert.deepEqual(screen.what_the_shop_sold, [{ warehouse: "Wholesale Shop 1", qty: 5, amount: 13500, item_code: "JEANS" }]);
	assert.equal(screen.cash_matches, true);
	assert.equal(screen.cash_amount, 10000);
	assert.deepEqual(screen.who_owes, [{ customer: "Wholesale Buyer", invoice: "SINV-1", outstanding: 3500 }]);
	assert.deepEqual(screen.below_reorder, [{ item_code: "JEANS", warehouse: "Wholesale Shop 1", on_hand: 7, reorder_level: 10 }]);
	assert.deepEqual(screen.open_work_orders, [{ work_order: "WO-OPEN", qty: 4, finished_batch: "" }]);
	await assert.rejects(ownerScreen(books(), clerk), /Only an owner/);
	await assert.rejects(ownerScreen(books(), null), /Sign in/);
});
