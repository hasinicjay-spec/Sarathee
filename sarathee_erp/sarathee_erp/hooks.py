app_name = "sarathee_erp"
app_title = "Sarathee ERP"
app_publisher = "Sarathee Denim"
app_description = "Sarathee Denim staff tools on ERPNext"
app_email = "dev@sarathee.local"
app_license = "MIT"
required_apps = ["frappe", "erpnext", "hrms"]

after_install = "sarathee_erp.setup.after_install"
after_migrate = "sarathee_erp.setup.after_migrate"

# Employee and User stay separate records. A user administrator creates logins.
doc_events = {
	"Employee": {
		"before_insert": "sarathee_erp.setup.block_employee_login_creation",
		"validate": "sarathee_erp.setup.block_employee_login_creation",
	}
}

# Later phases extend this app without a second stock or general ledger.
# Phase 2: item variants and barcodes on Item and Batch.
# Phase 3: BOM, Work Order, Job Card, and manufacturing Stock Entry.
# Phase 4: sales order, delivery note, invoice, payment, and returns.

has_permission = {
	"Sales Invoice": "sarathee_erp.selling.invoice_has_permission",
	"Sales Ticket": "sarathee_erp.selling.ticket_has_permission",
	"Salary Slip": "sarathee_erp.payroll.salary_slip_has_permission",
}
# A second Company record is the supported path for another legal entity.
# Intercompany journals are not implemented.
