import assert from "node:assert/strict";
import test from "node:test";

import { INSERT_JOB, SCHEMA, SELECT_BY_KEY, SELECT_DUE, UPDATE_STATUS, drainJobs, enqueueJob } from "./queue.js";

function memory() {
	const rows = [];
	let nextId = 1;
	return async (sql, params = []) => {
		if (sql === SCHEMA || sql.startsWith("SELECT 1")) return [{ ok: 1 }];
		if (sql === SELECT_BY_KEY) {
			return rows
				.filter((row) => row.idempotency_key === params[0])
				.map((row) => ({ id: row.id, status: row.status }));
		}
		if (sql === INSERT_JOB) {
			if (rows.some((row) => row.idempotency_key === params[0])) {
				const error = new Error("duplicate");
				error.code = "ER_DUP_ENTRY";
				throw error;
			}
			rows.push({
				id: nextId,
				idempotency_key: params[0],
				kind: params[1],
				payload: params[2],
				status: "queued",
				attempts: 0,
			});
			nextId += 1;
			return [];
		}
		if (sql === SELECT_DUE) {
			return rows
				.filter((row) => row.status === "queued" || row.status === "ambiguous")
				.slice(0, params[0])
				.map((row) => ({ ...row }));
		}
		if (sql === UPDATE_STATUS) {
			const row = rows.find((item) => item.id === params[1]);
			row.status = params[0];
			row.attempts += 1;
			return [];
		}
		throw new Error(`unexpected sql: ${sql}`);
	};
}

test("a second enqueue with the same key does not add a row", async () => {
	const query = memory();
	const first = await enqueueJob(query, { idempotencyKey: "inv:1:confirm", kind: "sms", payload: { to: "94771234567", text: "ok" } });
	const second = await enqueueJob(query, { idempotencyKey: "inv:1:confirm", kind: "sms", payload: { to: "94771234567", text: "ok" } });
	assert.equal(first.duplicate, false);
	assert.equal(second.duplicate, true);
	assert.equal(second.id, first.id);
});

test("drain accepts one SMS and does not send an ambiguous row again", async () => {
	const query = memory();
	await enqueueJob(query, { idempotencyKey: "a", kind: "sms", payload: { to: "94770000000", text: "one" } });
	const sent = [];
	const fetchImpl = async (url, options) => {
		sent.push({ url, body: JSON.parse(options.body) });
		return { ok: true };
	};
	const first = await drainJobs(query, { textitKey: "test-key", fetchImpl });
	assert.equal(first[0].status, "accepted");
	assert.equal(first[0].sent, true);
	assert.equal(sent.length, 1);
	const again = await drainJobs(query, { textitKey: "test-key", fetchImpl });
	assert.deepEqual(again, []);
	assert.equal(sent.length, 1);
});

test("a provider timeout is stored as ambiguous and is not retried", async () => {
	const query = memory();
	await enqueueJob(query, { idempotencyKey: "b", kind: "sms", payload: { to: "94770000001", text: "two" } });
	const fetchImpl = async () => {
		const error = new Error("aborted");
		error.name = "AbortError";
		throw error;
	};
	const first = await drainJobs(query, { textitKey: "test-key", fetchImpl });
	assert.equal(first[0].status, "ambiguous");
	assert.equal(first[0].sent, false);
	const second = await drainJobs(query, { textitKey: "test-key", fetchImpl });
	assert.equal(second[0].status, "ambiguous");
	assert.equal(second[0].sent, false);
});

test("without a TextIt key the row stays queued and nothing is sent", async () => {
	const query = memory();
	await enqueueJob(query, { idempotencyKey: "c", kind: "sms", payload: { to: "94770000002", text: "three" } });
	let called = false;
	const results = await drainJobs(query, {
		textitKey: "",
		fetchImpl: async () => {
			called = true;
			return { ok: true };
		},
	});
	assert.equal(called, false);
	assert.equal(results[0].status, "queued");
	assert.equal(results[0].sent, false);
});
