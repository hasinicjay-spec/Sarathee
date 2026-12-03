"""Server-side checks. Guests and users without a stock role are denied."""

import json

import frappe
from frappe import _

from sarathee_erp.constants import RECEIPT_ROLES


def loads(value):
	if isinstance(value, str):
		value = json.loads(value) if value else None
	return value


def require_user():
	user = frappe.session.user
	if not user or user == "Guest":
		frappe.throw(_("Sign in to continue."), frappe.PermissionError)
	if user != "Administrator" and not frappe.db.get_value("User", user, "enabled"):
		frappe.throw(_("This login is suspended."), frappe.PermissionError)
	return user


def require_stock_role():
	user = require_user()
	if not set(frappe.get_roles(user)).intersection(RECEIPT_ROLES):
		frappe.throw(_("You are not allowed to handle stock."), frappe.PermissionError)
	return user


def require_warehouse(warehouse):
	from sarathee_erp.receiving import assert_can_receive

	user = require_stock_role()
	assert_can_receive(user, warehouse)
	return user


def require_approver(requester):
	user = require_stock_role()
	if user == requester:
		frappe.throw(_("The requester cannot approve their own stock adjustment."), frappe.PermissionError)
	if "Director" not in set(frappe.get_roles(user)):
		frappe.throw(_("A director has to approve this stock adjustment."), frappe.PermissionError)
	return user


def as_system(callback):
	previous = frappe.session.user
	frappe.set_user("Administrator")
	try:
		return callback()
	finally:
		frappe.set_user(previous)
