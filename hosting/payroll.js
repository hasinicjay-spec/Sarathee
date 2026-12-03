import { FACTORY, ReceiptError, money } from "./receipt.js";
import { CONVERSION } from "./production.js";

export const CHECKED_ON = "2026-12-03";
export const RULES = [
	{ code: "EPF-EMPLOYEE", rate: 8, kind: "deduction", status: "Active", employer_cost: 0, source_url: "https://epf.lk/?page_id=811", checked_on: CHECKED_ON },
	{ code: "EPF-EMPLOYER", rate: 12, kind: "employer", status: "Active", employer_cost: 1, source_url: "https://www.cbsl.gov.lk/en/employees-provident-fund", checked_on: CHECKED_ON },
	{ code: "ETF", rate: 3, kind: "employer", status: "Active", employer_cost: 1, source_url: "https://etfb.lk/employers-faq/", checked_on: CHECKED_ON },
	{ code: "APIT", rate: 0, kind: "deduction", status: "Preview", employer_cost: 0, source_url: "https://www.ird.gov.lk/en/publications/APIT_Tax_Tables/2025-2026/Table%20-%201/02.%20APIT_2526_Table_01_Text.pdf", checked_on: CHECKED_ON },
];

export const PAYROLL_SCHEMA = `
CREATE TABLE IF NOT EXISTS sarathee_payroll_grant (
  email VARCHAR(191) NOT NULL,
  can_prepare TINYINT NOT NULL DEFAULT 0,
  can_approve TINYINT NOT NULL DEFAULT 0,
  employee_id VARCHAR(64) NULL,
  PRIMARY KEY (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_punch (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  employee_id VARCHAR(64) NOT NULL,
  punched_at CHAR(19) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_punch (employee_id, punched_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_attendance (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  employee_id VARCHAR(64) NOT NULL,
  attendance_date CHAR(10) NOT NULL,
  hours DECIMAL(8,2) NOT NULL,
  branch_name VARCHAR(191) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_attendance (employee_id, attendance_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sarathee_pay_run (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(191) NOT NULL,
  employee_id VARCHAR(64) NOT NULL,
  preparer VARCHAR(191) NOT NULL,
  approver VARCHAR(191) NULL,
  gross DECIMAL(18,2) NOT NULL,
  employee_epf DECIMAL(18,2) NOT NULL,
  net_pay DECIMAL(18,2) NOT NULL,
  employer_epf DECIMAL(18,2) NOT NULL,
  etf DECIMAL(18,2) NOT NULL,
  status VARCHAR(32) NOT NULL,
  salary_slip VARCHAR(64) NULL,
  journal_entry VARCHAR(64) NULL,
  absorbed TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uq_sarathee_pay_run (idempotency_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
`;

export const GRANTS = [
	{ email: "preparer@sarathee.local", canPrepare: true, canApprove: false, employeeId: null },
	{ email: "payapprover@sarathee.local", canPrepare: false, canApprove: true, employeeId: null },
	{ email: "nadee@sarathee.local", canPrepare: false, canApprove: false, employeeId: "EMP-1" },
];

function num(value) {
	return Math.round(Number(value) * 100) / 100;
}

export function quotePay(gross) {
	const amount = Number(gross);
	const employeeEpf = money(amount * 0.08);
	const employerEpf = money(amount * 0.12);
	const etf = money(amount * 0.03);
	return {
		gross: money(amount),
		employee_epf: employeeEpf,
		net_pay: money(amount - employeeEpf),
		employer_epf: employerEpf,
		etf,
		employer_cost: money(employerEpf + etf),
		rules: RULES.filter((rule) => rule.status === "Active").map((rule) => ({
			...rule,
			amount: money(amount * rule.rate / 100),
		})),
	};
}

