"""Attendance and pay. Statutory rules post only after an official check."""

import csv
import io
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import flt, get_datetime, getdate, nowdate, today

from sarathee_erp.access import as_system, require_user
from sarathee_erp.constants import COMPANY, CURRENCY

CHECKED_ON = "2026-12-03"
PAYROLL_ROLES = ("Payroll Preparer", "Payroll Approver", "Director")
APPROVER_ROLES = ("Payroll Approver", "Director")

# Checked on 3 December 2026 against the pages named on each rule.
# APIT is not activated: Inland Revenue (Amendment) Act No. 11 of 2026 is listed
# on the IRD page and this check could not confirm that Table 01 is unchanged for
# a December 2026 pay period.
RULES = (
	{
		"code": "EPF-EMPLOYEE",
		"title": "Employee EPF",
		"rate": 8,
		"kind": "deduction",
		"status": "Active",
		"employer_cost": 0,
		"source_url": "https://epf.lk/?page_id=811",
		"checked_on": CHECKED_ON,
		"note": "8% of total monthly earnings, deducted from pay. Central Bank also states the employee minimum is 8%.",
	},
	{
		"code": "EPF-EMPLOYER",
		"title": "Employer EPF",
		"rate": 12,
		"kind": "employer",
		"status": "Active",
		"employer_cost": 1,
		"source_url": "https://www.cbsl.gov.lk/en/employees-provident-fund",
		"checked_on": CHECKED_ON,
		"note": "12% of monthly gross earnings, paid by the employer. Not a deduction from net pay.",
	},
	{
		"code": "ETF",
		"title": "ETF",
		"rate": 3,
		"kind": "employer",
		"status": "Active",
		"employer_cost": 1,
		"source_url": "https://etfb.lk/employers-faq/",
		"checked_on": CHECKED_ON,
		"note": "3% of total monthly earnings, paid by the employer. The ETF Board says it must not be deducted from earnings.",
	},
	{
		"code": "APIT",
		"title": "APIT Table 01",
		"rate": 0,
		"kind": "deduction",
		"status": "Preview",
		"employer_cost": 0,
		"source_url": "https://www.ird.gov.lk/en/publications/APIT_Tax_Tables/2025-2026/Table%20-%201/02.%20APIT_2526_Table_01_Text.pdf",
		"checked_on": CHECKED_ON,
		"note": "2025/2026 Table 01 was read. The IRD index says later years keep it unless replaced. Act No. 11 of 2026 is listed on the APIT page and was not confirmed against December 2026, so this rule stays in preview.",
	},
)


def ensure_payroll():
	_ensure_roles()
	_ensure_gender()
	_ensure_holidays()
	_ensure_leave_type()
	_ensure_accounts()
	_ensure_rules()
	_ensure_salary_structure()
	_ensure_branch_field()
	from sarathee_erp.setup import _perm

	read = {"read": 1, "report": 1, "print": 1, "export": 1}
	for role in ("Payroll Preparer", "Payroll Approver", "Director"):
		_perm("Salary Slip", role, read)
		_perm("Attendance", role, read)
		_perm("Payroll Entry", role, read)
	_perm("Salary Slip", "Employee", {"read": 1, "print": 1})
	_perm("Attendance", "Employee", {"read": 1})
	_perm("Attendance", "Branch Manager", read)
	frappe.clear_cache()


def punch(employee, log_time, branch=None, device=False):
	"""Record one punch. A shared device may punch without a payroll role."""
	user = require_user()
	if not device and not _can_see_attendance(user, employee):
		frappe.throw(_("You cannot record attendance for this employee."), frappe.PermissionError)
	when = get_datetime(log_time)
	existing = frappe.db.get_value("Employee Checkin", {"employee": employee, "time": when}, "name")
	if existing:
		return {"duplicate": True, "checkin": existing, "employee": employee}
	checkin = frappe.get_doc({"doctype": "Employee Checkin", "employee": employee, "time": when, "log_type": "IN"})
	if branch:
		# Stored on the checkin device id so the branch day is not lost.
		checkin.device_id = branch
	checkin.insert(ignore_permissions=True)
	return {"duplicate": False, "checkin": checkin.name, "employee": employee, "branch": branch}


