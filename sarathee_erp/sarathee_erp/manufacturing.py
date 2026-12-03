"""Manufacturing on native BOM, Work Order, Job Card, and Stock Entry."""

import time

import frappe
from frappe import _
from frappe.utils import add_to_date, flt, now_datetime, today

from sarathee_erp.access import as_system, require_user
from sarathee_erp.code128 import encode
from sarathee_erp.constants import COMPANY, CURRENCY, ITEM_CODE, UOM
from sarathee_erp.inventory import _audit

JEANS = "JEANS"
SECONDS = "JEANS-SECONDS"
SCRAP = "JEANS-SCRAP"
SERVICE = "WASH-SERVICE"
ROUTE = "Jean Making"
OPERATIONS = ("Cutting", "Sewing", "Washing", "Finishing", "Inspection", "Packing")
YARDS_PER_JEAN = 2
CONVERSION = {"labour": 2000, "piece_rate": 1000, "subcontract": 2000, "overhead": 1000}
CONVERSION_ACCOUNTS = (
	("labour", "Conversion Labour", "Labour"),
	("piece_rate", "Piece Rate", "Piece rate"),
	("subcontract", "Subcontract", "Subcontract"),
	("overhead", "Production Overhead", "Overhead"),
)


def ensure_production():
	_ensure_roles()
	_ensure_items()
	_ensure_warehouses()
	_ensure_cost_accounts()
	_ensure_operations()
	_ensure_settings()
	_ensure_custom_fields()
	_ensure_permissions()


def cost_preview(qty, rolls):
	"""Show the job cost without posting stock or the ledger."""
	_require_factory_role()
	rolls = _as_list(rolls)
	qty = flt(qty)
	supplied = sum(flt(row.get("qty")) for row in rolls)
	required = qty * YARDS_PER_JEAN
	material = supplied * 660
	conversion = sum(CONVERSION.values())
	return {
		"qty": qty,
		"yards_required": required,
		"yards_supplied": supplied,
		"material_ok": abs(supplied - required) < 0.001,
		"material_cost": material,
		"labour_cost": CONVERSION["labour"],
		"piece_rate_cost": CONVERSION["piece_rate"],
		"subcontract_cost": CONVERSION["subcontract"],
		"overhead_cost": CONVERSION["overhead"],
		"conversion_cost": conversion,
		"finished_value": material + conversion,
		"unit_cost": (material + conversion) / qty if qty else 0,
		"operations": list(OPERATIONS),
	}


