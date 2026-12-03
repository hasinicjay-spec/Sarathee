"""Quantities, transfers, and approved stock counts. One stock ledger."""

import frappe
from frappe import _
from frappe.utils import flt, now_datetime, nowtime, today

from sarathee_erp.access import as_system, loads, require_approver, require_stock_role, require_warehouse
from sarathee_erp.constants import COMPANY


def stock_position(item_code, warehouse):
	require_warehouse(warehouse)
	bin_qty = frappe.db.get_value(
		"Bin",
		{"item_code": item_code, "warehouse": warehouse},
		["actual_qty", "reserved_qty", "ordered_qty"],
		as_dict=True,
	) or frappe._dict(actual_qty=0, reserved_qty=0, ordered_qty=0)
	on_hand = flt(bin_qty.actual_qty)
	reserved = flt(bin_qty.reserved_qty)
	return {
		"item_code": item_code,
		"warehouse": warehouse,
		"on_hand": on_hand,
		"reserved": reserved,
		"available": on_hand - reserved,
		"incoming": flt(bin_qty.ordered_qty),
		"in_transit": _bucket_qty(item_code, "Goods In Transit"),
		"damaged": _bucket_qty(item_code, "Damaged"),
		"quarantined": _bucket_qty(item_code, "Quarantine"),
	}


def stock_card(item_code, warehouse):
	require_warehouse(warehouse)
	return frappe.get_all(
		"Stock Ledger Entry",
		filters={"item_code": item_code, "warehouse": warehouse, "is_cancelled": 0},
		fields=["name", "posting_date", "posting_time", "actual_qty", "qty_after_transaction", "voucher_type", "voucher_no", "stock_value_difference"],
		order_by="posting_date asc, posting_time asc, creation asc",
	)


def batch_history(batch_no):
	require_stock_role()
	return frappe.db.sql(
		"""
		select name, qty, warehouse, voucher_type, voucher_no, posting_datetime, stock_value_difference
		from `tabSerial and Batch Entry`
		where batch_no = %s and ifnull(is_cancelled, 0) = 0
		order by posting_datetime asc, creation asc
		""",
		batch_no,
		as_dict=True,
	)


def low_stock_alerts(warehouse):
	require_warehouse(warehouse)
	rows = frappe.get_all(
		"Item Reorder",
		filters={"warehouse": warehouse, "parenttype": "Item"},
		fields=["parent", "warehouse_reorder_level"],
	)
	alerts = []
	for row in rows:
		position = stock_position(item_code=row.parent, warehouse=warehouse)
		# stock_position checks the warehouse again; the caller is already allowed.
		if flt(position["available"]) <= flt(row.warehouse_reorder_level):
			alerts.append(
				{
					"item_code": row.parent,
					"warehouse": warehouse,
					"available": position["available"],
					"reorder_level": flt(row.warehouse_reorder_level),
				}
			)
	return alerts


def set_reorder_level(item_code, warehouse, level):
	require_warehouse(warehouse)

	def update():
		item = frappe.get_doc("Item", item_code)
		match = None
		for row in item.get("reorder_levels") or []:
			if row.warehouse == warehouse:
				match = row
		if match:
			match.warehouse_reorder_level = flt(level)
			match.warehouse_reorder_qty = flt(level)
		else:
			item.append(
				"reorder_levels",
				{
					"warehouse": warehouse,
					"warehouse_reorder_level": flt(level),
					"warehouse_reorder_qty": flt(level),
					"material_request_type": "Purchase",
				},
			)
		item.save(ignore_permissions=True)

	as_system(update)
	return {"item_code": item_code, "warehouse": warehouse, "reorder_level": flt(level)}


