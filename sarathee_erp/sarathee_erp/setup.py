"""Site setup for one Sri Lankan company. Safe to run more than once."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import getdate, today
from frappe.utils.password import update_password

from sarathee_erp.constants import (
	ABBR,
	COMPANY,
	COUNTRY,
	CURRENCY,
	DEV_PASSWORD,
	ITEM_CODE,
	ITEM_GROUP,
	LOCATIONS,
	SUPPLIER,
	SUPPLIER_CURRENCY,
	SUPPLIER_GROUP,
	TIMEZONE,
	UOM,
)


def after_install():
	ensure_site()


def after_migrate():
	ensure_site()


def ensure_site():
	"""Create the company, locations, roles, and fabric item if they are missing."""
	frappe.flags.ignore_permissions = True
	_ensure_roles()
	_ensure_erpnext_fixtures()
	_ensure_regional_defaults()
	_ensure_fiscal_year()
	_ensure_company()
	_ensure_masters()
	_ensure_locations()
	_ensure_custom_fields()
	_ensure_permissions()
	_ensure_settings()
	_ensure_demo_users()
	from sarathee_erp.catalog import ensure_catalog
	from sarathee_erp.manufacturing import ensure_production
	from sarathee_erp.payroll import ensure_payroll
	from sarathee_erp.selling import ensure_sales

	ensure_catalog()
	ensure_production()
	ensure_sales()
	ensure_payroll()
	frappe.db.commit()


def block_employee_login_creation(doc, method=None):
	"""Employee records do not mint logins. A user administrator creates a User."""
	if doc.get("create_user_automatically"):
		frappe.throw(
			"Employee records do not create user logins. Create the User separately, then link it.",
			frappe.PermissionError,
		)


def warehouse_for(label: str) -> str:
	name = frappe.db.get_value("Warehouse", {"warehouse_name": label, "company": COMPANY})
	if not name:
		frappe.throw(f"Warehouse {label} is not set up for {COMPANY}.")
	return name


def _ensure_erpnext_fixtures():
	"""ERPNext's company setup expects records that the setup wizard normally inserts."""
	if frappe.db.exists("Warehouse Type", "Transit") and frappe.db.exists("UOM", UOM):
		return
	from erpnext.setup.setup_wizard.operations.install_fixtures import install

	install(COUNTRY)


def _ensure_roles():
	for role_name in (
		"Director",
		"User Administrator",
		"Purchasing Officer",
		"Stock Clerk",
	):
		if frappe.db.exists("Role", role_name):
			continue
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": role_name,
				"desk_access": 1,
				"is_custom": 1,
			}
		).insert(ignore_permissions=True)


def _ensure_regional_defaults():
	for currency in (CURRENCY, SUPPLIER_CURRENCY):
		if frappe.db.exists("Currency", currency):
			frappe.db.set_value("Currency", currency, "enabled", 1)

	if not frappe.db.exists("UOM", UOM):
		frappe.get_doc({"doctype": "UOM", "uom_name": UOM}).insert(ignore_permissions=True)

	system = frappe.get_single("System Settings")
	system.country = COUNTRY
	system.time_zone = TIMEZONE
	system.language = "en"
	system.enable_scheduler = 1
	if system.meta.has_field("setup_complete"):
		system.setup_complete = 1
	system.flags.ignore_permissions = True
	system.save(ignore_permissions=True)
	frappe.db.set_single_value("System Settings", "setup_complete", 1)


def _ensure_fiscal_year():
	year = getdate(today()).year
	if frappe.db.exists("Fiscal Year", str(year)):
		return
	frappe.get_doc(
		{
			"doctype": "Fiscal Year",
			"year": str(year),
			"year_start_date": f"{year}-01-01",
			"year_end_date": f"{year}-12-31",
		}
	).insert(ignore_permissions=True)


