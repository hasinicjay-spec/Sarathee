"""Whitelisted API. Authorization is enforced in the service, not only in the UI."""

import frappe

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
