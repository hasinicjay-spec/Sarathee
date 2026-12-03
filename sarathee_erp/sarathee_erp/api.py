"""Whitelisted API. Authorization is enforced in the service, not only in the UI."""

import frappe

from sarathee_erp.buying import create_local_purchase as _create_local_purchase
from sarathee_erp.buying import post_import_shipment as _post_import_shipment
from sarathee_erp.buying import post_late_freight as _post_late_freight
from sarathee_erp.catalog import convert_kg_to_yards as _convert_kg_to_yards
from sarathee_erp.catalog import create_style_variant as _create_style_variant
from sarathee_erp.catalog import label_data as _label_data
from sarathee_erp.catalog import lookup_barcode as _lookup_barcode
from sarathee_erp.catalog import set_material_factor as _set_material_factor
from sarathee_erp.inventory import batch_history as _batch_history
from sarathee_erp.inventory import decide_count as _decide_count
from sarathee_erp.inventory import dispatch_transfer as _dispatch_transfer
from sarathee_erp.inventory import issue_stock as _issue_stock
from sarathee_erp.inventory import low_stock_alerts as _low_stock_alerts
from sarathee_erp.inventory import receive_transfer as _receive_transfer
from sarathee_erp.inventory import record_blind_count as _record_blind_count
from sarathee_erp.inventory import review_count as _review_count
from sarathee_erp.inventory import set_reorder_level as _set_reorder_level
from sarathee_erp.inventory import stock_card as _stock_card
from sarathee_erp.inventory import stock_position as _stock_position
from sarathee_erp.manufacturing import bundle_ticket as _bundle_ticket
from sarathee_erp.manufacturing import cost_preview as _cost_preview
from sarathee_erp.manufacturing import my_job_cards as _my_job_cards
from sarathee_erp.manufacturing import outsource_job as _outsource_job
from sarathee_erp.manufacturing import record_operation as _record_operation
from sarathee_erp.manufacturing import release_production as _release_production
from sarathee_erp.manufacturing import schedule_maintenance as _schedule_maintenance
from sarathee_erp.manufacturing import trace_finished_batch as _trace_finished_batch
from sarathee_erp.manufacturing import trace_roll as _trace_roll
from sarathee_erp.receiving import receive_rolls as _receive_rolls
from sarathee_erp.receiving import session_context


@frappe.whitelist()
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
	return _receive_rolls(
		idempotency_key=idempotency_key,
		supplier=supplier,
		warehouse=warehouse,
		rolls=rolls,
		rate_per_yard_usd=rate_per_yard_usd,
		exchange_rate=exchange_rate,
		freight_lkr=freight_lkr,
		company=company,
		posting_date=posting_date,
	)


@frappe.whitelist(allow_guest=True)
def get_session_context():
	"""Guest callers only learn that they are signed out. Receipt data stays behind login."""
	return session_context()


@frappe.whitelist()
def create_style_variant(sku, barcode, size, colour, wash, fit, length):
	return _create_style_variant(sku, barcode, size, colour, wash, fit, length)


@frappe.whitelist()
def lookup_barcode(barcode, warehouse=None):
	return _lookup_barcode(barcode, warehouse)


@frappe.whitelist()
def label_data(codes, layout="thermal"):
	return _label_data(codes, layout)


@frappe.whitelist()
def convert_kg_to_yards(item_code, kilograms, roll_id=None):
	return _convert_kg_to_yards(item_code, kilograms, roll_id)


@frappe.whitelist()
def set_material_factor(item_code, from_uom, to_uom, factor):
	return _set_material_factor(item_code, from_uom, to_uom, factor)


@frappe.whitelist()
def stock_position(item_code, warehouse):
	return _stock_position(item_code, warehouse)


@frappe.whitelist()
def stock_card(item_code, warehouse):
	return _stock_card(item_code, warehouse)


@frappe.whitelist()
def batch_history(batch_no):
	return _batch_history(batch_no)


@frappe.whitelist()
def low_stock_alerts(warehouse):
	return _low_stock_alerts(warehouse)


@frappe.whitelist()
def set_reorder_level(item_code, warehouse, level):
	return _set_reorder_level(item_code, warehouse, level)


@frappe.whitelist()
def dispatch_transfer(idempotency_key, source, destination, lines):
	return _dispatch_transfer(idempotency_key, source, destination, lines)


@frappe.whitelist()
def receive_transfer(transfer, idempotency_key, qty, difference_reason=None):
	return _receive_transfer(transfer, idempotency_key, qty, difference_reason)


@frappe.whitelist()
def issue_stock(warehouse, item_code, qty, batch_no=None):
	return _issue_stock(warehouse, item_code, qty, batch_no)


@frappe.whitelist()
def record_blind_count(warehouse, item_code, counted_qty, batch_no=None):
	return _record_blind_count(warehouse, item_code, counted_qty, batch_no)


@frappe.whitelist()
def review_count(name):
	return _review_count(name)


@frappe.whitelist()
def decide_count(name, decision, reason):
	return _decide_count(name, decision, reason)


@frappe.whitelist()
def create_local_purchase(idempotency_key, supplier, warehouse, item_code, qty, rate, receive_qty=None):
	return _create_local_purchase(idempotency_key, supplier, warehouse, item_code, qty, rate, receive_qty)


@frappe.whitelist()
def post_import_shipment(**kwargs):
	return _post_import_shipment(**kwargs)


@frappe.whitelist()
def post_late_freight(idempotency_key, purchase_receipt, amount):
	return _post_late_freight(idempotency_key, purchase_receipt, amount)


@frappe.whitelist()
def cost_preview(qty, rolls):
	return _cost_preview(qty, rolls)


@frappe.whitelist()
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
	return _release_production(
		idempotency_key,
		warehouse,
		rolls,
		qty=qty,
		style=style,
		operator=operator,
		size_ratio=size_ratio,
		colours=colours,
		labour_source_id=labour_source_id,
	)


@frappe.whitelist()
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
	return _record_operation(
		work_order,
		operation,
		actual_usage=actual_usage,
		remnant_qty=remnant_qty,
		shrinkage_qty=shrinkage_qty,
		defects=defects,
		seconds_qty=seconds_qty,
		scrap_qty=scrap_qty,
		rework_qty=rework_qty,
		partial_qty=partial_qty,
	)


@frappe.whitelist()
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
	return _outsource_job(
		idempotency_key,
		warehouse,
		item_code,
		sent_qty,
		returned_qty,
		fee,
		work_order=work_order,
		batch_no=batch_no,
	)


@frappe.whitelist()
def schedule_maintenance(machine, warehouse, assigned_to, downtime_hours, next_due=None):
	return _schedule_maintenance(machine, warehouse, assigned_to, downtime_hours, next_due)


@frappe.whitelist()
def trace_finished_batch(batch_no):
	return _trace_finished_batch(batch_no)


@frappe.whitelist()
def trace_roll(roll_id):
	return _trace_roll(roll_id)


@frappe.whitelist()
def my_job_cards():
	return _my_job_cards()


@frappe.whitelist()
def bundle_ticket(style, size, qty):
	return _bundle_ticket(style, size, qty)