def _ensure_company():
	if frappe.db.exists("Company", COMPANY):
		company = frappe.get_doc("Company", COMPANY)
	else:
		company = frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": COMPANY,
				"abbr": ABBR,
				"default_currency": CURRENCY,
				"country": COUNTRY,
				"valuation_method": "FIFO",
				"enable_perpetual_inventory": 1,
				"create_chart_of_accounts_based_on": "Standard Template",
				"chart_of_accounts": "Standard",
			}
		)
		company.insert(ignore_permissions=True)

	stock = _account(COMPANY, account_name="Stock In Hand", account_type="Stock")
	received = _account(COMPANY, account_type="Stock Received But Not Billed")
	changed = False
	if stock and company.default_inventory_account != stock:
		company.default_inventory_account = stock
		changed = True
	if received and company.stock_received_but_not_billed != received:
		company.stock_received_but_not_billed = received
		changed = True
	if not company.enable_perpetual_inventory:
		company.enable_perpetual_inventory = 1
		changed = True
	if changed:
		company.save(ignore_permissions=True)

	global_defaults = frappe.get_single("Global Defaults")
	global_defaults.default_company = COMPANY
	global_defaults.default_currency = CURRENCY
	global_defaults.flags.ignore_mandatory = True
	global_defaults.save(ignore_permissions=True)

	stock_settings = frappe.get_single("Stock Settings")
	stock_settings.valuation_method = "FIFO"
	stock_settings.item_naming_by = "Item Code"
	if stock_settings.meta.has_field("enable_serial_and_batch_no_for_item"):
		stock_settings.enable_serial_and_batch_no_for_item = 1
	if stock_settings.meta.has_field("do_not_use_batchwise_valuation"):
		stock_settings.do_not_use_batchwise_valuation = 0
	stock_settings.flags.ignore_permissions = True
	stock_settings.save(ignore_permissions=True)


def _ensure_masters():
	_ensure_tree("Item Group", "item_group_name", "All Item Groups", None, is_group=1)
	_ensure_tree("Item Group", "item_group_name", ITEM_GROUP, "All Item Groups", is_group=0)
	_ensure_tree("Supplier Group", "supplier_group_name", "All Supplier Groups", None, is_group=1)
	_ensure_tree("Supplier Group", "supplier_group_name", SUPPLIER_GROUP, "All Supplier Groups", is_group=0)

	_ensure_price_list("Standard Buying", CURRENCY, buying=1, selling=0)
	_ensure_price_list("Standard Selling", CURRENCY, buying=0, selling=1)
	_ensure_price_list("USD Buying", SUPPLIER_CURRENCY, buying=1, selling=0)
	_ensure_exchange_rate()

	if not frappe.db.exists("Supplier", SUPPLIER):
		frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": SUPPLIER,
				"supplier_group": SUPPLIER_GROUP,
				"supplier_type": "Company",
				"default_currency": SUPPLIER_CURRENCY,
				"country": COUNTRY,
			}
		).insert(ignore_permissions=True)

	if not frappe.db.exists("Item", ITEM_CODE):
		retail = warehouse_for("Retail Shop") if _location_exists("Retail Shop") else None
		item = {
			"doctype": "Item",
			"item_code": ITEM_CODE,
			"item_name": "Denim Fabric",
			"item_group": ITEM_GROUP,
			"stock_uom": UOM,
			"is_stock_item": 1,
			"is_purchase_item": 1,
			"include_item_in_manufacturing": 0,
			"has_batch_no": 1,
			"create_new_batch": 0,
			"valuation_method": "FIFO",
			"description": "Denim fabric received by the yard. Each roll is a batch.",
		}
		if retail:
			item["item_defaults"] = [{"company": COMPANY, "default_warehouse": retail}]
		frappe.get_doc(item).insert(ignore_permissions=True)


def _ensure_locations():
	parent = frappe.db.get_value(
		"Warehouse",
		{"company": COMPANY, "is_group": 1, "warehouse_name": "All Warehouses"},
	)
	if not parent:
		parent = frappe.db.get_value("Warehouse", {"company": COMPANY, "is_group": 1})
	stock_account = _account(COMPANY, account_name="Stock In Hand", account_type="Stock")
	for label in LOCATIONS:
		if frappe.db.exists("Warehouse", {"warehouse_name": label, "company": COMPANY}):
			continue
		doc = {
			"doctype": "Warehouse",
			"warehouse_name": label,
			"company": COMPANY,
			"is_group": 0,
			"parent_warehouse": parent,
		}
		if stock_account:
			doc["account"] = stock_account
		frappe.get_doc(doc).insert(ignore_permissions=True)

	# Item defaults need the retail warehouse, which is created after the item
	# when ensure_site runs from a completely empty site.
	retail = warehouse_for("Retail Shop")
	item = frappe.get_doc("Item", ITEM_CODE)
	if not any(row.company == COMPANY for row in item.get("item_defaults") or []):
		item.append("item_defaults", {"company": COMPANY, "default_warehouse": retail})
		item.save(ignore_permissions=True)