def issue_stock(warehouse, item_code, qty, batch_no=None):
	"""Issue stock out of a warehouse. Reduces a fabric roll's remaining length."""
	require_warehouse(warehouse)
	qty = flt(qty)
	if qty <= 0:
		frappe.throw(_("Issue quantity must be greater than zero."))
	on_hand = _on_hand(item_code, warehouse, batch_no)
	if qty > on_hand + 0.0001:
		frappe.throw(_("Cannot issue more than the quantity on hand."), frappe.ValidationError)
	actor = frappe.session.user

	def post():
		entry = _stock_entry(
			"Material Issue",
			[{"item_code": item_code, "qty": qty, "s_warehouse": warehouse, "batch_no": batch_no, "uom": frappe.db.get_value("Item", item_code, "stock_uom")}],
			warehouse,
			None,
		)
		_move_roll(batch_no, warehouse, -qty)
		return entry.name

	name = as_system(post)
	_audit("Stock Entry", name, actor, None, "Issued", f"Issued {qty}")
	return {"stock_entry": name, "on_hand": _on_hand(item_code, warehouse, batch_no)}


def dispatch_transfer(idempotency_key, source, destination, lines):
	"""Move stock into the transit warehouse. Oversell is rejected."""
	require_warehouse(source)
	lines = _lines(lines)
	key = (idempotency_key or "").strip()
	if not key:
		frappe.throw(_("An idempotency key is required."))
	existing = frappe.db.get_value("Stock Transfer", {"idempotency_key": key}, "name")
	if existing:
		return _transfer_result(existing, duplicate=True)
	source = _warehouse(source)
	destination = _warehouse(destination)
	if source == destination:
		frappe.throw(_("Source and destination have to be different."))
	for line in lines:
		if line.get("batch_no"):
			available = _on_hand(line["item_code"], source, line["batch_no"])
		else:
			available = stock_position(line["item_code"], source)["available"]
		if flt(line["qty"]) > available + 0.0001:
			frappe.throw(
				_("Not enough available stock of {0} at {1}.").format(line["item_code"], source),
				frappe.ValidationError,
			)
	transit = _warehouse("Goods In Transit")
	actor = frappe.session.user

	def post():
		entry = _stock_entry(
			"Material Transfer",
			[
				{
					"item_code": line["item_code"],
					"qty": line["qty"],
					"s_warehouse": source,
					"t_warehouse": transit,
					"batch_no": line.get("batch_no"),
					"uom": line.get("uom") or "Yard",
				}
				for line in lines
			],
			source,
			transit,
		)
		doc = frappe.get_doc(
			{
				"doctype": "Stock Transfer",
				"idempotency_key": key,
				"company": COMPANY,
				"source_warehouse": source,
				"destination_warehouse": destination,
				"transit_warehouse": transit,
				"status": "Dispatched",
				"dispatch_stock_entry": entry.name,
				"lines": [
					{
						"item_code": line["item_code"],
						"batch_no": line.get("batch_no"),
						"qty": line["qty"],
						"received_qty": 0,
						"uom": line.get("uom") or "Yard",
					}
					for line in lines
				],
			}
		)
		doc.insert(ignore_permissions=True)
		for line in lines:
			_move_roll(line.get("batch_no"), transit, 0)
		return doc.name

	name = as_system(post)
	_audit("Stock Transfer", name, actor, None, "Dispatched", "Dispatched to transit")
	return _transfer_result(name, duplicate=False)


