"""Phase 3 acceptance: make jeans from the phase 1 rolls and keep one ledger."""

import uuid

import frappe
from frappe.auth import CookieManager, LoginManager
from frappe.tests import IntegrationTestCase
from frappe.utils import flt
from frappe.utils import set_request

from sarathee_erp.api import bundle_ticket, cost_preview, dispatch_transfer, my_job_cards, outsource_job
from sarathee_erp.api import receive_rolls, receive_transfer, record_operation, release_production
from sarathee_erp.api import schedule_maintenance, trace_finished_batch, trace_roll
from sarathee_erp.constants import COMPANY, DEV_PASSWORD, SUPPLIER
from sarathee_erp.inventory import _stock_entry
from sarathee_erp.manufacturing import JEANS, SCRAP, SECONDS, save_bom_version
from sarathee_erp.setup import ensure_site, ensure_user, set_password, warehouse_for


class TestPhase3Manufacturing(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_site()
		cls.factory = warehouse_for("Garment Factory")
		cls.wholesale = warehouse_for("Wholesale Shop 1")
		cls.retail = warehouse_for("Retail Shop")
		cls.wip = warehouse_for("Work In Progress")
		cls.transit = warehouse_for("Goods In Transit")
		cls.subcontractor = warehouse_for("Subcontractor")
		cls.maker = ensure_user("maker.phase3@sarathee.test", "Maker", ["Stock Clerk"], [cls.factory])
		cls.supervisor = ensure_user(
			"supervisor.phase3@sarathee.test", "Supervisor", ["Production Supervisor"], [cls.factory]
		)
		cls.operator = ensure_user("operator.phase3@sarathee.test", "Operator", ["Operator"], [cls.factory])
		cls.wholesale_user = ensure_user(
			"wholesale.phase3@sarathee.test", "Wholesale", ["Stock Clerk"], [cls.wholesale]
		)
		cls.retail_user = ensure_user("retail.phase3@sarathee.test", "Retail", ["Stock Clerk"], [cls.retail])
		for user in (cls.maker, cls.supervisor, cls.operator, cls.wholesale_user, cls.retail_user):
			set_password(user, DEV_PASSWORD)

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def test_production_posts_stock_and_cost_once(self):
		suffix = uuid.uuid4().hex[:8]
		roll_a = f"P3A-{suffix}"
		roll_b = f"P3B-{suffix}"
		self._sign_in(self.maker)
		receive_rolls(
			idempotency_key=f"p3-receipt-{suffix}",
			supplier=SUPPLIER,
			warehouse=self.factory,
			rolls=[
				{"roll_id": roll_a, "length_yards": 60},
				{"roll_id": roll_b, "length_yards": 40},
			],
			rate_per_yard_usd=2,
			exchange_rate=300,
			freight_lkr=6000,
			company=COMPANY,
		)
		frappe.db.set_value("Fabric Roll", roll_a, "dye_lot", f"SHADE-{suffix}")
		self.assertEqual(self._batch_qty(roll_a, self.factory), 60)
		self.assertEqual(self._batch_qty(roll_b, self.factory), 40)

		rolls = [
			{"roll_id": roll_a, "qty": 30, "dye_lot": f"SHADE-{suffix}"},
			{"roll_id": roll_b, "qty": 10, "dye_lot": f"SHADE-{suffix}"},
		]
		self._sign_in(self.operator)
		with self.assertRaises(frappe.PermissionError):
			release_production(f"denied-op-{suffix}", self.factory, rolls, qty=20, operator=self.operator)
		self._sign_in(self.retail_user)
		with self.assertRaises(frappe.PermissionError):
			release_production(f"denied-retail-{suffix}", self.factory, rolls, qty=20)
		with self.assertRaises(frappe.PermissionError):
			my_job_cards()
		self.assertFalse(frappe.db.exists("Production Release", {"idempotency_key": f"denied-op-{suffix}"}))

		self._sign_in(self.supervisor)
		before_orders = frappe.db.count("Work Order")
		preview = cost_preview(20, rolls)
		self.assertEqual(preview["yards_required"], 40)
		self.assertTrue(preview["material_ok"])
		self.assertEqual(preview["material_cost"], 26400)
		self.assertEqual(preview["conversion_cost"], 6000)
		self.assertEqual(preview["finished_value"], 32400)
		self.assertEqual(preview["unit_cost"], 1620)
		self.assertEqual(frappe.db.count("Work Order"), before_orders)

		released = release_production(
			f"make-{suffix}",
			self.factory,
			rolls,
			qty=20,
			style="Classic Jean",
			operator=self.operator,
			size_ratio={"32": 0.5, "34": 0.5},
			colours={"Indigo": 1},
			labour_source_id="LAB-001",
		)
		self.assertFalse(released["duplicate"])
		self.assertEqual(released["material_cost"], 26400)
		self.assertEqual(released["labour_cost"], 2000)
		self.assertEqual(released["piece_rate_cost"], 1000)
		self.assertEqual(released["subcontract_cost"], 2000)
		self.assertEqual(released["overhead_cost"], 1000)
		self.assertEqual(released["labour_source_id"], "LAB-001")
		self.assertEqual(released["conversion_cost"], 6000)
		self.assertEqual([row["qty"] for row in released["cutting_plan"]], [10, 10])
		self.assertEqual(released["operations"], ["Cutting", "Sewing", "Washing", "Finishing", "Inspection", "Packing"])
		self.assertEqual(len(released["job_cards"]), 6)
		self.assertTrue(all(card.sarathee_operator == self.operator for card in released["job_cards"]))
		self.assertTrue(all(card.docstatus == 1 for card in released["job_cards"]))
		self.assertEqual(frappe.db.get_value("BOM", released["bom"], "routing"), "Jean Making")
		self.assertEqual(flt(frappe.db.get_value("Work Order", released["work_order"], "produced_qty")), 20)

		fg_batch = released["finished_batch"]
		self.assertEqual(self._batch_value(fg_batch), 32400)
		self.assertEqual(self._batch_qty(fg_batch, self.factory), 20)
		self.assertEqual(self._batch_rate(fg_batch), 1620)
		self.assertEqual(self._batch_qty(roll_a, self.factory), 30)
		self.assertEqual(self._batch_qty(roll_b, self.factory), 30)
		self.assertEqual(self._batch_qty(roll_a, self.wip), 0)
		self.assertEqual(self._batch_qty(roll_b, self.wip), 0)
		self.assertEqual(flt(frappe.db.get_value("Fabric Roll", roll_a, "remaining_length")), 30)
		self.assertEqual(flt(frappe.db.get_value("Fabric Roll", roll_b, "remaining_length")), 30)
		self.assertEqual(self._wip_value(roll_a, roll_b), 0)
		costs = frappe.get_all(
			"Landed Cost Taxes and Charges",
			filters={"parent": released["manufacture_entry"]},
			fields=["amount", "expense_account"],
		)
		self.assertEqual(flt(sum(row.amount for row in costs), 2), 6000)
		gl = self._gl_totals([released["manufacture_entry"]])
		for account_name, amount in (
			("Conversion Labour", 2000),
			("Piece Rate", 1000),
			("Subcontract", 2000),
			("Production Overhead", 1000),
		):
			account = frappe.db.get_value(
				"Account", {"company": COMPANY, "account_name": account_name, "is_group": 0}
			)
			self.assertEqual(flt(gl[account].credit, 2), amount)
		gl_count = frappe.db.count("GL Entry", {"voucher_no": released["manufacture_entry"], "is_cancelled": 0})

		again = release_production(f"make-{suffix}", self.factory, rolls, qty=20, operator=self.operator)
		self.assertTrue(again["duplicate"])
		self.assertEqual(again["work_order"], released["work_order"])
		self.assertEqual(again["labour_source_id"], "LAB-001")
		self.assertEqual(
			frappe.db.count("GL Entry", {"voucher_no": released["manufacture_entry"], "is_cancelled": 0}),
			gl_count,
		)
		self.assertEqual(self._batch_value(fg_batch), 32400)

		version_entries = frappe.db.count("Stock Entry", {"work_order": released["work_order"]})
		newer = save_bom_version("Classic Jean")
		self.assertEqual(newer["version"], released["bom_version"] + 1)
		self.assertEqual(frappe.db.count("Stock Entry", {"work_order": released["work_order"]}), version_entries)

		ticket = bundle_ticket("Classic Jean", "32", 10)
		self.assertEqual(ticket["barcode"], "Classic Jean-32-10")
		self.assertTrue(ticket["modules"])
		self.assertIn("Classic Jean-32-10", ticket["svg"])

		self._sign_in(self.operator)
		cards = my_job_cards()
		self.assertTrue(any(card.work_order == released["work_order"] for card in cards))
		with self.assertRaises(frappe.PermissionError):
			release_production(f"op-again-{suffix}", self.factory, rolls, qty=20)
		with self.assertRaises(frappe.PermissionError):
			schedule_maintenance("Cutter 1", self.factory, self.operator, 1.5)
		jeans_before = self._batch_qty(fg_batch, self.factory)
		logged = record_operation(
			released["work_order"],
			"Sewing",
			actual_usage=28,
			remnant_qty=1,
			shrinkage_qty=0.5,
			defects=1,
			seconds_qty=2,
			scrap_qty=1,
			rework_qty=1,
			partial_qty=4,
		)
		self.assertEqual(logged["partial_qty"], 4)
		self.assertEqual(self._batch_qty(fg_batch, self.factory), jeans_before)
		self.assertEqual(frappe.db.get_value("Item", SECONDS, "is_sales_item"), 0)
		self.assertEqual(frappe.db.get_value("Item", SCRAP, "is_sales_item"), 0)
		self.assertGreaterEqual(self._bin_qty(SECONDS, self.factory), 2)
		self.assertGreaterEqual(self._bin_qty(SCRAP, self.factory), 1)

		self._sign_in(self.supervisor)
		traced = trace_finished_batch(fg_batch)
		self.assertEqual(traced["work_order"], released["work_order"])
		self.assertEqual(set(traced["rolls"]), {roll_a, roll_b})
		from_roll = trace_roll(roll_a)
		self.assertEqual(from_roll.work_order, released["work_order"])
		self.assertEqual(from_roll.finished_batch, fg_batch)

		held = schedule_maintenance("Cutter 1", self.factory, self.operator, 1.5)
		self.assertTrue(held["stock_unchanged"])
		self.assertEqual(self._batch_qty(fg_batch, self.factory), 20)

		self._sign_in(self.maker)
		before_factory = self._batch_qty(fg_batch, self.factory)
		before_shop = self._batch_qty(fg_batch, self.wholesale)
		before_transit = self._batch_qty(fg_batch, self.transit)
		dispatched = dispatch_transfer(
			f"move-jeans-{suffix}",
			self.factory,
			self.wholesale,
			[{"item_code": JEANS, "batch_no": fg_batch, "qty": 12, "uom": "Nos"}],
		)
		self.assertEqual(self._batch_qty(fg_batch, self.factory), before_factory - 12)
		self.assertEqual(self._batch_qty(fg_batch, self.transit), before_transit + 12)
		self._sign_in(self.wholesale_user)
		receive_transfer(dispatched["name"], f"recv-10-{suffix}", 10, "First shop receipt")
		self.assertEqual(self._batch_qty(fg_batch, self.wholesale), before_shop + 10)
		self.assertEqual(self._batch_qty(fg_batch, self.transit), before_transit + 2)
		receive_transfer(dispatched["name"], f"recv-2-{suffix}", 2)
		gl_after = frappe.db.count("GL Entry", {"voucher_no": ["like", "MAT-STE-%"], "is_cancelled": 0})
		repeated = receive_transfer(dispatched["name"], f"recv-2-{suffix}", 2)
		self.assertTrue(repeated["duplicate"])
		self.assertEqual(self._batch_qty(fg_batch, self.factory), 8)
		self.assertEqual(self._batch_qty(fg_batch, self.wholesale), 12)
		self.assertEqual(self._batch_qty(fg_batch, self.transit), 0)
		self.assertEqual(self._batch_value(fg_batch), 32400)
		self.assertEqual(
			frappe.db.count("GL Entry", {"voucher_no": ["like", "MAT-STE-%"], "is_cancelled": 0}),
			gl_after,
		)

	def test_outsource_fee_hits_the_job_once(self):
		suffix = uuid.uuid4().hex[:8]
		item = f"PANEL-{suffix}"
		frappe.set_user("Administrator")
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item,
				"item_name": item,
				"item_group": "WIP",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"is_sales_item": 0,
			}
		).insert(ignore_permissions=True)
		_stock_entry(
			"Material Receipt",
			[{"item_code": item, "qty": 8, "t_warehouse": self.factory, "uom": "Nos", "basic_rate": 100}],
			None,
			self.factory,
		)
		self._sign_in(self.operator)
		with self.assertRaises(frappe.PermissionError):
			outsource_job(f"wash-{suffix}", self.factory, item, 8, 6, 1500)
		self._sign_in(self.supervisor)
		job = outsource_job(f"wash-{suffix}", self.factory, item, 8, 6, 1500)
		self.assertEqual(job["outstanding_qty"], 2)
		self.assertEqual(job["fee"], 1500)
		self.assertEqual(self._bin_qty(item, self.subcontractor), 2)
		self.assertEqual(self._bin_qty(item, self.factory), 6)
		account = frappe.db.get_value(
			"Account", {"company": COMPANY, "account_name": "Subcontract", "is_group": 0}
		)
		gl = self._gl_totals([job["purchase_invoice"]])
		self.assertEqual(flt(gl[account].debit, 2), 1500)
		gl_count = frappe.db.count("GL Entry", {"voucher_no": job["purchase_invoice"], "is_cancelled": 0})
		again = outsource_job(f"wash-{suffix}", self.factory, item, 8, 6, 1500)
		self.assertTrue(again["duplicate"])
		self.assertEqual(again["purchase_invoice"], job["purchase_invoice"])
		self.assertEqual(self._bin_qty(item, self.subcontractor), 2)
		self.assertEqual(
			frappe.db.count("GL Entry", {"voucher_no": job["purchase_invoice"], "is_cancelled": 0}),
			gl_count,
		)

	def _sign_in(self, user):
		set_request(method="POST", path="/api/method/sarathee_erp.api.release_production")
		frappe.local.form_dict = frappe._dict()
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()
		frappe.set_user("Guest")
		login_manager = LoginManager()
		login_manager.authenticate(user=user, pwd=DEV_PASSWORD)
		login_manager.post_login()
		self.assertEqual(frappe.session.user, user)

	def _batch_qty(self, batch_no, warehouse):
		return flt(
			frappe.db.sql(
				"""
				select ifnull(sum(qty), 0) from `tabSerial and Batch Entry`
				where batch_no=%s and warehouse=%s and ifnull(is_cancelled,0)=0
				""",
				(batch_no, warehouse),
			)[0][0]
		)

	def _batch_value(self, batch_no):
		return flt(
			frappe.db.sql(
				"""
				select ifnull(sum(stock_value_difference), 0) from `tabSerial and Batch Entry`
				where batch_no=%s and ifnull(is_cancelled,0)=0
				""",
				batch_no,
			)[0][0],
			2,
		)

	def _batch_rate(self, batch_no):
		row = frappe.db.sql(
			"""
			select stock_value_difference / qty from `tabSerial and Batch Entry`
			where batch_no=%s and qty>0 and ifnull(is_cancelled,0)=0
			order by creation desc limit 1
			""",
			batch_no,
		)
		return flt(row[0][0], 2)

	def _wip_value(self, *batches):
		return flt(
			frappe.db.sql(
				"""
				select ifnull(sum(stock_value_difference), 0) from `tabSerial and Batch Entry`
				where batch_no in %s and warehouse=%s and ifnull(is_cancelled,0)=0
				""",
				(batches, self.wip),
			)[0][0],
			2,
		)

	def _bin_qty(self, item_code, warehouse):
		return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))

	def _gl_totals(self, vouchers):
		rows = frappe.db.sql(
			"""
			select account, sum(debit) as debit, sum(credit) as credit
			from `tabGL Entry`
			where voucher_no in %s and is_cancelled = 0
			group by account
			""",
			[tuple(vouchers)],
			as_dict=True,
		)
		return {row.account: row for row in rows}
