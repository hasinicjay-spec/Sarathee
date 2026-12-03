import { randomBytes, scrypt, timingSafeEqual } from "node:crypto";
import { promisify } from "node:util";

const scryptAsync = promisify(scrypt);

export const COMPANY = "Sarathee Denim";
export const SUPPLIER = "Sample Denim Mill";
export const WAREHOUSE = "Retail Shop";
export const FACTORY = "Garment Factory";
export const WHOLESALE = "Wholesale Shop 1";
export const TRANSIT = "Goods In Transit";
export const UOM = "Yard";
export const ITEM = "DENIM-FABRIC";
export const DEV_PASSWORD = "SaratheeDev#2026";

export const ACCOUNTS = {
	stock: "Stock In Hand",
	received: "Stock Received But Not Billed",
	freight: "Freight and Forwarding Charges",
};

export const SEED_USERS = [
	{
		email: "clerk@sarathee.local",
		fullName: "Retail Clerk",
		canReceive: true,
		warehouses: [WAREHOUSE],
		password: DEV_PASSWORD,
	},
	{
		email: "outsider@sarathee.local",
		fullName: "Outsider",
		canReceive: false,
		warehouses: [],
		password: DEV_PASSWORD,
	},
	{
		email: "factory@sarathee.local",
		fullName: "Factory Clerk",
		canReceive: true,
		warehouses: [FACTORY],
		password: DEV_PASSWORD,
	},
	{
		email: "supervisor@sarathee.local",
		fullName: "Production Supervisor",
		canReceive: true,
		canManufacture: true,
		warehouses: [FACTORY],
		password: DEV_PASSWORD,
	},
	{
		email: "wholesale@sarathee.local",
		fullName: "Wholesale Clerk",
		canReceive: true,
		warehouses: [WHOLESALE],
		password: DEV_PASSWORD,
	},
	{
		email: "seller@sarathee.local",
		fullName: "Wholesale Seller",
		canReceive: false,
		canSell: true,
		warehouses: [WHOLESALE],
		password: DEV_PASSWORD,
	},
	{
		email: "preparer@sarathee.local",
		fullName: "Payroll Preparer",
		canReceive: false,
		warehouses: [],
		password: DEV_PASSWORD,
	},
	{
		email: "payapprover@sarathee.local",
		fullName: "Payroll Approver",
		canReceive: false,
		warehouses: [],
		password: DEV_PASSWORD,
	},
	{
		email: "nadee@sarathee.local",
		fullName: "Nadee",
		canReceive: false,
		warehouses: [],
		password: DEV_PASSWORD,
	},
	{
		email: "director@sarathee.local",
		fullName: "Director",
		canReceive: false,
		warehouses: [],
		password: DEV_PASSWORD,
	},
	{
		email: "cashier@sarathee.local",
		fullName: "Retail Cashier",
		canReceive: false,
		canSell: true,
		warehouses: [WAREHOUSE],
		password: DEV_PASSWORD,
	},
];

export class ReceiptError extends Error {
	constructor(message, status = 403) {
		super(message);
		this.status = status;
	}
}

export function money(value) {
	return Math.round(Number(value) * 100) / 100;
}

export async function hashPassword(password) {
	const salt = randomBytes(16).toString("hex");
	const hash = (await scryptAsync(password, salt, 32)).toString("hex");
	return `scrypt$${salt}$${hash}`;
}

export async function verifyPassword(password, stored) {
	const [kind, salt, hash] = String(stored || "").split("$");
	if (kind !== "scrypt" || !salt || !hash) return false;
	const actual = (await scryptAsync(password, salt, 32)).toString("hex");
	const left = Buffer.from(actual, "hex");
	const right = Buffer.from(hash, "hex");
	if (left.length !== right.length) return false;
	return timingSafeEqual(left, right);
}

export function quoteReceipt(input) {
	const rolls = parseRolls(input.rolls);
	const rate = Number(input.rate_per_yard_usd);
	const exchange = Number(input.exchange_rate);
	const freight = Number(input.freight_lkr);
	if (!(rate > 0) || !(exchange > 0)) {
		throw new ReceiptError("Rate per yard and exchange rate must be greater than zero.", 422);
	}
	if (!(freight >= 0)) {
		throw new ReceiptError("Freight cannot be negative.", 422);
	}
	const totalYards = rolls.reduce((sum, roll) => sum + roll.length_yards, 0);
	const material = money(totalYards * rate * exchange);
	const freightValue = money(freight);
	const perYard = money((material + freightValue) / totalYards);
	return {
		rolls: rolls.map((roll) => {
			const cost = money(roll.length_yards * perYard);
			return {
				...roll,
				remaining_length: roll.length_yards,
				cost,
				cost_per_yard: perYard,
				uom: UOM,
			};
		}),
		totalYards,
		material,
		freight: freightValue,
		perYard,
		rate,
		exchange,
	};
}

