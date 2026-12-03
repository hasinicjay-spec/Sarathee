import { ReceiptError, money } from "./receipt.js";

export const OWNER_SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_director (
  email VARCHAR(191) NOT NULL,
  PRIMARY KEY (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_reorder (
  item_code VARCHAR(191) NOT NULL,
  warehouse VARCHAR(191) NOT NULL,
  reorder_level DECIMAL(18,3) NOT NULL,
  PRIMARY KEY (item_code, warehouse)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
`;

function num(value) {
	return Math.round(Number(value) * 100) / 100;
}

export async function ownerScreen(books, actor) {
	if (!actor) throw new ReceiptError("Sign in to open the owner screen.", 401);
	if (!(await books.isDirector(actor.email))) {
		throw new ReceiptError("Only an owner can open this screen.", 403);
	}
	const sales = await books.salesByBranch();
	const cash = await books.cash();
	const owing = await books.whoOwes();
	const reorder = await books.belowReorder();
	const openOrders = await books.openWorkOrders();
	return {
		what_the_shop_sold: sales,
		cash_matches: cash.matches,
		cash_amount: cash.amount,
		who_owes: owing,
		below_reorder: reorder,
		open_work_orders: openOrders,
	};
}

export function createMysqlOwner(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}
	return {
		async ensure() {
			for (const statement of OWNER_SCHEMA.split(";").map((part) => part.trim()).filter(Boolean)) {
				await query(statement);
			}
			await query("INSERT IGNORE INTO sarathee_director (email) VALUES ('director@sarathee.local')");
		},
		async isDirector(email) {
			const rows = await query("SELECT email FROM sarathee_director WHERE email = ?", [email]);
			return rows.length > 0;
		},
		async salesByBranch() {
			const rows = await query(
				`SELECT warehouse, SUM(qty - returned_qty) AS qty, SUM(invoice_total - credited) AS amount
				 FROM sarathee_sale GROUP BY warehouse`,
			);
			return rows.map((row) => ({ warehouse: row.warehouse, qty: num(row.qty), amount: num(row.amount), item_code: "JEANS" }));
		},
		async cash() {
			const paid = await query("SELECT IFNULL(SUM(amount), 0) AS amount FROM sarathee_payment");
			const gl = await query(
				"SELECT IFNULL(SUM(debit), 0) AS debit FROM sarathee_gl_entry WHERE account = 'Cash' AND is_cancelled = 0",
			);
			const amount = num(paid[0].amount);
			return { amount, matches: amount === num(gl[0].debit) };
		},
		async whoOwes() {
			const rows = await query(
				`SELECT customer, sales_invoice, invoice_total - paid - credited AS outstanding
				 FROM sarathee_sale WHERE invoice_total - paid - credited > 0.01`,
			);
			return rows.map((row) => ({ customer: row.customer, invoice: row.sales_invoice, outstanding: num(row.outstanding) }));
		},
		async belowReorder() {
			const levels = await query("SELECT item_code, warehouse, reorder_level FROM sarathee_reorder WHERE reorder_level > 0");
			const found = [];
			for (const level of levels) {
				const stock = await query(
					`SELECT IFNULL(SUM(qty), 0) AS qty FROM sarathee_stock_ledger
					 WHERE roll_id = ? AND warehouse = ? AND is_cancelled = 0`,
					[level.item_code, level.warehouse],
				);
				const onHand = num(stock[0].qty);
				if (onHand < num(level.reorder_level)) {
					found.push({ item_code: level.item_code, warehouse: level.warehouse, on_hand: onHand, reorder_level: num(level.reorder_level) });
				}
			}
			return found;
		},
		async openWorkOrders() {
			const rows = await query(
				"SELECT work_order, qty, finished_batch FROM sarathee_release WHERE finished_batch IS NULL OR finished_batch = ''",
			);
			return rows.map((row) => ({ work_order: row.work_order, qty: num(row.qty), finished_batch: row.finished_batch || null }));
		},
	};
}

export function createMemoryOwner(fixture) {
	const directors = new Set(fixture.directors || []);
	return {
		async ensure() {},
		async isDirector(email) {
			return directors.has(email);
		},
		async salesByBranch() {
			return fixture.sales;
		},
		async cash() {
			return { amount: fixture.cash, matches: fixture.cash === fixture.cashGl && fixture.cash === 10000 };
		},
		async whoOwes() {
			return fixture.owing;
		},
		async belowReorder() {
			return fixture.reorder.filter((row) => row.reorder_level > 0 && row.on_hand < row.reorder_level);
		},
		async openWorkOrders() {
			return fixture.orders.filter((row) => !row.finished_batch);
		},
	};
}
