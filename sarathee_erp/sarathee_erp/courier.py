"""Courier packing list, waybill, CSV manifest, and COD remittance."""

import csv
import io

import frappe
from frappe import _
from frappe.utils import flt

from sarathee_erp.access import as_system
from sarathee_erp.selling import _account, _cost_center, _key, _payment, _require_seller, ensure_sales
from sarathee_erp.sms import queue_message


def ship_cod(idempotency_key, sales_invoice, courier, cartons):
	invoice = frappe.get_doc("Sales Invoice", sales_invoice)
	warehouse = invoice.items[0].warehouse
	_require_seller(warehouse)
	key = _key(idempotency_key)
	existing = frappe.db.get_value("Courier Shipment", {"idempotency_key": key}, "name")
	if existing:
		return _shipment_result(existing, duplicate=True)
	cartons = cartons if isinstance(cartons, list) else frappe.parse_json(cartons)
	waybill = f"WB-{key}"

	def post():
		ensure_sales()
		packing = [
			{"carton": row.get("carton") or index + 1, "item_code": row["item_code"], "qty": row["qty"]}
			for index, row in enumerate(cartons)
		]
		manifest = _manifest(waybill, invoice, packing)
		doc = frappe.get_doc(
			{
				"doctype": "Courier Shipment",
				"idempotency_key": key,
				"sales_invoice": invoice.name,
				"customer": invoice.customer,
				"waybill": waybill,
				"packing_list": frappe.as_json(packing),
				"manifest": manifest,
				"status": "Dispatched",
			}
		)
		doc.insert(ignore_permissions=True)
		pref = frappe.db.get_value(
			"Sms Preference", {"customer": invoice.customer}, ["phone", "language"], as_dict=True
		)
		if pref and pref.phone:
			queue_message(
				"Courier Shipment",
				doc.name,
				"dispatch",
				pref.phone,
				pref.language or "en",
				invoice.customer,
				waybill,
			)
		return doc.name

	return _shipment_result(as_system(post), duplicate=False)


def remit_cod(idempotency_key, shipment, collected, fee):
	"""Bank the COD after the courier fee. The same key does not post the fee twice."""
	shipment_doc = frappe.get_doc("Courier Shipment", shipment)
	invoice = frappe.get_doc("Sales Invoice", shipment_doc.sales_invoice)
	_require_seller(invoice.items[0].warehouse)
	key = _key(idempotency_key)
	if shipment_doc.payment_entry:
		return _shipment_result(shipment_doc.name, duplicate=True)
	collected = flt(collected)
	fee = flt(fee)
	banked = flt(collected - fee, 2)
	if banked < -0.01:
		frappe.throw(_("The courier fee cannot be more than the collection."))

	def post():
		ensure_sales()
		payment = _payment(
			invoice.customer,
			invoice.name,
			banked,
			_account("Sarathee Bank"),
			key,
			key,
			deductions=[
				{
					"account": _account("Courier Charges"),
					"cost_center": _cost_center(),
					"amount": fee,
					"description": "Courier fee",
				}
			]
			if fee
			else None,
		)
		shipment_doc.collected = collected
		shipment_doc.fee = fee
		shipment_doc.banked = banked
		shipment_doc.payment_entry = payment.name
		shipment_doc.status = "Remitted"
		shipment_doc.save(ignore_permissions=True)
		return shipment_doc.name

	as_system(post)
	return _shipment_result(shipment, duplicate=False)


def _manifest(waybill, invoice, packing):
	buffer = io.StringIO()
	writer = csv.writer(buffer)
	writer.writerow(["waybill", "invoice", "customer", "carton", "item", "qty", "amount"])
	for row in packing:
		writer.writerow(
			[waybill, invoice.name, invoice.customer, row["carton"], row["item_code"], row["qty"], flt(invoice.grand_total, 2)]
		)
	return buffer.getvalue()


def _shipment_result(name, duplicate):
	doc = frappe.get_doc("Courier Shipment", name)
	outstanding = flt(frappe.db.get_value("Sales Invoice", doc.sales_invoice, "outstanding_amount"), 2)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"waybill": doc.waybill,
		"packing_list": frappe.parse_json(doc.packing_list) if doc.packing_list else [],
		"manifest": doc.manifest,
		"collected": flt(doc.collected, 2),
		"fee": flt(doc.fee, 2),
		"banked": flt(doc.banked, 2),
		"payment_entry": doc.payment_entry,
		"outstanding": outstanding,
		"status": doc.status,
	}