def receive_transfer(transfer, idempotency_key, qty, difference_reason=None):
	"""Receive some or all of a dispatched transfer into the destination."""
	key = (idempotency_key or "").strip()
	if not key:
		frappe.throw(_("An idempotency key is required."))
	existing = frappe.db.get_value("Stock Transfer Receipt", {"idempotency_key": key}, "name")
	if existing:
		receipt = frappe.get_doc("Stock Transfer Receipt", existing)
		require_warehouse(frappe.db.get_value("Stock Transfer", receipt.stock_transfer, "destination_warehouse"))
		return _transfer_result(receipt.stock_transfer, duplicate=True)
	doc = frappe.get_doc("Stock Transfer", transfer)
	require_warehouse(doc.destination_warehouse)
	if doc.status not in ("Dispatched", "Partially Received"):
		frappe.throw(_("This transfer is not waiting for a receipt."))
	remaining = sum(flt(row.qty) - flt(row.received_qty) for row in doc.lines)
	qty = flt(qty)
	if qty <= 0 or qty - remaining > 0.0001:
		frappe.throw(_("Receipt quantity has to be within the quantity still in transit."))
	if qty < remaining - 0.0001 and not (difference_reason or "").strip():
		frappe.throw(_("A partial receipt needs a difference reason."))
	actor = frappe.session.user

	def post():
		left = qty
		entry_rows = []
		for row in doc.lines:
			open_qty = flt(row.qty) - flt(row.received_qty)
			take = min(open_qty, left)
			if take <= 0:
				continue
			entry_rows.append(
				{
					"item_code": row.item_code,
					"qty": take,
					"s_warehouse": doc.transit_warehouse,
					"t_warehouse": doc.destination_warehouse,
					"batch_no": row.batch_no,
					"uom": row.uom or "Yard",
				}
			)
			row.received_qty = flt(row.received_qty) + take
			left -= take
			_move_roll(row.batch_no, doc.destination_warehouse, 0)
		entry = _stock_entry("Material Transfer", entry_rows, doc.transit_warehouse, doc.destination_warehouse)
		receipt = frappe.get_doc(
			{
				"doctype": "Stock Transfer Receipt",
				"idempotency_key": key,
				"stock_transfer": doc.name,
				"qty": qty,
				"difference_reason": difference_reason,
				"stock_entry": entry.name,
			}
		)
		receipt.insert(ignore_permissions=True)
		doc.status = "Received" if abs(sum(flt(row.qty) - flt(row.received_qty) for row in doc.lines)) < 0.0001 else "Partially Received"
		doc.save(ignore_permissions=True)
		return doc.name

	name = as_system(post)
	_audit("Stock Transfer", name, actor, None, "Received", difference_reason or "Receipt posted")
	return _transfer_result(name, duplicate=False)


def close_transfer(transfer, difference_reason=None):
	require_stock_role()
	doc = frappe.get_doc("Stock Transfer", transfer)
	require_warehouse(doc.destination_warehouse)
	remaining = sum(flt(row.qty) - flt(row.received_qty) for row in doc.lines)
	if remaining > 0.0001 and not (difference_reason or "").strip():
		frappe.throw(_("Closing a transfer that is still short needs a difference reason."))
	if doc.status == "Closed":
		return _transfer_result(doc.name, duplicate=True)
	doc.status = "Closed" if remaining <= 0.0001 else doc.status
	if remaining <= 0.0001:
		doc.save(ignore_permissions=True)
	_audit("Stock Transfer", doc.name, frappe.session.user, None, "Closed", difference_reason or "Fully received")
	return _transfer_result(doc.name, duplicate=False)


def record_blind_count(warehouse, item_code, counted_qty, batch_no=None):
	"""Store a count without telling the counter what the books say."""
	require_warehouse(warehouse)
	book = _on_hand(item_code, warehouse, batch_no)
	doc = frappe.get_doc(
		{
			"doctype": "Stock Count",
			"company": COMPANY,
			"warehouse": warehouse,
			"item_code": item_code,
			"batch_no": batch_no,
			"counted_qty": flt(counted_qty),
			"book_qty": book,
			"requester": frappe.session.user,
			"status": "Pending",
			"count_started": now_datetime(),
		}
	)
	doc.insert(ignore_permissions=True)
	return {"name": doc.name, "counted_qty": flt(counted_qty), "status": "Pending", "warehouse": warehouse}


