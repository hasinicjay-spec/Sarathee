import assert from "node:assert/strict";
import test from "node:test";

import { createApp } from "./app.js";
import { DEV_PASSWORD, SEED_USERS } from "./receipt.js";
import { createMemoryStore, seedUsers } from "./receipt-store.js";
import { createMemoryStock, createVariant, dispatchTransfer, lookupBarcode, receiveTransfer } from "./stock.js";

const batch = "ROLL-20-FACTORY";
const line = { item_code: "DENIM-FABRIC", batch_no: batch, qty: 20, uom: "Yard" };

async function world() {
	const stock = createMemoryStock();
	await stock.addRoll(batch, "Garment Factory", 20, 12000);
	await stock.addRoll("ROLL-60-LIVE", "Retail Shop", 60, 39600);
	await stock.addRoll("ROLL-40-LIVE", "Retail Shop", 40, 26400);
	const users = Object.fromEntries(
		await Promise.all(SEED_USERS.map(async (user) => [user.email, await (async () => user)()])),
	);
	const actors = {
		factory: { email: "factory@sarathee.local", canReceive: true, warehouses: ["Garment Factory"] },
		wholesale: { email: "wholesale@sarathee.local", canReceive: true, warehouses: ["Wholesale Shop 1"] },
		retail: { email: "clerk@sarathee.local", canReceive: true, warehouses: ["Retail Shop"] },
		outsider: { email: "outsider@sarathee.local", canReceive: false, warehouses: [] },
	};
	return { stock, actors, users };
}

test("a variant sku and barcode are unique and lookup returns the variant", async () => {
	const { stock, actors } = await world();
	const created = await createVariant(stock, actors.factory, {
		sku: "SKU-1",
		barcode: "BC1",
		size: "M",
		colour: "Indigo",
		wash: "Rinse",
		fit: "Slim",
		length: "Regular",
	});
	assert.equal(created.sku, "SKU-1");
	assert.equal(created.barcode, "BC1");
	const found = await lookupBarcode(stock, actors.retail, "BC1");
	assert.equal(found.item_code, "SKU-1");
	assert.equal(found.attributes.Colour, "Indigo");
	await assert.rejects(createVariant(stock, actors.factory, { sku: "SKU-1", barcode: "BCX", size: "M", colour: "Indigo", wash: "Rinse", fit: "Slim", length: "Regular" }), /SKU SKU-1 already exists/);
	await assert.rejects(createVariant(stock, actors.factory, { sku: "SKU-2", barcode: "BC1", size: "L", colour: "Black", wash: "Raw", fit: "Regular", length: "Long" }), /Barcode BC1 already exists/);
	await assert.rejects(lookupBarcode(stock, actors.outsider, "BC1"), /not allowed/);
});

