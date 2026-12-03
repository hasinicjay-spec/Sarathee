import assert from "node:assert/strict";
import test from "node:test";

import { createApp } from "./app.js";
import { ACCOUNTS, DEV_PASSWORD, SEED_USERS, receiveRolls } from "./receipt.js";
import { createMemoryStore, seedUsers } from "./receipt-store.js";

const payload = {
	idempotency_key: "phase1-node",
	supplier: "Sample Denim Mill",
	warehouse: "Retail Shop",
	rolls: [
		{ roll_id: "ROLL-60", length_yards: 60 },
		{ roll_id: "ROLL-40", length_yards: 40 },
	],
	rate_per_yard_usd: 2,
	exchange_rate: 300,
	freight_lkr: 6000,
	company: "Sarathee Denim",
};

async function clerkStore() {
	const store = createMemoryStore();
	await seedUsers(store, SEED_USERS);
	return {
		store,
		clerk: await store.findUserByEmail("clerk@sarathee.local"),
		outsider: await store.findUserByEmail("outsider@sarathee.local"),
	};
}

test("an assigned clerk posts 100 yards once at LKR 660 per yard", async () => {
	const { store, clerk } = await clerkStore();
	const first = await receiveRolls(store, clerk, payload);
	assert.equal(first.duplicate, false);
	assert.equal(first.material_value_lkr, 60000);
	assert.equal(first.freight_lkr, 6000);
	assert.equal(first.total_yards, 100);
	assert.equal(first.rolls[0].cost, 39600);
	assert.equal(first.rolls[1].cost, 26400);
	assert.equal(first.rolls[0].cost_per_yard, 660);
	assert.equal(first.rolls[1].cost_per_yard, 660);
	assert.deepEqual(first.stock, { qty: 100, value_lkr: 66000 });
	assert.equal(first.accounts[ACCOUNTS.stock].debit, 66000);
	assert.equal(first.accounts[ACCOUNTS.received].credit, 60000);
	assert.equal(first.accounts[ACCOUNTS.freight].credit, 6000);
	const debit = Object.values(first.accounts).reduce((sum, row) => sum + row.debit, 0);
	const credit = Object.values(first.accounts).reduce((sum, row) => sum + row.credit, 0);
	assert.equal(debit, credit);
	assert.equal(first.stock_rows, 2);
	assert.equal(first.gl_rows, 4);

	const second = await receiveRolls(store, clerk, payload);
	assert.equal(second.duplicate, true);
	assert.equal(second.fabric_receipt, first.fabric_receipt);
	assert.equal(second.purchase_receipt, first.purchase_receipt);
	assert.equal(second.landed_cost_voucher, first.landed_cost_voucher);
	assert.equal(second.stock_rows, 2);
	assert.equal(second.gl_rows, 4);
	assert.deepEqual(second.stock, { qty: 100, value_lkr: 66000 });
});

test("an outsider and a guest are denied and post nothing", async () => {
	const { store, outsider } = await clerkStore();
	await assert.rejects(receiveRolls(store, outsider, { ...payload, idempotency_key: "denied" }), /not allowed/);
	await assert.rejects(receiveRolls(store, null, { ...payload, idempotency_key: "guest" }), /Sign in/);
	assert.equal(await store.findReceiptByKey("denied"), null);
	assert.equal(await store.findReceiptByKey("guest"), null);
});

test("a clerk cannot receive into an unassigned warehouse", async () => {
	const { store, clerk } = await clerkStore();
	await assert.rejects(
		receiveRolls(store, clerk, { ...payload, idempotency_key: "other", warehouse: "Wholesale Shop 1" }),
		/not assigned/,
	);
	assert.equal(await store.findReceiptByKey("other"), null);
});

test("the HTTP desk signs in, posts once, and refuses the outsider", async () => {
	const store = createMemoryStore();
	await seedUsers(store, SEED_USERS);
	const app = createApp({
		query: async () => [{ ok: 1 }],
		store,
		cronToken: "unused",
	});
	const server = await new Promise((resolve) => {
		const listening = app.listen(0, "127.0.0.1", () => resolve(listening));
	});
	const port = server.address().port;
	const base = `http://127.0.0.1:${port}`;
	try {
		const outsider = await fetch(`${base}/api/method/login`, {
			method: "POST",
			headers: { "Content-Type": "application/x-www-form-urlencoded" },
			body: new URLSearchParams({ usr: "outsider@sarathee.local", pwd: DEV_PASSWORD }),
		});
		const outsiderCookie = outsider.headers.get("set-cookie").split(";")[0];
		const denied = await fetch(`${base}/api/method/sarathee_erp.api.receive_rolls`, {
			method: "POST",
			headers: { "Content-Type": "application/json", Cookie: outsiderCookie },
			body: JSON.stringify({ ...payload, idempotency_key: "http-denied" }),
		});
		assert.equal(denied.status, 403);
		assert.match((await denied.json()).message, /not allowed/);

		const clerk = await fetch(`${base}/api/method/login`, {
			method: "POST",
			headers: { "Content-Type": "application/x-www-form-urlencoded" },
			body: new URLSearchParams({ usr: "clerk@sarathee.local", pwd: DEV_PASSWORD }),
		});
		assert.equal(clerk.status, 200);
		const clerkCookie = clerk.headers.get("set-cookie").split(";")[0];
		const posted = await fetch(`${base}/api/method/sarathee_erp.api.receive_rolls`, {
			method: "POST",
			headers: { "Content-Type": "application/json", Cookie: clerkCookie },
			body: JSON.stringify(payload),
		});
		assert.equal(posted.status, 200);
		const body = await posted.json();
		assert.equal(body.message.duplicate, false);
		assert.equal(body.message.stock.value_lkr, 66000);
		const again = await fetch(`${base}/api/method/sarathee_erp.api.receive_rolls`, {
			method: "POST",
			headers: { "Content-Type": "application/json", Cookie: clerkCookie },
			body: JSON.stringify(payload),
		});
		const second = await again.json();
		assert.equal(second.message.duplicate, true);
		assert.equal(second.message.stock_rows, 2);
		assert.equal(second.message.gl_rows, 4);
	} finally {
		await new Promise((resolve) => server.close(resolve));
	}
});