def release_production(
	idempotency_key,
	warehouse,
	rolls,
	qty=20,
	style="Classic Jean",
	operator=None,
	size_ratio=None,
	colours=None,
	labour_source_id="LAB-001",
):
	"""Supervisor releases a work order. The same key returns the original order."""
	_require_supervisor(warehouse)
	key = (idempotency_key or "").strip()
	if not key:
		frappe.throw(_("An idempotency key is required."))
	existing = frappe.db.get_value("Production Release", {"idempotency_key": key}, "name")
	if existing:
		return _release_result(existing, duplicate=True)
	rolls = _as_list(rolls)
	size_ratio = _as_dict(size_ratio) or {"32": 0.5, "34": 0.5}
	colours = _as_dict(colours) or {"Indigo": 1}
	qty = flt(qty)
	consumed = sum(flt(row.get("qty")) for row in rolls)
	if abs(consumed - qty * YARDS_PER_JEAN) > 0.001:
		frappe.throw(_("Consumed yards must be {0} per jean.").format(YARDS_PER_JEAN))
	supervisor = frappe.session.user

	def post():
		ensure_production()
		bom = _bom(style)
		plan = [{"size": size, "qty": qty * flt(share)} for size, share in size_ratio.items()]
		colour_plan = [{"colour": name, "qty": qty * flt(share)} for name, share in colours.items()]
		wo = frappe.get_doc(
			{
				"doctype": "Work Order",
				"naming_series": "MFG-WO-.YYYY.-",
				"production_item": JEANS,
				"bom_no": bom.name,
				"qty": qty,
				"company": COMPANY,
				"fg_warehouse": warehouse,
				"wip_warehouse": _warehouse("Work In Progress"),
				"source_warehouse": warehouse,
				"planned_start_date": now_datetime(),
				"transfer_material_against": "Work Order",
				"skip_transfer": 0,
				"use_multi_level_bom": 0,
			}
		)
		wo.set_work_order_operations()
		wo.insert(ignore_permissions=True)
		wo.submit()
		_assign_operator(wo.name, operator)
		_complete_job_cards(wo.name)
		wip = _warehouse("Work In Progress")
		_transfer_to_wip(wo.name, bom.name, warehouse, wip, rolls, qty)
		fg_batch = f"FG-{wo.name}"
		if not frappe.db.exists("Batch", fg_batch):
			frappe.get_doc(
				{
					"doctype": "Batch",
					"batch_id": fg_batch,
					"item": JEANS,
					"use_batchwise_valuation": 1,
				}
			).insert(ignore_permissions=True)
		manufacture = _manufacture(wo.name, bom.name, warehouse, wip, rolls, qty, fg_batch)
		# The manufacture entry is one second after the transfer. Wait so a later
		# stock move is not dated before these jeans exist.
		time.sleep(1.2)
		for row in rolls:
			_consume_roll(row)
			frappe.get_doc(
				{
					"doctype": "Production Trace",
					"work_order": wo.name,
					"roll_id": row["roll_id"],
					"dye_lot": row.get("dye_lot") or _roll_dye_lot(row["roll_id"]),
					"finished_batch": fg_batch,
					"qty": row["qty"],
				}
			).insert(ignore_permissions=True)
		material = consumed * 660
		release = frappe.get_doc(
			{
				"doctype": "Production Release",
				"idempotency_key": key,
				"company": COMPANY,
				"warehouse": warehouse,
				"style": style,
				"work_order": wo.name,
				"bom": bom.name,
				"bom_version": frappe.db.get_value("BOM", bom.name, "sarathee_version") or 1,
				"finished_item": JEANS,
				"finished_batch": fg_batch,
				"qty": qty,
				"material_cost": material,
				"labour_cost": CONVERSION["labour"],
				"piece_rate_cost": CONVERSION["piece_rate"],
				"subcontract_cost": CONVERSION["subcontract"],
				"overhead_cost": CONVERSION["overhead"],
				"labour_source_id": labour_source_id,
				"conversion_cost": sum(CONVERSION.values()),
				"size_ratio": frappe.as_json(size_ratio),
				"cutting_plan": frappe.as_json(plan),
				"colour_plan": frappe.as_json(colour_plan),
				"manufacture_entry": manufacture.name,
				"routing": ROUTE,
				"status": "Completed",
			}
		)
		release.insert(ignore_permissions=True)
		return release.name

	name = as_system(post)
	_audit("Production Release", name, supervisor, None, "Released", style)
	return _release_result(name, duplicate=False)


def save_bom_version(style="Classic Jean"):
	"""Store the next BOM version without moving stock."""
	_require_supervisor(_warehouse("Garment Factory"))

	def post():
		ensure_production()
		return _bom(style).name

	name = as_system(post)
	return {"bom": name, "version": frappe.db.get_value("BOM", name, "sarathee_version")}


def record_operation(
	work_order,
	operation,
	actual_usage=0,
	remnant_qty=0,
	shrinkage_qty=0,
	defects=0,
	seconds_qty=0,
	scrap_qty=0,
	rework_qty=0,
	partial_qty=0,
):
	user = _require_factory_role()
	if operation not in OPERATIONS:
		frappe.throw(_("Unknown operation {0}.").format(operation))

	def post():
		log = frappe.get_doc(
			{
				"doctype": "Production Log",
				"work_order": work_order,
				"operation": operation,
				"actual_usage": flt(actual_usage),
				"remnant_qty": flt(remnant_qty),
				"shrinkage_qty": flt(shrinkage_qty),
				"defects": flt(defects),
				"seconds_qty": flt(seconds_qty),
				"scrap_qty": flt(scrap_qty),
				"rework_qty": flt(rework_qty),
				"partial_qty": flt(partial_qty),
				"recorded_by": user,
			}
		)
		log.insert(ignore_permissions=True)
		warehouse = frappe.db.get_value("Work Order", work_order, "fg_warehouse")
		if flt(seconds_qty):
			_receipt_unsellable(SECONDS, warehouse, seconds_qty)
		if flt(scrap_qty):
			_receipt_unsellable(SCRAP, warehouse, scrap_qty)
		return log.name

	name = as_system(post)
	return {
		"name": name,
		"operation": operation,
		"partial_qty": flt(partial_qty),
		"seconds_qty": flt(seconds_qty),
		"scrap_qty": flt(scrap_qty),
	}


