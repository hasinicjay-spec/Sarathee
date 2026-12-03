import { timingSafeEqual } from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";

import express from "express";

import { drainJobs, ensureJobs } from "./queue.js";

const publicDir = path.join(path.dirname(fileURLToPath(import.meta.url)), "public");

function authorized(presented, expected) {
	if (!presented || !expected) return false;
	const left = Buffer.from(String(presented));
	const right = Buffer.from(String(expected));
	if (left.length !== right.length) return false;
	return timingSafeEqual(left, right);
}

export function createApp({ query, cronToken = "", textitKey = "", fetchImpl }) {
	const app = express();
	app.disable("x-powered-by");
	app.use(express.json({ limit: "32kb" }));

	async function ping(_req, res) {
		try {
			await ensureJobs(query);
			await query("SELECT 1 AS ok");
			res.json({ message: "pong", database: "ok", queue: "cron", redis: false });
		} catch {
			res.status(503).json({ message: "database unavailable", database: "down", queue: "cron", redis: false });
		}
	}

	app.get("/api/method/ping", ping);
	app.get("/health", ping);

	app.post("/internal/cron/drain", async (req, res) => {
		if (!authorized(req.get("x-cron-token"), cronToken)) {
			res.status(401).json({ ok: false });
			return;
		}
		try {
			await ensureJobs(query);
			const results = await drainJobs(query, { textitKey, fetchImpl });
			res.json({ ok: true, results });
		} catch {
			res.status(503).json({ ok: false });
		}
	});

	app.use(express.static(publicDir));
	app.use((_req, res) => {
		res.status(404).json({ message: "not found" });
	});
	return app;
}