test("20 yards leave the factory, arrive in two receipts, and do not post twice", async () => {
	const { stock, actors } = await world();
	await assert.rejects(
		dispatchTransfer(stock, actors.factory, {
			idempotency_key: "over",
			source: "Garment Factory",
			destination: "Wholesale Shop 1",
			lines: [{ ...line, qty: 21 }],
		}),
		/Not enough/,
	);
	const dispatched = await dispatchTransfer(stock, actors.factory, {
		idempotency_key: "move-20",
		source: "Garment Factory",
		destination: "Wholesale Shop 1",
		lines: [line],
	});
	assert.equal(dispatched.duplicate, false);
	assert.equal(dispatched.in_transit, 20);
	assert.equal(dispatched.source_on_hand, 0);
	assert.equal(dispatched.destination_on_hand, 0);

	await assert.rejects(
		receiveTransfer(stock, actors.retail, { transfer: dispatched.name, idempotency_key: "deny", qty: 15, difference_reason: "Partial receipt" }),
		/not assigned/,
	);
	assert.equal((await stock.onHand(batch, "Goods In Transit")).qty, 20);

	const partial = await receiveTransfer(stock, actors.wholesale, {
		transfer: 1,
		idempotency_key: "part-15",
		qty: 15,
		difference_reason: "Partial receipt",
	});
	assert.equal(partial.in_transit, 5);
	assert.equal(partial.destination_on_hand, 15);
	assert.equal(partial.status, "Partially Received");

	const rest = await receiveTransfer(stock, actors.wholesale, { transfer: 1, idempotency_key: "rest-5", qty: 5 });
	assert.equal(rest.in_transit, 0);
	assert.equal(rest.destination_on_hand, 20);
	assert.equal(rest.source_on_hand, 0);
	assert.equal(rest.status, "Received");
	const again = await receiveTransfer(stock, actors.wholesale, { transfer: 1, idempotency_key: "rest-5", qty: 5 });
	assert.equal(again.duplicate, true);
	assert.equal(again.dispatch_stock_entry, rest.dispatch_stock_entry);
	assert.equal(again.movement_rows, rest.movement_rows);
	assert.equal(again.in_transit, 0);
	assert.equal(again.destination_on_hand, 20);
	assert.equal((await stock.onHand("ROLL-60-LIVE", "Retail Shop")).qty, 60);
	assert.equal((await stock.onHand("ROLL-40-LIVE", "Retail Shop")).qty, 40);
	assert.equal((await stock.onHand("ROLL-60-LIVE", "Retail Shop")).value, 39600);
	assert.equal((await stock.onHand("ROLL-40-LIVE", "Retail Shop")).value, 26400);
});

test("the HTTP desk looks up a barcode and refuses a retail receipt of the wholesale transfer", async () => {
	const store = createMemoryStore();
	await seedUsers(store, SEED_USERS);
	const stock = createMemoryStock();
	await stock.addRoll(batch, "Garment Factory", 20, 12000);
	const app = createApp({ query: async () => [{ ok: 1 }], store, stock, cronToken: "unused" });
	const server = await new Promise((resolve) => {
		const listening = app.listen(0, "127.0.0.1", () => resolve(listening));
	});
	const base = `http://127.0.0.1:${server.address().port}`;
	async function login(email) {
		const response = await fetch(`${base}/api/method/login`, {
			method: "POST",
			headers: { "Content-Type": "application/x-www-form-urlencoded" },
			body: new URLSearchParams({ usr: email, pwd: DEV_PASSWORD }),
		});
		return response.headers.get("set-cookie").split(";")[0];
	}
	async function post(cookie, method, body) {
		const response = await fetch(`${base}/api/method/${method}`, {
			method: "POST",
			headers: { "Content-Type": "application/json", Cookie: cookie },
			body: JSON.stringify(body),
		});
		return { status: response.status, body: await response.json() };
	}
	try {
		const factory = await login("factory@sarathee.local");
		const created = await post(factory, "sarathee_erp.api.create_style_variant", {
			sku: "SKU-HTTP",
			barcode: "BCHTTP",
			size: "M",
			colour: "Indigo",
			wash: "Rinse",
			fit: "Slim",
			length: "Regular",
		});
		assert.equal(created.status, 200);
		const found = await post(factory, "sarathee_erp.api.lookup_barcode", { barcode: "BCHTTP" });
		assert.equal(found.body.message.item_code, "SKU-HTTP");
		const dispatched = await post(factory, "sarathee_erp.api.dispatch_transfer", {
			idempotency_key: "http-move",
			source: "Garment Factory",
			destination: "Wholesale Shop 1",
			lines: [line],
		});
		assert.equal(dispatched.body.message.in_transit, 20);
		const retail = await login("clerk@sarathee.local");
		const denied = await post(retail, "sarathee_erp.api.receive_transfer", {
			transfer: 1,
			idempotency_key: "http-deny",
			qty: 15,
			difference_reason: "Partial receipt",
		});
		assert.equal(denied.status, 403);
		assert.match(denied.body.message, /not assigned/);
		assert.equal((await stock.onHand(batch, "Goods In Transit")).qty, 20);
	} finally {
		await new Promise((resolve) => server.close(resolve));
	}
});