def outsource_job(
	idempotency_key,
	warehouse,
	item_code,
	sent_qty,
	returned_qty,
	fee,
	work_order=None,
	batch_no=None,
):
	"""Send pieces out and bring the subcontract fee into the ledger once."""
	_require_supervisor(warehouse)
	key = (idempotency_key or "").strip()
	if not key:
		frappe.throw(_("An idempotency key is required."))
	existing = frappe.db.get_value("Outsource Job", {"idempotency_key": key}, "name")
	if existing:
		return _outsource_result(existing, duplicate=True)

	def post():
		ensure_production()
		sub = _warehouse("Subcontractor")
		_move(item_code, batch_no, warehouse, sub, sent_qty, "Material Transfer", seconds=0)
		if flt(returned_qty):
			_move(item_code, batch_no, sub, warehouse, returned_qty, "Material Transfer", seconds=1)
		time.sleep(1.2)
		invoice = frappe.get_doc(
			{
				"doctype": "Purchase Invoice",
				"supplier": "Sample Denim Mill",
				"company": COMPANY,
				"currency": CURRENCY,
				"conversion_rate": 1,
				"plc_conversion_rate": 1,
				"buying_price_list": "Standard Buying",
				"update_stock": 0,
				"set_posting_time": 1,
				"posting_date": today(),
				"ignore_pricing_rule": 1,
				"credit_to": frappe.db.get_value("Company", COMPANY, "default_payable_account"),
				"items": [
					{
						"item_code": SERVICE,
						"item_name": "Washing service",
						"qty": 1,
						"rate": flt(fee),
						"uom": "Nos",
						"stock_uom": "Nos",
						"conversion_factor": 1,
						"expense_account": _account("Subcontract"),
						"cost_center": frappe.db.get_value("Company", COMPANY, "cost_center"),
					}
				],
			}
		)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		doc = frappe.get_doc(
			{
				"doctype": "Outsource Job",
				"idempotency_key": key,
				"work_order": work_order,
				"warehouse": warehouse,
				"item_code": item_code,
				"sent_qty": flt(sent_qty),
				"returned_qty": flt(returned_qty),
				"fee": flt(fee),
				"purchase_invoice": invoice.name,
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	name = as_system(post)
	return _outsource_result(name, duplicate=False)


def schedule_maintenance(machine, warehouse, assigned_to, downtime_hours, next_due=None):
	_require_supervisor(warehouse)
	before = flt(frappe.db.get_value("Bin", {"item_code": JEANS, "warehouse": warehouse}, "actual_qty"))

	def post():
		doc = frappe.get_doc(
			{
				"doctype": "Machine Task",
				"machine": machine,
				"warehouse": warehouse,
				"assigned_to": assigned_to,
				"downtime_hours": flt(downtime_hours),
				"next_due": next_due or today(),
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	name = as_system(post)
	after = flt(frappe.db.get_value("Bin", {"item_code": JEANS, "warehouse": warehouse}, "actual_qty"))
	return {"name": name, "stock_unchanged": before == after, "on_hand": after}


def trace_finished_batch(batch_no):
	_require_factory_role()
	rows = frappe.get_all(
		"Production Trace",
		filters={"finished_batch": batch_no},
		fields=["work_order", "roll_id", "qty"],
		ignore_permissions=True,
	)
	if not rows:
		frappe.throw(_("No production trace for batch {0}.").format(batch_no))
	return {
		"work_order": rows[0].work_order,
		"rolls": [row.roll_id for row in rows],
		"finished_batch": batch_no,
	}


def trace_roll(roll_id):
	_require_factory_role()
	row = frappe.db.get_value(
		"Production Trace",
		{"roll_id": roll_id},
		["work_order", "finished_batch", "qty"],
		as_dict=True,
	)
	if not row:
		frappe.throw(_("No production trace for roll {0}.").format(roll_id))
	return row


def my_job_cards():
	user = _require_factory_role()
	return frappe.get_all(
		"Job Card",
		filters={"sarathee_operator": user},
		fields=["name", "work_order", "operation", "sarathee_operator"],
		ignore_permissions=True,
	)


def bundle_ticket(style, size, qty):
	_require_factory_role()
	code = f"{style}-{size}-{int(flt(qty))}"
	label = encode(code)
	return {
		"style": style,
		"size": size,
		"qty": flt(qty),
		"barcode": code,
		"symbology": label["symbology"],
		"modules": label["modules"],
		"svg": label["svg_thermal"],
	}


def _require_supervisor(warehouse):
	user = require_user()
	if "Production Supervisor" not in set(frappe.get_roles(user)):
		frappe.throw(
			_("Only a production supervisor can release or approve factory work."),
			frappe.PermissionError,
		)
	if not frappe.db.exists("User Warehouse Assignment", {"user": user, "warehouse": warehouse}):
		frappe.throw(_("You are not assigned to warehouse {0}.").format(warehouse), frappe.PermissionError)
	return user


def _require_factory_role():
	user = require_user()
	if not set(frappe.get_roles(user)).intersection({"Production Supervisor", "Operator"}):
		frappe.throw(_("You cannot manufacture."), frappe.PermissionError)
	return user


def _release_result(name, duplicate):
	doc = frappe.get_doc("Production Release", name)
	bom_ops = frappe.get_all(
		"BOM Operation",
		filters={"parent": doc.bom},
		fields=["operation", "workstation"],
		order_by="idx asc",
		ignore_permissions=True,
	)
	cards = frappe.get_all(
		"Job Card",
		filters={"work_order": doc.work_order},
		fields=["name", "operation", "sarathee_operator", "docstatus"],
		ignore_permissions=True,
	)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"work_order": doc.work_order,
		"bom": doc.bom,
		"bom_version": doc.bom_version,
		"routing": doc.routing,
		"operations": [row.operation for row in bom_ops],
		"workstations": [row.workstation for row in bom_ops],
		"job_cards": cards,
		"finished_batch": doc.finished_batch,
		"qty": flt(doc.qty),
		"material_cost": flt(doc.material_cost, 2),
		"labour_cost": flt(doc.labour_cost, 2),
		"piece_rate_cost": flt(doc.piece_rate_cost, 2),
		"subcontract_cost": flt(doc.subcontract_cost, 2),
		"overhead_cost": flt(doc.overhead_cost, 2),
		"labour_source_id": doc.labour_source_id,
		"conversion_cost": flt(doc.conversion_cost, 2),
		"cutting_plan": frappe.parse_json(doc.cutting_plan),
		"colour_plan": frappe.parse_json(doc.colour_plan),
		"manufacture_entry": doc.manufacture_entry,
	}


def _outsource_result(name, duplicate):
	doc = frappe.get_doc("Outsource Job", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"sent_qty": flt(doc.sent_qty),
		"returned_qty": flt(doc.returned_qty),
		"outstanding_qty": flt(doc.sent_qty) - flt(doc.returned_qty),
		"fee": flt(doc.fee, 2),
		"purchase_invoice": doc.purchase_invoice,
		"work_order": doc.work_order,
	}


def _bom(style):
	version = (frappe.db.count("BOM", {"item": JEANS}) or 0) + 1
	factory = _warehouse("Garment Factory")
	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": JEANS,
			"company": COMPANY,
			"quantity": 1,
			"uom": "Nos",
			"currency": CURRENCY,
			"conversion_rate": 1,
			"with_operations": 1,
			"routing": ROUTE,
			"is_active": 1,
			"is_default": 1 if version == 1 else 0,
			"sarathee_version": version,
			"items": [
				{
					"item_code": ITEM_CODE,
					"qty": YARDS_PER_JEAN,
					"uom": UOM,
					"rate": 660,
					"source_warehouse": factory,
					"include_item_in_manufacturing": 1,
				}
			],
			"operations": [
				{
					"operation": operation,
					"workstation": operation,
					"time_in_mins": 10,
					"hour_rate": 0,
					"sequence_id": index,
				}
				for index, operation in enumerate(OPERATIONS, start=1)
			],
		}
	)
	bom.insert(ignore_permissions=True)
	bom.submit()
	frappe.db.set_value("BOM", bom.name, "sarathee_version", version)
	return bom


def _assign_operator(work_order, operator):
	if not operator:
		return
	for name in frappe.get_all("Job Card", filters={"work_order": work_order}, pluck="name"):
		frappe.db.set_value("Job Card", name, "sarathee_operator", operator)


def _complete_job_cards(work_order):
	cards = frappe.get_all(
		"Job Card",
		filters={"work_order": work_order, "docstatus": 0},
		fields=["name", "operation", "for_quantity"],
		order_by="sequence_id asc, creation asc",
	)
	# Each workstation can hold one job at a time. Park these logs on a free
	# window so a second release does not collide with an earlier card.
	slot = frappe.db.count("Job Card Time Log") + 1
	for offset, card in enumerate(cards):
		doc = frappe.get_doc("Job Card", card.name)
		start = add_to_date(now_datetime(), days=30, minutes=(slot + offset) * 30, as_datetime=True)
		end = add_to_date(start, minutes=10, as_datetime=True)
		doc.append(
			"time_logs",
			{"from_time": start, "to_time": end, "completed_qty": flt(card.for_quantity), "time_in_mins": 10},
		)
		doc.flags.ignore_permissions = True
		doc.save(ignore_permissions=True)
		doc.submit()


def _transfer_to_wip(work_order, bom, source, wip, rolls, qty):
	return _entry(
		"Material Transfer for Manufacture",
		work_order,
		[
			{
				"item_code": ITEM_CODE,
				"qty": row["qty"],
				"s_warehouse": source,
				"t_warehouse": wip,
				"batch_no": row["roll_id"],
				"uom": UOM,
			}
			for row in rolls
		],
		source,
		wip,
		bom=bom,
		fg_qty=qty,
		seconds=0,
	)


def _manufacture(work_order, bom, factory, wip, rolls, qty, fg_batch):
	items = [
		{
			"item_code": ITEM_CODE,
			"qty": row["qty"],
			"s_warehouse": wip,
			"batch_no": row["roll_id"],
			"uom": UOM,
		}
		for row in rolls
	]
	items.append(
		{
			"item_code": JEANS,
			"qty": qty,
			"t_warehouse": factory,
			"batch_no": fg_batch,
			"uom": "Nos",
			"is_finished_item": 1,
		}
	)
	costs = [
		{
			"expense_account": _account(account_name),
			"description": description,
			"amount": CONVERSION[key],
			"base_amount": CONVERSION[key],
			"account_currency": CURRENCY,
			"exchange_rate": 1,
		}
		for key, account_name, description in CONVERSION_ACCOUNTS
	]
	return _entry(
		"Manufacture",
		work_order,
		items,
		wip,
		factory,
		bom=bom,
		fg_qty=qty,
		seconds=1,
		additional_costs=costs,
	)


def _entry(purpose, work_order, rows, source, target, bom=None, fg_qty=None, seconds=0, additional_costs=None):
	cost_center = frappe.db.get_value("Company", COMPANY, "cost_center")
	items = []
	for row in rows:
		stock_uom = frappe.db.get_value("Item", row["item_code"], "stock_uom")
		item = {
			"item_code": row["item_code"],
			"qty": row["qty"],
			"uom": row.get("uom") or stock_uom,
			"stock_uom": stock_uom,
			"conversion_factor": 1,
			"cost_center": cost_center,
			"use_serial_batch_fields": 1 if row.get("batch_no") else 0,
			"batch_no": row.get("batch_no"),
			"is_finished_item": row.get("is_finished_item") or 0,
			"allow_zero_valuation_rate": 1 if row.get("basic_rate") == 0 else 0,
		}
		if row.get("basic_rate") is not None:
			item["basic_rate"] = row["basic_rate"]
			item["set_basic_rate_manually"] = 1
		if row.get("s_warehouse"):
			item["s_warehouse"] = row["s_warehouse"]
		if row.get("t_warehouse"):
			item["t_warehouse"] = row["t_warehouse"]
		items.append(item)
	moment = add_to_date(now_datetime(), seconds=seconds, as_datetime=True)
	entry = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"purpose": purpose,
			"stock_entry_type": purpose,
			"company": COMPANY,
			"work_order": work_order,
			"bom_no": bom,
			"fg_completed_qty": fg_qty,
			"from_bom": 0,
			"set_posting_time": 1,
			"posting_date": today(),
			"posting_time": moment.strftime("%H:%M:%S"),
			"from_warehouse": source,
			"to_warehouse": target,
			"items": items,
			"additional_costs": additional_costs or [],
		}
	)
	entry.insert(ignore_permissions=True)
	entry.submit()
	return entry


