"""Local purchases, import shipments, and late freight. One general ledger."""

import frappe
from frappe import _
from frappe.utils import flt, now_datetime, today

from sarathee_erp.access import as_system, loads, require_approver, require_stock_role, require_warehouse
from sarathee_erp.catalog import charge_account, ensure_catalog
from sarathee_erp.constants import COMPANY, CURRENCY, ITEM_CODE, SUPPLIER, SUPPLIER_CURRENCY, UOM
from sarathee_erp.inventory import _audit
from sarathee_erp.receiving import _finish_reposts


def create_local_purchase(idempotency_key, supplier, warehouse, item_code, qty, rate, receive_qty=None):
	"""Requisition, order, partial receipt, inspection, and supplier invoice in LKR."""
	require_warehouse(warehouse)
	key = (idempotency_key or "").strip()
	if not key:
		frappe.throw(_("An idempotency key is required."))
	existing = frappe.db.get_value("Local Purchase", {"idempotency_key": key}, "name")
	if existing:
		return _local_result(existing, duplicate=True)
	receive_qty = flt(receive_qty if receive_qty is not None else qty)
	qty = flt(qty)
	rate = flt(rate)
	if receive_qty <= 0 or receive_qty - qty > 0.0001:
		frappe.throw(_("Received quantity cannot exceed the order."))
	actor = frappe.session.user

	def post():
		schedule = today()
		request = frappe.get_doc(
			{
				"doctype": "Material Request",
				"material_request_type": "Purchase",
				"company": COMPANY,
				"schedule_date": schedule,
				"items": [
					{
						"item_code": item_code,
						"qty": qty,
						"schedule_date": schedule,
						"warehouse": warehouse,
						"uom": frappe.db.get_value("Item", item_code, "stock_uom"),
					}
				],
			}
		)
		request.insert(ignore_permissions=True)
		request.submit()
		order = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"supplier": supplier,
				"company": COMPANY,
				"currency": CURRENCY,
				"conversion_rate": 1,
				"buying_price_list": "Standard Buying",
				"schedule_date": schedule,
				"items": [
					{
						"item_code": item_code,
						"qty": qty,
						"rate": rate,
						"schedule_date": schedule,
						"warehouse": warehouse,
						"uom": frappe.db.get_value("Item", item_code, "stock_uom"),
						"material_request": request.name,
						"material_request_item": request.items[0].name,
					}
				],
			}
		)
		order.insert(ignore_permissions=True)
		order.submit()
		receipt = _purchase_receipt(
			supplier=supplier,
			warehouse=warehouse,
			currency=CURRENCY,
			exchange_rate=1,
			lines=[
				{
					"item_code": item_code,
					"qty": receive_qty,
					"rate": rate,
					"warehouse": warehouse,
					"purchase_order": order.name,
					"purchase_order_item": order.items[0].name,
				}
			],
		)
		if not frappe.db.get_value("Item", item_code, "inspection_required_before_purchase"):
			frappe.db.set_value("Item", item_code, "inspection_required_before_purchase", 1)
		inspection = frappe.get_doc(
			{
				"doctype": "Quality Inspection",
				"naming_series": "MAT-QA-.YYYY.-",
				"report_date": schedule,
				"inspection_type": "Incoming",
				"reference_type": "Purchase Receipt",
				"reference_name": receipt.name,
				"item_code": item_code,
				"sample_size": receive_qty,
				"inspected_by": actor,
				"status": "Accepted",
			}
		)
		inspection.insert(ignore_permissions=True)
		inspection.submit()
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice

		invoice = make_purchase_invoice(receipt.name)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		doc = frappe.get_doc(
			{
				"doctype": "Local Purchase",
				"idempotency_key": key,
				"company": COMPANY,
				"supplier": supplier,
				"warehouse": warehouse,
				"material_request": request.name,
				"purchase_order": order.name,
				"purchase_receipt": receipt.name,
				"quality_inspection": inspection.name,
				"purchase_invoice": invoice.name,
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	name = as_system(post)
	_audit("Local Purchase", name, actor, None, "Purchased", "Local purchase posted")
	return _local_result(name, duplicate=False)


def post_import_shipment(
	idempotency_key,
	warehouse,
	rolls,
	rate_per_yard_usd=2,
	exchange_rate=300,
	freight=0,
	insurance=0,
	duty=0,
	clearance=0,
	inland_transport=0,
	recoverable_tax=0,
	allocation="Value",
	manual_shares=None,
	manual_approved=False,
	requested_by=None,
	container_no=None,
	packing_list=None,
	bill_of_lading=None,
	customs_reference=None,
	clearing_agent=None,
	eta=None,
	supplier=None,
):
	"""Link an import and allocate landed cost. Manual splits need a second person."""
	require_warehouse(warehouse)
	ensure_catalog()
	key = (idempotency_key or "").strip()
	existing = frappe.db.get_value("Import Shipment", {"idempotency_key": key}, "name")
	if existing:
		return _import_result(existing, duplicate=True)
	rolls = loads(rolls)
	manual_shares = loads(manual_shares)
	if allocation == "Manual":
		if not manual_approved or not requested_by:
			frappe.throw(
				_("A manual landed-cost split has to be approved by a different person before it posts."),
				frappe.PermissionError,
			)
		require_approver(requested_by)
	charges = {
		"freight": flt(freight),
		"insurance": flt(insurance),
		"duty": flt(duty),
		"clearance": flt(clearance),
		"inland_transport": flt(inland_transport),
		"recoverable_tax": flt(recoverable_tax),
	}
	charge_total = sum(charges.values())
	lines = []
	for roll in rolls:
		qty = flt(roll.get("length_yards"))
		amount = flt(qty * flt(rate_per_yard_usd) * flt(exchange_rate), 2)
		lines.append({**roll, "qty": qty, "amount": amount, "weight": flt(roll.get("weight_kg"))})
	shares = _allocate(lines, charge_total, allocation, manual_shares)
	actor = frappe.session.user

	def post():
		supplier_name = supplier or SUPPLIER
		receipt = _purchase_receipt(
			supplier=supplier_name,
			warehouse=warehouse,
			currency=SUPPLIER_CURRENCY,
			exchange_rate=flt(exchange_rate),
			lines=[
				{
					"item_code": ITEM_CODE,
					"qty": line["qty"],
					"rate": flt(rate_per_yard_usd),
					"warehouse": warehouse,
					"batch_no": line["roll_id"],
					"uom": UOM,
				}
				for line in lines
			],
		)
		lcv = _landed_cost(receipt, charges, shares, allocation)
		_finish_reposts(receipt.name)
		receipt.reload()
		by_batch = {row.batch_no: row for row in receipt.items}
		roll_costs = []
		for line, share in zip(lines, shares, strict=True):
			posted = _batch_value(line["roll_id"])
			cost = flt(posted, 2) or flt(line["amount"] + share, 2)
			per_yard = flt(cost / line["qty"], 2) if line["qty"] else 0
			if frappe.db.exists("Fabric Roll", line["roll_id"]):
				roll = frappe.get_doc("Fabric Roll", line["roll_id"])
			else:
				roll = frappe.get_doc({"doctype": "Fabric Roll", "roll_id": line["roll_id"]})
			roll.update(
				{
					"supplier": supplier_name,
					"shipment": key,
					"dye_lot": line.get("dye_lot"),
					"width": line.get("width"),
					"specification": line.get("specification"),
					"weight_kg": line.get("weight_kg"),
					"original_length": line["qty"],
					"remaining_length": line["qty"],
					"warehouse": warehouse,
					"company": COMPANY,
					"item_code": ITEM_CODE,
					"uom": UOM,
					"cost": cost,
					"cost_per_yard": per_yard,
					"batch": line["roll_id"],
				}
			)
			if roll.is_new():
				roll.insert(ignore_permissions=True)
			else:
				roll.save(ignore_permissions=True)
			item = by_batch.get(line["roll_id"])
			roll_costs.append(
				{
					"roll_id": line["roll_id"],
					"qty": line["qty"],
					"material_lkr": line["amount"],
					"allocated_charges": share,
					"cost": cost,
					"cost_per_yard": per_yard,
					"valuation_rate": flt(item.valuation_rate) if item else per_yard,
				}
			)
		material_lkr = sum(line["amount"] for line in lines)
		doc = frappe.get_doc(
			{
				"doctype": "Import Shipment",
				"idempotency_key": key,
				"company": COMPANY,
				"supplier": supplier_name,
				"warehouse": warehouse,
				"currency": SUPPLIER_CURRENCY,
				"exchange_rate": flt(exchange_rate),
				"material_lkr": material_lkr,
				"freight": charges["freight"],
				"insurance": charges["insurance"],
				"duty": charges["duty"],
				"clearance": charges["clearance"],
				"inland_transport": charges["inland_transport"],
				"recoverable_tax": charges["recoverable_tax"],
				"allocation": allocation,
				"container_no": container_no,
				"packing_list": packing_list,
				"bill_of_lading": bill_of_lading,
				"customs_reference": customs_reference,
				"clearing_agent": clearing_agent,
				"eta": eta,
				"purchase_receipt": receipt.name,
				"landed_cost_voucher": lcv.name if lcv else None,
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name, roll_costs

	name, roll_costs = as_system(post)
	result = _import_result(name, duplicate=False)
	result["rolls"] = roll_costs
	return result


def post_late_freight(idempotency_key, purchase_receipt, amount):
	"""A freight invoice after some yards were issued. Remaining and issued values both move once."""
	require_stock_role()
	key = (idempotency_key or "").strip()
	existing = frappe.db.get_value("Late Freight", {"idempotency_key": key}, "name")
	if existing:
		return _late_result(existing, duplicate=True)
	amount = flt(amount)
	if amount <= 0:
		frappe.throw(_("Late freight must be greater than zero."))
	receipt = frappe.get_doc("Purchase Receipt", purchase_receipt)
	require_warehouse(receipt.items[0].warehouse)
	before = _valuation_snapshot(receipt)
	actor = frappe.session.user

	def post():
		lcv = _landed_cost(
			receipt,
			{"freight": amount, "insurance": 0, "duty": 0, "clearance": 0, "inland_transport": 0, "recoverable_tax": 0},
			None,
			"Quantity",
		)
		_finish_reposts(receipt.name)
		after = _valuation_snapshot(receipt)
		doc = frappe.get_doc(
			{
				"doctype": "Late Freight",
				"idempotency_key": key,
				"purchase_receipt": receipt.name,
				"landed_cost_voucher": lcv.name,
				"amount": amount,
				"remaining_before": before["remaining"],
				"remaining_after": after["remaining"],
				"issued_before": before["issued"],
				"issued_after": after["issued"],
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	name = as_system(post)
	_audit("Late Freight", name, actor, None, "Posted", f"Late freight {amount}")
	return _late_result(name, duplicate=False)


def _allocate(lines, total, method, manual_shares):
	if method == "Manual":
		shares = [flt(value) for value in (manual_shares or [])]
		if len(shares) != len(lines) or abs(sum(shares) - flt(total)) > 0.05:
			frappe.throw(_("Manual shares have to add up to the charges."))
		return shares
	if method == "Quantity":
		basis = [flt(line["qty"]) for line in lines]
	elif method == "Weight":
		basis = [flt(line["weight"]) for line in lines]
	else:
		basis = [flt(line["amount"]) for line in lines]
	base = sum(basis)
	if base <= 0:
		frappe.throw(_("Cannot allocate landed cost because the {0} basis is zero.").format(method))
	shares = [flt(total * value / base, 2) for value in basis]
	shares[-1] = flt(total - sum(shares[:-1]), 2)
	return shares


def _landed_cost(receipt, charges, shares, allocation):
	account_for = {
		"freight": "Freight and Forwarding Charges",
		"insurance": "Import Insurance",
		"duty": "Import Duty",
		"clearance": "Import Clearance",
		"inland_transport": "Inland Transport",
		"recoverable_tax": "Recoverable Import Tax",
	}
	taxes = []
	for key, account_name in account_for.items():
		if flt(charges.get(key)) <= 0:
			continue
		taxes.append(
			{
				"description": key.replace("_", " ").title(),
				"expense_account": charge_account(account_name),
				"amount": flt(charges[key]),
				"account_currency": CURRENCY,
				"exchange_rate": 1,
			}
		)
	if not taxes:
		return None
	basis = {"Value": "Amount", "Quantity": "Qty", "Weight": "Distribute Manually", "Manual": "Distribute Manually"}[
		allocation
	]
	voucher = frappe.get_doc(
		{
			"doctype": "Landed Cost Voucher",
			"company": receipt.company,
			"distribute_charges_based_on": basis,
			"naming_series": "MAT-LCV-.YYYY.-",
			"posting_date": receipt.posting_date or today(),
			"purchase_receipts": [
				{
					"receipt_document_type": "Purchase Receipt",
					"receipt_document": receipt.name,
					"supplier": receipt.supplier,
					"posting_date": receipt.posting_date,
					"grand_total": receipt.base_grand_total,
				}
			],
			"taxes": taxes,
		}
	)
	if basis == "Distribute Manually":
		voucher.get_items_from_purchase_receipts()
		for row, share in zip(voucher.items, shares, strict=False):
			row.applicable_charges = share
	voucher.flags.ignore_permissions = True
	voucher.insert(ignore_permissions=True)
	voucher.submit()
	return voucher


def _purchase_receipt(supplier, warehouse, currency, exchange_rate, lines):
	cost_center = frappe.db.get_value("Company", COMPANY, "cost_center")
	items = []
	for line in lines:
		if line.get("batch_no") and not frappe.db.exists("Batch", line["batch_no"]):
			frappe.get_doc(
				{
					"doctype": "Batch",
					"batch_id": line["batch_no"],
					"item": line["item_code"],
					"supplier": supplier,
					"use_batchwise_valuation": 1,
				}
			).insert(ignore_permissions=True)
		uom = line.get("uom") or frappe.db.get_value("Item", line["item_code"], "stock_uom")
		items.append(
			{
				"item_code": line["item_code"],
				"qty": line["qty"],
				"received_qty": line["qty"],
				"rate": line["rate"],
				"price_list_rate": line["rate"],
				"warehouse": warehouse,
				"uom": uom,
				"stock_uom": uom,
				"conversion_factor": 1,
				"cost_center": cost_center,
				"batch_no": line.get("batch_no"),
				"use_serial_batch_fields": 1 if line.get("batch_no") else 0,
				"purchase_order": line.get("purchase_order"),
				"purchase_order_item": line.get("purchase_order_item"),
			}
		)
	price_list = "USD Buying" if currency == SUPPLIER_CURRENCY else "Standard Buying"
	receipt = frappe.get_doc(
		{
			"doctype": "Purchase Receipt",
			"supplier": supplier,
			"company": COMPANY,
			"currency": currency,
			"conversion_rate": exchange_rate,
			"plc_conversion_rate": exchange_rate,
			"buying_price_list": price_list,
			"set_posting_time": 1,
			"posting_date": today(),
			"ignore_pricing_rule": 1,
			"items": items,
		}
	)
	receipt.insert(ignore_permissions=True)
	receipt.submit()
	return receipt


def _batch_value(batch_no):
	row = frappe.db.sql(
		"""
		select ifnull(sum(stock_value_difference), 0) from `tabSerial and Batch Entry`
		where batch_no = %s and ifnull(is_cancelled, 0) = 0
		""",
		batch_no,
	)
	return flt(row[0][0]) if row else 0


def _valuation_snapshot(receipt):
	remaining = 0
	issued = 0
	for item in receipt.items:
		if not item.batch_no:
			continue
		rows = frappe.db.sql(
			"""
			select qty, stock_value_difference, voucher_type
			from `tabSerial and Batch Entry`
			where batch_no = %s and ifnull(is_cancelled, 0) = 0
			""",
			item.batch_no,
			as_dict=True,
		)
		for row in rows:
			if flt(row.qty) > 0 and row.voucher_type == "Purchase Receipt":
				remaining += flt(row.stock_value_difference)
			elif flt(row.qty) < 0 or row.voucher_type == "Stock Entry":
				issued += abs(flt(row.stock_value_difference))
				if flt(row.qty) > 0:
					remaining += flt(row.stock_value_difference)
	# Remaining is the net batch value still on hand.
	net = 0
	issue_value = 0
	for item in receipt.items:
		if not item.batch_no:
			continue
		net += _batch_value(item.batch_no)
		issue_rows = frappe.db.sql(
			"""
			select ifnull(sum(abs(stock_value_difference)), 0)
			from `tabSerial and Batch Entry`
			where batch_no = %s and ifnull(is_cancelled, 0) = 0 and qty < 0
			""",
			item.batch_no,
		)
		issue_value += flt(issue_rows[0][0]) if issue_rows else 0
	return {"remaining": flt(net, 2), "issued": flt(issue_value, 2)}


def _local_result(name, duplicate):
	doc = frappe.get_doc("Local Purchase", name)
	invoice = frappe.get_doc("Purchase Invoice", doc.purchase_invoice)
	order = frappe.get_doc("Purchase Order", doc.purchase_order)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"material_request": doc.material_request,
		"purchase_order": doc.purchase_order,
		"purchase_receipt": doc.purchase_receipt,
		"quality_inspection": doc.quality_inspection,
		"purchase_invoice": doc.purchase_invoice,
		"outstanding": flt(invoice.outstanding_amount, 2),
		"ordered_qty": flt(order.items[0].qty),
		"received_qty": flt(order.items[0].received_qty),
	}


def _import_result(name, duplicate):
	doc = frappe.get_doc("Import Shipment", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"purchase_receipt": doc.purchase_receipt,
		"landed_cost_voucher": doc.landed_cost_voucher,
		"currency": doc.currency,
		"exchange_rate": flt(doc.exchange_rate),
		"material_lkr": flt(doc.material_lkr, 2),
		"freight": flt(doc.freight, 2),
		"insurance": flt(doc.insurance, 2),
		"duty": flt(doc.duty, 2),
		"clearance": flt(doc.clearance, 2),
		"inland_transport": flt(doc.inland_transport, 2),
		"recoverable_tax": flt(doc.recoverable_tax, 2),
		"allocation": doc.allocation,
	}


def _late_result(name, duplicate):
	doc = frappe.get_doc("Late Freight", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"landed_cost_voucher": doc.landed_cost_voucher,
		"amount": flt(doc.amount, 2),
		"remaining_before": flt(doc.remaining_before, 2),
		"remaining_after": flt(doc.remaining_after, 2),
		"issued_before": flt(doc.issued_before, 2),
		"issued_after": flt(doc.issued_after, 2),
	}


