"""Opening CSV templates. Posting into the operating company is refused."""

import csv
import io

import frappe
from frappe import _

from sarathee_erp.access import require_user
from sarathee_erp.constants import COMPANY

TEMPLATES = {
	"products": ["item_code", "item_name", "item_group", "uom"],
	"barcodes": ["item_code", "barcode"],
	"rolls": ["roll_id", "length_yards", "warehouse"],
	"opening_stock": ["item_code", "warehouse", "qty", "rate"],
	"customers": ["customer_code", "customer_name"],
	"suppliers": ["supplier_code", "supplier_name"],
	"employees": ["employee_code", "first_name"],
	"outstanding_invoices": ["customer_code", "amount"],
	"opening_balances": ["account", "debit", "credit"],
}


def csv_template(kind):
	require_user()
	columns = TEMPLATES.get(kind)
	if not columns:
		frappe.throw(_("Unknown import {0}.").format(kind))
	buffer = io.StringIO()
	writer = csv.writer(buffer)
	writer.writerow(columns)
	return {"kind": kind, "columns": columns, "csv": buffer.getvalue()}


def preview_import(kind, content, company):
	"""Show row errors and duplicates. The operating company's books are not changed."""
	require_user()
	if company == COMPANY:
		frappe.throw(_("Opening balances are not posted into {0}.").format(COMPANY))
	columns = TEMPLATES.get(kind)
	if not columns:
		frappe.throw(_("Unknown import {0}.").format(kind))
	reader = csv.DictReader(io.StringIO(content))
	errors = []
	seen = set()
	rows = []
	for index, row in enumerate(reader, start=2):
		if columns[0] not in row:
			errors.append(f"Row {index}: missing {columns[0]}.")
			continue
		code = (row.get(columns[0]) or "").strip()
		if not code:
			errors.append(f"Row {index}: {columns[0]} is blank.")
			continue
		if code in seen:
			errors.append(f"Row {index}: duplicate {columns[0]} {code}.")
			continue
		seen.add(code)
		rows.append(row)
	return {"company": company, "kind": kind, "rows": len(rows), "errors": errors, "posted": False}


def import_customers(content, company):
	"""Create customers for a non-operating company. A duplicate code is rejected."""
	require_user()
	if company == COMPANY:
		frappe.throw(_("Opening balances are not posted into {0}.").format(COMPANY))
	preview = preview_import("customers", content, company)
	if preview["errors"]:
		return {**preview, "created": []}
	created = []
	for row in csv.DictReader(io.StringIO(content)):
		code = row["customer_code"].strip()
		if frappe.db.exists("Customer", {"customer_name": code}):
			return {"posted": False, "errors": [f"Duplicate customer code {code}."], "created": created}
		doc = frappe.get_doc(
			{
				"doctype": "Customer",
				"naming_series": "CUST-.YYYY.-",
				"customer_name": code,
				"customer_type": "Company",
				"customer_group": "Commercial",
				"territory": "Sri Lanka",
			}
		)
		doc.insert(ignore_permissions=True)
		created.append(doc.name)
	return {"posted": True, "errors": [], "created": created, "company": company}