def _receipt_unsellable(item_code, warehouse, qty):
	_entry(
		"Material Receipt",
		None,
		[
			{
				"item_code": item_code,
				"qty": qty,
				"t_warehouse": warehouse,
				"uom": "Nos",
				"basic_rate": 0,
			}
		],
		None,
		warehouse,
		seconds=0,
	)


def _move(item_code, batch_no, source, target, qty, purpose, seconds=0):
	uom = frappe.db.get_value("Item", item_code, "stock_uom")
	row = {"item_code": item_code, "qty": qty, "s_warehouse": source, "t_warehouse": target, "uom": uom}
	if batch_no:
		row["batch_no"] = batch_no
	return _entry(purpose, None, [row], source, target, seconds=seconds)


def _consume_roll(row):
	if not frappe.db.exists("Fabric Roll", row["roll_id"]):
		return
	roll = frappe.get_doc("Fabric Roll", row["roll_id"])
	roll.remaining_length = flt(roll.remaining_length) - flt(row["qty"])
	roll.save(ignore_permissions=True)
	if frappe.db.exists("Batch", row["roll_id"]):
		frappe.db.set_value("Batch", row["roll_id"], "sarathee_remaining_length", roll.remaining_length)


def _roll_dye_lot(roll_id):
	if frappe.db.exists("Fabric Roll", roll_id):
		return frappe.db.get_value("Fabric Roll", roll_id, "dye_lot")
	return None


