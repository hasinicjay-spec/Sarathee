import { ReceiptError, WAREHOUSE, WHOLESALE, money } from "./receipt.js";

export const RETAIL_BATCH = "FG-RETAIL-1";
export const RETAIL_BARCODE = "BCRETAIL1";
export const RETAIL_SKU = "RETAIL-JEAN";
export const RETAIL_RATE = 2700;

export const POS_SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_pos_sale (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  till_no VARCHAR(32) NOT NULL,
  barcode VARCHAR(191) NOT NULL,
  batch_no VARCHAR(191) NOT NULL,
  warehouse VARCHAR(191) NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  rate DECIMAL(18,2) NOT NULL,
  due DECIMAL(18,2) NOT NULL,
  tender DECIMAL(18,2) NOT NULL,
  change_amount DECIMAL(18,2) NOT NULL,
  voucher VARCHAR(64) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_pos_sale (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
`;

function num(value) {
	return Math.round(Number(value) * 100) / 100;
}

function assertCashier(actor) {
	if (!actor) throw new ReceiptError("Sign in to use the till.", 401);
	if (!actor.canSell || !actor.warehouses.includes(WAREHOUSE)) {
		throw new ReceiptError("You cannot sell at the Retail Shop.", 403);
	}
}

export async function posCheckout(books, actor, input) {
	assertCashier(actor);
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const barcode = String(input.barcode || "").trim();
	const qty = Number(input.qty ?? 1);
	const tender = Number(input.tender);
	const till = String(input.till || "1");
	if (!barcode || !(qty > 0) || !(tender >= 0)) throw new ReceiptError("A till sale needs a barcode and a cash tender.", 422);
	return books.transaction(async (tx) => {
		const existing = await tx.findPos(key);
		if (existing) return present(existing, await tx.quantities(existing.batch_no), true, await tx.counts(existing.voucher));
		const item = await tx.findBarcode(barcode);
		if (!item || item.batch_no !== RETAIL_BATCH) throw new ReceiptError(`No retail jean matches ${barcode}.`, 404);
		const held = await tx.lockRetail(RETAIL_BATCH);
		if (qty > held.qty + 0.0001) throw new ReceiptError("Not enough stock of JEANS.", 422);
		const due = money(RETAIL_RATE * qty);
		const change = money(tender - due);
		if (change < -0.01) throw new ReceiptError("The tender does not cover the total.", 422);
		const unit = held.qty ? held.value / held.qty : RETAIL_RATE;
		const cost = money(unit * qty);
		const saved = await tx.insertPos({ key, till, barcode, qty, due, tender, change });
		await tx.postMovement(RETAIL_BATCH, WAREHOUSE, -qty, -cost, saved.voucher);
		await tx.postGl(saved.voucher, "Till Cash", due, 0);
		await tx.postGl(saved.voucher, "POS Sales", 0, due);
		return present(saved, await tx.quantities(RETAIL_BATCH), false, { stock_issues: 1, cash_postings: 1 });
	});
}

function present(sale, qty, duplicate, counts) {
	return {
		duplicate,
		name: `POS-${sale.id}`,
		till: sale.till_no,
		barcode: sale.barcode,
		batch_no: sale.batch_no,
		qty: num(sale.qty),
		due: num(sale.due),
		tender: num(sale.tender),
		change: num(sale.change_amount),
		stock_issues: counts.stock_issues,
		cash_postings: counts.cash_postings,
		retail_on_hand: qty.retail,
		wholesale_on_hand: qty.wholesale,
	};
}

function mapPos(row) {
	if (!row) return null;
	return {
		id: Number(row.id),
		till_no: row.till_no,
		barcode: row.barcode,
		batch_no: row.batch_no,
		qty: num(row.qty),
		due: num(row.due),
		tender: num(row.tender),
		change_amount: num(row.change_amount),
		voucher: row.voucher,
	};
}

export function createMysqlPos(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}
	return {
		async ensure() {
			for (const statement of POS_SCHEMA.split(";").map((part) => part.trim()).filter(Boolean)) await query(statement);
			await query(
				`INSERT IGNORE INTO sarathee_variant (sku, barcode, size_name, colour, wash_name, fit, length_name, stock_uom)
				 VALUES (?, ?, 'M', 'Indigo', 'Rinse', 'Slim', 'Regular', 'Nos')`,
				[RETAIL_SKU, RETAIL_BARCODE],
			);
			const existing = await query(
				"SELECT COUNT(*) AS n FROM sarathee_stock_ledger WHERE roll_id = ? AND warehouse = ?",
				[RETAIL_BATCH, WAREHOUSE],
			);
			if (Number(existing[0].n) === 0) {
				await query(
					`INSERT INTO sarathee_stock_ledger (receipt_id, voucher_no, roll_id, warehouse, qty, value_lkr)
					 VALUES (0, 'RETAIL-OPEN', ?, ?, 2, ?)`,
					[RETAIL_BATCH, WAREHOUSE, 2 * 1620],
				);
			}
		},
		transaction(fn) {
			return pool.getConnection().then(async (connection) => {
				try {
					await connection.beginTransaction();
					const result = await fn(methods(async (sql, params = []) => {
						const [rows] = await connection.query(sql, params);
						return rows;
					}));
					await connection.commit();
					return result;
				} catch (error) {
					await connection.rollback();
					throw error;
				} finally {
					connection.release();
				}
			});
		},
	};
}

function methods(query) {
	return {
		async findPos(key) {
			const rows = await query("SELECT * FROM sarathee_pos_sale WHERE idempotency_key = ?", [key]);
			return mapPos(rows[0]);
		},
		async findBarcode(barcode) {
			const rows = await query("SELECT sku, barcode FROM sarathee_variant WHERE barcode = ?", [barcode]);
			if (!rows.length) return null;
			return { sku: rows[0].sku, barcode: rows[0].barcode, batch_no: RETAIL_BATCH };
		},
		async lockRetail(batch) {
			const rows = await query(
				`SELECT qty, value_lkr FROM sarathee_stock_ledger
				 WHERE roll_id = ? AND warehouse = ? AND is_cancelled = 0 FOR UPDATE`,
				[batch, WAREHOUSE],
			);
			return {
				qty: num(rows.reduce((sum, row) => sum + Number(row.qty), 0)),
				value: num(rows.reduce((sum, row) => sum + Number(row.value_lkr), 0)),
			};
		},
		async quantities(batch) {
			const retail = await sumQty(query, batch, WAREHOUSE);
			const wholesale = await sumQty(query, "FG-WO-1", WHOLESALE);
			return { retail, wholesale };
		},
		async counts(voucher) {
			const stock = await query(
				"SELECT COUNT(*) AS n FROM sarathee_stock_ledger WHERE voucher_no = ? AND qty < 0",
				[voucher],
			);
			const cash = await query(
				"SELECT COUNT(*) AS n FROM sarathee_gl_entry WHERE voucher_no = ? AND account = 'Till Cash' AND debit > 0",
				[voucher],
			);
			return { stock_issues: Number(stock[0].n), cash_postings: Number(cash[0].n) };
		},
		async insertPos(input) {
			const inserted = await query(
				`INSERT INTO sarathee_pos_sale
				 (idempotency_key, till_no, barcode, batch_no, warehouse, qty, rate, due, tender, change_amount, voucher)
				 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')`,
				[input.key, input.till, input.barcode, RETAIL_BATCH, WAREHOUSE, input.qty, RETAIL_RATE, input.due, input.tender, input.change],
			);
			const id = Number(inserted.insertId);
			const voucher = `POSV-${id}`;
			await query("UPDATE sarathee_pos_sale SET voucher = ? WHERE id = ?", [voucher, id]);
			const rows = await query("SELECT * FROM sarathee_pos_sale WHERE id = ?", [id]);
			return mapPos(rows[0]);
		},
		async postMovement(batch, warehouse, qty, value, voucher) {
			await query(
				`INSERT INTO sarathee_stock_ledger (receipt_id, voucher_no, roll_id, warehouse, qty, value_lkr)
				 VALUES (0, ?, ?, ?, ?, ?)`,
				[voucher, batch, warehouse, qty, value],
			);
		},
		async postGl(voucher, account, debit, credit) {
			await query(
				"INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES (0, ?, ?, ?, ?)",
				[voucher, account, debit, credit],
			);
		},
	};
}