def close_overnight_shift(employee, start, end, branch=None):
	"""22:00 to 06:00 in Asia/Colombo is one shift on the start date."""
	require_user()
	start_at = get_datetime(start)
	end_at = get_datetime(end)
	hours = (end_at - start_at).total_seconds() / 3600
	if hours <= 0 or hours > 16:
		frappe.throw(_("This is not a single shift."))
	attendance_date = getdate(start_at)
	existing = frappe.db.get_value(
		"Attendance", {"employee": employee, "attendance_date": attendance_date, "docstatus": ("<", 2)}, "name"
	)
	if existing:
		return {"duplicate": True, "attendance": existing, "hours": hours, "attendance_date": str(attendance_date)}
	_mark_present(employee, attendance_date, branch, hours)
	name = frappe.db.get_value("Attendance", {"employee": employee, "attendance_date": attendance_date}, "name")
	return {"duplicate": False, "attendance": name, "hours": hours, "attendance_date": str(attendance_date), "branch": branch}


def correct_missed_punch(employee, attendance_date, out_time, approver_note):
	"""A different user fills a missing out-time. The worker who missed it cannot approve it."""
	user = require_user()
	attendance = frappe.get_doc(
		"Attendance", {"employee": employee, "attendance_date": attendance_date, "docstatus": ("<", 2)}
	)
	owner = attendance.owner
	if user == owner or user == frappe.db.get_value("Employee", employee, "user_id"):
		frappe.throw(_("Someone else has to approve this punch correction."), frappe.PermissionError)
	if "Payroll Approver" not in set(frappe.get_roles(user)) and "Director" not in set(frappe.get_roles(user)):
		frappe.throw(_("You cannot approve a punch correction."), frappe.PermissionError)
	attendance.db_set("status", "Present")
	attendance.db_set("sarathee_branch", approver_note or out_time)
	return {"attendance": attendance.name, "approved_by": user, "out_time": out_time}


def mark_open_punch(employee, attendance_date):
	"""A shift with no out-time. Payroll must not run until it is corrected."""
	_require_payroll(write=True)
	return _mark_present(employee, attendance_date, None, None, incomplete=True)


def import_attendance_csv(content):
	"""Reject a duplicate employee/date row and report it. Nothing is posted when a file has an error."""
	_require_payroll(write=True)
	reader = csv.DictReader(io.StringIO(content))
	seen = set()
	errors = []
	ready = []
	for index, row in enumerate(reader, start=2):
		employee = (row.get("employee") or "").strip()
		day = (row.get("attendance_date") or "").strip()
		key = (employee, day)
		if not employee or not day:
			errors.append(f"Row {index}: employee and attendance_date are required.")
			continue
		if key in seen or frappe.db.exists("Attendance", {"employee": employee, "attendance_date": day, "docstatus": ("<", 2)}):
			errors.append(f"Row {index}: duplicate attendance for {employee} on {day}.")
			continue
		seen.add(key)
		ready.append(row)
	if errors:
		return {"posted": False, "errors": errors, "created": []}
	created = []
	for row in ready:
		created.append(_mark_present(row["employee"], row["attendance_date"], row.get("branch"), 8))
	return {"posted": True, "errors": [], "created": created}


def prepare_payroll(idempotency_key, employee, gross, attendance_date=None):
	"""A preparer builds the run. They cannot approve it."""
	user = _require_payroll(write=True)
	if "Payroll Approver" in set(frappe.get_roles(user)) and "Payroll Preparer" not in set(frappe.get_roles(user)):
		pass
	key = (idempotency_key or "").strip()
	existing = frappe.db.get_value("Payroll Run", {"idempotency_key": key}, "name")
	if existing:
		return _run_result(existing, duplicate=True)
	if attendance_date and not _shift_is_complete(employee, attendance_date):
		frappe.throw(_("A missed punch is still open. Payroll is blocked until another user approves the correction."))
	preview = [rule["code"] for rule in RULES if rule["status"] != "Active"]
	if preview and frappe.flags.get("sarathee_force_preview_rules"):
		frappe.throw(_("Preview rules cannot be posted: {0}.").format(", ".join(preview)))
	snapshot = _snapshot(gross)
	run = frappe.get_doc(
		{
			"doctype": "Payroll Run",
			"idempotency_key": key,
			"company": COMPANY,
			"employee": employee,
			"preparer": user,
			"gross": flt(gross),
			"net_pay": snapshot["net_pay"],
			"employer_cost": snapshot["employer_cost"],
			"rates_snapshot": frappe.as_json(snapshot),
			"status": "Pending Approval",
		}
	)
	run.insert(ignore_permissions=True)
	return _run_result(run.name, duplicate=False)