def _ensure_roles():
	for role_name in ("Production Supervisor", "Operator"):
		if frappe.db.exists("Role", role_name):
			continue
		frappe.get_doc(
			{"doctype": "Role", "role_name": role_name, "desk_access": 1, "is_custom": 1}
		).insert(ignore_permissions=True)


def _ensure_items():
	if frappe.db.exists("Item", ITEM_CODE):
		frappe.db.set_value("Item", ITEM_CODE, "include_item_in_manufacturing", 1)
	specs = [
		(JEANS, "Finished Garments", 1, 1, 1),
		(SECONDS, "Seconds", 0, 1, 0),
		(SCRAP, "Scrap", 0, 1, 0),
		(SERVICE, "Services", 0, 0, 0),
	]
	for code, group, sellable, stock, batch in specs:
		if not frappe.db.exists("Item Group", group):
			group = "Finished Garments" if frappe.db.exists("Item Group", "Finished Garments") else "All Item Groups"
		if frappe.db.exists("Item", code):
			frappe.db.set_value(
				"Item",
				code,
				{"is_sales_item": sellable, "is_stock_item": stock, "has_batch_no": batch},
			)
			continue
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code.replace("-", " ").title(),
				"item_group": group,
				"stock_uom": "Nos",
				"is_stock_item": stock,
				"is_sales_item": sellable,
				"is_purchase_item": 1 if code == SERVICE else 0,
				"has_batch_no": batch,
				"create_new_batch": 0,
				"include_item_in_manufacturing": 1 if code == JEANS else 0,
				"valuation_method": "FIFO",
				"description": code,
			}
		).insert(ignore_permissions=True)


