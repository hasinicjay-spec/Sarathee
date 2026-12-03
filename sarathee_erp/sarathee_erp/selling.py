"""Credit sales on native Sales Order, Delivery Note, Sales Invoice, and Payment Entry."""

import csv
import io

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, nowtime, today

from sarathee_erp.access import as_system, require_user
from sarathee_erp.constants import COMPANY, CURRENCY
from sarathee_erp.manufacturing import JEANS

SELLER_ROLES = ("Wholesale Seller", "Retail Cashier", "Director", "Sales Approver")
APPROVER_ROLES = ("Director", "Sales Approver")
CASHIER_DISCOUNT = 5
MIXED_SIZE_MINIMUM = 6
VOLUME_QTY = 10
VOLUME_DISCOUNT = 10


def ensure_sales():
	_ensure_roles()
	_ensure_bank()
	_ensure_fee_account()
	_ensure_customer_group()
	_ensure_walk_in()
	_ensure_permissions()
	if frappe.db.exists("DocType", "Sarathee Settings"):
		window = frappe.db.get_single_value("Sarathee Settings", "return_window_days")
		if window is None:
			frappe.db.set_single_value("Sarathee Settings", "return_window_days", 14)
	stock = frappe.get_single("Stock Settings")
	if stock.meta.has_field("allow_to_make_quality_inspection_after_purchase_or_delivery"):
		stock.allow_to_make_quality_inspection_after_purchase_or_delivery = 1
		stock.flags.ignore_permissions = True
		stock.save(ignore_permissions=True)


def sell_credit(
	idempotency_key,
	warehouse,
	customer,
	lines,
	deliver_qty=None,
	terms_days=0,
	price_list=None,
	tax_rate=0,
	reserve_only=False,
	discount_percent=None,
	bypass_approval=False,
	fulfilment_method=None,
):
	"""Sell on credit. Stock leaves on the delivery note, not again on the invoice."""
	user = _require_seller(warehouse)
	key = _key(idempotency_key)
	existing = frappe.db.get_value("Sales Ticket", {"idempotency_key": key}, "name")
	if existing and frappe.db.get_value("Sales Ticket", existing, "sales_order"):
		return _ticket_result(existing, duplicate=True)
	lines = _lines(lines)
	if not bypass_approval:
		held = _needs_approval(user, warehouse, customer, lines, discount_percent, key)
		if held:
			return held

	def post():
		ensure_sales()
		party = _customer(customer)
		sale_lines = _discount_lines(lines, discount_percent, price_list) if flt(discount_percent) else lines
		ordered = sum(flt(row["qty"]) for row in sale_lines)
		deliver = ordered if deliver_qty is None else flt(deliver_qty)
		if reserve_only:
			deliver = 0
		if deliver - ordered > 0.001:
			frappe.throw(_("Cannot deliver more than the order."))
		for row in sale_lines:
			_lock_stock(row["item_code"], warehouse, row.get("batch_no"))
			if reserve_only and flt(row["qty"]) - _available(row["item_code"], warehouse, row.get("batch_no")) > 0.001:
				frappe.throw(_("Not enough stock to reserve {0}.").format(row["item_code"]), frappe.ValidationError)
			need = flt(row["qty"]) if not reserve_only else 0
			if deliver and need:
				take = min(flt(row["qty"]), deliver) if len(sale_lines) == 1 else flt(row["qty"])
				available = _available(row["item_code"], warehouse, row.get("batch_no"))
				if take - available > 0.001:
					frappe.throw(
						_("Not enough stock of {0}.").format(row["item_code"]),
						frappe.ValidationError,
					)
		list_name = price_list or "Standard Selling"
		note = invoice = None
		notification = None
		if bypass_approval:
			_set_credit_bypass(party, 1)
		try:
			quotation = _quotation(party, warehouse, sale_lines, list_name) if reserve_only else None
			order = _sales_order(party, warehouse, sale_lines, list_name, terms_days, quotation)
			if deliver:
				note = _delivery_note(party, warehouse, sale_lines, order, deliver)
				invoice = _sales_invoice(party, warehouse, sale_lines, order, note, tax_rate, terms_days, deliver)
				notification = _queue_order_sms(party, invoice.name)
				if fulfilment_method == "pickup":
					_queue_event_sms(party, invoice.name, "pickup")
		finally:
			if bypass_approval:
				_set_credit_bypass(party, 0)
		backorder = ordered - deliver
		if deliver <= 0:
			fulfilment = "Not Started"
			invoiced = "Not Invoiced"
		elif backorder > 0.001:
			fulfilment = "Partially Fulfilled"
			invoiced = "Partially Invoiced"
		else:
			fulfilment = "Fulfilled"
			invoiced = "Invoiced"
		values = {
			"customer": party,
			"kind": "credit",
			"quotation": quotation.name if quotation else None,
			"sales_order": order.name,
			"delivery_note": note.name if note else None,
			"sales_invoice": invoice.name if invoice else None,
			"fulfilment_status": fulfilment,
			"invoice_status": invoiced,
			"payment_status": "Unpaid",
			"ordered_qty": ordered,
			"delivered_qty": deliver,
			"backorder_qty": backorder,
			"reserved_qty": ordered if reserve_only else 0,
			"sold_on": today(),
			"lines": frappe.as_json(sale_lines),
			"terms_days": cint(terms_days),
			"price_list": list_name,
			"notification": notification,
		}
		if existing:
			ticket = frappe.get_doc("Sales Ticket", existing)
			ticket.update(values)
			ticket.save(ignore_permissions=True)
		else:
			ticket = frappe.get_doc(
				{"doctype": "Sales Ticket", "idempotency_key": key, "company": COMPANY, "warehouse": warehouse, **values}
			)
			ticket.insert(ignore_permissions=True)
		return ticket.name

	name = as_system(post)
	return _ticket_result(name, duplicate=False)


