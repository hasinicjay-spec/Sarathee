"""Phase 2 acceptance: variants, transfers, imports, late freight, and approved counts."""

import uuid

import frappe
from frappe.auth import CookieManager, LoginManager
from frappe.tests import IntegrationTestCase
from frappe.utils import flt
from frappe.utils import set_request

from sarathee_erp.api import convert_kg_to_yards, create_style_variant, dispatch_transfer, issue_stock
from sarathee_erp.api import label_data, lookup_barcode, post_import_shipment, post_late_freight
from sarathee_erp.api import receive_rolls, receive_transfer, record_blind_count, decide_count
from sarathee_erp.api import set_material_factor, stock_position
from sarathee_erp.buying import _allocate, create_local_purchase
from sarathee_erp.catalog import ITEM_GROUPS
from sarathee_erp.constants import COMPANY, DEV_PASSWORD, SUPPLIER
from sarathee_erp.inventory import _stock_entry
from sarathee_erp.setup import ensure_site, ensure_user, set_password, warehouse_for


class TestPhase2Stock(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_site()
		cls.factory = warehouse_for("Garment Factory")
		cls.wholesale = warehouse_for("Wholesale Shop 1")
		cls.retail = warehouse_for("Retail Shop")
		cls.factory_user = ensure_user("factory.phase2@sarathee.test", "Factory", ["Stock Clerk"], [cls.factory])
		cls.wholesale_user = ensure_user(
			"wholesale.phase2@sarathee.test", "Wholesale", ["Stock Clerk"], [cls.wholesale]
		)
		cls.retail_user = ensure_user("retail.phase2@sarathee.test", "Retail", ["Stock Clerk"], [cls.retail])
		cls.director = ensure_user(
			"director.phase2@sarathee.test",
			"Director",
			["Director"],
			[cls.factory, cls.wholesale, cls.retail, warehouse_for("Head Office")],
		)
		cls.outsider = ensure_user("outsider.phase2@sarathee.test", "Out", [], [])
		for user in (cls.factory_user, cls.wholesale_user, cls.retail_user, cls.director, cls.outsider):
			set_password(user, DEV_PASSWORD)

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def test_variant_sku_barcode_and_distinct_batches(self):
		self._sign_in(self.retail_user)
		for group in ITEM_GROUPS:
			self.assertTrue(frappe.db.exists("Item Group", group), group)
		suffix = uuid.uuid4().hex[:8]
		sku = f"SKU-{suffix}"
		barcode = f"BC{suffix}"
		colour = f"C{suffix[:6]}"
		colour_attr = frappe.get_doc("Item Attribute", "Colour")
		colour_attr.append("item_attribute_values", {"attribute_value": colour, "abbr": suffix[:6].upper()})
		colour_attr.save(ignore_permissions=True)
		created = create_style_variant(sku, barcode, "M", colour, "Rinse", "Slim", "Regular")
		self.assertEqual(created["sku"], sku)
		with self.assertRaises(frappe.ValidationError):
			create_style_variant(sku, f"BCX{suffix}", "M", colour, "Rinse", "Slim", "Regular")
		with self.assertRaises(frappe.ValidationError):
			create_style_variant(f"SKU2-{suffix}", barcode, "L", "Black", "Raw", "Regular", "Long")
		labels = label_data([barcode, f"ROLL-{suffix}", f"BIN-{suffix}"], "a4")
		self.assertEqual(labels["layout"], "a4")
		self.assertIn(barcode, labels["labels"][0]["svg"])
		self.assertTrue(labels["labels"][0]["modules"])
		thermal = label_data([barcode], "thermal")
		self.assertIn(barcode, thermal["labels"][0]["svg"])
		batch_a = f"BA-{suffix}"
		batch_b = f"BB-{suffix}"
		self._receive_batches(sku, self.retail, [(batch_a, 3), (batch_b, 5)])
		self._sign_in(self.retail_user)
		found = lookup_barcode(barcode)
		self.assertEqual(found["item_code"], sku)
		self.assertEqual({row["batch_no"] for row in found["batches"]}, {batch_a, batch_b})
		exact = lookup_barcode(batch_a)
		self.assertEqual(exact["exact_batch"], batch_a)
		self.assertEqual([row["batch_no"] for row in exact["batches"]], [batch_a])
		history = frappe.db.sql(
			"select count(*) from `tabSerial and Batch Entry` where batch_no=%s and ifnull(is_cancelled,0)=0",
			batch_a,
		)[0][0]
		self.assertGreater(history, 0)
		card = frappe.get_all(
			"Stock Ledger Entry",
			filters={"item_code": sku, "warehouse": self.retail, "is_cancelled": 0},
		)
		self.assertTrue(card)

	def test_transfer_partial_receipt_and_scope(self):
		self._sign_in(self.factory_user)
		suffix = uuid.uuid4().hex[:8]
		roll = f"TR-{suffix}"
		receive_rolls(
			idempotency_key=f"stock-{suffix}",
			supplier=SUPPLIER,
			warehouse=self.factory,
			rolls=[{"roll_id": roll, "length_yards": 20}],
			rate_per_yard_usd=2,
			exchange_rate=300,
			freight_lkr=0,
			company=COMPANY,
		)
		with self.assertRaises(frappe.ValidationError):
			dispatch_transfer(
				f"over-{suffix}",
				self.factory,
				self.wholesale,
				[{"item_code": "DENIM-FABRIC", "batch_no": roll, "qty": 21, "uom": "Yard"}],
			)
		before_source = stock_position("DENIM-FABRIC", self.factory)
		before_transit = self._bucket("DENIM-FABRIC", "Goods In Transit")
		before_wholesale = self._bucket("DENIM-FABRIC", "Wholesale Shop 1")
		dispatched = dispatch_transfer(
			f"move-{suffix}",
			self.factory,
			self.wholesale,
			[{"item_code": "DENIM-FABRIC", "batch_no": roll, "qty": 20, "uom": "Yard"}],
		)
		source = stock_position("DENIM-FABRIC", self.factory)
		self.assertEqual(source["on_hand"], before_source["on_hand"] - 20)
		self.assertEqual(source["in_transit"], before_transit + 20)
		self._sign_in(self.retail_user)
		with self.assertRaises(frappe.PermissionError):
			receive_transfer(dispatched["name"], f"deny-{suffix}", 15, "Partial receipt")
		self._sign_in(self.wholesale_user)
		receive_transfer(dispatched["name"], f"part-{suffix}", 15, "Partial receipt")
		final = receive_transfer(dispatched["name"], f"rest-{suffix}", 5)
		again = receive_transfer(dispatched["name"], f"rest-{suffix}", 5)
		self.assertTrue(again["duplicate"])
		self.assertEqual(again["dispatch_stock_entry"], final["dispatch_stock_entry"])
		self.assertEqual(stock_position("DENIM-FABRIC", self.wholesale)["in_transit"], before_transit)
		self.assertEqual(stock_position("DENIM-FABRIC", self.wholesale)["on_hand"], before_wholesale + 20)

	def test_kg_to_yard_requires_a_measured_factor(self):
		self._sign_in(self.retail_user)
		suffix = uuid.uuid4().hex[:6]
		plain = self._fabric_item(suffix)
		with self.assertRaises(frappe.ValidationError):
			convert_kg_to_yards(plain, 4)
		set_material_factor(plain, "Kg", "Yard", 2)
		factored = convert_kg_to_yards(plain, 3)
		self.assertEqual(factored["yards"], 6)
		self.assertEqual(factored["basis"], "material_factor")
		roll = f"KG-{suffix}"
		self._sign_in(self.factory_user)
		receive_rolls(
			idempotency_key=f"kg-{suffix}",
			supplier=SUPPLIER,
			warehouse=self.factory,
			rolls=[{"roll_id": roll, "length_yards": 20}],
			rate_per_yard_usd=2,
			exchange_rate=300,
			freight_lkr=0,
			company=COMPANY,
		)
		frappe.db.set_value("Fabric Roll", roll, "weight_kg", 10)
		measured = convert_kg_to_yards("DENIM-FABRIC", 5, roll)
		self.assertEqual(measured["yards"], 10)
		self.assertEqual(measured["basis"], "measured_roll")

	def test_import_landed_cost_by_value(self):
		"""USD 2/yard at LKR 300, plus duty and freight allocated by value.

		Material = 100 yards * 2 USD * 300 = LKR 60,000.
		Duty LKR 4,000 and freight LKR 2,000 are stored separately.
		Value share equals quantity share because every yard has the same rate.
		cost per yard = (60,000 + 4,000 + 2,000) / 100 = LKR 660.
		The 60-yard roll costs LKR 39,600 and the 40-yard roll costs LKR 26,400.
		"""
		self._sign_in(self.factory_user)
		suffix = uuid.uuid4().hex[:8]
		yards = 100
		rate_usd = 2
		exchange = 300
		duty = 4000
		freight = 2000
		material = yards * rate_usd * exchange
		cost_per_yard = (material + duty + freight) / yards
		self.assertEqual(material, 60000)
		self.assertEqual(cost_per_yard, 660)
		result = post_import_shipment(
			idempotency_key=f"imp-{suffix}",
			warehouse=self.factory,
			rolls=[
				{"roll_id": f"IM60-{suffix}", "length_yards": 60, "dye_lot": "INDIGO-1", "width": 58, "shipment": f"imp-{suffix}"},
				{"roll_id": f"IM40-{suffix}", "length_yards": 40, "dye_lot": "INDIGO-1", "width": 58},
			],
			rate_per_yard_usd=rate_usd,
			exchange_rate=exchange,
			freight=freight,
			duty=duty,
			allocation="Value",
			container_no=f"CONT-{suffix}",
			packing_list=f"PL-{suffix}",
			bill_of_lading=f"BL-{suffix}",
			customs_reference=f"CUS-{suffix}",
			clearing_agent="Colombo Clearing",
			eta="2026-12-20",
		)
		self.assertEqual(result["duty"], duty)
		self.assertEqual(result["freight"], freight)
		self.assertEqual(result["insurance"], 0)
		self.assertEqual(result["material_lkr"], material)
		self.assertEqual(result["exchange_rate"], exchange)
		by_id = {row["roll_id"]: row for row in result["rolls"]}
		self.assertEqual(by_id[f"IM60-{suffix}"]["cost_per_yard"], cost_per_yard)
		self.assertEqual(by_id[f"IM40-{suffix}"]["cost_per_yard"], cost_per_yard)
		self.assertEqual(by_id[f"IM60-{suffix}"]["cost"], 60 * cost_per_yard)
		self.assertEqual(by_id[f"IM40-{suffix}"]["cost"], 40 * cost_per_yard)
		roll = frappe.get_doc("Fabric Roll", f"IM60-{suffix}")
		self.assertEqual(roll.dye_lot, "INDIGO-1")
		self.assertEqual(flt(roll.width), 58)
		again = post_import_shipment(
			idempotency_key=f"imp-{suffix}",
			warehouse=self.factory,
			rolls=[{"roll_id": "ignored", "length_yards": 1}],
		)
		self.assertTrue(again["duplicate"])
		self.assertEqual(again["purchase_receipt"], result["purchase_receipt"])
		self._sign_in(self.retail_user)
		with self.assertRaises(frappe.PermissionError):
			post_import_shipment(
				idempotency_key=f"imp-denied-{suffix}",
				warehouse=self.factory,
				rolls=[{"roll_id": f"NO-{suffix}", "length_yards": 1}],
			)

	def test_late_freight_moves_remaining_and_issued_value_once(self):
		"""Receive 100 yards at LKR 600, issue 10, then add LKR 1,000 freight.

		The extra freight is LKR 10 per yard. Remaining 90 yards gain LKR 900.
		The issued 10 yards gain LKR 100. A second submit does not move them again.
		"""
		self._sign_in(self.factory_user)
		suffix = uuid.uuid4().hex[:8]
		roll = f"LF-{suffix}"
		receipt = receive_rolls(
			idempotency_key=f"lf-in-{suffix}",
			supplier=SUPPLIER,
			warehouse=self.factory,
			rolls=[{"roll_id": roll, "length_yards": 100}],
			rate_per_yard_usd=2,
			exchange_rate=300,
			freight_lkr=0,
			company=COMPANY,
		)
		issue_stock(self.factory, "DENIM-FABRIC", 10, roll)
		self.assertEqual(self._batch_value(roll), 54000)
		self.assertEqual(self._issued_value(roll), 6000)
		posted = post_late_freight(f"lf-{suffix}", receipt["purchase_receipt"], 1000)
		self.assertEqual(posted["remaining_after"], 54900)
		self.assertEqual(posted["issued_after"], 6100)
		self.assertEqual(self._batch_value(roll), 54900)
		self.assertEqual(self._issued_value(roll), 6100)
		again = post_late_freight(f"lf-{suffix}", receipt["purchase_receipt"], 1000)
		self.assertTrue(again["duplicate"])
		self.assertEqual(self._batch_value(roll), 54900)
		self.assertEqual(self._issued_value(roll), 6100)

	def test_blind_count_posts_only_after_a_different_user_approves(self):
		suffix = uuid.uuid4().hex[:8]
		item = self._thread_item(suffix)
		frappe.set_user("Administrator")
		_stock_entry(
			"Material Receipt",
			[{"item_code": item, "qty": 10, "t_warehouse": self.retail, "uom": "Nos", "basic_rate": 25}],
			None,
			self.retail,
		)
		self._sign_in(self.retail_user)
		count = record_blind_count(self.retail, item, 7)
		self.assertNotIn("book_qty", count)
		self.assertEqual(stock_position(item, self.retail)["on_hand"], 10)
		with self.assertRaises(frappe.PermissionError):
			decide_count(count["name"], "Approved", "Shortage")
		self.assertEqual(stock_position(item, self.retail)["on_hand"], 10)
		self._sign_in(self.director)
		decided = decide_count(count["name"], "Approved", "Shortage found on the shelf")
		self.assertFalse(decided["duplicate"])
		self.assertEqual(decided["on_hand"], 7)
		self.assertEqual(stock_position(item, self.retail)["on_hand"], 7)
		audit = frappe.get_doc(
			"Sarathee Audit Log",
			{"reference_name": count["name"], "decision": "Approved"},
		)
		self.assertEqual(audit.requester, self.retail_user)
		self.assertEqual(audit.approver, self.director)
		self.assertEqual(audit.decision, "Approved")
		self.assertIn("Shortage", audit.reason)
		self.assertIsNotNone(audit.acted_on)
		with self.assertRaises(frappe.PermissionError):
			audit.reason = "tamper"
			audit.save()
		with self.assertRaises(frappe.PermissionError):
			audit.delete()

	def test_weight_allocation_and_unapproved_manual_split(self):
		shares = _allocate(
			[{"qty": 1, "amount": 1, "weight": 10}, {"qty": 1, "amount": 1, "weight": 30}],
			4000,
			"Weight",
			None,
		)
		self.assertEqual(shares, [1000, 3000])
		self._sign_in(self.factory_user)
		suffix = uuid.uuid4().hex[:6]
		with self.assertRaises(frappe.PermissionError):
			post_import_shipment(
				idempotency_key=f"manual-{suffix}",
				warehouse=self.factory,
				rolls=[{"roll_id": f"M-{suffix}", "length_yards": 10, "weight_kg": 5}],
				allocation="Manual",
				manual_approved=False,
				freight=100,
			)
		self.assertFalse(frappe.db.exists("Import Shipment", {"idempotency_key": f"manual-{suffix}"}))

	def test_approved_manual_split_posts_once(self):
		"""An approved manual split posts through the Landed Cost Voucher and the ledger.

		60 yards and 40 yards at USD 2 and LKR 300 are LKR 36,000 and LKR 24,000.
		Freight of LKR 6,000 is split LKR 5,000 and LKR 1,000, not by quantity.
		Roll costs are LKR 41,000 and LKR 25,000. A second submit does not post again.
		"""
		self._sign_in(self.factory_user)
		suffix = uuid.uuid4().hex[:8]
		key = f"manual-ok-{suffix}"
		with self.assertRaises(frappe.PermissionError):
			post_import_shipment(
				idempotency_key=key,
				warehouse=self.factory,
				rolls=[
					{"roll_id": f"MN60-{suffix}", "length_yards": 60},
					{"roll_id": f"MN40-{suffix}", "length_yards": 40},
				],
				allocation="Manual",
				manual_shares=[5000, 1000],
				manual_approved=False,
				freight=6000,
			)
		self.assertFalse(frappe.db.exists("Import Shipment", {"idempotency_key": key}))
		self._sign_in(self.director)
		result = post_import_shipment(
			idempotency_key=key,
			warehouse=self.factory,
			rolls=[
				{"roll_id": f"MN60-{suffix}", "length_yards": 60},
				{"roll_id": f"MN40-{suffix}", "length_yards": 40},
			],
			rate_per_yard_usd=2,
			exchange_rate=300,
			allocation="Manual",
			manual_shares=[5000, 1000],
			manual_approved=True,
			requested_by=self.factory_user,
			freight=6000,
		)
		by_id = {row["roll_id"]: row for row in result["rolls"]}
		self.assertEqual(by_id[f"MN60-{suffix}"]["allocated_charges"], 5000)
		self.assertEqual(by_id[f"MN40-{suffix}"]["allocated_charges"], 1000)
		self.assertEqual(by_id[f"MN60-{suffix}"]["cost"], 41000)
		self.assertEqual(by_id[f"MN40-{suffix}"]["cost"], 25000)
		lcv = frappe.get_doc("Landed Cost Voucher", result["landed_cost_voucher"])
		self.assertEqual(lcv.docstatus, 1)
		self.assertEqual(lcv.distribute_charges_based_on, "Distribute Manually")
		self.assertEqual([flt(row.applicable_charges, 2) for row in lcv.items], [5000, 1000])
		accounts = self._gl_totals([result["purchase_receipt"], result["landed_cost_voucher"]])
		stock = frappe.db.get_value(
			"Account", {"company": COMPANY, "account_name": "Stock In Hand", "is_group": 0}
		)
		freight = frappe.db.get_value(
			"Account",
			{"company": COMPANY, "account_name": "Freight and Forwarding Charges", "is_group": 0},
		)
		received = frappe.db.get_value(
			"Account",
			{"company": COMPANY, "account_type": "Stock Received But Not Billed", "is_group": 0},
		)
		self.assertEqual(flt(accounts[stock]["debit"], 2), 66000)
		self.assertEqual(flt(accounts[freight]["credit"], 2), 6000)
		self.assertEqual(flt(accounts[received]["credit"], 2), 60000)
		gl_count = frappe.db.count(
			"GL Entry",
			{"voucher_no": ["in", [result["purchase_receipt"], result["landed_cost_voucher"]]], "is_cancelled": 0},
		)
		again = post_import_shipment(
			idempotency_key=key,
			warehouse=self.factory,
			rolls=[{"roll_id": "ignored", "length_yards": 1}],
			allocation="Manual",
			manual_shares=[1],
			manual_approved=True,
			requested_by=self.factory_user,
			freight=1,
		)
		self.assertTrue(again["duplicate"])
		self.assertEqual(again["landed_cost_voucher"], result["landed_cost_voucher"])
		self.assertEqual(
			frappe.db.count(
				"GL Entry",
				{"voucher_no": ["in", [result["purchase_receipt"], result["landed_cost_voucher"]]], "is_cancelled": 0},
			),
			gl_count,
		)
		self.assertEqual(flt(frappe.db.get_value("Fabric Roll", f"MN60-{suffix}", "cost"), 2), 41000)

	def test_local_purchase_partial_receipt_and_guest_denial(self):
		self._sign_in(self.retail_user)
		suffix = uuid.uuid4().hex[:8]
		item = self._thread_item(suffix)
		purchase = create_local_purchase(
			f"po-{suffix}",
			SUPPLIER,
			self.retail,
			item,
			qty=10,
			rate=1000,
			receive_qty=4,
		)
		self.assertEqual(purchase["ordered_qty"], 10)
		self.assertEqual(purchase["received_qty"], 4)
		self.assertEqual(purchase["outstanding"], 4000)
		self.assertTrue(frappe.db.get_value("Quality Inspection", purchase["quality_inspection"], "status"))
		alerts_item = item
		from sarathee_erp.api import set_reorder_level, low_stock_alerts

		set_reorder_level(alerts_item, self.retail, 100)
		alerts = low_stock_alerts(self.retail)
		self.assertTrue(any(row["item_code"] == alerts_item for row in alerts))
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			lookup_barcode("missing")
		with self.assertRaises(frappe.PermissionError):
			dispatch_transfer("guest", self.factory, self.wholesale, [{"item_code": item, "qty": 1}])

	def _sign_in(self, user):
		set_request(method="POST", path="/api/method/sarathee_erp.api.receive_rolls")
		frappe.local.form_dict = frappe._dict()
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()
		frappe.set_user("Guest")
		login_manager = LoginManager()
		login_manager.authenticate(user=user, pwd=DEV_PASSWORD)
		login_manager.post_login()
		self.assertEqual(frappe.session.user, user)

	def _receive_batches(self, item, warehouse, batches):
		frappe.set_user("Administrator")
		for batch_no, qty in batches:
			if not frappe.db.exists("Batch", batch_no):
				frappe.get_doc(
					{"doctype": "Batch", "batch_id": batch_no, "item": item, "use_batchwise_valuation": 1}
				).insert(ignore_permissions=True)
			_stock_entry(
				"Material Receipt",
				[{"item_code": item, "qty": qty, "t_warehouse": warehouse, "batch_no": batch_no, "uom": "Nos", "basic_rate": 100}],
				None,
				warehouse,
			)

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

	def _bucket(self, item_code, warehouse_name):
		warehouse = warehouse_for(warehouse_name)
		return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))

	def _fabric_item(self, suffix):
		code = f"FABRIC-{suffix}"
		if not frappe.db.exists("Item", code):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_name": code,
					"item_group": "Fabric",
					"stock_uom": "Yard",
					"is_stock_item": 1,
					"has_batch_no": 1,
				}
			).insert(ignore_permissions=True)
		return code

	def _thread_item(self, suffix):
		code = f"THREAD-{suffix}"
		if not frappe.db.exists("Item", code):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_name": code,
					"item_group": "Trims",
					"stock_uom": "Nos",
					"is_stock_item": 1,
					"has_batch_no": 0,
				}
			).insert(ignore_permissions=True)
		return code

	def _batch_value(self, batch_no):
		# Net value still on the batch: receipts and issues together.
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

	def _issued_value(self, batch_no):
		return flt(
			frappe.db.sql(
				"""
				select ifnull(sum(abs(stock_value_difference)), 0) from `tabSerial and Batch Entry`
				where batch_no=%s and ifnull(is_cancelled,0)=0 and qty < 0
				""",
				batch_no,
			)[0][0],
			2,
		)