function parseRolls(rolls) {
	let rows = rolls;
	if (typeof rows === "string") rows = JSON.parse(rows);
	if (!Array.isArray(rows) || rows.length === 0) {
		throw new ReceiptError("Add at least one roll.", 422);
	}
	const seen = new Set();
	return rows.map((row) => {
		const rollId = String(row.roll_id || "").trim();
		const length = Number(row.length_yards);
		if (!rollId) throw new ReceiptError("Each roll needs an id.", 422);
		if (seen.has(rollId)) throw new ReceiptError(`Roll ${rollId} is listed twice.`, 422);
		seen.add(rollId);
		if (!(length > 0)) throw new ReceiptError(`Roll ${rollId} needs a length in yards.`, 422);
		return { roll_id: rollId, length_yards: length };
	});
}

function assertCanReceive(actor, warehouse) {
	if (!actor) {
		throw new ReceiptError("Sign in to receive fabric.", 401);
	}
	if (!actor.canReceive) {
		throw new ReceiptError("You are not allowed to receive fabric rolls.", 403);
	}
	if (!actor.warehouses.includes(warehouse)) {
		throw new ReceiptError(`You are not assigned to warehouse ${warehouse}.`, 403);
	}
}

export async function receiveRolls(store, actor, input) {
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const supplier = String(input.supplier || SUPPLIER).trim();
	const warehouse = String(input.warehouse || WAREHOUSE).trim();
	const company = String(input.company || COMPANY).trim();
	const quoted = quoteReceipt(input);

	const existing = await store.findReceiptByKey(key);
	if (existing) {
		assertCanReceive(actor, existing.warehouse);
		return serialize(existing, true, await store.balances(existing.id));
	}
	assertCanReceive(actor, warehouse);

	try {
		return await store.transaction(async (tx) => {
			const again = await tx.findReceiptByKey(key);
			if (again) return serialize(again, true, await tx.balances(again.id));
			for (const roll of quoted.rolls) {
				if (await tx.rollExists(roll.roll_id)) {
					throw new ReceiptError(`Roll ${roll.roll_id} is already in stock.`, 409);
				}
			}
			const saved = await tx.insertReceipt({
				idempotencyKey: key,
				supplier,
				warehouse,
				company,
				rate: quoted.rate,
				exchange: quoted.exchange,
				freight: quoted.freight,
				totalYards: quoted.totalYards,
				material: quoted.material,
				actor: actor.email,
				rolls: quoted.rolls,
			});
			return serialize(saved, false, await tx.balances(saved.id));
		});
	} catch (error) {
		if (error && error.code === "ER_DUP_ENTRY") {
			const saved = await store.findReceiptByKey(key);
			if (saved) return serialize(saved, true, await store.balances(saved.id));
		}
		throw error;
	}
}

function serialize(receipt, duplicate, balances) {
	return {
		duplicate,
		fabric_receipt: receipt.fabric_receipt,
		purchase_receipt: receipt.purchase_receipt,
		landed_cost_voucher: receipt.landed_cost_voucher,
		supplier: receipt.supplier,
		warehouse: receipt.warehouse,
		company: receipt.company,
		exchange_rate: money(receipt.exchange_rate),
		rate_per_yard_usd: money(receipt.rate_per_yard_usd),
		freight_lkr: money(receipt.freight_lkr),
		material_value_lkr: money(receipt.material_value_lkr),
		total_yards: money(receipt.total_yards),
		rolls: receipt.rolls.map((roll) => ({
			roll_id: roll.roll_id,
			supplier: receipt.supplier,
			original_length: money(roll.length_yards),
			remaining_length: money(roll.remaining_length),
			warehouse: receipt.warehouse,
			cost: money(roll.cost),
			cost_per_yard: money(roll.cost_per_yard),
			uom: roll.uom,
		})),
		stock: balances.stock,
		accounts: balances.accounts,
		stock_rows: balances.stock_rows,
		gl_rows: balances.gl_rows,
	};
}

export function emptyBalances() {
	return {
		stock: { qty: 0, value_lkr: 0 },
		accounts: {},
		stock_rows: 0,
		gl_rows: 0,
	};
}
