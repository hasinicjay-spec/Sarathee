"""Retail till: held baskets, split tender, change, exchange, and the shift."""

import frappe
from frappe import _
from frappe.utils import flt

from sarathee_erp.access import as_system
from sarathee_erp.selling import (
	_account,
	_account_for_mode,
	_customer,
	_key,
	_lines,
	_payment,
	_require_seller,
	_ticket_result,
	collect_payment,
	ensure_sales,
	inspect_return,
	request_return,
	sell_credit,
)


def hold_basket(idempotency_key, warehouse, lines, till="1"):
	"""Keep a basket without posting stock or a payment."""
	user = _require_seller(warehouse)
	key = _key(idempotency_key)
	existing = frappe.db.get_value("Sales Ticket", {"idempotency_key": key}, "name")
	if existing:
		return _ticket_result(existing, duplicate=True)
	lines = _lines(lines)

	def post():
		ensure_sales()
		doc = frappe.get_doc(
			{
				"doctype": "Sales Ticket",
				"idempotency_key": key,
				"company": frappe.db.get_value("Warehouse", warehouse, "company"),
				"warehouse": warehouse,
				"kind": "pos",
				"till": till,
				"fulfilment_status": "Held",
				"invoice_status": "Not Invoiced",
				"payment_status": "Unpaid",
				"lines": frappe.as_json(lines),
				"ordered_qty": sum(flt(row["qty"]) for row in lines),
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	return _ticket_result(as_system(post), duplicate=False)


def pos_checkout(
	idempotency_key,
	warehouse,
	lines,
	tenders,
	till="1",
	customer="Walk-in Customer",
	fail_before_payment=False,
):
	"""Post the sale once. An interrupted checkout pays the same invoice on retry."""
	_require_seller(warehouse)
	key = _key(idempotency_key)
	existing = frappe.db.get_value("Sales Ticket", {"idempotency_key": key}, "name")
	if existing and frappe.db.get_value("Sales Ticket", existing, "payment_entry"):
		return {**_ticket_result(existing, duplicate=True), "change": _change_from(existing)}
	if not existing or not frappe.db.get_value("Sales Ticket", existing, "sales_invoice"):
		sale = sell_credit(key, warehouse, customer, lines)
		if not sale.get("posted"):
			return sale
		existing = sale["name"]
	if fail_before_payment:
		frappe.throw(_("Sale interrupted before payment."))
	return _take_payment(existing, key, tenders, till)


def exchange(idempotency_key, warehouse, sales_ticket, return_qty, new_lines, customer=None):
	"""Return inspected goods and sell the new ones. The customer pays the difference."""
	_require_seller(warehouse)
	key = _key(idempotency_key)
	existing_credit = frappe.db.get_value("Store Credit", {"idempotency_key": key}, "name")
	existing_sale = frappe.db.get_value("Sales Ticket", {"idempotency_key": key + "-new"}, "name")
	if existing_sale or existing_credit:
		return _exchange_result(key, existing_sale, existing_credit, duplicate=True)
	original = frappe.get_doc("Sales Ticket", sales_ticket)
	lines = frappe.parse_json(original.lines)
	returned_value = flt(return_qty) * flt(lines[0].get("rate") or 0)
	new_lines = _lines(new_lines) if new_lines else []
	new_total = sum(flt(row["qty"]) * flt(row.get("rate") or 0) for row in new_lines)
	returned = request_return(key + "-return", sales_ticket, return_qty)
	inspect_return(key + "-inspect", returned["name"], "resellable")
	sale = None
	if new_lines:
		sale = sell_credit(key + "-new", warehouse, customer or original.customer, new_lines)
	difference = flt(new_total - returned_value, 2)
	credit_name = None
	if difference > 0.01 and sale:
		collect_payment(key + "-diff", sale["name"], difference, "Cash")
	elif difference < -0.01:
		credit_name = as_system(
			lambda: _store_credit(key, original.customer, abs(difference), original.name)
		)
	return _exchange_result(key, sale["name"] if sale else None, credit_name, duplicate=False, difference=difference)


def open_shift(idempotency_key, warehouse, till, opening_float):
	user = _require_seller(warehouse)
	key = _key(idempotency_key)
	existing = frappe.db.get_value("Pos Shift", {"idempotency_key": key}, "name")
	if existing:
		return _shift_result(existing, duplicate=True)

	def post():
		ensure_sales()
		doc = frappe.get_doc(
			{
				"doctype": "Pos Shift",
				"idempotency_key": key,
				"warehouse": warehouse,
				"till": till,
				"opened_by": user,
				"opening_float": flt(opening_float),
				"status": "Open",
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	return _shift_result(as_system(post), duplicate=False)


def close_shift(idempotency_key, shift_name, counted, handed_to):
	"""Count the drawer and hand it over. The count itself does not post a ledger entry."""
	user = _require_seller(_shift_warehouse(shift_name))
	key = _key(idempotency_key)
	shift = frappe.get_doc("Pos Shift", shift_name)
	if shift.status == "Handed Over" and shift.idempotency_key.endswith(key):
		return _shift_result(shift.name, duplicate=True)
	if shift.status == "Handed Over":
		return _shift_result(shift.name, duplicate=True)
	expected = flt(shift.opening_float) + _cash_taken(shift.warehouse, shift.till)
	shift.counted = flt(counted)
	shift.expected = expected
	shift.variance = flt(counted) - expected
	shift.handed_to = handed_to or user
	shift.status = "Handed Over"
	shift.save(ignore_permissions=True)
	return _shift_result(shift.name, duplicate=False)


def receipt(sales_ticket, layout="80mm"):
	_require_seller(frappe.db.get_value("Sales Ticket", sales_ticket, "warehouse"))
	if layout not in ("80mm", "A4"):
		frappe.throw(_("Receipt layout must be 80mm or A4."))
	doc = frappe.get_doc("Sales Ticket", sales_ticket)
	invoice = frappe.get_doc("Sales Invoice", doc.sales_invoice) if doc.sales_invoice else None
	total = flt(invoice.grand_total, 2) if invoice else 0
	lines = []
	if invoice:
		lines = [f"{row.item_code} x {flt(row.qty)} {flt(row.amount, 2)}" for row in invoice.items]
	width = "80mm" if layout == "80mm" else "A4"
	text = "\n".join([f"Sarathee Denim {width}", f"Invoice {invoice.name if invoice else doc.name}", *lines, f"Total {total}"])
	return {"layout": layout, "invoice": invoice.name if invoice else None, "text": text, "reprint": True}


def _take_payment(ticket_name, key, tenders, till):
	ticket = frappe.get_doc("Sales Ticket", ticket_name)
	if ticket.payment_entry:
		return {**_ticket_result(ticket.name, duplicate=True), "change": _change_from(ticket.name)}
	invoice = frappe.get_doc("Sales Invoice", ticket.sales_invoice)
	due = flt(invoice.outstanding_amount, 2)
	tenders = tenders if isinstance(tenders, list) else frappe.parse_json(tenders)
	cash = sum(flt(row.get("amount")) for row in tenders if row.get("mode", "Cash") == "Cash")
	other = sum(flt(row.get("amount")) for row in tenders if row.get("mode", "Cash") != "Cash")
	change = flt(cash + other - due, 2)
	if change < -0.01:
		frappe.throw(_("The tender does not cover the total."))
	if change - cash > 0.01:
		frappe.throw(_("Change cannot come out of a card payment."))
	net_cash = flt(cash - change, 2)

	def post():
		ensure_sales()
		if net_cash > 0.01:
			_payment(ticket.customer, ticket.sales_invoice, net_cash, _account("Cash"), key + "-cash", key + "-cash")
		for row in tenders:
			if row.get("mode", "Cash") == "Cash":
				continue
			_payment(
				ticket.customer,
				ticket.sales_invoice,
				flt(row["amount"]),
				_account_for_mode(row["mode"]),
				key + "-" + row["mode"],
				row.get("reference") or key,
			)
		ticket.payment_status = "Paid"
		ticket.payment_entry = frappe.db.get_value("Payment Entry", {"reference_no": key + "-cash"}, "name") or frappe.db.get_value(
			"Payment Entry", {"reference_no": ["like", key + "%"]}, "name"
		)
		ticket.till = till
		ticket.kind = "pos"
		ticket.save(ignore_permissions=True)
		return ticket.name

	as_system(post)
	return {**_ticket_result(ticket_name, duplicate=False), "change": change, "due": due}


def _store_credit(key, customer, amount, source):
	doc = frappe.get_doc(
		{
			"doctype": "Store Credit",
			"idempotency_key": key,
			"customer": customer if frappe.db.exists("Customer", customer) else frappe.db.get_value("Customer", {"customer_name": customer}),
			"amount": amount,
			"balance": amount,
			"source": source,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def _exchange_result(key, sale_name, credit_name, duplicate, difference=None):
	balance = flt(frappe.db.get_value("Store Credit", credit_name, "balance")) if credit_name else 0
	return {
		"duplicate": duplicate,
		"sales_ticket": sale_name,
		"store_credit": credit_name,
		"store_credit_balance": balance,
		"difference_due": flt(difference, 2) if difference is not None else 0,
	}


def _change_from(ticket_name):
	return 0


def _cash_taken(warehouse, till):
	rows = frappe.get_all(
		"Sales Ticket",
		filters={"warehouse": warehouse, "till": till, "kind": "pos", "payment_status": "Paid"},
		pluck="payment_entry",
	)
	total = 0
	for name in rows:
		if not name:
			continue
		total += flt(frappe.db.get_value("Payment Entry", name, "paid_amount"))
	return total


def _shift_warehouse(name):
	return frappe.db.get_value("Pos Shift", name, "warehouse")


def _shift_result(name, duplicate):
	doc = frappe.get_doc("Pos Shift", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"status": doc.status,
		"opening_float": flt(doc.opening_float, 2),
		"counted": flt(doc.counted, 2),
		"expected": flt(doc.expected, 2),
		"variance": flt(doc.variance, 2),
		"handed_to": doc.handed_to,
	}