def review_count(name):
	require_stock_role()
	doc = frappe.get_doc("Stock Count", name)
	require_warehouse(doc.warehouse)
	current = _on_hand(doc.item_code, doc.warehouse, doc.batch_no)
	movements = frappe.get_all(
		"Stock Ledger Entry",
		filters={
			"item_code": doc.item_code,
			"warehouse": doc.warehouse,
			"is_cancelled": 0,
			"creation": [">", doc.count_started],
		},
		fields=["posting_date", "actual_qty", "voucher_type", "voucher_no", "stock_value_difference"],
	)
	return {
		"name": doc.name,
		"counted_qty": flt(doc.counted_qty),
		"book_qty": flt(doc.book_qty),
		"variance": flt(doc.counted_qty) - flt(doc.book_qty),
		"current_on_hand": current,
		"intervening_movements": movements,
		"status": doc.status,
		"requester": doc.requester,
	}


def decide_count(name, decision, reason):
	doc = frappe.get_doc("Stock Count", name)
	if doc.status in ("Approved", "Rejected"):
		require_warehouse(doc.warehouse)
		return _count_result(doc, duplicate=True)
	approver = require_approver(doc.requester)
	require_warehouse(doc.warehouse)
	if decision not in ("Approved", "Rejected"):
		frappe.throw(_("Decision must be Approved or Rejected."))
	if not (reason or "").strip():
		frappe.throw(_("A stock adjustment needs a reason."))
	if decision == "Rejected":
		doc.status = "Rejected"
		doc.approver = approver
		doc.decision_reason = reason
		doc.save(ignore_permissions=True)
		_audit("Stock Count", doc.name, doc.requester, approver, "Rejected", reason)
		return _count_result(doc, duplicate=False)

	def post():
		current = _on_hand(doc.item_code, doc.warehouse, doc.batch_no)
		delta = flt(doc.counted_qty) - current
		entry_name = None
		uom = frappe.db.get_value("Item", doc.item_code, "stock_uom") or "Nos"
		if abs(delta) > 0.0001:
			if delta > 0:
				entry = _stock_entry(
					"Material Receipt",
					[
						{
							"item_code": doc.item_code,
							"qty": delta,
							"t_warehouse": doc.warehouse,
							"batch_no": doc.batch_no,
							"uom": uom,
							"basic_rate": _batch_rate(doc.item_code, doc.batch_no),
						}
					],
					None,
					doc.warehouse,
				)
			else:
				entry = _stock_entry(
					"Material Issue",
					[
						{
							"item_code": doc.item_code,
							"qty": abs(delta),
							"s_warehouse": doc.warehouse,
							"batch_no": doc.batch_no,
							"uom": uom,
						}
					],
					doc.warehouse,
					None,
				)
			entry_name = entry.name
		doc.status = "Approved"
		doc.approver = approver
		doc.decision_reason = reason
		doc.stock_entry = entry_name
		doc.save(ignore_permissions=True)
		return doc

	doc = as_system(post)
	_audit("Stock Count", doc.name, doc.requester, approver, "Approved", reason)
	return _count_result(doc, duplicate=False)


def _count_result(doc, duplicate):
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"status": doc.status,
		"stock_entry": doc.stock_entry,
		"on_hand": _on_hand(doc.item_code, doc.warehouse, doc.batch_no),
	}


def _transfer_result(name, duplicate):
	doc = frappe.get_doc("Stock Transfer", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"status": doc.status,
		"source_warehouse": doc.source_warehouse,
		"destination_warehouse": doc.destination_warehouse,
		"transit_warehouse": doc.transit_warehouse,
		"dispatch_stock_entry": doc.dispatch_stock_entry,
		"lines": [
			{"item_code": row.item_code, "batch_no": row.batch_no, "qty": flt(row.qty), "received_qty": flt(row.received_qty)}
			for row in doc.lines
		],
		"in_transit": sum(flt(row.qty) - flt(row.received_qty) for row in doc.lines),
	}


def _lines(lines):
	lines = loads(lines) or []
	parsed = []
	for row in lines:
		parsed.append(
			{
				"item_code": row.get("item_code"),
				"batch_no": row.get("batch_no"),
				"qty": flt(row.get("qty")),
				"uom": row.get("uom") or "Yard",
			}
		)
		if parsed[-1]["qty"] <= 0 or not parsed[-1]["item_code"]:
			frappe.throw(_("Each transfer line needs an item and a quantity."))
	if not parsed:
		frappe.throw(_("Add at least one line."))
	return parsed


