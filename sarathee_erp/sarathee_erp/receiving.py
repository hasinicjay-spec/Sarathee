"""Receive fabric rolls into ERPNext stock and the general ledger.

One call creates a Purchase Receipt (material, in the supplier currency) and,
when freight is present, a Landed Cost Voucher. Both are native documents.
A repeated idempotency key returns the original receipt and does not post again.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt, now_datetime, today

from sarathee_erp.constants import COMPANY, CURRENCY, ITEM_CODE, RECEIPT_ROLES, SUPPLIER_CURRENCY, UOM


class ReceiptDenied(frappe.PermissionError):
	pass


def receive_rolls(
	idempotency_key,
	supplier,
	warehouse,
	rolls,
	rate_per_yard_usd=2,
	exchange_rate=300,
	freight_lkr=6000,
	company=None,
	posting_date=None,
):
	key = (idempotency_key or "").strip()
	if not key:
		frappe.throw(_("An idempotency key is required."))

	company = company or _operating_company()
	warehouse = _resolve_warehouse(warehouse, company)
	roll_rows = _parse_rolls(rolls)
	rate = flt(rate_per_yard_usd)
	exchange = flt(exchange_rate)
	freight = flt(freight_lkr)
	if rate <= 0 or exchange <= 0:
		frappe.throw(_("Rate per yard and exchange rate must be greater than zero."))
	if freight < 0:
		frappe.throw(_("Freight cannot be negative."))

	user = frappe.session.user
	existing_name = frappe.db.get_value("Fabric Receipt", {"idempotency_key": key}, "name")
	if existing_name:
		existing = frappe.get_doc("Fabric Receipt", existing_name)
		assert_can_receive(user, existing.warehouse)
		if existing.docstatus == 0:
			existing.flags.actor = user
			existing.submit()
			existing.reload()
			return _serialize(existing, duplicate=False)
		return _serialize(existing, duplicate=True)

	assert_can_receive(user, warehouse)
	_assert_supplier(supplier)
	for row in roll_rows:
		if frappe.db.exists("Fabric Roll", row["roll_id"]) or frappe.db.exists("Batch", row["roll_id"]):
			frappe.throw(_("Roll {0} is already in stock.").format(row["roll_id"]))

	total_yards = sum(row["length_yards"] for row in roll_rows)
	receipt = frappe.get_doc(
		{
			"doctype": "Fabric Receipt",
			"idempotency_key": key,
			"company": company,
			"supplier": supplier,
			"warehouse": warehouse,
			"posting_date": posting_date or today(),
			"rate_per_yard_usd": rate,
			"exchange_rate": exchange,
			"freight_lkr": freight,
			"total_yards": total_yards,
			"material_value_lkr": flt(total_yards * rate * exchange, 2),
			"rolls": roll_rows,
		}
	)
	receipt.flags.actor = user
	receipt.insert(ignore_permissions=True)
	receipt.submit()
	receipt.reload()
	return _serialize(receipt, duplicate=False)


def assert_can_receive(user, warehouse):
	if not user or user == "Guest":
		frappe.throw(_("Sign in to receive fabric."), ReceiptDenied)
	roles = set(frappe.get_roles(user))
	if not roles.intersection(RECEIPT_ROLES):
		frappe.throw(_("You are not allowed to receive fabric rolls."), ReceiptDenied)
	if not frappe.db.exists("User Warehouse Assignment", {"user": user, "warehouse": warehouse}):
		frappe.throw(
			_("You are not assigned to warehouse {0}.").format(warehouse),
			ReceiptDenied,
		)


def validate_receipt(receipt):
	assert_can_receive(frappe.session.user if not receipt.flags.get("actor") else receipt.flags.actor, receipt.warehouse)
	if not receipt.rolls:
		frappe.throw(_("Add at least one roll."))
	seen = set()
	for row in receipt.rolls:
		if row.roll_id in seen:
			frappe.throw(_("Roll {0} is listed twice.").format(row.roll_id))
		seen.add(row.roll_id)
		if flt(row.length_yards) <= 0:
			frappe.throw(_("Roll {0} needs a length in yards.").format(row.roll_id))


def post_receipt(receipt):
	"""Post stock and accounts for a Fabric Receipt that is being submitted."""
	if receipt.purchase_receipt:
		return

	actor = receipt.flags.get("actor") or receipt.owner or frappe.session.user
	previous_user = frappe.session.user
	# The staff user is already authorized. Native stock and account documents
	# are posted as Administrator so ledger permissions stay with those doctypes.
	frappe.set_user("Administrator")
	try:
		_post_receipt_documents(receipt, actor)
	finally:
		frappe.set_user(previous_user)


def _post_receipt_documents(receipt, actor):
	settings = frappe.get_single("Sarathee Settings")
	item_code = settings.fabric_item or ITEM_CODE
	cost_center = frappe.db.get_value("Company", receipt.company, "cost_center")
	price_list = settings.usd_price_list or "USD Buying"

	for row in receipt.rolls:
		batch = frappe.get_doc(
			{
				"doctype": "Batch",
				"batch_id": row.roll_id,
				"item": item_code,
				"supplier": receipt.supplier,
				"use_batchwise_valuation": 1,
				"description": f"Fabric roll {row.roll_id}",
			}
		)
		batch.insert(ignore_permissions=True)

	purchase_receipt = frappe.get_doc(
		{
			"doctype": "Purchase Receipt",
			"supplier": receipt.supplier,
			"company": receipt.company,
			"currency": SUPPLIER_CURRENCY,
			"conversion_rate": receipt.exchange_rate,
			"plc_conversion_rate": receipt.exchange_rate,
			"buying_price_list": price_list,
			"set_posting_time": 1,
			"posting_date": receipt.posting_date,
			"ignore_pricing_rule": 1,
			"items": [
				{
					"item_code": item_code,
					"qty": row.length_yards,
					"received_qty": row.length_yards,
					"rate": receipt.rate_per_yard_usd,
					"price_list_rate": receipt.rate_per_yard_usd,
					"uom": UOM,
					"stock_uom": UOM,
					"conversion_factor": 1,
					"warehouse": receipt.warehouse,
					"batch_no": row.roll_id,
					"use_serial_batch_fields": 1,
					"cost_center": cost_center,
				}
				for row in receipt.rolls
			],
		}
	)
	purchase_receipt.flags.ignore_permissions = True
	purchase_receipt.insert(ignore_permissions=True)
	if flt(purchase_receipt.conversion_rate) != flt(receipt.exchange_rate):
		purchase_receipt.conversion_rate = receipt.exchange_rate
		purchase_receipt.plc_conversion_rate = receipt.exchange_rate
		purchase_receipt.save(ignore_permissions=True)
	purchase_receipt.flags.ignore_permissions = True
	purchase_receipt.submit()

	landed_cost = None
	if flt(receipt.freight_lkr):
		landed_cost = _landed_cost_voucher(receipt, purchase_receipt, settings)
		_finish_reposts(purchase_receipt.name)

	purchase_receipt.reload()
	by_batch = {item.batch_no: item for item in purchase_receipt.items}
	for row in receipt.rolls:
		item = by_batch.get(row.roll_id)
		posted = _batch_posted_value(row.roll_id)
		qty = flt(posted.qty) or flt(row.length_yards)
		if posted.value:
			cost = flt(posted.value, 2)
		else:
			cost = flt(flt(item.valuation_rate) * qty, 2) if item else 0
		per_yard = flt(cost / qty, 2) if qty else 0
		roll = frappe.get_doc(
			{
				"doctype": "Fabric Roll",
				"roll_id": row.roll_id,
				"supplier": receipt.supplier,
				"original_length": row.length_yards,
				"remaining_length": row.length_yards,
				"warehouse": receipt.warehouse,
				"cost": cost,
				"cost_per_yard": per_yard,
				"uom": UOM,
				"company": receipt.company,
				"item_code": item_code,
				"batch": row.roll_id,
				"fabric_receipt": receipt.name,
			}
		)
		roll.insert(ignore_permissions=True)
		row.db_set("landed_cost", cost)
		row.db_set("cost_per_yard", per_yard)
		row.db_set("batch_no", row.roll_id)
		row.db_set("fabric_roll", roll.name)
		_stamp_batch(row.roll_id, row.length_yards, receipt.warehouse, cost)

	audit = frappe.get_doc(
		{
			"doctype": "Fabric Receipt Audit Log",
			"fabric_receipt": receipt.name,
			"actor": actor,
			"action": "Received",
			"acted_on": now_datetime(),
			"warehouse": receipt.warehouse,
			"company": receipt.company,
			"detail": _(
				"Received {0} yards from {1} into {2}. Purchase Receipt {3}."
			).format(receipt.total_yards, receipt.supplier, receipt.warehouse, purchase_receipt.name),
		}
	)
	audit.insert(ignore_permissions=True)
	receipt.db_set("purchase_receipt", purchase_receipt.name)
	receipt.db_set("landed_cost_voucher", landed_cost.name if landed_cost else None)
	receipt.db_set("audit_log", audit.name)


def _landed_cost_voucher(receipt, purchase_receipt, settings):
	account = settings.freight_account or frappe.db.get_value(
		"Account",
		{
			"company": receipt.company,
			"account_name": "Freight and Forwarding Charges",
			"is_group": 0,
		},
	)
	if not account:
		frappe.throw(_("Freight account is not configured for {0}.").format(receipt.company))

	voucher = frappe.get_doc(
		{
			"doctype": "Landed Cost Voucher",
			"company": receipt.company,
			"distribute_charges_based_on": "Qty",
			"naming_series": "MAT-LCV-.YYYY.-",
			"posting_date": receipt.posting_date,
			"purchase_receipts": [
				{
					"receipt_document_type": "Purchase Receipt",
					"receipt_document": purchase_receipt.name,
					"supplier": purchase_receipt.supplier,
					"posting_date": purchase_receipt.posting_date,
					"grand_total": purchase_receipt.base_grand_total,
				}
			],
			"taxes": [
				{
					"description": "Freight",
					"expense_account": account,
					"amount": receipt.freight_lkr,
					"account_currency": CURRENCY,
					"exchange_rate": 1,
				}
			],
		}
	)
	voucher.flags.ignore_permissions = True
	voucher.insert(ignore_permissions=True)
	voucher.flags.ignore_permissions = True
	voucher.submit()
	return voucher


def _finish_reposts(purchase_receipt):
	"""Run a queued valuation repost now so the ledger is final before we respond."""
	pending = frappe.get_all(
		"Repost Item Valuation",
		filters={
			"voucher_no": purchase_receipt,
			"docstatus": 1,
			"status": ["in", ["Queued", "In Progress"]],
		},
		pluck="name",
	)
	if not pending:
		return
	from erpnext.stock.doctype.repost_item_valuation.repost_item_valuation import repost

	for name in pending:
		repost(frappe.get_doc("Repost Item Valuation", name))


def _stamp_batch(batch_no, length, warehouse, cost):
	values = {}
	meta = frappe.get_meta("Batch")
	if meta.has_field("sarathee_original_length"):
		values.update(
			{
				"sarathee_original_length": length,
				"sarathee_remaining_length": length,
				"sarathee_warehouse": warehouse,
				"sarathee_landed_cost": cost,
			}
		)
	if values:
		frappe.db.set_value("Batch", batch_no, values)


def _batch_posted_value(batch_no):
	"""Batch quantity and value live on the batch bundle rows linked from the stock ledger."""
	rows = frappe.db.sql(
		"""
		select ifnull(sum(qty), 0) as qty,
		       ifnull(sum(stock_value_difference), 0) as value
		from `tabSerial and Batch Entry`
		where batch_no = %s and ifnull(is_cancelled, 0) = 0
		""",
		batch_no,
		as_dict=True,
	)
	if rows and rows[0].qty:
		return rows[0]
	rows = frappe.db.sql(
		"""
		select ifnull(sum(actual_qty), 0) as qty,
		       ifnull(sum(stock_value_difference), 0) as value
		from `tabStock Ledger Entry`
		where batch_no = %s and is_cancelled = 0
		""",
		batch_no,
		as_dict=True,
	)
	return rows[0]


def _serialize(receipt, duplicate):
	receipt.reload()
	rolls = []
	for row in receipt.rolls:
		roll = frappe.db.get_value(
			"Fabric Roll",
			row.fabric_roll or row.roll_id,
			[
				"name",
				"roll_id",
				"supplier",
				"original_length",
				"remaining_length",
				"warehouse",
				"cost",
				"cost_per_yard",
				"uom",
			],
			as_dict=True,
		)
		if not roll:
			continue
		rolls.append(
			{
				"roll_id": roll.roll_id,
				"supplier": roll.supplier,
				"original_length": flt(roll.original_length),
				"remaining_length": flt(roll.remaining_length),
				"warehouse": roll.warehouse,
				"cost": flt(roll.cost, 2),
				"cost_per_yard": flt(roll.cost_per_yard, 2),
				"uom": roll.uom,
			}
		)
	audit = frappe.db.get_value(
		"Fabric Receipt Audit Log",
		receipt.audit_log,
		["name", "actor", "acted_on", "action"],
		as_dict=True,
	)
	return {
		"duplicate": duplicate,
		"fabric_receipt": receipt.name,
		"purchase_receipt": receipt.purchase_receipt,
		"landed_cost_voucher": receipt.landed_cost_voucher,
		"company": receipt.company,
		"supplier": receipt.supplier,
		"warehouse": receipt.warehouse,
		"currency": SUPPLIER_CURRENCY,
		"exchange_rate": flt(receipt.exchange_rate),
		"rate_per_yard_usd": flt(receipt.rate_per_yard_usd),
		"freight_lkr": flt(receipt.freight_lkr, 2),
		"material_value_lkr": flt(receipt.material_value_lkr, 2),
		"rolls": rolls,
		"audit_log": audit,
	}


def _parse_rolls(rolls):
	if isinstance(rolls, str):
		rolls = json.loads(rolls)
	if not rolls:
		frappe.throw(_("Add at least one roll."))
	parsed = []
	for row in rolls:
		if isinstance(row, str):
			row = json.loads(row)
		roll_id = (row.get("roll_id") or "").strip()
		length = flt(row.get("length_yards") if row.get("length_yards") is not None else row.get("qty"))
		if not roll_id:
			frappe.throw(_("Each roll needs a roll ID."))
		if length <= 0:
			frappe.throw(_("Roll {0} needs a length in yards.").format(roll_id))
		parsed.append({"roll_id": roll_id, "length_yards": length})
	return parsed


def _resolve_warehouse(warehouse, company):
	if frappe.db.exists("Warehouse", warehouse):
		name = warehouse
	else:
		name = frappe.db.get_value("Warehouse", {"warehouse_name": warehouse, "company": company})
	if not name:
		frappe.throw(_("Warehouse {0} was not found.").format(warehouse))
	owner_company = frappe.db.get_value("Warehouse", name, "company")
	if owner_company != company:
		frappe.throw(_("Warehouse {0} does not belong to {1}.").format(name, company))
	return name


def _assert_supplier(supplier):
	if not frappe.db.exists("Supplier", supplier):
		frappe.throw(_("Supplier {0} was not found.").format(supplier))


def _operating_company():
	if frappe.db.exists("Sarathee Settings", "Sarathee Settings"):
		company = frappe.db.get_single_value("Sarathee Settings", "operating_company")
		if company:
			return company
	return COMPANY


def session_context():
	user = frappe.session.user
	if not user or user == "Guest":
		return {"user": "Guest", "signed_in": False}
	roles = frappe.get_roles(user)
	warehouses = frappe.get_all(
		"User Warehouse Assignment",
		filters={"user": user},
		fields=["warehouse"],
		order_by="warehouse asc",
	)
	names = [row.warehouse for row in warehouses]
	details = []
	if names:
		details = frappe.get_all(
			"Warehouse",
			filters={"name": ["in", names]},
			fields=["name", "warehouse_name", "company"],
			order_by="warehouse_name asc",
		)
	company = _operating_company()
	return {
		"signed_in": True,
		"user": user,
		"full_name": frappe.utils.get_fullname(user),
		"roles": roles,
		"can_receive": bool(set(roles).intersection(RECEIPT_ROLES) and details),
		"can_manufacture": "Production Supervisor" in roles and bool(details),
		"can_operate": "Operator" in roles,
		"can_owner": "Director" in roles,
		"company": company,
		"currency": CURRENCY,
		"country": "Sri Lanka",
		"timezone": frappe.db.get_single_value("System Settings", "time_zone"),
		"warehouses": details,
		"suppliers": frappe.get_all("Supplier", filters={"disabled": 0}, pluck="name", order_by="name asc"),
		"defaults": {
			"supplier": frappe.db.get_single_value("Sarathee Settings", "default_supplier"),
			"rate_per_yard_usd": 2,
			"exchange_rate": 300,
			"freight_lkr": 6000,
			"uom": "Yard",
		},
	}