export function previewApit(monthlyProfits) {
	const profits = Number(monthlyProfits);
	let tax = 0;
	if (profits <= 150000) tax = 0;
	else if (profits <= 233333) tax = profits * 0.06 - 9000;
	else if (profits <= 275000) tax = profits * 0.18 - 37000;
	else if (profits <= 316667) tax = profits * 0.24 - 53500;
	else if (profits <= 358333) tax = profits * 0.30 - 72500;
	else tax = profits * 0.36 - 94000;
	return { status: "Preview", code: "APIT", monthly_profits: profits, tax: money(tax), checked_on: CHECKED_ON, source_url: RULES[3].source_url };
}

function hoursBetween(start, end) {
	const startAt = new Date(start.replace(" ", "T") + "+05:30");
	const endAt = new Date(end.replace(" ", "T") + "+05:30");
	return (endAt.getTime() - startAt.getTime()) / 3600000;
}

export async function punch(books, actor, input) {
	if (!actor) throw new ReceiptError("Sign in to record a punch.", 401);
	const employee = String(input.employee || "").trim();
	const when = String(input.log_time || "").trim();
	if (!employee || !when) throw new ReceiptError("A punch needs an employee and a time.", 422);
	const existing = await books.findPunch(employee, when);
	if (existing) return { duplicate: true, checkin: `PUNCH-${existing.id}`, employee };
	const saved = await books.insertPunch(employee, when);
	return { duplicate: false, checkin: saved.id, employee };
}

export async function closeOvernightShift(books, actor, input) {
	if (!actor) throw new ReceiptError("Sign in to close a shift.", 401);
	const employee = String(input.employee || "").trim();
	const start = String(input.start || "").trim();
	const end = String(input.end || "").trim();
	const hours = hoursBetween(start, end);
	if (!(hours > 0) || hours > 16) throw new ReceiptError("This is not a single shift.", 422);
	const attendanceDate = start.slice(0, 10);
	const existing = await books.findAttendance(employee, attendanceDate);
	if (existing) return { duplicate: true, attendance: existing.id, hours: num(existing.hours), attendance_date: attendanceDate };
	const saved = await books.insertAttendance({ employee, attendanceDate, hours, branch: input.branch || null });
	return { duplicate: false, attendance: saved.id, hours, attendance_date: attendanceDate, branch: input.branch || null };
}

export async function preparePayroll(books, actor, input) {
	const grant = await books.grant(actor && actor.email);
	if (!grant || !grant.can_prepare) throw new ReceiptError("You cannot prepare payroll.", 403);
	if (input.use_apit) throw new ReceiptError("Preview rules cannot be posted: APIT.", 422);
	const key = String(input.idempotency_key || "").trim();
	if (!key) throw new ReceiptError("An idempotency key is required.", 422);
	const existing = await books.findRunByKey(key);
	if (existing) return presentRun(existing, true);
	const quote = quotePay(input.gross);
	const saved = await books.insertRun({
		key,
		employee: String(input.employee || "").trim(),
		preparer: actor.email,
		...quote,
	});
	return presentRun(saved, false);
}

export async function approvePayroll(books, actor, input) {
	const run = await books.findRun(input.payroll_run);
	if (!run) throw new ReceiptError("This payroll run was not found.", 404);
	if (!actor || run.preparer === actor.email) throw new ReceiptError("The payroll preparer cannot approve their own run.", 403);
	const grant = await books.grant(actor.email);
	if (!grant || !grant.can_approve) throw new ReceiptError("You cannot approve payroll.", 403);
	if (run.status === "Posted") return presentRun(run, true);
	const posted = await books.postRun(run.id, actor.email);
	return presentRun(posted, false);
}

function presentRun(run, duplicate) {
	return {
		duplicate,
		name: `PRUN-${run.id}`,
		status: run.status,
		employee: run.employee_id,
		preparer: run.preparer,
		approver: run.approver,
		gross: num(run.gross),
		employee_epf: num(run.employee_epf),
		net_pay: num(run.net_pay),
		employer_epf: num(run.employer_epf),
		etf: num(run.etf),
		employer_cost: money(num(run.employer_epf) + num(run.etf)),
		salary_slip: run.salary_slip,
		journal_entry: run.journal_entry,
		absorbed: Boolean(run.absorbed),
	};
}