def collect_payment(idempotency_key, sales_ticket, amount, mode="Cash", reference=None):
	"""Collect part of an invoice. The same key returns the original payment."""
	ticket = frappe.get_doc("Sales Ticket", sales_ticket)
	_require_seller(ticket.warehouse)
	key = _key(idempotency_key)
	if ticket.payment_entry and frappe.db.get_value("Payment Entry", ticket.payment_entry, "reference_no") == key:
		return _payment_result(ticket.name, duplicate=True)
	existing = frappe.db.get_value("Payment Entry", {"reference_no": key, "docstatus": 1}, "name")
	if existing:
		return _payment_result(ticket, duplicate=True, payment=existing)

	def post():
		ensure_sales()
		payment = _payment(
			ticket.customer,
			ticket.sales_invoice,
			flt(amount),
			_account_for_mode(mode),
			key,
			reference or key,
		)
		outstanding = flt(frappe.db.get_value("Sales Invoice", ticket.sales_invoice, "outstanding_amount"))
		ticket.payment_entry = payment.name
		ticket.payment_status = "Paid" if outstanding <= 0.01 else "Partially Paid"
		ticket.save(ignore_permissions=True)
		return payment.name

	as_system(post)
	return _payment_result(ticket.name, duplicate=False)


def request_return(idempotency_key, sales_ticket, qty):
	"""Take the jeans back into quarantine. They are not sellable yet."""
	ticket = frappe.get_doc("Sales Ticket", sales_ticket)
	_require_seller(ticket.warehouse)
	_within_window(ticket)
	key = _key(idempotency_key)
	existing = frappe.db.get_value("Sales Return", {"idempotency_key": key}, "name")
	if existing:
		return _return_result(existing, duplicate=True)

	def post():
		ensure_sales()
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		note = make_return_doc("Delivery Note", ticket.delivery_note)
		quarantine = _warehouse("Quarantine")
		note.items[0].qty = -abs(flt(qty))
		note.items[0].stock_qty = -abs(flt(qty))
		note.items[0].warehouse = quarantine
		note.set_warehouse = quarantine
		note.set_posting_time = 1
		note.posting_date = today()
		note.posting_time = nowtime()
		note.insert(ignore_permissions=True)
		note.submit()
		row = frappe.get_doc(
			{
				"doctype": "Sales Return",
				"idempotency_key": key,
				"sales_ticket": ticket.name,
				"qty": flt(qty),
				"delivery_note": note.name,
				"status": "Pending Inspection",
			}
		)
		row.insert(ignore_permissions=True)
		return row.name

	name = as_system(post)
	return _return_result(name, duplicate=False)


def inspect_return(idempotency_key, sales_return, decision):
	"""Restock a resellable return and credit the invoice. A repeat does not post again."""
	row = frappe.get_doc("Sales Return", sales_return)
	ticket = frappe.get_doc("Sales Ticket", row.sales_ticket)
	_require_seller(ticket.warehouse)
	key = _key(idempotency_key)
	if row.credit_note or row.stock_entry:
		if row.status in ("Resellable", "Rejected"):
			return _return_result(row.name, duplicate=True)
	if row.status in ("Resellable", "Rejected") and decision == row.decision:
		return _return_result(row.name, duplicate=True)

	def post():
		ensure_sales()
		inspection = _inspection(row.delivery_note, decision)
		row.quality_inspection = inspection
		row.decision = decision
		if decision != "resellable":
			damaged = _warehouse("Damaged")
			entry = _transfer(_warehouse("Quarantine"), damaged, ticket, row.qty)
			row.stock_entry = entry.name
			row.status = "Rejected"
			row.save(ignore_permissions=True)
			return row.name
		entry = _transfer(_warehouse("Quarantine"), ticket.warehouse, ticket, row.qty)
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		credit = make_return_doc("Sales Invoice", ticket.sales_invoice)
		credit.update_stock = 0
		credit.update_outstanding_for_self = 0
		credit.items[0].qty = -abs(flt(row.qty))
		credit.set_posting_time = 1
		credit.posting_date = today()
		credit.insert(ignore_permissions=True)
		credit.submit()
		_allocate_return_credit(credit, ticket.sales_invoice)
		row.stock_entry = entry.name
		row.credit_note = credit.name
		row.status = "Resellable"
		row.save(ignore_permissions=True)
		return row.name

	name = as_system(post)
	return _return_result(name, duplicate=False)