def approve_payroll(idempotency_key, payroll_run):
	"""A second person posts the run once."""
	user = require_user()
	if not set(frappe.get_roles(user)).intersection(APPROVER_ROLES):
		frappe.throw(_("You cannot approve payroll."), frappe.PermissionError)
	run = frappe.get_doc("Payroll Run", payroll_run)
	if run.preparer == user:
		frappe.throw(_("The payroll preparer cannot approve their own run."), frappe.PermissionError)
	if run.status == "Posted":
		return _run_result(run.name, duplicate=True)
	snapshot = frappe.parse_json(run.rates_snapshot)
	for rule in snapshot["rules"]:
		status = frappe.db.get_value("Statutory Rule", {"code": rule["code"]}, "status")
		if status != "Active":
			frappe.throw(_("Preview rules cannot be posted: {0}.").format(rule["code"]))

	def post():
		ensure_payroll()
		slip = _salary_slip(run.employee, snapshot)
		entry = _payroll_entry(run.employee, slip.name)
		journal = _payroll_journal(run.employee, snapshot, slip.name)
		run.approver = user
		run.salary_slip = slip.name
		run.payroll_entry = entry.name
		run.journal_entry = journal.name
		run.status = "Posted"
		run.save(ignore_permissions=True)
		return run.name

	as_system(post)
	return _run_result(payroll_run, duplicate=False)


def pay_absorbed_labour(idempotency_key, labour_source_id):
	"""Pay a wage already absorbed into the jeans. Do not expense it or add it to stock again."""
	_require_payroll(write=False)
	key = (idempotency_key or "").strip()
	existing = frappe.db.get_value("Payroll Run", {"idempotency_key": key}, "name")
	if existing:
		return _run_result(existing, duplicate=True)
	release = frappe.db.get_value(
		"Production Release",
		{"labour_source_id": labour_source_id},
		["name", "labour_cost", "finished_batch"],
		as_dict=True,
	)
	if not release:
		frappe.throw(_("No production labour is stored for {0}.").format(labour_source_id))
	amount = flt(release.labour_cost)

	def post():
		ensure_payroll()
		journal = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"naming_series": "ACC-JV-.YYYY.-",
				"voucher_type": "Journal Entry",
				"posting_date": today(),
				"company": COMPANY,
				"user_remark": f"Pay absorbed labour {labour_source_id} from {release.name}",
				"accounts": [
					{
						"account": _account("Conversion Labour"),
						"debit_in_account_currency": amount,
						"cost_center": _cost_center(),
					},
					{
						"account": _account("Sarathee Bank"),
						"credit_in_account_currency": amount,
						"cost_center": _cost_center(),
					},
				],
			}
		)
		journal.insert(ignore_permissions=True)
		journal.submit()
		run = frappe.get_doc(
			{
				"doctype": "Payroll Run",
				"idempotency_key": key,
				"company": COMPANY,
				"preparer": frappe.session.user,
				"approver": frappe.session.user,
				"journal_entry": journal.name,
				"gross": amount,
				"net_pay": amount,
				"labour_source_id": labour_source_id,
				"status": "Posted",
				"rates_snapshot": frappe.as_json(
					{
						"labour_source_id": labour_source_id,
						"amount": amount,
						"debit_account": "Conversion Labour",
						"credit_account": "Sarathee Bank",
						"stock_account": "Stock In Hand",
					}
				),
			}
		)
		run.insert(ignore_permissions=True)
		return run.name

	name = as_system(post)
	return _run_result(name, duplicate=False)


def preview_apit(monthly_profits):
	"""Table 01 arithmetic for review. This is not posted."""
	require_user()
	profits = flt(monthly_profits)
	if profits <= 150000:
		tax = 0
	elif profits <= 233333:
		tax = profits * 0.06 - 9000
	elif profits <= 275000:
		tax = profits * 0.18 - 37000
	elif profits <= 316667:
		tax = profits * 0.24 - 53500
	elif profits <= 358333:
		tax = profits * 0.30 - 72500
	else:
		tax = profits * 0.36 - 94000
	return {
		"status": "Preview",
		"code": "APIT",
		"monthly_profits": profits,
		"tax": flt(tax, 2),
		"source_url": RULES[3]["source_url"],
		"checked_on": CHECKED_ON,
	}


def download_payslip(salary_slip):
	slip = frappe.get_doc("Salary Slip", salary_slip)
	if not salary_slip_has_permission(slip, ptype="print"):
		frappe.throw(_("You cannot download this payslip."), frappe.PermissionError)
	return {"name": slip.name, "employee": slip.employee, "text": f"Payslip {slip.name} for {slip.employee}"}


