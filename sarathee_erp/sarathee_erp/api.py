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
from sarathee_erp.finance import approve_petty_cash as _approve_petty_cash
from sarathee_erp.finance import customer_ageing as _customer_ageing
from sarathee_erp.finance import lock_period as _lock_period
from sarathee_erp.finance import match_bank as _match_bank
from sarathee_erp.finance import owner_screen as _owner_screen
from sarathee_erp.finance import post_journal as _post_journal
from sarathee_erp.finance import request_petty_cash as _request_petty_cash
from sarathee_erp.finance import reverse_journal as _reverse_journal
from sarathee_erp.finance import sales_by_branch as _sales_by_branch
from sarathee_erp.finance import stock_valuation as _stock_valuation
from sarathee_erp.finance import trial_balance as _trial_balance
from sarathee_erp.manufacturing import bundle_ticket as _bundle_ticket
from sarathee_erp.opening import csv_template as _csv_template
from sarathee_erp.opening import import_customers as _import_customers
from sarathee_erp.opening import preview_import as _preview_import
from sarathee_erp.payroll import approve_payroll as _approve_payroll
from sarathee_erp.payroll import close_overnight_shift as _close_overnight_shift
from sarathee_erp.payroll import correct_missed_punch as _correct_missed_punch
from sarathee_erp.payroll import download_payslip as _download_payslip
from sarathee_erp.payroll import import_attendance_csv as _import_attendance_csv
from sarathee_erp.payroll import mark_open_punch as _mark_open_punch
from sarathee_erp.payroll import my_attendance as _my_attendance
from sarathee_erp.payroll import pay_absorbed_labour as _pay_absorbed_labour
from sarathee_erp.payroll import prepare_payroll as _prepare_payroll
from sarathee_erp.payroll import preview_apit as _preview_apit
from sarathee_erp.payroll import punch as _punch
from sarathee_erp.payroll import suspend_user as _suspend_user
from sarathee_erp.payroll import team_attendance as _team_attendance
from sarathee_erp.manufacturing import cost_preview as _cost_preview
from sarathee_erp.manufacturing import my_job_cards as _my_job_cards
from sarathee_erp.manufacturing import outsource_job as _outsource_job
from sarathee_erp.manufacturing import record_operation as _record_operation
from sarathee_erp.manufacturing import release_production as _release_production
from sarathee_erp.manufacturing import schedule_maintenance as _schedule_maintenance
from sarathee_erp.manufacturing import trace_finished_batch as _trace_finished_batch
from sarathee_erp.manufacturing import trace_roll as _trace_roll
from sarathee_erp.courier import remit_cod as _remit_cod
from sarathee_erp.courier import ship_cod as _ship_cod
from sarathee_erp.pos import close_shift as _close_shift
from sarathee_erp.pos import exchange as _exchange
from sarathee_erp.pos import hold_basket as _hold_basket
from sarathee_erp.pos import open_shift as _open_shift
from sarathee_erp.pos import pos_checkout as _pos_checkout
from sarathee_erp.pos import receipt as _receipt
from sarathee_erp.receiving import receive_rolls as _receive_rolls
from sarathee_erp.receiving import session_context
from sarathee_erp.selling import approve_sale as _approve_sale
from sarathee_erp.selling import collect_payment as _collect_payment
from sarathee_erp.selling import download_invoice as _download_invoice
from sarathee_erp.selling import inspect_return as _inspect_return
from sarathee_erp.selling import open_customer as _open_customer
from sarathee_erp.selling import preview_wholesale as _preview_wholesale
from sarathee_erp.selling import print_invoice as _print_invoice
from sarathee_erp.selling import quote_and_reserve as _quote_and_reserve
from sarathee_erp.selling import read_invoice as _read_invoice
from sarathee_erp.selling import repeat_order as _repeat_order
from sarathee_erp.selling import request_return as _request_return
from sarathee_erp.selling import save_wholesale_step as _save_wholesale_step
from sarathee_erp.selling import sell_credit as _sell_credit
from sarathee_erp.selling import submit_wholesale as _submit_wholesale
from sarathee_erp.sms import deliver as _deliver_sms
from sarathee_erp.sms import normalize_phone as _normalize_phone
from sarathee_erp.sms import preview as _preview_sms
from sarathee_erp.sms import remind_payment as _remind_payment
from sarathee_erp.sms import set_preference as _set_preference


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