def _warehouse(name):
	from sarathee_erp.setup import warehouse_for

	if frappe.db.exists("Warehouse", name):
		return name
	found = frappe.db.get_value("Warehouse", {"warehouse_name": name, "company": COMPANY}, "name")
	if found:
		return found
	return warehouse_for(name)


def _bucket_qty(item_code, warehouse_name):
	warehouse = frappe.db.get_value("Warehouse", {"warehouse_name": warehouse_name, "company": COMPANY}, "name")
	if not warehouse:
		return 0
	return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))


def _on_hand(item_code, warehouse, batch_no=None):
	if batch_no:
		row = frappe.db.sql(
			"""
			select ifnull(sum(qty), 0) from `tabSerial and Batch Entry`
			where batch_no = %s and warehouse = %s and ifnull(is_cancelled, 0) = 0
			""",
			(batch_no, warehouse),
		)[0][0]
		return flt(row)
	return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))


def _batch_rate(item_code, batch_no):
	if not batch_no:
		return 0
	rate = frappe.db.sql(
		"""
		select stock_value_difference / qty from `tabSerial and Batch Entry`
		where batch_no = %s and qty > 0 and ifnull(is_cancelled, 0) = 0
		order by creation desc limit 1
		""",
		batch_no,
	)
	if rate and rate[0][0]:
		return flt(rate[0][0])
	return flt(frappe.db.get_value("Item", item_code, "valuation_rate"))


def _stock_entry(purpose, rows, source, target):
	type_name = purpose
	items = []
	cost_center = frappe.db.get_value("Company", COMPANY, "cost_center")
	expense = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_type": "Stock Adjustment", "is_group": 0}, "name"
	)
	for row in rows:
		item = {
			"item_code": row["item_code"],
			"qty": row["qty"],
			"uom": row.get("uom") or frappe.db.get_value("Item", row["item_code"], "stock_uom"),
			"stock_uom": frappe.db.get_value("Item", row["item_code"], "stock_uom"),
			"conversion_factor": 1,
			"cost_center": cost_center,
			"use_serial_batch_fields": 1 if row.get("batch_no") else 0,
			"batch_no": row.get("batch_no"),
		}
		if row.get("basic_rate") is not None:
			item["basic_rate"] = row["basic_rate"]
		if source and purpose != "Material Receipt":
			item["s_warehouse"] = row.get("s_warehouse") or source
		if target and purpose != "Material Issue":
			item["t_warehouse"] = row.get("t_warehouse") or target
		if purpose == "Material Issue" and expense:
			item["expense_account"] = expense
		items.append(item)
	entry = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": type_name,
			"purpose": purpose,
			"company": COMPANY,
			"set_posting_time": 1,
			"posting_date": today(),
			"posting_time": nowtime(),
			"from_warehouse": source if purpose != "Material Receipt" else None,
			"to_warehouse": target if purpose != "Material Issue" else None,
			"items": items,
		}
	)
	entry.insert(ignore_permissions=True)
	entry.submit()
	return entry


def _move_roll(batch_no, warehouse, qty_delta):
	if not batch_no or not frappe.db.exists("Fabric Roll", batch_no):
		return
	roll = frappe.get_doc("Fabric Roll", batch_no)
	roll.warehouse = warehouse
	if qty_delta:
		roll.remaining_length = flt(roll.remaining_length) + flt(qty_delta)
	roll.save(ignore_permissions=True)


def _audit(reference_doctype, reference_name, requester, approver, decision, reason):
	doc = frappe.get_doc(
		{
			"doctype": "Sarathee Audit Log",
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"requester": requester,
			"approver": approver,
			"decision": decision,
			"reason": reason,
			"acted_on": now_datetime(),
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