def my_attendance():
	user = require_user()
	employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
	if not employee:
		frappe.throw(_("No employee record is linked to this login."), frappe.PermissionError)
	return frappe.get_all(
		"Attendance",
		filters={"employee": employee, "docstatus": ("<", 2)},
		fields=["name", "employee", "attendance_date", "status"],
		ignore_permissions=True,
	)


def team_attendance(branch):
	user = require_user()
	if "Branch Manager" not in set(frappe.get_roles(user)) and "Director" not in set(frappe.get_roles(user)):
		frappe.throw(_("You cannot view team attendance."), frappe.PermissionError)
	return frappe.get_all(
		"Attendance",
		filters={"sarathee_branch": branch, "docstatus": ("<", 2)},
		fields=["name", "employee", "attendance_date", "status", "sarathee_branch"],
		ignore_permissions=True,
	)


def salary_slip_has_permission(doc, ptype="read", user=None, debug=False):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	roles = set(frappe.get_roles(user))
	if roles.intersection(("Payroll Preparer", "Payroll Approver", "Director")):
		return True
	employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")
	return employee_user == user


def suspend_user(email):
	actor = require_user()
	if "User Administrator" not in set(frappe.get_roles(actor)) and "Director" not in set(frappe.get_roles(actor)):
		frappe.throw(_("You cannot suspend a user."), frappe.PermissionError)
	user = frappe.get_doc("User", email)
	user.enabled = 0
	user.save(ignore_permissions=True)
	frappe.db.sql("delete from `tabSessions` where user=%s", email)
	return {"user": email, "enabled": 0}


def _snapshot(gross):
	gross = flt(gross)
	rules = []
	deductions = 0
	employer = 0
	for rule in RULES:
		if rule["status"] != "Active":
			continue
		amount = flt(gross * flt(rule["rate"]) / 100, 2)
		rules.append({**rule, "amount": amount})
		if rule["employer_cost"]:
			employer += amount
		else:
			deductions += amount
	return {
		"gross": gross,
		"deductions": deductions,
		"net_pay": flt(gross - deductions, 2),
		"employer_cost": employer,
		"rules": rules,
		"checked_on": CHECKED_ON,
	}


def _salary_slip(employee, snapshot):
	_assign_structure(employee, snapshot["gross"])
	slip = frappe.get_doc(
		{
			"doctype": "Salary Slip",
			"employee": employee,
			"employee_name": frappe.db.get_value("Employee", employee, "employee_name"),
			"company": COMPANY,
			"posting_date": today(),
			"currency": CURRENCY,
			"exchange_rate": 1,
			"salary_structure": "Sarathee Monthly",
			"payroll_frequency": "Monthly",
			"start_date": getdate(today()).replace(day=1),
			"end_date": today(),
			"total_working_days": 1,
			"payment_days": 1,
			"earnings": [{"salary_component": "Basic", "amount": snapshot["gross"]}],
			"deductions": [
				{"salary_component": rule["code"], "amount": rule["amount"]}
				for rule in snapshot["rules"]
				if not rule["employer_cost"]
			],
		}
	)
	slip.flags.ignore_permissions = True
	slip.flags.ignore_mandatory = True
	slip.insert(ignore_permissions=True)
	return slip


def _assign_structure(employee, base):
	if frappe.db.exists(
		"Salary Structure Assignment",
		{"employee": employee, "salary_structure": "Sarathee Monthly", "docstatus": 1},
	):
		return
	assignment = frappe.get_doc(
		{
			"doctype": "Salary Structure Assignment",
			"employee": employee,
			"salary_structure": "Sarathee Monthly",
			"from_date": frappe.db.get_value("Employee", employee, "date_of_joining") or today(),
			"company": COMPANY,
			"currency": CURRENCY,
			"base": base,
		}
	)
	assignment.flags.ignore_permissions = True
	assignment.insert(ignore_permissions=True)
	assignment.submit()


def _payroll_entry(employee, salary_slip):
	entry = frappe.get_doc(
		{
			"doctype": "Payroll Entry",
			"posting_date": today(),
			"company": COMPANY,
			"currency": CURRENCY,
			"exchange_rate": 1,
			"payroll_payable_account": _account("Payroll Payable"),
			"payroll_frequency": "Monthly",
			"start_date": getdate(today()).replace(day=1),
			"end_date": today(),
			"cost_center": _cost_center(),
			"employees": [{"employee": employee}],
		}
	)
	entry.flags.ignore_permissions = True
	entry.flags.ignore_mandatory = True
	entry.insert(ignore_permissions=True)
	return entry