@frappe.whitelist()
def open_customer(name, credit_limit=None, phone=None, language="en", opted_out=False):
	return _open_customer(name, credit_limit, phone, language, opted_out)


@frappe.whitelist()
def sell_credit(idempotency_key, warehouse, customer, lines, deliver_qty=None, terms_days=0, price_list=None, tax_rate=0, reserve_only=False, discount_percent=None, fulfilment_method=None):
	return _sell_credit(
		idempotency_key,
		warehouse,
		customer,
		lines,
		deliver_qty=deliver_qty,
		terms_days=terms_days,
		price_list=price_list,
		tax_rate=tax_rate,
		reserve_only=reserve_only,
		discount_percent=discount_percent,
		fulfilment_method=fulfilment_method,
	)


@frappe.whitelist()
def collect_payment(idempotency_key, sales_ticket, amount, mode="Cash", reference=None):
	return _collect_payment(idempotency_key, sales_ticket, amount, mode, reference)


@frappe.whitelist()
def request_return(idempotency_key, sales_ticket, qty):
	return _request_return(idempotency_key, sales_ticket, qty)


@frappe.whitelist()
def inspect_return(idempotency_key, sales_return, decision):
	return _inspect_return(idempotency_key, sales_return, decision)


@frappe.whitelist()
def approve_sale(name):
	return _approve_sale(name)


@frappe.whitelist()
def quote_and_reserve(idempotency_key, warehouse, customer, lines):
	return _quote_and_reserve(idempotency_key, warehouse, customer, lines)


@frappe.whitelist()
def save_wholesale_step(idempotency_key, warehouse, step, payload):
	return _save_wholesale_step(idempotency_key, warehouse, step, payload)


@frappe.whitelist()
def preview_wholesale(lines, price_list=None, tax_rate=0, customer=None):
	return _preview_wholesale(lines, price_list, tax_rate, customer)


@frappe.whitelist()
def submit_wholesale(idempotency_key, warehouse, customer, lines, deliver_qty=None, terms_days=0, price_list=None, tax_rate=0):
	return _submit_wholesale(
		idempotency_key,
		warehouse,
		customer,
		lines,
		deliver_qty=deliver_qty,
		terms_days=terms_days,
		price_list=price_list,
		tax_rate=tax_rate,
	)


@frappe.whitelist()
def repeat_order(sales_ticket, idempotency_key, warehouse):
	return _repeat_order(sales_ticket, idempotency_key, warehouse)


@frappe.whitelist()
def read_invoice(name):
	return _read_invoice(name)


@frappe.whitelist()
def print_invoice(name):
	return _print_invoice(name)


@frappe.whitelist()
def download_invoice(name):
	return _download_invoice(name)


@frappe.whitelist()
def hold_basket(idempotency_key, warehouse, lines, till="1"):
	return _hold_basket(idempotency_key, warehouse, lines, till)


@frappe.whitelist()
def pos_checkout(idempotency_key, warehouse, lines, tenders, till="1", customer="Walk-in Customer", fail_before_payment=False):
	return _pos_checkout(idempotency_key, warehouse, lines, tenders, till, customer, fail_before_payment)


@frappe.whitelist()
def exchange(idempotency_key, warehouse, sales_ticket, return_qty, new_lines, customer=None):
	return _exchange(idempotency_key, warehouse, sales_ticket, return_qty, new_lines, customer)


@frappe.whitelist()
def open_shift(idempotency_key, warehouse, till, opening_float):
	return _open_shift(idempotency_key, warehouse, till, opening_float)


@frappe.whitelist()
def close_shift(idempotency_key, shift_name, counted, handed_to=None):
	return _close_shift(idempotency_key, shift_name, counted, handed_to)


