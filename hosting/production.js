import { FACTORY, ReceiptError, money } from "./receipt.js";

export const JEANS = "JEANS";
export const WIP = "Work In Progress";
export const YARDS_PER_JEAN = 2;
export const CONVERSION = { labour: 2000, piece_rate: 1000, subcontract: 2000, overhead: 1000 };

export const PRODUCTION_SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_release (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  work_order VARCHAR(191) NOT NULL,
  finished_batch VARCHAR(191) NOT NULL,
  warehouse VARCHAR(191) NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  material_cost DECIMAL(18,2) NOT NULL,
  conversion_cost DECIMAL(18,2) NOT NULL,
  finished_value DECIMAL(18,2) NOT NULL,
  unit_cost DECIMAL(18,2) NOT NULL,
  roll_a VARCHAR(191) NOT NULL,
  roll_b VARCHAR(191) NOT NULL,
  qty_a DECIMAL(18,3) NOT NULL,
  qty_b DECIMAL(18,3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_release_key (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_trace (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  work_order VARCHAR(191) NOT NULL,
  roll_id VARCHAR(191) NOT NULL,
  finished_batch VARCHAR(191) NOT NULL,
  qty DECIMAL(18,3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_sarathee_trace_batch (finished_batch)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
`;

function num(value) {
	return Math.round(Number(value) * 100) / 100;
}

function assertSupervisor(actor, warehouse) {
	if (!actor) throw new ReceiptError("Sign in to release production.", 401);
	if (!actor.canManufacture) throw new ReceiptError("You are not allowed to release production.", 403);
	if (!actor.warehouses.includes(warehouse)) {
		throw new ReceiptError(`You are not assigned to warehouse ${warehouse}.`, 403);
	}
}

function conversionCost() {
	return money(Object.values(CONVERSION).reduce((sum, amount) => sum + amount, 0));
}

async function present(books, row, duplicate) {
	const rolls = [
		{ roll_id: row.roll_a, qty: num(row.qty_a), remaining: await books.remaining(row.roll_a), on_hand: (await books.onHand(row.roll_a, row.warehouse)).qty, wip: (await books.onHand(row.roll_a, WIP)).qty },
		{ roll_id: row.roll_b, qty: num(row.qty_b), remaining: await books.remaining(row.roll_b), on_hand: (await books.onHand(row.roll_b, row.warehouse)).qty, wip: (await books.onHand(row.roll_b, WIP)).qty },
	];
	const finished = await books.onHand(row.finished_batch, row.warehouse);
	return {
		duplicate,
		work_order: row.work_order,
		finished_batch: row.finished_batch,
		qty: num(row.qty),
		material_cost: num(row.material_cost),
		conversion_cost: num(row.conversion_cost),
		labour_cost: CONVERSION.labour,
		piece_rate_cost: CONVERSION.piece_rate,
		subcontract_cost: CONVERSION.subcontract,
		overhead_cost: CONVERSION.overhead,
		finished_value: num(row.finished_value),
		unit_cost: num(row.unit_cost),
		rolls,
		finished_on_hand: finished.qty,
		finished_value_on_hand: finished.value,
		wip_qty: num(rolls.reduce((sum, roll) => sum + roll.wip, 0)),
	};
}

export async function releaseProduction(books, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const warehouse = String(input.warehouse || FACTORY).trim();
	const qty = Number(input.qty ?? 20);
	const rolls = Array.isArray(input.rolls) ? input.rolls : [];
	if (rolls.length !== 2) throw new ReceiptError("Name both rolls.", 422);
	assertSupervisor(actor, warehouse);
	const existing = await books.findReleaseByKey(key);
	if (existing) return present(books, existing, true);
	const consumed = rolls.map((roll) => ({ roll_id: String(roll.roll_id).trim(), qty: Number(roll.qty) }));
	const supplied = consumed.reduce((sum, roll) => sum + roll.qty, 0);
	if (Math.abs(supplied - qty * YARDS_PER_JEAN) > 0.001) {
		throw new ReceiptError(`Consumed yards must be ${YARDS_PER_JEAN} per jean.`, 422);
	}
	return books.transaction(async (tx) => {
		const again = await tx.findReleaseByKey(key);
		if (again) return present(tx, again, true);
		let material = 0;
		const taken = [];
		for (const roll of consumed) {
			const held = await tx.onHand(roll.roll_id, warehouse);
			if (roll.qty > held.qty + 0.0001) {
				throw new ReceiptError(`Not enough fabric on ${roll.roll_id}.`, 422);
			}
			const value = held.qty ? money((held.value * roll.qty) / held.qty) : 0;
			material = money(material + value);
			taken.push({ ...roll, value });
		}
		const conversion = conversionCost();
		const finished = money(material + conversion);
		const unit = qty ? money(finished / qty) : 0;
		for (const roll of taken) {
			await tx.postMovement(roll.roll_id, warehouse, -roll.qty, -roll.value, "MFG-ISSUE");
			await tx.postMovement(roll.roll_id, WIP, roll.qty, roll.value, "MFG-WIP");
			await tx.postMovement(roll.roll_id, WIP, -roll.qty, -roll.value, "MFG-WIP");
			const left = money((await tx.remaining(roll.roll_id)) - roll.qty);
			await tx.setRemaining(roll.roll_id, left);
		}
		const saved = await tx.insertRelease({
			key,
			warehouse,
			qty,
			material,
			conversion,
			finished,
			unit,
			rollA: taken[0].roll_id,
			rollB: taken[1].roll_id,
			qtyA: taken[0].qty,
			qtyB: taken[1].qty,
		});
		await tx.postMovement(saved.finished_batch, warehouse, qty, finished, saved.work_order);
		await tx.insertTrace(saved.work_order, taken[0].roll_id, saved.finished_batch, taken[0].qty);
		await tx.insertTrace(saved.work_order, taken[1].roll_id, saved.finished_batch, taken[1].qty);
		return present(tx, saved, false);
	});
}

export async function traceFinishedBatch(books, actor, batchNo) {
	if (!actor) throw new ReceiptError("Sign in to trace a batch.", 401);
	if (!actor.canReceive && !actor.canManufacture) {
		throw new ReceiptError("You are not allowed to trace production.", 403);
	}
	const batch = String(batchNo || "").trim();
	const rows = await books.tracesForBatch(batch);
	if (!rows.length) throw new ReceiptError(`No production trace for batch ${batch}.`, 404);
	return {
		work_order: rows[0].work_order,
		finished_batch: batch,
		rolls: rows.map((row) => row.roll_id),
	};
}

function mapRelease(row) {
	if (!row) return null;
	return {
		id: Number(row.id),
		work_order: row.work_order,
		finished_batch: row.finished_batch,
		warehouse: row.warehouse,
		qty: num(row.qty),
		material_cost: num(row.material_cost),
		conversion_cost: num(row.conversion_cost),
		finished_value: num(row.finished_value),
		unit_cost: num(row.unit_cost),
		roll_a: row.roll_a,
		roll_b: row.roll_b,
		qty_a: num(row.qty_a),
		qty_b: num(row.qty_b),
	};
}

function methods(query, state) {
	return {
		async onHand(batch, warehouse) {
			const rows = await query(
				`SELECT IFNULL(SUM(qty), 0) AS qty, IFNULL(SUM(value_lkr), 0) AS value_lkr
				 FROM sarathee_stock_ledger WHERE roll_id = ? AND warehouse = ? AND is_cancelled = 0`,
				[batch, warehouse],
			);
			return { qty: num(rows[0].qty), value: num(rows[0].value_lkr) };
		},
		async remaining(rollId) {
			const rows = await query("SELECT remaining_yards FROM sarathee_roll WHERE roll_id = ?", [rollId]);
			return rows.length ? num(rows[0].remaining_yards) : 0;
		},
		async setRemaining(rollId, yards) {
			await query("UPDATE sarathee_roll SET remaining_yards = ? WHERE roll_id = ?", [yards, rollId]);
		},
		async postMovement(batch, warehouse, qty, value, voucher) {
			await query(
				`INSERT INTO sarathee_stock_ledger (receipt_id, voucher_no, roll_id, warehouse, qty, value_lkr)
				 VALUES (0, ?, ?, ?, ?, ?)`,
				[voucher, batch, warehouse, qty, value],
			);
		},
		async findReleaseByKey(key) {
			const rows = await query("SELECT * FROM sarathee_release WHERE idempotency_key = ?", [key]);
			return mapRelease(rows[0]);
		},
		async insertRelease(input) {
			const inserted = await query(
				`INSERT INTO sarathee_release
				 (idempotency_key, work_order, finished_batch, warehouse, qty, material_cost, conversion_cost, finished_value, unit_cost, roll_a, roll_b, qty_a, qty_b)
				 VALUES (?, '', '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
				[input.key, input.warehouse, input.qty, input.material, input.conversion, input.finished, input.unit, input.rollA, input.rollB, input.qtyA, input.qtyB],
			);
			const id = Number(inserted.insertId);
			const workOrder = `WO-${id}`;
			const finishedBatch = `FG-${workOrder}`;
			await query("UPDATE sarathee_release SET work_order = ?, finished_batch = ? WHERE id = ?", [workOrder, finishedBatch, id]);
			const rows = await query("SELECT * FROM sarathee_release WHERE id = ?", [id]);
			return mapRelease(rows[0]);
		},
		async insertTrace(workOrder, rollId, finishedBatch, qty) {
			await query(
				"INSERT INTO sarathee_trace (work_order, roll_id, finished_batch, qty) VALUES (?, ?, ?, ?)",
				[workOrder, rollId, finishedBatch, qty],
			);
		},
		async tracesForBatch(batch) {
			return query("SELECT work_order, roll_id, qty FROM sarathee_trace WHERE finished_batch = ? ORDER BY id", [batch]);
		},
		state,
	};
}

export function createMysqlProduction(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}
	const api = methods(query);
	return {
		...api,
		async ensure() {
			for (const statement of PRODUCTION_SCHEMA.split(";").map((part) => part.trim()).filter(Boolean)) {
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
					const result = await fn(methods(txQuery));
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

export function createMemoryProduction() {
	const ledger = [];
	const rolls = [];
	const releases = [];
	const traces = [];
	let nextId = 1;

	function snapshot() {
		return structuredClone({ ledger, rolls, releases, traces, nextId });
	}
	function restore(saved) {
		ledger.splice(0, ledger.length, ...saved.ledger);
		rolls.splice(0, rolls.length, ...saved.rolls);
		releases.splice(0, releases.length, ...saved.releases);
		traces.splice(0, traces.length, ...saved.traces);
		nextId = saved.nextId;
	}

	function query(sql, params = []) {
		const compact = sql.replace(/\s+/g, " ").trim();
		if (compact.includes("SUM(qty)")) {
			const rows = ledger.filter((row) => row.roll_id === params[0] && row.warehouse === params[1]);
			return [{ qty: rows.reduce((sum, row) => sum + row.qty, 0), value_lkr: rows.reduce((sum, row) => sum + row.value_lkr, 0) }];
		}
		if (compact.startsWith("SELECT remaining_yards")) {
			return rolls.filter((row) => row.roll_id === params[0]);
		}
		if (compact.startsWith("UPDATE sarathee_roll")) {
			const row = rolls.find((item) => item.roll_id === params[1]);
			row.remaining_yards = params[0];
			return [];
		}
		if (compact.startsWith("INSERT INTO sarathee_stock_ledger")) {
			ledger.push({ voucher_no: params[0], roll_id: params[1], warehouse: params[2], qty: params[3], value_lkr: params[4] });
			return { insertId: ledger.length };
		}
		if (compact.startsWith("SELECT * FROM sarathee_release WHERE idempotency_key")) {
			return releases.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_release WHERE id")) {
			return releases.filter((row) => row.id === Number(params[0]));
		}
		if (compact.startsWith("INSERT INTO sarathee_release")) {
			const id = nextId;
			nextId += 1;
			releases.push({
				id,
				idempotency_key: params[0],
				work_order: "",
				finished_batch: "",
				warehouse: params[1],
				qty: params[2],
				material_cost: params[3],
				conversion_cost: params[4],
				finished_value: params[5],
				unit_cost: params[6],
				roll_a: params[7],
				roll_b: params[8],
				qty_a: params[9],
				qty_b: params[10],
			});
			return { insertId: id };
		}
		if (compact.startsWith("UPDATE sarathee_release")) {
			const row = releases.find((item) => item.id === Number(params[2]));
			row.work_order = params[0];
			row.finished_batch = params[1];
			return [];
		}
		if (compact.startsWith("INSERT INTO sarathee_trace")) {
			traces.push({ work_order: params[0], roll_id: params[1], finished_batch: params[2], qty: params[3] });
			return { insertId: traces.length };
		}
		if (compact.startsWith("SELECT work_order, roll_id")) {
			return traces.filter((row) => row.finished_batch === params[0]);
		}
		throw new Error(`unexpected sql: ${compact}`);
	}

	const api = methods(async (sql, params) => query(sql, params));
	return {
		...api,
		async ensure() {},
		async addRoll(rollId, warehouse, qty, value) {
			ledger.push({ voucher_no: "OPEN", roll_id: rollId, warehouse, qty, value_lkr: value });
			rolls.push({ roll_id: rollId, remaining_yards: qty });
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