def _payroll_journal(employee, snapshot, salary_slip):
	accounts = [
		{
			"account": _account("Wage Expense"),
			"debit_in_account_currency": snapshot["gross"] + snapshot["employer_cost"],
			"cost_center": _cost_center(),
		}
	]
	if snapshot["deductions"]:
		accounts.append(
			{
				"account": _account("EPF Payable"),
				"credit_in_account_currency": snapshot["deductions"],
				"cost_center": _cost_center(),
			}
		)
	employer_epf = sum(flt(rule["amount"]) for rule in snapshot["rules"] if rule["code"] == "EPF-EMPLOYER")
	etf = sum(flt(rule["amount"]) for rule in snapshot["rules"] if rule["code"] == "ETF")
	if employer_epf:
		accounts.append(
			{
				"account": _account("EPF Payable"),
				"credit_in_account_currency": employer_epf,
				"cost_center": _cost_center(),
			}
		)
	if etf:
		accounts.append(
			{
				"account": _account("ETF Payable"),
				"credit_in_account_currency": etf,
				"cost_center": _cost_center(),
			}
		)
	accounts.append(
		{
			"account": _account("Payroll Payable"),
			"credit_in_account_currency": snapshot["net_pay"],
			"cost_center": _cost_center(),
		}
	)
	journal = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"naming_series": "ACC-JV-.YYYY.-",
			"voucher_type": "Journal Entry",
			"posting_date": today(),
			"company": COMPANY,
			"user_remark": f"Payroll {salary_slip}",
			"accounts": accounts,
		}
	)
	journal.insert(ignore_permissions=True)
	journal.submit()
	return journal


def _mark_present(employee, attendance_date, branch, hours, incomplete=False):
	doc = frappe.get_doc(
		{
			"doctype": "Attendance",
			"naming_series": "HR-ATT-.YYYY.-",
			"employee": employee,
			"employee_name": frappe.db.get_value("Employee", employee, "employee_name"),
			"attendance_date": attendance_date,
			"status": "Present",
			"company": COMPANY,
			"sarathee_branch": "MISSED" if incomplete else (branch or ""),
		}
	)
	if incomplete:
		doc.status = "Absent"
	doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc.name


def _shift_is_complete(employee, attendance_date):
	status = frappe.db.get_value(
		"Attendance",
		{"employee": employee, "attendance_date": attendance_date, "docstatus": 1},
		"sarathee_branch",
	)
	return status != "MISSED"


def _can_see_attendance(user, employee):
	roles = set(frappe.get_roles(user))
	if roles.intersection(PAYROLL_ROLES) or "Branch Manager" in roles:
		return True
	return frappe.db.get_value("Employee", employee, "user_id") == user


def _require_payroll(write=False):
	user = require_user()
	roles = set(frappe.get_roles(user))
	if write and "Payroll Preparer" not in roles and "Director" not in roles:
		frappe.throw(_("You cannot prepare payroll."), frappe.PermissionError)
	if not write and not roles.intersection(APPROVER_ROLES) and "Payroll Preparer" not in roles:
		frappe.throw(_("You cannot open payroll."), frappe.PermissionError)
	return user


def _run_result(name, duplicate):
	doc = frappe.get_doc("Payroll Run", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"status": doc.status,
		"employee": doc.employee,
		"gross": flt(doc.gross, 2),
		"net_pay": flt(doc.net_pay, 2),
		"employer_cost": flt(doc.employer_cost, 2),
		"salary_slip": doc.salary_slip,
		"payroll_entry": doc.payroll_entry,
		"journal_entry": doc.journal_entry,
		"rates_snapshot": frappe.parse_json(doc.rates_snapshot) if doc.rates_snapshot else {},
		"labour_source_id": doc.labour_source_id,
		"preparer": doc.preparer,
		"approver": doc.approver,
	}


def _ensure_roles():
	for role_name in ("Payroll Preparer", "Payroll Approver", "Branch Manager", "Employee"):
		if frappe.db.exists("Role", role_name):
			continue
		frappe.get_doc({"doctype": "Role", "role_name": role_name, "desk_access": 1, "is_custom": 1}).insert(
			ignore_permissions=True
		)


