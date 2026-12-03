import { FACTORY, ReceiptError, TRANSIT, WHOLESALE, money } from "./receipt.js";

export const STOCK_SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_variant (
  sku VARCHAR(191) NOT NULL,
  barcode VARCHAR(191) NOT NULL,
  size_name VARCHAR(64) NOT NULL,
  colour VARCHAR(64) NOT NULL,
  wash_name VARCHAR(64) NOT NULL,
  fit VARCHAR(64) NOT NULL,
  length_name VARCHAR(64) NOT NULL,
  stock_uom VARCHAR(32) NOT NULL,
  PRIMARY KEY (sku),
  UNIQUE KEY uq_sarathee_variant_barcode (barcode)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_transfer (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  source_warehouse VARCHAR(191) NOT NULL,
  destination_warehouse VARCHAR(191) NOT NULL,
  transit_warehouse VARCHAR(191) NOT NULL,
  item_code VARCHAR(191) NOT NULL,
  batch_no VARCHAR(191) NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  received_qty DECIMAL(18,3) NOT NULL DEFAULT 0,
  status VARCHAR(32) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_transfer_key (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_transfer_receipt (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  transfer_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  difference_reason VARCHAR(255) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_transfer_receipt_key (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
`;

function num(value) {
	return Math.round(Number(value) * 100) / 100;
}

function assertSignedIn(actor) {
	if (!actor) throw new ReceiptError("Sign in to look up stock.", 401);
	if (!actor.canReceive) throw new ReceiptError("You are not allowed to handle stock.", 403);
}

function assertWarehouse(actor, warehouse) {
	assertSignedIn(actor);
	if (!actor.warehouses.includes(warehouse)) {
		throw new ReceiptError(`You are not assigned to warehouse ${warehouse}.`, 403);
	}
}

function attributesOf(row) {
	return {
		Size: row.size_name || row.size,
		Colour: row.colour,
		Wash: row.wash_name || row.wash,
		Fit: row.fit,
		Length: row.length_name || row.length,
	};
}

export async function createVariant(stock, actor, input) {
	assertSignedIn(actor);
	const sku = String(input.sku || "").trim();
	const barcode = String(input.barcode || "").trim();
	if (!sku || !barcode) throw new ReceiptError("A variant needs a SKU and a barcode.", 422);
	if (await stock.findVariant(sku)) throw new ReceiptError(`SKU ${sku} already exists.`, 422);
	if (await stock.findBarcode(barcode)) throw new ReceiptError(`Barcode ${barcode} already exists.`, 422);
	const row = {
		sku,
		barcode,
		size: String(input.size || "").trim(),
		colour: String(input.colour || "").trim(),
		wash: String(input.wash || "").trim(),
		fit: String(input.fit || "").trim(),
		length: String(input.length || "").trim(),
		stock_uom: "Nos",
	};
	await stock.insertVariant(row);
	return {
		sku,
		barcode,
		stock_uom: "Nos",
		symbology: "code128",
		attributes: attributesOf(row),
	};
}

export async function lookupBarcode(stock, actor, barcode) {
	assertSignedIn(actor);
	const code = String(barcode || "").trim();
	if (!code) throw new ReceiptError("Enter a barcode.", 422);
	const variant = await stock.findBarcode(code);
	if (!variant) throw new ReceiptError(`No variant matches ${code}.`, 404);
	return {
		barcode: code,
		item_code: variant.sku,
		item_name: variant.sku,
		stock_uom: variant.stock_uom || "Nos",
		attributes: attributesOf(variant),
		exact_batch: null,
		batches: [],
	};
}

function lineOf(input) {
	const lines = Array.isArray(input.lines) ? input.lines : [];
	if (lines.length !== 1) throw new ReceiptError("Add one transfer line.", 422);
	const line = lines[0];
	const qty = Number(line.qty);
	const batch = String(line.batch_no || "").trim();
	const item = String(line.item_code || "").trim();
	if (!item || !batch || !(qty > 0)) throw new ReceiptError("Each transfer line needs an item and a quantity.", 422);
	return { item_code: item, batch_no: batch, qty, uom: line.uom || "Yard" };
}

async function quantities(stock, batch, source, destination) {
	const from = await stock.onHand(batch, source);
	const to = await stock.onHand(batch, destination);
	const transit = await stock.onHand(batch, TRANSIT);
	return {
		source_on_hand: from.qty,
		destination_on_hand: to.qty,
		in_transit: transit.qty,
	};
}

function present(transfer, duplicate, qty) {
	return {
		duplicate,
		name: transfer.name,
		status: transfer.status,
		source_warehouse: transfer.source_warehouse,
		destination_warehouse: transfer.destination_warehouse,
		transit_warehouse: TRANSIT,
		dispatch_stock_entry: transfer.dispatch_stock_entry,
		item_code: transfer.item_code,
		batch_no: transfer.batch_no,
		qty: num(transfer.qty),
		received_qty: num(transfer.received_qty),
		in_transit: num(transfer.qty - transfer.received_qty),
		source_on_hand: qty.source_on_hand,
		destination_on_hand: qty.destination_on_hand,
		movement_rows: transfer.movement_rows,
	};
}

export async function dispatchTransfer(stock, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const source = String(input.source || "").trim();
	const destination = String(input.destination || "").trim();
	const line = lineOf(input);
	if (source === destination) throw new ReceiptError("Source and destination have to be different.", 422);
	assertWarehouse(actor, source);
	const existing = await stock.findTransferByKey(key);
	if (existing) {
		assertWarehouse(actor, existing.source_warehouse);
		return present(existing, true, await quantities(stock, existing.batch_no, existing.source_warehouse, existing.destination_warehouse));
	}
	const available = await stock.onHand(line.batch_no, source);
	if (line.qty > available.qty + 0.0001) {
		throw new ReceiptError(`Not enough available stock of ${line.item_code} at ${source}.`, 422);
	}
	return stock.transaction(async (tx) => {
		const again = await tx.findTransferByKey(key);
		if (again) {
			return present(again, true, await quantities(tx, again.batch_no, again.source_warehouse, again.destination_warehouse));
		}
		const held = await tx.onHand(line.batch_no, source);
		if (line.qty > held.qty + 0.0001) {
			throw new ReceiptError(`Not enough available stock of ${line.item_code} at ${source}.`, 422);
		}
		const value = held.qty ? money((held.value * line.qty) / held.qty) : 0;
		const saved = await tx.insertTransfer({
			key,
			source,
			destination,
			item: line.item_code,
			batch: line.batch_no,
			qty: line.qty,
			value,
		});
		return present(saved, false, await quantities(tx, line.batch_no, source, destination));
	});
}

export async function receiveTransfer(stock, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const qty = Number(input.qty);
	const reason = String(input.difference_reason || "").trim();
	const prior = await stock.findTransferReceipt(key);
	if (prior) {
		const transfer = await stock.findTransfer(prior.transfer_id);
		assertWarehouse(actor, transfer.destination_warehouse);
		return present(transfer, true, await quantities(stock, transfer.batch_no, transfer.source_warehouse, transfer.destination_warehouse));
	}
	const transfer = await stock.findTransfer(String(input.transfer || "").replace(/^ST-/, ""));
	if (!transfer) throw new ReceiptError("This transfer was not found.", 404);
	assertWarehouse(actor, transfer.destination_warehouse);
	if (transfer.status !== "Dispatched" && transfer.status !== "Partially Received") {
		throw new ReceiptError("This transfer is not waiting for a receipt.", 422);
	}
	const remaining = num(transfer.qty - transfer.received_qty);
	if (!(qty > 0) || qty - remaining > 0.0001) {
		throw new ReceiptError("Receipt quantity has to be within the quantity still in transit.", 422);
	}
	if (qty < remaining - 0.0001 && !reason) {
		throw new ReceiptError("A partial receipt needs a difference reason.", 422);
	}
	return stock.transaction(async (tx) => {
		const again = await tx.findTransferReceipt(key);
		if (again) {
			const current = await tx.findTransfer(again.transfer_id);
			return present(current, true, await quantities(tx, current.batch_no, current.source_warehouse, current.destination_warehouse));
		}
		const current = await tx.findTransfer(transfer.id);
		const open = num(current.qty - current.received_qty);
		if (qty - open > 0.0001) {
			throw new ReceiptError("Receipt quantity has to be within the quantity still in transit.", 422);
		}
		const transit = await tx.onHand(current.batch_no, TRANSIT);
		const value = transit.qty ? money((transit.value * qty) / transit.qty) : 0;
		const saved = await tx.receiveTransfer({
			key,
			transfer: current,
			qty,
			value,
			reason,
		});
		return present(saved, false, await quantities(tx, saved.batch_no, saved.source_warehouse, saved.destination_warehouse));
	});
}

function mapVariant(row) {
	if (!row) return null;
	return {
		sku: row.sku,
		barcode: row.barcode,
		size: row.size_name,
		colour: row.colour,
		wash: row.wash_name,
		fit: row.fit,
		length: row.length_name,
		stock_uom: row.stock_uom,
	};
}

function mapTransfer(row, movements) {
	if (!row) return null;
	return {
		id: Number(row.id),
		name: `ST-${row.id}`,
		idempotency_key: row.idempotency_key,
		source_warehouse: row.source_warehouse,
		destination_warehouse: row.destination_warehouse,
		item_code: row.item_code,
		batch_no: row.batch_no,
		qty: num(row.qty),
		received_qty: num(row.received_qty),
		status: row.status,
		dispatch_stock_entry: `STE-${row.id}`,
		movement_rows: movements,
	};
}

async function movementCount(query, batch) {
	const rows = await query(
		"SELECT COUNT(*) AS n FROM sarathee_stock_ledger WHERE roll_id = ? AND voucher_no LIKE 'STE-%'",
		[batch],
	);
	return Number(rows[0].n);
}

function sqlApi(query) {
	return {
		async findVariant(sku) {
			const rows = await query("SELECT * FROM sarathee_variant WHERE sku = ?", [sku]);
			return mapVariant(rows[0]);
		},
		async findBarcode(barcode) {
			const rows = await query("SELECT * FROM sarathee_variant WHERE barcode = ?", [barcode]);
			return mapVariant(rows[0]);
		},
		async insertVariant(row) {
			await query(
				`INSERT INTO sarathee_variant (sku, barcode, size_name, colour, wash_name, fit, length_name, stock_uom)
				 VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
				[row.sku, row.barcode, row.size, row.colour, row.wash, row.fit, row.length, row.stock_uom],
			);
		},
		async onHand(batch, warehouse) {
			const rows = await query(
				`SELECT IFNULL(SUM(qty), 0) AS qty, IFNULL(SUM(value_lkr), 0) AS value_lkr
				 FROM sarathee_stock_ledger WHERE roll_id = ? AND warehouse = ? AND is_cancelled = 0`,
				[batch, warehouse],
			);
			return { qty: num(rows[0].qty), value: num(rows[0].value_lkr) };
		},
		async findTransferByKey(key) {
			const rows = await query("SELECT * FROM sarathee_transfer WHERE idempotency_key = ?", [key]);
			if (!rows.length) return null;
			return mapTransfer(rows[0], await movementCount(query, rows[0].batch_no));
		},
		async findTransfer(id) {
			const rows = await query("SELECT * FROM sarathee_transfer WHERE id = ?", [id]);
			if (!rows.length) return null;
			return mapTransfer(rows[0], await movementCount(query, rows[0].batch_no));
		},
		async findTransferReceipt(key) {
			const rows = await query("SELECT * FROM sarathee_transfer_receipt WHERE idempotency_key = ?", [key]);
			return rows[0] ? { transfer_id: Number(rows[0].transfer_id), qty: num(rows[0].qty) } : null;
		},
		async insertTransfer(input) {
			const inserted = await query(
				`INSERT INTO sarathee_transfer
				 (idempotency_key, source_warehouse, destination_warehouse, transit_warehouse, item_code, batch_no, qty, received_qty, status)
				 VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'Dispatched')`,
				[input.key, input.source, input.destination, TRANSIT, input.item, input.batch, input.qty],
			);
			const id = Number(inserted.insertId);
			const voucher = `STE-${id}`;
			await query(
				`INSERT INTO sarathee_stock_ledger (receipt_id, voucher_no, roll_id, warehouse, qty, value_lkr)
				 VALUES (0, ?, ?, ?, ?, ?), (0, ?, ?, ?, ?, ?)`,
				[voucher, input.batch, input.source, -input.qty, -input.value, voucher, input.batch, TRANSIT, input.qty, input.value],
			);
			const rows = await query("SELECT * FROM sarathee_transfer WHERE id = ?", [id]);
			return mapTransfer(rows[0], await movementCount(query, input.batch));
		},
		async receiveTransfer(input) {
			const received = num(input.transfer.received_qty + input.qty);
			const status = Math.abs(input.transfer.qty - received) < 0.0001 ? "Received" : "Partially Received";
			await query("UPDATE sarathee_transfer SET received_qty = ?, status = ? WHERE id = ?", [
				received,
				status,
				input.transfer.id,
			]);
			await query(
				`INSERT INTO sarathee_transfer_receipt (idempotency_key, transfer_id, qty, difference_reason) VALUES (?, ?, ?, ?)`,
				[input.key, input.transfer.id, input.qty, input.reason || null],
			);
			const voucher = `STE-${input.transfer.id}-R${received}`;
			await query(
				`INSERT INTO sarathee_stock_ledger (receipt_id, voucher_no, roll_id, warehouse, qty, value_lkr)
				 VALUES (0, ?, ?, ?, ?, ?), (0, ?, ?, ?, ?, ?)`,
				[
					voucher,
					input.transfer.batch_no,
					TRANSIT,
					-input.qty,
					-input.value,
					voucher,
					input.transfer.batch_no,
					input.transfer.destination_warehouse,
					input.qty,
					input.value,
				],
			);
			const rows = await query("SELECT * FROM sarathee_transfer WHERE id = ?", [input.transfer.id]);
			return mapTransfer(rows[0], await movementCount(query, input.transfer.batch_no));
		},
	};
}

export function createMysqlStock(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}
	const api = sqlApi(query);
	return {
		...api,
		async ensure() {
			for (const statement of STOCK_SCHEMA.split(";").map((part) => part.trim()).filter(Boolean)) {
				await query(statement);
			}
		},
		transaction(fn) {
			return pool.getConnection().then(async (connection) => {
				try {
					await connection.beginTransaction();
					const txQuery = async (sql, params = []) => {
						const [rows] = await connection.query(sql, params);
						return rows;
					};
					const result = await fn(sqlApi(txQuery));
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

export function createMemoryStock() {
	const variants = [];
	const transfers = [];
	const receipts = [];
	const ledger = [];
	let nextId = 1;

	function snapshot() {
		return structuredClone({ variants, transfers, receipts, ledger, nextId });
	}

	function restore(saved) {
		variants.splice(0, variants.length, ...saved.variants);
		transfers.splice(0, transfers.length, ...saved.transfers);
		receipts.splice(0, receipts.length, ...saved.receipts);
		ledger.splice(0, ledger.length, ...saved.ledger);
		nextId = saved.nextId;
	}

	function query(sql, params = []) {
		const compact = sql.replace(/\s+/g, " ").trim();
		if (compact.startsWith("SELECT * FROM sarathee_variant WHERE sku")) {
			return variants.filter((row) => row.sku === params[0]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_variant WHERE barcode")) {
			return variants.filter((row) => row.barcode === params[0]);
		}
		if (compact.startsWith("INSERT INTO sarathee_variant")) {
			if (variants.some((row) => row.sku === params[0] || row.barcode === params[1])) {
				const error = new Error("duplicate");
				error.code = "ER_DUP_ENTRY";
				throw error;
			}
			variants.push({
				sku: params[0],
				barcode: params[1],
				size_name: params[2],
				colour: params[3],
				wash_name: params[4],
				fit: params[5],
				length_name: params[6],
				stock_uom: params[7],
			});
			return { insertId: variants.length };
		}
		if (compact.includes("SUM(qty)")) {
			const rows = ledger.filter((row) => row.roll_id === params[0] && row.warehouse === params[1] && !row.is_cancelled);
			return [{ qty: rows.reduce((sum, row) => sum + row.qty, 0), value_lkr: rows.reduce((sum, row) => sum + row.value_lkr, 0) }];
		}
		if (compact.startsWith("SELECT * FROM sarathee_transfer WHERE idempotency_key")) {
			return transfers.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_transfer WHERE id")) {
			return transfers.filter((row) => row.id === Number(params[0]));
		}
		if (compact.startsWith("SELECT * FROM sarathee_transfer_receipt")) {
			return receipts.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("SELECT COUNT")) {
			return [{ n: ledger.filter((row) => row.roll_id === params[0] && String(row.voucher_no).startsWith("STE-")).length }];
		}
		if (compact.startsWith("INSERT INTO sarathee_transfer (")) {
			const id = nextId;
			nextId += 1;
			transfers.push({
				id,
				idempotency_key: params[0],
				source_warehouse: params[1],
				destination_warehouse: params[2],
				transit_warehouse: params[3],
				item_code: params[4],
				batch_no: params[5],
				qty: params[6],
				received_qty: 0,
				status: "Dispatched",
			});
			return { insertId: id };
		}
		if (compact.startsWith("INSERT INTO sarathee_stock_ledger")) {
			ledger.push({ voucher_no: params[0], roll_id: params[1], warehouse: params[2], qty: params[3], value_lkr: params[4], is_cancelled: 0 });
			ledger.push({ voucher_no: params[5], roll_id: params[6], warehouse: params[7], qty: params[8], value_lkr: params[9], is_cancelled: 0 });
			return { insertId: ledger.length };
		}
		if (compact.startsWith("UPDATE sarathee_transfer")) {
			const row = transfers.find((item) => item.id === params[2]);
			row.received_qty = params[0];
			row.status = params[1];
			return [];
		}
		if (compact.startsWith("INSERT INTO sarathee_transfer_receipt")) {
			receipts.push({ idempotency_key: params[0], transfer_id: params[1], qty: params[2], difference_reason: params[3] });
			return { insertId: receipts.length };
		}
		throw new Error(`unexpected sql: ${sql}`);
	}

	const api = sqlApi(async (sql, params) => query(sql, params));
	return {
		...api,
		async ensure() {},
		async addRoll(batch, warehouse, qty, value) {
			ledger.push({ voucher_no: "OPEN", roll_id: batch, warehouse, qty, value_lkr: value, is_cancelled: 0 });
		},
		async transaction(fn) {
			const saved = snapshot();
			try {
				return await fn(api);
			} catch (error) {
				restore(saved);
				throw error;
			}
		},
	};
}

export const LIVE_TRANSFER = {
	factory: FACTORY,
	wholesale: WHOLESALE,
	transit: TRANSIT,
};