async function sumQty(query, batch, warehouse) {
	const rows = await query(
		"SELECT IFNULL(SUM(qty), 0) AS qty FROM sarathee_stock_ledger WHERE roll_id = ? AND warehouse = ? AND is_cancelled = 0",
		[batch, warehouse],
	);
	return num(rows[0].qty);
}

export function createMemoryPos() {
	const ledger = [
		{ roll_id: RETAIL_BATCH, warehouse: WAREHOUSE, qty: 2, value_lkr: 3240, voucher_no: "RETAIL-OPEN" },
		{ roll_id: "FG-WO-1", warehouse: WHOLESALE, qty: 7, value_lkr: 11340, voucher_no: "OPEN" },
	];
	const sales = [];
	const gl = [];
	let nextId = 1;
	let tail = Promise.resolve();
	function query(sql, params = []) {
		const compact = sql.replace(/\s+/g, " ").trim();
		if (compact.startsWith("SELECT * FROM sarathee_pos_sale WHERE idempotency_key")) {
			return sales.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_pos_sale WHERE id")) {
			return sales.filter((row) => row.id === Number(params[0]));
		}
		if (compact.startsWith("SELECT sku, barcode")) {
			return params[0] === RETAIL_BARCODE ? [{ sku: RETAIL_SKU, barcode: RETAIL_BARCODE }] : [];
		}
		if (compact.includes("FOR UPDATE") || (compact.includes("SUM(qty)") && compact.includes("roll_id = ? AND warehouse = ?"))) {
			const rows = ledger.filter((row) => row.roll_id === params[0] && row.warehouse === params[1]);
			if (compact.includes("SUM(qty)") && !compact.includes("qty, value_lkr")) {
				return [{ qty: rows.reduce((sum, row) => sum + row.qty, 0) }];
			}
			return rows.map((row) => ({ qty: row.qty, value_lkr: row.value_lkr }));
		}
		if (compact.startsWith("SELECT COUNT(*)") && compact.includes("qty < 0")) {
			return [{ n: ledger.filter((row) => row.voucher_no === params[0] && row.qty < 0).length }];
		}
		if (compact.startsWith("SELECT COUNT(*)") && compact.includes("Till Cash")) {
			return [{ n: gl.filter((row) => row.voucher_no === params[0] && row.account === "Till Cash" && row.debit > 0).length }];
		}
		if (compact.startsWith("INSERT INTO sarathee_pos_sale")) {
			const id = nextId++;
			sales.push({
				id, idempotency_key: params[0], till_no: params[1], barcode: params[2], batch_no: params[3],
				warehouse: params[4], qty: params[5], rate: params[6], due: params[7], tender: params[8],
				change_amount: params[9], voucher: "",
			});
			return { insertId: id };
		}
		if (compact.startsWith("UPDATE sarathee_pos_sale")) {
			sales.find((row) => row.id === Number(params[1])).voucher = params[0];
			return [];
		}
		if (compact.startsWith("INSERT INTO sarathee_stock_ledger")) {
			ledger.push({ voucher_no: params[0], roll_id: params[1], warehouse: params[2], qty: params[3], value_lkr: params[4] });
			return { insertId: ledger.length };
		}
		if (compact.startsWith("INSERT INTO sarathee_gl_entry")) {
			gl.push({ voucher_no: params[0], account: params[1], debit: params[2], credit: params[3] });
			return { insertId: gl.length };
		}
		throw new Error(`unexpected sql: ${compact}`);
	}
	const api = methods(async (sql, params) => query(sql, params));
	return {
		...api,
		async ensure() {},
		transaction(fn) {
			const run = tail.then(async () => {
				const saved = structuredClone({ ledger, sales, gl, nextId });
				try {
					return await fn(api);
				} catch (error) {
					ledger.splice(0, ledger.length, ...saved.ledger);
					sales.splice(0, sales.length, ...saved.sales);
					gl.splice(0, gl.length, ...saved.gl);
					nextId = saved.nextId;
					throw error;
				}
			});
			tail = run.then(() => {}, () => {});
			return run;
		},
	};
}
