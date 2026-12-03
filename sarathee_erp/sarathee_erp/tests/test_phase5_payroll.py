"""Phase 5: attendance, pay, statutory snapshots, and the books around the existing sales."""

import uuid

import frappe
from frappe.auth import CookieManager, LoginManager
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, today
from frappe.utils import set_request

from sarathee_erp.api import approve_payroll, approve_petty_cash, close_overnight_shift, collect_payment
from sarathee_erp.api import correct_missed_punch, csv_template, customer_ageing, download_payslip
from sarathee_erp.api import import_attendance_csv, import_customers, lock_period, mark_open_punch, match_bank, my_attendance
from sarathee_erp.api import owner_screen, pay_absorbed_labour, post_journal, prepare_payroll, preview_apit
from sarathee_erp.api import preview_import, punch, receive_rolls, release_production, request_petty_cash
from sarathee_erp.api import reverse_journal, sales_by_branch, sell_credit, stock_valuation, suspend_user
from sarathee_erp.api import team_attendance, trial_balance
from sarathee_erp.constants import COMPANY, DEV_PASSWORD, SUPPLIER
from sarathee_erp.inventory import _stock_entry
from sarathee_erp.manufacturing import JEANS
from sarathee_erp.payroll import CHECKED_ON
from sarathee_erp.setup import ensure_site, ensure_user, set_password, warehouse_for


