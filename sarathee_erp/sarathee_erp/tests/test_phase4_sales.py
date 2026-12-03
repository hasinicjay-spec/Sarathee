"""Phase 4 acceptance: sell the phase 3 jeans and keep one stock ledger and one general ledger."""

import os
import uuid

import frappe
from frappe.auth import CookieManager, LoginManager
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, today
from frappe.utils import set_request

from sarathee_erp.api import approve_sale, collect_payment, dispatch_transfer, download_invoice, exchange, hold_basket
from sarathee_erp.api import inspect_return, open_customer, open_shift, close_shift, pos_checkout, preview_sms
from sarathee_erp.api import preview_wholesale, print_invoice, quote_and_reserve, read_invoice, receipt, receive_rolls
from sarathee_erp.api import receive_transfer, release_production, request_return, save_wholesale_step, sell_credit
from sarathee_erp.api import ship_cod, remit_cod, submit_wholesale
from sarathee_erp.constants import COMPANY, DEV_PASSWORD, SUPPLIER
from sarathee_erp.inventory import _stock_entry
from sarathee_erp.manufacturing import JEANS
from sarathee_erp.selling import MIXED_SIZE_MINIMUM
from sarathee_erp.setup import ensure_site, ensure_user, set_password, warehouse_for
from sarathee_erp.sms import FakeTextIt, build_headers, deliver, normalize_phone, set_provider


