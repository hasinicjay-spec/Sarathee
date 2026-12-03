import frappe
from frappe.model.document import Document


class UserWarehouseAssignment(Document):
	def validate(self):
		self.assignment_key = f"{self.user}::{self.warehouse}"
		existing = frappe.db.exists(
			"User Warehouse Assignment",
			{"assignment_key": self.assignment_key, "name": ["!=", self.name]},
		)
		if existing:
			frappe.throw(f"{self.user} is already assigned to {self.warehouse}.")
		if self.warehouse and not self.company:
			self.company = frappe.db.get_value("Warehouse", self.warehouse, "company")