def _ensure_custom_fields():
	create_custom_fields(
		{
			"Batch": [
				{
					"fieldname": "sarathee_roll_section",
					"fieldtype": "Section Break",
					"label": "Sarathee Roll",
					"insert_after": "supplier",
				},
				{
					"fieldname": "sarathee_original_length",
					"fieldtype": "Float",
					"label": "Original Length (Yard)",
					"insert_after": "sarathee_roll_section",
					"read_only": 1,
				},
				{
					"fieldname": "sarathee_remaining_length",
					"fieldtype": "Float",
					"label": "Remaining Length (Yard)",
					"insert_after": "sarathee_original_length",
					"read_only": 1,
				},
				{
					"fieldname": "sarathee_warehouse",
					"fieldtype": "Link",
					"label": "Location",
					"options": "Warehouse",
					"insert_after": "sarathee_remaining_length",
					"read_only": 1,
				},
				{
					"fieldname": "sarathee_landed_cost",
					"fieldtype": "Currency",
					"label": "Landed Cost (LKR)",
					"options": CURRENCY,
					"insert_after": "sarathee_warehouse",
					"read_only": 1,
				},
			]
		},
		ignore_validate=True,
	)


def _ensure_permissions():
	read = {"read": 1, "report": 1, "export": 1, "print": 1}
	receive = {**read, "write": 1, "create": 1, "submit": 1}
	for role in ("Stock Clerk", "Purchasing Officer"):
		_perm("Fabric Receipt", role, receive)
		_perm("Fabric Roll", role, read)
		_perm("Fabric Receipt Audit Log", role, read)
		_perm("Warehouse", role, read)
	_perm("Fabric Receipt", "Director", read)
	_perm("Fabric Roll", "Director", {**read, "write": 1})
	_perm("Fabric Receipt Audit Log", "Director", read)
	_perm("Warehouse", "Director", {**read, "write": 1, "create": 1})
	_perm("User Warehouse Assignment", "Director", read)
	_perm(
		"User Warehouse Assignment",
		"User Administrator",
		{**read, "write": 1, "create": 1, "delete": 1},
	)
	_perm("Sarathee Settings", "Director", {**read, "write": 1})
	_perm("Sarathee Settings", "User Administrator", {**read, "write": 1})
	_perm("User", "User Administrator", {**read, "write": 1, "create": 1})
	_perm("Employee", "User Administrator", {**read, "write": 1, "create": 1})
	_perm("Employee", "Director", read)
	_perm("Warehouse", "User Administrator", {**read, "write": 1, "create": 1})
	frappe.clear_cache()


def _ensure_settings():
	retail = warehouse_for("Retail Shop")
	freight = _account(COMPANY, account_name="Freight and Forwarding Charges")
	settings = frappe.get_single("Sarathee Settings")
	settings.operating_company = COMPANY
	settings.fabric_item = ITEM_CODE
	settings.default_supplier = SUPPLIER
	settings.freight_account = freight
	settings.usd_price_list = "USD Buying"
	settings.default_receiving_warehouse = retail
	settings.country = COUNTRY
	settings.currency = CURRENCY
	settings.timezone = TIMEZONE
	settings.intercompany_enabled = 0
	settings.flags.ignore_permissions = True
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)


def _ensure_demo_users():
	all_warehouses = [warehouse_for(label) for label in LOCATIONS]
	retail = warehouse_for("Retail Shop")
	_ensure_user("director@sarathee.local", "Amara", ["Director"], all_warehouses)
	_ensure_user("users@sarathee.local", "Ravi", ["User Administrator"], [])
	_ensure_user("purchasing@sarathee.local", "Nadee", ["Purchasing Officer"], all_warehouses)
	_ensure_user("clerk@sarathee.local", "Kasun", ["Stock Clerk"], [retail])
	factory = warehouse_for("Garment Factory")
	_ensure_user("supervisor@sarathee.local", "Malik", ["Production Supervisor"], [factory])
	_ensure_user("operator@sarathee.local", "Saman", ["Operator"], [factory])
	wholesale = warehouse_for("Wholesale Shop 1")
	_ensure_user("cashier@sarathee.local", "Nimal", ["Retail Cashier"], [retail])
	_ensure_user("wholesale@sarathee.local", "Chathuri", ["Wholesale Seller"], [wholesale])
	_ensure_user("approver@sarathee.local", "Dilani", ["Sales Approver"], [wholesale, retail])


