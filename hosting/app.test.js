import assert from "node:assert/strict";
import test from "node:test";

import { createApp } from "./app.js";
import { SCHEMA } from "./queue.js";

function listen(app) {
	return new Promise((resolve) => {
		const server = app.listen(0, "127.0.0.1", () => resolve(server));
	});
}

test("ping reports the database and cron queue, and drain requires the cron token", async () => {
	const query = async (sql) => {
		if (sql === SCHEMA || sql.startsWith("SELECT 1")) return [{ ok: 1 }];
		if (sql.includes("WHERE status IN")) return [];
		throw new Error(sql);
	};
	const app = createApp({ query, cronToken: "cron-test-token", textitKey: "" });
	const server = await listen(app);
	const port = server.address().port;
	try {
		const health = await fetch(`http://127.0.0.1:${port}/api/method/ping`);
		assert.equal(health.status, 200);
		assert.deepEqual(await health.json(), { message: "pong", database: "ok", queue: "cron", redis: false });
		const denied = await fetch(`http://127.0.0.1:${port}/internal/cron/drain`, { method: "POST" });
		assert.equal(denied.status, 401);
		const allowed = await fetch(`http://127.0.0.1:${port}/internal/cron/drain`, {
			method: "POST",
			headers: { "X-Cron-Token": "cron-test-token" },
		});
		assert.equal(allowed.status, 200);
		assert.deepEqual(await allowed.json(), { ok: true, results: [] });
	} finally {
		await new Promise((resolve) => server.close(resolve));
	}
});

test("ping is 503 when the database is down", async () => {
	const query = async () => {
		throw new Error("down");
	};
	const app = createApp({ query, cronToken: "cron-test-token" });
	const server = await listen(app);
	const port = server.address().port;
	try {
		const health = await fetch(`http://127.0.0.1:${port}/health`);
		assert.equal(health.status, 503);
		const body = await health.json();
		assert.equal(body.database, "down");
		assert.equal(body.redis, false);
	} finally {
		await new Promise((resolve) => server.close(resolve));
	}
});
