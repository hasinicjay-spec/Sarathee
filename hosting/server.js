import mysql from "mysql2/promise";

import { createApp } from "./app.js";
import { SEED_USERS } from "./receipt.js";
import { createMysqlStore, seedUsers } from "./receipt-store.js";
import { ensureJobs } from "./queue.js";
import { createMysqlStock } from "./stock.js";
import { createMysqlProduction } from "./production.js";
import { createMysqlSales } from "./sales.js";
import { createMysqlPayroll } from "./payroll.js";
import { createMysqlOwner } from "./owner.js";
import { createMysqlPos } from "./pos.js";
import { createMysqlSms } from "./sms.js";

const port = Number(process.env.PORT || 3000);
const pool = mysql.createPool({
	host: process.env.DB_HOST || "127.0.0.1",
	port: Number(process.env.DB_PORT || 3306),
	user: process.env.DB_USER,
	password: process.env.DB_PASSWORD,
	database: process.env.DB_NAME,
	waitForConnections: true,
	connectionLimit: 2,
	charset: "utf8mb4",
	enableKeepAlive: true,
});

async function query(sql, params = []) {
	const [rows] = await pool.query(sql, params);
	return rows;
}

const store = createMysqlStore(pool);
const stock = createMysqlStock(pool);
const production = createMysqlProduction(pool);
const sales = createMysqlSales(pool);
const payroll = createMysqlPayroll(pool);
const owner = createMysqlOwner(pool);
const pos = createMysqlPos(pool);
const sms = createMysqlSms(pool);
const app = createApp({
	query,
	store,
	stock,
	production,
	sales,
	payroll,
	owner,
	pos,
	sms,
	cronToken: process.env.CRON_TOKEN || "",
	textitKey: process.env.TEXTIT_API_KEY || "",
});

app.listen(port, "0.0.0.0", () => {
	Promise.all([
		ensureJobs(query),
		store.ensure().then(() => seedUsers(store, SEED_USERS)),
		stock.ensure(),
		production.ensure(),
		sales.ensure(),
		payroll.ensure(),
		owner.ensure(),
		pos.ensure(),
		sms.ensure(),
	]).catch((error) => {
		console.error(JSON.stringify({ event: "schema", code: error && error.code ? error.code : "unavailable" }));
	});
});
