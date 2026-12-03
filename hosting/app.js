import { timingSafeEqual } from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";

import express from "express";

import { ReceiptError, verifyPassword, receiveRolls } from "./receipt.js";
import { drainJobs, ensureJobs } from "./queue.js";
import { createVariant, dispatchTransfer, lookupBarcode, receiveTransfer } from "./stock.js";
import { releaseProduction, traceFinishedBatch } from "./production.js";
import { collectPayment, downloadInvoice, inspectReturn, readInvoice, requestReturn, sellCredit } from "./sales.js";
import { approvePayroll, closeOvernightShift, downloadPayslip, payAbsorbedLabour, preparePayroll, previewApit, punch } from "./payroll.js";
import { ownerScreen } from "./owner.js";
import { posCheckout } from "./pos.js";
import { previewSms } from "./sms.js";

const publicDir = path.join(path.dirname(fileURLToPath(import.meta.url)), "public");
const SESSION = "sarathee_sid";

function tokensMatch(presented, expected) {
	if (!presented || !expected) return false;
	const left = Buffer.from(String(presented));
	const right = Buffer.from(String(expected));
	if (left.length !== right.length) return false;
	return timingSafeEqual(left, right);
}

function readCookie(req, name) {
	const header = req.get("cookie") || "";
	for (const part of header.split(";")) {
		const [key, ...rest] = part.trim().split("=");
		if (key === name) return decodeURIComponent(rest.join("="));
	}
	return "";
}

function sendSession(res, req, token) {
	const secure = req.secure || req.get("x-forwarded-proto") === "https";
	res.setHeader(
		"Set-Cookie",
		`${SESSION}=${token}; HttpOnly; Path=/; SameSite=Lax${secure ? "; Secure" : ""}`,
	);
}

