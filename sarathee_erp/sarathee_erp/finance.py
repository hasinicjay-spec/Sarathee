"""Petty cash, journals, bank matching, and the owner screen. Sales figures are not rewritten."""

import frappe
from frappe import _
from frappe.utils import flt, today

from sarathee_erp.access import as_system, require_user
from sarathee_erp.constants import COMPANY


def request_petty_cash(idempotency_key, amount, expense_account):
	user = require_user()
	key = (idempotency_key or "").strip()
	existing = frappe.db.get_value("Petty Cash", {"idempotency_key": key}, "name")
	if existing:
		return _petty_result(existing, duplicate=True)
	doc = frappe.get_doc(
		{
			"doctype": "Petty Cash",
			"idempotency_key": key,
			"requester": user,
			"amount": flt(amount),
			"expense_account": expense_account,
			"status": "Pending",
		}
	)
	doc.insert(ignore_permissions=True)
	return _petty_result(doc.name, duplicate=False)


def approve_petty_cash(name):
	user = require_user()
	doc = frappe.get_doc("Petty Cash", name)
	if doc.requester == user:
		frappe.throw(_("A different person has to approve this petty cash expense."), frappe.PermissionError)
	if "Director" not in set(frappe.get_roles(user)) and "Payroll Approver" not in set(frappe.get_roles(user)):
		frappe.throw(_("You cannot approve petty cash."), frappe.PermissionError)
	if doc.status == "Posted":
		return _petty_result(doc.name, duplicate=True)

	def post():
		journal = _journal(
			[
				{"account": doc.expense_account, "debit_in_account_currency": flt(doc.amount)},
				{"account": _cash(), "credit_in_account_currency": flt(doc.amount)},
			],
			f"Petty cash {doc.name}",
		)
		doc.approver = user
		doc.journal_entry = journal
		doc.status = "Posted"
		doc.save(ignore_permissions=True)
		return doc.name

	as_system(post)
	return _petty_result(name, duplicate=False)


def post_journal(accounts, remark):
	"""Reject a journal whose debits and credits do not match."""
	require_user()
	debits = sum(flt(row.get("debit_in_account_currency")) for row in accounts)
	credits = sum(flt(row.get("credit_in_account_currency")) for row in accounts)
	if abs(debits - credits) > 0.01:
		frappe.throw(_("This journal is not balanced."))
	name = as_system(lambda: _journal(accounts, remark))
	return {"name": name, "debit": debits, "credit": credits}


def reverse_journal(name, reason):
	"""The original journal stays posted. The reversal is a new document."""
	require_user()
	if not (reason or "").strip():
		frappe.throw(_("A reversal needs a reason."))
	original = frappe.get_doc("Journal Entry", name)
	if original.docstatus != 1:
		frappe.throw(_("Only a posted journal can be reversed."))
	accounts = []
	for row in original.accounts:
		accounts.append(
			{
				"account": row.account,
				"party_type": row.party_type,
				"party": row.party,
				"debit_in_account_currency": flt(row.credit_in_account_currency),
				"credit_in_account_currency": flt(row.debit_in_account_currency),
				"cost_center": row.cost_center,
			}
		)
	reversal = as_system(lambda: _journal(accounts, f"Reversal of {name}: {reason}"))
	original.reload()
	return {"original": original.name, "original_docstatus": original.docstatus, "reversal": reversal, "reason": reason}


def match_bank(payment_entry, statement_amount):
	"""Match a bank line to a collection. The amounts have to be the same."""
	require_user()
	paid = flt(frappe.db.get_value("Payment Entry", payment_entry, "paid_amount"))
	matched = abs(paid - flt(statement_amount)) <= 0.01
	if not matched:
		frappe.throw(_("The bank line does not match the collection."))
	existing = frappe.db.get_value("Bank Match", {"payment_entry": payment_entry}, "name")
	if existing:
		return {"duplicate": True, "name": existing, "matched": True, "amount": paid}
	doc = frappe.get_doc(
		{
			"doctype": "Bank Match",
			"payment_entry": payment_entry,
			"statement_amount": flt(statement_amount),
			"matched": 1,
		}
	)
	doc.insert(ignore_permissions=True)
	return {"duplicate": False, "name": doc.name, "matched": True, "amount": paid}


def lock_period(start_date, end_date):
	"""Close sales invoices in a past period."""
	require_user()
	if "Director" not in set(frappe.get_roles(frappe.session.user)):
		frappe.throw(_("You cannot lock an accounting period."), frappe.PermissionError)
	abbr = frappe.db.get_value("Company", COMPANY, "abbr")
	period_name = f"Closed {start_date} {end_date}"
	name = f"{period_name} - {abbr}"
	if frappe.db.exists("Accounting Period", name):
		return {"name": name, "duplicate": True}
	doc = frappe.get_doc(
		{
			"doctype": "Accounting Period",
			"period_name": period_name,
			"company": COMPANY,
			"start_date": start_date,
			"end_date": end_date,
			"closed_documents": [{"document_type": "Sales Invoice", "closed": 1}],
		}
	)
	doc.insert(ignore_permissions=True)
	return {"name": doc.name, "duplicate": False}