class TestPhase4Sales(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_site()
		cls.factory = warehouse_for("Garment Factory")
		cls.wholesale = warehouse_for("Wholesale Shop 1")
		cls.retail = warehouse_for("Retail Shop")
		cls.wip = warehouse_for("Work In Progress")
		cls.transit = warehouse_for("Goods In Transit")
		cls.quarantine = warehouse_for("Quarantine")
		cls.maker = ensure_user("maker.phase4@sarathee.test", "Maker", ["Stock Clerk"], [cls.factory])
		cls.supervisor = ensure_user(
			"supervisor.phase4@sarathee.test", "Supervisor", ["Production Supervisor"], [cls.factory]
		)
		cls.operator = ensure_user("operator.phase4@sarathee.test", "Operator", ["Operator"], [cls.factory])
		cls.receiver = ensure_user("receiver.phase4@sarathee.test", "Receiver", ["Stock Clerk"], [cls.wholesale])
		cls.seller = ensure_user(
			"seller.phase4@sarathee.test", "Seller", ["Wholesale Seller"], [cls.wholesale]
		)
		cls.cashier = ensure_user("cashier.phase4@sarathee.test", "Cashier", ["Retail Cashier"], [cls.retail])
		cls.approver = ensure_user(
			"approver.phase4@sarathee.test", "Approver", ["Sales Approver"], [cls.wholesale, cls.retail]
		)
		for user in (cls.maker, cls.supervisor, cls.operator, cls.receiver, cls.seller, cls.cashier, cls.approver):
			set_password(user, DEV_PASSWORD)

	def tearDown(self):
		frappe.set_user("Administrator")
		set_provider(None)
		super().tearDown()

	def test_credit_sale_payment_and_inspected_return(self):
		stock = self._phase3_stock()
		self.assertEqual(self._batch_qty(stock["roll_a"], self.factory), 30)
		self.assertEqual(self._batch_qty(stock["roll_b"], self.factory), 30)
		self.assertEqual(self._batch_qty(stock["batch"], self.factory), 8)
		self.assertEqual(self._batch_qty(stock["batch"], self.wholesale), 12)
		self.assertEqual(self._batch_qty(stock["batch"], self.wip), 0)
		self.assertEqual(self._batch_qty(stock["batch"], self.transit), 0)
		suffix = stock["suffix"]
		self._sign_in(self.seller)
		open_customer(f"Buyer {suffix}", phone="0771234567")
		fake = FakeTextIt()
		set_provider(fake)
		os.environ["TEXTIT_API_KEY"] = "phase4-test-key"
		sold = sell_credit(
			f"sell-{suffix}",
			self.wholesale,
			f"Buyer {suffix}",
			[{"item_code": JEANS, "qty": 6, "rate": 2700, "batch_no": stock["batch"]}],
		)
		self.assertFalse(sold["duplicate"])
		self.assertTrue(sold["delivery_note"])
		self.assertTrue(sold["sales_invoice"])
		self.assertEqual(frappe.db.get_value("Sales Invoice", sold["sales_invoice"], "update_stock"), 0)
		self.assertEqual(self._sle_qty(sold["delivery_note"], JEANS), -6)
		self.assertEqual(self._sle_qty(sold["sales_invoice"], JEANS), 0)
		self.assertEqual(self._batch_qty(stock["batch"], self.wholesale), 6)
		self.assertEqual(fake.sent, [])
		message = frappe.db.get_value("Sms Message", {"reference_name": sold["sales_invoice"], "event": "order_confirmation"})
		self.assertTrue(message)
		deliver(message)
		self.assertEqual(len(fake.sent), 1)
		self.assertEqual(set(fake.sent[0]["payload"]), {"to", "text"})
		self.assertEqual(fake.sent[0]["payload"]["to"], "94771234567")
		self.assertEqual(fake.sent[0]["headers"]["Content-Type"], "application/json")
		self.assertEqual(fake.sent[0]["headers"]["X-API-VERSION"], "v1")
		self.assertTrue(fake.sent[0]["headers"]["Authorization"].startswith("Basic "))
		stored = frappe.get_doc("Sms Message", message)
		self.assertEqual(stored.status, "accepted")
		self.assertEqual(stored.delivered, 0)
		self.assertEqual(frappe.db.get_value("Sales Ticket", sold["name"], "notification"), message)

		paid = collect_payment(f"pay-{suffix}", sold["name"], 10000)
		self.assertEqual(paid["outstanding"], 6200)
		again_pay = collect_payment(f"pay-{suffix}", sold["name"], 10000)
		self.assertTrue(again_pay["duplicate"])
		self.assertEqual(again_pay["outstanding"], 6200)

		pending = request_return(f"ret-{suffix}", sold["name"], 1)
		self.assertEqual(pending["status"], "Pending Inspection")
		self.assertEqual(self._batch_qty(stock["batch"], self.wholesale), 6)
		self.assertEqual(self._batch_qty(stock["batch"], self.quarantine), 1)
		restocked = inspect_return(f"ins-{suffix}", pending["name"], "resellable")
		self.assertEqual(restocked["status"], "Resellable")
		self.assertEqual(self._batch_qty(stock["batch"], self.wholesale), 7)
		self.assertEqual(self._batch_qty(stock["batch"], self.quarantine), 0)
		self.assertEqual(self._batch_qty(stock["batch"], self.factory), 8)
		self.assertEqual(self._batch_qty(stock["roll_a"], self.factory), 30)
		self.assertEqual(self._batch_qty(stock["roll_b"], self.factory), 30)
		self.assertEqual(self._batch_qty(stock["batch"], self.wip), 0)
		self.assertEqual(self._batch_qty(stock["batch"], self.transit), 0)
		invoice = frappe.get_doc("Sales Invoice", sold["sales_invoice"])
		credit = frappe.get_doc("Sales Invoice", restocked["credit_note"])
		self.assertEqual(flt(invoice.outstanding_amount, 2), 3500)
		self.assertEqual(flt(credit.outstanding_amount, 2), 0)
		vouchers = [
			sold["delivery_note"],
			sold["sales_invoice"],
			paid["payment_entry"],
			restocked["delivery_note"],
			restocked["credit_note"],
		]
		gl = self._gl(vouchers)
		sales = self._account("Sales")
		cogs = self._account("Cost of Goods Sold")
		cash = self._account("Cash")
		self.assertEqual(flt(gl[sales].credit - gl[sales].debit, 2), 13500)
		self.assertEqual(flt(gl[cogs].debit - gl[cogs].credit, 2), 8100)
		self.assertEqual(flt(gl[cash].debit, 2), 10000)
		gl_count = self._gl_count(vouchers)
		again_return = inspect_return(f"ins-{suffix}", pending["name"], "resellable")
		self.assertTrue(again_return["duplicate"])
		self.assertEqual(self._gl_count(vouchers), gl_count)
		self.assertEqual(flt(gl[self._account("Debtors")].debit - gl[self._account("Debtors")].credit, 2), 3500)

		self._sign_in(self.cashier)
		with self.assertRaises(frappe.PermissionError):
			read_invoice(sold["sales_invoice"])
		with self.assertRaises(frappe.PermissionError):
			print_invoice(sold["sales_invoice"])
		with self.assertRaises(frappe.PermissionError):
			download_invoice(sold["sales_invoice"])
		self._sign_in(self.seller)
		printed = print_invoice(sold["sales_invoice"])
		self.assertIn(sold["sales_invoice"], printed["html"])
		downloaded = download_invoice(sold["sales_invoice"])
		self.assertIn(JEANS, downloaded["content"])

	def test_pos_hold_split_tender_exchange_and_shift(self):
		suffix = uuid.uuid4().hex[:8]
		batch = self._seed_jeans(self.retail, 5, suffix)
		self._sign_in(self.cashier)
		held = hold_basket(
			f"hold-{suffix}",
			self.retail,
			[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
		)
		self.assertEqual(held["fulfilment_status"], "Held")
		self.assertEqual(self._batch_qty(batch, self.retail), 5)
		with self.assertRaises(frappe.ValidationError):
			pos_checkout(
				f"hold-{suffix}",
				self.retail,
				[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
				[{"mode": "Cash", "amount": 3000}],
				fail_before_payment=True,
			)
		resumed = pos_checkout(
			f"hold-{suffix}",
			self.retail,
			[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
			[{"mode": "Cash", "amount": 3000}],
		)
		self.assertEqual(resumed["change"], 300)
		self.assertEqual(self._batch_qty(batch, self.retail), 4)
		self.assertEqual(self._gl([resumed["payment_entry"]])[self._account("Cash")].debit, 2700)
		split = pos_checkout(
			f"split-{suffix}",
			self.retail,
			[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
			[{"mode": "Cash", "amount": 1000}, {"mode": "Card", "amount": 1700, "reference": "CARD-1"}],
		)
		self.assertEqual(split["change"], 0)
		self.assertEqual(self._batch_qty(batch, self.retail), 3)
		slip = receipt(split["name"], "80mm")
		self.assertIn("80mm", slip["text"])
		self.assertEqual(receipt(split["name"], "A4")["invoice"], slip["invoice"])
		swapped = exchange(
			f"ex-{suffix}",
			self.retail,
			resumed["name"],
			1,
			[{"item_code": JEANS, "qty": 2, "rate": 2700, "batch_no": batch}],
		)
		self.assertEqual(swapped["difference_due"], 2700)
		self.assertEqual(self._batch_qty(batch, self.retail), 2)
		shift = open_shift(f"shift-{suffix}", self.retail, "1", 500)
		self.assertEqual(shift["opening_float"], 500)
		closed = close_shift(f"close-{suffix}", shift["name"], 500, self.cashier)
		self.assertLess(closed["variance"], 0)
		again = close_shift(f"close-again-{suffix}", shift["name"], 1, self.cashier)
		self.assertTrue(again["duplicate"])
		self.assertEqual(again["variance"], closed["variance"])

	def test_two_tills_cannot_sell_the_last_unit_twice(self):
		suffix = uuid.uuid4().hex[:8]
		batch = self._seed_jeans(self.retail, 1, suffix)
		self._sign_in(self.cashier)
		first = pos_checkout(
			f"till-a-{suffix}",
			self.retail,
			[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
			[{"mode": "Cash", "amount": 2700}],
			till="1",
		)
		self.assertTrue(first["sales_invoice"])
		with self.assertRaises(frappe.ValidationError):
			pos_checkout(
				f"till-b-{suffix}",
				self.retail,
				[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
				[{"mode": "Cash", "amount": 2700}],
				till="2",
			)
		self.assertEqual(self._batch_qty(batch, self.retail), 0)

	def test_wholesale_rules_approval_and_distinct_statuses(self):
		suffix = uuid.uuid4().hex[:8]
		batch = self._seed_jeans(self.wholesale, 20, suffix)
		self._sign_in(self.seller)
		if not frappe.db.exists("Item Price", {"item_code": JEANS, "price_list": "Standard Selling"}):
			frappe.get_doc(
				{
					"doctype": "Item Price",
					"item_code": JEANS,
					"price_list": "Standard Selling",
					"selling": 1,
					"price_list_rate": 2700,
					"currency": "LKR",
				}
			).insert(ignore_permissions=True)
		preview = preview_wholesale(
			[
				{"item_code": JEANS, "qty": 3, "size": "32", "batch_no": batch},
				{"item_code": JEANS, "qty": 3, "size": "34", "batch_no": batch},
			],
			tax_rate=10,
		)
		self.assertEqual(preview["discount_percent"], 0)
		self.assertGreater(preview["tax"], 0)
		with self.assertRaises(frappe.ValidationError):
			submit_wholesale(
				f"mix-{suffix}",
				self.wholesale,
				f"Grid {suffix}",
				[
					{"item_code": JEANS, "qty": 2, "size": "32", "rate": 2700, "batch_no": batch},
					{"item_code": JEANS, "qty": 2, "size": "34", "rate": 2700, "batch_no": batch},
				],
			)
		self.assertEqual(MIXED_SIZE_MINIMUM, 6)
		volume = submit_wholesale(
			f"vol-{suffix}",
			self.wholesale,
			f"Volume {suffix}",
			[{"item_code": JEANS, "qty": 10, "rate": 2700, "batch_no": batch, "size": "32"}],
		)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice Item", {"parent": volume["sales_invoice"]}, "rate"), 2), 2430)
		open_customer(f"Limited {suffix}", credit_limit=1000)
		held = sell_credit(
			f"limit-{suffix}",
			self.wholesale,
			f"Limited {suffix}",
			[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
		)
		self.assertFalse(held["posted"])
		self.assertFalse(frappe.db.exists("Sales Invoice", {"customer": held.get("customer") or ""}))
		self._sign_in(self.seller)
		with self.assertRaises(frappe.PermissionError):
			approve_sale(held["approval"])
		self._sign_in(self.approver)
		approved = approve_sale(held["approval"])
		self.assertTrue(approved["sales_invoice"])
		self._sign_in(self.cashier)
		cashier_hold = sell_credit(
			f"disc-{suffix}",
			self.retail,
			f"Disc {suffix}",
			[{"item_code": JEANS, "qty": 1, "batch_no": batch}],
			discount_percent=20,
		)
		self.assertFalse(cashier_hold["posted"])
		self.assertEqual(cashier_hold["reason"], "discount")
		partial = None
		self._sign_in(self.seller)
		partial = sell_credit(
			f"part-{suffix}",
			self.wholesale,
			f"Partial {suffix}",
			[{"item_code": JEANS, "qty": 10, "rate": 2700, "batch_no": batch}],
			deliver_qty=4,
			terms_days=30,
		)
		self.assertEqual(partial["fulfilment_status"], "Partially Fulfilled")
		self.assertEqual(partial["invoice_status"], "Partially Invoiced")
		self.assertEqual(partial["payment_status"], "Unpaid")
		self.assertEqual(partial["backorder_qty"], 6)
		self.assertEqual(partial["delivered_qty"], 4)
		self.assertNotEqual(partial["fulfilment_status"], partial["payment_status"])
		paid = collect_payment(f"part-pay-{suffix}", partial["name"], 4000)
		self.assertEqual(paid["payment_status"], "Partially Paid")
		self.assertNotEqual(paid["payment_status"], partial["fulfilment_status"])
		draft = save_wholesale_step(f"draft-{suffix}", self.wholesale, 1, {"customer": f"Partial {suffix}"})
		step2 = save_wholesale_step(
			f"draft-{suffix}", self.wholesale, 2, {"customer": f"Partial {suffix}", "lines": [{"qty": 4}]}
		)
		self.assertEqual(step2["name"], draft["name"])
		self.assertEqual(step2["step"], 2)
		other = save_wholesale_step(f"draft-b-{suffix}", self.wholesale, 1, {"customer": "Other"})
		self.assertNotEqual(other["name"], draft["name"])
		reserved = quote_and_reserve(
			f"quote-{suffix}",
			self.wholesale,
			f"Reserve {suffix}",
			[{"item_code": JEANS, "qty": 2, "rate": 2700, "batch_no": batch}],
		)
		self.assertTrue(reserved["quotation"])
		self.assertTrue(reserved["sales_order"])
		self.assertFalse(reserved["sales_invoice"])
		self.assertEqual(reserved["reserved_qty"], 2)
		before = self._batch_qty(batch, self.wholesale)
		with self.assertRaises(frappe.ValidationError):
			sell_credit(
				f"eat-reserve-{suffix}",
				self.wholesale,
				f"Reserve {suffix}",
				[{"item_code": JEANS, "qty": before, "rate": 2700, "batch_no": batch}],
			)
		self.assertEqual(self._batch_qty(batch, self.wholesale), before)

	def test_return_window_courier_and_sms_timeout(self):
		suffix = uuid.uuid4().hex[:8]
		batch = self._seed_jeans(self.wholesale, 4, suffix)
		self._sign_in(self.seller)
		open_customer(f"Late {suffix}", phone="0775556677", language="si")
		sold = sell_credit(
			f"late-{suffix}",
			self.wholesale,
			f"Late {suffix}",
			[{"item_code": JEANS, "qty": 1, "rate": 2700, "batch_no": batch}],
			fulfilment_method="pickup",
		)
		frappe.db.set_value("Sales Invoice", sold["sales_invoice"], "posting_date", add_days(today(), -40))
		with self.assertRaises(frappe.ValidationError):
			request_return(f"late-ret-{suffix}", sold["name"], 1)
		self.assertEqual(self._batch_qty(batch, self.wholesale), 3)
		preview = preview_sms("order_confirmation", "si", sold["sales_invoice"])
		self.assertIn("සරතී", preview)
		fake = FakeTextIt()
		fake.timeout_once = True
		set_provider(fake)
		os.environ["TEXTIT_API_KEY"] = "phase4-test-key"
		message = frappe.db.get_value("Sms Message", {"reference_name": sold["sales_invoice"], "event": "order_confirmation"})
		first = deliver(message)
		self.assertEqual(first["status"], "ambiguous")
		self.assertEqual(len(fake.sent), 1)
		second = deliver(message)
		self.assertEqual(second["status"], "accepted")
		self.assertEqual(len(fake.sent), 1)
		self.assertEqual(second["delivered"], 0)
		pickup = frappe.db.get_value("Sms Message", {"reference_name": sold["sales_invoice"], "event": "pickup"})
		self.assertTrue(pickup)
		shipped = ship_cod(
			f"ship-{suffix}",
			sold["sales_invoice"],
			"Lanka Courier",
			[{"item_code": JEANS, "qty": 1, "carton": 1}],
		)
		self.assertIn(shipped["waybill"], shipped["manifest"])
		self.assertTrue(shipped["packing_list"])
		remitted = remit_cod(f"cod-{suffix}", shipped["name"], 2700, 200)
		self.assertEqual(remitted["banked"], 2500)
		self.assertEqual(remitted["outstanding"], 0)
		gl = self._gl([remitted["payment_entry"]])
		self.assertEqual(flt(gl[self._account("Sarathee Bank")].debit, 2), 2500)
		self.assertEqual(flt(gl[self._account("Courier Charges")].debit, 2), 200)
		again = remit_cod(f"cod-{suffix}", shipped["name"], 2700, 200)
		self.assertTrue(again["duplicate"])
		self.assertEqual(self._gl_count([remitted["payment_entry"]]), self._gl_count([again["payment_entry"]]))
		self.assertEqual(normalize_phone("+94 77 123 4567"), "94771234567")
		headers = build_headers("sample")
		self.assertEqual(headers["X-API-VERSION"], "v1")
		self.assertTrue(headers["Authorization"].startswith("Basic "))

	def _phase3_stock(self):
		suffix = uuid.uuid4().hex[:8]
		roll_a = f"P4A-{suffix}"
		roll_b = f"P4B-{suffix}"
		self._sign_in(self.maker)
		receive_rolls(
			idempotency_key=f"p4-receipt-{suffix}",
			supplier=SUPPLIER,
			warehouse=self.factory,
			rolls=[{"roll_id": roll_a, "length_yards": 60}, {"roll_id": roll_b, "length_yards": 40}],
			rate_per_yard_usd=2,
			exchange_rate=300,
			freight_lkr=6000,
			company=COMPANY,
		)
		self._sign_in(self.supervisor)
		released = release_production(
			f"p4-make-{suffix}",
			self.factory,
			[{"roll_id": roll_a, "qty": 30}, {"roll_id": roll_b, "qty": 10}],
			qty=20,
			operator=self.operator,
		)
		self._sign_in(self.maker)
		dispatched = dispatch_transfer(
			f"p4-move-{suffix}",
			self.factory,
			self.wholesale,
			[{"item_code": JEANS, "batch_no": released["finished_batch"], "qty": 12, "uom": "Nos"}],
		)
		self._sign_in(self.receiver)
		receive_transfer(dispatched["name"], f"p4-r10-{suffix}", 10, "First shop receipt")
		receive_transfer(dispatched["name"], f"p4-r2-{suffix}", 2)
		return {"suffix": suffix, "roll_a": roll_a, "roll_b": roll_b, "batch": released["finished_batch"]}

	def _seed_jeans(self, warehouse, qty, suffix):
		frappe.set_user("Administrator")
		batch = f"POS-{suffix}"
		if not frappe.db.exists("Batch", batch):
			frappe.get_doc(
				{"doctype": "Batch", "batch_id": batch, "item": JEANS, "use_batchwise_valuation": 1}
			).insert(ignore_permissions=True)
		_stock_entry(
			"Material Receipt",
			[{"item_code": JEANS, "qty": qty, "t_warehouse": warehouse, "batch_no": batch, "uom": "Nos", "basic_rate": 1620}],
			None,
			warehouse,
		)
		return batch

	def _sign_in(self, user):
		set_request(method="POST", path="/api/method/sarathee_erp.api.sell_credit")
		frappe.local.form_dict = frappe._dict()
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()
		frappe.set_user("Guest")
		login_manager = LoginManager()
		login_manager.authenticate(user=user, pwd=DEV_PASSWORD)
		login_manager.post_login()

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

	def _sle_qty(self, voucher, item_code):
		return flt(
			frappe.db.sql(
				"""
				select ifnull(sum(actual_qty), 0) from `tabStock Ledger Entry`
				where voucher_no=%s and item_code=%s and is_cancelled=0
				""",
				(voucher, item_code),
			)[0][0]
		)

	def _gl(self, vouchers):
		rows = frappe.db.sql(
			"""
			select account, sum(debit) as debit, sum(credit) as credit
			from `tabGL Entry`
			where voucher_no in %s and is_cancelled=0
			group by account
			""",
			[tuple(vouchers)],
			as_dict=True,
		)
		return {row.account: row for row in rows}

	def _gl_count(self, vouchers):
		return frappe.db.count("GL Entry", {"voucher_no": ["in", vouchers], "is_cancelled": 0})

	def _account(self, account_name):
		return frappe.db.get_value("Account", {"company": COMPANY, "account_name": account_name, "is_group": 0})
