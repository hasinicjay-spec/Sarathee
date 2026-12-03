"""Phase 1: an assigned staff user receives two fabric rolls once."""

import uuid

import frappe
from frappe.auth import LoginManager
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, now_datetime

from sarathee_erp.api import receive_rolls
from sarathee_erp.constants import (
	COMPANY,
	COUNTRY,
	CURRENCY,
	DEV_PASSWORD,
	ITEM_CODE,
	LOCATIONS,
	SUPPLIER,
	TIMEZONE,
	UOM,
)
from sarathee_erp.setup import ensure_site, ensure_user, set_password, warehouse_for


class TestPhase1FabricReceipt(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_site()
		retail = warehouse_for("Retail Shop")
		cls.retail = retail
		cls.wholesale = warehouse_for("Wholesale Shop 1")
		cls.clerk = ensure_user(
			"clerk.phase1@sarathee.test",
			"Phase",
			["Stock Clerk"],
			[retail],
			password=DEV_PASSWORD,
		)
		cls.outsider = ensure_user(
			"outsider.phase1@sarathee.test",
			"Outsider",
			[],
			[],
			password=DEV_PASSWORD,
		)
		set_password(cls.clerk, DEV_PASSWORD)
		set_password(cls.outsider, DEV_PASSWORD)
		if not frappe.db.exists("Gender", "Male"):
			frappe.get_doc({"doctype": "Gender", "gender": "Male"}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def test_authorized_receipt_posts_ledgers_once(self):
		self._sign_in(self.clerk)
		key = f"phase1-{uuid.uuid4().hex}"
		roll_60 = f"ROLL-60-{key[-6:]}"
		roll_40 = f"ROLL-40-{key[-6:]}"
		payload = self._payload(key, self.retail, roll_60, roll_40)

		first = receive_rolls(**payload)
		self.assertFalse(first["duplicate"])
		self._assert_economics(first, roll_60, roll_40)

		sle_before = self._open_sle_count(first["purchase_receipt"])
		gl_before = self._open_gl_count([first["purchase_receipt"], first["landed_cost_voucher"]])
		self.assertGreater(sle_before, 0)
		self.assertGreater(gl_before, 0)
		self.assertEqual(self._voucher_stock(first["purchase_receipt"]), (100, 66000))

		second = receive_rolls(**payload)
		self.assertTrue(second["duplicate"])
		self.assertEqual(second["fabric_receipt"], first["fabric_receipt"])
		self.assertEqual(second["purchase_receipt"], first["purchase_receipt"])
		self.assertEqual(second["landed_cost_voucher"], first["landed_cost_voucher"])
		self.assertEqual(self._open_sle_count(first["purchase_receipt"]), sle_before)
		self.assertEqual(
			self._open_gl_count([first["purchase_receipt"], first["landed_cost_voucher"]]),
			gl_before,
		)
		self.assertEqual(frappe.db.count("Fabric Receipt", {"idempotency_key": key}), 1)
		self._assert_audit(first)

	def test_unauthorized_user_and_guest_are_denied(self):
		key = f"denied-{uuid.uuid4().hex}"
		payload = self._payload(key, self.retail, f"NO-{key[-4:]}", f"NO2-{key[-4:]}")
		before = frappe.db.count("Fabric Receipt")

		frappe.set_user(self.outsider)
		with self.assertRaises(frappe.PermissionError) as outsider:
			receive_rolls(**payload)
		self.assertIn("not allowed", str(outsider.exception).lower())

		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			receive_rolls(**payload)

		self.assertEqual(frappe.db.count("Fabric Receipt"), before)

	def test_unassigned_warehouse_is_denied(self):
		self._sign_in(self.clerk)
		key = f"scope-{uuid.uuid4().hex}"
		before = frappe.db.count("Purchase Receipt")
		with self.assertRaises(frappe.PermissionError) as denied:
			receive_rolls(**self._payload(key, self.wholesale, f"W-{key[-4:]}", f"W2-{key[-4:]}"))
		self.assertIn("not assigned", str(denied.exception).lower())
		self.assertEqual(frappe.db.count("Purchase Receipt"), before)
		self.assertFalse(frappe.db.exists("Fabric Receipt", {"idempotency_key": key}))

	def test_employee_record_is_separate_from_login(self):
		self.assertIn("hrms", frappe.get_installed_apps())
		before_users = frappe.db.count("User")
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "Nimal",
				"company": COMPANY,
				"status": "Active",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"naming_series": "HR-EMP-",
			}
		).insert(ignore_permissions=True)
		self.assertFalse(employee.user_id)
		self.assertEqual(frappe.db.count("User"), before_users)
		self.assertFalse(frappe.db.exists("Employee", {"user_id": self.clerk}))

		auto = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "Auto",
				"company": COMPANY,
				"status": "Active",
				"gender": "Male",
				"date_of_birth": "1991-01-01",
				"date_of_joining": "2021-01-01",
				"naming_series": "HR-EMP-",
				"company_email": "auto.employee@sarathee.test",
				"create_user_automatically": 1,
			}
		)
		with self.assertRaises(frappe.PermissionError):
			auto.insert(ignore_permissions=True)
		self.assertFalse(frappe.db.exists("User", "auto.employee@sarathee.test"))

	def test_single_company_locations_currency_and_timezone(self):
		self.assertEqual(frappe.db.count("Company"), 1)
		self.assertEqual(frappe.db.get_value("Company", COMPANY, "default_currency"), CURRENCY)
		self.assertEqual(frappe.db.get_value("Company", COMPANY, "country"), COUNTRY)
		self.assertEqual(frappe.db.get_single_value("System Settings", "time_zone"), TIMEZONE)
		self.assertEqual(frappe.db.get_single_value("System Settings", "country"), COUNTRY)
		self.assertEqual(frappe.db.get_single_value("Global Defaults", "default_currency"), CURRENCY)
		self.assertEqual(frappe.db.get_value("Item", ITEM_CODE, "stock_uom"), UOM)

		settings = frappe.get_single("Sarathee Settings")
		self.assertEqual(settings.operating_company, COMPANY)
		self.assertEqual(cint_check(settings.intercompany_enabled), 0)

		for label in LOCATIONS:
			warehouse = frappe.db.get_value(
				"Warehouse",
				{"warehouse_name": label, "company": COMPANY},
				["name", "is_group"],
				as_dict=True,
			)
			self.assertIsNotNone(warehouse, label)
			self.assertEqual(warehouse.is_group, 0)

		frappe.set_user("users@sarathee.local")
		self.assertTrue(frappe.has_permission("Warehouse", "write"))
		self.assertFalse(frappe.has_permission("Fabric Receipt", "submit"))

	def _sign_in(self, user):
		from frappe.auth import CookieManager
		from frappe.utils import set_request

		set_request(method="POST", path="/api/method/sarathee_erp.api.receive_rolls")
		frappe.local.form_dict = frappe._dict()
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()
		frappe.set_user("Guest")
		login_manager = LoginManager()
		frappe.local.login_manager = login_manager
		login_manager.authenticate(user=user, pwd=DEV_PASSWORD)
		login_manager.post_login()
		self.assertEqual(frappe.session.user, user)
		self.assertTrue(frappe.session.sid)
		self.assertNotEqual(frappe.session.sid, "Guest")

	def _payload(self, key, warehouse, roll_60, roll_40):
		return {
			"idempotency_key": key,
			"supplier": SUPPLIER,
			"warehouse": warehouse,
			"rolls": [
				{"roll_id": roll_60, "length_yards": 60},
				{"roll_id": roll_40, "length_yards": 40},
			],
			"rate_per_yard_usd": 2,
			"exchange_rate": 300,
			"freight_lkr": 6000,
			"company": COMPANY,
		}

	def _assert_economics(self, result, roll_60, roll_40):
		self.assertEqual(flt(result["exchange_rate"]), 300)
		self.assertEqual(flt(result["rate_per_yard_usd"]), 2)
		self.assertEqual(flt(result["freight_lkr"], 2), 6000)
		self.assertEqual(flt(result["material_value_lkr"], 2), 60000)

		receipt = frappe.get_doc("Purchase Receipt", result["purchase_receipt"])
		self.assertEqual(receipt.currency, "USD")
		self.assertEqual(flt(receipt.conversion_rate), 300)
		self.assertEqual(flt(receipt.base_grand_total, 2), 60000)
		self.assertEqual(receipt.docstatus, 1)

		landed = frappe.get_doc("Landed Cost Voucher", result["landed_cost_voucher"])
		self.assertEqual(landed.distribute_charges_based_on, "Qty")
		self.assertEqual(flt(landed.total_taxes_and_charges, 2), 6000)
		self.assertEqual(landed.docstatus, 1)

		by_id = {row["roll_id"]: row for row in result["rolls"]}
		self.assertEqual(flt(by_id[roll_60]["original_length"]), 60)
		self.assertEqual(flt(by_id[roll_40]["original_length"]), 40)
		self.assertEqual(flt(by_id[roll_60]["remaining_length"]), 60)
		self.assertEqual(flt(by_id[roll_40]["remaining_length"]), 40)
		self.assertEqual(by_id[roll_60]["supplier"], SUPPLIER)
		self.assertEqual(by_id[roll_60]["warehouse"], self.retail)
		self.assertEqual(by_id[roll_60]["uom"], UOM)
		self.assertEqual(flt(by_id[roll_60]["cost"], 2), 39600)
		self.assertEqual(flt(by_id[roll_40]["cost"], 2), 26400)
		self.assertEqual(flt(by_id[roll_60]["cost_per_yard"], 2), 660)
		self.assertEqual(flt(by_id[roll_40]["cost_per_yard"], 2), 660)

		self.assertEqual(self._batch_qty_value(roll_60), (60, 39600))
		self.assertEqual(self._batch_qty_value(roll_40), (40, 26400))

		accounts = self._gl_totals([result["purchase_receipt"], result["landed_cost_voucher"]])
		stock = _account("Stock In Hand", "Stock")
		received = _account(account_type="Stock Received But Not Billed")
		freight = _account("Freight and Forwarding Charges")
		self.assertEqual(flt(accounts[stock]["debit"], 2), 66000)
		self.assertEqual(flt(accounts[received]["credit"], 2), 60000)
		self.assertEqual(flt(accounts[freight]["credit"], 2), 6000)
		debit = sum(flt(row["debit"]) for row in accounts.values())
		credit = sum(flt(row["credit"]) for row in accounts.values())
		self.assertEqual(flt(debit, 2), flt(credit, 2))

	def _assert_audit(self, result):
		audit = result["audit_log"]
		self.assertEqual(audit["actor"], self.clerk)
		self.assertEqual(audit["action"], "Received")
		self.assertIsNotNone(audit["acted_on"])
		acted_on = frappe.utils.get_datetime(audit["acted_on"])
		self.assertLess(abs((now_datetime() - acted_on).total_seconds()), 600)

		log = frappe.get_doc("Fabric Receipt Audit Log", audit["name"])
		frappe.set_user("Administrator")
		log.action = "Tampered"
		with self.assertRaises(frappe.PermissionError):
			log.save()
		with self.assertRaises(frappe.PermissionError):
			log.delete()

		frappe.set_user(self.clerk)
		fresh = frappe.get_doc("Fabric Receipt Audit Log", audit["name"])
		with self.assertRaises(frappe.PermissionError):
			fresh.action = "Tampered"
			fresh.save()
		with self.assertRaises(frappe.PermissionError):
			fresh.delete()
		self.assertEqual(frappe.db.get_value("Fabric Receipt Audit Log", audit["name"], "action"), "Received")

	def _batch_qty_value(self, batch_no):
		row = frappe.db.sql(
			"""
			select ifnull(sum(qty), 0) as qty,
			       ifnull(sum(stock_value_difference), 0) as value
			from `tabSerial and Batch Entry`
			where batch_no = %s and ifnull(is_cancelled, 0) = 0
			""",
			batch_no,
			as_dict=True,
		)[0]
		return flt(row.qty), flt(row.value, 2)

	def _voucher_stock(self, voucher_no):
		row = frappe.db.sql(
			"""
			select ifnull(sum(actual_qty), 0) as qty,
			       ifnull(sum(stock_value_difference), 0) as value
			from `tabStock Ledger Entry`
			where voucher_no = %s and is_cancelled = 0
			""",
			voucher_no,
			as_dict=True,
		)[0]
		return flt(row.qty), flt(row.value, 2)

	def _open_sle_count(self, voucher_no):
		return frappe.db.count(
			"Stock Ledger Entry",
			{"voucher_no": voucher_no, "is_cancelled": 0},
		)

	def _open_gl_count(self, vouchers):
		vouchers = [name for name in vouchers if name]
		return frappe.db.count(
			"GL Entry",
			{"voucher_no": ["in", vouchers], "is_cancelled": 0},
		)

	def _gl_totals(self, vouchers):
		rows = frappe.db.sql(
			"""
			select account, sum(debit) as debit, sum(credit) as credit
			from `tabGL Entry`
			where voucher_no in %s and is_cancelled = 0
			group by account
			""",
			[tuple(name for name in vouchers if name)],
			as_dict=True,
		)
		return {row.account: row for row in rows}


def _account(account_name=None, account_type=None):
	filters = {"company": COMPANY, "is_group": 0}
	if account_name:
		filters["account_name"] = account_name
	if account_type:
		filters["account_type"] = account_type
	return frappe.db.get_value("Account", filters)


def cint_check(value):
	return int(value or 0)