def trial_balance():
	require_user()
	row = frappe.db.sql(
		"""
		select ifnull(sum(debit), 0) as debit, ifnull(sum(credit), 0) as credit
		from `tabGL Entry`
		where company=%s and is_cancelled=0
		""",
		COMPANY,
		as_dict=True,
	)[0]
	return {"debit": flt(row.debit, 2), "credit": flt(row.credit, 2), "balanced": abs(flt(row.debit) - flt(row.credit)) < 0.05}


def customer_ageing():
	require_user()
	rows = frappe.db.sql(
		"""
		select name, customer, outstanding_amount, posting_date
		from `tabSales Invoice`
		where company=%s and docstatus=1 and outstanding_amount > 0.01
		order by posting_date asc
		""",
		COMPANY,
		as_dict=True,
	)
	return [
		{"invoice": row.name, "customer": row.customer, "outstanding": flt(row.outstanding_amount, 2)}
		for row in rows
	]


def sales_by_branch():
	require_user()
	rows = frappe.db.sql(
		"""
		select item.warehouse, ifnull(sum(item.base_amount), 0) as amount
		from `tabSales Invoice Item` item
		inner join `tabSales Invoice` invoice on invoice.name = item.parent
		where invoice.company=%s and invoice.docstatus=1 and ifnull(invoice.is_return, 0)=0
		group by item.warehouse
		""",
		COMPANY,
		as_dict=True,
	)
	return [{"warehouse": row.warehouse, "amount": flt(row.amount, 2)} for row in rows]


def stock_valuation():
	require_user()
	rows = frappe.db.sql(
		"""
		select item_code, warehouse, actual_qty, stock_value
		from `tabBin`
		where actual_qty != 0
		order by warehouse, item_code
		""",
		as_dict=True,
	)
	return [
		{
			"item_code": row.item_code,
			"warehouse": row.warehouse,
			"qty": flt(row.actual_qty, 2),
			"value": flt(row.stock_value, 2),
		}
		for row in rows
	]


def owner_screen():
	"""Posted answers for the owner: sales, cash, debtors, reorder, and open work."""
	user = require_user()
	if "Director" not in set(frappe.get_roles(user)):
		frappe.throw(_("Only an owner can open this screen."), frappe.PermissionError)
	owing = customer_ageing()
	open_orders = frappe.get_all(
		"Work Order",
		filters={"company": COMPANY, "docstatus": 1, "status": ["not in", ["Completed", "Closed", "Stopped"]]},
		fields=["name", "production_item", "status", "qty", "produced_qty"],
		ignore_permissions=True,
	)
	return {
		"sales_by_branch": sales_by_branch(),
		"cash_reconciled": bool(frappe.db.count("Bank Match", {"matched": 1})),
		"who_owes": owing,
		"below_reorder": _below_reorder(),
		"open_work_orders": open_orders,
	}


def _below_reorder():
	rows = frappe.db.sql(
		"""
		select parent as item_code, warehouse, warehouse_reorder_level
		from `tabItem Reorder`
		where warehouse_reorder_level > 0
		""",
		as_dict=True,
	)
	found = []
	for row in rows:
		on_hand = flt(frappe.db.get_value("Bin", {"item_code": row.item_code, "warehouse": row.warehouse}, "actual_qty"))
		if on_hand < flt(row.warehouse_reorder_level):
			found.append(
				{
					"item_code": row.item_code,
					"warehouse": row.warehouse,
					"on_hand": on_hand,
					"reorder_level": flt(row.warehouse_reorder_level),
				}
			)
	return found


def _journal(accounts, remark):
	prepared = []
	cost_center = frappe.db.get_value("Company", COMPANY, "cost_center")
	for row in accounts:
		prepared.append({**row, "cost_center": row.get("cost_center") or cost_center})
	doc = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"naming_series": "ACC-JV-.YYYY.-",
			"voucher_type": "Journal Entry",
			"posting_date": today(),
			"company": COMPANY,
			"user_remark": remark,
			"accounts": prepared,
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc.name


def _cash():
	return frappe.db.get_value("Account", {"company": COMPANY, "account_name": "Cash", "is_group": 0})


def _petty_result(name, duplicate):
	doc = frappe.get_doc("Petty Cash", name)
	return {
		"duplicate": duplicate,
		"name": doc.name,
		"status": doc.status,
		"amount": flt(doc.amount, 2),
		"journal_entry": doc.journal_entry,
		"requester": doc.requester,
		"approver": doc.approver,
	}
