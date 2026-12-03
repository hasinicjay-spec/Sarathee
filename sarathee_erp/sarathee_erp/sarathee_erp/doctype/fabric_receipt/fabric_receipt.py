from frappe.model.document import Document

from sarathee_erp.receiving import post_receipt, validate_receipt


class FabricReceipt(Document):
	def validate(self):
		validate_receipt(self)

	def on_submit(self):
		post_receipt(self)