export async function downloadPayslip(books, actor, slip) {
	if (!actor) throw new ReceiptError("Sign in to download a payslip.", 401);
	const run = await books.findRunBySlip(slip);
	if (!run) throw new ReceiptError("This payslip was not found.", 404);
	const grant = await books.grant(actor.email);
	if (!grant || grant.employee_id !== run.employee_id) {
		throw new ReceiptError("You cannot download this payslip.", 403);
	}
	return { name: run.salary_slip, employee: run.employee_id, net_pay: num(run.net_pay), employee_epf: num(run.employee_epf) };
}

export async function payAbsorbedLabour(books, actor, input) {
	const grant = await books.grant(actor && actor.email);
	if (!grant || !grant.can_approve) throw new ReceiptError("You cannot pay absorbed labour.", 403);
	const key = String(input.idempotency_key || "").trim();
	const existing = await books.findRunByKey(key);
	if (existing) return { ...presentRun(existing, true), stock_unchanged: true, ...(await books.stockSnapshot()) };
	const before = await books.stockSnapshot();
	const amount = CONVERSION.labour;
	const saved = await books.insertAbsorbed({ key, amount, preparer: actor.email, workOrder: input.work_order || "WO-1" });
	const after = await books.stockSnapshot();
	return {
		...presentRun(saved, false),
		stock_unchanged: before.factory_qty === after.factory_qty && before.factory_value === after.factory_value && before.stock_rows === after.stock_rows,
		...after,
	};
}

function mapRun(row) {
	if (!row) return null;
	return {
		id: Number(row.id),
		employee_id: row.employee_id,
		preparer: row.preparer,
		approver: row.approver,
		gross: num(row.gross),
		employee_epf: num(row.employee_epf),
		net_pay: num(row.net_pay),
		employer_epf: num(row.employer_epf),
		etf: num(row.etf),
		status: row.status,
		salary_slip: row.salary_slip,
		journal_entry: row.journal_entry,
		absorbed: Boolean(row.absorbed),
	};
}

export function createMysqlPayroll(pool) {
	async function query(sql, params = []) {
		const [rows] = await pool.query(sql, params);
		return rows;
	}
	const api = methods(query);
	return {
		...api,
		async ensure() {
			for (const statement of PAYROLL_SCHEMA.split(";").map((part) => part.trim()).filter(Boolean)) await query(statement);
			for (const grant of GRANTS) {
				await query(
					`INSERT IGNORE INTO sarathee_payroll_grant (email, can_prepare, can_approve, employee_id) VALUES (?, ?, ?, ?)`,
					[grant.email, grant.canPrepare ? 1 : 0, grant.canApprove ? 1 : 0, grant.employeeId],
				);
			}
		},
	};
}

