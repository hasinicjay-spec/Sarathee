import frappe
from frappe.model.document import Document

class SaratheeAuditLog(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Sarathee audit log cannot be changed.", frappe.PermissionError)
    def on_trash(self):
        frappe.throw("Sarathee audit log cannot be deleted.", frappe.PermissionError)
