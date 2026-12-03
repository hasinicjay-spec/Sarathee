import assert from "node:assert/strict";
import test from "node:test";

import { createMemoryProduction, releaseProduction, traceFinishedBatch } from "./production.js";
import { createMemoryStock, dispatchTransfer, receiveTransfer } from "./stock.js";

const supervisor = { email: "supervisor@sarathee.local", canManufacture: true, canReceive: true, warehouses: ["Garment Factory"] };
const factory = { email: "factory@sarathee.local", canManufacture: false, canReceive: true, warehouses: ["Garment Factory"] };
const wholesale = { email: "wholesale@sarathee.local", canManufacture: false, canReceive: true, warehouses: ["Wholesale Shop 1"] };

async function fabric() {
	const books = createMemoryProduction();
	await books.addRoll("ROLL-60-MAKE", "Garment Factory", 60, 39600);
	await books.addRoll("ROLL-40-MAKE", "Garment Factory", 40, 26400);
	return books;
}

const rolls = [
	{ roll_id: "ROLL-60-MAKE", qty: 30 },
	{ roll_id: "ROLL-40-MAKE", qty: 10 },
];

test("20 jeans cost LKR 1,620 and leave 30 yards on each roll", async () => {
	const books = await fabric();
	await assert.rejects(
		releaseProduction(books, factory, { idempotency_key: "denied", warehouse: "Garment Factory", qty: 20, rolls }),
		/not allowed/,
	);
	const made = await releaseProduction(books, supervisor, {
		idempotency_key: "make-20",
		warehouse: "Garment Factory",
		qty: 20,
		rolls,
	});
	assert.equal(made.duplicate, false);
	assert.equal(made.material_cost, 26400);
	assert.equal(made.conversion_cost, 6000);
	assert.equal(made.finished_value, 32400);
	assert.equal(made.unit_cost, 1620);
	assert.equal(made.finished_on_hand, 20);
	assert.equal(made.finished_value_on_hand, 32400);
	assert.equal(made.wip_qty, 0);
	assert.equal(made.rolls[0].remaining, 30);
	assert.equal(made.rolls[1].remaining, 30);
	assert.equal(made.rolls[0].on_hand, 30);
	assert.equal(made.rolls[1].on_hand, 30);
	const traced = await traceFinishedBatch(books, supervisor, made.finished_batch);
	assert.equal(traced.work_order, made.work_order);
	assert.deepEqual(traced.rolls, ["ROLL-60-MAKE", "ROLL-40-MAKE"]);
	const again = await releaseProduction(books, supervisor, {
		idempotency_key: "make-20",
		warehouse: "Garment Factory",
		qty: 20,
		rolls,
	});
	assert.equal(again.duplicate, true);
	assert.equal(again.work_order, made.work_order);
	assert.equal(again.finished_on_hand, 20);
	assert.equal(again.rolls[0].remaining, 30);
});

test("12 jeans move to the shop in two receipts and a repeat does not post", async () => {
	const stock = createMemoryStock();
	await stock.addRoll("FG-WO-1", "Garment Factory", 20, 32400);
	const dispatched = await dispatchTransfer(stock, factory, {
		idempotency_key: "jeans-12",
		source: "Garment Factory",
		destination: "Wholesale Shop 1",
		lines: [{ item_code: "JEANS", batch_no: "FG-WO-1", qty: 12, uom: "Nos" }],
	});
	assert.equal(dispatched.in_transit, 12);
	assert.equal(dispatched.source_on_hand, 8);
	const first = await receiveTransfer(stock, wholesale, {
		transfer: dispatched.name,
		idempotency_key: "jeans-10",
		qty: 10,
		difference_reason: "First shop receipt",
	});
	assert.equal(first.in_transit, 2);
	assert.equal(first.destination_on_hand, 10);
	const rest = await receiveTransfer(stock, wholesale, {
		transfer: dispatched.name,
		idempotency_key: "jeans-2",
		qty: 2,
	});
	assert.equal(rest.in_transit, 0);
	assert.equal(rest.source_on_hand, 8);
	assert.equal(rest.destination_on_hand, 12);
	const again = await receiveTransfer(stock, wholesale, {
		transfer: dispatched.name,
		idempotency_key: "jeans-2",
		qty: 2,
	});
	assert.equal(again.duplicate, true);
	assert.equal(again.movement_rows, rest.movement_rows);
	assert.equal(again.in_transit, 0);
	assert.equal(again.source_on_hand, 8);
	assert.equal(again.destination_on_hand, 12);
	const factoryValue = (await stock.onHand("FG-WO-1", "Garment Factory")).value;
	const shopValue = (await stock.onHand("FG-WO-1", "Wholesale Shop 1")).value;
	assert.equal(factoryValue + shopValue, 32400);
});
