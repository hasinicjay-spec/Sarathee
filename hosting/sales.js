import { ReceiptError, WHOLESALE, money } from "./receipt.js";
import { FACTORY } from "./receipt.js";
import { JEANS } from "./production.js";
import { TRANSIT } from "./receipt.js";

const QUARANTINE = "Quarantine";
const UNIT_FALLBACK = 1620;

export const SALES_SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_sale (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  customer VARCHAR(191) NOT NULL,
  warehouse VARCHAR(191) NOT NULL,
  batch_no VARCHAR(191) NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  rate DECIMAL(18,2) NOT NULL,
  invoice_total DECIMAL(18,2) NOT NULL,
  cogs DECIMAL(18,2) NOT NULL,
  paid DECIMAL(18,2) NOT NULL DEFAULT 0,
  credited DECIMAL(18,2) NOT NULL DEFAULT 0,
  returned_qty DECIMAL(18,3) NOT NULL DEFAULT 0,
  sales_invoice VARCHAR(191) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_sale_key (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_payment (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  sale_id BIGINT UNSIGNED NOT NULL,
  amount DECIMAL(18,2) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_payment_key (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_return (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  sale_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  status VARCHAR(32) NOT NULL,
  decision VARCHAR(32) NULL,
  credit_note VARCHAR(191) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_return_key (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
`;

function num(value) {
	return Math.round(Number(value) * 100) / 100;
}

function assertSeller(actor, warehouse) {
	if (!actor) throw new ReceiptError("Sign in to sell.", 401);
	if (!actor.canSell) throw new ReceiptError("You cannot sell.", 403);
	if (!actor.warehouses.includes(warehouse)) {
		throw new ReceiptError(`You are not assigned to warehouse ${warehouse}.`, 403);
	}
}

function outstanding(sale) {
	return money(Number(sale.invoice_total) - Number(sale.paid) - Number(sale.credited));
}

async function snapshot(books, sale) {
	const batch = sale.batch_no;
	const shop = await books.onHand(batch, sale.warehouse);
	const factory = await books.onHand(batch, FACTORY);
	const transit = await books.onHand(batch, TRANSIT);
	const quarantine = await books.onHand(batch, QUARANTINE);
	const gl = await books.glTotals(sale.sales_invoice);
	return {
		shop: shop.qty,
		factory: factory.qty,
		transit: transit.qty,
		quarantine: quarantine.qty,
		outstanding: outstanding(sale),
		net_sales: money((gl.Sales?.credit || 0) - (gl.Sales?.debit || 0)),
		net_cogs: money((gl["Cost of Goods Sold"]?.debit || 0) - (gl["Cost of Goods Sold"]?.credit || 0)),
		cash: money(gl.Cash?.debit || 0),
		debtors: money((gl.Debtors?.debit || 0) - (gl.Debtors?.credit || 0)),
	};
}

function presentSale(sale, balances, duplicate) {
	return {
		duplicate,
		name: `STK-${sale.id}`,
		sales_invoice: sale.sales_invoice,
		customer: sale.customer,
		warehouse: sale.warehouse,
		batch_no: sale.batch_no,
		qty: num(sale.qty),
		rate: num(sale.rate),
		invoice_total: num(sale.invoice_total),
		cogs: num(sale.cogs),
		...balances,
	};
}

export async function sellCredit(books, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const warehouse = String(input.warehouse || WHOLESALE).trim();
	const customer = String(input.customer || "").trim();
	const lines = Array.isArray(input.lines) ? input.lines : [];
	if (!customer || lines.length !== 1) throw new ReceiptError("A credit sale needs a customer and one line.", 422);
	const line = lines[0];
	const qty = Number(line.qty);
	const rate = Number(line.rate);
	const batch = String(line.batch_no || "").trim();
	if (!(qty > 0) || !(rate > 0) || !batch) throw new ReceiptError("Each line needs a batch, quantity, and rate.", 422);
	assertSeller(actor, warehouse);
	const existing = await books.findSaleByKey(key);
	if (existing) return presentSale(existing, await snapshot(books, existing), true);
	return books.transaction(async (tx) => {
		const again = await tx.findSaleByKey(key);
		if (again) return presentSale(again, await snapshot(tx, again), true);
		const held = await tx.onHand(batch, warehouse);
		if (qty > held.qty + 0.0001) throw new ReceiptError(`Not enough stock of ${JEANS}.`, 422);
		const unit = held.qty ? held.value / held.qty : UNIT_FALLBACK;
		const cogs = money(unit * qty);
		const invoiceTotal = money(rate * qty);
		const sale = await tx.insertSale({ key, customer, warehouse, batch, qty, rate, invoiceTotal, cogs });
		await tx.postMovement(batch, warehouse, -qty, -cogs, sale.sales_invoice);
		await tx.postGl(sale.sales_invoice, "Debtors", invoiceTotal, 0);
		await tx.postGl(sale.sales_invoice, "Sales", 0, invoiceTotal);
		await tx.postGl(sale.sales_invoice, "Cost of Goods Sold", cogs, 0);
		await tx.postGl(sale.sales_invoice, "Stock In Hand", 0, cogs);
		return presentSale(sale, await snapshot(tx, sale), false);
	});
}

export async function collectPayment(books, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const amount = Number(input.amount);
	if (!(amount > 0)) throw new ReceiptError("Payment amount must be greater than zero.", 422);
	const sale = await books.findSale(input.sales_ticket || input.sale);
	if (!sale) throw new ReceiptError("This sale was not found.", 404);
	assertSeller(actor, sale.warehouse);
	const prior = await books.findPayment(key);
	if (prior) return paymentResult(await books.findSale(prior.sale_id), await snapshot(books, await books.findSale(prior.sale_id)), true, prior);
	return books.transaction(async (tx) => {
		const again = await tx.findPayment(key);
		if (again) {
			const current = await tx.findSale(again.sale_id);
			return paymentResult(current, await snapshot(tx, current), true, again);
		}
		const current = await tx.findSale(sale.id);
		if (amount - outstanding(current) > 0.01) throw new ReceiptError("Payment is more than the amount owed.", 422);
		const payment = await tx.insertPayment({ key, saleId: current.id, amount });
		await tx.postGl(payment.voucher, "Cash", amount, 0);
		await tx.postGl(payment.voucher, "Debtors", 0, amount);
		const updated = await tx.findSale(current.id);
		return paymentResult(updated, await snapshot(tx, updated), false, payment);
	});
}

function paymentResult(sale, balances, duplicate, payment) {
	return {
		duplicate,
		payment_entry: payment.voucher,
		sales_invoice: sale.sales_invoice,
		outstanding: balances.outstanding,
		...balances,
	};
}

export async function requestReturn(books, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const qty = Number(input.qty);
	const sale = await books.findSale(input.sales_ticket || input.sale);
	if (!sale) throw new ReceiptError("This sale was not found.", 404);
	assertSeller(actor, sale.warehouse);
	const existing = await books.findReturnByKey(key);
	if (existing) return returnResult(existing, await books.findSale(existing.sale_id), await snapshot(books, await books.findSale(existing.sale_id)), true);
	if (!(qty > 0) || qty - (Number(sale.qty) - Number(sale.returned_qty)) > 0.0001) {
		throw new ReceiptError("Return quantity is more than the quantity sold.", 422);
	}
	return books.transaction(async (tx) => {
		const again = await tx.findReturnByKey(key);
		if (again) {
			const current = await tx.findSale(again.sale_id);
			return returnResult(again, current, await snapshot(tx, current), true);
		}
		const current = await tx.findSale(sale.id);
		const held = await tx.onHand(current.batch_no, current.warehouse);
		const unit = held.qty ? held.value / held.qty : UNIT_FALLBACK;
		const value = money(unit * qty);
		const row = await tx.insertReturn({ key, saleId: current.id, qty, status: "Pending Inspection" });
		await tx.postMovement(current.batch_no, QUARANTINE, qty, value, row.voucher);
		return returnResult(row, current, await snapshot(tx, current), false);
	});
}

export async function inspectReturn(books, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	const decision = String(input.decision || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	if (decision !== "resellable") throw new ReceiptError("This slice restocks a resellable return.", 422);
	const row = await books.findReturn(input.sales_return || input.return_name);
	if (!row) throw new ReceiptError("This return was not found.", 404);
	const sale = await books.findSale(row.sale_id);
	assertSeller(actor, sale.warehouse);
	if (row.status === "Resellable") {
		return returnResult(row, sale, await snapshot(books, sale), true);
	}
	return books.transaction(async (tx) => {
		const currentReturn = await tx.findReturn(row.id);
		const current = await tx.findSale(currentReturn.sale_id);
		if (currentReturn.status === "Resellable") {
			return returnResult(currentReturn, current, await snapshot(tx, current), true);
		}
		const quarantine = await tx.onHand(current.batch_no, QUARANTINE);
		const value = quarantine.qty ? money((quarantine.value * currentReturn.qty) / quarantine.qty) : money(UNIT_FALLBACK * currentReturn.qty);
		const credit = money(current.rate * currentReturn.qty);
		const voucher = `${current.sales_invoice}-CN-${currentReturn.id}`;
		await tx.postMovement(current.batch_no, QUARANTINE, -currentReturn.qty, -value, voucher);
		await tx.postMovement(current.batch_no, current.warehouse, currentReturn.qty, value, voucher);
		await tx.postGl(voucher, "Sales", credit, 0);
		await tx.postGl(voucher, "Debtors", 0, credit);
		await tx.postGl(voucher, "Stock In Hand", value, 0);
		await tx.postGl(voucher, "Cost of Goods Sold", 0, value);
		const saved = await tx.markResellable(currentReturn.id, credit);
		const updated = await tx.findSale(current.id);
		return returnResult(saved, updated, await snapshot(tx, updated), false);
	});
}

function returnResult(row, sale, balances, duplicate) {
	return {
		duplicate,
		name: `SR-${row.id}`,
		status: row.status,
		credit_note: row.credit_note,
		sales_invoice: sale.sales_invoice,
		qty: num(row.qty),
		...balances,
	};
}

export async function readInvoice(books, actor, name) {
	return openInvoice(books, actor, name, "You cannot open this invoice.");
}

export async function downloadInvoice(books, actor, name) {
	const invoice = await openInvoice(books, actor, name, "You cannot export this invoice.");
	return {
		name: invoice.sales_invoice,
		filename: `${invoice.sales_invoice}.csv`,
		content: `invoice,item,qty,amount\n${invoice.sales_invoice},${JEANS},${invoice.qty},${invoice.invoice_total}\n`,
	};
}

async function openInvoice(books, actor, name, denial) {
	const sale = await books.findSaleByInvoice(name);
	if (!sale) throw new ReceiptError("This invoice was not found.", 404);
	if (!actor || !actor.canSell || !actor.warehouses.includes(sale.warehouse)) {
		throw new ReceiptError(denial, 403);
	}
	return sale;
}

function mapSale(row) {
	if (!row) return null;
	return {
		id: Number(row.id),
		customer: row.customer,
		warehouse: row.warehouse,
		batch_no: row.batch_no,
		qty: num(row.qty),
		rate: num(row.rate),
		invoice_total: num(row.invoice_total),
		cogs: num(row.cogs),
		paid: num(row.paid),
		credited: num(row.credited),
		returned_qty: num(row.returned_qty),
		sales_invoice: row.sales_invoice,
	};
}

function glBucket(rows) {
	const totals = {};
	for (const row of rows) {
		const current = totals[row.account] || { debit: 0, credit: 0 };
		current.debit = money(current.debit + Number(row.debit));
		current.credit = money(current.credit + Number(row.credit));
		totals[row.account] = current;
	}
	return totals;
}

export function createMysqlSales(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}
	const api = methods(query);
	return {
		...api,
		async ensure() {
			for (const statement of SALES_SCHEMA.split(";").map((part) => part.trim()).filter(Boolean)) await query(statement);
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
		async onHand(batch, warehouse) {
			const rows = await query(
				`SELECT IFNULL(SUM(qty), 0) AS qty, IFNULL(SUM(value_lkr), 0) AS value_lkr
				 FROM sarathee_stock_ledger WHERE roll_id = ? AND warehouse = ? AND is_cancelled = 0`,
				[batch, warehouse],
			);
			return { qty: num(rows[0].qty), value: num(rows[0].value_lkr) };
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
				`INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES (0, ?, ?, ?, ?)`,
				[voucher, account, debit, credit],
			);
		},
		async glTotals(invoice) {
			const rows = await query(
				`SELECT account, debit, credit FROM sarathee_gl_entry
				 WHERE is_cancelled = 0 AND (voucher_no = ? OR voucher_no LIKE ?)`,
				[invoice, `${invoice}-%`],
			);
			return glBucket(rows);
		},
		async findSaleByKey(key) {
			const rows = await query("SELECT * FROM sarathee_sale WHERE idempotency_key = ?", [key]);
			return mapSale(rows[0]);
		},
		async findSale(id) {
			const text = String(id || "");
			const number = text.startsWith("STK-") ? text.slice(4) : text;
			const rows = await query("SELECT * FROM sarathee_sale WHERE id = ? OR sales_invoice = ?", [number, text]);
			return mapSale(rows[0]);
		},
		async findSaleByInvoice(name) {
			const rows = await query("SELECT * FROM sarathee_sale WHERE sales_invoice = ?", [name]);
			return mapSale(rows[0]);
		},
		async insertSale(input) {
			const inserted = await query(
				`INSERT INTO sarathee_sale
				 (idempotency_key, customer, warehouse, batch_no, qty, rate, invoice_total, cogs, sales_invoice)
				 VALUES (?, ?, ?, ?, ?, ?, ?, ?, '')`,
				[input.key, input.customer, input.warehouse, input.batch, input.qty, input.rate, input.invoiceTotal, input.cogs],
			);
			const id = Number(inserted.insertId);
			const salesInvoice = `SINV-${id}`;
			await query("UPDATE sarathee_sale SET sales_invoice = ? WHERE id = ?", [salesInvoice, id]);
			return this.findSale(id);
		},
		async findPayment(key) {
			const rows = await query("SELECT * FROM sarathee_payment WHERE idempotency_key = ?", [key]);
			if (!rows.length) return null;
			return { id: Number(rows[0].id), sale_id: Number(rows[0].sale_id), amount: num(rows[0].amount), voucher: `PAY-${rows[0].id}` };
		},
		async insertPayment(input) {
			const inserted = await query(
				"INSERT INTO sarathee_payment (idempotency_key, sale_id, amount) VALUES (?, ?, ?)",
				[input.key, input.saleId, input.amount],
			);
			const id = Number(inserted.insertId);
			await query("UPDATE sarathee_sale SET paid = paid + ? WHERE id = ?", [input.amount, input.saleId]);
			return { id, sale_id: input.saleId, amount: input.amount, voucher: `SINV-${input.saleId}-PAY-${id}` };
		},
		async findReturnByKey(key) {
			const rows = await query("SELECT * FROM sarathee_return WHERE idempotency_key = ?", [key]);
			return mapReturn(rows[0]);
		},
		async findReturn(id) {
			const text = String(id || "");
			const number = text.startsWith("SR-") ? text.slice(3) : text;
			const rows = await query("SELECT * FROM sarathee_return WHERE id = ?", [number]);
			return mapReturn(rows[0]);
		},
		async insertReturn(input) {
			const inserted = await query(
				"INSERT INTO sarathee_return (idempotency_key, sale_id, qty, status) VALUES (?, ?, ?, ?)",
				[input.key, input.saleId, input.qty, input.status],
			);
			const id = Number(inserted.insertId);
			return { id, sale_id: input.saleId, qty: input.qty, status: input.status, credit_note: null, voucher: `RET-${id}` };
		},
		async markResellable(id, credit) {
			const rows = await query("SELECT * FROM sarathee_return WHERE id = ?", [id]);
			const creditNote = `CN-${id}`;
			await query("UPDATE sarathee_return SET status = 'Resellable', decision = 'resellable', credit_note = ? WHERE id = ?", [creditNote, id]);
			await query("UPDATE sarathee_sale SET credited = credited + ?, returned_qty = returned_qty + ? WHERE id = ?", [
				credit,
				rows[0].qty,
				rows[0].sale_id,
			]);
			const saved = await query("SELECT * FROM sarathee_return WHERE id = ?", [id]);
			return mapReturn(saved[0]);
		},
	};
}

function mapReturn(row) {
	if (!row) return null;
	return {
		id: Number(row.id),
		sale_id: Number(row.sale_id),
		qty: num(row.qty),
		status: row.status,
		credit_note: row.credit_note,
		voucher: `RET-${row.id}`,
	};
}

export function createMemorySales() {
	const ledger = [];
	const gl = [];
	const sales = [];
	const payments = [];
	const returns = [];
	let nextId = 1;
	function snapshot() {
		return structuredClone({ ledger, gl, sales, payments, returns, nextId });
	}
	function restore(saved) {
		ledger.splice(0, ledger.length, ...saved.ledger);
		gl.splice(0, gl.length, ...saved.gl);
		sales.splice(0, sales.length, ...saved.sales);
		payments.splice(0, payments.length, ...saved.payments);
		returns.splice(0, returns.length, ...saved.returns);
		nextId = saved.nextId;
	}
	function query(sql, params = []) {
		const compact = sql.replace(/\s+/g, " ").trim();
		if (compact.includes("SUM(qty)")) {
			const rows = ledger.filter((row) => row.roll_id === params[0] && row.warehouse === params[1]);
			return [{ qty: rows.reduce((sum, row) => sum + row.qty, 0), value_lkr: rows.reduce((sum, row) => sum + row.value_lkr, 0) }];
		}
		if (compact.startsWith("INSERT INTO sarathee_stock_ledger")) {
			ledger.push({ voucher_no: params[0], roll_id: params[1], warehouse: params[2], qty: params[3], value_lkr: params[4] });
			return { insertId: ledger.length };
		}
		if (compact.startsWith("INSERT INTO sarathee_gl_entry")) {
			gl.push({ voucher_no: params[0], account: params[1], debit: params[2], credit: params[3], is_cancelled: 0 });
			return { insertId: gl.length };
		}
		if (compact.startsWith("SELECT account, debit, credit")) {
			return gl.filter((row) => row.voucher_no === params[0] || String(row.voucher_no).startsWith(`${params[0]}-`));
		}
		if (compact.startsWith("SELECT * FROM sarathee_sale WHERE idempotency_key")) {
			return sales.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_sale WHERE id = ? OR sales_invoice")) {
			return sales.filter((row) => row.id === Number(params[0]) || row.sales_invoice === params[1]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_sale WHERE sales_invoice")) {
			return sales.filter((row) => row.sales_invoice === params[0]);
		}
		if (compact.startsWith("INSERT INTO sarathee_sale")) {
			const id = nextId++;
			sales.push({
				id, idempotency_key: params[0], customer: params[1], warehouse: params[2], batch_no: params[3],
				qty: params[4], rate: params[5], invoice_total: params[6], cogs: params[7], paid: 0, credited: 0,
				returned_qty: 0, sales_invoice: "",
			});
			return { insertId: id };
		}
		if (compact.startsWith("UPDATE sarathee_sale SET sales_invoice")) {
			sales.find((row) => row.id === Number(params[1])).sales_invoice = params[0];
			return [];
		}
		if (compact.startsWith("SELECT * FROM sarathee_payment")) {
			return payments.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("INSERT INTO sarathee_payment")) {
			const id = nextId++;
			payments.push({ id, idempotency_key: params[0], sale_id: params[1], amount: params[2] });
			return { insertId: id };
		}
		if (compact.startsWith("UPDATE sarathee_sale SET paid")) {
			sales.find((row) => row.id === Number(params[1])).paid = num(sales.find((row) => row.id === Number(params[1])).paid + params[0]);
			return [];
		}
		if (compact.startsWith("SELECT * FROM sarathee_return WHERE idempotency_key")) {
			return returns.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_return WHERE id")) {
			return returns.filter((row) => row.id === Number(params[0]));
		}
		if (compact.startsWith("INSERT INTO sarathee_return")) {
			const id = nextId++;
			returns.push({ id, idempotency_key: params[0], sale_id: params[1], qty: params[2], status: params[3], credit_note: null });
			return { insertId: id };
		}
		if (compact.startsWith("UPDATE sarathee_return")) {
			const row = returns.find((item) => item.id === Number(params[1]));
			row.status = "Resellable";
			row.credit_note = params[0];
			return [];
		}
		if (compact.startsWith("UPDATE sarathee_sale SET credited")) {
			const row = sales.find((item) => item.id === Number(params[2]));
			row.credited = num(row.credited + params[0]);
			row.returned_qty = num(row.returned_qty + params[1]);
			return [];
		}
		throw new Error(`unexpected sql: ${compact}`);
	}
	const api = methods(async (sql, params) => query(sql, params));
	return {
		...api,
		async ensure() {},
		async addBatch(batch, warehouse, qty, value) {
			ledger.push({ roll_id: batch, warehouse, qty, value_lkr: value });
		},
		async transaction(fn) {
			const saved = structuredClone({ ledger, gl, sales, payments, returns, nextId });
			try {
				return await fn(api);
			} catch (error) {
				ledger.splice(0, ledger.length, ...saved.ledger);
				gl.splice(0, gl.length, ...saved.gl);
				sales.splice(0, sales.length, ...saved.sales);
				payments.splice(0, payments.length, ...saved.payments);
				returns.splice(0, returns.length, ...saved.returns);
				nextId = saved.nextId;
				throw error;
			}
		},
	};
}