def _ensure_warehouses():
	parent = frappe.db.get_value(
		"Warehouse", {"company": COMPANY, "is_group": 1, "warehouse_name": "All Warehouses"}
	)
	stock = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": "Stock In Hand", "is_group": 0}
	)
	if frappe.db.exists("Warehouse", {"warehouse_name": "Subcontractor", "company": COMPANY}):
		return
	doc = {
		"doctype": "Warehouse",
		"warehouse_name": "Subcontractor",
		"company": COMPANY,
		"is_group": 0,
		"parent_warehouse": parent,
	}
	if stock:
		doc["account"] = stock
	frappe.get_doc(doc).insert(ignore_permissions=True)


def _ensure_cost_accounts():
	sample = frappe.db.get_value(
		"Account",
		{"company": COMPANY, "account_name": "Freight and Forwarding Charges", "is_group": 0},
		"parent_account",
	)
	if not sample:
		return
	for _key, account_name, _description in CONVERSION_ACCOUNTS:
		if frappe.db.exists("Account", {"company": COMPANY, "account_name": account_name, "is_group": 0}):
			continue
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": account_name,
				"parent_account": sample,
				"company": COMPANY,
				"is_group": 0,
				"root_type": "Expense",
				"report_type": "Profit and Loss",
			}
		).insert(ignore_permissions=True)