export function createApp({ query, cronToken = "", textitKey = "", fetchImpl, store = null, stock = null, production = null, sales = null, payroll = null, owner = null, pos = null, sms = null }) {
	const app = express();
	app.disable("x-powered-by");
	app.set("trust proxy", 1);
	app.use(express.json({ limit: "32kb" }));
	app.use(express.urlencoded({ extended: false }));

	async function actor(req) {
		if (!store) return null;
		return store.userForSession(readCookie(req, SESSION));
	}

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

	app.post("/api/method/login", async (req, res) => {
		if (!store) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		const email = String(req.body.usr || req.body.email || "").trim().toLowerCase();
		const password = String(req.body.pwd || req.body.password || "");
		const user = await store.findUserByEmail(email);
		if (!user || !(await verifyPassword(password, user.passwordHash))) {
			res.status(401).json({ message: "Sign-in failed" });
			return;
		}
		sendSession(res, req, await store.createSession(email));
		res.json({ message: "Logged In", user: email });
	});

	app.post("/api/method/logout", (_req, res) => {
		res.setHeader("Set-Cookie", `${SESSION}=; HttpOnly; Path=/; Max-Age=0; SameSite=Lax`);
		res.json({ message: "Logged Out" });
	});

	app.get("/api/method/sarathee_erp.api.get_session_context", async (req, res) => {
		const user = await actor(req);
		res.json({
			message: user
				? {
						signed_in: true,
						user: user.email,
						full_name: user.fullName,
						can_receive: user.canReceive,
						warehouses: user.warehouses,
					}
				: { signed_in: false },
		});
	});

	app.post("/api/method/sarathee_erp.api.receive_rolls", async (req, res) => {
		if (!store) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		try {
			const result = await receiveRolls(store, await actor(req), req.body || {});
			res.json({ message: result });
		} catch (error) {
			const status = error.status || 500;
			res.status(status).json({ message: status === 500 ? "error" : error.message });
		}
	});

	async function stockCall(req, res, fn) {
		if (!stock) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		try {
			res.json({ message: await fn(await actor(req), req.body || {}) });
		} catch (error) {
			const status = error.status || 500;
			res.status(status).json({ message: status === 500 ? "error" : error.message });
		}
	}

	app.post("/api/method/sarathee_erp.api.create_style_variant", (req, res) =>
		stockCall(req, res, (user, body) => createVariant(stock, user, body)),
	);
	app.post("/api/method/sarathee_erp.api.lookup_barcode", (req, res) =>
		stockCall(req, res, (user, body) => lookupBarcode(stock, user, body.barcode)),
	);
	app.post("/api/method/sarathee_erp.api.dispatch_transfer", (req, res) =>
		stockCall(req, res, (user, body) => dispatchTransfer(stock, user, body)),
	);
	app.post("/api/method/sarathee_erp.api.receive_transfer", (req, res) =>
		stockCall(req, res, (user, body) => receiveTransfer(stock, user, body)),
	);
	app.post("/api/method/sarathee_erp.api.release_production", (req, res) => {
		if (!production) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		stockCall(req, res, (user, body) => releaseProduction(production, user, body));
	});
	function salesCall(req, res, fn) {
		if (!sales) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		return stockCall(req, res, fn);
	}

	app.post("/api/method/sarathee_erp.api.sell_credit", (req, res) =>
		salesCall(req, res, (user, body) => sellCredit(sales, user, body)),
	);
	app.post("/api/method/sarathee_erp.api.collect_payment", (req, res) =>
		salesCall(req, res, (user, body) => collectPayment(sales, user, body)),
	);
	app.post("/api/method/sarathee_erp.api.request_return", (req, res) =>
		salesCall(req, res, (user, body) => requestReturn(sales, user, body)),
	);
	app.post("/api/method/sarathee_erp.api.inspect_return", (req, res) =>
		salesCall(req, res, (user, body) => inspectReturn(sales, user, body)),
	);
	app.post("/api/method/sarathee_erp.api.read_invoice", (req, res) =>
		salesCall(req, res, (user, body) => readInvoice(sales, user, body.name)),
	);
	app.post("/api/method/sarathee_erp.api.download_invoice", (req, res) =>
		salesCall(req, res, (user, body) => downloadInvoice(sales, user, body.name)),
	);

	function payrollCall(req, res, fn) {
		if (!payroll) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		return stockCall(req, res, fn);
	}
	app.post("/api/method/sarathee_erp.api.punch", (req, res) => payrollCall(req, res, (user, body) => punch(payroll, user, body)));
	app.post("/api/method/sarathee_erp.api.close_overnight_shift", (req, res) => payrollCall(req, res, (user, body) => closeOvernightShift(payroll, user, body)));
	app.post("/api/method/sarathee_erp.api.prepare_payroll", (req, res) => payrollCall(req, res, (user, body) => preparePayroll(payroll, user, body)));
	app.post("/api/method/sarathee_erp.api.approve_payroll", (req, res) => payrollCall(req, res, (user, body) => approvePayroll(payroll, user, body)));
	app.post("/api/method/sarathee_erp.api.preview_apit", (req, res) => {
		if (!req.body) {
			res.status(401).json({ message: "Sign in to preview APIT." });
			return;
		}
		payrollCall(req, res, async (user) => {
			if (!user) throw new ReceiptError("Sign in to preview APIT.", 401);
			return previewApit(req.body.monthly_profits);
		});
	});
	app.post("/api/method/sarathee_erp.api.download_payslip", (req, res) => payrollCall(req, res, (user, body) => downloadPayslip(payroll, user, body.salary_slip)));
	app.post("/api/method/sarathee_erp.api.pay_absorbed_labour", (req, res) => payrollCall(req, res, (user, body) => payAbsorbedLabour(payroll, user, body)));
	app.post("/api/method/sarathee_erp.api.pos_checkout", (req, res) => {
		if (!pos) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		return stockCall(req, res, (user, body) => posCheckout(pos, user, body));
	});
	app.post("/api/method/sarathee_erp.api.preview_sms", async (req, res) => {
		if (!sms) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		try {
			res.json({ message: await previewSms(sms, await actor(req), req.body || {}) });
		} catch (error) {
			const status = error.status || 500;
			res.status(status).json({ message: status === 500 ? "error" : error.message });
		}
	});
	app.post("/api/method/sarathee_erp.api.owner_screen", (req, res) => {
		if (!owner) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		return stockCall(req, res, (user) => ownerScreen(owner, user));
	});

	app.post("/api/method/sarathee_erp.api.trace_finished_batch", (req, res) => {
		if (!production) {
			res.status(503).json({ message: "database unavailable" });
			return;
		}
		stockCall(req, res, (user, body) => traceFinishedBatch(production, user, body.batch_no || body.finished_batch));
	});

	app.post("/internal/cron/drain", async (req, res) => {
		if (!tokensMatch(req.get("x-cron-token"), cronToken)) {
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
