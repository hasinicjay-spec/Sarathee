"""TextIt messages. The API key stays in the server environment, never in git."""

import base64
import json
import os

import frappe
from frappe import _
from frappe.utils import cint

from sarathee_erp.access import require_user

TEXTIT_URL = "https://api.textit.biz/"
TEMPLATES = {
	"order_confirmation": {
		"en": "Sarathee Denim: order {name} is confirmed.",
		"si": "සරතී ඩෙනිම්: ඇණවුම {name} තහවුරුයි.",
	},
	"pickup": {
		"en": "Sarathee Denim: order {name} is ready for pickup.",
		"si": "සරතී ඩෙනිම්: ඇණවුම {name} ලබා ගැනීමට සූදානම්.",
	},
	"dispatch": {
		"en": "Sarathee Denim: order {name} is on the way. Waybill {waybill}.",
		"si": "සරතී ඩෙනිම්: ඇණවුම {name} යවා ඇත. Waybill {waybill}.",
	},
	"payment_reminder": {
		"en": "Sarathee Denim: invoice {name} still has a balance.",
		"si": "සරතී ඩෙනිම්: ඉන්වොයිසිය {name} හි ශේෂයක් ඇත.",
	},
}


class AmbiguousTimeout(Exception):
	"""The provider may have accepted the message. Do not send it again blindly."""


class FakeTextIt:
	"""Test double. Records one acceptance even when the client times out."""

	def __init__(self):
		self.sent = []
		self.accepted = {}
		self.timeout_once = False

	def send(self, payload, headers):
		key = headers.get("Idempotency-Key")
		self.sent.append({"payload": payload, "headers": headers})
		provider_id = f"msg-{len(self.sent)}"
		self.accepted[key] = provider_id
		if self.timeout_once:
			self.timeout_once = False
			raise AmbiguousTimeout()
		return {"status": "accepted", "id": provider_id}

	def find(self, idempotency_key):
		return self.accepted.get(idempotency_key)


_provider = None


def set_provider(provider):
	global _provider
	_provider = provider


def get_provider():
	return _provider or RealTextIt()


def normalize_phone(value):
	digits = "".join(ch for ch in str(value or "") if ch.isdigit())
	if digits.startswith("00"):
		digits = digits[2:]
	if digits.startswith("0"):
		digits = "94" + digits[1:]
	if len(digits) == 9:
		digits = "94" + digits
	if not (digits.startswith("94") and len(digits) == 11):
		frappe.throw(_("Enter a Sri Lankan mobile number."))
	return digits


def preview(event, language, name, waybill=""):
	require_user()
	return render(event, language, name, waybill)


def render(event, language, name, waybill=""):
	languages = TEMPLATES.get(event) or {}
	template = languages.get(language) or languages.get("en")
	if not template:
		frappe.throw(_("Unknown message {0}.").format(event))
	return template.format(name=name, waybill=waybill or "")


def set_preference(customer, phone, language="en", opted_out=False):
	normalized = normalize_phone(phone) if phone else ""
	name = frappe.db.get_value("Sms Preference", {"customer": customer}, "name")
	if name:
		doc = frappe.get_doc("Sms Preference", name)
	else:
		doc = frappe.get_doc({"doctype": "Sms Preference", "customer": customer})
	doc.phone = normalized
	doc.language = language or "en"
	doc.opted_out = 1 if opted_out else 0
	if doc.is_new():
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
	return {"customer": customer, "phone": doc.phone, "language": doc.language, "opted_out": cint(doc.opted_out)}