def approve_sale(name):
	"""A different approver posts a held sale. The requester cannot approve it."""
	user = require_user()
	if not set(frappe.get_roles(user)).intersection(APPROVER_ROLES):
		frappe.throw(_("You cannot approve a sale."), frappe.PermissionError)
	approval = frappe.get_doc("Sales Approval", name)
	if approval.requester == user:
		frappe.throw(_("The requester cannot approve their own sale."), frappe.PermissionError)
	if approval.status == "Approved" and approval.sales_ticket:
		return _ticket_result(approval.sales_ticket, duplicate=True)
	payload = frappe.parse_json(approval.payload)
	result = sell_credit(
		payload["idempotency_key"],
		payload["warehouse"],
		payload["customer"],
		payload["lines"],
		deliver_qty=payload.get("deliver_qty"),
		terms_days=payload.get("terms_days") or 0,
		price_list=payload.get("price_list"),
		tax_rate=payload.get("tax_rate") or 0,
		reserve_only=payload.get("reserve_only") or False,
		discount_percent=payload.get("discount_percent"),
		bypass_approval=True,
	)
	approval.approver = user
	approval.status = "Approved"
	approval.sales_ticket = result["name"]
	approval.save(ignore_permissions=True)
	return result


def quote_and_reserve(idempotency_key, warehouse, customer, lines):
	return sell_credit(idempotency_key, warehouse, customer, lines, reserve_only=True, deliver_qty=0)


def save_wholesale_step(idempotency_key, warehouse, step, payload):
	"""Save one wizard step on its own document."""
	user = _require_seller(warehouse)
	key = _key(idempotency_key)
	name = frappe.db.get_value("Wholesale Draft", {"idempotency_key": key}, "name")
	if name:
		doc = frappe.get_doc("Wholesale Draft", name)
	else:
		doc = frappe.get_doc(
			{
				"doctype": "Wholesale Draft",
				"idempotency_key": key,
				"user": user,
				"warehouse": warehouse,
			}
		)
	doc.step = cint(step)
	doc.payload = payload if isinstance(payload, str) else frappe.as_json(payload)
	doc.save(ignore_permissions=True) if not doc.is_new() else doc.insert(ignore_permissions=True)
	return {"name": doc.name, "step": doc.step, "payload": frappe.parse_json(doc.payload)}


def preview_wholesale(lines, price_list=None, tax_rate=0, customer=None):
	require_user()
	lines = _lines(lines)
	_check_mixed_sizes(lines)
	prices = []
	gross = 0
	for row in lines:
		rate = _list_rate(row["item_code"], price_list)
		prices.append({"item_code": row["item_code"], "qty": flt(row["qty"]), "rate": rate})
		gross += flt(row["qty"]) * rate
	discount = VOLUME_DISCOUNT if sum(flt(row["qty"]) for row in lines) >= VOLUME_QTY else 0
	net = gross * (1 - discount / 100)
	tax = net * flt(tax_rate) / 100
	limit = _credit_limit(customer) if customer else 0
	return {
		"lines": prices,
		"gross": flt(gross, 2),
		"discount_percent": discount,
		"net": flt(net, 2),
		"tax": flt(tax, 2),
		"total": flt(net + tax, 2),
		"credit_limit": limit,
		"needs_approval": bool(limit and net + tax - limit > 0.01) or discount > CASHIER_DISCOUNT,
	}


def submit_wholesale(idempotency_key, warehouse, customer, lines, **kwargs):
	lines = _apply_volume(_lines(lines))
	_check_mixed_sizes(lines)
	return sell_credit(idempotency_key, warehouse, customer, lines, **kwargs)


def repeat_order(sales_ticket, idempotency_key, warehouse):
	"""Copy a previous order into a new draft. Nothing is posted."""
	_require_seller(warehouse)
	previous = frappe.get_doc("Sales Ticket", sales_ticket)
	if not _can_warehouse(frappe.session.user, previous.warehouse):
		frappe.throw(_("You cannot read that order."), frappe.PermissionError)
	return save_wholesale_step(idempotency_key, warehouse, 2, {"lines": frappe.parse_json(previous.lines)})


def read_invoice(name):
	doc = frappe.get_doc("Sales Invoice", name)
	if not invoice_has_permission(doc):
		frappe.throw(_("You cannot open this invoice."), frappe.PermissionError)
	return {"name": doc.name, "customer": doc.customer, "grand_total": flt(doc.grand_total, 2)}


