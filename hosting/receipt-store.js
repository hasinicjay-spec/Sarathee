import { randomBytes } from "node:crypto";

import { ACCOUNTS, hashPassword } from "./receipt.js";

export const RECEIPT_SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_user (
  email VARCHAR(191) NOT NULL,
  full_name VARCHAR(191) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  can_receive TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_user_warehouse (
  email VARCHAR(191) NOT NULL,
  warehouse VARCHAR(191) NOT NULL,
  PRIMARY KEY (email, warehouse)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_user_role (
  email VARCHAR(191) NOT NULL,
  can_manufacture TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_session (
  token CHAR(64) NOT NULL,
  email VARCHAR(191) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (token)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_receipt (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  supplier VARCHAR(191) NOT NULL,
  warehouse VARCHAR(191) NOT NULL,
  company VARCHAR(191) NOT NULL,
  rate_per_yard_usd DECIMAL(18,2) NOT NULL,
  exchange_rate DECIMAL(18,2) NOT NULL,
  freight_lkr DECIMAL(18,2) NOT NULL,
  total_yards DECIMAL(18,3) NOT NULL,
  material_value_lkr DECIMAL(18,2) NOT NULL,
  actor VARCHAR(191) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_receipt_key (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_roll (
  roll_id VARCHAR(191) NOT NULL,
  receipt_id BIGINT UNSIGNED NOT NULL,
  length_yards DECIMAL(18,3) NOT NULL,
  remaining_yards DECIMAL(18,3) NOT NULL,
  cost_lkr DECIMAL(18,2) NOT NULL,
  cost_per_yard DECIMAL(18,2) NOT NULL,
  uom VARCHAR(32) NOT NULL,
  PRIMARY KEY (roll_id),
  KEY idx_sarathee_roll_receipt (receipt_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_stock_ledger (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  receipt_id BIGINT UNSIGNED NOT NULL,
  voucher_no VARCHAR(191) NOT NULL,
  roll_id VARCHAR(191) NOT NULL,
  warehouse VARCHAR(191) NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  value_lkr DECIMAL(18,2) NOT NULL,
  is_cancelled TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_sarathee_stock_receipt (receipt_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_gl_entry (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  receipt_id BIGINT UNSIGNED NOT NULL,
  voucher_no VARCHAR(191) NOT NULL,
  account VARCHAR(191) NOT NULL,
  debit DECIMAL(18,2) NOT NULL DEFAULT 0,
  credit DECIMAL(18,2) NOT NULL DEFAULT 0,
  is_cancelled TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_sarathee_gl_receipt (receipt_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
`;

function num(value) {
	return Math.round(Number(value) * 100) / 100;
}

function names(id) {
	return {
		fabric_receipt: `FR-${id}`,
		purchase_receipt: `PR-${id}`,
		landed_cost_voucher: `LCV-${id}`,
	};
}

function mapReceipt(row, rolls) {
	if (!row) return null;
	const named = names(row.id);
	return {
		id: Number(row.id),
		idempotency_key: row.idempotency_key,
		supplier: row.supplier,
		warehouse: row.warehouse,
		company: row.company,
		rate_per_yard_usd: num(row.rate_per_yard_usd),
		exchange_rate: num(row.exchange_rate),
		freight_lkr: num(row.freight_lkr),
		material_value_lkr: num(row.material_value_lkr),
		total_yards: num(row.total_yards),
		actor: row.actor,
		...named,
		rolls: rolls.map((roll) => ({
			roll_id: roll.roll_id,
			length_yards: num(roll.length_yards),
			remaining_length: num(roll.remaining_yards),
			cost: num(roll.cost_lkr),
			cost_per_yard: num(roll.cost_per_yard),
			uom: roll.uom,
		})),
	};
}

async function balancesFrom(query, receiptId) {
	const stockRows = await query(
		"SELECT qty, value_lkr FROM sarathee_stock_ledger WHERE receipt_id = ? AND is_cancelled = 0",
		[receiptId],
	);
	const glRows = await query(
		"SELECT account, debit, credit FROM sarathee_gl_entry WHERE receipt_id = ? AND is_cancelled = 0",
		[receiptId],
	);
	const accounts = {};
	for (const row of glRows) {
		const current = accounts[row.account] || { debit: 0, credit: 0 };
		current.debit = num(current.debit + Number(row.debit));
		current.credit = num(current.credit + Number(row.credit));
		accounts[row.account] = current;
	}
	return {
		stock: {
			qty: num(stockRows.reduce((sum, row) => sum + Number(row.qty), 0)),
			value_lkr: num(stockRows.reduce((sum, row) => sum + Number(row.value_lkr), 0)),
		},
		accounts,
		stock_rows: stockRows.length,
		gl_rows: glRows.length,
	};
}

function txApi(query) {
	return {
		async findReceiptByKey(key) {
			const rows = await query("SELECT * FROM sarathee_receipt WHERE idempotency_key = ? FOR UPDATE", [key]);
			if (!rows.length) return null;
			const rolls = await query("SELECT * FROM sarathee_roll WHERE receipt_id = ?", [rows[0].id]);
			return mapReceipt(rows[0], rolls);
		},
		async rollExists(rollId) {
			const rows = await query("SELECT roll_id FROM sarathee_roll WHERE roll_id = ?", [rollId]);
			return rows.length > 0;
		},
		async insertReceipt(input) {
			const inserted = await query(
				`INSERT INTO sarathee_receipt
				 (idempotency_key, supplier, warehouse, company, rate_per_yard_usd, exchange_rate, freight_lkr, total_yards, material_value_lkr, actor)
				 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
				[
					input.idempotencyKey,
					input.supplier,
					input.warehouse,
					input.company,
					input.rate,
					input.exchange,
					input.freight,
					input.totalYards,
					input.material,
					input.actor,
				],
			);
			const id = Number(inserted.insertId);
			const named = names(id);
			for (const roll of input.rolls) {
				await query(
					`INSERT INTO sarathee_roll (roll_id, receipt_id, length_yards, remaining_yards, cost_lkr, cost_per_yard, uom)
					 VALUES (?, ?, ?, ?, ?, ?, ?)`,
					[roll.roll_id, id, roll.length_yards, roll.remaining_length, roll.cost, roll.cost_per_yard, roll.uom],
				);
				await query(
					`INSERT INTO sarathee_stock_ledger (receipt_id, voucher_no, roll_id, warehouse, qty, value_lkr)
					 VALUES (?, ?, ?, ?, ?, ?)`,
					[id, named.purchase_receipt, roll.roll_id, input.warehouse, roll.length_yards, roll.cost],
				);
			}
			const material = input.material;
			const freight = input.freight;
			await query(
				`INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES (?, ?, ?, ?, ?)`,
				[id, named.purchase_receipt, ACCOUNTS.stock, material, 0],
			);
			await query(
				`INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES (?, ?, ?, ?, ?)`,
				[id, named.purchase_receipt, ACCOUNTS.received, 0, material],
			);
			if (freight) {
				await query(
					`INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES (?, ?, ?, ?, ?)`,
					[id, named.landed_cost_voucher, ACCOUNTS.stock, freight, 0],
				);
				await query(
					`INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES (?, ?, ?, ?, ?)`,
					[id, named.landed_cost_voucher, ACCOUNTS.freight, 0, freight],
				);
			}
			const rolls = await query("SELECT * FROM sarathee_roll WHERE receipt_id = ?", [id]);
			const header = await query("SELECT * FROM sarathee_receipt WHERE id = ?", [id]);
			return mapReceipt(header[0], rolls);
		},
		balances(receiptId) {
			return balancesFrom(query, receiptId);
		},
	};
}

export function createMysqlStore(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}

	return {
		async ensure() {
			const statements = RECEIPT_SCHEMA.split(";").map((statement) => statement.trim()).filter(Boolean);
			for (const statement of statements) await query(statement);
			try {
				await query("ALTER TABLE sarathee_user_role ADD COLUMN can_sell TINYINT NOT NULL DEFAULT 0");
			} catch (error) {
				if (!error || error.code !== "ER_DUP_FIELDNAME") throw error;
			}
		},
		async findUserByEmail(email) {
			const rows = await query("SELECT email, full_name, password_hash, can_receive FROM sarathee_user WHERE email = ?", [
				email,
			]);
			if (!rows.length) return null;
			const warehouses = await query("SELECT warehouse FROM sarathee_user_warehouse WHERE email = ?", [email]);
			const roles = await query("SELECT can_manufacture, can_sell FROM sarathee_user_role WHERE email = ?", [email]);
			return {
				email: rows[0].email,
				fullName: rows[0].full_name,
				passwordHash: rows[0].password_hash,
				canReceive: Boolean(rows[0].can_receive),
				canManufacture: Boolean(roles[0] && roles[0].can_manufacture),
				canSell: Boolean(roles[0] && roles[0].can_sell),
				warehouses: warehouses.map((row) => row.warehouse),
			};
		},
		async upsertUser(user) {
			const existing = await query("SELECT email FROM sarathee_user WHERE email = ?", [user.email]);
			if (!existing.length) {
				const passwordHash = await hashPassword(user.password);
				await query(
					"INSERT INTO sarathee_user (email, full_name, password_hash, can_receive) VALUES (?, ?, ?, ?)",
					[user.email, user.fullName, passwordHash, user.canReceive ? 1 : 0],
				);
			}
			for (const warehouse of user.warehouses) {
				await query("INSERT IGNORE INTO sarathee_user_warehouse (email, warehouse) VALUES (?, ?)", [
					user.email,
					warehouse,
				]);
			}
			const role = await query("SELECT email FROM sarathee_user_role WHERE email = ?", [user.email]);
			if (!role.length) {
				await query("INSERT INTO sarathee_user_role (email, can_manufacture, can_sell) VALUES (?, ?, ?)", [
					user.email,
					user.canManufacture ? 1 : 0,
					user.canSell ? 1 : 0,
				]);
			}
		},
		async createSession(email) {
			const token = randomBytes(32).toString("hex");
			await query("INSERT INTO sarathee_session (token, email) VALUES (?, ?)", [token, email]);
			return token;
		},
		async userForSession(token) {
			if (!token) return null;
			const rows = await query("SELECT email FROM sarathee_session WHERE token = ?", [token]);
			if (!rows.length) return null;
			return this.findUserByEmail(rows[0].email);
		},
		async findReceiptByKey(key) {
			const rows = await query("SELECT * FROM sarathee_receipt WHERE idempotency_key = ?", [key]);
			if (!rows.length) return null;
			const rolls = await query("SELECT * FROM sarathee_roll WHERE receipt_id = ?", [rows[0].id]);
			return mapReceipt(rows[0], rolls);
		},
		async balances(receiptId) {
			return balancesFrom(query, receiptId);
		},
		async transaction(fn) {
			const connection = await pool.getConnection();
			try {
				await connection.beginTransaction();
				const txQuery = async (sql, params = []) => {
					const [rows] = await connection.query(sql, params);
					return rows;
				};
				const result = await fn(txApi(txQuery));
				await connection.commit();
				return result;
			} catch (error) {
				await connection.rollback();
				throw error;
			} finally {
				connection.release();
			}
		},
	};
}

export function createMemoryStore() {
	const users = [];
	const warehouses = [];
	const roles = [];
	const sessions = new Map();
	const receipts = [];
	const rolls = [];
	const stock = [];
	const gl = [];
	let nextId = 1;

	function snapshot() {
		return {
			users: structuredClone(users),
			warehouses: structuredClone(warehouses),
			roles: structuredClone(roles),
			sessions: [...sessions.entries()],
			receipts: structuredClone(receipts),
			rolls: structuredClone(rolls),
			stock: structuredClone(stock),
			gl: structuredClone(gl),
			nextId,
		};
	}

	function restore(saved) {
		users.splice(0, users.length, ...saved.users);
		warehouses.splice(0, warehouses.length, ...saved.warehouses);
		roles.splice(0, roles.length, ...saved.roles);
		sessions.clear();
		for (const [token, email] of saved.sessions) sessions.set(token, email);
		receipts.splice(0, receipts.length, ...saved.receipts);
		rolls.splice(0, rolls.length, ...saved.rolls);
		stock.splice(0, stock.length, ...saved.stock);
		gl.splice(0, gl.length, ...saved.gl);
		nextId = saved.nextId;
	}

	function publicUser(row) {
		return {
			email: row.email,
			fullName: row.full_name,
			passwordHash: row.password_hash,
			canReceive: Boolean(row.can_receive),
			canManufacture: Boolean(roles.find((item) => item.email === row.email)?.can_manufacture),
			canSell: Boolean(roles.find((item) => item.email === row.email)?.can_sell),
			warehouses: warehouses.filter((item) => item.email === row.email).map((item) => item.warehouse),
		};
	}

	const api = {
		async ensure() {},
		async findUserByEmail(email) {
			const row = users.find((user) => user.email === email);
			return row ? publicUser(row) : null;
		},
		async upsertUser(user) {
			if (!users.some((row) => row.email === user.email)) {
				users.push({
					email: user.email,
					full_name: user.fullName,
					password_hash: await hashPassword(user.password),
					can_receive: user.canReceive ? 1 : 0,
				});
			}
			for (const warehouse of user.warehouses) {
				if (!warehouses.some((item) => item.email === user.email && item.warehouse === warehouse)) {
					warehouses.push({ email: user.email, warehouse });
				}
			}
			if (!roles.some((item) => item.email === user.email)) {
				roles.push({
					email: user.email,
					can_manufacture: user.canManufacture ? 1 : 0,
					can_sell: user.canSell ? 1 : 0,
				});
			}
		},
		async createSession(email) {
			const token = randomBytes(32).toString("hex");
			sessions.set(token, email);
			return token;
		},
		async userForSession(token) {
			const email = sessions.get(token);
			return email ? this.findUserByEmail(email) : null;
		},
		async findReceiptByKey(key) {
			const row = receipts.find((receipt) => receipt.idempotency_key === key);
			if (!row) return null;
			return mapReceipt(row, rolls.filter((roll) => roll.receipt_id === row.id));
		},
		async balances(receiptId) {
			return balancesFrom(async (sql, params) => {
				if (sql.includes("sarathee_stock_ledger")) {
					return stock.filter((row) => row.receipt_id === params[0] && !row.is_cancelled);
				}
				return gl.filter((row) => row.receipt_id === params[0] && !row.is_cancelled);
			}, receiptId);
		},
		async transaction(fn) {
			const saved = snapshot();
			try {
				return await fn({
					findReceiptByKey: (key) => api.findReceiptByKey(key),
					async rollExists(rollId) {
						return rolls.some((roll) => roll.roll_id === rollId);
					},
					async insertReceipt(input) {
						const id = nextId;
						nextId += 1;
						const named = names(id);
						receipts.push({
							id,
							idempotency_key: input.idempotencyKey,
							supplier: input.supplier,
							warehouse: input.warehouse,
							company: input.company,
							rate_per_yard_usd: input.rate,
							exchange_rate: input.exchange,
							freight_lkr: input.freight,
							total_yards: input.totalYards,
							material_value_lkr: input.material,
							actor: input.actor,
						});
						for (const roll of input.rolls) {
							rolls.push({
								roll_id: roll.roll_id,
								receipt_id: id,
								length_yards: roll.length_yards,
								remaining_yards: roll.remaining_length,
								cost_lkr: roll.cost,
								cost_per_yard: roll.cost_per_yard,
								uom: roll.uom,
							});
							stock.push({
								receipt_id: id,
								voucher_no: named.purchase_receipt,
								roll_id: roll.roll_id,
								warehouse: input.warehouse,
								qty: roll.length_yards,
								value_lkr: roll.cost,
								is_cancelled: 0,
							});
						}
						gl.push(
							{ receipt_id: id, voucher_no: named.purchase_receipt, account: ACCOUNTS.stock, debit: input.material, credit: 0, is_cancelled: 0 },
							{ receipt_id: id, voucher_no: named.purchase_receipt, account: ACCOUNTS.received, debit: 0, credit: input.material, is_cancelled: 0 },
						);
						if (input.freight) {
							gl.push(
								{ receipt_id: id, voucher_no: named.landed_cost_voucher, account: ACCOUNTS.stock, debit: input.freight, credit: 0, is_cancelled: 0 },
								{ receipt_id: id, voucher_no: named.landed_cost_voucher, account: ACCOUNTS.freight, debit: 0, credit: input.freight, is_cancelled: 0 },
							);
						}
						return api.findReceiptByKey(input.idempotencyKey);
					},
					balances: (receiptId) => api.balances(receiptId),
				});
			} catch (error) {
				restore(saved);
				throw error;
			}
		},
	};
	return api;
}

export async function seedUsers(store, users) {
	for (const user of users) await store.upsertUser(user);
}