def ensure_user(email, first_name, roles, warehouses, password=DEV_PASSWORD):
	"""Create a staff login with no roles until the caller assigns them."""
	return _ensure_user(email, first_name, roles, warehouses, password)


def _ensure_user(email, first_name, roles, warehouses, password=DEV_PASSWORD):
	if frappe.db.exists("User", email):
		user = frappe.get_doc("User", email)
	else:
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": first_name,
				"enabled": 1,
				"user_type": "System User",
				"send_welcome_email": 0,
				"new_password": password,
			}
		)
		user.flags.ignore_permissions = True
		user.insert(ignore_permissions=True)
	current = set(frappe.get_roles(email))
	missing = [role for role in roles if role not in current]
	if missing:
		user.add_roles(*missing)
	for warehouse in warehouses:
		if frappe.db.exists("User Warehouse Assignment", {"user": email, "warehouse": warehouse}):
			continue
		frappe.get_doc(
			{
				"doctype": "User Warehouse Assignment",
				"user": email,
				"warehouse": warehouse,
				"company": COMPANY,
			}
		).insert(ignore_permissions=True)
	return email


def set_password(email, password):
	update_password(email, password)


def _ensure_exchange_rate():
	if frappe.db.exists(
		"Currency Exchange",
		{"from_currency": SUPPLIER_CURRENCY, "to_currency": CURRENCY, "date": today()},
	):
		return
	doc = frappe.get_doc(
		{
			"doctype": "Currency Exchange",
			"from_currency": SUPPLIER_CURRENCY,
			"to_currency": CURRENCY,
			"exchange_rate": 300,
			"date": today(),
		}
	)
	meta = frappe.get_meta("Currency Exchange")
	if meta.has_field("for_buying"):
		doc.for_buying = 1
	if meta.has_field("for_selling"):
		doc.for_selling = 1
	doc.insert(ignore_permissions=True)


def _ensure_price_list(name, currency, buying, selling):
	if frappe.db.exists("Price List", name):
		return
	frappe.get_doc(
		{
			"doctype": "Price List",
			"price_list_name": name,
			"currency": currency,
			"buying": buying,
			"selling": selling,
			"enabled": 1,
		}
	).insert(ignore_permissions=True)


def _ensure_tree(doctype, name_field, name, parent, is_group):
	if frappe.db.exists(doctype, name):
		return
	doc = {
		"doctype": doctype,
		name_field: name,
		"is_group": is_group,
	}
	parent_field = "parent_item_group" if doctype == "Item Group" else "parent_supplier_group"
	if parent:
		doc[parent_field] = parent
	frappe.get_doc(doc).insert(ignore_permissions=True)


def _account(company, account_name=None, account_type=None):
	filters = {"company": company, "is_group": 0}
	if account_name:
		filters["account_name"] = account_name
	if account_type:
		filters["account_type"] = account_type
	return frappe.db.get_value("Account", filters, "name")


def _location_exists(label):
	return bool(frappe.db.exists("Warehouse", {"warehouse_name": label, "company": COMPANY}))


def _perm(doctype, role, perms):
	existing = frappe.db.get_value(
		"Custom DocPerm",
		{"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0},
		"name",
	)
	values = {
		"read": 0,
		"write": 0,
		"create": 0,
		"delete": 0,
		"submit": 0,
		"cancel": 0,
		"amend": 0,
		"report": 0,
		"export": 0,
		"print": 0,
		"share": 0,
		"email": 0,
		"permlevel": 0,
		"if_owner": 0,
	}
	values.update(perms)
	if existing:
		frappe.db.set_value("Custom DocPerm", existing, values)
		return
	frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"parent": doctype,
			"parenttype": "DocType",
			"parentfield": "permissions",
			"role": role,
			**values,
		}
	).insert(ignore_permissions=True)