def print_invoice(name):
	doc = frappe.get_doc("Sales Invoice", name)
	if not invoice_has_permission(doc, ptype="print"):
		frappe.throw(_("You cannot print this invoice."), frappe.PermissionError)
	return {"name": doc.name, "html": _invoice_text(doc)}


def download_invoice(name):
	doc = frappe.get_doc("Sales Invoice", name)
	if not invoice_has_permission(doc, ptype="export"):
		frappe.throw(_("You cannot export this invoice."), frappe.PermissionError)
	buffer = io.StringIO()
	writer = csv.writer(buffer)
	writer.writerow(["invoice", "item", "qty", "amount"])
	for row in doc.items:
		writer.writerow([doc.name, row.item_code, row.qty, row.amount])
	return {"name": doc.name, "filename": f"{doc.name}.csv", "content": buffer.getvalue()}


def invoice_has_permission(doc, ptype="read", user=None, debug=False):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	warehouses = {row.warehouse for row in (doc.get("items") or []) if row.warehouse}
	if not warehouses:
		ticket_warehouse = frappe.db.get_value("Sales Ticket", {"sales_invoice": doc.name}, "warehouse")
		warehouses = {ticket_warehouse} if ticket_warehouse else set()
	if not warehouses:
		return False
	return all(_can_warehouse(user, warehouse) for warehouse in warehouses)


def ticket_has_permission(doc, ptype="read", user=None, debug=False):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return _can_warehouse(user, doc.warehouse)


def _needs_approval(user, warehouse, customer, lines, discount_percent, key):
	pending = frappe.db.get_value("Sales Approval", {"idempotency_key": key, "status": "Pending"}, "name")
	if pending:
		return {"posted": False, "duplicate": True, "approval": pending, "reason": "pending", "sales_invoice": None, "name": None}
	roles = set(frappe.get_roles(user))
	discount = flt(discount_percent)
	if discount == 0:
		for row in lines:
			list_rate = _list_rate(row["item_code"], None)
			if list_rate and row.get("rate") is not None and flt(row["rate"]) < list_rate:
				discount = max(discount, (list_rate - flt(row["rate"])) / list_rate * 100)
	limit = _credit_limit(customer)
	total = sum(flt(row["qty"]) * flt(row.get("rate") if row.get("rate") is not None else _list_rate(row["item_code"], None)) for row in lines)
	authority = VOLUME_DISCOUNT if roles.intersection(("Wholesale Seller", "Director")) else CASHIER_DISCOUNT
	over_discount = discount - authority > 0.001 and not roles.intersection(APPROVER_ROLES)
	over_credit = bool(limit and total - limit > 0.01)
	if not over_discount and not over_credit:
		return None
	reason = "discount" if over_discount else "credit"
	approval = frappe.get_doc(
		{
			"doctype": "Sales Approval",
			"idempotency_key": key,
			"requester": user,
			"reason": reason,
			"status": "Pending",
			"payload": frappe.as_json(
				{
					"idempotency_key": key,
					"warehouse": warehouse,
					"customer": customer,
					"lines": lines,
					"discount_percent": discount,
				}
			),
		}
	)
	approval.insert(ignore_permissions=True)
	return {
		"posted": False,
		"duplicate": False,
		"approval": approval.name,
		"reason": reason,
		"sales_invoice": None,
		"name": None,
	}