@frappe.whitelist()
def receipt(sales_ticket, layout="80mm"):
	return _receipt(sales_ticket, layout)


@frappe.whitelist()
def ship_cod(idempotency_key, sales_invoice, courier, cartons):
	return _ship_cod(idempotency_key, sales_invoice, courier, cartons)


@frappe.whitelist()
def remit_cod(idempotency_key, shipment, collected, fee):
	return _remit_cod(idempotency_key, shipment, collected, fee)


@frappe.whitelist()
def preview_sms(event, language, name, waybill=""):
	return _preview_sms(event, language, name, waybill)


@frappe.whitelist()
def set_sms_preference(customer, phone, language="en", opted_out=False):
	return _set_preference(customer, phone, language, opted_out)


@frappe.whitelist()
def normalize_phone(value):
	return _normalize_phone(value)


@frappe.whitelist()
def deliver_sms(message_name):
	return _deliver_sms(message_name)


@frappe.whitelist()
def remind_payment(sales_invoice):
	return _remind_payment(sales_invoice)


@frappe.whitelist()
def punch(employee, log_time, branch=None, device=False):
	return _punch(employee, log_time, branch, device)


@frappe.whitelist()
def close_overnight_shift(employee, start, end, branch=None):
	return _close_overnight_shift(employee, start, end, branch)


@frappe.whitelist()
def correct_missed_punch(employee, attendance_date, out_time, approver_note=None):
	return _correct_missed_punch(employee, attendance_date, out_time, approver_note)


@frappe.whitelist()
def mark_open_punch(employee, attendance_date):
	return _mark_open_punch(employee, attendance_date)


@frappe.whitelist()
def import_attendance_csv(content):
	return _import_attendance_csv(content)


@frappe.whitelist()
def prepare_payroll(idempotency_key, employee, gross, attendance_date=None):
	return _prepare_payroll(idempotency_key, employee, gross, attendance_date)


@frappe.whitelist()
def approve_payroll(idempotency_key, payroll_run):
	return _approve_payroll(idempotency_key, payroll_run)


@frappe.whitelist()
def pay_absorbed_labour(idempotency_key, labour_source_id):
	return _pay_absorbed_labour(idempotency_key, labour_source_id)


@frappe.whitelist()
def preview_apit(monthly_profits):
	return _preview_apit(monthly_profits)


@frappe.whitelist()
def download_payslip(salary_slip):
	return _download_payslip(salary_slip)


@frappe.whitelist()
def my_attendance():
	return _my_attendance()


@frappe.whitelist()
def team_attendance(branch):
	return _team_attendance(branch)


@frappe.whitelist()
def suspend_user(email):
	return _suspend_user(email)


@frappe.whitelist()
def request_petty_cash(idempotency_key, amount, expense_account):
	return _request_petty_cash(idempotency_key, amount, expense_account)


@frappe.whitelist()
def approve_petty_cash(name):
	return _approve_petty_cash(name)


@frappe.whitelist()
def post_journal(accounts, remark):
	return _post_journal(accounts, remark)


@frappe.whitelist()
def reverse_journal(name, reason):
	return _reverse_journal(name, reason)


@frappe.whitelist()
def match_bank(payment_entry, statement_amount):
	return _match_bank(payment_entry, statement_amount)


@frappe.whitelist()
def lock_period(start_date, end_date):
	return _lock_period(start_date, end_date)


@frappe.whitelist()
def trial_balance():
	return _trial_balance()


@frappe.whitelist()
def customer_ageing():
	return _customer_ageing()


@frappe.whitelist()
def sales_by_branch():
	return _sales_by_branch()


@frappe.whitelist()
def stock_valuation():
	return _stock_valuation()


@frappe.whitelist()
def owner_screen():
	return _owner_screen()


@frappe.whitelist()
def csv_template(kind):
	return _csv_template(kind)


@frappe.whitelist()
def preview_import(kind, content, company):
	return _preview_import(kind, content, company)


@frappe.whitelist()
def import_customers(content, company):
	return _import_customers(content, company)