def _ensure_operations():
	for operation in OPERATIONS:
		if not frappe.db.exists("Workstation", operation):
			frappe.get_doc(
				{"doctype": "Workstation", "workstation_name": operation, "production_capacity": 1}
			).insert(ignore_permissions=True)
		if not frappe.db.exists("Operation", operation):
			frappe.get_doc(
				{"doctype": "Operation", "name": operation, "workstation": operation}
			).insert(ignore_permissions=True)
	if frappe.db.exists("Routing", ROUTE):
		return
	frappe.get_doc(
		{
			"doctype": "Routing",
			"routing_name": ROUTE,
			"operations": [
				{"operation": operation, "workstation": operation, "time_in_mins": 10, "sequence_id": index}
				for index, operation in enumerate(OPERATIONS, start=1)
			],
		}
	).insert(ignore_permissions=True)


def _ensure_settings():
	if frappe.db.exists("DocType", "Manufacturing Settings"):
		frappe.db.set_single_value("Manufacturing Settings", "disable_capacity_planning", 1)


def _ensure_custom_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(
		{
			"Job Card": [
				{
					"fieldname": "sarathee_operator",
					"label": "Operator",
					"fieldtype": "Link",
					"options": "User",
					"insert_after": "operation",
				}
			],
			"BOM": [
				{
					"fieldname": "sarathee_version",
					"label": "Sarathee Version",
					"fieldtype": "Int",
					"insert_after": "item",
				}
			],
		},
		ignore_validate=True,
	)


def _ensure_permissions():
	from sarathee_erp.setup import _perm

	read = {"read": 1, "report": 1, "print": 1}
	make = {**read, "write": 1, "create": 1}
	for doctype in ("Production Release", "Production Trace", "Production Log", "Outsource Job", "Machine Task"):
		_perm(doctype, "Production Supervisor", make)
		_perm(doctype, "Operator", read)
	_perm("Job Card", "Production Supervisor", {**read, "write": 1})
	_perm("Job Card", "Operator", read)
	_perm("Work Order", "Production Supervisor", read)
	_perm("BOM", "Production Supervisor", read)
	frappe.clear_cache()


def _account(account_name):
	name = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": account_name, "is_group": 0}
	)
	if not name:
		frappe.throw(_("Account {0} is missing.").format(account_name))
	return name


def _warehouse(label):
	from sarathee_erp.setup import warehouse_for

	return warehouse_for(label)


def _as_list(value):
	if isinstance(value, str):
		value = frappe.parse_json(value)
	return list(value or [])


def _as_dict(value):
	if isinstance(value, str):
		value = frappe.parse_json(value)
	return dict(value or {})