def _quotation(party, warehouse, lines, price_list):
	doc = frappe.get_doc(
		{
			"doctype": "Quotation",
			"naming_series": "SAL-QTN-.YYYY.-",
			"quotation_to": "Customer",
			"party_name": party,
			"transaction_date": today(),
			"order_type": "Sales",
			"company": COMPANY,
			"currency": CURRENCY,
			"conversion_rate": 1,
			"selling_price_list": price_list,
			"price_list_currency": CURRENCY,
			"plc_conversion_rate": 1,
			"ignore_pricing_rule": 1,
			"items": [_item_row(row, warehouse, with_batch=False) for row in lines],
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def _sales_order(party, warehouse, lines, price_list, terms_days, quotation=None):
	items = []
	for index, row in enumerate(lines):
		item = _item_row(row, warehouse, with_batch=False)
		item["delivery_date"] = add_days(today(), cint(terms_days) or 1)
		if quotation:
			item["prevdoc_docname"] = quotation.name
			item["quotation_item"] = quotation.items[index].name
		items.append(item)
	doc = frappe.get_doc(
		{
			"doctype": "Sales Order",
			"naming_series": "SAL-ORD-.YYYY.-",
			"customer": party,
			"company": COMPANY,
			"transaction_date": today(),
			"delivery_date": add_days(today(), cint(terms_days) or 1),
			"order_type": "Sales",
			"currency": CURRENCY,
			"conversion_rate": 1,
			"selling_price_list": price_list,
			"price_list_currency": CURRENCY,
			"plc_conversion_rate": 1,
			"set_warehouse": warehouse,
			"ignore_pricing_rule": 1,
			"reserve_stock": 0,
			"items": items,
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def _delivery_note(party, warehouse, lines, order, deliver):
	items = []
	remaining = deliver
	for index, row in enumerate(lines):
		take = min(flt(row["qty"]), remaining)
		remaining -= take
		if take <= 0:
			continue
		item = _item_row({**row, "qty": take}, warehouse, with_batch=True)
		item["against_sales_order"] = order.name
		item["so_detail"] = order.items[index].name
		item["expense_account"] = _account("Cost of Goods Sold")
		item["cost_center"] = _cost_center()
		item["use_serial_batch_fields"] = 1 if row.get("batch_no") else 0
		items.append(item)
	doc = frappe.get_doc(
		{
			"doctype": "Delivery Note",
			"naming_series": "MAT-DN-.YYYY.-",
			"customer": party,
			"company": COMPANY,
			"posting_date": today(),
			"posting_time": nowtime(),
			"set_posting_time": 1,
			"currency": CURRENCY,
			"conversion_rate": 1,
			"selling_price_list": "Standard Selling",
			"price_list_currency": CURRENCY,
			"plc_conversion_rate": 1,
			"set_warehouse": warehouse,
			"ignore_pricing_rule": 1,
			"items": items,
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def _sales_invoice(party, warehouse, lines, order, note, tax_rate, terms_days, deliver):
	items = []
	remaining = deliver
	for index, row in enumerate(lines):
		take = min(flt(row["qty"]), remaining)
		remaining -= take
		if take <= 0:
			continue
		item = _item_row({**row, "qty": take}, warehouse, with_batch=True)
		item["income_account"] = _account("Sales")
		item["cost_center"] = _cost_center()
		item["sales_order"] = order.name
		item["so_detail"] = order.items[index].name
		item["delivery_note"] = note.name
		item["dn_detail"] = note.items[len(items)].name
		items.append(item)
	taxes = []
	if flt(tax_rate):
		taxes.append(
			{
				"charge_type": "On Net Total",
				"account_head": _account("Sales"),
				"description": "Tax",
				"rate": flt(tax_rate),
			}
		)
	doc = frappe.get_doc(
		{
			"doctype": "Sales Invoice",
			"naming_series": "ACC-SINV-.YYYY.-",
			"customer": party,
			"company": COMPANY,
			"posting_date": today(),
			"due_date": add_days(today(), cint(terms_days)),
			"set_posting_time": 1,
			"currency": CURRENCY,
			"conversion_rate": 1,
			"selling_price_list": "Standard Selling",
			"price_list_currency": CURRENCY,
			"plc_conversion_rate": 1,
			"update_stock": 0,
			"debit_to": _account("Debtors"),
			"ignore_pricing_rule": 1,
			"items": items,
			"taxes": taxes,
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def _payment(party, invoice, amount, paid_to, reference_no, reference_text, deductions=None):
	doc = frappe.get_doc(
		{
			"doctype": "Payment Entry",
			"naming_series": "ACC-PAY-.YYYY.-",
			"payment_type": "Receive",
			"party_type": "Customer",
			"party": party,
			"company": COMPANY,
			"posting_date": today(),
			"mode_of_payment": None,
			"paid_from": _account("Debtors"),
			"paid_to": paid_to,
			"paid_amount": flt(amount),
			"received_amount": flt(amount),
			"source_exchange_rate": 1,
			"target_exchange_rate": 1,
			"reference_no": reference_no,
			"reference_date": today(),
			"references": [
				{
					"reference_doctype": "Sales Invoice",
					"reference_name": invoice,
					"allocated_amount": flt(amount) + sum(flt(row["amount"]) for row in (deductions or [])),
				}
			],
			"deductions": deductions or [],
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def _allocate_return_credit(credit, invoice_name):
	"""Apply the return credit to the original invoice so neither document stays open for that amount."""
	credit.reload()
	amount = abs(flt(credit.outstanding_amount))
	if amount <= 0.01:
		return None
	debtors = _account("Debtors")
	invoice = frappe.get_doc("Sales Invoice", invoice_name)
	journal = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"naming_series": "ACC-JV-.YYYY.-",
			"voucher_type": "Credit Note",
			"posting_date": today(),
			"company": COMPANY,
			"user_remark": f"Allocate {credit.name} to {invoice.name}",
			"accounts": [
				{
					"account": debtors,
					"party_type": "Customer",
					"party": invoice.customer,
					"credit_in_account_currency": amount,
					"reference_type": "Sales Invoice",
					"reference_name": invoice.name,
					"cost_center": _cost_center(),
				},
				{
					"account": debtors,
					"party_type": "Customer",
					"party": invoice.customer,
					"debit_in_account_currency": amount,
					"reference_type": "Sales Invoice",
					"reference_name": credit.name,
					"cost_center": _cost_center(),
				},
			],
		}
	)
	journal.flags.ignore_mandatory = True
	journal.insert(ignore_permissions=True)
	journal.submit()
	return journal.name


def _inspection(delivery_note, decision):
	item = frappe.db.get_value("Delivery Note Item", {"parent": delivery_note}, "item_code")
	doc = frappe.get_doc(
		{
			"doctype": "Quality Inspection",
			"inspection_type": "Incoming",
			"reference_type": "Delivery Note",
			"reference_name": delivery_note,
			"item_code": item,
			"sample_size": 1,
			"inspected_by": frappe.session.user if frappe.session.user != "Administrator" else "Administrator",
			"status": "Accepted" if decision == "resellable" else "Rejected",
			"report_date": today(),
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc.name


def _transfer(source, target, ticket, qty):
	from sarathee_erp.inventory import _stock_entry

	lines = frappe.parse_json(ticket.lines)
	batch = lines[0].get("batch_no")
	return _stock_entry(
		"Material Transfer",
		[
			{
				"item_code": lines[0]["item_code"],
				"qty": qty,
				"s_warehouse": source,
				"t_warehouse": target,
				"batch_no": batch,
				"uom": "Nos",
			}
		],
		source,
		target,
	)


def _item_row(row, warehouse, with_batch=False):
	item = frappe.get_doc("Item", row["item_code"])
	rate = flt(row.get("rate") if row.get("rate") is not None else _list_rate(row["item_code"], None))
	payload = {
		"item_code": row["item_code"],
		"item_name": item.item_name,
		"qty": flt(row["qty"]),
		"rate": rate,
		"uom": item.stock_uom,
		"stock_uom": item.stock_uom,
		"conversion_factor": 1,
		"warehouse": warehouse,
	}
	if with_batch and row.get("batch_no"):
		payload["batch_no"] = row["batch_no"]
		payload["use_serial_batch_fields"] = 1
	return payload


def _queue_order_sms(customer, invoice):
	return _queue_event_sms(customer, invoice, "order_confirmation")


def _queue_event_sms(customer, invoice, event):
	from sarathee_erp.sms import queue_message

	pref = frappe.db.get_value("Sms Preference", {"customer": customer}, ["phone", "language", "opted_out"], as_dict=True)
	if not pref or not pref.phone:
		return None
	return queue_message("Sales Invoice", invoice, event, pref.phone, pref.language or "en", customer)


def _within_window(ticket):
	window = cint(frappe.db.get_single_value("Sarathee Settings", "return_window_days") or 14)
	invoice_date = frappe.db.get_value("Sales Invoice", ticket.sales_invoice, "posting_date") or ticket.sold_on
	if date_diff(today(), invoice_date) > window:
		frappe.throw(_("This sale is outside the return window."))


def _check_mixed_sizes(lines):
	sizes = {row.get("size") for row in lines if row.get("size")}
	total = sum(flt(row["qty"]) for row in lines)
	if len(sizes) > 1 and total + 0.001 < MIXED_SIZE_MINIMUM:
		frappe.throw(_("A mixed-size order needs at least {0} pieces.").format(MIXED_SIZE_MINIMUM))


def _discount_lines(lines, discount_percent, price_list):
	priced = []
	for row in lines:
		rate = flt(row["rate"]) if row.get("rate") is not None else _list_rate(row["item_code"], price_list)
		priced.append({**row, "rate": flt(rate * (1 - flt(discount_percent) / 100), 2)})
	return priced


def _apply_volume(lines):
	total = sum(flt(row["qty"]) for row in lines)
	if total + 0.001 < VOLUME_QTY:
		return lines
	adjusted = []
	for row in lines:
		rate = flt(row.get("rate") if row.get("rate") is not None else _list_rate(row["item_code"], None))
		adjusted.append({**row, "rate": flt(rate * (1 - VOLUME_DISCOUNT / 100), 2)})
	return adjusted


def _list_rate(item_code, price_list):
	price_list = price_list or "Standard Selling"
	rate = frappe.db.get_value(
		"Item Price",
		{"item_code": item_code, "price_list": price_list, "selling": 1},
		"price_list_rate",
	)
	if rate:
		return flt(rate)
	return flt(frappe.db.get_value("Item", item_code, "valuation_rate"))


def _set_credit_bypass(customer, enabled):
	"""Lift ERPNext's limit only while an approved sale is posting, then put it back."""
	current = frappe.db.get_value(
		"Customer Credit Limit",
		{"parent": customer, "company": COMPANY},
		["name", "credit_limit"],
		as_dict=True,
	)
	if not current:
		return
	held = frappe.flags.setdefault("sarathee_credit_limits", {})
	if enabled:
		held[current.name] = current.credit_limit
		frappe.db.set_value("Customer Credit Limit", current.name, "credit_limit", 999999999)
	elif current.name in held:
		frappe.db.set_value("Customer Credit Limit", current.name, "credit_limit", held.pop(current.name))


def _credit_limit(customer):
	party = _party_name(customer) if customer else None
	if not party:
		return 0
	return flt(
		frappe.db.get_value("Customer Credit Limit", {"parent": party, "company": COMPANY}, "credit_limit")
	)


def _require_seller(warehouse):
	user = require_user()
	roles = set(frappe.get_roles(user))
	if not roles.intersection(SELLER_ROLES):
		frappe.throw(_("You cannot sell."), frappe.PermissionError)
	if "Retail Cashier" in roles and not roles.intersection(("Wholesale Seller", "Director", "Sales Approver")):
		name = frappe.db.get_value("Warehouse", warehouse, "warehouse_name") or ""
		if "Wholesale" in name or "Factory" in name:
			frappe.throw(_("A retail cashier cannot sell from this location."), frappe.PermissionError)
	if not _can_warehouse(user, warehouse):
		frappe.throw(_("You are not assigned to this location."), frappe.PermissionError)
	return user


def _can_warehouse(user, warehouse):
	if user == "Administrator":
		return True
	return bool(frappe.db.exists("User Warehouse Assignment", {"user": user, "warehouse": warehouse}))


def _available(item_code, warehouse, batch_no=None):
	on_hand = _batch_qty(item_code, warehouse, batch_no)
	reserved = flt(
		frappe.db.sql(
			"""
			select ifnull(sum(reserved_qty), 0) from `tabSales Ticket`
			where warehouse=%s and ifnull(delivery_note, '')='' and reserved_qty > 0
			""",
			warehouse,
		)[0][0]
	)
	if batch_no:
		return on_hand - reserved
	return on_hand - reserved


def _batch_qty(item_code, warehouse, batch_no=None):
	if batch_no:
		return flt(
			frappe.db.sql(
				"""
				select ifnull(sum(qty), 0) from `tabSerial and Batch Entry`
				where batch_no=%s and warehouse=%s and ifnull(is_cancelled, 0)=0
				""",
				(batch_no, warehouse),
			)[0][0]
		)
	return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))


def _lock_stock(item_code, warehouse, batch_no=None):
	frappe.db.sql(
		"select name from `tabBin` where item_code=%s and warehouse=%s for update",
		(item_code, warehouse),
	)


def open_customer(name, credit_limit=None, phone=None, language="en", opted_out=False):
	require_user()

	def post():
		ensure_sales()
		return _customer(name, credit_limit=credit_limit, phone=phone, language=language, opted_out=opted_out)

	return as_system(post)


def _party_name(name):
	if not name:
		return None
	if frappe.db.exists("Customer", name):
		return name
	return frappe.db.get_value("Customer", {"customer_name": name}, "name")


def _customer(name, credit_limit=None, phone=None, language="en", opted_out=False):
	party = _party_name(name)
	if party and credit_limit:
		current = frappe.db.get_value(
			"Customer Credit Limit", {"parent": party, "company": COMPANY}, "name"
		)
		if current:
			frappe.db.set_value("Customer Credit Limit", current, "credit_limit", flt(credit_limit))
		else:
			customer_doc = frappe.get_doc("Customer", party)
			customer_doc.append("credit_limits", {"company": COMPANY, "credit_limit": flt(credit_limit)})
			customer_doc.save(ignore_permissions=True)
	if not party:
		doc = frappe.get_doc(
			{
				"doctype": "Customer",
				"naming_series": "CUST-.YYYY.-",
				"customer_name": name,
				"customer_type": "Company",
				"customer_group": "Commercial",
				"territory": "Sri Lanka",
			}
		)
		if credit_limit:
			doc.append("credit_limits", {"company": COMPANY, "credit_limit": flt(credit_limit)})
		doc.insert(ignore_permissions=True)
		party = doc.name
	if phone:
		from sarathee_erp.sms import set_preference

		set_preference(party, phone, language, opted_out=opted_out)
	return party


def _ticket_result(name, duplicate):
	doc = frappe.get_doc("Sales Ticket", name)
	outstanding = 0
	if doc.sales_invoice:
		outstanding = flt(frappe.db.get_value("Sales Invoice", doc.sales_invoice, "outstanding_amount"), 2)
	return {
		"duplicate": duplicate,
		"posted": True,
		"name": doc.name,
		"customer": doc.customer,
		"quotation": doc.quotation,
		"sales_order": doc.sales_order,
		"delivery_note": doc.delivery_note,
		"sales_invoice": doc.sales_invoice,
		"payment_entry": doc.payment_entry,
		"fulfilment_status": doc.fulfilment_status,
		"invoice_status": doc.invoice_status,
		"payment_status": doc.payment_status,
		"ordered_qty": flt(doc.ordered_qty),
		"delivered_qty": flt(doc.delivered_qty),
		"backorder_qty": flt(doc.backorder_qty),
		"reserved_qty": flt(doc.reserved_qty),
		"outstanding": outstanding,
		"notification": doc.notification,
	}


def _payment_result(ticket_name, duplicate, payment=None):
	doc = frappe.get_doc("Sales Ticket", ticket_name)
	payment = payment or doc.payment_entry
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"payment_entry": payment,
		"payment_status": doc.payment_status,
		"outstanding": flt(frappe.db.get_value("Sales Invoice", doc.sales_invoice, "outstanding_amount"), 2),
		"sales_invoice": doc.sales_invoice,
	}


def _return_result(name, duplicate):
	doc = frappe.get_doc("Sales Return", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"status": doc.status,
		"decision": doc.decision,
		"delivery_note": doc.delivery_note,
		"credit_note": doc.credit_note,
		"stock_entry": doc.stock_entry,
		"quality_inspection": doc.quality_inspection,
		"qty": flt(doc.qty),
	}


def _invoice_text(doc):
	rows = "\n".join(f"{row.item_code} {row.qty} {flt(row.amount, 2)}" for row in doc.items)
	return f"Invoice {doc.name}\n{rows}\nTotal {flt(doc.grand_total, 2)}"


def _key(value):
	key = (value or "").strip()
	if not key:
		frappe.throw(_("An idempotency key is required."))
	return key


def _lines(value):
	if isinstance(value, str):
		value = frappe.parse_json(value)
	rows = []
	for row in value or []:
		if not row.get("item_code") or flt(row.get("qty")) <= 0:
			frappe.throw(_("Each line needs an item and a quantity."))
		rows.append(dict(row))
	if not rows:
		frappe.throw(_("Add at least one line."))
	return rows


def _account(account_name):
	name = frappe.db.get_value("Account", {"company": COMPANY, "account_name": account_name, "is_group": 0}, "name")
	if not name:
		frappe.throw(_("Account {0} is missing.").format(account_name))
	return name


def _account_for_mode(mode):
	if mode in ("Card", "Bank"):
		return _account("Sarathee Bank")
	return _account("Cash")


def _cost_center():
	return frappe.db.get_value("Company", COMPANY, "cost_center")


def _warehouse(label):
	from sarathee_erp.setup import warehouse_for

	return warehouse_for(label)


def _ensure_roles():
	for role_name in ("Retail Cashier", "Wholesale Seller", "Sales Approver"):
		if frappe.db.exists("Role", role_name):
			continue
		frappe.get_doc(
			{"doctype": "Role", "role_name": role_name, "desk_access": 1, "is_custom": 1}
		).insert(ignore_permissions=True)


def _ensure_bank():
	if frappe.db.exists("Account", {"company": COMPANY, "account_name": "Sarathee Bank", "is_group": 0}):
		return
	parent = frappe.db.get_value("Account", {"company": COMPANY, "account_name": "Bank Accounts", "is_group": 1})
	if not parent:
		return
	frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": "Sarathee Bank",
			"parent_account": parent,
			"company": COMPANY,
			"is_group": 0,
			"account_type": "Bank",
			"root_type": "Asset",
			"report_type": "Balance Sheet",
		}
	).insert(ignore_permissions=True)


def _ensure_fee_account():
	if frappe.db.exists("Account", {"company": COMPANY, "account_name": "Courier Charges", "is_group": 0}):
		return
	parent = frappe.db.get_value(
		"Account", {"company": COMPANY, "account_name": "Freight and Forwarding Charges", "is_group": 0}, "parent_account"
	)
	if not parent:
		return
	frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": "Courier Charges",
			"parent_account": parent,
			"company": COMPANY,
			"is_group": 0,
			"root_type": "Expense",
			"report_type": "Profit and Loss",
		}
	).insert(ignore_permissions=True)


def _ensure_customer_group():
	if not frappe.db.exists("Customer Group", "Commercial"):
		return


def _ensure_walk_in():
	if frappe.db.exists("Customer", {"customer_name": "Walk-in Customer"}):
		return
	frappe.get_doc(
		{
			"doctype": "Customer",
			"naming_series": "CUST-.YYYY.-",
			"customer_name": "Walk-in Customer",
			"customer_type": "Individual",
			"customer_group": "Individual",
			"territory": "Sri Lanka",
		}
	).insert(ignore_permissions=True)


def _ensure_permissions():
	from sarathee_erp.setup import _perm

	read = {"read": 1, "print": 1, "export": 1, "report": 1}
	for role in ("Retail Cashier", "Wholesale Seller", "Director", "Sales Approver"):
		_perm("Sales Invoice", role, read)
		_perm("Sales Order", role, read)
		_perm("Delivery Note", role, read)
		_perm("Payment Entry", role, read)
	frappe.clear_cache()