function methods(query) {
	return {
		async grant(email) {
			const rows = await query("SELECT * FROM sarathee_payroll_grant WHERE email = ?", [email]);
			if (!rows.length) return null;
			return { can_prepare: Boolean(rows[0].can_prepare), can_approve: Boolean(rows[0].can_approve), employee_id: rows[0].employee_id };
		},
		async findPunch(employee, when) {
			const rows = await query("SELECT id FROM sarathee_punch WHERE employee_id = ? AND punched_at = ?", [employee, when]);
			return rows[0] || null;
		},
		async insertPunch(employee, when) {
			const inserted = await query("INSERT INTO sarathee_punch (employee_id, punched_at) VALUES (?, ?)", [employee, when]);
			return { id: `PUNCH-${inserted.insertId}` };
		},
		async findAttendance(employee, day) {
			const rows = await query("SELECT * FROM sarathee_attendance WHERE employee_id = ? AND attendance_date = ?", [employee, day]);
			return rows[0] || null;
		},
		async insertAttendance(input) {
			const inserted = await query(
				"INSERT INTO sarathee_attendance (employee_id, attendance_date, hours, branch_name) VALUES (?, ?, ?, ?)",
				[input.employee, input.attendanceDate, input.hours, input.branch],
			);
			return { id: `ATT-${inserted.insertId}` };
		},
		async findRunByKey(key) {
			const rows = await query("SELECT * FROM sarathee_pay_run WHERE idempotency_key = ?", [key]);
			return mapRun(rows[0]);
		},
		async findRun(id) {
			const text = String(id || "");
			const number = text.startsWith("PRUN-") ? text.slice(5) : text;
			const rows = await query("SELECT * FROM sarathee_pay_run WHERE id = ?", [number]);
			return mapRun(rows[0]);
		},
		async findRunBySlip(slip) {
			const rows = await query("SELECT * FROM sarathee_pay_run WHERE salary_slip = ?", [slip]);
			return mapRun(rows[0]);
		},
		async insertRun(input) {
			const inserted = await query(
				`INSERT INTO sarathee_pay_run
				 (idempotency_key, employee_id, preparer, gross, employee_epf, net_pay, employer_epf, etf, status, absorbed)
				 VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pending Approval', 0)`,
				[input.key, input.employee, input.preparer, input.gross, input.employee_epf, input.net_pay, input.employer_epf, input.etf],
			);
			return this.findRun(inserted.insertId);
		},
		async postRun(id, approver) {
			const slip = `SLIP-${id}`;
			const journal = `JV-PAY-${id}`;
			await query(
				"UPDATE sarathee_pay_run SET status = 'Posted', approver = ?, salary_slip = ?, journal_entry = ? WHERE id = ?",
				[approver, slip, journal, id],
			);
			const run = await this.findRun(id);
			await query(
				`INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES
				 (0, ?, 'Salaries', ?, 0),
				 (0, ?, 'EPF Payable', 0, ?),
				 (0, ?, 'Net Pay Payable', 0, ?),
				 (0, ?, 'Employer EPF', ?, 0),
				 (0, ?, 'EPF Payable', 0, ?),
				 (0, ?, 'ETF Expense', ?, 0),
				 (0, ?, 'ETF Payable', 0, ?)`,
				[journal, run.gross, journal, run.employee_epf, journal, run.net_pay, journal, run.employer_epf, journal, run.employer_epf, journal, run.etf, journal, run.etf],
			);
			return this.findRun(id);
		},
		async stockSnapshot() {
			const rows = await query(
				`SELECT warehouse, IFNULL(SUM(qty), 0) AS qty, IFNULL(SUM(value_lkr), 0) AS value_lkr
				 FROM sarathee_stock_ledger WHERE roll_id = 'FG-WO-1' AND is_cancelled = 0 GROUP BY warehouse`,
			);
			const by = Object.fromEntries(rows.map((row) => [row.warehouse, row]));
			const count = await query("SELECT COUNT(*) AS n FROM sarathee_stock_ledger WHERE roll_id = 'FG-WO-1' AND is_cancelled = 0");
			return {
				factory_qty: num(by[FACTORY]?.qty || 0),
				factory_value: num(by[FACTORY]?.value_lkr || 0),
				shop_qty: num(by["Wholesale Shop 1"]?.qty || 0),
				stock_rows: Number(count[0].n),
			};
		},
		async insertAbsorbed(input) {
			const inserted = await query(
				`INSERT INTO sarathee_pay_run
				 (idempotency_key, employee_id, preparer, approver, gross, employee_epf, net_pay, employer_epf, etf, status, journal_entry, absorbed)
				 VALUES (?, 'LABOUR', ?, ?, ?, 0, ?, 0, 0, 'Posted', ?, 1)`,
				[input.key, input.preparer, input.preparer, input.amount, input.amount, `JV-LAB-${input.workOrder}`],
			);
			await query(
				`INSERT INTO sarathee_gl_entry (receipt_id, voucher_no, account, debit, credit) VALUES
				 (0, ?, 'Conversion Labour', ?, 0),
				 (0, ?, 'Sarathee Bank', 0, ?)`,
				[`JV-LAB-${input.workOrder}`, input.amount, `JV-LAB-${input.workOrder}`, input.amount],
			);
			return this.findRun(inserted.insertId);
		},
	};
}