def _ensure_holidays():
	if not frappe.db.exists("Holiday List", "Sarathee 2026"):
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": "Sarathee 2026",
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
			}
		).insert(ignore_permissions=True)
	if frappe.db.get_value("Company", COMPANY, "default_holiday_list") != "Sarathee 2026":
		frappe.db.set_value("Company", COMPANY, "default_holiday_list", "Sarathee 2026")
	assigned = frappe.db.exists(
		"Holiday List Assignment",
		{"assigned_to": COMPANY, "holiday_list": "Sarathee 2026", "docstatus": 1},
	)
	if not assigned:
		assignment = frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"naming_series": "HR-HLA-.YYYY.-",
				"applicable_for": "Company",
				"assigned_to": COMPANY,
				"holiday_list": "Sarathee 2026",
				"from_date": "2026-01-01",
			}
		)
		assignment.insert(ignore_permissions=True)
		assignment.submit()


def _ensure_gender():
	if not frappe.db.exists("Gender", "Female"):
		frappe.get_doc({"doctype": "Gender", "gender": "Female"}).insert(ignore_permissions=True)


def _ensure_leave_type():
	if frappe.db.exists("Leave Type", "Annual Leave"):
		return
	frappe.get_doc({"doctype": "Leave Type", "leave_type_name": "Annual Leave", "max_leaves_allowed": 14}).insert(
		ignore_permissions=True
	)


def _ensure_accounts():
	parent = frappe.db.get_value("Account", {"company": COMPANY, "account_name": "Payroll Payable"}, "parent_account")
	expense_parent = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": "Conversion Labour"}, "parent_account"
	)
	specs = (
		("EPF Payable", parent, "Liability", "Balance Sheet"),
		("ETF Payable", parent, "Liability", "Balance Sheet"),
		("Wage Expense", expense_parent, "Expense", "Profit and Loss"),
	)
	for account_name, account_parent, root, report in specs:
		if not account_parent or frappe.db.exists("Account", {"company": COMPANY, "account_name": account_name}):
			continue
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": account_name,
				"parent_account": account_parent,
				"company": COMPANY,
				"is_group": 0,
				"root_type": root,
				"report_type": report,
			}
		).insert(ignore_permissions=True)


def _ensure_branch_field():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(
		{
			"Attendance": [
				{
					"fieldname": "sarathee_branch",
					"label": "Branch",
					"fieldtype": "Data",
					"insert_after": "status",
				}
			]
		},
		ignore_validate=True,
	)


def _ensure_rules():
	for rule in RULES:
		if frappe.db.exists("Statutory Rule", {"code": rule["code"]}):
			continue
		frappe.get_doc({"doctype": "Statutory Rule", **rule}).insert(ignore_permissions=True)


def _ensure_salary_structure():
	for component, type_ in (("Basic", "Earning"), ("EPF-EMPLOYEE", "Deduction")):
		if frappe.db.exists("Salary Component", component):
			continue
		frappe.get_doc(
			{"doctype": "Salary Component", "salary_component": component, "type": type_, "depends_on_payment_days": 0}
		).insert(ignore_permissions=True)
	if frappe.db.exists("Salary Structure", "Sarathee Monthly"):
		structure = frappe.get_doc("Salary Structure", "Sarathee Monthly")
	else:
		structure = frappe.get_doc(
			{
				"doctype": "Salary Structure",
				"name": "Sarathee Monthly",
				"__newname": "Sarathee Monthly",
				"company": COMPANY,
				"payroll_frequency": "Monthly",
				"is_active": "Yes",
				"currency": CURRENCY,
			}
		)
	structure.earnings = []
	structure.append(
		"earnings",
		{"salary_component": "Basic", "abbr": "B", "amount_based_on_formula": 1, "formula": "base"},
	)
	structure.deductions = []
	structure.append(
		"deductions",
		{
			"salary_component": "EPF-EMPLOYEE",
			"abbr": "EPF",
			"amount_based_on_formula": 1,
			"formula": "base * 0.08",
		},
	)
	if structure.is_new():
		structure.insert(ignore_permissions=True)
	elif structure.docstatus == 0:
		structure.save(ignore_permissions=True)
	if structure.docstatus == 0:
		structure.submit()


def _account(account_name):
	name = frappe.db.get_value("Account", {"company": COMPANY, "account_name": account_name, "is_group": 0})
	if not name:
		frappe.throw(_("Account {0} is missing.").format(account_name))
	return name


def _cost_center():
	return frappe.db.get_value("Company", COMPANY, "cost_center")