class TestPhase5Payroll(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_site()
		cls.factory = warehouse_for("Garment Factory")
		cls.wholesale = warehouse_for("Wholesale Shop 1")
		cls.retail = warehouse_for("Retail Shop")
		cls.other = warehouse_for("Wholesale Shop 2")
		cls.preparer = ensure_user("preparer.phase5@sarathee.test", "Preparer", ["Payroll Preparer"], [cls.factory])
		cls.approver = ensure_user("payapprover.phase5@sarathee.test", "Approver", ["Payroll Approver"], [cls.factory])
		cls.manager = ensure_user("manager.phase5@sarathee.test", "Manager", ["Branch Manager"], [cls.factory])
		cls.admin = ensure_user("users.phase5@sarathee.test", "Admin", ["User Administrator"], [])
		cls.director = ensure_user("director.phase5@sarathee.test", "Director", ["Director"], [cls.factory, cls.wholesale])
		cls.clerk = ensure_user("clerk.phase5@sarathee.test", "Clerk", ["Stock Clerk"], [cls.factory])
		cls.worker_user = ensure_user("worker.phase5@sarathee.test", "Worker", ["Employee"], [cls.factory])
		for user in (cls.preparer, cls.approver, cls.manager, cls.admin, cls.director, cls.clerk, cls.worker_user):
			set_password(user, DEV_PASSWORD)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.flags.sarathee_force_preview_rules = False
		super().tearDown()

	def test_overnight_shift_payroll_and_access(self):
		suffix = uuid.uuid4().hex[:8]
		worker = ensure_user(f"worker.{suffix}@sarathee.test", "Worker", ["Employee"], [self.factory])
		set_password(worker, DEV_PASSWORD)
		employee = self._employee(f"Nadee {suffix}", worker)
		day_number = (int(suffix[:2], 16) % 20) + 1
		start_day = f"2027-04-{day_number:02d}"
		end_day = f"2027-04-{day_number + 1:02d}"
		missed_day = f"2027-05-{(int(suffix[2:4], 16) % 20) + 1:02d}"
		self._sign_in(self.clerk)
		first = punch(employee, f"{start_day} 22:00:00", device=True)
		again = punch(employee, f"{start_day} 22:00:00", device=True)
		self.assertTrue(again["duplicate"])
		self.assertEqual(again["checkin"], first["checkin"])
		with self.assertRaises(frappe.PermissionError):
			prepare_payroll("no-payroll", employee, 100000)
		self._sign_in(self.preparer)
		shift = close_overnight_shift(employee, f"{start_day} 22:00:00", f"{end_day} 06:00:00", branch=self.other)
		self.assertEqual(shift["hours"], 8)
		self.assertEqual(shift["attendance_date"], start_day)
		self.assertEqual(frappe.db.count("Attendance", {"employee": employee, "attendance_date": start_day}), 1)
		duplicate_file = (
			f"employee,attendance_date,branch\n{employee},{missed_day},{self.factory}\n{employee},{missed_day},{self.factory}\n"
		)
		imported = import_attendance_csv(duplicate_file)
		self.assertFalse(imported["posted"])
		self.assertIn("duplicate", imported["errors"][0])
		self.assertEqual(frappe.db.get_value("Attendance", shift["attendance"], "sarathee_branch"), self.other)
		open_day = f"2027-06-{(int(suffix[4:6], 16) % 20) + 1:02d}"
		mark_open_punch(employee, open_day)
		with self.assertRaises(frappe.ValidationError):
			prepare_payroll(f"blocked-{suffix}", employee, 100000, attendance_date=open_day)
		self._sign_in(self.approver)
		correct_missed_punch(employee, open_day, f"{open_day} 17:00:00", "Out time confirmed")
		self._sign_in(self.preparer)
		pending = prepare_payroll(f"run-{suffix}", employee, 100000)
		self.assertEqual(pending["net_pay"], 92000)
		self.assertEqual(pending["employer_cost"], 15000)
		rates = {row["code"]: row for row in pending["rates_snapshot"]["rules"]}
		self.assertEqual(rates["EPF-EMPLOYEE"]["rate"], 8)
		self.assertEqual(rates["EPF-EMPLOYEE"]["amount"], 8000)
		self.assertEqual(rates["EPF-EMPLOYER"]["amount"], 12000)
		self.assertEqual(rates["ETF"]["amount"], 3000)
		self.assertEqual(rates["EPF-EMPLOYEE"]["checked_on"], CHECKED_ON)
		self.assertIn("epf.lk", rates["EPF-EMPLOYEE"]["source_url"])
		self.assertIn("cbsl.gov.lk", rates["EPF-EMPLOYER"]["source_url"])
		self.assertIn("etfb.lk", rates["ETF"]["source_url"])
		self.assertEqual(rates["ETF"]["employer_cost"], 1)
		self.assertEqual(rates["EPF-EMPLOYER"]["employer_cost"], 1)
		with self.assertRaises(frappe.PermissionError):
			approve_payroll(f"run-{suffix}", pending["name"])
		frappe.flags.sarathee_force_preview_rules = True
		with self.assertRaises(frappe.ValidationError):
			prepare_payroll("preview-run", employee, 100000)
		frappe.flags.sarathee_force_preview_rules = False
		preview = preview_apit(200000)
		self.assertEqual(preview["status"], "Preview")
		self.assertEqual(preview["tax"], 3000)
		self._sign_in(self.approver)
		posted = approve_payroll(f"approve-{suffix}", pending["name"])
		self.assertEqual(posted["status"], "Posted")
		self.assertNotEqual(posted["preparer"], posted["approver"])
		gl_count = self._gl_count(posted["journal_entry"])
		again_post = approve_payroll(f"approve-{suffix}", pending["name"])
		self.assertTrue(again_post["duplicate"])
		self.assertEqual(self._gl_count(posted["journal_entry"]), gl_count)
		slip = frappe.get_doc("Salary Slip", posted["salary_slip"])
		self.assertEqual(flt(slip.earnings[0].amount, 2), 100000)
		self.assertEqual(flt(slip.deductions[0].amount, 2), 8000)
		self._sign_in(worker)
		own = my_attendance()
		self.assertTrue(all(row.employee == employee for row in own))
		downloaded = download_payslip(posted["salary_slip"])
		self.assertEqual(downloaded["employee"], employee)
		self._sign_in(self.manager)
		team = team_attendance(self.other)
		self.assertTrue(any(row.employee == employee for row in team))
		with self.assertRaises(frappe.PermissionError):
			download_payslip(posted["salary_slip"])
		self._sign_in(self.admin)
		with self.assertRaises(frappe.PermissionError):
			download_payslip(posted["salary_slip"])
		frappe.set_user("Administrator")
		allocation = frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": employee,
				"leave_type": "Annual Leave",
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"new_leaves_allocated": 14,
				"company": COMPANY,
			}
		)
		allocation.flags.ignore_permissions = True
		allocation.insert(ignore_permissions=True)
		allocation.submit()
		leave = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"naming_series": "HR-LAP-.YYYY.-",
				"employee": employee,
				"leave_type": "Annual Leave",
				"company": COMPANY,
				"from_date": "2026-12-10",
				"to_date": "2026-12-10",
				"posting_date": today(),
				"status": "Approved",
			}
		)
		leave.flags.ignore_permissions = True
		leave.insert(ignore_permissions=True)
		leave.submit()
		self.assertEqual(leave.docstatus, 1)
		self.assertEqual(flt(leave.total_leave_days), 1)

	def test_absorbed_labour_is_not_costed_again(self):
		suffix = uuid.uuid4().hex[:8]
		self._sign_in(self.clerk)
		receive_rolls(
			idempotency_key=f"pay-fabric-{suffix}",
			supplier=SUPPLIER,
			warehouse=self.factory,
			rolls=[{"roll_id": f"L{suffix}A", "length_yards": 60}, {"roll_id": f"L{suffix}B", "length_yards": 40}],
			rate_per_yard_usd=2,
			exchange_rate=300,
			freight_lkr=6000,
			company=COMPANY,
		)
		supervisor = ensure_user(f"sup.{suffix}@sarathee.test", "Sup", ["Production Supervisor"], [self.factory])
		set_password(supervisor, DEV_PASSWORD)
		operator = ensure_user(f"op.{suffix}@sarathee.test", "Op", ["Operator"], [self.factory])
		set_password(operator, DEV_PASSWORD)
		self._sign_in(supervisor)
		released = release_production(
			f"pay-make-{suffix}",
			self.factory,
			[{"roll_id": f"L{suffix}A", "qty": 30}, {"roll_id": f"L{suffix}B", "qty": 10}],
			qty=20,
			operator=operator,
			labour_source_id=f"LAB-{suffix}",
		)
		before_qty = self._batch_qty(released["finished_batch"], self.factory)
		before_value = self._batch_value(released["finished_batch"])
		self._sign_in(self.approver)
		paid = pay_absorbed_labour(f"wage-{suffix}", f"LAB-{suffix}")
		self.assertEqual(paid["gross"], 2000)
		self.assertEqual(self._batch_qty(released["finished_batch"], self.factory), before_qty)
		self.assertEqual(self._batch_value(released["finished_batch"]), before_value)
		self.assertEqual(self._sle_count(paid["journal_entry"]), 0)
		gl = self._gl([paid["journal_entry"]])
		labour = self._account("Conversion Labour")
		bank = self._account("Sarathee Bank")
		self.assertEqual(flt(gl[labour].debit, 2), 2000)
		self.assertEqual(flt(gl[bank].credit, 2), 2000)
		self.assertEqual(flt(frappe.db.get_value("Production Release", released["name"], "labour_cost"), 2), 2000)
		again = pay_absorbed_labour(f"wage-{suffix}", f"LAB-{suffix}")
		self.assertTrue(again["duplicate"])

	def test_finance_reports_do_not_change_the_acceptance_figures(self):
		suffix = uuid.uuid4().hex[:8]
		batch = self._seed(self.wholesale, 2, suffix)
		seller = ensure_user(f"seller.{suffix}@sarathee.test", "Seller", ["Wholesale Seller"], [self.wholesale])
		set_password(seller, DEV_PASSWORD)
		self._sign_in(seller)
		sold = sell_credit(
			f"age-{suffix}",
			self.wholesale,
			f"Age {suffix}",
			[{"item_code": JEANS, "qty": 1, "rate": 13500, "batch_no": batch}],
		)
		paid = collect_payment(f"age-pay-{suffix}", sold["name"], 10000)
		self.assertEqual(paid["outstanding"], 3500)
		matched = match_bank(paid["payment_entry"], 10000)
		self.assertTrue(matched["matched"])
		self.assertEqual(matched["amount"], 10000)
		ageing = customer_ageing()
		row = next(item for item in ageing if item["invoice"] == sold["sales_invoice"])
		self.assertEqual(row["outstanding"], 3500)
		books = trial_balance()
		self.assertTrue(books["balanced"])
		self.assertEqual(books["debit"], books["credit"])
		branches = sales_by_branch()
		self.assertTrue(any(item["warehouse"] == self.wholesale and item["amount"] >= 13500 for item in branches))
		self.assertTrue(stock_valuation())
		self._sign_in(self.director)
		screen = owner_screen()
		self.assertTrue(any(item["invoice"] == sold["sales_invoice"] and item["outstanding"] == 3500 for item in screen["who_owes"]))
		self.assertTrue(screen["cash_reconciled"])
		self.assertTrue(screen["sales_by_branch"])
		self._sign_in(self.preparer)
		expense = self._account("Wage Expense")
		cash = self._account("Cash")
		request = request_petty_cash(f"petty-{suffix}", 250, expense)
		with self.assertRaises(frappe.PermissionError):
			approve_petty_cash(request["name"])
		self._sign_in(self.director)
		approved = approve_petty_cash(request["name"])
		self.assertEqual(approved["status"], "Posted")
		self.assertNotEqual(approved["requester"], approved["approver"])
		with self.assertRaises(frappe.ValidationError):
			post_journal([{"account": expense, "debit_in_account_currency": 100}], "Unbalanced")
		posted = post_journal(
			[
				{"account": expense, "debit_in_account_currency": 100},
				{"account": cash, "credit_in_account_currency": 100},
			],
			"Balanced",
		)
		with self.assertRaises(frappe.ValidationError):
			reverse_journal(posted["name"], "")
		reversed_entry = reverse_journal(posted["name"], "Wrong account")
		self.assertEqual(reversed_entry["original_docstatus"], 1)
		self.assertNotEqual(reversed_entry["reversal"], posted["name"])
		lock_period("2026-01-01", "2026-01-31")
		frappe.set_user("Administrator")
		customer = frappe.db.get_value("Customer", {"customer_name": f"Age {suffix}"}, "name")
		backdated = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"customer": customer,
				"company": COMPANY,
				"set_posting_time": 1,
				"posting_date": "2026-01-15",
				"currency": "LKR",
				"items": [
					{
						"item_code": JEANS,
						"qty": 1,
						"rate": 2700,
						"warehouse": self.wholesale,
						"income_account": self._account("Sales"),
						"cost_center": frappe.db.get_value("Company", COMPANY, "cost_center"),
					}
				],
			}
		)
		with self.assertRaises(frappe.ValidationError) as locked:
			backdated.insert(ignore_permissions=True)
		self.assertIn("closed", str(locked.exception).lower())
		asset = self._machine(suffix)
		self.assertEqual(asset.doctype, "Asset")
		self.assertEqual(flt(asset.gross_purchase_amount), 50000)
		self._sign_in(self.admin)
		staff = ensure_user(f"suspend.{suffix}@sarathee.test", "Suspend", ["Stock Clerk"], [self.factory])
		set_password(staff, DEV_PASSWORD)
		self._sign_in(staff)
		self._sign_in(self.admin)
		suspend_user(staff)
		with self.assertRaises(frappe.AuthenticationError):
			self._sign_in(staff)
		self.assertEqual(frappe.db.get_value("User", staff, "enabled"), 0)

	def test_opening_import_rejects_a_duplicate_customer(self):
		self._sign_in(self.director)
		template = csv_template("customers")
		self.assertIn("customer_code", template["csv"])
		for kind in ("products", "barcodes", "rolls", "opening_stock", "suppliers", "employees", "outstanding_invoices", "opening_balances"):
			self.assertTrue(csv_template(kind)["columns"])
		suffix = uuid.uuid4().hex[:6]
		first = f"C{suffix}A"
		second = f"C{suffix}B"
		content = f"customer_code,customer_name\n{first},Alpha\n{first},Alpha again\n"
		preview = preview_import("customers", content, "Sarathee Opening")
		self.assertFalse(preview["posted"])
		self.assertTrue(any("duplicate" in error for error in preview["errors"]))
		gl_before = frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0})
		imported = import_customers(
			f"customer_code,customer_name\n{first},Alpha\n{second},Beta\n", "Sarathee Opening"
		)
		self.assertEqual(len(imported["created"]), 2)
		again = import_customers(f"customer_code,customer_name\n{first},Alpha\n", "Sarathee Opening")
		self.assertFalse(again["posted"])
		self.assertEqual(frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0}), gl_before)
		with self.assertRaises(frappe.ValidationError):
			preview_import("opening_balances", "account,debit,credit\nCash,1,1\n", COMPANY)

	def _employee(self, first_name, user=None):
		frappe.set_user("Administrator")
		if user:
			existing = frappe.db.get_value("Employee", {"user_id": user}, "name")
			if existing:
				return existing
		doc = frappe.get_doc(
			{
				"doctype": "Employee",
				"naming_series": "HR-EMP-",
				"first_name": first_name,
				"gender": "Female",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2026-01-01",
				"status": "Active",
				"company": COMPANY,
				"user_id": user,
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	def _seed(self, warehouse, qty, suffix):
		frappe.set_user("Administrator")
		batch = f"P5-{suffix}"
		if not frappe.db.exists("Batch", batch):
			frappe.get_doc({"doctype": "Batch", "batch_id": batch, "item": JEANS, "use_batchwise_valuation": 1}).insert(
				ignore_permissions=True
			)
		_stock_entry(
			"Material Receipt",
			[{"item_code": JEANS, "qty": qty, "t_warehouse": warehouse, "batch_no": batch, "uom": "Nos", "basic_rate": 1620}],
			None,
			warehouse,
		)
		return batch

	def _sign_in(self, user):
		set_request(method="POST", path="/api/method/sarathee_erp.api.prepare_payroll")
		frappe.local.form_dict = frappe._dict()
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()
		frappe.set_user("Guest")
		login = LoginManager()
		login.authenticate(user=user, pwd=DEV_PASSWORD)
		login.post_login()

	def _batch_qty(self, batch_no, warehouse):
		return flt(
			frappe.db.sql(
				"select ifnull(sum(qty),0) from `tabSerial and Batch Entry` where batch_no=%s and warehouse=%s and ifnull(is_cancelled,0)=0",
				(batch_no, warehouse),
			)[0][0]
		)

	def _batch_value(self, batch_no):
		return flt(
			frappe.db.sql(
				"select ifnull(sum(stock_value_difference),0) from `tabSerial and Batch Entry` where batch_no=%s and ifnull(is_cancelled,0)=0",
				batch_no,
			)[0][0],
			2,
		)

	def _sle_count(self, voucher):
		return frappe.db.count("Stock Ledger Entry", {"voucher_no": voucher, "is_cancelled": 0})

	def _gl(self, vouchers):
		if isinstance(vouchers, str):
			vouchers = [vouchers]
		rows = frappe.db.sql(
			"select account, sum(debit) as debit, sum(credit) as credit from `tabGL Entry` where voucher_no in %s and is_cancelled=0 group by account",
			[tuple(vouchers)],
			as_dict=True,
		)
		return {row.account: row for row in rows}

	def _gl_count(self, voucher):
		return frappe.db.count("GL Entry", {"voucher_no": voucher, "is_cancelled": 0})

	def _machine(self, suffix):
		frappe.set_user("Administrator")
		category = "Sarathee Machines"
		if not frappe.db.exists("Asset Category", category):
			frappe.get_doc(
				{
					"doctype": "Asset Category",
					"asset_category_name": category,
					"accounts": [
						{
							"company_name": COMPANY,
							"fixed_asset_account": "Plants and Machineries - SD",
							"accumulated_depreciation_account": "Accumulated Depreciation - SD",
							"depreciation_expense_account": "Depreciation - SD",
						}
					],
				}
			).insert(ignore_permissions=True)
		item = f"MACHINE-{suffix}"
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item,
				"item_name": item,
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"is_fixed_asset": 1,
				"asset_category": category,
			}
		).insert(ignore_permissions=True)
		if not frappe.db.exists("Location", "Head Office"):
			frappe.get_doc({"doctype": "Location", "location_name": "Head Office"}).insert(ignore_permissions=True)
		asset = frappe.get_doc(
			{
				"doctype": "Asset",
				"item_code": item,
				"asset_name": f"Machine {suffix}",
				"asset_category": category,
				"location": "Head Office",
				"company": COMPANY,
				"purchase_date": today(),
				"available_for_use_date": today(),
				"gross_purchase_amount": 50000,
				"net_purchase_amount": 50000,
				"is_existing_asset": 1,
			}
		)
		asset.insert(ignore_permissions=True)
		return asset

	def _account(self, account_name):
		return frappe.db.get_value("Account", {"company": COMPANY, "account_name": account_name, "is_group": 0})