export function createMemoryPayroll() {
	const grants = GRANTS.map((grant) => ({ ...grant, can_prepare: grant.canPrepare, can_approve: grant.canApprove, employee_id: grant.employeeId }));
	const punches = [];
	const attendance = [];
	const runs = [];
	const gl = [];
	let nextId = 1;
	const stock = { factory_qty: 8, factory_value: 12960, shop_qty: 7, stock_rows: 4 };
	function query(sql, params = []) {
		const compact = sql.replace(/\s+/g, " ").trim();
		if (compact.startsWith("SELECT * FROM sarathee_payroll_grant") || compact.startsWith("SELECT can_prepare")) {
			return grants.filter((row) => row.email === params[0]);
		}
		if (compact.startsWith("SELECT id FROM sarathee_punch")) {
			return punches.filter((row) => row.employee_id === params[0] && row.punched_at === params[1]);
		}
		if (compact.startsWith("INSERT INTO sarathee_punch")) {
			const id = nextId++;
			punches.push({ id, employee_id: params[0], punched_at: params[1] });
			return { insertId: id };
		}
		if (compact.startsWith("SELECT * FROM sarathee_attendance")) {
			return attendance.filter((row) => row.employee_id === params[0] && row.attendance_date === params[1]);
		}
		if (compact.startsWith("INSERT INTO sarathee_attendance")) {
			const id = nextId++;
			attendance.push({ id, employee_id: params[0], attendance_date: params[1], hours: params[2], branch_name: params[3] });
			return { insertId: id };
		}
		if (compact.startsWith("SELECT * FROM sarathee_pay_run WHERE idempotency_key")) {
			return runs.filter((row) => row.idempotency_key === params[0]);
		}
		if (compact.startsWith("SELECT * FROM sarathee_pay_run WHERE id")) {
			return runs.filter((row) => row.id === Number(params[0]));
		}
		if (compact.startsWith("SELECT * FROM sarathee_pay_run WHERE salary_slip")) {
			return runs.filter((row) => row.salary_slip === params[0]);
		}
		if (compact.startsWith("INSERT INTO sarathee_pay_run") && compact.includes("Pending Approval")) {
			const id = nextId++;
			runs.push({
				id, idempotency_key: params[0], employee_id: params[1], preparer: params[2], approver: null,
				gross: params[3], employee_epf: params[4], net_pay: params[5], employer_epf: params[6], etf: params[7],
				status: "Pending Approval", salary_slip: null, journal_entry: null, absorbed: 0,
			});
			return { insertId: id };
		}
		if (compact.startsWith("UPDATE sarathee_pay_run SET status")) {
			const row = runs.find((item) => item.id === Number(params[3]));
			row.status = "Posted";
			row.approver = params[0];
			row.salary_slip = params[1];
			row.journal_entry = params[2];
			return [];
		}
		if (compact.startsWith("INSERT INTO sarathee_gl_entry") && compact.includes("Salaries")) {
			gl.push(params[0]);
			return { insertId: gl.length };
		}
		if (compact.includes("GROUP BY warehouse")) {
			return [
				{ warehouse: FACTORY, qty: stock.factory_qty, value_lkr: stock.factory_value },
				{ warehouse: "Wholesale Shop 1", qty: stock.shop_qty, value_lkr: 11340 },
			];
		}
		if (compact.startsWith("SELECT COUNT")) return [{ n: stock.stock_rows }];
		if (compact.startsWith("INSERT INTO sarathee_pay_run")) {
			const id = nextId++;
			runs.push({
				id, idempotency_key: params[0], employee_id: "LABOUR", preparer: params[1], approver: params[2],
				gross: params[3], employee_epf: 0, net_pay: params[4], employer_epf: 0, etf: 0,
				status: "Posted", salary_slip: null, journal_entry: params[5], absorbed: 1,
			});
			return { insertId: id };
		}
		if (compact.includes("Conversion Labour")) {
			gl.push("labour");
			return { insertId: gl.length };
		}
		throw new Error(`unexpected sql: ${compact}`);
	}
	return { ...methods(async (sql, params) => query(sql, params)), async ensure() {} };
}
