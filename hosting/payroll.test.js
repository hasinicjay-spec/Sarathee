import assert from "node:assert/strict";
import test from "node:test";

import {
	approvePayroll,
	closeOvernightShift,
	createMemoryPayroll,
	downloadPayslip,
	payAbsorbedLabour,
	preparePayroll,
	previewApit,
	punch,
} from "./payroll.js";

const preparer = { email: "preparer@sarathee.local" };
const approver = { email: "payapprover@sarathee.local" };
const nadee = { email: "nadee@sarathee.local" };
const clerk = { email: "clerk@sarathee.local" };

test("an overnight Colombo shift is one attendance and a repeated punch is ignored", async () => {
	const books = createMemoryPayroll();
	const first = await punch(books, clerk, { employee: "EMP-1", log_time: "2026-12-10 22:00:00" });
	const again = await punch(books, clerk, { employee: "EMP-1", log_time: "2026-12-10 22:00:00" });
	assert.equal(again.duplicate, true);
	assert.equal(again.checkin, first.checkin);
	const shift = await closeOvernightShift(books, preparer, {
		employee: "EMP-1",
		start: "2026-12-10 22:00:00",
		end: "2026-12-11 06:00:00",
		branch: "Garment Factory",
	});
	assert.equal(shift.duplicate, false);
	assert.equal(shift.hours, 8);
	assert.equal(shift.attendance_date, "2026-12-10");
	const repeat = await closeOvernightShift(books, preparer, {
		employee: "EMP-1",
		start: "2026-12-10 22:00:00",
		end: "2026-12-11 06:00:00",
	});
	assert.equal(repeat.duplicate, true);
	assert.equal(repeat.attendance_date, "2026-12-10");
});

test("payroll posts once with EPF and ETF, and APIT cannot be posted", async () => {
	const books = createMemoryPayroll();
	await assert.rejects(preparePayroll(books, clerk, { idempotency_key: "no", employee: "EMP-1", gross: 100000 }), /cannot prepare/);
	const pending = await preparePayroll(books, preparer, { idempotency_key: "run-1", employee: "EMP-1", gross: 100000 });
	assert.equal(pending.employee_epf, 8000);
	assert.equal(pending.net_pay, 92000);
	assert.equal(pending.employer_epf, 12000);
	assert.equal(pending.etf, 3000);
	assert.equal(pending.employer_cost, 15000);
	assert.equal(pending.net_pay, pending.gross - pending.employee_epf);
	await assert.rejects(approvePayroll(books, preparer, { payroll_run: pending.name }), /cannot approve their own run|cannot approve payroll/);
	await assert.rejects(preparePayroll(books, preparer, { idempotency_key: "apit", employee: "EMP-1", gross: 100000, use_apit: true }), /APIT/);
	const preview = previewApit(200000);
	assert.equal(preview.status, "Preview");
	assert.equal(preview.tax, 3000);
	const posted = await approvePayroll(books, approver, { idempotency_key: "approve-1", payroll_run: pending.name });
	assert.equal(posted.status, "Posted");
	assert.notEqual(posted.preparer, posted.approver);
	const retry = await approvePayroll(books, approver, { payroll_run: pending.name });
	assert.equal(retry.duplicate, true);
	assert.equal(retry.net_pay, 92000);
	const own = await downloadPayslip(books, nadee, posted.salary_slip);
	assert.equal(own.employee, "EMP-1");
	assert.equal(own.net_pay, 92000);
	await assert.rejects(downloadPayslip(books, clerk, posted.salary_slip), /cannot download/);
});

test("absorbed jeans labour is paid without changing stock", async () => {
	const books = createMemoryPayroll();
	const paid = await payAbsorbedLabour(books, approver, { idempotency_key: "wage-1", work_order: "WO-1" });
	assert.equal(paid.gross, 2000);
	assert.equal(paid.stock_unchanged, true);
	assert.equal(paid.factory_qty, 8);
	assert.equal(paid.shop_qty, 7);
	const again = await payAbsorbedLabour(books, approver, { idempotency_key: "wage-1", work_order: "WO-1" });
	assert.equal(again.duplicate, true);
	assert.equal(again.factory_qty, 8);
});