def queue_message(reference_doctype, reference_name, event, phone, language, customer=None, waybill=""):
	"""Store the notification and ask the worker to send it only after commit."""
	idempotency = f"{reference_doctype}:{reference_name}:{event}"
	existing = frappe.db.get_value("Sms Message", {"idempotency_key": idempotency}, "name")
	if existing:
		return existing
	pref = None
	if customer:
		pref = frappe.db.get_value(
			"Sms Preference", {"customer": customer}, ["opted_out", "language", "phone"], as_dict=True
		)
	opted_out = bool(pref and pref.opted_out)
	body = render(event, (pref.language if pref and pref.language else language) or "en", reference_name, waybill)
	doc = frappe.get_doc(
		{
			"doctype": "Sms Message",
			"idempotency_key": idempotency,
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"event": event,
			"phone": normalize_phone(phone) if phone and not opted_out else (phone or ""),
			"language": (pref.language if pref and pref.language else language) or "en",
			"body": body,
			"status": "opted_out" if opted_out else "queued",
			"delivered": 0,
		}
	)
	doc.insert(ignore_permissions=True)
	if frappe.get_meta(reference_doctype).has_field("notification"):
		frappe.db.set_value(reference_doctype, reference_name, "notification", doc.name)
	if doc.status == "queued":
		def _later(message_name=doc.name):
			# The row is already queued. Redis is optional: Hostinger cron calls drain.
			try:
				frappe.enqueue(
					"sarathee_erp.sms.deliver",
					queue="short",
					message_name=message_name,
					enqueue_after_commit=True,
				)
			except Exception:
				frappe.logger("sarathee_erp").info("SMS %s stays queued for cron", message_name)

		frappe.db.after_commit.add(_later)
	return doc.name


def drain(limit=20):
	"""Send queued messages and resolve ambiguous ones. A cron tick is enough."""
	names = frappe.get_all(
		"Sms Message",
		filters={"status": ("in", ("queued", "ambiguous"))},
		pluck="name",
		limit_page_length=cint(limit) or 20,
		order_by="creation asc",
	)
	return [deliver(name) for name in names]


def deliver(message_name):
	"""Worker. Provider acceptance is stored, and it is not treated as delivery."""
	doc = frappe.get_doc("Sms Message", message_name)
	if doc.status in ("accepted", "opted_out"):
		return _result(doc)
	if doc.status == "ambiguous":
		found = get_provider().find(doc.idempotency_key)
		if found:
			doc.provider_id = found
			doc.status = "accepted"
			doc.delivered = 0
			doc.save(ignore_permissions=True)
			return _result(doc)
	try:
		response = get_provider().send(
			{"to": doc.phone, "text": doc.body},
			build_headers(doc.idempotency_key),
		)
	except AmbiguousTimeout:
		doc.status = "ambiguous"
		doc.save(ignore_permissions=True)
		return _result(doc)
	doc.provider_id = response.get("id")
	doc.status = "accepted"
	doc.delivered = 0
	doc.save(ignore_permissions=True)
	return _result(doc)


def remind_payment(sales_invoice):
	require_user()
	customer = frappe.db.get_value("Sales Invoice", sales_invoice, "customer")
	pref = frappe.db.get_value("Sms Preference", {"customer": customer}, ["phone", "language"], as_dict=True)
	if not pref or not pref.phone:
		frappe.throw(_("This customer has no SMS number."))
	return queue_message("Sales Invoice", sales_invoice, "payment_reminder", pref.phone, pref.language or "en", customer)


def build_headers(idempotency_key):
	key = os.environ.get("TEXTIT_API_KEY") or frappe.conf.get("textit_api_key") or ""
	token = base64.b64encode(f"{key}:".encode()).decode() if key else ""
	return {
		"Content-Type": "application/json",
		"X-API-VERSION": "v1",
		"Authorization": f"Basic {token}" if token else "",
		"Idempotency-Key": idempotency_key,
	}


class RealTextIt:
	def send(self, payload, headers):
		if not headers.get("Authorization"):
			frappe.throw(_("TEXTIT_API_KEY is not configured."))
		import requests

		response = requests.post(TEXTIT_URL, data=json.dumps({"to": payload["to"], "text": payload["text"]}), headers={
			"Content-Type": headers["Content-Type"],
			"X-API-VERSION": headers["X-API-VERSION"],
			"Authorization": headers["Authorization"],
		}, timeout=20)
		response.raise_for_status()
		body = response.json()
		return {"status": "accepted", "id": body.get("id") or body.get("message_id") or ""}

	def find(self, idempotency_key):
		return None


def _result(doc):
	return {
		"name": doc.name,
		"status": doc.status,
		"provider_id": doc.provider_id,
		"delivered": cint(doc.delivered),
		"body": doc.body,
		"phone": doc.phone,
	}
